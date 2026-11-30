"""Servizio HTTP per le sale d'attesa di Zhuki Race."""
import argparse
import json
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PISTE = ("Bosco Smeraldo", "Isola dei Relitti", "Serra delle Carnivore",
         "Mulino del Torrente", "Viale del Sole")
ALFABETO = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
STANZE = {}
BLOCCO = threading.Lock()
SCADENZA = 45


def pulisci_stanze(adesso):
    for codice, stanza in list(STANZE.items()):
        membri = stanza["membri"]
        if adesso - membri[stanza["host"]]["ultimo"] > SCADENZA:
            del STANZE[codice]
            continue
        for token, membro in list(membri.items()):
            if adesso - membro["ultimo"] > SCADENZA:
                del membri[token]


def richiesta(azione, dati):
    adesso = time.monotonic()
    with BLOCCO:
        pulisci_stanze(adesso)
        codice = dati.get("codice", "")
        token = dati.get("token", "")
        if azione == "crea":
            if len(STANZE) >= 256:
                return 503, {"errore": "Server pieno. Riprova tra poco."}
            pista = dati.get("pista")
            if type(pista) is not int or not 0 <= pista < len(PISTE):
                return 400, {"errore": "Scegli una pista valida."}
            capienza = dati.get("capienza", 6)
            if type(capienza) is not int or not 2 <= capienza <= 6:
                return 400, {"errore": "Scegli da 2 a 6 partecipanti."}
            codice = "".join(secrets.choice(ALFABETO) for _ in range(6))
            while codice in STANZE:
                codice = "".join(secrets.choice(ALFABETO) for _ in range(6))
            token = secrets.token_urlsafe(24)
            STANZE[codice] = {"host": token, "pista": pista, "capienza": capienza, "membri": {}}
        stanza = STANZE.get(codice)
        if stanza is None:
            return 404, {"errore": "Stanza chiusa o codice inesistente."}
        membri = stanza["membri"]
        if azione in ("crea", "entra"):
            if len(membri) >= stanza["capienza"]:
                return 409, {"errore": "La stanza è piena."}
            if azione == "entra":
                token = secrets.token_urlsafe(24)
            membri[token] = {"nome": dati.get("nome", "")[:20].strip() or "Giocatore",
                              "zhuki": dati.get("zhuki", "")[:30].strip() or "Piaggio",
                              "pronto": False, "ultimo": adesso}
        elif token not in membri:
            return 403, {"errore": "Sessione della stanza scaduta."}
        elif azione == "esci":
            if token == stanza["host"]:
                del STANZE[codice]
            else:
                del membri[token]
            return 200, {}
        elif azione == "pronto":
            membri[token]["pronto"] = dati.get("pronto") is True
        membri[token]["ultimo"] = adesso
        return 200, {
            "codice": codice, "token": token, "pista": PISTE[stanza["pista"]],
            "pronto": membri[token]["pronto"], "capienza": stanza["capienza"],
            "giocatori": [{k: membro[k] for k in ("nome", "zhuki", "pronto")} |
                          {"host": chiave == stanza["host"]}
                          for chiave, membro in membri.items()],
        }


class Gestore(BaseHTTPRequestHandler):
    timeout = 8

    def do_GET(self):
        if self.path != "/salute":
            self.send_error(404)
            return
        self.rispondi(200, {"stato": "ok"})

    def do_POST(self):
        azione = self.path.removeprefix("/stanze/")
        if not self.path.startswith("/stanze/") or azione not in {"crea", "entra", "stato", "pronto", "esci"}:
            self.send_error(404)
            return
        try:
            lunghezza = int(self.headers.get("Content-Length", "0"))
            if not 0 < lunghezza <= 2048:
                raise ValueError
            dati = json.loads(self.rfile.read(lunghezza))
            if not isinstance(dati, dict) or any(
                not isinstance(dati.get(k, ""), str) for k in ("codice", "token", "nome", "zhuki")
            ):
                raise ValueError
            stato, risposta = richiesta(azione, dati)
        except (ValueError, UnicodeError):
            stato, risposta = 400, {"errore": "Richiesta non valida."}
        self.rispondi(stato, risposta)

    def rispondi(self, stato, risposta):
        corpo = json.dumps(risposta).encode()
        self.send_response(stato)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8765")))
    parser.add_argument("--locale-temporaneo", action="store_true")
    args = parser.parse_args()
    with ThreadingHTTPServer((args.host, args.port), Gestore) as server:
        if not args.locale_temporaneo:
            server.serve_forever()
        else:
            server.timeout = 1
            ultima_attivita = time.monotonic()
            while time.monotonic() - ultima_attivita < 30:
                server.handle_request()
                with BLOCCO:
                    pulisci_stanze(time.monotonic())
                    if STANZE:
                        ultima_attivita = time.monotonic()
