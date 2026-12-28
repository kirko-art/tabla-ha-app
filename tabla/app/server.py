"""Табла — small HTTP backend for the Home Assistant app (ingress)."""
import io
import json
import os
import threading
import time
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

APP = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("TABLA_DATA", "/data")
DB = os.path.join(DATA_DIR, "tabla.json")
HIST = os.path.join(DATA_DIR, "history.jsonl")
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
CORE_FIELDS = ("note", "note2", "en", "kind", "room", "device", "relay", "entity", "status", "comment", "bridge", "volt", "in", "goes")
BOX_FIELDS = ("type", "name", "room", "location", "clemas", "sockets", "entity", "note", "status")
BOX_KEYS = ["id", "type", "name", "room", "location", "clemas", "sockets", "entity", "note", "status", "clema list", "lands", "switches"]
OUT_KEYS = ("id", "name", "kind", "to", "target", "room", "location", "from", "entity", "status", "note")


def term_text(n):
    """Low-voltage terminals are stored as negative numbers: -3 is V3."""
    return f"V{-n}" if isinstance(n, int) and n < 0 else n


def term_parse(v):
    t = str(v).strip()
    return -int(t[1:]) if t[:1] in "VvВв" else int(v)


def lv_group(data, c):
    """Low-voltage terminals bridged with c (same rail and bridge tag), c included."""
    if c["term"] > 0:
        return [c]
    return [x for x in data["cores"] if x is c or (c.get("bridge") and x["term"] < 0 and x["rail"] == c["rail"] and x.get("bridge") == c["bridge"])]


GOES = ("goes", "goes2", "goes3", "goes4")


def feed_edit(data, tok, feed, add):
    """Add or remove terminal token tok ('t:A:12') in the Оди кон of the device named by feed.

    feed is 'd:<id>', 'd:<id>/<pole>' or 'd:<id>/<bar>/<screw>'. Returns (device, {field: [old, new]}).
    """
    ref = feed[2:].split("/")
    d = next((x for x in data["devices"] if x["id"] == ref[0] and x.get("group") in ("breaker", "relay")), None)
    if not d:
        raise ValueError("no such device: " + ref[0])
    nums, dist, poles = [int(x) for x in ref[1:]], d.get("kind") == "dist", int(d.get("poles") or 1)
    if dist:
        if len(nums) != 2 or not 1 <= nums[0] <= int(d.get("bars") or 4) or not 1 <= nums[1] <= int(d.get("screws") or 9):
            raise ValueError("choose a screw")
        lines = dict(x.split("=", 1) for x in str(d.get("sg") or "").split("\n") if "=" in x)
        key = f"{nums[0]}/{nums[1]}"
        toks = [t for t in lines.get(key, "").split("|") if t and t != tok] + ([tok] if add else [])
        if add and tok in lines.get(key, "").split("|"):
            return d, {}
        lines[key] = "|".join(toks)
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


def norm_outs(outs, data):
    """Output cables of a junction box: give each a unique id (O-n) and only known keys."""
    used = {o.get("id") for b in data.get("boxes", []) for o in b.get("outs", [])}
    res = []
    for o in outs or []:
        if not isinstance(o, dict):
            continue
        o = {k: str(o.get(k, "") or "").strip() for k in OUT_KEYS}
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
    return "; ".join(f"{o['name'] or o['id']} → {o['kind']} {o['to']}".strip() for o in outs or [])
DEV_FIELDS = ("label", "poles", "rating", "circuit", "in", "goes", "goes2", "goes3", "goes4", "kind", "bars", "screws", "cond", "sg", "note", "device", "entity", "status")
COLS = [("Rail", "rail"), ("Terminal", "term"), ("Cable ID", "cable"), ("Cable origin", "origin"), ("Cable", "ctype"),
        ("Core #", "core"), ("Note", "note"), ("Note 2", "note2"), ("Function (EN)", "en"), ("Kind", "kind"),
        ("Tabla_wires_1", "file"), ("Room", "room"), ("HA device", "device"), ("Relay / ESP", "relay"), ("HA entity", "entity"),
        ("Status", "status"), ("Comment", "comment"), ("Bridge", "bridge"), ("Point", "point"),
        ("Voltage", "volt"), ("Fed by", "in"), ("Goes to", "goes")]

lock = threading.Lock()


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
    if ensure_ports(data) | ensure_channels(data) | ensure_layout(data):
        save(data)
    return data


def layout_keys(data):
    """Every DIN rail (шина): terminal rails, then breaker rows, then relay rows (default order)."""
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
        d["mod"] = f"Релеј {m.group(1)}"
        d["label"] = "K1"
        d.setdefault("in", "")
        out.append(d)
        out += [channel(d, k) for k in range(2, CHANNELS + 1)]
    if changed:
        data["devices"] = out
    return changed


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
    log({"t": datetime.now().isoformat(timespec="seconds"), "user": "Табла", "what": "network",
         "detail": "added empty patch ports " + ", ".join(added)})
    return True


def empty():
    rails = [{"id": "A", "name": "Горен ред горе"}, {"id": "B", "name": "Долен ред горе"},
             {"id": "C", "name": "Горен ред доле"}, {"id": "D", "name": "Долен ред доле"}]
    return {"version": 1, "rails": rails, "cores": [], "devices": [], "boxes": []}


def save(data):
    tmp = DB + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, DB)


def log(entry):
    with open(HIST, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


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
{{ {'areas': areas() | map('area_name') | list, 'entities': ns.e} | tojson }}"""
_reg = {"t": 0, "v": None}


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
            v["areas"] = sorted(a for a in v["areas"] if a)
            _reg["v"] = v
        except Exception as e:
            print("registry error:", e)
        _reg["t"] = time.time()
    return _reg["v"] or {"areas": [], "devices": [], "entities": []}


def export_xlsx(data):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "Cores"
    pos = {k[2:]: i + 1 for i, k in enumerate(data.get("layout", [])) if k.startswith("t:")}
    ws.append(["Шина"] + [c[0] for c in COLS])
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", start_color="1F3A5F")
    for r in data["cores"]:
        ws.append([pos.get(r.get("rail"), "")] + [term_text(r.get(k, "")) if k == "term" else r.get(k, "") for _, k in COLS])
    ws.freeze_panes = "F2"
    ws.auto_filter.ref = ws.dimensions
    d = wb.create_sheet("Devices")
    keys = ["id", "group", "row", "mod", "label", "poles", "rating", "circuit", "in", "goes", "goes2", "goes3", "goes4", "kind", "bars", "screws", "cond", "sg", "note", "device", "entity", "status"]
    d.append(keys)
    for r in data["devices"]:
        d.append([r.get(k, "") for k in keys])
    b = wb.create_sheet("Boxes")
    b.append(BOX_KEYS)
    for r in data.get("boxes", []):
        b.append([cl_text(r.get("cl", [])) if k == "clema list" else json.dumps(r.get("lands", {}), ensure_ascii=False) if k == "lands" else json.dumps(r.get("sws", []), ensure_ascii=False) if k == "switches" else r.get(k, "") for k in BOX_KEYS])
    o = wb.create_sheet("Outputs")
    o.append(["box"] + list(OUT_KEYS))
    for r in data.get("boxes", []):
        for x in r.get("outs", []):
            o.append([r["id"]] + [x.get(k, "") for k in OUT_KEYS])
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
                for k, j, dflt in (("lands", "lands", {}), ("sws", "switches", [])):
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
                    byid[x["box"]].setdefault("outs", []).append({k: x.get(k, "") for k in OUT_KEYS})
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
        if p == "states":
            return self.send(200, {"live": bool(TOKEN), "states": {s["entity_id"]: s["state"] for s in states()}})
        if p == "entities":
            return self.send(200, [{"id": s["entity_id"], "name": s["attributes"].get("friendly_name", "")} for s in states()])
        if p == "ha":
            return self.send(200, registry())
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
            req = json.loads(self.body() or b"{}")
            if p == "core":
                with lock:
                    data = load()
                    c = next((x for x in data["cores"] if x["rail"] == req["rail"] and x["term"] == int(req["term"])), None)
                    if not c:
                        return self.send(404, {"error": "no such terminal"})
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
                    save(data)
                if changes:
                    what = f"{req['rail']}{c['term']}" if c["term"] > 0 else f"{req['rail']}-{term_text(c['term'])}"
                    if len(grp) > 1 and {"volt", "in"} & set(changes):
                        what += f" (group {c['bridge']}, {len(grp)} terminals)"
                    log({"t": datetime.now().isoformat(timespec="seconds"), "user": self.user(), "what": what, "changes": changes})
                return self.send(200, {"ok": True, "core": c, "cores": grp, "changed": list(changes)})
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
                    if g == "relay" and (not same or same[-1].get("mod")):
                        import re
                        nums = [int(m.group(1)) for x in data["devices"] for m in [re.match(MOD_RE, str(x.get("mod", "")))] if m]
                        mod = {"id": next_id(data, g), "row": row, "mod": f"Релеј {max(nums, default=0) + 1}", "device": ""}
                        chs = [channel(mod, k) for k in range(1, CHANNELS + 1)]
                        at = data["devices"].index(same[-1]) + 1 if same else len(data["devices"])
                        data["devices"][at:at] = chs
                        ensure_layout(data)
                        save(data)
                        log({"t": datetime.now().isoformat(timespec="seconds"), "user": self.user(), "what": f"relay {row}",
                             "detail": f"added {mod['mod']} ({CHANNELS} channels)"})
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
                    ensure_layout(data)
                    save(data)
                log({"t": datetime.now().isoformat(timespec="seconds"), "user": self.user(), "what": f"{d['group']} {d.get('row', '')}",
                     "detail": f"removed {(d['mod'] + ' · ') if d.get('mod') else ''}{d.get('label') or d['id']}" + (f" ({d['circuit']})" if d.get("circuit") else "")})
                return self.send(200, {"ok": True, "devices": data["devices"], "layout": data["layout"]})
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
                    log({"t": datetime.now().isoformat(timespec="seconds"), "user": self.user(), "what": "шини",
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
                    changes = {k: [d.get(k, ""), str(req[k])] for k in DEV_FIELDS if k in req and str(req[k]) != str(d.get(k, ""))}
                    for k, (_, v) in changes.items():
                        d[k] = int(v) if k == "poles" and v.isdigit() else v
                    save(data)
                if changes:
                    log({"t": datetime.now().isoformat(timespec="seconds"), "user": self.user(), "what": d["id"], "changes": changes})
                return self.send(200, {"ok": True, "device": d})
            if p == "box_add":
                room = str(req.get("room") or "").strip()
                with lock:
                    data = load()
                    ids = {x["id"] for x in data["boxes"]}
                    n = len(ids) + 1
                    while f"J-{n}" in ids:
                        n += 1
                    b = {"id": f"J-{n}", "type": str(req.get("type") or "кутија"), "name": "", "room": room, "location": "", "clemas": 0, "note": "", "status": "unknown", "cl": []}
                    same = [x for x in data["boxes"] if x.get("room") == room]
                    data["boxes"].insert(data["boxes"].index(same[-1]) + 1 if same else len(data["boxes"]), b)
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
                    if "outs" in req:
                        old = b.get("outs", [])
                        b["outs"] = []
                        new = norm_outs(req["outs"], data)
                        if new != old:
                            ch = [str(len(old)), str(len(new))] if outs_text(old) == outs_text(new) else [outs_text(old), outs_text(new)]
                            changes["output cables"] = ch
                        b["outs"] = new
                    if "sws" in req and isinstance(req["sws"], list):
                        sws = [{"ctl": str(x.get("ctl", "")).strip(), "entity": str(x.get("entity", "")).strip(), "note": str(x.get("note", "")).strip()}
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
                return self.send(200, {"ok": True, "box": b})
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
    print(f"Табла listening on {PORT}, live={'yes' if TOKEN else 'no'}")
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
