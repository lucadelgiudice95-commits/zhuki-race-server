import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Barrier, Lock

from pass_zhuki import ConfigSalvata, _riscuoti, richiesta_pass_zhuki

STAGIONE = "pass_zhuki_2026_12"
ZHUKI = {"comune": ["piaggio"], "raro": ["briciola"]}


class Ref:
    def __init__(self, nome):
        self.nome = nome

    def get(self, *, transaction):
        return transaction.leggi(self.nome)


class Documento:
    def __init__(self, dati):
        self.dati = dati

    def to_dict(self):
        return deepcopy(self.dati)


class Transazione:
    def __init__(self, archivio):
        self.archivio = archivio
        self.letture = {}
        self.scritture = {}

    def leggi(self, nome):
        with self.archivio.blocco:
            self.letture[nome] = self.archivio.revisioni.get(nome, 0)
            return Documento(self.archivio.dati.get(nome))

    def set(self, ref, dati, *, merge):
        assert merge
        self.scritture[ref.nome] = dati

    def update(self, ref, dati):
        self.scritture[ref.nome] = dati

    def commit(self):
        with self.archivio.blocco:
            if any(self.archivio.revisioni.get(nome, 0) != rev for nome, rev in self.letture.items()):
                return False
            for nome, dati in self.scritture.items():
                self.archivio.dati.setdefault(nome, {}).update(dati)
                self.archivio.revisioni[nome] = self.archivio.revisioni.get(nome, 0) + 1
            return True


class Archivio:
    def __init__(self, save):
        self.dati = {"profilo": {"snapshot": json.dumps({"save.cfg": save, "profilo.cfg": "[giocatore]\nnickname=\"Àda\"\n"})}}
        self.revisioni = {}
        self.blocco = Lock()

    def riscuoti(self, premi, barriera=None):
        while True:
            tx = Transazione(self)
            esito = _riscuoti(tx, Ref("profilo"), Ref("registro"), STAGIONE, premi, ZHUKI)
            if barriera is not None:
                barriera.wait(timeout=5)
                barriera = None
            if tx.commit():
                return esito

    def file(self):
        return json.loads(self.dati["profilo"]["snapshot"])


class RiscattiTest(unittest.TestCase):
    def setUp(self):
        self.archivio = Archivio(
            f"[{STAGIONE}]\npodi_classificata=5\n\n[valute]\nscarabini=1000\n"
            '[sezione_ignota]\ncomplesso={"x": Vector2i(1, 2)}\n'
        )

    def test_due_dispositivi_e_retry(self):
        barriera = Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as pool:
            richieste = [pool.submit(self.archivio.riscuoti, [(1, 0), (5, 0)], barriera) for _ in range(2)]
            risultati = [richiesta.result(timeout=8) for richiesta in richieste]
        self.assertEqual(sorted(r["riscossi"] for _, r in risultati), [0, 2])
        self.assertEqual(sum(r["aperti"] for _, r in risultati), 1)
        file = self.archivio.file()
        boz = ConfigSalvata(file["bozzoli_zhuki.cfg"])
        val = ConfigSalvata(file["save.cfg"])
        self.assertIn(boz.leggi("bozzoli", "piaggio", 0), range(3, 6))
        self.assertIn(val.leggi("valute", "scarabini", 0), range(1350, 1451))
        self.assertIn('complesso={"x": Vector2i(1, 2)}', file["save.cfg"])
        self.assertEqual(self.archivio.riscuoti([(1, 0), (5, 0)])[1]["riscossi"], 0)
        self.assertEqual(file, self.archivio.file())

    def test_claim_concorrenti_parzialmente_sovrapposte(self):
        barriera = Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as pool:
            singolo = pool.submit(self.archivio.riscuoti, [(1, 0)], barriera)
            multiplo = pool.submit(self.archivio.riscuoti, [(1, 0), (3, 0), (5, 0)], barriera)
            self.assertEqual(singolo.result(timeout=8)[1]["riscossi"] +
                             multiplo.result(timeout=8)[1]["riscossi"], 3)
        val = ConfigSalvata(self.archivio.file()["save.cfg"])
        self.assertIn(val.leggi("player", "foglie", 0), range(150, 201))

    def test_ricevuta_legacy_e_premi_bloccati(self):
        self.archivio = Archivio(f"[{STAGIONE}]\npodi_classificata=5\npremio_1_0=true\n")
        prima = self.archivio.file()
        ricevuta = self.archivio.riscuoti([(1, 0), (5, 1), (10, 0)])[1]
        self.assertEqual(ricevuta["riscossi"], 0)
        self.assertEqual(prima, self.archivio.file())
        self.assertTrue(self.archivio.dati["registro"][STAGIONE]["premio_1_0"])
        self.archivio.dati["profilo"]["snapshot"] = json.dumps({"save.cfg": f"[{STAGIONE}]\npodi_classificata=5\n"})
        self.assertEqual(self.archivio.riscuoti([(1, 0)])[1]["riscossi"], 0)
        self.assertTrue(ConfigSalvata(self.archivio.file()["save.cfg"]).leggi(STAGIONE, "premio_1_0", False))

    def test_nessuna_scrittura_senza_catalogo_o_profilo_attivo(self):
        tx = Transazione(self.archivio)
        self.assertEqual(_riscuoti(tx, Ref("profilo"), Ref("registro"), STAGIONE, [(1, 0), (5, 0)], {})[0], 400)
        self.assertFalse(tx.scritture)
        self.archivio.dati["profilo"]["eliminazione"] = True
        self.assertEqual(self.archivio.riscuoti([(1, 0)])[0], 409)
        self.assertEqual(richiesta_pass_zhuki("", {})[0], 401)


if __name__ == "__main__":
    unittest.main()
