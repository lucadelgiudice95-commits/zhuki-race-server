"""Servizio HTTP per le sale d'attesa di Zhuki Race."""
import argparse
import json
import math
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PISTE = ("Bosco Smeraldo", "Isola dei Relitti", "Serra delle Carnivore",
         "Mulino del Torrente", "Viale del Sole", "Canyon delle Lanterne")
ALFABETO = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
STANZE = {}
BLOCCO = threading.Lock()
SCADENZA = 45


def pulisci_stanze(adesso):
    for codice, stanza in list(STANZE.items()):
        membri = stanza["membri"]
        if not membri or (not stanza.get("gara") and adesso - membri[stanza["host"]]["ultimo"] > SCADENZA):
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
            if stanza.get("gara"):
                return 409, {"errore": "La gara è già iniziata."}
            if len(membri) >= stanza["capienza"]:
                return 409, {"errore": "La stanza è piena."}
            if azione == "entra":
                token = secrets.token_urlsafe(24)
            membri[token] = {"nome": dati.get("nome", "")[:20].strip() or "Giocatore",
                              "zhuki": dati.get("zhuki", "")[:30].strip() or "Piaggio",
                              "pronto": False, "ultimo": adesso, "id": secrets.token_hex(6)}
        elif token not in membri:
            return 403, {"errore": "Sessione della stanza scaduta."}
        elif azione == "esci":
            if token == stanza["host"] and not stanza.get("gara"):
                del STANZE[codice]
            else:
                del membri[token]
            return 200, {}
        elif azione == "pronto":
            membri[token]["pronto"] = dati.get("pronto") is True
        elif azione == "avvia":
            if token != stanza["host"]:
                return 403, {"errore": "Solo l’host può avviare."}
            if not stanza.get("gara"):
                if len(membri) < 2 or not all(m["pronto"] for m in membri.values()):
                    return 409, {"errore": "Servono almeno due giocatori, tutti pronti."}
                stanza["gara"] = {"partenza": None, "posti": [m["id"] for m in membri.values()],
                                  "pose": {}, "arrivi": {}, "scadenza": adesso + 60}
        elif azione in ("caricato", "gara"):
            gara = stanza.get("gara")
            if not gara:
                return 409, {"errore": "La gara non è stata avviata."}
            giocatore = membri[token]
            if azione == "caricato":
                giocatore["caricato"] = True
            elif (not gara.get("conclusa", False) and gara["partenza"] is not None
                  and gara["partenza"] <= adesso <= gara.get("fine_arrivi", math.inf)):
                posa = dati.get("posa")
                if isinstance(posa, list) and len(posa) == 7 and all(
                    type(v) in (int, float) and abs(v) <= 100000 for v in posa
                ):
                    gara["pose"][giocatore["id"]] = posa
                tempo = dati.get("tempo")
                if type(tempo) in (int, float) and math.isfinite(tempo) and 2 <= tempo <= min(600, adesso - gara["partenza"] + 2):
                    gara["arrivi"].setdefault(giocatore["id"], tempo)
                    gara.setdefault("fine_arrivi", adesso + 8.0)
        membri[token]["ultimo"] = adesso
        gara = stanza.get("gara")
        stato_gara = {}
        if gara:
            if gara["partenza"] is None and len(membri) >= 2 and all(m.get("caricato") for m in membri.values()):
                gara["partenza"] = adesso + 5
            partenza = gara["partenza"]
            attivi = {m["id"] for m in membri.values()}
            conclusa = gara.get("conclusa", False) or len(attivi) < 2 or (partenza is None and adesso >= gara["scadenza"]) or (
                partenza is not None and (attivi <= gara["arrivi"].keys() or adesso >= gara.get("fine_arrivi", math.inf)
                                            or adesso >= partenza + 600))
            if not gara.get("conclusa", False) and (adesso >= gara.get("prossima_classifica", 0) or conclusa):
                posti = gara["posti"]
                gara["classifica"] = sorted(posti, key=lambda id_giocatore: (
                    id_giocatore not in attivi and id_giocatore not in gara["arrivi"],
                    gara["arrivi"].get(id_giocatore, math.inf),
                    -gara["pose"].get(id_giocatore, [0, 0, 0, 0, 0, 0, -1.5])[6],
                    posti.index(id_giocatore)))
                gara["prossima_classifica"] = adesso + 0.4
                gara["conclusa"] = conclusa
            stato_gara = {"pista": stanza["pista"], "posti": gara["posti"],
                          "secondi": -999 if partenza is None else partenza - adesso,
                          "pose": gara["pose"], "arrivi": gara["arrivi"], "classifica": gara["classifica"], "conclusa": conclusa}
        return 200, {
            "codice": codice, "token": token, "pista": PISTE[stanza["pista"]],
            "pronto": membri[token]["pronto"], "capienza": stanza["capienza"],
            "id": membri[token]["id"], "host": token == stanza["host"], "gara": stato_gara,
            "giocatori": [{k: membro[k] for k in ("nome", "zhuki", "pronto", "id")} |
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
        if self.path in ("/gironi", "/classificata", "/account", "/pass_zhuki") or self.path.startswith("/corse_classificate/"):
            self.gestisci_gironi()
            return
        azione = self.path.removeprefix("/stanze/")
        if not self.path.startswith("/stanze/") or azione not in {"crea", "entra", "stato", "pronto", "esci", "avvia", "caricato", "gara"}:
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

    def gestisci_gironi(self):
        try:
            lunghezza = int(self.headers.get("Content-Length", "0"))
            limite = 4600000 if self.path == "/account" else 32768 if self.path == "/classificata" else 8192
            if not 0 < lunghezza <= limite:
                raise ValueError
            dati = json.loads(self.rfile.read(lunghezza))
            if not isinstance(dati, dict):
                raise ValueError
        except (ValueError, UnicodeError):
            self.rispondi(400, {"messaggio": "Richiesta non valida"})
            return
        try:
            if self.path.startswith("/corse_classificate/"):
                from corse_classificate import richiesta_corsa
                stato, risposta = richiesta_corsa(self.path.rsplit("/", 1)[-1], dati)
                self.rispondi(stato, risposta)
                return
            if self.path == "/account":
                from account import richiesta_account as gestore
            elif self.path == "/classificata":
                from ricerca_classificata import richiesta_classificata as gestore
            elif self.path == "/pass_zhuki":
                from pass_zhuki import richiesta_pass_zhuki as gestore
            else:
                from gironi import richiesta_gironi as gestore
            stato, risposta = gestore(self.headers.get("Authorization", ""), dati)
        except Exception as errore:
            self.log_error("API Zhuki: %s", type(errore).__name__)
            stato, risposta = 503, {"messaggio": "Operazione online temporaneamente non disponibile. Riprova."}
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
    if os.environ.get("ZHUKI_FIREBASE_ADMIN_JSON"):
        from account import controlla_eliminazioni
        threading.Thread(target=controlla_eliminazioni, daemon=True).start()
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

