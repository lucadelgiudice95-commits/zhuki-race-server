"""Endpoint di ricerca. Le assegnazioni restano nel server delle stanze."""
import json

from coda_classificata import CodaClassificata, Pilota
from corse_classificate import sessione
from gironi import config, firebase, intero, snapshot

CODA = CodaClassificata((
    ("FogliaNinja", "piaggio"), ("TurboGuscio", "briciola"),
    ("ZampaFuriosa", "sguscio"), ("MuschioX", "zoppino"), ("Sprintino", "ruggino"),
))


def richiesta_classificata(authorization, dati):
    intestazione, _, token = authorization.partition(" ")
    if intestazione != "Bearer" or not token or " " in token:
        return 401, {"messaggio": "Accedi con Google per giocare in Classificata"}
    azione = dati.get("azione")
    if azione not in ("cerca", "annulla"):
        return 400, {"messaggio": "Richiesta di ricerca non valida"}

    from firebase_admin import auth

    app, db = firebase()
    try:
        uid = auth.verify_id_token(token, app=app)["uid"]
    except (auth.InvalidIdTokenError, ValueError):
        return 401, {"messaggio": "Sessione Google scaduta"}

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
    gara = CODA.cerca(Pilota(uid, profilo["profilo"]["nickname"], zhuki, livello))
    return 200, {"gara": sessione(gara, uid)} if gara else CODA.stato(uid)
