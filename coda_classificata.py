"""Abbinamento per gare classificate. Lo stato è in memoria come per le stanze."""
from dataclasses import dataclass
from secrets import randbits, token_urlsafe
from statistics import median_low
from threading import Lock
from time import monotonic

POSTI = 6
ATTESA = 15
SCADENZA_RICERCA = 25
SCADENZA_ASSEGNAZIONE = 60
PISTE_LEGACY = ("res://PISTE/CanyonLanterne/main.tscn",)


@dataclass(frozen=True)
class Pilota:
    uid: str
    nome: str
    zhuki: str
    livello: int
    livello_account: int | None = None
    piste: tuple[str, ...] = PISTE_LEGACY


@dataclass(frozen=True)
class Iscrizione:
    pilota: Pilota
    arrivo: float
    ultimo_contatto: float


@dataclass(frozen=True)
class Concorrente:
    id: str
    nome: str
    zhuki: str
    livello: int
    bot: bool
    livello_account: int | None = None


@dataclass(frozen=True)
class Gara:
    id: str
    seed: int
    concorrenti: tuple[Concorrente, ...]
    piste: tuple[str, ...] = PISTE_LEGACY


class CodaClassificata:
    def __init__(self, bot: tuple[tuple[str, str], ...], orologio=monotonic):
        if len(bot) < POSTI - 1:
            raise ValueError("Occorrono cinque profili bot distinti")
        self._bot = bot
        self._orologio = orologio
        self._blocco = Lock()
        self._attesa: dict[str, Iscrizione] = {}
        self._assegnate: dict[str, tuple[Gara, float]] = {}

    def cerca(self, pilota: Pilota) -> Gara | None:
        """Il chiamante deve usare l'UID autenticato e il livello letto dal profilo."""
        with self._blocco:
            ora = self._orologio()
            self._aggiorna(ora)
            if pilota.uid in self._assegnate:
                return self._assegnate[pilota.uid][0]
            iscrizione = self._attesa.get(pilota.uid)
            arrivo = iscrizione.arrivo if iscrizione else ora
            self._attesa[pilota.uid] = Iscrizione(pilota, arrivo, ora)
            self._aggiorna(ora)
            assegnazione = self._assegnate.get(pilota.uid)
            return assegnazione[0] if assegnazione else None

    def stato(self, uid: str) -> dict:
        with self._blocco:
            ora = self._orologio()
            self._aggiorna(ora)
            iscrizione = self._attesa.get(uid)
            if iscrizione is None:
                return {"in_coda": False, "reali": 0, "secondi": 0}
            gruppo = next(g for g in self._gruppi() if any(v.pilota.uid == uid for v in g))
            giocatori = [voce.pilota for voce in gruppo]
            primo_arrivo = gruppo[0].arrivo
            return {
                "in_coda": True,
                "reali": len(giocatori),
                "secondi": max(0, int(ATTESA - (ora - primo_arrivo) + 0.999)),
                "giocatori": [
                    {"nome": pilota.nome, "zhuki": pilota.zhuki, "livello": pilota.livello,
                     "livello_account": pilota.livello_account}
                    for pilota in giocatori
                ],
            }

    def annulla(self, uid: str) -> Gara | None:
        """Se la gara è già stata assegnata restituisce la gara, così il client può ritirarsi."""
        with self._blocco:
            ora = self._orologio()
            self._attesa.pop(uid, None)
            self._aggiorna(ora)
            assegnazione = self._assegnate.get(uid)
            return assegnazione[0] if assegnazione else None

    def elimina_account(self, uid: str) -> None:
        with self._blocco:
            self._attesa.pop(uid, None)
            self._assegnate = {
                id_pilota: esito for id_pilota, esito in self._assegnate.items()
                if all(pilota.id != uid for pilota in esito[0].concorrenti)
            }

    def _aggiorna(self, ora: float) -> None:
        self._attesa = {
            uid: voce for uid, voce in self._attesa.items()
            if ora - voce.ultimo_contatto < SCADENZA_RICERCA
        }
        self._assegnate = {
            uid: voce for uid, voce in self._assegnate.items()
            if ora < voce[1]
        }
        # Una coda può contenere versioni diverse: crea gruppi solo con
        # almeno una pista in comune; nessuno resta bloccato da altri gruppi.
        while self._attesa:
            pronto = next((g for g in self._gruppi()
                           if len(g) == POSTI or ora - g[0].arrivo >= ATTESA), None)
            if pronto is None:
                return
            self._crea_gara(pronto, ora)

    def _gruppi(self) -> list[list[Iscrizione]]:
        gruppi = []
        comuni = []
        for voce in self._attesa.values():
            piste = set(voce.pilota.piste)
            for i, gruppo in enumerate(gruppi):
                intersezione = comuni[i] & piste
                if len(gruppo) < POSTI and intersezione:
                    gruppo.append(voce)
                    comuni[i] = intersezione
                    break
            else:
                gruppi.append([voce])
                comuni.append(piste)
        return gruppi

    def _crea_gara(self, primi: list[Iscrizione], ora: float) -> None:
        id_gara = token_urlsafe(16)
        reali = tuple(voce.pilota for voce in primi)
        concorrenti = [
            Concorrente(pilota.uid, pilota.nome, pilota.zhuki, pilota.livello, False, pilota.livello_account)
            for pilota in reali
        ]
        # In caso di due livelli centrali diversi si usa il più basso.
        livello_bot = median_low([pilota.livello for pilota in reali])
        for indice in range(POSTI - len(reali)):
            nome, zhuki = self._bot[indice]
            concorrenti.append(Concorrente(f"bot:{id_gara}:{indice}", nome, zhuki, livello_bot, True))
        comuni = set(reali[0].piste)
        for pilota in reali[1:]:
            comuni.intersection_update(pilota.piste)
        if not comuni:
            raise ValueError("Nessuna pista condivisa")
        gara = Gara(id_gara, randbits(53), tuple(concorrenti), tuple(sorted(comuni)))
        for pilota in reali:
            del self._attesa[pilota.uid]
            self._assegnate[pilota.uid] = (gara, ora + SCADENZA_ASSEGNAZIONE)
