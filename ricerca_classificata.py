"""Endpoint di ricerca. Le assegnazioni restano nel server delle stanze."""
import json

from coda_classificata import CodaClassificata, Pilota, PISTE_LEGACY
from corse_classificate import sessione
from gironi import config, firebase, intero, snapshot

CODA = CodaClassificata((
    ("FogliaNinja", "piaggio"), ("TurboGuscio", "briciola"),
    ("ZampaFuriosa", "sguscio"), ("MuschioX", "zoppino"), ("Sprintino", "ruggino"),
))


def piste_client(dati):
    # Client anteriori a questo protocollo riconoscono solo Magma nel sorteggio.
    if "piste" not in dati:
        return PISTE_LEGACY
    piste = dati["piste"]
    if not isinstance(piste, list) or not 1 <= len(piste) <= 64:
        raise ValueError("Catalogo non valido")
    for percorso in piste:
        if (not isinstance(percorso, str) or len(percorso) > 200
                or not percorso.startswith("res://PISTE/") or not percorso.endswith(".tscn")
                or "\\" in percorso or any(ord(c) < 32 or ord(c) == 127 for c in percorso)
                or any(p in ("", ".", "..") for p in percorso[len("res://PISTE/"):].split("/"))):
            raise ValueError("Percorso pista non valido")
    return tuple(sorted(set(piste)))


def richiesta_classificata(authorization, dati):
    intestazione, _, token = authorization.partition(" ")
    if intestazione != "Bearer" or not token or " " in token:
        return 401, {"messaggio": "Accedi con Google per giocare in Classificata"}
    azione = dati.get("azione")
    if azione not in ("cerca", "annulla"):
        return 400, {"messaggio": "Richiesta di ricerca non valida"}

    try:
        piste = piste_client(dati) if azione == "cerca" else PISTE_LEGACY
    except ValueError:
        return 400, {"messaggio": "Catalogo piste non valido. Aggiorna il gioco."}

    from firebase_admin import auth

    app, db = firebase()
    from account import blocco_account

    try:
        uid = auth.verify_id_token(token, app=app, check_revoked=True)["uid"]
    except (auth.InvalidIdTokenError, auth.UserNotFoundError, auth.UserDisabledError, ValueError):
        return 401, {"messaggio": "Sessione Google scaduta"}

    with blocco_account(uid):
        return _ricerca(db, uid, azione, piste)


def _ricerca(db, uid, azione, piste=PISTE_LEGACY):

    if azione == "annulla":
        gara = CODA.annulla(uid)
        if gara:
            from corse_classificate import richiesta_corsa
            richiesta_corsa("esci", sessione(gara, uid))
        return 200, {"in_coda": False}

    documento = db.collection("zhuki_salvataggi").document(uid).get()
    profilo = snapshot(documento) if documento.exists else {}
    if not profilo:
        return 409, {"messaggio": "Sincronizza il profilo prima di cercare una gara"}
    file = json.loads(documento.to_dict()["snapshot"])
    comune = config(file.get("save.cfg"))
    zhuki = comune.get("player", {}).get("zhuki_principale", "piaggio")
    if not isinstance(zhuki, str) or not zhuki.isascii() or not zhuki.isalnum():
        zhuki = "piaggio"
    zhuki = zhuki.lower()
    livello = intero(comune.get("progressi", {}).get(zhuki), 1, 30)
    livelli = config(file.get("livelli.cfg")).get("giocatore", {})
    livello_account = intero(livelli.get("livello"), 1, 99)
    gara = CODA.cerca(Pilota(uid, profilo["profilo"]["nickname"], zhuki, livello, livello_account, piste))
    return 200, {"gara": sessione(gara, uid)} if gara else CODA.stato(uid)
