"""The Room: asks the agents, runs what the board allows, and shows it all to the page."""
import json
import os
import queue
import signal
import subprocess
import threading
import time
from pathlib import Path

from . import __version__, agents, config, demo, safe
from .board import KEEPER, ROOM, YOU, Board, Refused
from .config import ConfigError
from .keeper import Eyes, Keeper
from .web import Error

ENGINES = [("Ollama", 11434), ("vLLM", 8000), ("llama.cpp", 8080), ("LM Studio", 1234)]


def run(action):
    """Run one of your actions. No shell and nothing added by an agent: exactly the words in room.yaml. (worked, what it said)"""
    try:
        p = subprocess.Popen(action["run"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=Path.home(), start_new_session=os.name == "posix")
    except OSError as e:
        return False, "It couldn't be started (%s)." % (e.strerror or e)
    try:
        out, late = p.communicate(timeout=action.get("seconds"))[0], False
    except subprocess.TimeoutExpired:
        if os.name == "posix":
            os.killpg(p.pid, signal.SIGKILL)                     # with everything it started itself
        else:
            p.kill()
        out, late = p.communicate()[0], True
    words = out.decode("utf-8", "replace").strip()
    if len(words) > 4000:                                        # agents read this too, and a whole log would push the talk out of a small model's memory
        words = "(the end of a longer output)\n" + words[-4000:]
    how = "Stopped: it took longer than %s seconds." % action["seconds"] if late else "Done." if p.returncode == 0 else "It ended with error %d." % p.returncode
    return not late and p.returncode == 0, how + ("\n" + words if words else "")


class Room:
    def __init__(self, folder, is_demo=False, pace=1.0):
        self.folder, self.demo = Path(folder), demo.Demo(pace) if is_demo else None
        self.file = self.folder / "room.yaml"
        self.news, self.rev, self.saving = threading.Condition(), 0, threading.Lock()
        self.closing, self.jobs, self.waiting, self.busy = threading.Event(), queue.Queue(), set(), {}
        self.live, self.keeper, self.board = False, None, None
        self.conf = config.check(self.demo.settings if self.demo else config.read(self.file))

    def begin(self):
        """Open the board and start looking. Not before the port is ours, so a second copy never gets this far."""
        if not self.demo:
            self.folder.mkdir(parents=True, exist_ok=True)
            os.close(os.open(self.folder / "room.db", os.O_CREAT | os.O_RDWR, 0o600))
            os.chmod(self.folder / "room.db", 0o600)
        self.board = Board(":memory:" if self.demo else self.folder / "room.db", self.changed)
        for p in self.board.unfinished():
            self.board.finish(p, False, "The Room was stopped while this ran, so nobody saw how it ended. Check it yourself.")
        if self.demo:
            self.demo.fill(self.board)
        self.live = True
        self.use(self.conf)
        threading.Thread(target=self.work, daemon=True).start()

    def use(self, conf):
        if self.keeper:
            self.keeper.stop()
        self.conf = conf
        self.agents = self.demo.agents() if self.demo else [agents.ModelAgent(a) for a in conf["agents"]]
        self.keeper = Keeper(conf["keeper"], self.board, self.demo.eyes if self.demo else Eyes(self.folder), self.wake, self.changed)
        self.keeper.begin()
        self.changed()

    def stop(self):
        self.closing.set()
        self.jobs.put(None)
        if self.keeper:
            self.keeper.stop()

    def changed(self):
        with self.news:
            self.rev += 1
            self.news.notify_all()

    # ---- the discussion ----
    @property
    def names(self):
        return [a.name for a in self.agents]

    def action(self, id):
        return next((a for a in self.conf["actions"] if a["id"] == id), None)

    def wake(self, thread):
        """Let the agents look at a thread. Asked twice before they get to it, they still look once."""
        with self.news:
            if thread in self.waiting:
                return
            self.waiting.add(thread)
        self.jobs.put(thread)

    def work(self):
        while True:
            thread = self.jobs.get()
            if thread is None or self.closing.is_set():
                return
            with self.news:
                self.waiting.discard(thread)
            try:
                self.discuss(thread)
            except Refused:
                pass                                             # the thread was closed meanwhile
            except Exception as e:                               # one bad thread must not end the others
                print("Room: %s: %s" % (type(e).__name__, e), flush=True)
            finally:
                self.busy.pop(thread, None)
                self.changed()

    def discuss(self, thread):
        for _ in range(self.conf["rounds"]):
            for agent in list(self.agents):
                if self.closing.is_set() or not self.board.thread(thread)["open"]:
                    return
                if agent in self.agents and self.has_news(agent, thread):
                    self.ask(agent, thread)
            now = self.board.stand(thread, self.names)
            if not now or now["state"] not in ("blocked", "waiting"):
                break
        now = self.board.stand(thread, self.names)
        if now and now["state"] == "ready" and not now["risky"]:
            self.start_action(now["id"], ROOM)

    def has_news(self, agent, thread):
        """Is there something this agent hasn't answered yet?"""
        for m in reversed(self.board.messages(thread)):
            if m["by"] == agent.name:
                break
            if m["role"] != "agree":
                return True
        now = self.board.stand(thread, self.names)
        return bool(now and now["state"] in ("blocked", "waiting") and any(v["by"] == agent.name and v["is"] == "waiting" for v in now["voices"]))

    def ask(self, agent, thread):
        self.busy[thread] = agent.name
        self.changed()
        seen = self.board.messages(thread)
        before = self.board.stand(thread, self.names)
        look = agents.Look(self.board.thread(thread)["title"], seen, before, self.conf["actions"], self.names)
        try:
            said, agent.trouble = agent.answer(look), ""
        except safe.NoAnswer as e:
            agent.trouble = str(e)
            return
        if not said or not said["text"]:
            return
        role, text, action = said["role"], said["text"], None
        now = self.board.stand(thread, self.names)
        if role in ("agree", "object") and (now or {}).get("id") != (before or {}).get("id"):
            role = "say"                                         # its answer was about a proposal that has been replaced meanwhile
        if role == "propose" and said["action"]:
            action = self.action(said["action"])
            if not action:
                role, text = "say", "%s\n(There is no action called %s, so this is not a proposal.)" % (text, said["action"])
        try:
            self.board.post(thread, agent.name, role, text, action=action and action["id"], risky=bool(action and action["risky"]))
        except Refused:
            if role == "say":
                raise
            self.board.post(thread, agent.name, "say", text)     # nothing open to agree with or object to: then it is just talk

    def start_action(self, proposal, by):
        action = self.action(self.board.message(proposal)["action"])
        if not action:
            raise Refused("There is no action to run. It may have been taken out of room.yaml")
        thread = self.board.claim(proposal, self.names, by, risky=action["risky"])

        def go():
            try:
                ok, text = self.demo.run(action) if self.demo else run(action)
            except Exception as e:
                ok, text = False, "%s: %s" % (type(e).__name__, e)
            try:
                self.board.finish(proposal, ok, text)
            except Exception as e:
                print("Room: couldn't write the result: %s" % e, flush=True)
        threading.Thread(target=go, daemon=True).start()
        return thread

    # ---- what the page shows ----
    def view(self, _=None):
        threads = []
        for t in self.board.threads():
            now = self.board.stand(t["id"], self.names)
            threads.append({k: t[k] for k in ("id", "title", "by", "open", "last", "moved", "count")})
            threads[-1].update(state=now["state"] if now else "", busy=self.busy.get(t["id"], ""))
        return {"app": __version__, "demo": bool(self.demo), "rev": self.rev, "threads": threads, "keeper": self.keeper.view(),
                "agents": [{"name": a.name, "cloud": a.cloud, "trouble": a.trouble, "about": getattr(a, "about", "") or a.conf["model"]} for a in self.agents]}

    def thread(self, r):
        try:
            id = int(r.arg("id", ""))
        except ValueError:
            raise Error(400, "which thread?") from None
        t, now = self.board.thread(id), self.board.stand(id, self.names)
        if now:
            action = self.action(now["action"])
            now = {**now, "runs": action["name"] if action else "", "command": " ".join(action["run"]) if action and not self.demo else "", "risky": now["risky"] or bool(action and action["risky"])}
            now["objections"] = [{k: o[k] for k in ("id", "by", "text")} for o in now["objections"]]
        return {**t, "messages": self.board.messages(id), "stand": now, "busy": self.busy.get(id, "")}

    def events(self, r):
        """The same view again each time something changes, for as long as the page is open."""
        h = r.handler
        h.close_connection = True
        h.send_response(200)
        h.send_header("Content-Type", "text/event-stream")
        h.common()
        h.end_headers()
        sent = -1
        while not self.closing.is_set():
            with self.news:
                new = self.news.wait_for(lambda: self.rev != sent, 15)       # a sign of life every 15 s, so a dead page is noticed
                sent = self.rev
            h.wfile.write(b"data: " + json.dumps(self.view()).encode() + b"\n\n" if new else b": still here\n\n")
            h.wfile.flush()

    # ---- what you do ----
    def say(self, r):
        text, thread = r.body.get("text"), r.body.get("thread")
        if not isinstance(text, str) or not text.strip():
            raise Error(400, "Write something first")
        text = text.strip()
        if thread is None:
            first = text.splitlines()[0]
            thread = self.board.start(YOU, first if len(first) <= 80 else first[:79] + "…", text)
        else:
            if not self.board.thread(thread)["open"]:
                self.board.set_open(thread, True)
            self.board.post(thread, YOU, "say", text)
        self.wake(thread)
        return {"thread": thread}

    def go(self, r):
        return {"thread": self.start_action(self.board.message(r.body.get("proposal"))["id"], YOU)}

    def settle(self, r):
        self.board.settle(r.body.get("objection"), str(r.body.get("text") or ""))
        return {}

    def open_close(self, r):
        self.board.set_open(r.body.get("thread"), bool(r.body.get("open")))
        return {}

    # ---- setup ----
    def setup(self, r=None):
        ports = [{"name": n, "port": p} for n, p in config.ports(self.folder)] if not self.demo else self.demo.modules
        k = self.conf["keeper"]
        mine = {w.get("port") for w in k["watch"]}
        eyes = self.demo.eyes if self.demo else Eyes(self.folder)
        for m in ports:
            m.update(on=m["port"] in mine, up=eyes.service(m))
        known = {m["port"] for m in ports}
        return {"file": "~/.spark-os/room.yaml" if self.folder == Path.home() / ".spark-os" else str(self.file), "first": not self.demo and not self.file.exists(),
                "agents": [{"name": a["name"], "url": a["url"], "model": a["model"], "brief": a.get("brief") or "", "cloud": a["cloud"]} for a in self.conf["agents"]],
                "jobs": agents.JOBS, "modules": ports, "also": [w for w in k["watch"] if w.get("port") not in known], "disk_free_gb": k["disk_free_gb"],
                "actions": [{"name": a["name"], "risky": a["risky"], "command": "" if self.demo else " ".join(a["run"])} for a in self.conf["actions"]]}

    def find(self, r):
        """Model servers on this computer, or at one address you typed."""
        if self.demo:
            return {"found": self.demo.engines}
        url = str(r.body.get("url") or "").strip().rstrip("/")
        if url:
            if "://" not in url:
                url = "http://" + url
            safe.split(url)
            places = [("Your server", url if url.endswith("/v1") else url + "/v1")]
        else:
            places = [(n, "http://localhost:%d/v1" % p) for n, p in ENGINES]
        found, why = [], ""
        for name, u in places:
            try:
                models = agents.models_at(u, 5 if url else 2)
            except safe.NoAnswer as e:
                why = str(e)
                continue
            if models:
                found.append({"name": name, "url": u, "models": models})
            else:
                why = "it answers, but it has no model yet"
        if url and not found:
            raise Error(502, "Nothing found there: %s" % why)
        return {"found": found}

    def save(self, r):
        """Setup writes room.yaml. What the page doesn't show (cloud agents, actions, extra settings) stays as it was."""
        if self.demo:
            raise Error(400, "This is the demo, so nothing is saved. Start it without --demo to set up your own")
        with self.saving:
            raw = config.read(self.file)
            old = {a.get("name"): a for a in raw.get("agents") or [] if isinstance(a, dict)}
            new = []
            for a in r.body.get("agents") or []:
                if not isinstance(a, dict):
                    raise Error(400, "expected a list of agents")
                was = old.get(a.get("was") or a.get("name")) or {}
                if was.get("cloud"):
                    new.append(was)                              # only the file can change what leaves your home
                    continue
                if a.get("cloud"):
                    raise Error(400, "A cloud agent is added by hand in room.yaml, not on the page")
                new.append({**was, "name": a.get("name"), "url": a.get("url"), "model": a.get("model"), "brief": a.get("brief") or None})
            for a in new:
                if a.get("brief") is None:
                    a.pop("brief", None)
            keeper = {**(raw.get("keeper") or {}), "watch": r.body.get("watch") or [], "disk_free_gb": r.body.get("disk_free_gb")}
            if keeper["disk_free_gb"] is None:
                del keeper["disk_free_gb"]
            raw = {**raw, "agents": new, "keeper": keeper}
            conf = config.check(raw)
            for a in conf["agents"]:
                if not a["cloud"]:
                    safe.look_up(safe.split(a["url"])[0].hostname)       # an internet address is refused here, not at the first question
            config.save(self.file, raw)
            self.use(conf)
        return self.setup()


def plain(fn):
    """Turns the Room's own refusals into answers the page can show."""
    def call(r):
        try:
            return fn(r)
        except Refused as e:
            raise Error(409, str(e)) from None
        except (ConfigError, safe.NoAnswer) as e:
            raise Error(400, str(e)) from None
    return call
