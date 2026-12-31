"""room.yaml: reading, checking and writing it. No package needed.

This reads the plain part of YAML that a settings file uses: names, values, lists and comments, indented with spaces. Anything fancier
gets an error with the line number instead of a guess. What it writes is ordinary YAML that any other YAML reader understands."""
import json
import os
import re
import shutil
from pathlib import Path

TOP = """# Spark Room settings. The app writes this file when you use Setup, and you can edit it by hand while the app is stopped.
# Comments you add yourself are lost the next time the app saves. The version before that is always in room.yaml.bak.
"""


class ConfigError(Exception):
    pass


# ---- reading ----
def uncomment(s):
    quote, i = "", 0
    while i < len(s):
        c = s[i]
        if quote:
            if c == "\\" and quote == '"':
                i += 1
            elif c == quote:
                quote = ""
        elif c in "\"'" and (i == 0 or s[i - 1] in " :-[{,"):
            quote = c
        elif c == "#" and (i == 0 or s[i - 1] == " "):
            return s[:i]
        i += 1
    return s


def scalar(s, n):
    if s[0] in '"[{':
        try:
            return json.loads(s)
        except ValueError:
            raise ConfigError("line %d: can't read %s" % (n, s)) from None
    if s[0] == "'":
        if len(s) < 2 or s[-1] != "'":
            raise ConfigError("line %d: a quote is missing" % n)
        return s[1:-1].replace("''", "'")
    if s[0] in "|>&*!%@`" or s.startswith(("- ", "? ")):
        raise ConfigError("line %d: put this value in quotes" % n)
    if s in ("true", "false", "null", "~"):
        return {"true": True, "false": False}.get(s)
    if re.fullmatch(r"-?(0|[1-9]\d*)", s):
        return int(s)
    if re.fullmatch(r"-?\d+\.\d+", s):
        return float(s)
    return s


PAIR = re.compile(r"""("(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|[^\s"'\-\[{#][^:]*?|-[^\s:][^:]*?)\s*:(?:\s+(.*))?$""")


def parse(text):
    lines = []
    for n, raw in enumerate(text.lstrip("\ufeff").splitlines(), 1):
        s = uncomment(raw).rstrip()
        if not s.strip() or s == "---":
            continue
        lead = s[:len(s) - len(s.lstrip())]
        if "\t" in lead:
            raise ConfigError("line %d: indent with spaces, not tabs" % n)
        lines.append((len(lead), s.strip(), n))
    if not lines:
        return {}
    value, rest = block(lines, 0, lines[0][0])
    if rest < len(lines):
        raise ConfigError("line %d: the indentation doesn't line up" % lines[rest][2])
    return value


def block(lines, i, indent):
    """The list or the group of names that starts at line i. Returns it and the first line after it."""
    if lines[i][1] == "-" or lines[i][1].startswith("- "):
        out = []
        while i < len(lines) and lines[i][0] == indent and (lines[i][1] == "-" or lines[i][1].startswith("- ")):
            _, s, n = lines[i]
            item = s[1:].strip()
            if not item:
                if i + 1 < len(lines) and lines[i + 1][0] > indent:
                    value, i = block(lines, i + 1, lines[i + 1][0])
                else:
                    value, i = None, i + 1
            elif item[0] not in "[{" and PAIR.match(item):     # "- name: x": a group whose first line shares the dash's line
                inner = indent + len(s) - len(item)
                lines[i] = (inner, item, n)
                value, i = block(lines, i, inner)
            else:
                value, i = scalar(item, n), i + 1
            out.append(value)
        return out, i
    out = {}
    while i < len(lines) and lines[i][0] == indent:
        _, s, n = lines[i]
        m = PAIR.match(s)
        if not m:
            raise ConfigError('line %d: expected "name: value"' % n)
        key = m.group(1) if m.group(1)[0] not in "\"'" else scalar(m.group(1), n)
        if key in out:
            raise ConfigError('line %d: "%s" is there twice' % (n, key))
        if m.group(2):
            out[key], i = scalar(m.group(2).strip(), n), i + 1
            continue
        i += 1
        deeper = i < len(lines) and (lines[i][0] > indent or lines[i][0] == indent and lines[i][1].startswith("- "))
        if deeper:
            out[key], i = block(lines, i, lines[i][0])
        else:
            out[key] = None
    return out, i


# ---- writing ----
def dump(value, indent=0):
    pad, out = "  " * indent, []
    name = lambda k: k if re.fullmatch(r"[A-Za-z_]\w*", k) and k.lower() not in ("true", "false", "null", "yes", "no", "on", "off", "y", "n") else quote(k)      # noqa: E731
    pairs = value.items() if isinstance(value, dict) else [(None, v) for v in value]
    for k, v in pairs:
        head = pad + ("- " if k is None else name(k) + ":")
        if isinstance(v, (dict, list)) and v:
            inner = dump(v, indent + 1)
            out.append(head + inner[len(pad) + 2:] if k is None else head + "\n" + inner)
        else:
            out.append(head + (" " if k is not None else "") + (quote(v) if isinstance(v, str) else json.dumps(v)) + "\n")
    return "".join(out)


def quote(s):
    """JSON's quoting is also YAML's, as long as the few characters YAML doesn't allow are escaped."""
    return re.sub("[\x7f-\x9f\u2028\u2029\ufeff\ufffe\uffff\ud800-\udfff]", lambda m: "\\u%04x" % ord(m.group()), json.dumps(s, ensure_ascii=False))


def write(path, text):
    """All or nothing, readable only by you. The file before this one is kept as .bak."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    new = path.with_name(path.name + ".new")
    with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    if path.exists():
        shutil.copy2(path, path.with_name(path.name + ".bak"))
    os.replace(new, path)


# ---- the settings themselves ----
MODULES = [("Spark OS", 8330), ("Auto", 8321), ("Printer", 8331), ("GPS", 8332), ("Orders", 8333), ("Cams", 8334), ("Home", 8335), ("Voice", 8336)]
RESERVED = ("you", "keeper", "room")
ROUNDS = 4            # times around the table per message. Agents that still disagree by then go in circles, so it becomes your call
EVERY = 30            # seconds between two looks of the Keeper
MISSES = 3            # looks in a row that must fail before it speaks up, so an app that restarts by itself makes no noise
DISK_FREE_GB = 10     # below this, system updates and databases start to fail
WAIT = 300            # seconds a model may take for one answer. A large one on a small computer needs minutes


def _list(c, name):
    v = c.get(name) or []
    if not isinstance(v, list) or not all(isinstance(x, dict) for x in v):
        raise ConfigError("%s: should be a list, each entry starting with a dash" % name)
    return v


def _name(d, what, i):
    if not isinstance(d.get("name"), str) or not d["name"].strip():
        raise ConfigError("%s %d needs a name (in quotes if it is a number)" % (what, i))
    return d["name"].strip()


def _number(v, name, least, most=None):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v < least or (most is not None and v > most):
        raise ConfigError("%s should be a number%s" % (name, " from %s to %s" % (least, most) if most is not None else ", %s or more" % least))
    return v


def check(c):
    """The settings, tidied and complete. Raises ConfigError in words that say which entry is wrong."""
    if not isinstance(c, dict):
        raise ConfigError("room.yaml should look like room.example.yaml")
    agents, seen = [], set()
    for i, a in enumerate(_list(c, "agents"), 1):
        name = _name(a, "agent", i)
        if name.lower() in RESERVED or name.lower() in seen:
            raise ConfigError('the agent name "%s" is taken' % name)
        seen.add(name.lower())
        url = a.get("url")
        if not isinstance(url, str) or not re.match(r"https?://[^\s/]", url):
            raise ConfigError('"%s": url should look like http://localhost:11434/v1' % name)
        cloud = a.get("cloud") or False
        if not isinstance(cloud, bool):
            raise ConfigError('"%s": cloud is true or false' % name)
        if cloud and not url.startswith("https://"):
            raise ConfigError('"%s": a cloud address starts with https://' % name)
        if a.get("key"):
            raise ConfigError('"%s": don\'t put the key in this file. Put it in an environment variable and its name in key_env' % name)
        for k in ("model", "key_env", "brief"):
            if a.get(k) is not None and not isinstance(a[k], str):
                raise ConfigError('"%s": %s should be text (use quotes)' % (name, k))
        if not a.get("model"):
            raise ConfigError('"%s" needs a model' % name)
        agents.append({**a, "name": name, "url": url.rstrip("/"), "cloud": cloud, "wait": _number(a.get("wait") or WAIT, '"%s": wait' % name, 1)})
    k = c.get("keeper") or {}
    if not isinstance(k, dict):
        raise ConfigError("keeper: should hold watch, disk_free_gb, every and misses")
    watch, seen = [], set()
    for i, w in enumerate(_list(k, "watch"), 1):
        name = _name(w, "keeper: watch: entry", i)
        if name.lower() in seen:
            raise ConfigError('the Keeper watches "%s" twice' % name)
        seen.add(name.lower())
        if w.get("where") is not None:
            if not isinstance(w["where"], str) or not re.fullmatch(r"(\[[0-9A-Fa-f:.]+\]|[^\s:/\[\]]+):\d{1,5}", w["where"]) or not 0 < int(w["where"].rsplit(":", 1)[1]) < 65536:
                raise ConfigError('"%s": where should look like 192.168.1.50:5000' % name)
            watch.append({"name": name, "where": w["where"]})
        else:
            watch.append({"name": name, "port": int(_number(w.get("port"), '"%s": port' % name, 1, 65535))})
    keeper = {"watch": watch, "disk_free_gb": _number(k.get("disk_free_gb", DISK_FREE_GB), "keeper: disk_free_gb", 0), "every": _number(k.get("every", EVERY), "keeper: every", 1),
              "misses": int(_number(k.get("misses", MISSES), "keeper: misses", 1))}
    actions, seen = [], set()
    for i, a in enumerate(_list(c, "actions"), 1):
        name = _name(a, "action", i)
        id = a.get("id") or re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
        if not isinstance(id, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", id) or id in seen:
            raise ConfigError('action "%s" needs an id of its own: small letters, digits and dashes' % name)
        seen.add(id)
        run = a.get("run")
        if not isinstance(run, list) or not run or not all(isinstance(x, str) for x in run) or not run[0]:
            raise ConfigError('action "%s": run is a list, like ["systemctl", "--user", "restart", "my-app"]' % name)
        if not isinstance(a.get("risky", True), bool):
            raise ConfigError('action "%s": risky is true or false' % name)
        out = {"id": id, "name": name, "run": run, "risky": a.get("risky", True)}
        if a.get("seconds") is not None:
            out["seconds"] = _number(a["seconds"], 'action "%s": seconds' % name, 1)
        actions.append(out)
    return {"agents": agents, "keeper": keeper, "actions": actions, "rounds": int(_number(c.get("rounds", ROUNDS), "rounds", 1))}


def read(path):
    """The file as it is, before `check`. Empty when there is none."""
    path = Path(path)
    if not path.exists():
        return {}
    try:
        c = parse(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, OSError):
        raise ConfigError("%s can't be read as text" % path) from None
    if not isinstance(c, dict):
        raise ConfigError("room.yaml should look like room.example.yaml")
    return c


def save(path, c):
    write(path, TOP + dump({k: v for k, v in c.items() if v not in (None, {}, [])}))


def ports(folder):
    """The Spark OS Lab apps and their ports, with the changes you made in Spark OS's own config.yaml."""
    try:
        c = parse((Path(folder) / "config.yaml").read_text(encoding="utf-8"))
        own, shell = c.get("ports") or {}, c.get("shell") or {}
        changed = {k: v for k, v in {**own, "spark-os": shell.get("port")}.items() if isinstance(v, int) and not isinstance(v, bool) and 0 < v < 65536}
    except (OSError, ValueError, AttributeError, TypeError, ConfigError):
        changed = {}
    return [(n, changed.get({"Cams": "spark-security-cams"}.get(n, "spark-" + n.lower().replace("spark ", "")), p)) for n, p in MODULES]
