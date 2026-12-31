"""The rule: nothing runs while an agent objects."""
import sqlite3
import threading

from spark_room.board import YOU, Board, Refused

from .pretend import Case

ALL = ["Ann", "Bob", "Cid"]


class Rule(Case):
    def setUp(self):
        self.b = Board()
        self.addCleanup(self.b.close)
        self.t = self.b.start(YOU, "Fix it", "It broke")

    def say(self, by, role, text="x", **kw):
        return self.b.post(self.t, by, role, text, **kw)

    def state(self):
        return self.b.stand(self.t, ALL)["state"]

    def no(self, words, fn, *a, **kw):
        with self.assertRaises(Refused) as e:
            fn(*a, **kw)
        self.assertIn(words, str(e.exception))

    def runs(self):
        return [m["re"] for m in self.b.messages(self.t) if m["role"] == "act"]

    def test_an_objection_blocks_even_you(self):
        p = self.say("Ann", "propose", action="a", risky=True)
        self.say("Bob", "agree")
        self.say("Cid", "object", "No")
        self.no("Cid objects", self.b.claim, p, ALL, YOU)
        self.assertEqual(self.runs(), [])
        self.say("Cid", "agree")
        self.b.claim(p, ALL, YOU)
        self.assertEqual(self.runs(), [p])

    def test_a_safe_action_is_blocked_too(self):
        p = self.say("Ann", "propose", action="a")
        self.say("Bob", "object")
        self.say("Cid", "agree")
        self.no("Bob objects", self.b.claim, p, ALL, "Room")

    def test_silence_is_not_a_yes(self):
        p = self.say("Ann", "propose", action="a", risky=True)
        self.say("Bob", "agree")
        self.no("Waiting for Cid", self.b.claim, p, ALL, YOU)

    def test_risky_needs_you(self):
        p = self.say("Ann", "propose", action="a", risky=True)
        self.say("Bob", "agree")
        self.say("Cid", "agree")
        for who in ("Room", "Ann"):
            self.no("your go-ahead", self.b.claim, p, ALL, who)
        self.b.claim(p, ALL, YOU)
        q = Board()
        self.addCleanup(q.close)
        t = q.start(YOU, "a", "b")
        p = q.post(t, "Ann", "propose", "x", action="a", risky=False)
        self.no("your go-ahead", q.claim, p, [], "Room", risky=True)               # marked risky since
        q.claim(p, [], "Room")

    def test_an_objection_outlives_a_new_proposal(self):
        old = self.say("Ann", "propose", action="a", risky=True)
        self.say("Bob", "object", "No")
        new = self.say("Ann", "propose", action="b", risky=True)
        self.say("Cid", "agree")
        self.no("Bob objects", self.b.claim, new, ALL, YOU)
        self.no("newer proposal", self.b.claim, old, ALL, YOU)
        self.say("Bob", "agree")
        self.b.claim(new, ALL, YOU)

    def test_a_yes_does_not_carry_over(self):
        self.say("Ann", "propose", action="a")
        self.say("Bob", "agree")
        self.say("Cid", "agree")
        self.say("Ann", "propose", action="b")
        self.assertEqual(self.b.stand(self.t, ALL)["why"], "Waiting for Bob and Cid.")

    def test_an_objector_who_left_still_counts(self):
        p = self.say("Ann", "propose", action="a")
        self.say("Bob", "object")
        self.no("Bob objects", self.b.claim, p, ["Ann"], YOU)

    def test_every_objection_has_to_be_settled(self):
        p = self.say("Ann", "propose", action="a", risky=True)
        one, two = self.say("Bob", "object", "first"), self.say("Bob", "object", "second")
        self.say("Cid", "agree")
        self.no("Say why", self.b.settle, two, "  ")
        self.b.settle(two, "I looked")
        self.no("Bob objects", self.b.claim, p, ALL, YOU)
        self.b.settle(one, "That too")
        self.no("isn't open", self.b.settle, one, "Again")
        self.assertEqual([v["is"] for v in self.b.stand(self.t, ALL)["voices"]], ["agree", "settled", "agree"])
        self.b.claim(p, ALL, YOU)

    def test_overruling_covers_one_version_only(self):
        self.say("Ann", "propose", action="a")
        self.b.settle(self.say("Bob", "object"), "Fine for a")
        self.say("Cid", "agree")
        self.assertEqual(self.state(), "ready")
        self.say("Ann", "propose", action="b")
        self.say("Cid", "agree")
        self.assertEqual(self.b.stand(self.t, ALL)["why"], "Waiting for Bob.")

    def test_it_runs_once(self):
        p = self.say("Ann", "propose", action="a")
        won = []

        def go():
            try:
                self.b.claim(p, ["Ann"], YOU)
                won.append(1)
            except Refused:
                pass
        ts = [threading.Thread(target=go) for _ in range(12)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual((len(won), self.runs()), (1, [p]))
        self.no("Running now", self.b.claim, p, ["Ann"], YOU)
        self.no("still running", self.say, "Bob", "propose")
        self.no("no open proposal", self.say, "Bob", "object")
        self.no("still running", self.b.set_open, self.t, False)
        self.b.finish(p, False, "Broken")
        self.assertEqual(self.state(), "failed")
        self.no("new proposal", self.b.claim, p, ["Ann"], YOU)
        with self.assertRaises(sqlite3.IntegrityError):
            self.b.finish(p, True, "Fine after all")

    def test_two_programs_with_one_file(self):
        f = self.folder() / "room.db"
        a, b = Board(f), Board(f)
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        t = a.start(YOU, "x", "y")
        for _ in range(10):
            p, won = a.post(t, "Ann", "propose", "x", action="a"), []

            def object_():
                try:
                    b.post(t, "Bob", "object", "No")
                    won.append("no")
                except Refused:
                    pass

            def go(board=a, p=p):
                try:
                    board.claim(p, ["Ann"], YOU)
                    won.append("go")
                except Refused:
                    pass
            ts = [threading.Thread(target=x) for x in (object_, go, lambda: go(b))]
            [x.start() for x in ts]
            [x.join() for x in ts]
            self.assertEqual(len(won), 1, won)                    # either it was stopped in time, or it ran once: never both
            if won == ["go"]:
                a.finish(p, True, "ok")
            else:
                b.post(t, "Bob", "agree", "ok")

    def test_done_things_stay_behind(self):
        p = self.say("Ann", "propose", action="a")
        self.b.settle(self.say("Bob", "object"), "ok")
        self.say("Cid", "agree")
        self.b.claim(p, ALL, YOU)
        self.b.finish(p, True, "ok")
        self.say("Cid", "propose", action="b")
        self.assertEqual(self.b.stand(self.t, ALL)["why"], "Waiting for Ann and Bob.")

    def test_only_talk(self):
        self.assertIsNone(self.b.stand(self.t))
        self.no("no open proposal", self.say, "Bob", "object")
        p = self.say("Ann", "propose", "Buy a new one")
        self.say("Bob", "agree")
        self.say("Cid", "agree")
        self.assertEqual(self.state(), "agreed")
        self.no("nothing for the Room", self.b.claim, p, ALL, YOU)

    def test_nobody_can_fake_or_change_the_record(self):
        for role in ("act", "result", "nonsense"):
            self.no("Only the Room", self.say, "Ann", role)
        p = self.say("Ann", "propose", action="a")
        self.no("never started", self.b.finish, p, True, "ok")
        self.no("isn't a proposal", self.b.claim, p - 1, ALL, YOU)
        for sql in ("UPDATE messages SET text = 'nice'", "DELETE FROM messages"):
            with self.assertRaises(sqlite3.IntegrityError):
                self.b.db.execute(sql)

    def test_closed_threads(self):
        p = self.say("Ann", "propose", action="a")
        self.b.set_open(self.t, False)
        self.no("closed", self.say, "Bob", "say")
        self.no("closed", self.b.claim, p, ["Ann"], YOU)
        for bad in (99, None, "1"):
            self.no("no such thread", self.b.thread, bad)
