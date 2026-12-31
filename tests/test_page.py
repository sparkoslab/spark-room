"""The real page in a hidden browser. Needs `pip install playwright` and `playwright install chromium`; skipped without them."""
import threading
import unittest

from spark_room import config

from .pretend import Case, Models, wait

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


@unittest.skipUnless(sync_playwright, "playwright is not installed")
class Page(Case):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(args=["--mute-audio"])

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def open(self, size=(1280, 800), **kw):
        self.start(**kw)
        self.url, self.bad = "http://localhost:%d" % self.port, []
        ctx = self.browser.new_context(viewport={"width": size[0], "height": size[1]})
        self.addCleanup(ctx.close)
        p = ctx.new_page()
        p.on("pageerror", lambda e: self.bad.append(str(e)))
        p.on("console", lambda m: self.bad.append(m.text) if m.type == "error" else None)
        p.on("request", lambda r: self.bad.append("OUTSIDE " + r.url) if r.url.startswith("http") and not r.url.startswith(self.url) else None)
        p.goto(self.url)
        p.wait_for_selector("#where:not([hidden])")
        return p

    def test_keeper_to_go_ahead(self):
        p = self.open(demo=True, pace=.05)
        p.click("text=Printer stopped answering")
        p.click("[data-go]:not([disabled])")
        p.wait_for_selector("[data-role=result]")
        p.wait_for_selector("text=Printer answers again")
        self.assertEqual(p.locator("#health .bad").count(), 0)
        self.assertEqual(self.bad, [])

    def test_blocked_and_overruled(self):
        p = self.open(demo=True)
        p.click("text=Can we update")
        p.wait_for_selector("[data-voice=object]")
        self.assertTrue(p.locator("[data-go]").is_disabled())
        p.click("[data-settle]")
        p.fill("#why", "Nobody is home <b>tonight</b>")
        p.click("dialog button.danger")
        p.wait_for_selector("[data-voice=settled]")
        p.wait_for_selector("text=Nobody is home <b>tonight</b>")
        self.assertEqual(self.bad, [])

    def test_a_new_thread(self):
        p = self.open(demo=True)
        p.click("[data-new]")
        p.fill("#text", "Free up disk space")
        p.keyboard.press("Enter")
        p.wait_for_selector("[data-role=result]")
        self.assertEqual(p.locator("#head h2").text_content(), "Free up disk space")
        self.assertEqual(self.bad, [])

    def test_setup_from_nothing(self):
        p, m = self.open(), Models(self)
        p.click("[data-setup]")
        p.fill("#url", "127.0.0.1:%d" % m.port)
        p.click("[data-find]")
        p.wait_for_selector(".cards .pill.ok")
        p.click("[data-more]")
        p.fill("[data-f=name]", "Watson")
        p.select_option("[data-f=model]", m.url + " small model")
        p.fill("#wname", "Bridge")
        p.fill("#wwhere", "http://127.0.0.1:%d/" % m.port)
        p.click("[data-add]")
        p.click("[data-save]")
        p.wait_for_selector("text=Saved")
        c = config.read(self.dir / "room.yaml")
        self.assertEqual([(a["name"], a["url"], a["model"]) for a in c["agents"]], [("Watson", m.url, "small model")])
        self.assertIn({"name": "Bridge", "where": "127.0.0.1:%d" % m.port}, c["keeper"]["watch"])
        p.fill("#text", "Hi")
        p.click("#write button")
        p.wait_for_selector("text=Hello.")
        wait(lambda: self.get("room")["keeper"]["services"], "watching")
        self.assertEqual(self.bad, [])

    def test_a_late_search_leaves_your_typing_alone(self):
        p, m = self.open(), Models(self)
        slow = threading.Event()
        real = self.room.find
        self.site.routes[("POST", "/api/setup/find")] = lambda r: (r.body.get("url") or slow.wait(10)) and real(r)
        p.click("[data-setup]")
        p.fill("#url", "127.0.0.1:%d" % m.port)
        p.click("[data-find]")
        p.wait_for_selector(".cards .pill.ok")
        p.click("[data-more]")
        p.fill("#wname", "Half a na")
        p.focus("[data-f=name]")
        with p.expect_response("**/api/setup/find"):
            slow.set()
        p.keyboard.type("X")
        p.wait_for_timeout(100)
        self.assertEqual((p.input_value("#wname"), p.input_value("[data-f=name]"), p.locator("[data-f=model] option").count()), ("Half a na", "XScout", 3))
        self.assertEqual(self.bad, [])

    def test_a_phone(self):
        p = self.open((390, 844), demo=True)
        p.click("text=Can we update")
        p.wait_for_selector("[data-settle]")
        self.assertFalse(p.locator("#list").is_visible())
        p.click("[data-back]")
        p.wait_for_selector("[data-new]")
        for where in (None, "#setup"):
            if where:
                p.click(where)
                p.wait_for_selector(".cards")
            self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 390)
        self.assertEqual(self.bad, [])
