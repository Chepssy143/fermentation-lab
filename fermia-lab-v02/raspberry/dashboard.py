"""Petit serveur web du tableau de bord Fermia (bibliotheque standard seulement, rien a installer)."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def demarrer(hote: str, port: int, fournir_donnees, commander, fichier_html: Path) -> None:
    class Handler(BaseHTTPRequestHandler):
        def _envoyer(self, code: int, corps: bytes, type_mime: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", type_mime)
            self.send_header("Content-Length", str(len(corps)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(corps)

        def do_GET(self) -> None:
            if self.path in ("/", "/index.html"):
                self._envoyer(200, fichier_html.read_bytes(), "text/html; charset=utf-8")
            elif self.path.startswith("/api/etat"):
                corps = json.dumps(fournir_donnees(), ensure_ascii=False).encode("utf-8")
                self._envoyer(200, corps, "application/json; charset=utf-8")
            else:
                self._envoyer(404, b"introuvable", "text/plain")

        def do_POST(self) -> None:
            if self.path != "/api/cmd":
                return self._envoyer(404, b"introuvable", "text/plain")
            try:
                n = min(int(self.headers.get("Content-Length", 0)), 1024)
                cmd = str(json.loads(self.rfile.read(n) or b"{}").get("cmd", ""))
            except (ValueError, TypeError):
                return self._envoyer(400, b'{"ok":false}', "application/json")
            local = self.client_address[0] in ("127.0.0.1", "::1")
            ok, msg = commander(cmd, local)
            self._envoyer(200 if ok else 403, json.dumps({"ok": ok, "msg": msg}).encode(), "application/json")

        def log_message(self, *args) -> None:       # pas de bruit dans le terminal
            pass

    serveur = ThreadingHTTPServer((hote, port), Handler)
    threading.Thread(target=serveur.serve_forever, daemon=True, name="dashboard").start()
