"""Pretend things the tests talk to: a model server, a computer for the Keeper, and a running Room."""
import argparse
import http.client
import json
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from spark_room import config, web
from spark_room.__main__ import build
from spark_room.room import Room


class Models:
    """An OpenAI-style server. `reply` is a function: request body -> the text the model writes, or (status, raw text)."""

    def __init__(self, test, reply=None):
        self.asked, self.heads, self.reply = [], [], reply or (lambda body: '{"role": "say", "text": "Hello."}')
        me = self

        class H(BaseHTTPRequestHandler):
            def out(self, code, raw):
                self.send_response(code)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                self.out(200, json.dumps({"data": [{"id": "small model"}, {"id": "big"}]}).encode())

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                me.asked.append(body)
                me.heads.append(dict(self.headers))
                got = me.reply(body)
                if isinstance(got, tuple):
                    return self.out(got[0], got[1].encode())
                self.out(200, json.dumps({"choices": [{"message": {"content": got}}]}).encode())

            def log_message(self, *a):
                pass
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.srv.server_address[1]
        self.url = "http://127.0.0.1:%d/v1" % self.port
        threading.Thread(target=self.srv.serve_forever, args=(.05,), daemon=True).start()
        test.addCleanup(self.srv.server_close)
        test.addCleanup(self.srv.shutdown)


class Eyes:
    def __init__(self):
        self.up, self.free, self.mem = {}, 200.0, ("ok", 50)

    def service(self, w):
        return self.up.get(w["name"], True)

    def disk(self):
        return self.free, 500.0

    def memory(self):
        return self.mem


def wait(fn, what="", secs=15):
    end = time.time() + secs
    while True:
        got = fn()
        if got:
            return got
        if time.time() > end:
            raise AssertionError("waited too long: " + what)
        time.sleep(.02)


class Case(unittest.TestCase):
    def folder(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return Path(tmp.name)

    def start(self, demo=False, folder=None, settings=None, lan=False, pace=.01):
        """A whole Room with its server on a free port."""
        self.dir = folder or self.folder()
        if settings is not None:
            config.save(self.dir / "room.yaml", settings)
        self.room = Room(self.dir, demo, pace=pace)
        self.site = build(self.room)
        srv = web.start(self.site, argparse.Namespace(port=0, lan=lan, demo=False, host_name=[]), self.dir)
        self.port = srv.server_address[1]
        self.room.begin()
        threading.Thread(target=srv.serve_forever, args=(.05,), daemon=True).start()
        self.addCleanup(self.room.board.close)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.addCleanup(self.room.stop)
        return self.room

    def ask(self, method, path, body=None, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            c.request(method, path, json.dumps(body) if body is not None else None, {k.replace("_", "-"): v for k, v in headers.items()})
            r = c.getresponse()
            return r.status, r.read()
        finally:
            c.close()

    def get(self, path, code=200):
        got, out = self.ask("GET", "/api/" + path)
        self.assertEqual(got, code, out)
        return json.loads(out)

    def post(self, path, body, code=200):
        got, out = self.ask("POST", "/api/" + path, body, X_Spark="1")
        self.assertEqual(got, code, out)
        return json.loads(out)

    def stand(self, thread):
        return self.get("thread?id=%d" % thread)["stand"]
