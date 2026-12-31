"""The shared board: threads of messages in one SQLite file, and the rule that decides whether something may run.

Every message has a role:
  say      talk
  propose  "let's do this", maybe with an action the Room can run. A thread has one open proposal; a new one replaces it
  agree    "fine by me", about the open proposal
  object   "no, because", about the open proposal
  act      the action has started. Only `claim` writes this, and only when the rule allows it
  result   how it went. Only `finish` writes this

The rule: nothing runs while an agent has an open objection. An objection is closed by the agent who made it (it agrees, or proposes
something itself) or by you, with a reason that stays on the board. It carries over when a proposal is replaced. Every agent in the
room has to answer; silence is not a yes. A risky action also needs your own go-ahead. Messages can't be changed or removed: the database refuses."""
import contextlib
import sqlite3
import threading
import time

YOU, KEEPER, ROOM = "You", "Keeper", "Room"                    # voices that are not agents: they have no vote
ROLES = ("say", "propose", "agree", "object", "act", "result")

SCHEMA = """
CREATE TABLE IF NOT EXISTS threads (id INTEGER PRIMARY KEY, title TEXT NOT NULL, by TEXT NOT NULL, key TEXT, open INTEGER NOT NULL DEFAULT 1, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY AUTOINCREMENT, thread INTEGER NOT NULL REFERENCES threads(id), by TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('say','propose','agree','object','act','result')), text TEXT NOT NULL, at REAL NOT NULL,
  re INTEGER REFERENCES messages(id), action TEXT, risky INTEGER, settles INTEGER REFERENCES messages(id), ok INTEGER);
CREATE INDEX IF NOT EXISTS by_thread ON messages(thread, id);
CREATE UNIQUE INDEX IF NOT EXISTS runs_once ON messages(re) WHERE role = 'act';
CREATE UNIQUE INDEX IF NOT EXISTS ends_once ON messages(re) WHERE role = 'result';
CREATE TRIGGER IF NOT EXISTS no_edits BEFORE UPDATE ON messages BEGIN SELECT RAISE(ABORT, 'messages on the board are never changed'); END;
CREATE TRIGGER IF NOT EXISTS no_removals BEFORE DELETE ON messages BEGIN SELECT RAISE(ABORT, 'messages on the board are never removed'); END;
"""


class Refused(Exception):
    """The board says no, in words for the person."""


class Board:
    def __init__(self, path=":memory:", changed=lambda: None):
        self.lock, self.changed = threading.RLock(), changed
        self.db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None, timeout=10)
        self.db.row_factory = sqlite3.Row
        if str(path) != ":memory:":
            self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)

    def close(self):
        with self.lock:
            self.db.close()

    @contextlib.contextmanager
    def write(self):
        """One step: all of it or none of it, with nobody else writing in between (also not another program with the same file)."""
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
            self.db.execute("COMMIT")
        self.changed()

    def rows(self, sql, *args):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args)]

    # ---- reading ----
    def threads(self):
        return self.rows("SELECT t.*, MAX(m.id) AS last, MAX(m.at) AS moved, COUNT(m.id) AS count FROM threads t JOIN messages m ON m.thread = t.id GROUP BY t.id ORDER BY t.open DESC, last DESC")

    def thread(self, id):
        got = self.rows("SELECT * FROM threads WHERE id = ?", id) if isinstance(id, int) else []
        if not got:
            raise Refused("There is no such thread")
        return got[0]

    def messages(self, thread):
        return self.rows("SELECT * FROM messages WHERE thread = ? ORDER BY id", thread)

    def message(self, id):
        got = self.rows("SELECT * FROM messages WHERE id = ?", id) if isinstance(id, int) else []
        if not got:
            raise Refused("There is no such message")
        return got[0]

    def with_key(self, key):
        """The newest thread the Keeper opened about this."""
        got = self.rows("SELECT * FROM threads WHERE key = ? ORDER BY id DESC LIMIT 1", key)
        return got[0] if got else None

    # ---- writing ----
    def _add(self, thread, by, role, text, at=None, **more):
        names = ["thread", "by", "role", "text", "at", *more]
        return self.db.execute("INSERT INTO messages (%s) VALUES (%s)" % (",".join(names), ",".join("?" * len(names))),
                               [thread, by, role, text, at or time.time(), *more.values()]).lastrowid

    def start(self, by, title, text, key=None, at=None):
        with self.write():
            id = self.db.execute("INSERT INTO threads (title, by, key, at) VALUES (?,?,?,?)", (title, by, key, at or time.time())).lastrowid
            self._add(id, by, "say", text, at)
        return id

    def set_open(self, thread, is_open):
        with self.write():
            self.thread(thread)
            if not is_open and (self.stand(thread) or {}).get("state") == "running":
                raise Refused("Something is still running in this thread")
            self.db.execute("UPDATE threads SET open = ? WHERE id = ?", (int(is_open), thread))

    def post(self, thread, by, role, text, action=None, risky=False, at=None):
        """say, propose, agree or object. The last two are always about the open proposal."""
        if role not in ("say", "propose", "agree", "object"):
            raise Refused("Only the Room itself can write %s" % role)
        with self.write():
            if not self.thread(thread)["open"]:
                raise Refused("This thread is closed")
            more, now = {}, self.stand(thread)
            if role == "propose":
                if now and now["state"] == "running":
                    raise Refused("Something is still running in this thread")
                more = {"action": action or None, "risky": int(bool(action) and bool(risky))}
            elif role != "say":
                if not now or now["state"] in ("running", "done", "failed"):
                    raise Refused("There is no open proposal in this thread")
                more = {"re": now["id"]}
            return self._add(thread, by, role, text, at, **more)

    def settle(self, objection, text):
        """You overrule one objection. The reason stays on the board."""
        if not text.strip():
            raise Refused("Say why. The reason stays on the board")
        with self.write():
            m = self.message(objection)
            now = self.stand(m["thread"])
            if not now or objection not in [o["id"] for o in now["objections"]]:
                raise Refused("That objection isn't open any more")
            return self._add(m["thread"], YOU, "say", text.strip(), settles=objection)

    # ---- the rule ----
    def stand(self, thread, voters=()):
        """Where the newest proposal stands, or None. `voters` are the agents in the room now; anyone who objected counts even if they left."""
        msgs = self.messages(thread)
        at = next((i for i in range(len(msgs) - 1, -1, -1) if msgs[i]["role"] == "propose"), None)
        if at is None:
            return None
        p = msgs[at]
        began = next((m for m in msgs if m["role"] == "act" and m["re"] == p["id"]), None)
        ended = next((m for m in msgs if m["role"] == "result" and m["re"] == p["id"]), None)
        since = max((i for i in range(at) if msgs[i]["role"] == "act"), default=-1) + 1      # what already ran is behind us
        settled = {m["settles"] for m in msgs if m["settles"]}
        votes, against = {}, {}
        for m in msgs[since:]:
            if m["role"] == "object":
                votes[m["by"]] = ("object", m)
                against.setdefault(m["by"], []).append(m)
            elif m["role"] in ("agree", "propose"):
                votes[m["by"]] = ("agree", m)
                against.pop(m["by"], None)
        against = {who: [m for m in ms if m["id"] not in settled] for who, ms in against.items()}
        voices = []
        for who in dict.fromkeys([p["by"], *voters, *(w for w, ms in against.items() if ms)]):
            what, m = votes.get(who, ("waiting", None))
            if against.get(who):
                what, m = "object", against[who][-1]
            elif what == "object" and m["re"] == p["id"]:
                what = "settled"
            elif what == "object":
                what, m = "waiting", None                      # you overruled it on an earlier version; this one is new to it
            elif m and m["id"] != p["id"] and m["re"] != p["id"]:
                what, m = "waiting", None                      # it said yes to an earlier version, not to this one
            voices.append({"by": who, "is": what, "text": m["text"] if m else ""})
        objections = [m for ms in against.values() for m in ms]
        waiting = [v["by"] for v in voices if v["is"] == "waiting"]
        out = {"id": p["id"], "thread": thread, "by": p["by"], "text": p["text"], "action": p["action"], "risky": bool(p["risky"]), "voices": voices, "objections": objections}
        if ended:
            state, why = ("done", "Done.") if ended["ok"] else ("failed", "It didn't work.")
        elif began:
            state, why = "running", "Running now."
        elif objections:
            who = list(dict.fromkeys(o["by"] for o in objections))
            state, why = "blocked", "Blocked: %s %s." % (" and ".join(who), "objects" if len(who) == 1 else "object")
        elif waiting:
            state, why = "waiting", "Waiting for %s." % " and ".join(waiting)
        elif not p["action"]:
            state, why = "agreed", "Agreed. There is nothing for the Room to run."
        elif p["risky"]:
            state, why = "ready", "No objections. It needs your go-ahead."
        else:
            state, why = "ready", "No objections."
        return {**out, "state": state, "why": why}

    def claim(self, proposal, voters, by, risky=False, at=None):
        """The only way to start an action. Checks the rule and writes `act` in one step, so no objection can slip in between."""
        with self.write():
            p = self.message(proposal)
            if p["role"] != "propose":
                raise Refused("That isn't a proposal")
            if not self.thread(p["thread"])["open"]:
                raise Refused("This thread is closed")
            now = self.stand(p["thread"], voters)
            if now["id"] != proposal:
                raise Refused("A newer proposal replaced this one")
            if now["state"] != "ready":
                raise Refused(now["why"] if now["state"] not in ("done", "failed") else "This already ran. It takes a new proposal to run it again")
            if (now["risky"] or risky) and by != YOU:
                raise Refused("It is risky, so it needs your go-ahead")
            self._add(p["thread"], by, "act", "Go ahead." if by == YOU else "Everyone agrees, so I am running it.", at, re=proposal, action=p["action"])
            return p["thread"]

    def finish(self, proposal, ok, text, at=None):
        with self.write():
            p = self.message(proposal)
            if not self.rows("SELECT 1 FROM messages WHERE role = 'act' AND re = ?", proposal):
                raise Refused("It never started")
            self._add(p["thread"], ROOM, "result", text, at, re=proposal, ok=int(ok))

    def unfinished(self):
        """Actions that started and never reported back: the Room was stopped while they ran."""
        return [m["re"] for m in self.rows("SELECT re FROM messages a WHERE role = 'act' AND NOT EXISTS (SELECT 1 FROM messages r WHERE r.role = 'result' AND r.re = a.re)")]
