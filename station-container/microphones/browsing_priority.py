"""Embedded-only browsing leases; background API polling never renews them."""
import time
from portal_presence import Leases


class BrowsingPriority:
    def __init__(self, path, *, clock=time.monotonic, leases=None):
        self.leases = leases or Leases(path)
        self.clock = clock
        self.owned = False
        self.resume_at = None

    def paused(self, embedded):
        if not embedded:
            self.owned, self.resume_at = False, None
            return False
        if self.leases.read()["paused"]:
            self.owned, self.resume_at = True, None
            return True
        if not self.owned:
            return False
        if self.resume_at is None:
            self.resume_at = self.clock() + 1
        if self.clock() < self.resume_at:
            return True
        self.owned, self.resume_at = False, None
        return False

    def clear(self):
        self.leases.change("0" * 32, False, False)
        self.owned, self.resume_at = False, None
