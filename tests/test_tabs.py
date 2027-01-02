"""Every thread, a new one and Setup have their own address, so a refresh, Back, Forward and a shared link keep your place. In Chromium, Firefox
and WebKit, as a phone and as a desktop; a browser that Playwright hasn't installed is skipped."""
import unittest

from .pretend import Case

try:
    from playwright.sync_api import Error, sync_playwright
except ImportError:
    sync_playwright = None

SIZES = ((390, 844), (1280, 800))


@unittest.skipUnless(sync_playwright, "playwright is not installed")
class Tabs(Case):
    def shown(self, p, what):
        if what == "setup":
            return p.wait_for_selector("#set:not([hidden]) [data-done]")
        p.wait_for_selector("#head h2:text-is('%s')" % (what if isinstance(what, str) else self.names[what]))

    def refresh(self, p):
        with p.expect_navigation():
            p.evaluate("location.reload()")                  # the page's own refresh: Playwright's adds a step in Firefox

    def walk(self, p, url, phone):
        bad = []
        p.on("pageerror", lambda e: bad.append(str(e)))
        p.goto(url)
        p.wait_for_selector("#where:not([hidden])")
        self.names = {t["id"]: t["title"] for t in self.room.view()["threads"]}
        a, b = list(self.names)[:2]
        for press, address, what in (("[data-open='%d']" % a, a, a), ("[data-open='%d']" % b, b, b), ("[data-new]", "new", "New thread"), ("#setup", "setup", "setup")):
            if phone and what in (b, "New thread"):
                p.click("[data-back]")
                self.assertEqual(p.url, url + "/")
            p.click(press)
            self.shown(p, what)
            self.assertEqual(p.url, "%s/#%s" % (url, address))
            self.refresh(p)
            self.shown(p, what)
        p.go_back()
        self.shown(p, "New thread")
        for _ in range(1 + phone):
            p.go_back()
        self.shown(p, b)
        for _ in range(1 + phone):
            p.go_back()
        self.shown(p, a)
        for _ in range(1 + phone):
            p.go_forward()
        self.shown(p, b)
        for address, what in ((a, a), ("setup", "setup"), ("new", "New thread")):
            p.goto("about:blank")
            p.goto("%s/#%s" % (url, address))
            self.shown(p, what)
        p.goto("about:blank")
        p.goto(url + "/#99999")                              # a thread that isn't there is the front page
        p.wait_for_selector("#list" if phone else "#head h2")
        self.assertEqual(bad, [])

    def test_refresh_back_forward_and_links(self):
        self.start(demo=True)
        with sync_playwright() as pw:
            for name in ("chromium", "firefox", "webkit"):
                with self.subTest(browser=name):
                    try:
                        browser = getattr(pw, name).launch()
                    except Error as e:
                        self.skipTest("no %s: %s" % (name, str(e)[:80]))
                    self.addCleanup(lambda b=browser: b.is_connected() and b.close())
                    for width, height in SIZES:
                        with self.subTest(browser=name, width=width):
                            p = browser.new_page(viewport={"width": width, "height": height})
                            p.set_default_timeout(10000)
                            self.walk(p, "http://localhost:%d" % self.port, width < 760)
                            p.context.close()
                    browser.close()


if __name__ == "__main__":
    unittest.main()
