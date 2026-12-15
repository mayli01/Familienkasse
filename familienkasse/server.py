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


class Handler(BaseHTTPRequestHandler):
    server_version = "Familienkasse/1.0"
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


if __name__ == "__main__":
    os.makedirs(DATA_DIR, exist_ok=True)
    STATE = load()
    print("Familienkasse laeuft auf Port %d, Daten in %s" % (PORT, FILE), flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
