"""Exercise leases and owned lifecycle transitions without capture hardware."""
from email.message import Message
import io
import json
from pathlib import Path
import tempfile
import subprocess
import unittest
from unittest.mock import Mock, patch

import portal_presence as presence
from portal_priority import Priority, embedded, release_owned


class Clock:
    now = 100.
    def __call__(self): return self.now
    def advance(self, seconds): self.now += seconds


class Recorder:
    def __init__(self, **state):
        self.state = dict(ActiveState='active', SubState='running', UnitFileState='enabled',
                          InactiveEnterTimestampMonotonic='1', Result='success', **{})
        self.state.update(state)
        self.stops = self.starts = self.reads = 0
    def snapshot(self): self.reads += 1; return dict(self.state)
    def stop(self):
        self.stops += 1
        self.state.update(ActiveState='inactive', SubState='dead', InactiveEnterTimestampMonotonic=str(self.stops+1))
    def start(self): self.starts += 1; self.state.update(ActiveState='active', SubState='running')


class PortalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name); self.clock = Clock()
        self.leases = presence.Leases(self.root/'presence.json', clock=self.clock, boot=lambda:'boot-one')

    def controller(self, recorder=None, boot='boot-one'):
        return Priority(recorder or Recorder(), self.root/'owned.json', clock=self.clock, boot=lambda:boot)

    def expire_and_resume(self, controller):
        controller.tick(False); self.clock.advance(1.01); controller.tick(False)

    def test_two_clients_share_expiry_and_release_only_their_own_tab(self):
        self.leases.change('a'*32, True, True); self.clock.advance(30)
        self.leases.change('b'*32, True, True)
        self.leases.change('a'*32, False, True)
        self.assertEqual(self.leases.read()['active_clients'], 1)
        self.clock.advance(59.9); self.assertTrue(self.leases.read()['paused'])
        self.clock.advance(.1); self.assertFalse(self.leases.read()['paused'])

    def test_browser_crash_and_idle_visible_page_expire_without_renewal(self):
        self.leases.change('a'*32, True, True)
        self.clock.advance(59); self.assertTrue(self.leases.read()['paused'])
        self.clock.advance(1); self.assertFalse(self.leases.read()['paused'])

    def test_same_runtime_path_is_used_by_usb_and_wlan(self):
        self.assertEqual(presence.state_path(1000), Path('/run/user/1000/bird-atlas/portal-presence.json'))

    def test_reboot_or_invalid_state_does_not_keep_a_lease(self):
        self.leases.change('a'*32, True, True)
        self.assertFalse(presence.Leases(self.leases.path, clock=self.clock, boot=lambda:'new-boot').read()['paused'])
        self.leases.path.write_text('x'*16385)
        self.assertFalse(self.leases.read()['paused'])

    def test_client_count_and_inputs_are_bounded(self):
        for i in range(presence.MAX_CLIENTS): self.leases.change(f'{i:032x}', True, True)
        with self.assertRaises(OverflowError): self.leases.change('f'*32, True, True)
        self.leases.change('0'*32, True, True)
        for session, active in [('x',True), ('a'*32,1)]:
            with self.assertRaises(ValueError): self.leases.change(session, active, True)

    def test_full_mode_clears_leases_and_does_not_pause(self):
        self.leases.change('a'*32, True, True)
        result=self.leases.change('a'*32, True, False)
        self.assertFalse(result['paused']); self.assertEqual(result['active_clients'],0)

    def test_default_mode_uses_body_flag_not_presence_script_attribute(self):
        index=self.root/'.local/share/bird-atlas-site/current/site/index.html'
        index.parent.mkdir(parents=True)
        index.write_text('<head><script data-embedded="false"></script></head><body></body>')
        self.assertFalse(embedded(self.root))
        index.write_text('<head><script data-embedded="true"></script></head><body data-embedded></body>')
        self.assertTrue(embedded(self.root))

    def test_recorder_stops_once_then_resumes_after_expiry_grace(self):
        r=Recorder(); c=self.controller(r)
        c.tick(True); c.tick(True)
        self.assertEqual(r.stops,1); self.assertEqual(r.starts,0)
        c.tick(False); self.assertEqual(r.starts,0)
        self.clock.advance(1.01); c.tick(False)
        self.assertEqual(r.starts,1); self.assertFalse(c.marker.exists())

    def test_page_navigation_reclaim_cancels_pending_resume(self):
        r=Recorder(); c=self.controller(r); c.tick(True); c.tick(False)
        self.clock.advance(.5); c.tick(True); self.clock.advance(2); c.tick(True)
        self.assertEqual(r.starts,0)
        self.expire_and_resume(c); self.assertEqual(r.starts,1)

    def test_idle_controller_does_not_query_systemd(self):
        r=Recorder(); c=self.controller(r)
        for _ in range(100): c.tick(False)
        self.assertEqual(r.reads,0)

    def test_previously_stopped_disabled_or_failed_recorder_is_never_owned(self):
        for state in ({'ActiveState':'inactive'}, {'UnitFileState':'disabled'},
                      {'ActiveState':'failed','Result':'exit-code'}, {'ActiveState':'activating','SubState':'auto-restart'}):
            r=Recorder(**state); c=self.controller(r); c.tick(True); self.expire_and_resume(c)
            self.assertEqual((r.stops,r.starts),(0,0)); self.assertIsNone(c.owned)

    def test_disable_or_external_stop_transition_while_paused_prevents_resume(self):
        for change in ({'UnitFileState':'disabled'},{'InactiveEnterTimestampMonotonic':'external'},
                       {'ActiveState':'failed','Result':'exit-code'}):
            r=Recorder(); c=self.controller(r); c.tick(True); c.tick(True)
            r.state.update(change); self.expire_and_resume(c)
            self.assertEqual(r.starts,0); self.assertIsNone(c.owned)

    def test_controller_crash_restart_recovers_owned_stop_and_browser_expiry(self):
        r=Recorder(); c=self.controller(r); c.tick(True)
        c=self.controller(r); self.expire_and_resume(c)
        self.assertEqual(r.starts,1)

    def test_reboot_discards_old_ownership_without_starting_anything(self):
        r=Recorder(); c=self.controller(r); c.tick(True)
        c=self.controller(r,boot='boot-two'); c.tick(False)
        self.assertIsNone(c.owned); self.assertEqual(r.starts,0)

    def test_deliberate_shutdown_waits_for_native_stop_then_restores_it(self):
        r=Recorder(); c=self.controller(r); c.tick(True)
        r.state.update(ActiveState='deactivating')
        def wait(seconds):
            self.clock.advance(seconds)
            if self.clock.now>103: r.state.update(ActiveState='inactive')
        release_owned(c,clock=self.clock,wait=wait)
        self.assertEqual(r.starts,1); self.assertIsNone(c.owned)

    def test_shutdown_retries_transient_systemd_failure_without_losing_ownership(self):
        r=Recorder(); c=self.controller(r); c.tick(True)
        snapshot=r.snapshot
        r.snapshot=Mock(side_effect=[subprocess.TimeoutExpired('systemctl',4), snapshot(), snapshot(), snapshot(), snapshot(), snapshot(), snapshot(), snapshot()])
        release_owned(c,clock=self.clock,wait=self.clock.advance)
        self.assertEqual(r.starts,1); self.assertIsNone(c.owned)

    def test_presence_api_rejects_cross_origin_and_large_payload_without_leases(self):
        for origin,size in [('http://elsewhere',40),('http://localhost:8765',257)]:
            h=Mock(); h.local_host.return_value=True; h.headers=Message()
            h.headers['Host']='localhost:8765'; h.headers['Origin']=origin
            h.headers['Content-Type']='application/json'; h.headers['Content-Length']=str(size)
            h.rfile=io.BytesIO(b'{}')
            presence.serve(h)
            self.assertFalse(self.leases.path.exists())
            if origin=='http://elsewhere': h.send_error.assert_called_once_with(403)
            else:self.assertEqual(h.send.call_args.args[0],400)


if __name__=='__main__': unittest.main()
