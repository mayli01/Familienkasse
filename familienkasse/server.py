#!/usr/bin/env python3
"""Familienkasse: kleiner Server fuer die Home-Assistant-App.

Liefert die Oberflaeche aus und speichert alle Eintraege in /data/familienkasse.json.
Erreichbar nur ueber Home Assistant Ingress.
"""
import json
import os
import re
import shutil
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DATA_DIR = os.environ.get("FK_DATA", "/data")
PORT = int(os.environ.get("FK_PORT", "8099"))
OPEN = os.environ.get("FK_OPEN") == "1"  # nur zum Testen ausserhalb von Home Assistant
WWW = os.path.join(os.path.dirname(os.path.abspath(__file__)), "www")
FILE = os.path.join(DATA_DIR, "familienkasse.json")
COLS = ("settings", "fixkosten", "rechnungen", "zahlungen")
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
ALLOWED = {"172.30.32.2", "127.0.0.1"}  # 172.30.32.2 = Ingress von Home Assistant
MAX_DOC = 16 * 1024
MAX_IMPORT = 5 * 1024 * 1024
MAX_DOCS = 5000

lock = threading.Lock()


def empty():
    state = {"rev": 0}
    for col in COLS:
        state[col] = {}
    return state


def clean(obj):
    """Nimmt nur die bekannten Sammlungen mit gueltigen IDs und Objekten."""
    if not isinstance(obj, dict):
        raise ValueError("kein Objekt")
    state = empty()
    for col in COLS:
        docs = obj.get(col, {})
        if not isinstance(docs, dict) or len(docs) > MAX_DOCS:
            raise ValueError("Sammlung %s ist ungueltig" % col)
        for key, doc in docs.items():
            if not ID_RE.match(str(key)) or not isinstance(doc, dict):
                raise ValueError("Eintrag %s/%s ist ungueltig" % (col, key))
            state[col][str(key)] = doc
    rev = obj.get("rev", 0)
    state["rev"] = rev if isinstance(rev, int) else 0
    return state


def load():
    if not os.path.exists(FILE):
        return empty()
    try:
        with open(FILE, encoding="utf-8") as fh:
            return clean(json.load(fh))
    except (ValueError, OSError) as err:
        keep = os.path.join(DATA_DIR, "familienkasse.defekt-%d.json" % int(time.time()))
        try:
            shutil.copy2(FILE, keep)
        except OSError:
            pass
        print("Datei nicht lesbar (%s). Kopie: %s. Starte leer." % (err, keep), flush=True)
        return empty()


def save():
    STATE["rev"] += 1
    tmp = FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(STATE, fh, ensure_ascii=False, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    if os.path.exists(FILE):
        shutil.copy2(FILE, FILE + ".bak")
    os.replace(tmp, FILE)



# ---------- Rechnen (gleiche Logik wie in der Oberflaeche) ----------
STEP = {"monatlich": 1, "quartal": 3, "jahr": 12}
MON = ["Jänner", "Februar", "März", "April", "Mai", "Juni", "Juli", "August",
       "September", "Oktober", "November", "Dezember"]


def num(v):
    if isinstance(v, bool):
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v or "").replace(" ", "").replace(",", "."))
    except ValueError:
        return 0.0


def r2(x):
    return round(x * 100) / 100


def pym(s):
    m = re.match(r"^(\d{4})-(\d{1,2})", str(s or ""))
    return int(m.group(1)) * 12 + int(m.group(2)) - 1 if m else None


def share_of(x):
    b = num(x.get("betrag"))
    if x.get("anteilArt") == "betrag":
        return r2(min(b, max(0.0, num(x.get("anteilBetrag")))))
    return r2(b * num(x.get("anteil")) / 100)


def items(state, y):
    out = []
    for f in state["fixkosten"].values():
        st = pym(f.get("von"))
        if st is None:
            continue
        en = pym(f.get("bis")) if f.get("bis") else None
        step = STEP.get(f.get("intervall"), 1)
        share = share_of(f)
        payer = "B" if f.get("zahler") == "B" else "A"
        for m in range(12):
            k = y * 12 + m
            if k < st or (en is not None and k > en) or (k - st) % step:
                continue
            out.append((payer, m, share))
    for r in state["rechnungen"].values():
        d = str(r.get("datum") or "")
        if d[:4] != str(y):
            continue
        try:
            m = min(11, max(0, int(d[5:7]) - 1))
        except ValueError:
            m = 0
        out.append(("B" if r.get("zahler") == "B" else "A", m, share_of(r)))
    return out


def sums(state, y, up_to=11):
    a = b = pa = pb = 0.0
    for payer, m, share in items(state, y):
        if m <= up_to:
            if payer == "A":
                a += share
            else:
                b += share
    for z in state["zahlungen"].values():
        if int(num(z.get("jahr"))) == y:
            if z.get("von") == "A":
                pa += num(z.get("betrag"))
            else:
                pb += num(z.get("betrag"))
    return {"a": r2(a), "b": r2(b), "pa": r2(pa), "pb": r2(pb), "saldo": r2(a - b - pb + pa)}


def min_year(state, now_y):
    y = now_y
    for f in state["fixkosten"].values():
        k = pym(f.get("von"))
        if k is not None:
            y = min(y, k // 12)
    for r in state["rechnungen"].values():
        v = int(num(str(r.get("datum") or "")[:4]))
        if v > 1990:
            y = min(y, v)
    for z in state["zahlungen"].values():
        v = int(num(z.get("jahr")))
        if v > 1990:
            y = min(y, v)
    return max(y, now_y - 30)


def carry(state, y, now_y):
    return r2(sum(sums(state, v)["saldo"] for v in range(min_year(state, now_y), y)))


def summary(state, t=None):
    t = t or time.localtime()
    y, m = t.tm_year, t.tm_mon - 1
    names = state["settings"].get("main", {})
    na, nb = str(names.get("nameA") or "Alex"), str(names.get("nameB") or "Eltern")
    c = carry(state, y, y)
    jahr = sums(state, y)
    jetzt = r2(sums(state, y, m)["saldo"] + c)
    ende = r2(jahr["saldo"] + c)

    def richtung(v):
        if abs(v) < 0.005:
            return "ausgeglichen"
        return ("von %s an %s" % (nb, na)) if v > 0 else ("von %s an %s" % (na, nb))

    return {"y": y, "monat": MON[m], "na": na, "nb": nb, "carry": c, "jahr": jahr,
            "jetzt": jetzt, "ende": ende, "r_jetzt": richtung(jetzt), "r_ende": richtung(ende),
            "r_carry": richtung(c)}


# ---------- Sensoren an Home Assistant melden ----------
TOKEN = os.environ.get("SUPERVISOR_TOKEN")
CORE = os.environ.get("FK_CORE", "http://supervisor/core/api/states/")
push_lock = threading.Lock()
last_pushed = {}


def build_sensors(s):
    eur = {"unit_of_measurement": "EUR", "device_class": "monetary"}
    j = s["jahr"]
    return {
        "sensor.familienkasse_offener_betrag": (s["jetzt"], dict(
            eur, icon="mdi:scale-balance", friendly_name="Familienkasse offener Betrag",
            richtung=s["r_jetzt"], betrag=abs(s["jetzt"]), stand="Ende %s %d" % (s["monat"], s["y"]),
            bis_jahresende=s["ende"], betrag_jahresende=abs(s["ende"]),
            richtung_jahresende=s["r_ende"],
            hinweis="Positiv: %s schuldet %s. Negativ: umgekehrt." % (s["nb"], s["na"]))),
        "sensor.familienkasse_anteile_an_a": (j["a"], dict(
            eur, icon="mdi:arrow-left-bold-circle-outline",
            friendly_name="Familienkasse Anteil %s %d" % (s["nb"], s["y"]),
            beschreibung="Anteile an Kosten, die %s bezahlt hat" % s["na"])),
        "sensor.familienkasse_anteile_an_b": (j["b"], dict(
            eur, icon="mdi:arrow-right-bold-circle-outline",
            friendly_name="Familienkasse Anteil %s %d" % (s["na"], s["y"]),
            beschreibung="Anteile an Kosten, die %s bezahlt hat" % s["nb"])),
        "sensor.familienkasse_zahlungen": (r2(j["pa"] + j["pb"]), dict(
            eur, icon="mdi:hand-coin-outline",
            friendly_name="Familienkasse Zahlungen %d" % s["y"], von_a=j["pa"], von_b=j["pb"])),
        "sensor.familienkasse_uebertrag": (s["carry"], dict(
            eur, icon="mdi:history", friendly_name="Familienkasse Übertrag Vorjahre",
            richtung=s["r_carry"], betrag=abs(s["carry"]))),
    }


def push_sensors(force=False):
    if not TOKEN:
        if not last_pushed.get("_warned"):
            last_pushed["_warned"] = True
            print("Kein SUPERVISOR_TOKEN, Sensoren werden nicht gemeldet", flush=True)
        return
    import urllib.request
    with lock:
        sensors = build_sensors(summary(STATE))
    with push_lock:
        for eid, (val, attrs) in sensors.items():
            body = json.dumps({"state": "%.2f" % val, "attributes": attrs}).encode("utf-8")
            if not force and last_pushed.get(eid) == body:
                continue
            req = urllib.request.Request(CORE + eid, data=body, method="POST", headers={
                "Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"})
            try:
                urllib.request.urlopen(req, timeout=10).read()
                last_pushed[eid] = body
            except Exception as err:  # Home Assistant startet evtl. gerade
                print("Sensor %s nicht gemeldet: %s" % (eid, err), flush=True)
                return


def push_later():
    threading.Thread(target=push_sensors, daemon=True).start()


def push_loop():
    # Home Assistant vergisst gemeldete Werte bei einem Neustart, daher regelmaessig erneut melden.
    while True:
        push_sensors(force=True)
        time.sleep(300)


class Handler(BaseHTTPRequestHandler):
    server_version = "Familienkasse/1.1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def reply(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if code >= 400:
            self.close_connection = True
            self.send_header("Connection", "close")
        for key, val in (extra or {}).items():
            self.send_header(key, val)
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        if OPEN or self.client_address[0] in ALLOWED:
            return True
        self.reply(403, {"error": "Nur ueber Home Assistant erreichbar"})
        return False

    def route(self):
        path = re.sub(r"/+", "/", self.path.split("?", 1)[0])
        return [p for p in path.split("/") if p]

    def body(self, limit):
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            size = -1
        if size < 0 or size > limit:
            self.close_connection = True
            self.reply(413, {"error": "Zu gross"})
            return None
        try:
            return json.loads(self.rfile.read(size).decode("utf-8"))
        except ValueError:
            self.reply(400, {"error": "Kein gueltiges JSON"})
            return None

    def doc_target(self, parts):
        if len(parts) == 4 and parts[:2] == ["api", "doc"] and parts[2] in COLS and ID_RE.match(parts[3]):
            return parts[2], parts[3]
        self.reply(404, {"error": "Unbekannt"})
        return None

    def do_GET(self):
        if not self.allowed():
            return
        parts = self.route()
        if not parts or parts == ["index.html"]:
            with open(os.path.join(WWW, "index.html"), "rb") as fh:
                self.reply(200, fh.read(), "text/html; charset=utf-8")
        elif parts == ["api", "data"]:
            with lock:
                self.reply(200, STATE)
        elif parts == ["api", "export"]:
            name = "familienkasse-%s.json" % time.strftime("%Y-%m-%d")
            with lock:
                self.reply(200, STATE, extra={"Content-Disposition": 'attachment; filename="%s"' % name})
        else:
            self.reply(404, {"error": "Unbekannt"})

    def do_PUT(self):
        if not self.allowed():
            return
        target = self.doc_target(self.route())
        if not target:
            return
        doc = self.body(MAX_DOC)
        if doc is None:
            return
        if not isinstance(doc, dict):
            self.reply(400, {"error": "Eintrag muss ein Objekt sein"})
            return
        with lock:
            col, key = target
            if key not in STATE[col] and len(STATE[col]) >= MAX_DOCS:
                self.reply(400, {"error": "Zu viele Eintraege"})
                return
            STATE[col][key] = doc
            save()
            self.reply(200, STATE)
        push_later()

    def do_DELETE(self):
        if not self.allowed():
            return
        target = self.doc_target(self.route())
        if not target:
            return
        with lock:
            col, key = target
            if STATE[col].pop(key, None) is not None:
                save()
            self.reply(200, STATE)
        push_later()

    def do_POST(self):
        global STATE
        if not self.allowed():
            return
        if self.route() != ["api", "import"]:
            self.reply(404, {"error": "Unbekannt"})
            return
        obj = self.body(MAX_IMPORT)
        if obj is None:
            return
        try:
            new = clean(obj)
        except ValueError as err:
            self.reply(400, {"error": str(err)})
            return
        with lock:
            new["rev"] = STATE["rev"]
            STATE = new
            save()
            self.reply(200, STATE)
        push_later()


if __name__ == "__main__":
    os.makedirs(DATA_DIR, exist_ok=True)
    STATE = load()
    print("Familienkasse laeuft auf Port %d, Daten in %s" % (PORT, FILE), flush=True)
    print("Sensoren: %s, Zeitzone: %s" % ("an" if TOKEN else "aus", time.strftime("%Z")), flush=True)
    threading.Thread(target=push_loop, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
