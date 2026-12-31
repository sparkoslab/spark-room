"""The Keeper: when it speaks, when it stays quiet, and that it only looks."""
import http.client
import re
import socket
from pathlib import Path
from unittest import mock

from spark_room import config, keeper
from spark_room.board import Board

from .pretend import Case, Eyes, Models

NOW = [1000.0]


class Watch(Case):
    def make(self, board=None, **more):
        self.eyes, self.woken = getattr(self, "eyes", None) or Eyes(), []
        self.b = board or Board()
        if not board:
            self.addCleanup(self.b.close)
        conf = config.check({"keeper": {"watch": [{"name": "Printer", "port": 8331}, {"name": "Cams", "port": 8334}], **more}})["keeper"]
        return keeper.Keeper(conf, self.b, self.eyes, self.woken.append, now=lambda: NOW[0])

    def texts(self, i=0):
        return [m["text"] for m in self.b.messages(self.b.threads()[i]["id"])]

    def looks(self, k, n=1):
        for _ in range(n):
            k.look()

    def test_down_once_and_back_once(self):
        k = self.make()
        self.looks(k, 3)
        self.assertEqual(self.b.threads(), [])
        self.eyes.up["Printer"] = False
        self.looks(k, 2)
        self.assertEqual(self.b.threads(), [])                           # a short restart makes no noise
        self.looks(k, 5)
        self.assertEqual([t["title"] for t in self.b.threads()], ["Printer stopped answering"])
        self.assertEqual((len(self.texts()), len(self.woken)), (1, 1))
        self.assertEqual([s["state"] for s in k.view()["services"]], ["down", "up"])
        self.eyes.up["Printer"] = True
        self.looks(k, 3)
        self.assertEqual((len(self.texts()), self.b.threads()[0]["open"]), (2, 0))
        self.assertIn("answers again", self.texts()[1])
        self.eyes.up["Printer"] = False
        self.looks(k, 4)
        self.assertEqual((len(self.b.threads()), self.b.threads()[0]["open"], len(self.woken)), (1, 1, 2))      # the same thread, open again
        self.assertIn("happened again", self.texts()[2])

    def test_never_started_is_not_a_problem(self):
        self.eyes = Eyes()
        self.eyes.up["Printer"] = False
        k = self.make()
        self.looks(k, 6)
        self.assertEqual((self.b.threads(), k.view()["services"][0]["state"]), ([], "off"))

    def test_a_closed_thread_stays_closed(self):
        k = self.make()
        self.looks(k)
        self.eyes.up["Printer"] = False
        self.looks(k, 3)
        self.b.set_open(self.b.threads()[0]["id"], False)
        self.looks(k, 5)
        self.eyes.up["Printer"] = True
        self.looks(k, 2)
        self.assertEqual((len(self.texts()), self.b.threads()[0]["open"]), (1, 0))

    def test_it_remembers_after_a_restart(self):
        k = self.make()
        self.looks(k)
        self.eyes.up["Printer"] = False
        k = self.make(self.b)
        self.looks(k, 3)
        self.assertEqual(len(self.b.threads()), 1)                       # it was up before the restart, so this is news
        k = self.make(self.b)
        self.looks(k, 4)
        self.assertEqual(len(self.texts()), 1)                           # and this isn't
        self.eyes.up["Printer"] = True
        self.looks(k)
        self.assertEqual(self.b.threads()[0]["open"], 0)

    def test_it_waits_for_a_running_action(self):
        k = self.make()
        self.looks(k)
        self.eyes.up["Printer"] = False
        self.looks(k, 3)
        t = self.b.threads()[0]["id"]
        p = self.b.post(t, "Ann", "propose", "x", action="a")
        self.b.claim(p, [], "You")
        self.eyes.up["Printer"] = True
        self.looks(k, 2)
        self.assertEqual(self.b.thread(t)["open"], 1)
        self.b.finish(p, True, "ok")
        self.looks(k)
        self.assertEqual(self.b.thread(t)["open"], 0)

    def test_disk_and_memory(self):
        k = self.make()
        self.eyes.free = 9.94
        self.looks(k, 3)
        self.assertEqual(self.texts(), ["9.9 GB of 500 GB is free. Below 10 GB, updates and apps start to fail."])
        self.eyes.free = 10.5                                            # just over the line: not over yet
        self.looks(k, 2)
        self.assertEqual(self.b.threads()[0]["open"], 1)
        self.eyes.free = 60
        self.looks(k)
        self.assertEqual(self.b.threads()[0]["open"], 0)
        self.eyes.mem = ("low", 2)
        self.looks(k, 2)
        self.assertEqual(len(self.b.threads()), 1)
        self.looks(k, 2)
        self.assertEqual(self.b.threads()[0]["title"], "Memory is running out")
        self.eyes.mem = None
        self.looks(k)
        self.assertEqual(k.view()["memory"], {"state": "unknown"})
        self.eyes.mem = ("ok", 40)
        self.looks(k)
        self.assertEqual([t["open"] for t in self.b.threads()], [0, 0])


class RealEyes(Case):
    def test_services(self):
        e, m = keeper.Eyes(self.folder()), Models(self)
        self.assertTrue(e.service({"name": "a", "port": m.port}))        # a 401 or 404 would do as well: it answers
        self.assertTrue(e.service({"name": "a", "where": "localhost:%d" % m.port}))
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            free = s.getsockname()[1]
        self.assertFalse(e.service({"name": "a", "port": free}))
        self.assertFalse(e.service({"name": "a", "where": "127.0.0.1:%d" % free}))

    def test_a_hanging_app_is_down(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen()                                                   # takes the call and never says a word
            real = http.client.HTTPConnection
            with mock.patch("spark_room.keeper.http.client.HTTPConnection", lambda h, p, timeout: real(h, p, timeout=.2)):
                self.assertFalse(keeper.Eyes(self.folder()).service({"name": "a", "port": s.getsockname()[1]}))

    def test_the_internet_is_not_watched(self):
        with mock.patch("spark_room.safe.is_local", return_value=False), mock.patch("socket.create_connection") as c:
            self.assertFalse(keeper.Eyes(self.folder()).service({"name": "a", "where": "203.0.113.9:80"}))
            c.assert_not_called()

    def test_this_computer(self):
        e = keeper.Eyes(self.folder() / "not" / "there")
        free, total = e.disk()
        self.assertTrue(0 < free < total)
        m = e.memory()
        self.assertTrue(m is None or m[0] in ("ok", "low") and 0 <= m[1] <= 100, m)

    def test_it_can_only_look(self):
        """No way to stop, start or remove anything in the Keeper's own code: the two programs it runs only read numbers."""
        code = Path(keeper.__file__).read_text()
        self.assertEqual(re.findall(r"\b(?:os\.|kill|terminate|Popen|unlink|remove|rmtree|system\()", code), [])
        self.assertEqual(code.count("subprocess.run("), 1)
        self.assertEqual(re.findall(r'ask\("(\S+?)"', code), ["/usr/sbin/sysctl", "/usr/bin/memory_pressure"])
