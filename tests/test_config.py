"""room.yaml: the example, mistakes in plain words, and writing it back."""
import re
from pathlib import Path

from spark_room import config
from spark_room.config import ConfigError, check, dump, parse

from .pretend import Case

ROOT = Path(__file__).resolve().parents[1]
A = {"name": "Scout", "url": "http://localhost:11434/v1", "model": "m"}
ACT = {"name": "Restart it", "run": ["true"]}


class Settings(Case):
    def test_the_example_works(self):
        text = (ROOT / "room.example.yaml").read_text()
        c = check(parse(text))
        self.assertEqual(([a["name"] for a in c["agents"]], [a["risky"] for a in c["actions"]]), (["Scout", "Guard"], [True, False]))
        full = check(parse(re.sub(r"(?m)^#(?=  )", "", text)))                      # with the parts that are commented out
        self.assertEqual([a["cloud"] for a in full["agents"]], [False, False, True])

    def test_defaults(self):
        c = check({})
        self.assertEqual((c["agents"], c["actions"], c["keeper"]["watch"], c["keeper"]["misses"]), ([], [], [], 3))
        self.assertTrue(check({"actions": [ACT]})["actions"][0]["risky"])             # risky unless you say otherwise
        self.assertEqual(check({"actions": [ACT]})["actions"][0]["id"], "restart-it")

    def test_mistakes(self):
        for c, words in (([], "should look like"), ({"agents": {"a": 1}}, "list"), ({"agents": [{"name": 5}]}, "needs a name"), ({"agents": [{**A, "name": "you"}]}, "taken"), ({"agents": [A, {**A, "name": "SCOUT"}]}, "taken"),
                         ({"agents": [{**A, "url": "localhost"}]}, "url"), ({"agents": [{**A, "model": None}]}, "needs a model"), ({"agents": [{**A, "cloud": True}]}, "https"), ({"agents": [{**A, "cloud": "yes"}]}, "true or false"),
                         ({"agents": [{**A, "key": "abc"}]}, "key_env"), ({"agents": [{**A, "wait": -1}]}, "wait"),
                         ({"keeper": []}, None), ({"keeper": [1]}, "keeper"), ({"keeper": {"watch": [{"name": "a"}]}}, "port"), ({"keeper": {"watch": [{"name": "a", "port": 70000}]}}, "from 1 to 65535"),
                         ({"keeper": {"watch": [{"name": "a", "where": "http://x"}]}}, "where"), ({"keeper": {"watch": [{"name": "a", "port": 1}, {"name": "A", "port": 2}]}}, "twice"), ({"keeper": {"every": 0}}, "every"),
                         ({"actions": [{"name": "a", "run": "rm x"}]}, "run is a list"), ({"actions": [{"name": "a", "run": []}]}, "run is a list"), ({"actions": [{**ACT, "risky": "no"}]}, "true or false"), ({"actions": [ACT, ACT]}, "id of its own"),
                         ({"rounds": 0}, "rounds")):
            if words is None:
                check(c)
                continue
            with self.assertRaises(ConfigError, msg=c) as e:
                check(c)
            self.assertIn(words, str(e.exception))
        for text, line in (("a: 1\n\tb: 2", 2), ("a: 1\na: 2", 2), ("agents:\n  - name: x\n   url: y", 3), ("just words", 1)):
            with self.assertRaisesRegex(ConfigError, "line %d" % line):
                parse(text)

    def test_there_and_back(self):
        c = {"agents": [{**A, "brief": 'Says "no" # often: yes', "model": "small model (one)"}], "keeper": {"watch": [{"name": "Tür", "where": "192.168.1.50:5000"}], "disk_free_gb": 7.5}, "actions": [{"name": "a", "run": ["sh", "-c", "echo 'a: b' | wc"]}]}
        self.assertEqual(parse(dump(c)), c)
        f = self.folder() / "x" / "room.yaml"
        config.save(f, c)
        config.save(f, {**c, "rounds": 2})
        self.assertEqual((config.read(f)["rounds"], config.read(f.with_name("room.yaml.bak")), f.stat().st_mode & 0o77), (2, c, 0))

    def test_ports_from_spark_os(self):
        d = self.folder()
        self.assertEqual(dict(config.ports(d))["Printer"], 8331)
        (d / "config.yaml").write_text('version: 1\nshell:\n  port: 18330\nports:\n  spark-printer: 18331\n  spark-security-cams: 18334\n  spark-gps: "x"\n')
        got = dict(config.ports(d))
        self.assertEqual((got["Spark OS"], got["Printer"], got["Cams"], got["GPS"]), (18330, 18331, 18334, 8332))
        (d / "config.yaml").write_text("[broken")
        self.assertEqual(dict(config.ports(d))["Printer"], 8331)
