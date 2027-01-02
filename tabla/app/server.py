"""Tabla — small HTTP backend for the Home Assistant app (ingress)."""
import copy
import io
import json
import os
import re
import shutil
import threading
import time
import urllib.request
import zipfile
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

APP = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("TABLA_DATA", "/data")
DB = os.path.join(DATA_DIR, "tabla.json")
HIST = os.path.join(DATA_DIR, "history.jsonl")
HOUSE = os.path.join(DATA_DIR, "house.json")
def _token():
    """SUPERVISOR_TOKEN from the environment, or from s6-overlay's saved container environment."""
    for k in ("SUPERVISOR_TOKEN", "HASSIO_TOKEN"):
        if os.environ.get(k):
            return os.environ[k]
        try:
            with open("/run/s6/container_environment/" + k, encoding="utf-8") as f:
                v = f.read().strip()
            if v:
                return v
        except OSError:
            pass
    return ""


TOKEN = _token()
HA = "http://supervisor/core/api"
PORT = 8099
DOMAINS = ("light", "switch", "binary_sensor", "input_boolean", "fan", "climate", "cover", "valve", "sensor")
CORE_FIELDS = ("note", "note2", "en", "kind", "room", "device", "relay", "entity", "status", "comment", "bridge", "volt", "in", "goes", "col")
BOX_FIELDS = ("type", "name", "room", "location", "clemas", "sockets", "entity", "note", "status", "lsh")
BOX_KEYS = ["id", "type", "name", "room", "location", "clemas", "sockets", "entity", "note", "status", "clema list", "lands", "switches", "lsh", "parts"]
OUT_KEYS = ("id", "name", "kind", "to", "target", "room", "location", "from", "entity", "status", "note", "ctype")
KINDS = {"кутија": "box", "прекинувач": "switch", "приклучница": "socket", "светилка": "light", "уред": "device"}  # stored: shown
POINTS = tuple(KINDS)


def term_text(n):
    """Low-voltage terminals are stored as negative numbers: -3 is V3."""
    return f"V{-n}" if isinstance(n, int) and n < 0 else n


def core_name(c):
    """Name in logs: a low-voltage terminal goes by its voltage."""
    return f"{c['rail']} · {c['volt']}" if c["term"] < 0 and c.get("volt") else f"{c['rail']}-{term_text(c['term'])}"


def term_parse(v):
    t = str(v).strip()
    return -int(t[1:]) if t[:1] in "VvВв" else int(v)


def lv_group(data, c):
    """Low-voltage terminals bridged with c (same rail and bridge tag), c included."""
    if c["term"] > 0:
        return [c]
    return [x for x in data["cores"] if x is c or (c.get("bridge") and x["term"] < 0 and x["rail"] == c["rail"] and x.get("bridge") == c["bridge"])]


def set_bridge(data, was, name, cores):
    """Make `cores` the whole bridge `name`; `was` is the bridge being edited (or ""). Fewer than two terminals: no bridge.
    Low-voltage terminals on it share voltage and supply: the most common voltage wins.
    A terminal moved here from a bridge that stays takes over the values of its new bridge."""
    if len(cores) < 2:
        cores = []
    elif not name:
        raise ValueError("A bridge needs a name")
    if cores and any(x.get("bridge") == name and x not in cores for x in data["cores"]) and name != was:
        raise ValueError(f"There is already a bridge {name}")
    left = {x.get("bridge") for x in cores} - {"", None, was, name}
    stay = {x.get("bridge") for x in data["cores"] if x not in cores} & left
    pool = [x for x in cores if x["term"] < 0 and x.get("bridge") not in stay]
    for x in data["cores"]:
        if was and x.get("bridge") == was and x not in cores:
            x["bridge"] = ""
    for x in cores:
        x["bridge"] = name
    for tag in left:  # a bridge that lost all but one terminal is gone
        rest = [x for x in data["cores"] if x.get("bridge") == tag]
        if len(rest) == 1:
            rest[0]["bridge"] = ""
    low = [x for x in cores if x["term"] < 0]
    top = lambda vals: max(vals, key=vals.count) if vals else ""
    pool = pool or low
    volt = top([x["volt"] for x in pool if x.get("volt")])
    feed = top([x["in"] for x in pool if x.get("in") and x.get("volt", "") in ("", volt)])
    for x in low:
        x["volt"], x["in"] = volt, feed


GOES = ("goes", "goes2", "goes3", "goes4")
FREE = "x:free"  # "Free · not used": an empty slot in any link field


# ---- single relay boards ("Relay 3 · Top", sticker 3T) ----
# Each contact field holds tokens; <contact>d is its direction, "in" (fed by) or "out" (goes to).
# The board owns its links. The other end (a device or a low-voltage terminal) carries a matching "d:<board>/<pin>".
CONTACTS = ("com", "no", "nc")
PINS = {"com": "COM", "no": "NO", "nc": "NC", "v5": "5V", "sw": "IN", "gx": "GND", "pp": "PWR+", "pn": "PWR−"}


def toks(v):
    return [t for t in str(v or "").split("|") if t]


def is_board(d):
    return d.get("kind") == "board"


def by_id(data, i):
    return next((x for x in data["devices"] if x["id"] == i), None)


def pin_dir(b, pin):
    return b.get(pin + "d") or ("in" if pin not in ("no", "nc") else "out")


def board_pin(data, tok):
    """(board, pin) for 'd:<board>/<pin>'; pin is '' when only the board is named; None for any other token."""
    if not tok.startswith("d:"):
        return None
    i, _, pin = tok[2:].partition("/")
    d = by_id(data, i)
    return (d, pin if pin in PINS else "") if d and is_board(d) else None


def pin_name(b, pin):
    return f"{b['label']} · {PINS[pin]}"


def sg_map(d):
    return dict(x.split("=", 1) for x in str(d.get("sg") or "").split("\n") if "=" in x)


def slots(x):
    """Link lists of a device or low-voltage terminal that can point at a board: {(field, screw): tokens}."""
    if "term" in x:
        return {("goes", ""): toks(x.get("goes"))}
    r = {(f, ""): toks(x.get(f)) for f in GOES + ("in",)}
    if x.get("kind") == "dist":
        r.update({("sg", k): toks(v) for k, v in sg_map(x).items()})
    return r


def set_slot(x, slot, ts):
    f, k = slot
    if f != "sg":
        x[f] = "|".join(ts)
        return
    m = sg_map(x)
    m[k] = "|".join(ts)
    x["sg"] = "\n".join(f"{a}={v}" for a, v in sorted(m.items(), key=lambda i: [int(n) for n in i[0].split("/")]) if v)


def far_end(data, b, pin, tok):
    """(object, slot) that must carry the matching token for a link stored on board b, or None."""
    out = pin_dir(b, pin) == "out"
    if tok.startswith("t:"):
        rail, _, n = tok[2:].partition(":")
        c = None if out or not n.startswith("-") else next((c for c in data["cores"] if c["rail"] == rail and str(c["term"]) == n), None)
        return (c, ("goes", "")) if c else None
    if not tok.startswith("d:"):
        return None
    ref = tok[2:].split("/")
    x = by_id(data, ref[0])
    if not x or is_board(x):
        return None
    if x.get("kind") == "dist" and len(ref) == 3:
        return x, ("sg", f"{ref[1]}/{ref[2]}")
    if out:
        return x, ("in", "")
    if x.get("kind") == "dist":
        return None
    return x, (GOES[int(ref[1]) - 1] if len(ref) > 1 and x.get("group") == "breaker" else "goes", "")


def near_ref(x, slot):
    """Token a board stores for a link that is written in this slot of x."""
    if "term" in x:
        return f"t:{x['rail']}:{x['term']}"
    f, k = slot
    if f == "sg":
        return f"d:{x['id']}/{k}"
    if f != "in" and x.get("group") == "breaker" and int(x.get("poles") or 1) > 1:
        return f"d:{x['id']}/{GOES.index(f) + 1}"
    return "d:" + x["id"]


def attach(b, pin, tok, way):
    """Add tok to a board pin from the other side. An empty contact takes the direction that is needed."""
    cur = [t for t in toks(b.get(pin)) if t != FREE]
    if pin in CONTACTS:
        if way and way != pin_dir(b, pin):
            if cur:
                raise ValueError(f"{pin_name(b, pin)} is set to “{'goes to' if way == 'in' else 'fed by'}”. Change it on the board first.")
            b[pin + "d"] = way
    elif way == "out" or not tok.startswith("t:"):
        raise ValueError(f"{pin_name(b, pin)} links only to a terminal")
    elif cur and cur != [tok]:
        raise ValueError(f"{pin_name(b, pin)} already has a terminal. Change it on the board.")
    if tok not in cur:
        b[pin] = "|".join(cur + [tok])


def check_link(data, b, pin, tok):
    if tok.startswith("t:"):
        rail, _, n = tok[2:].partition(":")
        if not any(c["rail"] == rail and str(c["term"]) == n for c in data["cores"]):
            raise ValueError("no such terminal")
    if pin not in CONTACTS:
        if not tok.startswith("t:") and tok != FREE:
            raise ValueError(f"{pin_name(b, pin)} links only to a terminal")
        return
    if not tok.startswith("d:"):
        return
    ref = tok[2:].split("/")
    x = by_id(data, ref[0])
    if not x:
        raise ValueError("no such device: " + ref[0])
    if x is b:
        raise ValueError("a board cannot link to itself")
    nums = [int(n) for n in ref[1:] if n.isdigit()]
    if is_board(x):
        if len(ref) < 2 or ref[1] not in CONTACTS:
            raise ValueError(f"Choose COM, NO or NC of {x['label']}")
    elif x.get("kind") == "dist":
        if (pin_dir(b, pin) == "in" or nums) and (len(nums) != 2 or not 1 <= nums[0] <= int(x.get("bars") or 4) or not 1 <= nums[1] <= int(x.get("screws") or 9)):
            raise ValueError("Choose a screw of the distribution block")
    elif x.get("group") == "breaker":
        poles = min(int(x.get("poles") or 1), 4)
        if (nums and not 1 <= nums[0] <= poles) or (not nums and poles > 1 and pin_dir(b, pin) == "in"):
            raise ValueError(f"Choose the pole of {x.get('label') or x['id']}")


def project(data):
    """Make every far end carry exactly the board links that the boards hold; other tokens stay as they are."""
    want = {}
    for b in data["devices"]:
        if is_board(b):
            for pin in PINS:
                for t in toks(b.get(pin)):
                    e = far_end(data, b, pin, t)
                    if e:
                        want.setdefault(id(e[0]), {}).setdefault(e[1], []).append(f"d:{b['id']}/{pin}")
    for x in [d for d in data["devices"] if not is_board(d)] + [c for c in data["cores"] if c["term"] < 0]:
        w, have = want.get(id(x), {}), slots(x)
        for slot in list(have) + [k for k in w if k not in have]:
            cur, need = have.get(slot, []), w.get(slot, [])
            new = [t for t in cur if t in need or not (t.startswith("d:") and t.partition("/")[2] in PINS)]
            new += [t for t in need if t not in new]
            if new != cur:
                set_slot(x, slot, new)


def relink(data, old, who):
    """After an edit of one device or terminal: carry its board links to the other ends. Returns the other objects changed."""
    same = lambda a, b: a["id"] == b["id"] if "id" in a else (a["rail"], a["term"]) == (b["rail"], b["term"])
    was = next(x for x in old["cores" if "term" in who else "devices"] if same(x, who))
    if is_board(who):
        for pin in PINS:
            a, b = toks(was.get(pin)), toks(who.get(pin))
            turned = pin_dir(was, pin) != pin_dir(who, pin)
            back = f"d:{who['id']}/{pin}"
            if pin not in CONTACTS and len(b) > 1:
                raise ValueError(f"{pin_name(who, pin)} takes one terminal")
            for t in a:
                e = board_pin(data, t)
                if e and e[1] and (turned or t not in b):
                    e[0][e[1]] = "|".join(x for x in toks(e[0].get(e[1])) if x != back)
            for t in b:
                if turned or t not in a:
                    check_link(data, who, pin, t)
                    e = board_pin(data, t)
                    if e:
                        attach(e[0], e[1], back, "out" if pin_dir(who, pin) == "in" else "in")
    else:
        a, b = slots(was), slots(who)
        for slot in a:
            for t in a[slot]:
                e = board_pin(data, t)
                if e and e[1] and t not in b.get(slot, []):
                    keep = [x for x in toks(e[0].get(e[1])) if (lambda f: not f or f[0] is not who or f[1] != slot)(far_end(data, e[0], e[1], x))]
                    e[0][e[1]] = "|".join(keep)
        for slot in b:
            for t in b[slot]:
                e = board_pin(data, t)
                if e and t not in a.get(slot, []):
                    if not e[1]:
                        raise ValueError(f"Choose COM, NO or NC of {e[0]['label']}")
                    attach(e[0], e[1], near_ref(who, slot), {"in": "out", "sg": None}.get(slot[0], "in"))
        if "term" in who and any(board_pin(data, t) and t not in toks(was.get("in")) for t in toks(who.get("in"))):
            raise ValueError("Set this on the relay board: its contact goes to this terminal")
    project(data)
    devs = {d["id"]: d for d in old["devices"]}
    cores = {(c["rail"], c["term"]): c for c in old["cores"]}
    return ([d for d in data["devices"] if d is not who and d != devs.get(d["id"])],
            [c for c in data["cores"] if c is not who and c != cores.get((c["rail"], c["term"]))])


def log_links(user, old, devs, cores):
    now = datetime.now().isoformat(timespec="seconds")
    od, oc = {d["id"]: d for d in old["devices"]}, {(c["rail"], c["term"]): c for c in old["cores"]}
    for x, o, what in [(d, od[d["id"]], d["id"]) for d in devs] + [(c, oc[c["rail"], c["term"]], core_name(c)) for c in cores]:
        log({"t": now, "user": user, "what": what, "changes": {k: [o.get(k) or "", v] for k, v in x.items() if v != o.get(k)}})


def feed_edit(data, tok, feed, add):
    """Add or remove terminal token tok ('t:A:12') in the “goes to” of the device named by feed.

    feed is 'd:<id>', 'd:<id>/<pole>' or 'd:<id>/<bar>/<screw>'. Returns (device, {field: [old, new]}).
    """
    ref = feed[2:].split("/")
    d = next((x for x in data["devices"] if x["id"] == ref[0] and x.get("group") in ("breaker", "relay")), None)
    if not d:
        raise ValueError("no such device: " + ref[0])
    if is_board(d):
        if len(ref) < 2 or ref[1] not in CONTACTS:
            raise ValueError(f"Choose COM, NO or NC of {d['label']}")
        pin, was = ref[1], dict(d)
        if add:
            attach(d, pin, tok, "out")
        else:
            d[pin] = "|".join(t for t in toks(d.get(pin)) if t != tok)
        return d, {k: [was.get(k) or "", v] for k, v in d.items() if v != was.get(k)}
    nums, dist, poles = [int(x) for x in ref[1:]], d.get("kind") == "dist", int(d.get("poles") or 1)
    if dist:
        if len(nums) != 2 or not 1 <= nums[0] <= int(d.get("bars") or 4) or not 1 <= nums[1] <= int(d.get("screws") or 9):
            raise ValueError("choose a screw")
        lines = dict(x.split("=", 1) for x in str(d.get("sg") or "").split("\n") if "=" in x)
        key = f"{nums[0]}/{nums[1]}"
        ts = [t for t in lines.get(key, "").split("|") if t and t != tok] + ([tok] if add else [])
        if add and tok in lines.get(key, "").split("|"):
            return d, {}
        lines[key] = "|".join(ts)
        new = {"sg": "\n".join(f"{k}={v}" for k, v in sorted(lines.items(), key=lambda i: [int(n) for n in i[0].split("/")]) if v)}
    else:
        if len(nums) > 1 or (add and poles > 1 and not nums) or (nums and not 1 <= nums[0] <= min(poles, 4)):
            raise ValueError("choose a pole")
        fields = [GOES[nums[0] - 1]] if nums else GOES[:1] if add else GOES
        new = {}
        for f in fields:
            old = [t for t in str(d.get(f) or "").split("|") if t]
            new[f] = "|".join(old if add and tok in old else [t for t in old if t != tok] + ([tok] if add else []))
    ch = {f: [d.get(f) or "", v] for f, v in new.items() if v != (d.get(f) or "")}
    for f, (_, v) in ch.items():
        d[f] = v
    return d, ch


def lv_block(data, rail, groups):
    """Low-voltage terminals V1..Vn in front of a rail, one bridge tag per group."""
    used = {str(c.get("bridge", "")).upper() for c in data["cores"]}
    tags = [t for t in "ABCDEFGHIJKLMOQRSTUVWXYZ" if t not in used]
    out, n = [], 0
    for size, tag in zip(groups, tags):
        for _ in range(size):
            n += 1
            c = {k: "" for _, k in COLS}
            c.update({"rail": rail, "term": -n, "core": 0, "status": "unknown", "bridge": tag})
            out.append(c)
    at = next((i for i, c in enumerate(data["cores"]) if c["rail"] == rail), len(data["cores"]))
    data["cores"][at:at] = out
    return out


def norm_wires(wires):
    """Wires of an output cable, in order: a = terminal in the box, z = terminal at the other end."""
    if isinstance(wires, str):
        try:
            wires = json.loads(wires or "[]")
        except ValueError:
            wires = []
    res = [{k: str(w.get(k, "") or "").strip() for k in ("a", "z")} for w in (wires if isinstance(wires, list) else [])[:24] if isinstance(w, dict)]
    while res and not (res[-1]["a"] or res[-1]["z"]):
        res.pop()
    return res


def add_point(data, room, kind="кутија", name=""):
    """A new box, switch or socket, after the others in its room."""
    ids = {x["id"] for x in data["boxes"]}
    n = len(ids) + 1
    while f"J-{n}" in ids:
        n += 1
    b = {"id": f"J-{n}", "type": kind, "name": name, "room": room, "location": "", "clemas": 0, "note": "", "status": "unknown", "cl": []}
    same = [x for x in data["boxes"] if x.get("room") == room]
    data["boxes"].insert(data["boxes"].index(same[-1]) + 1 if same else len(data["boxes"]), b)
    return b


def make_points(outs, box, data):
    """Output cables marked mk go to a point that does not exist yet: create it and link the cable."""
    made = []
    for o in outs or []:
        if isinstance(o, dict) and o.get("mk") and not o.get("target") and o.get("kind") in POINTS and str(o.get("to") or "").strip():
            made.append(add_point(data, str(o["room"] if "room" in o else box.get("room") or "").strip(), o["kind"], str(o["to"]).strip()))
            if o["kind"] == "приклучница":
                made[-1]["sockets"] = "1"
            o["target"] = made[-1]["id"]
    return made


def norm_outs(outs, data):
    """Output cables of a junction box: give each a unique id (O-n) and only known keys."""
    used = {o.get("id") for b in data.get("boxes", []) for o in b.get("outs", [])}
    res = []
    for o in outs or []:
        if not isinstance(o, dict):
            continue
        wires = norm_wires(o.get("wires"))
        o = {k: str(o.get(k, "") or "").strip() for k in OUT_KEYS}
        if not o["ctype"]:
            del o["ctype"]
        if wires:
            o["wires"] = wires
        o["status"] = o["status"] or "unknown"
        if not o["id"] or o["id"] in {x["id"] for x in res}:
            n = 1
            while f"O-{n}" in used:
                n += 1
            o["id"] = f"O-{n}"
            used.add(o["id"])
        res.append(o)
    return res


def outs_text(outs):
    def one(o):
        w = ", ".join(f"{i}: {x['a'] or '?'} → {x['z'].replace(FREE, 'Free') or '?'}" for i, x in enumerate(o.get("wires", []), 1) if x["a"] or x["z"])
        return " ".join(x for x in (o["name"] or o["id"], o.get("ctype", ""), "→", KINDS.get(o["kind"], o["kind"]), o["to"], f"({w})" if w else "") if x)
    return "; ".join(map(one, outs or []))
DEV_FIELDS = ("label", "poles", "rating", "circuit", "in", "goes", "goes2", "goes3", "goes4", "kind", "bars", "screws", "cond", "sg", "note", "device", "entity", "status",
              "node", "ip", "com", "comd", "no", "nod", "nc", "ncd", "pp", "pn", "sw", "v5", "gx", "entin")
COLS = [("Rail", "rail"), ("Terminal", "term"), ("Cable ID", "cable"), ("Cable origin", "origin"), ("Cable", "ctype"),
        ("Core #", "core"), ("Note", "note"), ("Note 2", "note2"), ("Function (EN)", "en"), ("Kind", "kind"),
        ("Tabla_wires_1", "file"), ("Room", "room"), ("HA device", "device"), ("Relay / ESP", "relay"), ("HA entity", "entity"),
        ("Status", "status"), ("Comment", "comment"), ("Bridge", "bridge"), ("Point", "point"),
        ("Voltage", "volt"), ("Fed by", "in"), ("Goes to", "goes"), ("Wire colour", "col"), ("Macedonian note", "mk")]

lock = threading.Lock()


CYR = re.compile("[\u0400-\u04ff]")


def ensure_english(data):
    """Notes with an English version show that one; the Macedonian note stays in mk. A copy of the data is kept first."""
    cs = [c for c in data["cores"] if CYR.search(str(c.get("note") or "")) and str(c.get("en") or "").strip() and not CYR.search(str(c["en"]))]
    os_ = [o for b in data["boxes"] for o in b.get("outs") or [] if re.fullmatch(r"\u041a\d+", str(o.get("name") or ""))]
    if not cs and not os_:
        return False
    bak = DB.replace(".json", "-before-english.json")
    if os.path.exists(DB) and not os.path.exists(bak):
        shutil.copy(DB, bak)
    for c in cs:
        c.update({"mk": c["note"], "note": str(c["en"]).strip(), "en": ""})
    for o in os_:
        o["name"] = "K" + o["name"][1:]
    return True


def use_names(data, names):
    """Replace names everywhere they are written ({old: new}); the old one stays in data["mk"] for search. Returns how many changed."""
    names = {str(k).strip(): str(x).strip() for k, x in names.items() if str(k).strip() and str(x).strip() and str(k).strip() != str(x).strip()}
    old = {}
    for k, x in names.items():
        if old.setdefault(x.casefold(), k).casefold() != k.casefold():
            raise ValueError(f"Two names would both become “{x}”")
    n = 0

    def put(d, keys):
        nonlocal n
        for k in keys:
            new = names.get(str(d.get(k) or "").strip())
            if new:
                if k == "note" and "term" in d:
                    d["mk"] = d[k]
                d[k] = new
                n += 1
    for c in data["cores"]:
        put(c, ("origin", "note", "note2", "comment"))
    for d in data["devices"]:
        put(d, ("row", "note", "circuit"))
    for x in data["rails"]:
        put(x, ("name",))
    for b in data["boxes"]:
        put(b, ("name", "location", "note"))
        for o in b.get("outs") or []:
            put(o, ("to", "location", "note"))
        for o in b.get("cl") or []:
            put(o, ("what", "joins"))
        for o in b.get("sws") or []:
            put(o, ("ctl", "note"))
    data["layout"] = [f"{g}:{names.get(x, x)}" if g != "t" else k for k in data.get("layout", []) for g, _, x in [k.partition(":")]]
    data.setdefault("mk", {}).update({x: k for k, x in names.items()})
    return n


def load():
    if not os.path.exists(DB):
        os.makedirs(DATA_DIR, exist_ok=True)
        seed = os.path.join(APP, "seed.json")
        if os.path.exists(seed):
            with open(seed, encoding="utf-8") as f:
                data = json.load(f)
        else:
            data = empty()
        save(data)
        return data
    with open(DB, encoding="utf-8") as f:
        data = json.load(f)
    data.setdefault("boxes", [])
    if ensure_ports(data) | ensure_channels(data) | ensure_boards(data) | ensure_layout(data) | ensure_voltages(data) | ensure_english(data):
        save(data)
    return data


def layout_keys(data):
    """Every DIN rail: terminal rails, then breaker rows, then relay rows (default order)."""
    keys = ["t:" + r["id"] for r in data["rails"]]
    for g in ("breaker", "relay"):
        for d in data["devices"]:
            k = f"{g}:{d.get('row', '')}"
            if d.get("group") == g and k not in keys:
                keys.append(k)
    return keys


def ensure_layout(data):
    have = layout_keys(data)
    old = data.get("layout") or []
    new = [k for k in old if k in have] + [k for k in have if k not in old]
    if new != old:
        data["layout"] = new
        return True
    return False


def norm_cl(cl, n):
    """Clema list: one {what, joins} per clema, exactly n long."""
    cl = [{"what": str(x.get("what", "")).strip(), "joins": str(x.get("joins", "")).strip()} for x in (cl or []) if isinstance(x, dict)]
    return (cl + [{"what": "", "joins": ""} for _ in range(n)])[:n]


TOK = re.compile(r"(\d+[ab]?|(N|PE|W\d+)(/\d+)?)$")


def norm_parts(p, n):
    """What a box holds besides numbered terminals: two = numbers with two levels (12a, 12b), br = bridges, n / pe = places on the N and PE bar, wg = sizes of the Wago connectors, ls = loose wires."""
    p = p if isinstance(p, dict) else {}
    num = lambda v, hi: max(0, min(hi, int(v))) if str(v or "").strip().isdigit() else 0
    br = [list(dict.fromkeys(str(t) for t in b if TOK.match(str(t)))) for b in p.get("br") or [] if isinstance(b, list)]
    res = {"two": sorted({str(num(x, 200)) for x in p.get("two") or [] if 0 < num(x, 200) <= n}, key=int), "br": [b for b in br if len(b) > 1][:60],
           "n": num(p.get("n"), 60), "pe": num(p.get("pe"), 60), "wg": [num(x, 12) for x in p.get("wg") or []][:40],
           "ls": [{"col": str(x.get("col") or "")[:4], "note": str(x.get("note") or "").strip()[:200]} for x in p.get("ls") or [] if isinstance(x, dict)][:60]}
    return {k: v for k, v in res.items() if v}


def parts_text(p):
    return "; ".join(f"{k} {json.dumps(v, ensure_ascii=False)}" for k, v in (p or {}).items())


def cl_text(cl):
    return "\n".join(f"{i}: {x['what']} — {x['joins']}" for i, x in enumerate(cl, 1) if x["what"] or x["joins"])


def cl_parse(txt, n):
    cl = norm_cl([], n)
    for line in str(txt or "").splitlines():
        num, _, rest = line.partition(":")
        if num.strip().isdigit() and 0 < int(num) <= n:
            what, _, joins = rest.partition("—")
            cl[int(num) - 1] = {"what": what.strip(), "joins": joins.strip()}
    return cl


PORTS = 24
CHANNELS = 3
MOD_RE = r"^(?:Релеј|Relay)\s*(\d+)$"


def channel(mod_dev, k, **kw):
    d = {"id": mod_dev["id"] if k == 1 else f"{mod_dev['id']}.{k}", "group": "relay", "row": mod_dev.get("row", ""),
         "mod": mod_dev["mod"], "label": f"K{k}", "poles": 1, "rating": "", "circuit": "", "in": "", "goes": "", "note": "",
         "device": mod_dev.get("device", ""), "entity": "", "status": "unknown"}
    d.update(kw)
    return d


def ensure_channels(data):
    """Relays named 'Релеј N' / 'Relay N' are modules of CHANNELS channels: K1 keeps the relay's id and data."""
    import re
    out, changed = [], False
    for d in data["devices"]:
        m = d.get("group") == "relay" and not d.get("mod") and re.match(MOD_RE, str(d.get("label", "")).strip())
        if not m:
            out.append(d)
            continue
        changed = True
        d["mod"] = f"Relay {m.group(1)}"
        d["label"] = "K1"
        d.setdefault("in", "")
        out.append(d)
        out += [channel(d, k) for k in range(2, CHANNELS + 1)]
    if changed:
        data["devices"] = out
    return changed


def ensure_boards(data):
    """'Релеј N' modules K1-K3 are really three separate single-relay boards: Relay N · Top / Middle / Bottom.

    An old input moves to COM and an old output to NO, so no link is lost.
    """
    import re
    mods = {}
    for d in data["devices"]:
        if d.get("group") == "relay" and d.get("mod"):
            mods.setdefault((d.get("row"), d["mod"]), []).append(d)
    new = []
    for (_, mod), ds in mods.items():
        m = re.match(MOD_RE, str(mod).strip())
        if not m or [d.get("label") for d in ds] != ["K1", "K2", "K3"] or any(d.get("kind") for d in ds):
            continue
        for d, k in zip(ds, "TMB"):
            d.update({"kind": "board", "mod": f"Relay {m.group(1)}", "label": m.group(1) + k, "com": d.get("in") or "", "no": d.get("goes") or "", "in": "", "goes": ""})
            new.append(d)
    if not new:
        return False
    bak = DB.replace(".json", "-before-boards.json")
    if os.path.exists(DB) and not os.path.exists(bak):
        shutil.copy(DB, bak)
    ids = {"d:" + d["id"]: d for d in new}

    def add(b, pin, t):
        if not any(x.split("/")[0] == t.split("/")[0] for x in toks(b.get(pin))):
            b[pin] = "|".join(toks(b.get(pin)) + [t])
    for b in new:
        for pin, far in (("com", "no"), ("no", "com")):
            ts = toks(b[pin])
            b[pin] = "|".join(f"{t}/{far}" if t in ids else t for t in ts)
            for t in ts:
                if t in ids:
                    add(ids[t], far, f"d:{b['id']}/{pin}")
    for x in [d for d in data["devices"] if not is_board(d)] + [c for c in data["cores"] if c["term"] < 0]:
        for slot, ts in slots(x).items():
            if not any(t in ids for t in ts):
                continue
            if "term" in x:  # which pin a low-voltage wire goes to is not known: keep it as text
                set_slot(x, slot, ["x:" + ids[t]["label"] if t in ids else t for t in ts])
                continue
            for t in ts:
                if t in ids:
                    add(ids[t], "no" if slot[0] == "in" else "com", near_ref(x, slot))
            set_slot(x, slot, [t for t in ts if t not in ids])
    project(data)
    return True


def ensure_voltages(data):
    """Low-voltage terminals bridged on one rail are the same spot: keep one terminal per voltage and rail.
    Links to the others move to the one that stays. Every value is kept."""
    groups = {}
    for c in data["cores"]:
        if c["term"] < 0 and c.get("bridge"):
            groups.setdefault((c["rail"], c["bridge"]), []).append(c)
    groups = [g for g in groups.values() if len(g) > 1]
    if not groups:
        return False
    bak = DB.replace(".json", "-before-voltages.json")
    if os.path.exists(DB) and not os.path.exists(bak):
        shutil.copy(DB, bak)
    moved, gone = {}, []
    for g in groups:
        one = g[0]
        for k in {k for c in g for k in c} - {"rail", "term", "core", "bridge", "status", "comment"}:
            vals = list(dict.fromkeys(c[k] for c in g if c.get(k)))
            if k in ("in", "goes"):
                one[k] = "|".join(dict.fromkeys(t for v in vals for t in toks(v)))
            elif k in ("note", "note2"):
                one[k] = "; ".join(map(str, vals))
            elif vals:
                one[k] = vals[0]
                if vals[1:]:  # one terminal has one value: the others go to the comment
                    g[-1]["comment"] = "; ".join(filter(None, [g[-1].get("comment"), f"{k}: " + ", ".join(map(str, vals[1:]))]))
        one["comment"] = "; ".join(dict.fromkeys(c["comment"] for c in g if c.get("comment")))
        have = {c.get("status") for c in g}
        one["status"] = next((x for x in ("confirmed", "check", "known") if x in have), "unknown")
        for c in g[1:]:
            moved[f"t:{c['rail']}:{c['term']}"] = f"t:{one['rail']}:{one['term']}"
            gone.append(id(c))
    data["cores"] = [c for c in data["cores"] if id(c) not in gone]
    for g in groups:
        if not any(c is not g[0] and c.get("bridge") == g[0]["bridge"] for c in data["cores"]):
            g[0]["bridge"] = ""

    def fix(v):
        if isinstance(v, str) and any(t in v for t in moved):
            return "\n".join((lambda k, e, ts: k + e + "|".join(dict.fromkeys(moved.get(t, t) for t in ts.split("|"))))(
                *(ln.partition("=") if "=" in ln else ("", "", ln))) for ln in v.split("\n"))
        if isinstance(v, list):
            return [fix(x) for x in v]
        return {k: fix(x) for k, x in v.items()} if isinstance(v, dict) else v
    for x in data["devices"] + data.get("boxes", []) + data["cores"]:
        x.update(fix(x))
    log({"t": datetime.now().isoformat(timespec="seconds"), "user": "Tabla", "what": "low voltage",
         "detail": f"{sum(map(len, groups))} terminals became {len(groups)}: one per voltage and rail"})
    return True


def next_id(data, group):
    pre = {"breaker": "Q", "relay": "E", "network": "N"}.get(group, "X")
    ids = {x["id"] for x in data["devices"]}
    n = 1
    while f"{pre}{n}" in ids or f"{pre}-{n}" in ids:
        n += 1
    return f"{pre}-{n}"


def next_label(same, group):
    """Number after the last one in the row: 7 -> 8, 'Relay 7' -> 'Relay 8', 'Q1.3' -> 'Q1.4'."""
    import re
    if not same:
        return "Relay 1" if group == "relay" else "1"
    last = str(same[-1].get("label", ""))
    m = re.match(r"^(.*?)(\d+)$", last)
    return f"{m.group(1)}{int(m.group(2)) + 1}" if m else ""


def ensure_ports(data):
    """The patch panel has ports 1..PORTS: add any missing network port as an empty 'unknown' entry."""
    net = [d for d in data.get("devices", []) if d.get("group") == "network"]
    if not net:
        return False
    have = {str(d.get("label")) for d in net}
    row = net[0].get("row", "Ports")
    added = [str(n) for n in range(1, PORTS + 1) if str(n) not in have]
    if not added:
        return False
    for n in added:
        data["devices"].append({"id": "N" + n, "group": "network", "row": row, "label": n, "poles": 1, "rating": "",
                                "circuit": "", "note": "", "entity": "", "status": "unknown"})
    num = lambda d: int(d["label"]) if str(d.get("label", "")).isdigit() else 10 ** 6
    others = [d for d in data["devices"] if d.get("group") != "network"]
    data["devices"] = others + sorted((d for d in data["devices"] if d.get("group") == "network"), key=num)
    log({"t": datetime.now().isoformat(timespec="seconds"), "user": "Tabla", "what": "network",
         "detail": "added empty patch ports " + ", ".join(added)})
    return True


def empty():
    rails = [{"id": "A", "name": "Top, upper row"}, {"id": "B", "name": "Top, lower row"},
             {"id": "C", "name": "Bottom, upper row"}, {"id": "D", "name": "Bottom, lower row"}]
    return {"version": 1, "rails": rails, "cores": [], "devices": [], "boxes": []}


def save(data):
    for x in data["devices"] + data["cores"]:  # a slot with a real link is not free any more
        for k in GOES + ("in",) + tuple(PINS):
            if FREE in str(x.get(k) or "") and len(toks(x[k])) > 1:
                x[k] = "|".join(t for t in toks(x[k]) if t != FREE)
    tmp = DB + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, DB)


def log(entry):
    with open(HIST, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _nums(v, n=None):
    v = [float(x) for x in v]
    if (n and len(v) != n) or any(x != x or abs(x) > 1000 for x in v):
        raise ValueError("The house file has a wrong size or position")
    return v


def house_import(raw):
    """A house export (zip, or house.json alone) → only what the plan needs: rooms, openings, yard and light positions (metres)."""
    files = {}
    if raw[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            for i in z.infolist():
                n = i.filename.rsplit("/", 1)[-1]
                if n in ("house.json", "entities.json") and n not in files:
                    if i.file_size > 5_000_000:
                        raise ValueError(n + " is too big")
                    files[n] = json.loads(z.read(i))
    else:
        files["house.json"] = json.loads(raw)
    h, ents = files.get("house.json"), files.get("entities.json") or {}
    if not isinstance(h, dict) or not h.get("storeys"):
        raise ValueError("No house.json with storeys in this file")
    out = {"name": str(h.get("name") or ""), "storeys": [], "yard": None, "lights": []}
    for s in h["storeys"]:
        out["storeys"].append({
            "id": str(s["id"]), "name": str(s.get("name") or s["id"]), "z": _nums([s.get("z") or 0])[0],
            "rooms": [{"id": str(r["id"]), "name": str(r.get("name") or r["id"]), "area": str(r.get("ha_area") or ""),
                       "rects": [_nums(q, 4) for q in r["rects"]]} for r in s.get("rooms") or []],
            "openings": [{"t": str(o.get("type") or ""), "w": "x" if o.get("wall_runs") == "x" else "y", "at": _nums([o["at"]])[0], "span": _nums(o["span"], 2)}
                         for o in s.get("openings") or [] if o.get("at") is not None and len(o.get("span") or []) == 2]})
    y = h.get("yard")
    if y and y.get("plot"):
        out["yard"] = {"plot": [_nums(q, 2) for q in y["plot"]],
                       "items": [{"name": str(i.get("name") or ""), "kind": str(i.get("kind") or ""), "box": _nums(i["box"], 4)} for i in y.get("items") or [] if len(i.get("box") or []) == 4]}
    ids = {s["id"] for s in out["storeys"]} | ({"yard"} if out["yard"] else set())
    for e in (ents.get("lights") or []) + (ents.get("other") or []):
        if e.get("entity_id") and e.get("storey") in ids and len(e.get("xy") or []) == 2:
            x, yy = _nums(e["xy"])
            out["lights"].append({"e": str(e["entity_id"]), "name": str(e.get("name") or ""), "s": e["storey"], "x": x, "y": yy})
    return out


def load_house():
    if not os.path.exists(HOUSE):
        return None
    with open(HOUSE, encoding="utf-8") as f:
        return json.load(f)


def history(n=200):
    if not os.path.exists(HIST):
        return []
    with open(HIST, encoding="utf-8") as f:
        lines = f.readlines()[-n:]
    return [json.loads(x) for x in reversed(lines)]


def ha(method, path, body=None):
    if not TOKEN:
        return None
    req = urllib.request.Request(HA + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read() or b"null")


_cache = {"t": 0, "states": []}


def states():
    if time.time() - _cache["t"] > 1.5:
        try:
            _cache["states"] = [s for s in (ha("GET", "/states") or []) if s["entity_id"].split(".")[0] in DOMAINS]
        except Exception as e:  # HA unreachable: keep last
            print("states error:", e)
        _cache["t"] = time.time()
    return _cache["states"]


REG_TPL = """{%- set ns = namespace(e=[]) -%}
{%- for s in states if s.domain in DOMS -%}
{%- set did = device_id(s.entity_id) -%}
{%- set ns.e = ns.e + [{'id': s.entity_id, 'name': s.name,
  'device': ((device_attr(did, 'name_by_user') or device_attr(did, 'name')) if did else '') or '',
  'darea': (area_name(did) if did else '') or '', 'area': area_name(s.entity_id) or ''}] -%}
{%- endfor -%}
{%- set es = namespace(d=[], o=[], t=[]) -%}
{%- for e in integration_entities('esphome') -%}
{%- set did = device_id(e) -%}
{%- if did and did not in es.d -%}
{%- set es.d = es.d + [did] -%}
{%- set es.o = es.o + [{'device': device_attr(did, 'name_by_user') or device_attr(did, 'name') or '',
  'node': config_entry_attr(config_entry_id(e), 'title') or '', 'url': device_attr(did, 'configuration_url') | string,
  'macs': device_attr(did, 'connections') | map('last') | list,
  'ips': device_entities(did) | select('search', '^sensor.*_ip_address$') | map('states') | list}] -%}
{%- endif -%}
{%- endfor -%}
{%- for s in states.device_tracker if s.attributes.mac is defined and s.attributes.ip is defined -%}
{%- set es.t = es.t + [[s.attributes.mac | string, s.attributes.ip | string]] -%}
{%- endfor -%}
{{ {'areas': areas() | map('area_name') | list, 'entities': ns.e, 'esp': es.o, 'trackers': es.t} | tojson }}"""
_reg = {"t": 0, "v": None}


IPV4 = r"(?:\d{1,3}\.){3}\d{1,3}"


def esp_nodes(esp, trackers):
    """{HA device name: {node, ip, web}} for ESPHome devices. IP from the device's own address, its IP sensor, or the router."""
    norm = lambda m: re.sub("[^0-9a-f]", "", str(m).lower())
    router = {norm(m): ip for m, ip in trackers}
    out = {}
    for e in esp:
        web = re.match(rf"https?://({IPV4})(?::\d+)?/?$", e["url"])
        ips = ([web.group(1)] if web else []) + e["ips"] + [router.get(norm(m), "") for m in e["macs"]]
        out[e["device"]] = {"node": e["node"], "ip": next((i for i in ips if re.fullmatch(IPV4, str(i))), ""), "web": e["url"] if web else ""}
    return out


def sync_esp(boards, reg):
    """Boards linked to an ESPHome device take its node name and IP. A linked board that never had an input entity
    gets the device's only binary_sensor. Returns True if anything changed."""
    if not reg or not reg.get("esp"):
        return False
    ents, changed = {e["id"]: e["device"] for e in reg["entities"]}, False
    for b in boards:
        if is_board(b):
            dev = ents.get(b.get("entity")) or b.get("device")
            e = reg["esp"].get(dev) or {}
            if e and "entin" not in b:
                ins = [i for i, d in ents.items() if d == dev and i.startswith("binary_sensor.")]
                if len(ins) == 1:
                    b["entin"], changed = ins[0], True
            for k in ("node", "ip"):
                if e.get(k) and b.get(k) != e[k]:
                    b[k], changed = e[k], True
    return changed


def registry():
    """Areas, devices and entities from HA (read-only, via the template API), cached 60 s."""
    if TOKEN and time.time() - _reg["t"] > 60:
        try:
            tpl = REG_TPL.replace("DOMS", json.dumps(list(DOMAINS)))
            v = ha("POST", "/template", {"template": tpl})
            devs = {}
            for e in v["entities"]:
                if e["device"]:
                    devs.setdefault(e["device"], e["darea"])
            v["devices"] = [{"name": n, "area": a} for n, a in sorted(devs.items())]
            v["esp"] = esp_nodes(v["esp"], v.pop("trackers"))
            v["areas"] = sorted(a for a in v["areas"] if a)
            _reg["v"] = v
        except Exception as e:
            print("registry error:", e)
        _reg["t"] = time.time()
    return _reg["v"] or {"areas": [], "devices": [], "entities": [], "esp": {}}


def export_xlsx(data):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "Cores"
    pos = {k[2:]: i + 1 for i, k in enumerate(data.get("layout", [])) if k.startswith("t:")}
    ws.append(["Rail no."] + [c[0] for c in COLS])
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", start_color="1F3A5F")
    for r in data["cores"]:
        ws.append([pos.get(r.get("rail"), "")] + [term_text(r.get(k, "")) if k == "term" else r.get(k, "") for _, k in COLS])
    ws.freeze_panes = "F2"
    ws.auto_filter.ref = ws.dimensions
    d = wb.create_sheet("Devices")
    keys = ["id", "group", "row", "mod", "label", "poles", "rating", "circuit", "in", "goes", "goes2", "goes3", "goes4", "kind", "bars", "screws", "cond", "sg", "note", "device", "entity", "status",
            "node", "ip", "com", "comd", "no", "nod", "nc", "ncd", "pp", "pn", "sw", "v5", "gx", "entin"]
    d.append(keys)
    for r in data["devices"]:
        d.append([r.get(k, "") for k in keys])
    b = wb.create_sheet("Boxes")
    b.append(BOX_KEYS)
    for r in data.get("boxes", []):
        b.append([cl_text(r.get("cl", [])) if k == "clema list" else json.dumps(r.get("lands", {}), ensure_ascii=False) if k == "lands" else json.dumps(r.get("sws", []), ensure_ascii=False) if k == "switches" else json.dumps(r.get("parts") or {}, ensure_ascii=False) if k == "parts" else r.get(k, "") for k in BOX_KEYS])
    o = wb.create_sheet("Outputs")
    o.append(["box"] + list(OUT_KEYS) + ["wires"])
    for r in data.get("boxes", []):
        for x in r.get("outs", []):
            o.append([r["id"]] + [x.get(k, "") for k in OUT_KEYS] + [json.dumps(x["wires"], ensure_ascii=False) if x.get("wires") else ""])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def import_xlsx(raw, data):
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(raw), data_only=True)
    if "Cores" not in wb.sheetnames:
        raise ValueError("No sheet named Cores")
    rows = list(wb["Cores"].iter_rows(values_only=True))
    head = [str(h or "").strip() for h in rows[0]]
    alias = {h: k for h, k in COLS}
    alias.update({"Table": "rail", "Cable origin (printed)": "origin", "Note (merged)": "note", "Note 2 (merged)": "note2",
                  "Your file (Tabla_wires_1)": "file"})
    idx = {alias[h]: i for i, h in enumerate(head) if h in alias}
    if "rail" not in idx or "term" not in idx:
        raise ValueError("Cores sheet needs Rail and Terminal columns")
    status_map = {"from sheet": "known", "from sheet – check": "check"}
    cores = []
    for r in rows[1:]:
        if r[idx["rail"]] in (None, "") or r[idx["term"]] in (None, ""):
            continue
        c = {k: ("" if r[i] is None else r[i]) for k, i in idx.items()}
        c["term"] = term_parse(c["term"])
        c["core"] = int(c.get("core") or 0)
        c["status"] = status_map.get(c.get("status", ""), c.get("status") or "unknown")
        for _, k in COLS:
            c.setdefault(k, "")
        cores.append(c)
    data["cores"] = cores
    if "Devices" in wb.sheetnames:
        drows = list(wb["Devices"].iter_rows(values_only=True))
        dh = [str(h or "").strip() for h in drows[0]]
        devs = []
        for r in drows[1:]:
            d = {dh[i]: ("" if v is None else v) for i, v in enumerate(r) if i < len(dh) and dh[i]}
            if d.get("id"):
                d["poles"] = int(d.get("poles") or 1)
                devs.append(d)
        data["devices"] = devs
    if "Boxes" in wb.sheetnames:
        brows = list(wb["Boxes"].iter_rows(values_only=True))
        bh = [str(h or "").strip() for h in brows[0]]
        boxes = []
        for r in brows[1:]:
            x = {bh[i]: ("" if v is None else v) for i, v in enumerate(r) if i < len(bh) and bh[i]}
            if x.get("id"):
                n = int(x.get("clemas") or 0)
                boxes.append({"id": str(x["id"]), **{k: str(x.get(k, "")) for k in BOX_FIELDS}, "clemas": n,
                              "status": str(x.get("status") or "unknown"), "cl": cl_parse(x.get("clema list"), n)})
                for k, j, dflt in (("lands", "lands", {}), ("sws", "switches", []), ("parts", "parts", {})):
                    try:
                        boxes[-1][k] = json.loads(x.get(j) or json.dumps(dflt))
                    except ValueError:
                        boxes[-1][k] = dflt
        if "Outputs" in wb.sheetnames:
            orows = list(wb["Outputs"].iter_rows(values_only=True))
            oh = [str(h or "").strip() for h in orows[0]]
            byid = {b["id"]: b for b in boxes}
            for r in orows[1:]:
                x = {oh[i]: ("" if v is None else str(v)) for i, v in enumerate(r) if i < len(oh) and oh[i]}
                if x.get("box") in byid:
                    byid[x["box"]].setdefault("outs", []).append({**{k: x.get(k, "") for k in OUT_KEYS if k != "ctype" or x.get(k)}, **({"wires": norm_wires(x["wires"])} if x.get("wires") else {})})
        data["boxes"] = boxes
    return len(cores)


class H(BaseHTTPRequestHandler):
    def user(self):
        return self.headers.get("X-Remote-User-Display-Name") or self.headers.get("X-Remote-User-Name") or "local"

    def send(self, code, body, ctype="application/json", extra=None):
        if not isinstance(body, (bytes, bytearray)):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def log_message(self, *a):
        pass

    def do_GET(self):
        p = urlparse(self.path).path.rstrip("/").split("/")[-1] or "index"
        if p in ("index", "index.html"):
            with open(os.path.join(APP, "index.html"), "rb") as f:
                return self.send(200, f.read(), "text/html; charset=utf-8")
        if p == "data":
            with lock:
                return self.send(200, load())
        if p == "house":
            with lock:
                return self.send(200, {"house": load_house()})
        if p == "states":
            return self.send(200, {"live": bool(TOKEN), "states": {s["entity_id"]: s["state"] for s in states()}})
        if p == "entities":
            return self.send(200, [{"id": s["entity_id"], "name": s["attributes"].get("friendly_name", "")} for s in states()])
        if p == "ha":
            reg = registry()
            with lock:
                data = load()
                if sync_esp(data["devices"], reg):
                    save(data)
            return self.send(200, reg)
        if p == "history":
            return self.send(200, history())
        if p == "export":
            with lock:
                x = export_xlsx(load())
            name = "Tabla " + datetime.now().strftime("%Y-%m-%d") + ".xlsx"
            return self.send(200, x, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             {"Content-Disposition": 'attachment; filename="tabla.xlsx"; filename*=UTF-8\'\'' + urllib.request.quote(name)})
        self.send(404, {"error": "not found"})

    def do_POST(self):
        p = urlparse(self.path).path.rstrip("/").split("/")[-1]
        try:
            if p == "import":
                with lock:
                    data = load()
                    n = import_xlsx(self.body(), data)
                    save(data)
                log({"t": datetime.now().isoformat(timespec="seconds"), "user": self.user(), "what": "import", "detail": f"{n} cores"})
                return self.send(200, {"ok": True, "cores": n})
            if p == "house_import":
                h = house_import(self.body())
                with lock:
                    with open(HOUSE + ".tmp", "w", encoding="utf-8") as f:
                        json.dump(h, f, ensure_ascii=False)
                    os.replace(HOUSE + ".tmp", HOUSE)
                log({"t": datetime.now().isoformat(timespec="seconds"), "user": self.user(), "what": "house plan",
                     "detail": f"{len(h['storeys'])} floors, {len(h['lights'])} lights"})
                return self.send(200, {"ok": True, "house": h})
            req = json.loads(self.body() or b"{}")
            if p == "unk":  # wizard: "Don't know" keeps a number and a label until the question is answered
                k = str(req["key"])[:120]
                with lock:
                    data = load()
                    u = data.setdefault("unk", {})
                    if req.get("on", True):
                        if k not in u:
                            if not k.startswith("w:"):  # skipped wire colours are optional and get no number
                                data["unkn"] = int(data.get("unkn") or 0) + 1
                            u[k] = {"n": 0 if k.startswith("w:") else data["unkn"], "label": ""}
                        if "label" in req:
                            u[k]["label"] = str(req["label"]).strip()[:200]
                    else:
                        u.pop(k, None)
                    save(data)
                return self.send(200, {"ok": True, "unk": u})
            if p == "names":
                with lock:
                    data = load()
                    bak = DB.replace(".json", "-before-names.json")
                    if not os.path.exists(bak):
                        shutil.copy(DB, bak)
                    n = use_names(data, req["names"])
                    save(data)
                log({"t": datetime.now().isoformat(timespec="seconds"), "user": self.user(), "what": "names", "detail": f"{n} changed"})
                return self.send(200, {"ok": True, "changed": n})
            if p == "place":
                k, v = str(req["key"]), req.get("place")
                with lock:
                    data = load()
                    if not (k == "panel" or (k[:2] == "b:" and any(b["id"] == k[2:] for b in data["boxes"])) or re.fullmatch(r"e:[a-z_]+\.\w+", k)):
                        return self.send(404, {"error": "nothing to place"})
                    pl = data.setdefault("places", {})
                    if v:
                        x, y, z = _nums([v["x"], v["y"], v["z"]])
                        pl[k] = {"s": str(v["s"]), "x": round(x, 2), "y": round(y, 2), "z": round(z, 2)}
                    else:
                        pl.pop(k, None)
                    save(data)
                log({"t": datetime.now().isoformat(timespec="seconds"), "user": self.user(), "what": "place " + k,
                     "detail": f"{pl[k]['s']} {pl[k]['x']}, {pl[k]['y']}, height {pl[k]['z']} m" if v else "removed"})
                return self.send(200, {"ok": True, "places": pl})
            if p == "core":
                with lock:
                    data = load()
                    c = next((x for x in data["cores"] if x["rail"] == req["rail"] and x["term"] == int(req["term"])), None)
                    if not c:
                        return self.send(404, {"error": "no such terminal"})
                    old = copy.deepcopy(data)
                    changes = {k: [c.get(k, ""), str(req[k])] for k in CORE_FIELDS if k in req and str(req[k]) != str(c.get(k, ""))}
                    for k, (_, v) in changes.items():
                        c[k] = v
                    grp = lv_group(data, c)
                    if c["term"] < 0:  # voltage and supply belong to the whole bridged group
                        mate = next((x for x in grp if x is not c), None)
                        for k in ("volt", "in"):
                            if "bridge" in changes and k not in changes and mate and mate.get(k, "") != c.get(k, ""):
                                changes[k] = [c.get(k, ""), mate.get(k, "")]
                                c[k] = mate.get(k, "")
                            if k in changes:
                                for x in grp:
                                    x[k] = c[k]
                    ldevs = relink(data, old, c)[0] if c["term"] < 0 else []
                    save(data)
                if changes:
                    what = f"{req['rail']}{c['term']}" if c["term"] > 0 else core_name(c)
                    if len(grp) > 1 and {"volt", "in"} & set(changes):
                        what += f" (group {c['bridge']}, {len(grp)} terminals)"
                    log({"t": datetime.now().isoformat(timespec="seconds"), "user": self.user(), "what": what, "changes": changes})
                log_links(self.user(), old, ldevs, [])
                return self.send(200, {"ok": True, "core": c, "cores": grp, "devices": ldevs, "changed": list(changes)})
            if p == "bridge":
                with lock:
                    data = load()
                    want = [(r, int(t)) for r, t in req.get("terms") or []]
                    cs = [x for x in data["cores"] if (x["rail"], x["term"]) in want]
                    if len(cs) != len(set(want)):
                        return self.send(404, {"error": "no such terminal"})
                    old = copy.deepcopy(data)
                    was, name = str(req.get("from") or ""), str(req.get("name") or "").strip()
                    set_bridge(data, was, name, cs)
                    pairs = [(a, b) for a, b in zip(old["cores"], data["cores"]) if a != b]
                    devs, more = {}, {}
                    for a, b in pairs:
                        if a.get("in", "") != b.get("in", ""):
                            ds, xs = relink(data, old, b)
                            devs.update({x["id"]: x for x in ds})
                            more.update({(x["rail"], x["term"]): x for x in xs})
                    save(data)
                pos = {k[2:]: i + 1 for i, k in enumerate(data.get("layout") or []) if k.startswith("t:")}
                names = lambda d, tag: ", ".join(core_name({**x, "rail": pos.get(x["rail"], x["rail"])}) for x in d["cores"] if tag and x.get("bridge") == tag)
                ch = {"terminals": [names(old, was), names(data, name)]}
                if was and was != name and len(cs) > 1:
                    ch["name"] = [was, name]
                if pairs:
                    log({"t": datetime.now().isoformat(timespec="seconds"), "user": self.user(), "what": f"Bridge {name or was}", "changes": ch})
                log_links(self.user(), old, list(devs.values()), [])
                more.update({(b["rail"], b["term"]): b for _, b in pairs})
                return self.send(200, {"ok": True, "cores": list(more.values()), "devices": list(devs.values())})
            if p == "feed":
                now, logs, devs = datetime.now().isoformat(timespec="seconds"), [], {}
                with lock:
                    data = load()
                    c = next((x for x in data["cores"] if x["rail"] == req["rail"] and x["term"] == int(req["term"])), None)
                    if not c or c["term"] < 0:
                        return self.send(404, {"error": "no such terminal"})
                    tok = f"t:{c['rail']}:{c['term']}"
                    text = [t for t in str(c.get("in") or "").split("|") if t]
                    try:
                        for t, add in [(t, False) for t in req.get("remove") or []] + [(t, True) for t in req.get("add") or []]:
                            if not t.startswith("d:"):
                                text = [x for x in text if x != t] + ([t] if add else [])
                                continue
                            d, ch = feed_edit(data, tok, t, add)
                            devs[d["id"]] = d
                            if ch:
                                logs.append({"t": now, "user": self.user(), "what": d["id"], "changes": ch})
                    except ValueError as e:
                        return self.send(400, {"error": str(e)})
                    if "|".join(text) != (c.get("in") or ""):
                        logs.append({"t": now, "user": self.user(), "what": f"{c['rail']}{c['term']}", "changes": {"in": [c.get("in") or "", "|".join(text)]}})
                        c["in"] = "|".join(text)
                    save(data)
                for x in logs:
                    log(x)
                return self.send(200, {"ok": True, "core": c, "devices": list(devs.values())})
            if p == "lv":
                rail, groups = str(req.get("rail", "")), [int(x) for x in req.get("groups") or []]
                with lock:
                    data = load()
                    old = [c for c in data["cores"] if c["rail"] == rail and c["term"] < 0]
                    if rail not in {r["id"] for r in data["rails"]} or sum(groups) > 60 or any(g < 1 for g in groups):
                        return self.send(400, {"error": "need a terminal rail and group sizes"})
                    if old and (groups or any(c.get(k) for c in old for k in CORE_FIELDS if k not in ("status", "bridge"))):
                        return self.send(409, {"error": "this rail already has a low-voltage block"})
                    data["cores"] = [c for c in data["cores"] if c not in old]
                    new = lv_block(data, rail, groups)
                    ensure_voltages(data)
                    new = [c for c in data["cores"] if c["rail"] == rail and c["term"] < 0]
                    save(data)
                log({"t": datetime.now().isoformat(timespec="seconds"), "user": self.user(), "what": f"rail {rail}",
                     "detail": f"low-voltage block: {len(new)} terminals" if new else "low-voltage block removed"})
                return self.send(200, {"ok": True, "cores": new})
            if p == "cable":
                with lock:
                    data = load()
                    cs = [x for x in data["cores"] if x["rail"] == req["rail"] and str(x.get("cable")) == str(req["cable"])]
                    if not cs:
                        return self.send(404, {"error": "no such cable"})
                    changes = {k: [cs[0].get(k, ""), str(req[k]).strip()] for k in ("origin", "ctype", "point")
                               if k in req and str(req[k]).strip() != str(cs[0].get(k, ""))}
                    for c in cs:
                        for k, (_, v) in changes.items():
                            c[k] = v
                    save(data)
                if changes:
                    log({"t": datetime.now().isoformat(timespec="seconds"), "user": self.user(),
                         "what": f"cable {req['rail']} {req['cable']} ({len(cs)} wires)", "changes": changes})
                return self.send(200, {"ok": True, "changed": list(changes), "cores": cs})
            if p == "device_add":
                with lock:
                    data = load()
                    g, row = req["group"], str(req.get("row") or "").strip() or "Row 1"
                    same = [x for x in data["devices"] if x.get("group") == g and x.get("row") == row]
                    if g == "relay" and req.get("stack"):
                        same = [x for x in same if is_board(x)]
                    if g == "relay" and (not same or same[-1].get("mod")):
                        import re
                        nums = [int(m.group(1)) for x in data["devices"] for m in [re.match(MOD_RE, str(x.get("mod", "")))] if m]
                        mod = {"id": next_id(data, g), "row": row, "mod": f"Relay {max(nums, default=0) + 1}", "device": ""}
                        chs = [channel(mod, k) for k in range(1, CHANNELS + 1)]
                        at = data["devices"].index(same[-1]) + 1 if same else len(data["devices"])
                        data["devices"][at:at] = chs
                        ensure_boards(data)
                        ensure_layout(data)
                        save(data)
                        log({"t": datetime.now().isoformat(timespec="seconds"), "user": self.user(), "what": f"relay {row}",
                             "detail": f"added {chs[0]['mod']} ({CHANNELS} boards)"})
                        return self.send(200, {"ok": True, "device": chs[0], "devices": data["devices"], "layout": data["layout"]})
                    d = {"id": next_id(data, g), "group": g, "row": row, "label": next_label(same, g), "poles": 1, "rating": "",
                         "circuit": "", "note": "", "device": "", "entity": "", "status": "unknown"}
                    at = data["devices"].index(same[-1]) + 1 if same else len(data["devices"])
                    data["devices"].insert(at, d)
                    ensure_layout(data)
                    save(data)
                log({"t": datetime.now().isoformat(timespec="seconds"), "user": self.user(), "what": f"{g} {row}",
                     "detail": f"added {d['label'] or d['id']}"})
                return self.send(200, {"ok": True, "device": d, "devices": data["devices"], "layout": data["layout"]})
            if p == "module":
                with lock:
                    data = load()
                    d = next((x for x in data["devices"] if x["id"] == req["id"] and x.get("group") == "relay"), None)
                    n = int(req.get("channels") or 0)
                    if not d or not 1 <= n <= 16:
                        return self.send(400, {"error": "need a relay id and 1-16 channels"})
                    if not d.get("mod"):
                        d["mod"], d["label"] = str(d.get("label") or d["id"]).strip(), "K1"
                    chs = [x for x in data["devices"] if x.get("mod") == d["mod"]]
                    have = {x["label"] for x in chs}
                    add = [channel(chs[0], k) for k in range(1, n + 1) if f"K{k}" not in have]
                    at = data["devices"].index(chs[-1]) + 1
                    data["devices"][at:at] = add
                    ensure_layout(data)
                    save(data)
                log({"t": datetime.now().isoformat(timespec="seconds"), "user": self.user(), "what": f"relay {d['mod']}",
                     "detail": f"module of {n} channels (added {len(add)})"})
                return self.send(200, {"ok": True, "devices": data["devices"], "layout": data["layout"]})
            if p == "device_remove":
                with lock:
                    data = load()
                    d = next((x for x in data["devices"] if x["id"] == req["id"]), None)
                    if not d:
                        return self.send(404, {"error": "no such device"})
                    data["devices"].remove(d)
                    for b in data["devices"]:
                        if is_board(b):
                            for k in CONTACTS:
                                b[k] = "|".join(t for t in toks(b.get(k)) if not t.startswith("d:") or t[2:].split("/")[0] != d["id"])
                    project(data)
                    ensure_layout(data)
                    save(data)
                log({"t": datetime.now().isoformat(timespec="seconds"), "user": self.user(), "what": f"{d['group']} {d.get('row', '')}",
                     "detail": f"removed {(d['mod'] + ' · ') if d.get('mod') else ''}{d.get('label') or d['id']}" + (f" ({d['circuit']})" if d.get("circuit") else "")})
                return self.send(200, {"ok": True, "devices": data["devices"], "cores": [c for c in data["cores"] if c["term"] < 0], "layout": data["layout"]})
            if p == "row_rename":
                to = str(req.get("to") or "").strip()
                if not to:
                    return self.send(400, {"error": "empty name"})
                with lock:
                    data = load()
                    ds = [x for x in data["devices"] if x.get("group") == req["group"] and x.get("row") == req["row"]]
                    for x in ds:
                        x["row"] = to
                    old, new = f"{req['group']}:{req['row']}", f"{req['group']}:{to}"
                    lay = data.get("layout", [])
                    if old in lay and new not in lay:
                        lay[lay.index(old)] = new
                    ensure_layout(data)
                    save(data)
                if ds and to != req["row"]:
                    log({"t": datetime.now().isoformat(timespec="seconds"), "user": self.user(), "what": f"{req['group']} row",
                         "changes": {"row": [req["row"], to]}})
                return self.send(200, {"ok": True, "devices": data["devices"], "layout": data["layout"]})
            if p == "layout":
                with lock:
                    data = load()
                    have, order = layout_keys(data), [str(k) for k in req.get("order", [])]
                    if sorted(order) != sorted(have):
                        return self.send(400, {"error": "layout must list every rail once"})
                    old = data["layout"]
                    data["layout"] = order
                    save(data)
                if old != order:
                    log({"t": datetime.now().isoformat(timespec="seconds"), "user": self.user(), "what": "rails",
                         "changes": {"order": [" · ".join(old), " · ".join(order)]}})
                return self.send(200, {"ok": True, "layout": data["layout"]})
            if p == "rail":
                with lock:
                    data = load()
                    r = next((x for x in data["rails"] if x["id"] == req.get("id")), None)
                    if not r:
                        return self.send(404, {"error": "no such rail"})
                    old, new = r.get("name", ""), str(req.get("name", "")).strip()
                    r["name"] = new
                    save(data)
                if old != new:
                    log({"t": datetime.now().isoformat(timespec="seconds"), "user": self.user(), "what": f"rail {r['id']}", "changes": {"name": [old, new]}})
                return self.send(200, {"ok": True, "rails": data["rails"]})
            if p == "device":
                with lock:
                    data = load()
                    d = next((x for x in data["devices"] if x["id"] == req["id"]), None)
                    if not d:
                        return self.send(404, {"error": "no such device"})
                    old = copy.deepcopy(data)
                    changes = {k: [d.get(k, ""), str(req[k])] for k in DEV_FIELDS if k in req and str(req[k]) != str(d.get(k, ""))}
                    for k, (_, v) in changes.items():
                        d[k] = int(v) if k == "poles" and v.isdigit() else v
                    ldevs, lcores = relink(data, old, d)
                    if "entity" in req or "device" in req:
                        d.setdefault("entin", "")
                    sync_esp([d], _reg["v"])
                    save(data)
                if changes:
                    log({"t": datetime.now().isoformat(timespec="seconds"), "user": self.user(), "what": d["id"], "changes": changes})
                log_links(self.user(), old, ldevs, lcores)
                return self.send(200, {"ok": True, "device": d, "devices": ldevs, "cores": lcores})
            if p == "box_add":
                room = str(req.get("room") or "").strip()
                with lock:
                    data = load()
                    b = add_point(data, room, str(req.get("type") or "кутија"))
                    save(data)
                log({"t": datetime.now().isoformat(timespec="seconds"), "user": self.user(), "what": f"box {room or '—'}", "detail": f"added {b['id']}"})
                return self.send(200, {"ok": True, "box": b, "boxes": data["boxes"]})
            if p == "box_remove":
                with lock:
                    data = load()
                    b = next((x for x in data["boxes"] if x["id"] == req["id"]), None)
                    if not b:
                        return self.send(404, {"error": "no such box"})
                    data["boxes"].remove(b)
                    gone = {"w:" + str(o.get("id")) for o in b.get("outs") or []}
                    data["unk"] = {k: x for k, x in (data.get("unk") or {}).items() if k not in gone and not k.startswith(f"o:{b['id']}/")}
                    data.get("places", {}).pop("b:" + b["id"], None)
                    save(data)
                log({"t": datetime.now().isoformat(timespec="seconds"), "user": self.user(), "what": f"box {b.get('room') or '—'}",
                     "detail": f"removed {b.get('name') or b['id']}"})
                return self.send(200, {"ok": True, "boxes": data["boxes"]})
            if p == "box":
                with lock:
                    data = load()
                    b = next((x for x in data["boxes"] if x["id"] == req["id"]), None)
                    if not b:
                        return self.send(404, {"error": "no such box"})
                    if "clemas" in req:
                        req["clemas"] = max(0, min(200, int(req["clemas"] or 0)))
                    changes = {k: [b.get(k, ""), req[k]] for k in BOX_FIELDS if k in req and str(req[k]) != str(b.get(k, ""))}
                    for k, (_, v) in changes.items():
                        b[k] = v if k == "clemas" else str(v).strip()
                    cl = norm_cl(req["cl"] if "cl" in req else b.get("cl"), int(b.get("clemas") or 0))
                    if cl != norm_cl(b.get("cl"), int(b.get("clemas") or 0)) and "cl" in req:
                        changes["clemas list"] = [cl_text(b.get("cl", [])), cl_text(cl)]
                    b["cl"] = cl
                    parts = norm_parts(req["parts"] if "parts" in req else b.get("parts"), int(b.get("clemas") or 0))
                    if parts != (b.get("parts") or {}):
                        changes["parts"] = [parts_text(b.get("parts")), parts_text(parts)]
                        b["parts"] = parts
                    made = []
                    if "outs" in req:
                        made = make_points(req["outs"], b, data)
                        old = b.get("outs", [])
                        b["outs"] = []
                        new = norm_outs(req["outs"], data)
                        if new != old:
                            ch = [str(len(old)), str(len(new))] if outs_text(old) == outs_text(new) else [outs_text(old), outs_text(new)]
                            changes["output cables"] = ch
                        b["outs"] = new
                    if "sws" in req and isinstance(req["sws"], list):
                        sws = [{"ctl": str(x.get("ctl", "")).strip(), "entity": str(x.get("entity", "")).strip(), "note": str(x.get("note", "")).strip(),
                                **({"type": x["type"]} if x.get("type") in ("n", "v") else {})}
                               for x in req["sws"] if isinstance(x, dict)]
                        if sws != b.get("sws", []):
                            changes["switches"] = [str(len(b.get("sws", []))), str(len(sws))]
                        b["sws"] = sws
                    if "lands" in req and isinstance(req["lands"], dict):
                        lands = {str(k): str(v).strip() for k, v in req["lands"].items() if str(v).strip()}
                        if lands != b.get("lands", {}):
                            changes["input clemas"] = [json.dumps(b.get("lands", {}), ensure_ascii=False), json.dumps(lands, ensure_ascii=False)]
                        b["lands"] = lands
                    save(data)
                if changes:
                    log({"t": datetime.now().isoformat(timespec="seconds"), "user": self.user(), "what": b.get("name") or b["id"], "changes": changes})
                for x in made:
                    log({"t": datetime.now().isoformat(timespec="seconds"), "user": self.user(), "what": f"box {x['room'] or '—'}", "detail": f"added {x['id']} {x['name']}"})
                return self.send(200, {"ok": True, "box": b, **({"boxes": data["boxes"]} if made else {})})
            if p == "toggle":
                eid = req["entity_id"]
                if eid.split(".")[0] not in ("light", "switch", "input_boolean", "fan"):
                    return self.send(400, {"error": "not toggleable"})
                ha("POST", "/services/homeassistant/toggle", {"entity_id": eid})
                _cache["t"] = 0
                return self.send(200, {"ok": True})
        except Exception as e:
            return self.send(400, {"error": str(e)})
        self.send(404, {"error": "not found"})


if __name__ == "__main__":
    with lock:
        load()
    print(f"Tabla listening on {PORT}, live={'yes' if TOKEN else 'no'}")
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
