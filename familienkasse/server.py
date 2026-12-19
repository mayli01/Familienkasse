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
BELEG_DIR = os.path.join(DATA_DIR, "belege")
MAX_BELEG = 15 * 1024 * 1024
BELEG_TYPES = {"application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
BELEG_CTYPE = {v: k for k, v in BELEG_TYPES.items()}
FID_RE = re.compile(r"^[a-z0-9]{20}\.(pdf|jpg|png|webp)$")
ORPHAN_AGE = 6 * 3600  # hochgeladen, aber nie gespeichert: nach 6 Stunden entfernen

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


def beleg_ok(ext, head):
    """Prueft, ob der Dateiinhalt zur Endung passt."""
    if ext == "pdf":
        return head.startswith(b"%PDF-")
    if ext == "jpg":
        return head.startswith(b"\xff\xd8\xff")
    if ext == "png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext == "webp":
        return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    return False


def beleg_refs(state):
    refs = set()
    for col in COLS:
        for doc in state.get(col, {}).values():
            for b in doc.get("belege") or []:
                if isinstance(b, dict) and FID_RE.match(str(b.get("id", ""))):
                    refs.add(b["id"])
    return refs


def belege_aufraeumen(state):
    """Entfernt Belege, die kein Eintrag mehr kennt und die aelter als ORPHAN_AGE sind."""
    try:
        names = os.listdir(BELEG_DIR)
    except OSError:
        return
    refs = beleg_refs(state)
    now = time.time()
    for name in names:
        path = os.path.join(BELEG_DIR, name)
        try:
            if name not in refs and now - os.path.getmtime(path) > ORPHAN_AGE:
                os.remove(path)
        except OSError:
            pass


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
    belege_aufraeumen(STATE)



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


def price_at(f, k):
    """Preis, der im Monat k gilt: letzter Eintrag aus preise mit ab <= k, sonst der Startpreis."""
    best, bk = f, None
    for pr in f.get("preise") or []:
        if not isinstance(pr, dict):
            continue
        a = pym(pr.get("ab"))
        if a is not None and a <= k and (bk is None or a >= bk):
            best, bk = pr, a
    return best


def posten(state, y):
    out = []
    for fid, f in state["fixkosten"].items():
        st = pym(f.get("von"))
        if st is None:
            continue
        en = pym(f.get("bis")) if f.get("bis") else None
        step = STEP.get(f.get("intervall"), 1)
        payer = "B" if f.get("zahler") == "B" else "A"
        for m in range(12):
            k = y * 12 + m
            if k < st or (en is not None and k > en) or (k - st) % step:
                continue
            out.append({"payer": payer, "typ": "fix", "id": fid, "name": str(f.get("name") or ""),
                        "m": m, "share": share_of(price_at(f, k)), "datum": ""})
    for rid, r in state["rechnungen"].items():
        d = str(r.get("datum") or "")
        if d[:4] != str(y):
            continue
        try:
            m = min(11, max(0, int(d[5:7]) - 1))
        except ValueError:
            m = 0
        out.append({"payer": "B" if r.get("zahler") == "B" else "A", "typ": "re", "id": rid,
                    "name": str(r.get("name") or ""), "m": m, "share": share_of(r), "datum": d})
    return out


def items(state, y):
    return [(x["payer"], x["m"], x["share"]) for x in posten(state, y)]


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



# ---------- Abrechnung als PDF (ohne Zusatzpakete) ----------
def eur(v):
    whole, dec = ("%.2f" % abs(v)).split(".")
    groups = []
    while len(whole) > 3:
        groups.insert(0, whole[-3:])
        whole = whole[:-3]
    groups.insert(0, whole)
    return ("- " if v < -0.004 else "") + "€ " + ".".join(groups) + "," + dec


def fdate(d):
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", str(d or ""))
    return "%s.%s.%s" % (m.group(3), m.group(2), m.group(1)) if m else str(d or "")


def num_width(txt, size):
    w = 0
    for ch in txt:
        w += 556 if ch in "0123456789€" else 333 if ch == "-" else 278
    return w * size / 1000.0


class Pdf:
    def __init__(self):
        self.pages = []
        self.new_page()

    def new_page(self):
        self.ops = []
        self.pages.append(self.ops)
        self.y = 790.0

    def need(self, h):
        if self.y - h < 70:
            self.new_page()

    def text(self, x, t, size=10, bold=False, right=False, gray=False):
        if right:
            x -= num_width(t, size)
        raw = t.encode("cp1252", "replace").replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")
        self.ops.append(b"BT /F%d %d Tf %s %.2f %.2f Td (%s) Tj ET" % (
            2 if bold else 1, size, b"0.45 g" if gray else b"0 g", x, self.y, raw))

    def line(self, x1, x2, w=0.5, dy=0.0):
        self.ops.append(b"%.2f w %.2f %.2f m %.2f %.2f l S" % (w, x1, self.y + dy, x2, self.y + dy))

    def render(self):
        n = len(self.pages)
        kids = " ".join("%d 0 R" % (5 + 2 * i) for i in range(n))
        objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
                ("<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, n)).encode(),
                b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
                b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"]
        for i, ops in enumerate(self.pages):
            stream = b"\n".join(ops)
            objs.append(("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font "
                         "<< /F1 3 0 R /F2 4 0 R >> >> /Contents %d 0 R >>" % (6 + 2 * i)).encode())
            objs.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        out = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"
        offs = []
        for i, o in enumerate(objs):
            offs.append(len(out))
            out += b"%d 0 obj\n" % (i + 1) + o + b"\nendobj\n"
        xref = len(out)
        out += b"xref\n0 %d\n" % (len(objs) + 1) + b"0000000000 65535 f \n"
        for o in offs:
            out += b"%010d 00000 n \n" % o
        out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n" % (len(objs) + 1, xref) + b"%%EOF\n"
        return out


def clip(t, n):
    t = " ".join(str(t).split())
    return t if len(t) <= n else t[:n - 1] + "…"


def abrechnung_pdf(state, y):
    now = time.localtime()
    names = state["settings"].get("main", {})
    na, nb = str(names.get("nameA") or "Alex"), str(names.get("nameB") or "Eltern")
    post = posten(state, y)
    s = sums(state, y)
    c = carry(state, y, now.tm_year)
    tot = r2(s["saldo"] + c)
    L, M, R = 50.0, 300.0, 545.0
    pdf = Pdf()
    pdf.text(L, "Abrechnung %d" % y, 22, bold=True)
    pdf.y -= 18
    pdf.text(L, "%s und %s  ·  erstellt am %s" % (na, nb, time.strftime("%d.%m.%Y", now)), 10, gray=True)
    pdf.y -= 34

    def head(title, cols):
        pdf.need(80)
        pdf.text(L, title, 13, bold=True)
        pdf.y -= 18
        pdf.text(L, cols[0], 9, gray=True)
        pdf.text(M, cols[1], 9, gray=True)
        pdf.text(R, cols[2], 9, gray=True, right=True)
        pdf.line(L, R, dy=-5)
        pdf.y -= 19

    def row(a, b, amount, bold=False):
        pdf.need(18)
        pdf.text(L, clip(a, 46), 10, bold=bold)
        if b:
            pdf.text(M, clip(b, 34), 10, gray=True)
        pdf.text(R, amount, 10, bold=bold, right=True)
        pdf.y -= 16

    def section(title, payer):
        head(title, ("Posten", "Berechnung", "Betrag"))
        groups, order = {}, []
        for x in post:
            if x["payer"] != payer:
                continue
            key = (x["typ"], x["id"], x["share"])
            if key not in groups:
                groups[key] = {"name": x["name"], "typ": x["typ"], "n": 0, "sum": 0.0,
                               "share": x["share"], "datum": x["datum"]}
                order.append(key)
            groups[key]["n"] += 1
            groups[key]["sum"] += x["share"]
        total = 0.0
        for key in order:
            g = groups[key]
            total += g["sum"]
            calc = ("%d × %s" % (g["n"], eur(g["share"]))) if g["typ"] == "fix" else "Rechnung vom " + fdate(g["datum"])
            row(g["name"], calc, eur(r2(g["sum"])))
        if not order:
            pdf.text(L, "Keine Einträge", 10, gray=True)
            pdf.y -= 16
        pdf.line(L, R, dy=9)
        pdf.y -= 3
        row("Summe", "", eur(r2(total)), bold=True)
        pdf.y -= 18

    section("Anteil %s (bezahlt von %s)" % (nb, na), "A")
    section("Anteil %s (bezahlt von %s)" % (na, nb), "B")

    head("Zahlungen zum Ausgleich", ("Datum", "Wer an wen", "Betrag"))
    zs = sorted((z for z in state["zahlungen"].values() if int(num(z.get("jahr"))) == y),
                key=lambda z: str(z.get("datum") or ""))
    for z in zs:
        wer = ("%s an %s" % (na, nb)) if z.get("von") == "A" else ("%s an %s" % (nb, na))
        if z.get("notiz"):
            wer += " (%s)" % z.get("notiz")
        row(fdate(z.get("datum")), wer, eur(num(z.get("betrag"))))
    if not zs:
        pdf.text(L, "Für %d wurde noch nichts bezahlt" % y, 10, gray=True)
        pdf.y -= 16
    pdf.y -= 18

    pdf.need(170)
    pdf.text(L, "Ergebnis", 13, bold=True)
    pdf.y -= 20
    row("Anteil %s" % nb, "", eur(s["a"]))
    row("Anteil %s" % na, "", eur(-s["b"]))
    row("Zahlungen von %s" % nb, "", eur(-s["pb"]))
    row("Zahlungen von %s" % na, "", eur(s["pa"]))
    row("Übertrag aus Vorjahren", "", eur(c))
    pdf.line(L, R, w=1.2, dy=9)
    pdf.y -= 8
    if abs(tot) < 0.005:
        label = "Alles ausgeglichen"
    else:
        label = "Offen von %s an %s" % ((nb, na) if tot > 0 else (na, nb))
    pdf.text(L, label, 14, bold=True)
    pdf.text(R, eur(abs(tot)), 14, bold=True, right=True)
    pdf.y -= 60
    pdf.need(40)
    pdf.text(L, "Bezahlt am: ______________________", 10)
    pdf.text(M, "Unterschrift: ______________________", 10)
    return pdf.render()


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
    server_version = "Familienkasse/1.3"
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
        elif parts == ["api", "abrechnung.pdf"]:
            q = self.path.split("?", 1)[1] if "?" in self.path else ""
            m = re.search(r"(?:^|&)jahr=(\d{4})(?:&|$)", q)
            y = int(m.group(1)) if m else time.localtime().tm_year
            with lock:
                data = abrechnung_pdf(STATE, y)
            self.reply(200, data, "application/pdf",
                       {"Content-Disposition": 'attachment; filename="Abrechnung-%d.pdf"' % y})
        elif len(parts) == 3 and parts[:2] == ["api", "beleg"] and FID_RE.match(parts[2]):
            path = os.path.join(BELEG_DIR, parts[2])
            if not os.path.isfile(path):
                self.reply(404, {"error": "Beleg nicht gefunden"})
                return
            with open(path, "rb") as fh:
                data = fh.read()
            ext = parts[2].rsplit(".", 1)[1]
            self.reply(200, data, BELEG_CTYPE[ext],
                       {"Content-Disposition": 'inline; filename="Beleg.%s"' % ext,
                        "X-Content-Type-Options": "nosniff"})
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

    def beleg_upload(self):
        ctype = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        ext = BELEG_TYPES.get(ctype)
        if not ext:
            self.reply(415, {"error": "Nur PDF, JPG, PNG oder WebP"})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            size = -1
        if size <= 0 or size > MAX_BELEG:
            self.close_connection = True
            self.reply(413, {"error": "Datei zu gross"})
            return
        data = self.rfile.read(size)
        if len(data) != size or not beleg_ok(ext, data[:16]):
            self.reply(400, {"error": "Datei passt nicht zum Typ"})
            return
        os.makedirs(BELEG_DIR, exist_ok=True)
        fid = "%s.%s" % (os.urandom(10).hex(), ext)
        tmp = os.path.join(BELEG_DIR, "." + fid + ".tmp")
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, os.path.join(BELEG_DIR, fid))
        self.reply(200, {"id": fid, "typ": ext, "size": size})

    def do_POST(self):
        global STATE
        if not self.allowed():
            return
        if self.route() == ["api", "beleg"]:
            self.beleg_upload()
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
    belege_aufraeumen(STATE)
    print("Familienkasse laeuft auf Port %d, Daten in %s" % (PORT, FILE), flush=True)
    print("Sensoren: %s, Zeitzone: %s" % ("an" if TOKEN else "aus", time.strftime("%Z")), flush=True)
    threading.Thread(target=push_loop, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
