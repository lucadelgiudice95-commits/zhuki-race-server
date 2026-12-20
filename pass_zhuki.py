"""Riscatti del Pass Zhuki, vincolati all'UID Firebase e al salvataggio cloud."""
import json
import re
from datetime import datetime, timezone
from secrets import randbelow

from gironi import TITOLI, firebase

RACCOLTA_RISCATTI = "zhuki_pass_riscatti"
PREMI = {1: ({'monete': 250}, {'monete': 600}),
 3: ({'foglie': 100}, {'foglie': 150, 'monete': 1000}),
 5: ({'comune': 1}, {'raro': 1}),
 10: ({'foglie': 100, 'monete': 500}, {'foglie': 250, 'monete': 1500}),
 15: ({'comune': 1, 'foglie': 150}, {'foglie': 300, 'raro': 1}),
 20: ({'raro': 1}, {'epico': 1}),
 25: ({'foglie': 250, 'raro': 1}, {'epico': 1, 'foglie': 500}),
 35: ({'monete': 750, 'raro': 1}, {'epico': 1, 'monete': 2000}),
 45: ({'monete': 1000, 'raro': 1}, {'epico': 1, 'monete': 3000}),
 55: ({'epico': 1}, {'leggendario': 1}),
 65: ({'epico': 1, 'foglie': 350}, {'foglie': 700, 'leggendario': 1}),
 75: ({'epico': 1, 'monete': 1500}, {'leggendario': 1}),
 85: ({'epico': 1, 'monete': 2000}, {'epico': 1, 'leggendario': 1}),
 100: ({'foglie': 500, 'leggendario': 1},
       {'cornice': 1, 'foglie': 1000, 'mitico': 1, 'titolo': 1})}
RARITA = ("comune", "raro", "epico", "leggendario", "mitico")
# Scarabini, Foglie, Bozzoli e Gemme, nello stesso ordine del deposito Godot.
BOTTINI = (
    ((100, 200), (50, 100), (3, 5), (0, 0)),
    ((250, 500), (150, 300), (3, 6), (0, 0)),
    ((600, 1200), (400, 800), (4, 7), (0, 0)),
    ((1500, 3000), (1000, 2000), (5, 9), (2, 5)),
    ((4000, 8000), (2500, 5000), (6, 10), (5, 12)),
)
SEZIONE = re.compile(r"^\[([^\]\r\n]+)\][ \t]*\r?$", re.MULTILINE)
MAX_BYTES = 750000


class ConfigSalvata:
    """Modifica solo scalari noti, preservando tutti gli altri Variant di Godot."""
    def __init__(self, testo):
        self.testo = testo

    def _sezione(self, nome):
        sezioni = list(SEZIONE.finditer(self.testo))
        for i, sezione in enumerate(sezioni):
            if sezione[1] == nome:
                fine = sezioni[i + 1].start() if i + 1 < len(sezioni) else len(self.testo)
                return sezione.end(), fine
        return None

    def _chiave(self, sezione, chiave):
        limiti = self._sezione(sezione)
        if limiti is None:
            return None
        a, b = limiti
        return re.compile(r"^" + re.escape(chiave) + r"[ \t]*=[ \t]*([^\r\n]*)",
                          re.MULTILINE).search(self.testo, a, b)

    def leggi(self, sezione, chiave, default):
        valore = self._chiave(sezione, chiave)
        if valore is None:
            return default
        try:
            return json.loads(valore[1])
        except ValueError:
            return default

    def scrivi(self, sezione, chiave, valore):
        riga = f"{chiave}={json.dumps(valore)}"
        esistente = self._chiave(sezione, chiave)
        if esistente is not None:
            a, b = esistente.span()
            self.testo = self.testo[:a] + riga + self.testo[b:]
            return
        limiti = self._sezione(sezione)
        if limiti is None:
            self.testo = self.testo.rstrip("\r\n") + f"\n\n[{sezione}]\n\n{riga}\n"
        else:
            _, fine = limiti
            self.testo = self.testo[:fine].rstrip("\r\n") + f"\n{riga}\n\n" + self.testo[fine:]

    def incrementa(self, sezione, chiave, quantita, iniziale=0):
        if quantita <= 0:
            return
        precedente = self.leggi(sezione, chiave, iniziale)
        if type(precedente) is not int:
            raise ValueError("Saldo non valido")
        self.scrivi(sezione, chiave, max(0, precedente) + quantita)


def _apri_scarabeo(valute, bozzoli, indice, zhuki):
    monete, foglie, quantita, gemme = (
        minimo + randbelow(massimo - minimo + 1) for minimo, massimo in BOTTINI[indice]
    )
    valute.incrementa("valute", "scarabini", monete, 1000)
    valute.incrementa("player", "foglie", foglie)
    valute.incrementa("valute", "gemme_covo", gemme, 10)
    bozzoli.incrementa("bozzoli", zhuki, quantita)
    bottino = {"rarita": RARITA[indice], "monete": monete, "foglie": foglie,
               "bozzoli": quantita, "gemme": gemme, "bozzoli_zhuki": {"id": zhuki}}
    if randbelow(5) < 4:
        frammento, quantita_frammenti = f"{randbelow(3)}_{indice}", 1 + randbelow(2)
        valute.incrementa("frammenti_accessori", frammento, quantita_frammenti)
        bottino["frammenti_accessorio"] = {"id": frammento, "quantita": quantita_frammenti}
    return bottino


def _riscuoti(tx, profilo, registro, stagione, scelte, zhuki_per_rarita):
    salvataggio = profilo.get(transaction=tx)
    ricevute = registro.get(transaction=tx)
    dati = salvataggio.to_dict() or {}
    if dati.get("eliminazione") or not isinstance(dati.get("snapshot"), str):
        return 409, {"messaggio": "Sincronizza prima il profilo Google"}
    file = json.loads(dati["snapshot"])
    valute = ConfigSalvata(file.get("save.cfg", ""))
    bozzoli = ConfigSalvata(file.get("bozzoli_zhuki.cfg", ""))
    podi = valute.leggi(stagione, "podi_classificata", 0)
    if type(podi) is not int:
        return 409, {"messaggio": "Progressi del Pass illeggibili"}
    premium = valute.leggi(stagione, "premium", False) is True
    precedenti = (ricevute.to_dict() or {}).get(stagione, {})
    registrati = dict(precedenti)
    for soglia in PREMI:
        for corsia in (0, 1):
            chiave = f"premio_{soglia}_{corsia}"
            if valute.leggi(stagione, chiave, False) is True:
                registrati[chiave] = True
    riscossi = aperti = 0
    aperture = []
    ripristinato = False
    for soglia, corsia in scelte:
        chiave = f"premio_{soglia}_{corsia}"
        if chiave in registrati:
            if valute.leggi(stagione, chiave, False) is not True:
                valute.scrivi(stagione, chiave, True)
                ripristinato = True
            continue
        if soglia > podi or (corsia == 1 and not premium):
            continue
        premio = PREMI[soglia][corsia]
        valute.incrementa("valute", "scarabini", premio.get("monete", 0), 1000)
        valute.incrementa("player", "foglie", premio.get("foglie", 0))
        prima_apertura = len(aperture)
        for indice, rarita in enumerate(RARITA):
            for _ in range(premio.get(rarita, 0)):
                candidati = zhuki_per_rarita.get(rarita, ())
                if not candidati:
                    return 400, {"messaggio": "Catalogo Zhuki non disponibile sul dispositivo"}
                aperture.append(_apri_scarabeo(valute, bozzoli, indice, candidati[randbelow(len(candidati))]))
                aperti += 1
        # I premi fissi sono già accreditati: mostrali con il primo Scarabeo della tappa.
        if len(aperture) > prima_apertura:
            for valuta in ("monete", "foglie"):
                aperture[prima_apertura][valuta] += premio.get(valuta, 0)
        for cosmetico in ("titolo", "cornice"):
            if premio.get(cosmetico):
                valute.scrivi("pass_zhuki_cosmetici", cosmetico, True)
        valute.scrivi(stagione, chiave, True)
        registrati[chiave] = True
        riscossi += 1

    # Effettua tutte le scritture insieme, dopo le letture e la convalida.
    if riscossi or ripristinato:
        file["save.cfg"] = valute.testo
        if aperti:
            file["bozzoli_zhuki.cfg"] = bozzoli.testo
        snapshot = json.dumps(file, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        if len(snapshot.encode("utf-8")) > MAX_BYTES:
            return 409, {"messaggio": "Salvataggio cloud troppo grande"}
        tx.update(profilo, {"snapshot": snapshot})
    if registrati != precedenti:
        tx.set(registro, {stagione: registrati}, merge=True)
    return 200, {"ok": True, "riscossi": riscossi, "aperti": aperti, "aperture": aperture}


def richiesta_pass_zhuki(authorization, dati):
    token = re.fullmatch(r"Bearer (\S+)", authorization)
    if not token:
        return 401, {"messaggio": "Accedi con Google per riscuotere i premi"}
    stagione = datetime.now(timezone.utc).strftime("pass_zhuki_%Y_%m")
    if dati.get("stagione") != stagione:
        return 409, {"messaggio": "La stagione è cambiata. Riapri il Pass Zhuki"}
    scelte = dati.get("premi")
    zhuki = dati.get("zhuki", {})
    if (not isinstance(scelte, list) or not 1 <= len(scelte) <= 2 * len(PREMI)
            or not isinstance(zhuki, dict) or any(
                rarita not in RARITA or not isinstance(lista, list) or not 1 <= len(lista) <= len(TITOLI)
                or any(not isinstance(id_zhuki, str) or id_zhuki not in TITOLI for id_zhuki in lista)
                for rarita, lista in zhuki.items())):
        return 400, {"messaggio": "Richiesta del Pass non valida"}
    if any(not isinstance(p, list) or len(p) != 2 or type(p[0]) is not int
           or type(p[1]) is not int or p[0] not in PREMI or p[1] not in (0, 1) for p in scelte):
        return 400, {"messaggio": "Premio del Pass non valido"}

    from firebase_admin import auth
    from google.cloud.firestore import transactional

    app, db = firebase()
    try:
        uid = auth.verify_id_token(token[1], app=app, check_revoked=True)["uid"]
    except (ValueError, auth.InvalidIdTokenError, auth.UserNotFoundError, auth.UserDisabledError):
        return 401, {"messaggio": "Sessione Google scaduta. Accedi di nuovo"}
    profilo = db.collection("zhuki_salvataggi").document(uid)
    registro = db.collection(RACCOLTA_RISCATTI).document(uid)
    return transactional(_riscuoti)(db.transaction(), profilo, registro, stagione,
                                     sorted({tuple(p) for p in scelte}), zhuki)
