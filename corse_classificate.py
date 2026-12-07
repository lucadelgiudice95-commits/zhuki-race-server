"""Sessioni della Classificata. Il server fissa griglia, partenza e ordine d'arrivo."""
from dataclasses import asdict
from math import isfinite, inf
from secrets import choice, token_urlsafe
from threading import Lock
from time import monotonic

PISTE = (
    "res://PISTE/BoscoSmeraldo/vegetazione.tscn",
    "res://PISTE/IsolaDeiRelitti/isola_dei_relitti.tscn",
    "res://PISTE/SerraCarnivore/serra.tscn",
    "res://PISTE/MulinoTorrente/mulino.tscn",
    "res://PISTE/CittaScambi/citta.tscn",
    "res://PISTE/CanyonLanterne/main.tscn",
)
ELITRE = (5, 3, 1, -1, -3, -5)
ATTESA_ARRIVI = 8.0
BLOCCO = Lock()
CORSE = {}

def sessione(gara, uid):
    with BLOCCO:
        ora = monotonic()
        for id_gara, corsa in list(CORSE.items()):
            if ora - corsa["creata"] > 720:
                del CORSE[id_gara]
        if gara.id not in CORSE:
            reali = [p.id for p in gara.concorrenti if not p.bot]
            CORSE[gara.id] = {
                "creata": ora, "gara": gara, "host": reali[0], "pista": choice(PISTE),
                "token": {p: token_urlsafe(27) for p in reali},
                "caricati": set(), "usciti": set(), "contatti": {p: ora for p in reali}, "partenza": None,
                "pose": {}, "arrivi": {}, "classifica": [], "conclusa": False,
            }
        corsa = CORSE[gara.id]
        return {
            "url": "https://zhuki-race-server.onrender.com", "codice": gara.id,
            "token": corsa["token"][uid], "id": uid,
            "giocatori": [asdict(p) for p in gara.concorrenti],
            "posti": [p.id for p in gara.concorrenti], "pista": corsa["pista"],
            "classificata": True, "host_bot": corsa["host"] == uid, "seed": gara.seed,
        }

def elimina_gare_account(uid):
    with BLOCCO:
        for codice, corsa in list(CORSE.items()):
            if uid in corsa["token"]:
                del CORSE[codice]


def campione(corsa, concorrente, dati, ora):
    if not isinstance(dati, dict):
        return
    posa = dati.get("posa")
    if isinstance(posa, list) and len(posa) == 7 and all(
        type(v) in (int, float) and abs(v) < 100000 for v in posa
    ):
        corsa["pose"][concorrente] = posa
    tempo = dati.get("tempo")
    trascorso = ora - corsa["partenza"]
    if type(tempo) in (int, float) and isfinite(tempo) and 2 <= tempo <= min(600, trascorso + 2):
        corsa["arrivi"].setdefault(concorrente, tempo)
        corsa.setdefault("fine_arrivi", ora + ATTESA_ARRIVI)

def assente(corsa, uid, ora):
    return uid not in corsa["arrivi"] and ora - corsa["contatti"][uid] > 22

def richiesta_corsa(azione, dati):
    if azione not in {"caricato", "gara", "esci"}:
        return 404, {"errore": "Operazione non disponibile"}
    codice = dati.get("codice")
    token = dati.get("token")
    if not isinstance(codice, str) or not isinstance(token, str):
        return 400, {"errore": "Sessione non valida"}
    with BLOCCO:
        ora = monotonic()
        corsa = CORSE.get(codice)
        if not corsa or ora - corsa["creata"] > 720:
            return 404, {"errore": "Gara chiusa"}
        uid = next((p for p, chiave in corsa["token"].items() if token == chiave), None)
        if uid is None:
            return 403, {"errore": "Sessione non valida"}
        griglia = corsa["gara"].concorrenti
        bots = {p.id for p in griglia if p.bot}
        attivi = set(corsa["token"]) - corsa["usciti"]
        if not corsa["conclusa"]:
            if uid in attivi:
                corsa["contatti"][uid] = ora
            if corsa["partenza"] is not None:
                assenti = {p for p in attivi if assente(corsa, p, ora)}
                corsa["usciti"].update(assenti)
                attivi -= assenti
            if azione == "esci":
                corsa["usciti"].add(uid)
                attivi.discard(uid)
            elif azione == "caricato":
                corsa["caricati"].add(uid)
            if corsa["partenza"] is None and attivi and attivi <= corsa["caricati"]:
                corsa["partenza"] = ora + 5
            partenza = corsa["partenza"]
            if (azione == "gara" and partenza is not None and ora >= partenza
                    and ora < corsa.get("fine_arrivi", inf) and uid in attivi):
                campione(corsa, uid, dati, ora)
                dati_bot = dati.get("bot")
                if uid == corsa["host"] and isinstance(dati_bot, dict):
                    for id_bot in bots:
                        campione(corsa, id_bot, dati_bot.get(id_bot), ora)
            annullata = not attivi or (not corsa["arrivi"] and bool(bots) and corsa["host"] not in attivi and not bots <= corsa["arrivi"].keys())
            annullata |= partenza is None and ora - corsa["creata"] > 60
            scadenza = corsa.get("fine_arrivi")
            scaduta = scadenza is not None and ora >= scadenza
            conclusa = (annullata or scaduta or
                        (scadenza is None and partenza is not None and ora - partenza >= 240))
            if conclusa:
                corsa["conclusa"] = True
                corsa["annullata"] = annullata
                corsa["validi"] = set() if annullata else (
                    attivi | (set(corsa["arrivi"]) & set(corsa["token"])))
                corsa["classifica"] = sorted((p.id for p in griglia), key=lambda p: (
                    p in corsa["usciti"] and p not in corsa["arrivi"],
                    corsa["arrivi"].get(p, inf), -corsa["pose"].get(p, [0]*7)[6], p))
        partenza = corsa["partenza"]
        arrivi = corsa["arrivi"]
        classifica = corsa["classifica"]
        esito_valido = uid in corsa.get("validi", ())
        punti = ELITRE[classifica.index(uid)] if esito_valido else None
        return 200, {
            "giocatori": [{"id": p.id} for p in griglia if p.id not in corsa["usciti"]],
            "gara": {"secondi": -999 if partenza is None else partenza - ora,
                     "pose": corsa["pose"].copy(), "arrivi": arrivi.copy(),
                     "classifica": list(classifica), "conclusa": corsa["conclusa"],
                     "annullata": corsa.get("annullata", False),
                     "esito_valido": esito_valido, "elitre": punti},
        }
