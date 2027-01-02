"""Strange requests get one short answer, never a page of program text. An empty key file never opens the door."""
import argparse
import contextlib
import http.client
import io
import os
import tempfile
import threading
import unittest
from pathlib import Path

from spark_room import web


class Strange(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        (self.folder / "web").mkdir()
        (self.folder / "web" / "index.html").write_text("the page")

    def start(self, lan=False):
        app = web.App("Test", self.folder / "web")
        app.route("POST", "/api/echo", lambda r: r.body)
        said, self.log = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(said):
            srv = web.start(app, argparse.Namespace(port=0, lan=lan, host_name=[], demo=True), self.folder)
        err = contextlib.redirect_stderr(self.log)
        err.__enter__()
        self.addCleanup(err.__exit__, None, None, None)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.port = srv.server_address[1]
        return app

    def ask(self, path, body=None, **head):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        c.putrequest("GET" if body is None else "POST", path, skip_host=True)
        for k, v in {"Host": "localhost", **({} if body is None else {"Content-Length": str(len(body)), "X-Spark": "1"}), **head}.items():
            c.putheader(k, v)
        c.endheaders(body)
        r = c.getresponse()
        out = r.status, r.read()
        c.close()
        return out

    def test_short_answers(self):
        self.start()
        self.assertEqual(self.ask("/"), (200, b"the page"))
        for path, code in (("/%00", 404), ("/a%00b.js", 404), ("/" + "a" * 5000, 404), ("http://[bad/", 400)):
            self.assertEqual(self.ask(path)[0], code, path[:20])
        for body in (b"{", b"[1]", b"\xff\xfe", b'{"a":' * 50000, b"[" * 100000, b'{"a": "\\ud800"}'):
            self.assertEqual(self.ask("/api/echo", body)[0], 400, body[:20])
        self.assertEqual(self.ask("/api/echo", b'{"a": "\\ud83d\\ude00"}'), (200, '{"a": "\U0001f600"}'.encode()))
        self.assertEqual(self.log.getvalue(), "")

    def test_an_empty_key_file_lets_nobody_in(self):
        for left in ("", "\n", "abc"):                       # what a full disk or a crash can leave behind
            (self.folder / "key").write_text(left)
            app = self.start(lan=True)
            self.assertGreaterEqual(len(app.key), 24)
            self.assertEqual((self.ask("/")[0], self.ask("/?k=")[0], self.ask("/", Cookie="%s=" % web.COOKIE)[0]), (401, 401, 401))
            self.assertEqual(self.ask("/", Cookie="%s=%s" % (web.COOKIE, app.key))[0], 200)
            self.assertEqual(self.start(lan=True).key, app.key)          # kept from now on
        if os.name == "posix":
            self.assertEqual((self.folder / "key").stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
