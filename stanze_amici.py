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
         "Mulino del Torrente", "Viale del Sole")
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
            elif gara["partenza"] is not None and adesso >= gara["partenza"]:
                posa = dati.get("posa")
                if isinstance(posa, list) and len(posa) == 7 and all(
                    type(v) in (int, float) and abs(v) <= 100000 for v in posa
                ):
                    gara["pose"][giocatore["id"]] = posa
                tempo = dati.get("tempo")
                if type(tempo) in (int, float) and math.isfinite(tempo) and 2 <= tempo <= min(600, adesso - gara["partenza"] + 2):
