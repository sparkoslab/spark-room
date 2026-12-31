"""The Keeper: looks at your services, disk and memory, and writes to the board when something goes wrong or comes back.

It only looks. There is no code in here that starts, stops, restarts or deletes anything, and there never should be."""
import http.client
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import safe
from .board import KEEPER


class Eyes:
    """How the Keeper sees this computer. The demo and the tests use pretend ones."""

    def __init__(self, folder):
        self.folder = Path(folder)

    def service(self, w):
        """Does it answer? An app has to answer as a web page (any answer will do), another address only has to accept a connection."""
        try:
            if "where" in w:
                host, _, port = w["where"].rpartition(":")
                safe.connect(host.strip("[]"), int(port), 5).close()
                return True
            c = http.client.HTTPConnection("127.0.0.1", w["port"], timeout=5)
            try:
                c.request("GET", "/", headers={"Connection": "close"})
                return c.getresponse().status > 0
            finally:
                c.close()
        except (OSError, http.client.HTTPException, safe.NoAnswer):
            return False

    def disk(self):
        """(free GB, total GB) of the disk with your settings on it."""
        f = self.folder
        while not f.exists() and f != f.parent:
            f = f.parent
        d = shutil.disk_usage(f)
        return d.free / 1e9, d.total / 1e9

    def memory(self):
        """("ok" or "low", percent free), or None where we can't tell. The computer's own judgment where it has one."""
        try:
            if sys.platform == "darwin":
                ask = lambda *a: subprocess.run(a, capture_output=True, text=True, timeout=10).stdout      # noqa: E731
                level = ask("/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level").strip()      # 1 fine, 2 warning, 4 critical
                free = re.search(r"free percentage: (\d+)%", ask("/usr/bin/memory_pressure", "-Q"))
                return ("low" if level == "4" else "ok", int(free.group(1))) if level and free else None
            info = dict(re.findall(r"^(\w+):\s+(\d+) kB", Path("/proc/meminfo").read_text(), re.M))
            free = round(100 * int(info["MemAvailable"]) / int(info["MemTotal"]))
            return "low" if free < 5 else "ok", free                 # under 5% Linux starts stopping programs to make room
        except (OSError, KeyError, ValueError, subprocess.SubprocessError):
            return None


def ago(seconds):
    s = int(seconds)
    n, unit = (s, "second") if s < 60 else (s // 60, "minute") if s < 3600 else (s // 3600, "hour") if s < 86400 else (s // 86400, "day")
    return "%d %s%s" % (n, unit, "" if n == 1 else "s")


class Keeper:
    def __init__(self, conf, board, eyes, wake=lambda thread: None, changed=lambda: None, now=time.time):
        self.conf, self.board, self.eyes, self.wake, self.changed, self.now = conf, board, eyes, wake, changed, now
        self.stop_now, self.looking = threading.Event(), threading.Lock()
        self.services = [{**w, "state": "unknown", "since": 0, "missed": 0} for w in conf["watch"]]
        self.disk, self.memory = {"state": "unknown"}, {"state": "unknown"}
        self.low, self.told = 0, {t["key"] for t in board.threads() if t["key"] and t["open"]}          # troubles already on the board
        board.db.execute("CREATE TABLE IF NOT EXISTS keeper (name TEXT PRIMARY KEY, seen REAL NOT NULL)")          # what has ever answered, so a restart of the Room forgets nothing
        self.seen = {r["name"]: r["seen"] for r in board.rows("SELECT * FROM keeper")}

    def begin(self):
        threading.Thread(target=self.loop, daemon=True).start()

    def stop(self):
        self.stop_now.set()

    def loop(self):
        while not self.stop_now.is_set():
            try:
                self.look()
            except Exception as e:                               # the guard must outlive any one bad look
                print("Keeper: %s: %s" % (type(e).__name__, e), file=sys.stderr, flush=True)
            self.stop_now.wait(self.conf["every"])

    def view(self):
        return {"services": [{"name": s["name"], "state": s["state"], "since": s["since"], "where": s.get("where") or "port %d" % s["port"]} for s in self.services], "disk": self.disk, "memory": self.memory}

    # ---- one look ----
    def look(self):
        with self.looking:
            before = repr(self.view())
            for s in self.services:
                if self.stop_now.is_set():
                    return
                self.service(s, self.eyes.service(s))
            free, total = self.eyes.disk()
            least = self.conf["disk_free_gb"]
            bad = free < least or self.disk["state"] == "low" and free < least * 1.1          # a little slack, so it doesn't flip back and forth at the line
            self.disk = {"state": "low" if bad else "ok", "free_gb": round(free, 1 if free < 100 else 0), "total_gb": round(total)}
            self.report("disk", bad, "The disk is almost full", "%s GB of %d GB is free. Below %s GB, updates and apps start to fail." % (self.disk["free_gb"], total, least), "There is room again: %s GB is free." % self.disk["free_gb"])
            m = self.eyes.memory()
            self.low = self.low + 1 if m and m[0] == "low" else 0
            self.memory = {"state": m[0], "free": m[1]} if m else {"state": "unknown"}
            if m and (not self.low or self.low >= self.conf["misses"]):
                self.report("memory", bool(self.low), "Memory is running out", "%d%% of the memory is free, and the computer is struggling. Something big is running." % m[1], "Memory is fine again: %d%% is free." % m[1])
            if repr(self.view()) != before:
                self.changed()

    def service(self, s, up):
        now, key = self.now(), s.get("where") or str(s["port"])
        if up:
            if s["state"] != "up":
                s.update(state="up", since=now)
                with self.board.lock:
                    self.board.db.execute("INSERT OR REPLACE INTO keeper VALUES (?, ?)", (key, now))
            s["missed"], self.seen[key] = 0, now
            self.report(key, False, "", "", "%s answers again." % s["name"])
            return
        s["missed"] += 1
        if s["missed"] < self.conf["misses"]:
            return
        if key not in self.seen:
            s["state"] = "off"                                   # never seen it running: not started yet, so not a problem
            return
        if s["state"] != "down":
            s.update(state="down", since=now)
        self.report(key, True, "%s stopped answering" % s["name"], "Nothing answers at %s any more. I only look, so I haven't touched it." % (s.get("where") or "port %d" % s["port"]), "")

    def report(self, key, bad, title, text, better):
        """One thread per trouble. It says so once, once more when it is over, and reopens the same thread if it comes back within a day."""
        if bad == (key in self.told):
            return
        t = self.board.with_key(key)
        if bad:
            self.told.add(key)
            if t and t["open"]:
                self.board.post(t["id"], KEEPER, "say", "It happened again. " + text)
                self.wake(t["id"])
            elif t and self.now() - t["at"] < 86400:
                self.board.set_open(t["id"], True)
                self.board.post(t["id"], KEEPER, "say", "It happened again. " + text)
                self.wake(t["id"])
            else:
                self.wake(self.board.start(KEEPER, title, text, key=key))
            return
        if (self.board.stand(t["id"]) or {}).get("state") == "running":
            return                                               # let the action report first
        self.told.discard(key)
        if t["open"]:
            self.board.post(t["id"], KEEPER, "say", "%s It took %s." % (better, ago(self.now() - self.last_trouble(t["id"]))))
            self.board.set_open(t["id"], False)

    def last_trouble(self, thread):
        return next((m["at"] for m in reversed(self.board.messages(thread)) if m["by"] == KEEPER), self.now())
