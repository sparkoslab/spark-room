"""Agents that ask a model: what they send, how a muddled answer is read, and what may leave the house."""
import json
import os
from unittest import mock

from spark_room import safe
from spark_room.agents import Look, ModelAgent, understand

from .pretend import Case, Models, wait

SAY = lambda text, role="say", action="": json.dumps({"role": role, "text": text, "action": action})      # noqa: E731


def agent(url, name="Scout", **kw):
    return {"name": name, "url": url, "model": "small model", "cloud": False, "wait": 5, **kw}


class Answers(Case):
    def test_clear_answers(self):
        want = {"role": "object", "text": "No", "action": ""}
        for text in ('{"role":"object","text":"No"}', '<think>{"role":"agree","text":"hm"}</think>\n```json\n{"role": "object", "text": " No ", "action": null}\n```',
                     'thinking {"a": 1} ...</think>Sure: {"role":"object","text":"No","action":3} done'):
            self.assertEqual(understand(text), want)

    def test_a_muddled_answer_is_never_a_yes(self):
        for text in ("I agree!", '{"role": "agree"}', '{"role":"agree","text":"ok"', '{"role":"AGREE!","text":"ok"}', '["agree"]', '{"role":"agree","text":"a"} {"role":"object","text":"b"}'):
            self.assertEqual(understand(text)["role"], "say", text)
        self.assertIsNone(understand("<think>hm</think>  "))
        self.assertIsNone(understand('{"role":"agree","text":" "}'))

    def look(self):
        return Look("Printer", [{"by": "You", "role": "say", "text": "Broken", "action": None}, {"by": "Bob", "role": "propose", "text": "Restart", "action": "restart"}],
                    {"by": "Bob", "text": "Restart", "action": "restart", "state": "waiting", "why": "Waiting for Scout.", "objections": []}, [{"id": "restart", "name": "Restart it", "risky": True}], ["Scout", "Bob"])

    def test_what_a_model_gets(self):
        m = Models(self, lambda b: SAY("Fine", "agree"))
        with mock.patch.dict(os.environ, {"MY_KEY": "abc"}):
            got = ModelAgent(agent(m.url, brief="Count things.", key_env="MY_KEY")).answer(self.look())
        self.assertEqual(got["role"], "agree")
        self.assertEqual((m.asked[0]["model"], m.asked[0]["stream"], m.heads[0]["Authorization"]), ("small model", False, "Bearer abc"))
        text = json.dumps(m.asked[0]["messages"])
        for part in ("Count things.", "Broken", "Bob proposes [action restart]", "Restart it (risky)", "Answer it: agree, object"):
            self.assertIn(part, text)

    def test_trouble_is_said_plainly(self):
        for reply, words in ((lambda b: (500, "x"), "error 500"), (lambda b: (200, "hello"), "not with the JSON"), (lambda b: (200, "{}"), "empty answer"), (lambda b: "", "empty answer")):
            with self.assertRaisesRegex(safe.NoAnswer, words):
                ModelAgent(agent(Models(self, reply).url)).answer(self.look())
        with self.assertRaisesRegex(safe.NoAnswer, "NOT_THERE is empty"):
            ModelAgent(agent("http://127.0.0.1:9/v1", key_env="NOT_THERE")).answer(self.look())

    def test_the_internet_is_refused_unless_cloud_is_on(self):
        out = [(2, 1, 6, "", ("203.0.113.9", 443))]                     # the name leads outside
        with mock.patch("socket.getaddrinfo", return_value=out), mock.patch("spark_room.safe.is_local", return_value=False), mock.patch("socket.create_connection", side_effect=OSError("no")) as c:
            with self.assertRaises(safe.NotLocal):
                ModelAgent(agent("https://models.example.com/v1")).answer(self.look())
            c.assert_not_called()
            with self.assertRaises(safe.NoAnswer) as e:
                ModelAgent(agent("https://models.example.com/v1", cloud=True)).answer(self.look())
            self.assertNotIsInstance(e.exception, safe.NotLocal)
            c.assert_called_once()


class Talks(Case):
    """Two pretend models in a real Room, over HTTP."""

    def talk(self, scout, guard, **more):
        self.scout, self.guard = Models(self, scout), Models(self, guard)
        ran = self.folder() / "ran"
        self.ran = ran
        py = __import__("sys").executable
        code = "import sys; open(sys.argv[1],'a').write('x'); print('restarted')"
        self.start(settings={"agents": [agent(self.scout.url), agent(self.guard.url, "Guard")], "keeper": {"disk_free_gb": 0},
                             "actions": [{"id": "gentle", "name": "Gentle", "run": [py, "-c", code, str(ran)], "risky": False}, {"id": "hard", "name": "Hard", "run": [py, "-c", code, str(ran)]},
                                         {"id": "bad", "name": "Bad", "run": [py, "-c", "import sys; sys.exit('oh no')"], "risky": False}], **more})
        return self.post("say", {"text": "It broke"})["thread"]

    def room_busy(self, t):
        return t in self.room.busy or t in self.room.waiting

    def test_objection_then_a_better_idea_then_your_go(self):
        ideas = iter([SAY("Restart", "propose", "hard"), SAY("Restart gently", "propose", "hard")])
        views = iter([SAY("Too hard", "object"), SAY("Good", "agree")])
        t = self.talk(lambda b: next(ideas), lambda b: next(views))
        now = wait(lambda: (lambda s: s and s["state"] == "ready" and s)(self.stand(t)), "agreement")
        self.assertEqual((now["risky"], now["runs"]), (True, "Hard"))
        self.assertIn("sys.argv", now["command"])
        self.assertFalse(self.ran.exists())                              # risky: it waits for you
        self.post("go", {"proposal": now["id"]})
        wait(lambda: self.stand(t)["state"] == "done", "done")
        self.assertEqual(self.ran.read_text(), "x")
        self.assertIn("already ran", self.post("go", {"proposal": now["id"]}, 409)["error"])
        self.assertIn("restarted", self.get("thread?id=%d" % t)["messages"][-1]["text"])

    def test_blocked_until_you_overrule(self):
        t = self.talk(lambda b: SAY("Restart", "propose", "hard"), lambda b: SAY("No", "object"), rounds=2)
        wait(lambda: len(self.guard.asked) == 2 and not self.room_busy(t), "two rounds, then it stops")
        now = self.stand(t)
        self.assertEqual(now["state"], "blocked")
        self.assertIn("Guard objects", self.post("go", {"proposal": now["id"]}, 409)["error"])
        for o in now["objections"]:
            self.post("settle", {"objection": o["id"], "text": ""}, 409)
            self.post("settle", {"objection": o["id"], "text": "I checked"})
        self.assertEqual(self.stand(t)["state"], "ready")
        self.assertFalse(self.ran.exists())

    def test_a_safe_action_runs_when_all_agree(self):
        t = self.talk(lambda b: SAY("Gently", "propose", "gentle"), lambda b: SAY("Yes", "agree"))
        wait(lambda: (self.stand(t) or {}).get("state") == "done", "done")
        self.assertEqual(self.ran.read_text(), "x")

    def test_a_failed_action_is_not_tried_again(self):
        t = self.talk(lambda b: SAY("Try", "propose", "bad"), lambda b: SAY("Yes", "agree"))
        wait(lambda: (self.stand(t) or {}).get("state") == "failed", "failed")
        self.assertIn("oh no", self.get("thread?id=%d" % t)["messages"][-1]["text"])
        self.assertEqual(len(self.scout.asked), 1)

    def test_a_silent_agent_blocks(self):
        t = self.talk(lambda b: SAY("Gently", "propose", "gentle"), lambda b: (500, "x"))
        wait(lambda: self.scout.asked and not self.room_busy(t), "the talk ends")
        self.assertEqual(self.stand(t)["why"], "Waiting for Guard.")
        self.assertIn("error 500", self.get("room")["agents"][1]["trouble"])
        self.assertFalse(self.ran.exists())

    def test_made_up_actions_and_loose_votes_are_just_talk(self):
        t = self.talk(lambda b: SAY("Wipe it", "propose", "rm -rf"), lambda b: SAY("Yes", "agree"))
        wait(lambda: self.guard.asked and not self.room_busy(t), "the talk ends")
        got = self.get("thread?id=%d" % t)
        self.assertEqual(([m["role"] for m in got["messages"]], got["stand"]), (["say"] * 3, None))
        self.assertIn("no action called rm -rf", got["messages"][1]["text"])

    def test_a_vote_for_a_replaced_proposal_does_not_count(self):
        def late(b):
            if len(self.guard.asked) == 1:
                self.room.board.post(1, "Scout", "propose", "Something else", action="hard", risky=True)
            return SAY("Yes", "agree") if len(self.guard.asked) == 1 else SAY("No", "object")
        t = self.talk(lambda b: SAY("Gently", "propose", "gentle"), late, rounds=1)
        wait(lambda: self.guard.asked and not self.room_busy(t), "the talk ends")
        self.assertEqual(self.stand(t)["state"], "waiting")
        self.assertFalse(self.ran.exists())
