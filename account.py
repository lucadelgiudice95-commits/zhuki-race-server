"""Ciclo di vita del profilo Google di Zhuki Race."""
import json
import logging
import time
import re
from threading import Lock

from gironi import firebase
from pass_zhuki import RACCOLTA_RISCATTI

BLOCCHI_ACCOUNT = tuple(Lock() for _ in range(64))
FILE_PROFILO = "zhuki_salvataggi"
FILE_CONSENTITI = frozenset({
    "bozzoli_zhuki.cfg", "livelli.cfg", "monete.cfg", "notifiche_viste.cfg", "profilo.cfg",
    "ranghi.cfg", "record_prova_a_tempo.cfg", "save.cfg", "scarabei.cfg", "titoli_giocatore.cfg",
    "trofei.cfg", "vittorie_gara_libera.cfg",
})


def blocco_account(uid):
    return BLOCCHI_ACCOUNT[hash(uid) % len(BLOCCHI_ACCOUNT)]


def _congela(tx, db, uid):
    tx.set(db.collection(FILE_PROFILO).document(uid), {"eliminazione": True})
    for raccolta in ("zhuki_classifiche", "zhuki_stagioni_account", RACCOLTA_RISCATTI):
        tx.delete(db.collection(raccolta).document(uid))


def _rimuovi_dal_girone(tx, ref, uid):
    documento = ref.get(transaction=tx)
    if not documento.exists:
        return
    dati = documento.to_dict()
    modifiche = {}
    for campo in ("membri", "esiti"):
        if uid in dati.get(campo, {}):
            del dati[campo][uid]
            modifiche[campo] = dati[campo]
    if modifiche:
        tx.update(ref, modifiche)


def _svuota_gironi(db, uid, transactional):
    # La raccolta include i gironi conclusi, anche di stagioni remote.
    gruppi = db.collection("zhuki_gironi").order_by("__name__")
    cursore = None
    while True:
        pagina = gruppi.limit(150)
        if cursore is not None:
            pagina = pagina.start_after(cursore)
        documenti = list(pagina.stream())
        if not documenti:
            return
        for documento in documenti:
            dati = documento.to_dict()
            if any(uid in dati.get(campo, {}) for campo in ("membri", "esiti")):
                transactional(_rimuovi_dal_girone)(db.transaction(), documento.reference, uid)
        cursore = documenti[-1]


def _elimina(db, auth, app, uid, transactional):
    from corse_classificate import elimina_gare_account
    from ricerca_classificata import CODA

    transactional(_congela)(db.transaction(), db, uid)
    _svuota_gironi(db, uid, transactional)
    CODA.elimina_account(uid)
    elimina_gare_account(uid)
    ref = db.collection(FILE_PROFILO).document(uid)
    ref.set({"eliminazione": True, "pulizia_completata": True})
    try:
        auth.delete_user(uid, app=app)
    except auth.UserNotFoundError:
        pass  # Richiesta ripetuta dopo la rimozione dell'utente Auth.
    ref.delete()
    return 200, {"ok": True}


def riprendi_eliminazioni():
    from firebase_admin import auth
    from google.cloud.firestore import transactional
    from google.cloud.firestore_v1.base_query import FieldFilter

    app, db = firebase()
    pendenti = db.collection(FILE_PROFILO).where(filter=FieldFilter("eliminazione", "==", True))
    for documento in pendenti.stream():
        uid = documento.id
        blocco = blocco_account(uid)
        if not blocco.acquire(blocking=False):
            continue
        try:
            corrente = documento.reference.get()
            if corrente.exists and corrente.to_dict().get("eliminazione") is True:
                _elimina(db, auth, app, uid, transactional)
        except Exception as errore:
            logging.warning("Eliminazione in attesa di ripresa: %s", type(errore).__name__)
        finally:
            blocco.release()


def controlla_eliminazioni():
    while True:
        try:
            riprendi_eliminazioni()
        except Exception as errore:
            logging.warning("Controllo eliminazioni temporaneamente non disponibile: %s", type(errore).__name__)
        time.sleep(60)


def _crea(tx, ref, snapshot, verifica):
    if ref.get(transaction=tx).exists:
        return False
    verifica()
    tx.create(ref, {"snapshot": snapshot})
    return True


def richiesta_account(authorization, dati):
    intestazione = re.fullmatch(r"Bearer (\S+)", authorization)
    if not intestazione:
        return 401, {"messaggio": "Accedi con Google per gestire l’account"}
    azione = dati.get("azione")
    snapshot = dati.get("snapshot")
    if azione == "crea":
        if not isinstance(snapshot, str) or len(snapshot.encode("utf-8")) > 750000:
            return 400, {"messaggio": "Salvataggio non valido"}
        try:
            contenuto = json.loads(snapshot)
            valido = isinstance(contenuto, dict) and all(
                nome in FILE_CONSENTITI and isinstance(testo, str) for nome, testo in contenuto.items()
            )
        except (ValueError, RecursionError):
            valido = False
        if not valido:
            return 400, {"messaggio": "Salvataggio non valido"}
    elif azione != "elimina":
        return 400, {"messaggio": "Operazione account non valida"}

    from firebase_admin import auth
    from google.cloud.firestore import transactional

    app, db = firebase()
    token = intestazione[1]

    def verifica():
        return auth.verify_id_token(token, app=app, check_revoked=True)

    try:
        identita = auth.verify_id_token(token, app=app)
        uid = identita["uid"]
        # Serializza creazioni e cancellazioni sul servizio Render.
        with blocco_account(uid):
            if azione == "crea":
                ref = db.collection(FILE_PROFILO).document(uid)
                if transactional(_crea)(db.transaction(), ref, snapshot, verifica):
                    return 200, {"ok": True}
                return 409, {"messaggio": "Il profilo esiste già o è in eliminazione"}
            try:
                verifica()
            except auth.UserNotFoundError:
                # Un token ancora valido dell’UID già eliminato può completare il cleanup.
                pass
            return _elimina(db, auth, app, uid, transactional)
    except (ValueError, auth.InvalidIdTokenError, auth.UserNotFoundError, auth.UserDisabledError):
        return 401, {"messaggio": "Sessione Google scaduta. Accedi di nuovo e riprova"}

