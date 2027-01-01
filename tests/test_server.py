"""The server over HTTP: the page's calls, Setup, the locks, the port, and a Room that was stopped halfway."""
import contextlib
import http.client
import io
import json
import os
import signal
import socket
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from spark_room import config
from spark_room.__main__ import main
from spark_room.board import YOU, Board
from spark_room.room import run

from .pretend import Case, Models, wait

ROOT = Path(__file__).resolve().parents[1]


class Demo(Case):
    def test_the_whole_story(self):
        self.start(demo=True)
        t = wait(lambda: [t for t in self.get("room")["threads"] if t["title"] == "Printer stopped answering"], "the Keeper")[0]["id"]
        now = wait(lambda: (lambda s: s and s["state"] == "ready" and s)(self.stand(t)), "agreement")
        roles = [(m["by"], m["role"]) for m in self.get("thread?id=%d" % t)["messages"]]
        self.assertEqual(roles, [("Keeper", "say"), ("Scout", "propose"), ("Helper", "agree"), ("Guard", "object"), ("Scout", "propose"), ("Helper", "agree"), ("Guard", "agree")])
        self.post("go", {"proposal": now["id"]})
        wait(lambda: not self.get("thread?id=%d" % t)["open"], "the Keeper sees it is back")
        self.assertEqual(self.get("room")["keeper"]["services"][0]["state"], "up")
        self.assertEqual(os.listdir(self.dir), [])

    def test_the_stuck_thread(self):
        self.start(demo=True)
        t = next(t for t in self.get("room")["threads"] if t["state"] == "blocked")
        self.assertIn("Guard objects", self.post("go", {"proposal": self.stand(t["id"])["id"]}, 409)["error"])
        self.post("say", {"thread": t["id"], "text": "What would be better?"})
        wait(lambda: self.stand(t["id"])["state"] == "ready", "a better idea")

    def test_talk_and_setup(self):
        self.start(demo=True)
        t = self.post("say", {"text": "free up disk space"})["thread"]
        wait(lambda: (self.stand(t) or {}).get("state") == "done", "it runs without asking, because it isn't risky")
        t = self.post("say", {"text": "Sing a song"})["thread"]
        wait(lambda: "This is the demo" in self.get("thread?id=%d" % t)["messages"][-1]["text"], "help")
        self.assertEqual(len(self.get("setup")["modules"]), 5)
        with mock.patch("socket.create_connection", side_effect=AssertionError("the demo touched the network")):
            self.assertEqual(self.room.find(None)["found"][0]["models"][0], "example-model")
        self.assertIn("nothing is saved", self.post("setup/save", {}, 400)["error"])


class Own(Case):
    def test_setup_writes_the_file(self):
        self.start()
        m = Models(self)
        s = self.get("setup")
        self.assertEqual((s["first"], s["agents"], s["disk_free_gb"], len(s["modules"])), (True, [], 10, 8))
        self.assertEqual(self.post("setup/find", {"url": "127.0.0.1:%d" % m.port})["found"][0]["models"], ["small model", "big"])
        self.assertIn("Nothing found", self.post("setup/find", {"url": "http://127.0.0.1:9"}, 502)["error"])
        one = {"name": "Scout", "url": m.url, "model": "small model", "brief": "Helps."}
        self.post("setup/save", {"agents": [one], "watch": [{"name": "Mine", "port": m.port}], "disk_free_gb": 5})
        c = config.read(self.dir / "room.yaml")
        self.assertEqual((c["agents"], c["keeper"]), ([one], {"watch": [{"name": "Mine", "port": m.port}], "disk_free_gb": 5}))
        wait(lambda: self.get("room")["keeper"]["services"][0]["state"] == "up", "it is watched at once")
        t = self.post("say", {"text": "Hi"})["thread"]
        wait(lambda: self.get("thread?id=%d" % t)["messages"][-1]["text"] == "Hello.", "the new agent answers")
        self.assertIn("needs a model", self.post("setup/save", {"agents": [{**one, "model": ""}]}, 400)["error"])
        self.assertEqual(config.read(self.dir / "room.yaml"), c)

    def test_the_page_can_not_open_the_house(self):
        """Not by adding a cloud agent, a command or an internet address."""
        cloud = {"name": "Cloudy", "url": "https://api.example.com/v1", "model": "m", "cloud": True, "key_env": "K"}
        acts = [{"name": "Look", "run": ["true"], "risky": True}]
        self.start(settings={"agents": [cloud], "actions": acts})
        self.assertTrue(self.get("room")["agents"][0]["cloud"])
        self.post("setup/save", {"agents": [{"name": "Cloudy", "url": "https://evil.example.com", "model": "x"}], "watch": [], "actions": [{"name": "x", "run": ["false"]}]})
        c = config.read(self.dir / "room.yaml")
        self.assertEqual((c["agents"], c["actions"]), ([cloud], acts))
        self.assertIn("by hand", self.post("setup/save", {"agents": [{**cloud, "name": "Two"}]}, 400)["error"])
        with mock.patch("spark_room.safe.is_local", return_value=False):
            self.assertIn("not on your home network", self.post("setup/save", {"agents": [{"name": "S", "url": "http://203.0.113.9/v1", "model": "m"}]}, 400)["error"])
        self.assertEqual(config.read(self.dir / "room.yaml"), c)

    def test_wrong_calls(self):
        self.start()
        for path, body, code in (("say", {"text": " "}, 400), ("say", {}, 400), ("say", {"text": "x", "thread": 9}, 409), ("go", {}, 409), ("go", {"proposal": 9}, 409), ("settle", {"objection": "1"}, 409), ("open", {}, 409)):
            self.post(path, body, code)
        self.get("thread", 400)
        self.get("thread?id=5", 409)

    def test_stopped_halfway(self):
        d = self.folder()
        b = Board(d / "room.db")
        t = b.start(YOU, "x", "y")
        b.claim(b.post(t, "Ann", "propose", "x", action="a"), [], YOU)
        b.close()
        self.start(folder=d)
        last = self.get("thread?id=%d" % t)
        self.assertEqual(last["stand"]["state"], "failed")
        self.assertIn("nobody saw", last["messages"][-1]["text"])
        self.assertEqual((d / "room.db").stat().st_mode & 0o77, 0)

    def test_the_live_feed(self):
        self.start()
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(c.close)
        c.request("GET", "/api/events")
        r = c.getresponse()
        self.assertIn(b'"threads": []', r.readline())
        self.post("say", {"text": "Hello there"})
        while b"Hello there" not in r.readline():
            pass

    def test_running(self):
        py = sys.executable
        self.assertEqual(run({"run": [py, "-c", "print('hi')"]}), (True, "Done.\nhi"))
        self.assertEqual(run({"run": [py, "-c", "print('$HOME; ls')"]})[1], "Done.\n$HOME; ls")
        self.assertIn("couldn't be started", run({"run": ["/no/such/program"]})[1])
        ok, text = run({"run": [py, "-c", "print('x' * 9000)"]})
        self.assertTrue(ok and len(text) < 4100 and "end of a longer output" in text)
        began = time.time()
        ok, text = run({"run": ["sh", "-c", "echo start; sleep 20 & sleep 20"], "seconds": .5})
        self.assertEqual((ok, text), (False, "Stopped: it took longer than 0.5 seconds.\nstart"))
        self.assertLess(time.time() - began, 5)


class Locks(Case):
    def test_other_websites_and_strange_names(self):
        self.start()
        self.assertEqual(self.ask("POST", "/api/say", {"text": "x"})[0], 403)
        self.assertEqual(self.ask("GET", "/api/room", Host="evil.example.com")[0], 403)
        self.assertEqual(self.ask("GET", "/../room.yaml")[0], 404)
        self.assertEqual(self.ask("GET", "/")[0], 200)

    def test_the_key(self):
        self.start(lan=True)
        key = (self.dir / "key").read_text()
        self.assertEqual(self.ask("GET", "/api/room")[0], 401)
        self.assertEqual(self.ask("GET", "/api/room", Cookie="spark_home_key=" + key)[0], 401)
        self.assertEqual(self.ask("GET", "/api/room", Cookie="spark_room_key=" + key)[0], 200)
        self.assertEqual(self.ask("GET", "/?k=" + key)[0], 303)


class Command(Case):
    def cli(self, *args, **kw):
        return subprocess.run([sys.executable, "-m", "spark_room", "--folder", str(kw.pop("folder", None) or self.folder()), *args], cwd=ROOT, capture_output=True, text=True, timeout=20)

    def test_a_taken_port_is_one_line(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen()
            port, d = s.getsockname()[1], self.folder()
            r = self.cli("--demo", "--port", str(port))
            self.assertEqual((r.returncode, r.stdout), (1, ""))
            self.assertRegex(r.stderr, r"\APort %d is already in use.*Try: python3 -m spark_room --demo --port \d+\n\Z" % port)
            self.assertEqual(self.cli("--port", str(port), folder=d).returncode, 1)
            self.assertEqual(os.listdir(d), [])                          # and a second copy touches nothing

    @unittest.skipIf(os.name == "nt" or not os.getuid(), "an administrator can write anywhere")
    def test_a_folder_that_cannot_be_written(self):
        d = self.folder()
        os.chmod(d, 0o500)
        try:
            r = self.cli("--port", "0", folder=str(d) + "/new")
        finally:
            os.chmod(d, 0o700)
        self.assertEqual((r.returncode, r.stdout, len(r.stderr.splitlines())), (1, "", 1), r.stderr)
        self.assertIn("--folder", r.stderr)

    def test_a_mistake_in_the_file_is_one_line(self):
        d = self.folder()
        (d / "room.yaml").write_text("agents:\n  - name: Scout\n")
        r = self.cli(folder=d)
        self.assertEqual((r.returncode, len(r.stderr.splitlines())), (1, 1), r.stderr)

    def test_start_and_stop(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        p = subprocess.Popen([sys.executable, "-m", "spark_room", "--demo", "--port", str(port)], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))          # started in the background, Ctrl-C may be switched off
        self.addCleanup(p.communicate)
        self.addCleanup(p.kill)
        self.assertIn("http://localhost:%d" % port, p.stdout.readline())
        self.port = port
        self.assertTrue(json.loads(self.ask("GET", "/api/room")[1])["demo"])
        p.send_signal(signal.SIGINT)
        self.assertEqual((p.wait(10), p.stderr.read()), (0, ""))

    def test_help(self):
        with contextlib.redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit):
            main(["--help"])
        self.assertIn("--demo", out.getvalue())
