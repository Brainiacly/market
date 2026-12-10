# /marketmirror/rate_limit.py
"""Single-process in-memory request throttle. Never persist client identifiers."""
from time import monotonic
from threading import Lock
from collections import OrderedDict
class RateLimiter:
    def __init__(self,limit=60,window=60,max_clients=4096):
        self.limit=limit;self.window=window;self.max_clients=max_clients;self.entries=OrderedDict();self.lock=Lock()
    def allow(self,key,now=None):
        now=monotonic() if now is None else now
        with self.lock:
            while self.entries and next(iter(self.entries.values()))[0]+self.window<=now:self.entries.popitem(last=False)
            if key not in self.entries:
                if len(self.entries)>=self.max_clients:return False
                self.entries[key]=(now,1);return True
            since,count=self.entries[key]
            if count>=self.limit:return False
            self.entries[key]=(since,count+1);return True
