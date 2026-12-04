"""Exercise complete worker shutdown, bounded browsing leases, and recovery."""
from copy import deepcopy
from email.message import Message
from io import BytesIO
import importlib.util
import json
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.append(str(HERE.parents[1] / "station-lab/pi-kit"))
from browsing_priority import BrowsingPriority
from portal_presence import Leases
import inputs
spec = importlib.util.spec_from_file_location("priority_test_server", HERE / "server.py")
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


class BrowsingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.now = 100.
        self.leases = Leases(Path(self.temp.name) / "leases.json", clock=lambda:self.now, boot=lambda:"test")
        self.priority = BrowsingPriority(None, leases=self.leases, clock=lambda:self.now)

    def test_last_tab_release_idle_timeout_and_full_mode(self):
        self.leases.change("a" * 32, True, True)
        self.leases.change("b" * 32, True, True)
        self.assertTrue(self.priority.paused(True))
        self.leases.change("a" * 32, False, True)
        self.assertTrue(self.priority.paused(True))
        self.leases.change("b" * 32, False, True)
        self.assertTrue(self.priority.paused(True))
        self.now += 1
        self.assertFalse(self.priority.paused(True))
        self.leases.change("c" * 32, True, True)
        self.assertTrue(self.priority.paused(True))
        self.now += 60
        self.assertFalse(self.leases.read()["paused"])
        self.assertTrue(self.priority.paused(True))
        self.now += 1
        self.assertFalse(self.priority.paused(True))
        self.leases.change("a" * 32, True, True)
        self.assertFalse(self.priority.paused(False))
        self.priority.clear()
        self.assertFalse(self.priority.paused(True))

    def test_all_workers_stop_and_only_enabled_selected_input_resumes(self):
        config = {"primary":{"enabled":True}, "a" * 16:{"enabled":True}, "b" * 16:{"enabled":False}}
        original = deepcopy(config)
        devices = {"a" * 16:{"selector":":1,0"}, "b" * 16:{"selector":":2,0"}}
        process = Mock(); process.poll.return_value = None
        running = {key:{"process":process,"device":None} for key in ("primary","a" * 16)}
        mode = {"embedded":True,"microphone":"primary"}
        with patch.object(inputs,"workers",running), patch.object(inputs,"stop_worker",side_effect=lambda key:running.pop(key)), \
                patch.object(inputs,"start_worker") as start:
            inputs.reconcile(config,devices,{}, {},mode,paused=True)
            self.assertEqual(running,{})
            start.assert_not_called()
            inputs.reconcile(config,devices,{}, {},mode,paused=False)
            start.assert_called_once_with("primary",None,{},embedded=True)
        self.assertEqual(config,original)

    def test_catalog_identifies_browsing_pause_without_claiming_a_failed_recorder_is_running(self):
        config = {"primary":{"enabled":True,"name":"Garden"}, "a"*16:{"enabled":False,"name":"Other"}}
        mode = {"embedded":True,"microphone":"primary"}
        with patch.object(server,"load",return_value=config), patch.object(server.station_mode,"read",return_value=mode), \
                patch.object(server,"BROWSING",self.priority), patch.object(server,"workers",{}), \
                patch.object(server,"discover",return_value={}):
            self.assertEqual(server.catalog()[0]["browsing_paused"],False)
            self.leases.change("a"*32,True,True)
            self.assertEqual(server.catalog(),[{"id":"primary","name":"Garden","enabled":True,
                                               "running":False,"browsing_paused":True}])
            details = server.catalog(details=True)
            self.assertTrue(details[0]["browsing_paused"])
            self.assertEqual(details[0]["state"],"Paused for browsing")
            self.assertFalse(details[1]["browsing_paused"])
            self.now += 60
            self.assertFalse(server.catalog()[0]["browsing_paused"])
            self.assertFalse(server.catalog()[0]["running"])
            self.leases.change("b"*32,True,True)
            mode["embedded"] = False
            self.assertTrue(all(not mic["browsing_paused"] for mic in server.catalog()))

    def test_stop_removes_audio_children_even_if_the_parent_exits_first(self):
        code = ('import subprocess,sys,time; p=subprocess.Popen([sys.executable,"-c",'
                '"import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); print(123,flush=True); time.sleep(60)"]); '
                'time.sleep(60)')
        process = subprocess.Popen([sys.executable,"-c",code],stdout=subprocess.PIPE,start_new_session=True)
        try:
            self.assertEqual(process.stdout.readline().strip(), b"123")
            with patch.object(inputs,"workers",{"primary":{"process":process}}):
                inputs.stop_worker("primary")
            self.assertIsNotNone(process.poll())
            self.assertTrue(select.select([process.stdout],[],[],2)[0], "audio child must release its pipe")
            self.assertEqual(process.stdout.read(), b"")
        finally:
            if process.poll() is None:
                import os,signal
                os.killpg(process.pid,signal.SIGKILL);process.wait()
            process.stdout.close()

    def presence(self, embedded, headers=None, body=None):
        body = body or {"session":"a" * 32,"active":True}
        data = json.dumps(body).encode()
        message = Message(); message["Content-Type"]="application/json";message["Content-Length"]=str(len(data))
        for key,value in (headers or {"X-Atlas-Owner":"1"}).items():message[key]=value
        request = Mock(headers=message,rfile=BytesIO(data))
        request.json = lambda code,value:setattr(request,"result",(code,value))
        with patch.object(server,"BROWSING",self.priority), \
                patch.object(server.station_mode,"read",return_value={"embedded":embedded,"microphone":"primary"}), \
                patch.object(server,"wake"), patch.object(server,"held",{}), patch.object(server,"live_players",set()):
            server.Handler.presence(request)
        return request.result

    def test_presence_never_pauses_full_mode_and_accepts_only_trusted_gateway_requests(self):
        code,status = self.presence(False)
        self.assertEqual(code,200);self.assertFalse(status["paused"])
        code,status = self.presence(True)
        self.assertEqual(code,200);self.assertTrue(status["paused"])
        self.assertEqual(self.presence(True,{"X-Atlas-Public":"1","Origin":"https://foreign.example"})[0],403)
        self.assertEqual(self.presence(True,{"X-Atlas-Public":"1","Origin":server.detector_settings.DASHBOARD})[0],200)
        self.assertEqual(self.presence(True,body={"session":"invalid","active":True})[0],400)
        self.assertEqual(self.presence(True,body={"session":"a"*32,"active":True,"id":"station-mode"})[0],400)


if __name__ == "__main__":
    unittest.main()
