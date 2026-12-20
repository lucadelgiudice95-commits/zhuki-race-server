"""Gironi settimanali per il servizio HTTP di Zhuki Race."""
import json
import os
import re
import time
from functools import lru_cache
from pathlib import Path

NOMI = ("Guscio", "Esploratore", "Sentinella", "Custode", "Scarabeo", "Cacciatore",
        "Predatore", "Monarca", "Imperiale", "Titano", "Supremo", "Sovrano")
SALGONO = (11, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1, 0)
SCENDONO = (0, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15)
SOGLIE = (0, 50, 150, 300, 500, 800, 1200, 1700, 2300, 3000, 3900, 5000)
RARITA_PREMI = ('comune', 'comune', 'raro', 'raro', 'raro', 'epico',
                'epico', 'epico', 'leggendario', 'leggendario', 'leggendario', 'mitico')
FOGLIE_PREMI = (150, 200, 250, 300, 350, 425, 500, 575, 650, 750, 850, 1000)
SCARABINI_PREMI = (500, 650, 800, 1000, 1250, 1500, 1800, 2100, 2500, 3000, 3500, 4000)
TITOLI = json.loads(Path(__file__).with_name("titoli.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def firebase():
    from firebase_admin import credentials, firestore, initialize_app
    app = initialize_app(credentials.Certificate(json.loads(os.environ["ZHUKI_FIREBASE_ADMIN_JSON"])),
                         {"projectId": "zhuki-race"})
    return app, firestore.client(app)


def config(testo):
    sezioni = {}
    corrente = None
    if not isinstance(testo, str):
        return sezioni
    for riga in testo.splitlines():
        sezione = re.fullmatch(r"\[([^\]]+)\]", riga.strip())
        if sezione:
            corrente = sezioni.setdefault(sezione[1], {})
            continue
        coppia = re.fullmatch(r"([\w-]+)\s*=\s*(.+)", riga)
        if corrente is not None and coppia:
            try:
                corrente[coppia[1]] = json.loads(coppia[2])
            except ValueError:
                pass
    return sezioni


def intero(valore, minimo=0, massimo=2147483647):
    return min(massimo, max(minimo, valore)) if type(valore) is int else minimo


def snapshot(documento):
    try:
        file = json.loads((documento.to_dict() or {}).get("snapshot", ""))
    except (TypeError, ValueError):
        return {}
    if not isinstance(file, dict):
        return {}
    ranghi = config(file.get("ranghi.cfg"))
    stagione = ranghi.get("stagione", {})
    profilo = config(file.get("profilo.cfg")).get("giocatore", {})
    titoli = config(file.get("titoli_giocatore.cfg")).get("titoli", {})
    titolo = titoli.get("equipaggiato")
    titolo = "piaggio" if titolo is True else titolo if isinstance(titolo, str) else ""
    possiede_titolo = titoli.get("scavatore_reale" if titolo == "piaggio" else titolo) is True
    totale = intero(ranghi.get("ranghi", {}).get("elitre"))
    return {
        "rango_iniziale": sum(totale >= soglia for soglia in SOGLIE),
        "settimana": intero(stagione.get("settimana"), -1),
        "gare": intero(stagione.get("gare")), "punti": intero(stagione.get("elitre")),
        "punteggio_netto": stagione.get("punteggio_netto") is True,
        "ricevute": config(file.get("save.cfg")).get("scarabei_riscossi", {}),
        "profilo": {"nickname": str(profilo.get("nickname") or "Giocatore")[:32],
                    "avatar": intero(profilo.get("avatar"), 1, 12),
                    "cornice": intero(profilo.get("cornice"), 1, 12),
                    "titolo": TITOLI.get(titolo, "") if possiede_titolo else ""},
    }


def ordine(membri):
    return sorted(membri.values(), key=lambda m: (-m["elitre_stagione"], m["ingresso"], m["id"]))


def risultato(id_premio, rango, posto, totale, gare):
    sale = SALGONO[rango - 1] * totale // 50 if totale >= 10 else 0
    if totale == 1 and rango < len(NOMI):
        sale = 1
    scende = SCENDONO[rango - 1] * totale // 50 if totale >= 10 else 0
    fascia = 0 if posto <= sale else 2 if posto > totale - scende else 1
    destinazione = rango + (1, 0, -1)[fascia]
    premio = gare >= 5
    scarabeo = fascia == 0 or rango == 12 and posto == 1
    indice_rango = rango - 1
    return {
        "id": id_premio, "rango": rango, "posto": posto,
        "fascia": fascia, "destinazione": destinazione,
        "risultato": ("Promosso a ", "Rimani in ", "Retrocesso a ")[fascia] + NOMI[destinazione - 1],
        "scarabeo": RARITA_PREMI[indice_rango] if premio and scarabeo else "",
        "foglie": FOGLIE_PREMI[indice_rango] if premio and fascia == 1 and not scarabeo else 0,
        "scarabini": SCARABINI_PREMI[indice_rango] if premio and fascia == 1 and not scarabeo else 0,
        "bonus_podio": (1000, 600, 350)[posto - 1] if premio and posto <= 3 else 0,
    }


def particolari(tx, db, uid, azione, id_premio):
    now = int(time.time())
    settimana = (now - 345600) // 604800
    fine = 345600 + (settimana + 1) * 604800
    gruppi = db.collection("zhuki_gironi")
    account_ref = db.collection("zhuki_stagioni_account").document(uid)
    account_doc = account_ref.get(transaction=tx)
    save = db.collection("zhuki_salvataggi").document(uid).get(transaction=tx)
    if not save.exists:
        return {"messaggio": "Sincronizza il profilo Google per partecipare"}
    dati = snapshot(save)
    if not dati:
        return {"messaggio": "Il profilo sincronizzato è illeggibile"}
    account = account_doc.to_dict() or {"rango": dati["rango_iniziale"], "gruppo": "", "archivio": []}
    rango = account["rango"]
    archivio = list(account["archivio"])
    vecchio = gruppi.document(account["gruppo"]).get(transaction=tx) if account["gruppo"] else None
    precedente = vecchio.to_dict() if vecchio and vecchio.exists else None
    attuale = precedente is not None and precedente["settimana"] == settimana
    esiti_da_salvare = None
    if precedente and not attuale:
        esiti = precedente.get("esiti")
        if esiti is None:
            ordinati = ordine(precedente["membri"])
            esiti = {
                m["id"]: risultato(f'girone_{precedente["settimana"]}_{m["id"]}',
                                   precedente["rango"], i, len(ordinati), m["gare"])
                for i, m in enumerate(ordinati, 1)
            }
            esiti_da_salvare = {"rango": precedente["rango"], "settimana": precedente["settimana"], "esiti": esiti}
        proprio = esiti.get(uid)
        if proprio:
            rango = proprio["destinazione"]
            archivio.append(proprio)
    ricevute = dati["ricevute"]
    pendenti = [e for e in archivio if ricevute.get(e["id"]) is not True
                and any(e[k] for k in ("scarabeo", "foglie", "scarabini", "bonus_podio"))]
    ultimo = archivio[-1] if archivio else None
    archivio = list(pendenti)
    if ultimo and ultimo not in archivio:
        archivio.append(ultimo)

    partecipa = dati["settimana"] == settimana and dati["gare"] > 0
    gruppo = precedente if attuale else None
    ref = vecchio.reference if attuale else None
    indice_ref = None
    indice_originale = None
    if not attuale and partecipa:
        indice_ref = db.collection("zhuki_indici_gironi").document(f"{settimana}_{rango}")
        indice_originale = (indice_ref.get(transaction=tx).to_dict() or {}).get("indice")
        indice = indice_originale or 1
        ref = gruppi.document(f"{settimana}_{rango}_{indice}")
        gruppo = ref.get(transaction=tx).to_dict()
        if gruppo and len(gruppo["membri"]) >= 50:
            indice += 1
            ref = gruppi.document(f"{settimana}_{rango}_{indice}")
            gruppo = None

    if esiti_da_salvare is not None:
        tx.set(vecchio.reference, esiti_da_salvare)
    if ref is not None:
        gruppo = gruppo or {"settimana": settimana, "rango": rango, "membri": {}}
        prima = gruppo["membri"].get(uid)
        membro = dict(prima or {"id": uid, "ingresso": now, "elitre_stagione": 0, "gare": 0})
        membro.update(dati["profilo"])
        if partecipa:
            # Il nuovo client salva il punteggio netto: deve poter diminuire.
            # Un client precedente non può sovrascrivere i punti già migrati.
            if dati["punteggio_netto"]:
                membro["elitre_stagione"] = dati["punti"]
                membro["punteggio_netto"] = True
            elif not membro.get("punteggio_netto"):
                membro["elitre_stagione"] = max(membro["elitre_stagione"], dati["punti"])
            membro["gare"] = max(membro["gare"], dati["gare"])
        if membro != prima:
            gruppo["membri"][uid] = membro
            tx.set(ref, gruppo)
        if indice_ref is not None and indice_originale != indice:
            tx.set(indice_ref, {"indice": indice})
    nuovo = {"rango": rango, "gruppo": ref.id if ref is not None else "", "archivio": archivio}
    if not account_doc.exists or account != nuovo:
        tx.set(account_ref, nuovo)

    if azione == "riscuoti":
        da_riscuotere = next((e for e in pendenti if e["id"] == id_premio), None)
        return {"ok": True, "premio": da_riscuotere} if da_riscuotere else {
            "ok": ricevute.get(id_premio) is True, "messaggio": "Premio non disponibile"}
    esito = pendenti[0] if pendenti else ultimo
    return {"uid": uid, "rango": rango, "chiusura_unix": fine,
            "giocatori": ordine(gruppo["membri"]) if gruppo else [],
            "esito": {**esito, "riscosso": ricevute.get(esito["id"]) is True} if esito else {}}


def richiesta_gironi(authorization, dati):
    token = re.fullmatch(r"Bearer (\S+)", authorization)
    if not token:
        return 401, {"messaggio": "Accedi con Google per partecipare"}
    azione = dati.get("azione")
    id_premio = dati.get("id", "")
    if azione not in ("carica", "riscuoti") or not isinstance(id_premio, str) or len(id_premio) > 200:
        return 400, {"messaggio": "Richiesta non valida"}
    from firebase_admin import auth
    from google.cloud.firestore import transactional

    app, db = firebase()
    try:
        uid = auth.verify_id_token(token[1], app=app, check_revoked=True)["uid"]
    except (auth.InvalidIdTokenError, auth.UserNotFoundError, auth.UserDisabledError, ValueError):
        return 401, {"messaggio": "Sessione Google scaduta"}
    esito = transactional(particolari)(db.transaction(), db, uid, azione, id_premio)
    return 200, esito
