"""The demo: three agents that play a part, a pretend computer to look after, and pretend actions. No model, no network, nothing saved."""
import time

from .board import KEEPER, YOU

ACTIONS = [("restart-printer", "Restart the printer and its app", True), ("restart-printer-page", "Restart only the Printer page", True),
           ("update-all", "Update every app at once", True), ("update-one-by-one", "Update one app at a time, cameras last", True),
           ("clear-everything", "Clear every cache", True), ("clear-old-downloads", "Clear downloads older than 30 days", False)]
RESULT = {"restart-printer-page": "Done. The Printer page answers on port 8331 again. The print never stopped.", "update-one-by-one": "Done. 5 of 5 apps updated. Each one answered before the next one started.",
          "clear-old-downloads": "Done. 38 GB of old downloads cleared."}

# word that starts it -> what each agent says: Scout's first idea, Guard's objection, Scout's better idea, and the two that agree
SCENES = {
    "printer": {"first": ("restart-printer", "Restart the printer and its app. That clears almost anything."), "helper": "That usually works, and it takes a minute.",
                "guard": "A print is running, at 72%. Restarting the printer would ruin it. I'll agree to anything that leaves the print alone.",
                "better": ("restart-printer-page", "Restart only the page. The printer keeps printing by itself; it doesn't need the page for that."), "helper2": "Good. That takes about five seconds.", "guard2": "The print isn't touched. Fine by me."},
    "update": {"first": ("update-all", "Update every app at once. It is quick, and then it's done."), "helper": "Fine by me. All five have an update.",
               "guard": "Then the cameras are off while everything restarts, and if an update is bad, all of it is. Do them one at a time.",
               "better": ("update-one-by-one", "One app at a time, cameras last. The next one starts only when the one before answers."), "helper2": "Slower, but nothing is ever all down.", "guard2": "Good. If one goes wrong, the rest stay as they are."},
    "disk": {"first": ("clear-everything", "Clear every cache. That gives the most room."), "helper": "It would free about 60 GB.",
             "guard": "The map cache is in there too, and GPS needs it to work without internet.",
             "better": ("clear-old-downloads", "Clear only downloads older than 30 days. The maps stay."), "helper2": "That is still 38 GB.", "guard2": "Those can all be downloaded again. No objection."},
}
WORDS = {"print": "printer", "disk": "disk", "space": "disk", "clean": "disk", "clear": "disk", "update": "update", "upgrade": "update"}
HELP = 'This is the demo, so I only play a part. Try "update the apps", "free up disk space" or "restart the printer". With a real model connected I would answer this myself.'


class Actor:
    cloud, trouble = False, ""

    def __init__(self, name, part, about, pace):
        self.name, self.part, self.about, self.pace = name, part, about, pace

    def answer(self, look):
        said = self.think(look)
        if said:
            time.sleep(1.1 * self.pace)
        return said

    def think(self, look):
        asked = next((m for m in reversed(look.messages) if m["by"] in (YOU, KEEPER)), look.messages[0])
        words = (look.title + " " + asked["text"]).lower()
        scene = SCENES.get(next((s for w, s in WORDS.items() if w in words), ""))
        now = look.stand if look.stand and look.stand["state"] in ("blocked", "waiting", "ready", "agreed") else None
        mine = next((v["is"] for v in now["voices"] if v["by"] == self.name), "waiting") if now else ""
        better = bool(now and scene and now["action"] == scene["better"][0])
        last = look.messages[-1]
        if self.part == "scout":
            if scene and (not now and last["by"] in (YOU, KEEPER) or now and now["objections"] and not better):
                action, text = scene["better" if now else "first"]
                return {"role": "propose", "text": text, "action": action}
            return {"role": "say", "text": HELP, "action": ""} if last["by"] == YOU and not last["settles"] else None
        if not scene or not now or now["by"] == self.name:
            return None
        if self.part == "guard" and not better:
            return None if mine in ("object", "settled") else {"role": "object", "text": scene["guard"], "action": ""}
        return None if mine == "agree" else {"role": "agree", "text": scene[self.part + ("2" if better else "")], "action": ""}


class PretendEyes:
    """A made-up computer. Its Printer page falls over a few seconds after the start, until somebody restarts it."""

    def __init__(self, pace):
        self.breaks, self.fixed = time.time() + 4 * pace, False

    def service(self, w):
        return w["name"] != "Printer" or self.fixed or time.time() < self.breaks

    def disk(self):
        return 214.0, 500.0

    def memory(self):
        return "ok", 46


class Demo:
    def __init__(self, pace=1.0):
        self.pace, self.eyes = pace, PretendEyes(pace)
        self.modules = [{"name": n, "port": p} for n, p in (("Printer", 8331), ("Cams", 8334), ("Orders", 8333), ("GPS", 8332), ("Home", 8335))]
        self.engines = [{"name": "Ollama", "url": "http://localhost:11434/v1", "models": ["example-model", "example-model-small"]}]
        self.cast = [("Scout", "scout", "Suggests a fix"), ("Helper", "helper", "Looks for the simple way"), ("Guard", "guard", "Looks for what could go wrong")]
        self.settings = {"agents": [{"name": n, "url": "http://localhost:11434/v1", "model": "example-model", "brief": about + "."} for n, _, about in self.cast],
                         "keeper": {"watch": [dict(m) for m in self.modules], "every": 1, "misses": 2},
                         "actions": [{"id": i, "name": n, "run": ["pretend"], "risky": r} for i, n, r in ACTIONS]}

    def agents(self):
        return [Actor(n, part, about, self.pace) for n, part, about in self.cast]

    def run(self, action):
        time.sleep(2 * self.pace)
        if action["id"].startswith("restart-printer"):
            self.eyes.fixed = True
        return True, RESULT.get(action["id"], "Done.")

    def fill(self, board):
        """Two threads from before you came in: one that is finished, one that is stuck on an objection."""
        now = time.time()
        for title, scene, by, text, ended, start in (("The disk is almost full", "disk", KEEPER, "8.6 GB of 500 GB is free. Below 10 GB, updates and apps start to fail.", True, now - 7500),
                                                     ("Can we update all the apps tonight?", "update", YOU, "Can we update all the apps tonight?", False, now - 1500)):
            s, names = SCENES[scene], [c[0] for c in self.cast]
            t = board.start(by, title, text, at=start)
            risky = {i: r for i, _, r in ACTIONS}
            board.post(t, "Scout", "propose", s["first"][1], action=s["first"][0], risky=risky[s["first"][0]], at=start + 6)
            board.post(t, "Helper", "agree", s["helper"], at=start + 11)
            board.post(t, "Guard", "object", s["guard"], at=start + 19)
            if ended:
                p = board.post(t, "Scout", "propose", s["better"][1], action=s["better"][0], risky=False, at=start + 27)
                board.post(t, "Helper", "agree", s["helper2"], at=start + 31)
                board.post(t, "Guard", "agree", s["guard2"], at=start + 38)
                board.claim(p, names, "Room", at=start + 39)
                board.finish(p, True, RESULT[s["better"][0]], at=start + 55)
                board.post(t, KEEPER, "say", "There is room again: 46.6 GB is free. It took 1 minute.", at=start + 70)
                board.set_open(t, False)
