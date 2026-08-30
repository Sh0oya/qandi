"""Le magasin ne doit pas pouvoir perdre ce qu'on lui a confie.

Trois defauts, tous actifs avant ces tests, tous silencieux :

1. `_load_raw` rattrapait JSONDecodeError et rendait []. Un fichier abime se
   lisait donc « aucune candidature », et la premiere ecriture qui suivait
   gravait ce vide par-dessus les donnees.
2. `save` faisait `write_text`, qui tronque PUIS ecrit. Un plantage au milieu
   laissait un JSON coupe — voir le defaut 1.
3. Le cycle lire-modifier-ecrire n'avait aucun verrou, alors que les routes
   FastAPI sont declarees en `def` et donc executees en parallele dans un pool
   de threads. Deux deplacements simultanes en perdaient un.

Ces tests ecrivent dans un magasin temporaire : le magasin reel porte des mois
de travail et ne sert jamais de terrain d'essai.
"""
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class Magasin(unittest.TestCase):
    def setUp(self):
        from cvgen.app import applications as apps

        self.apps = apps
        self._vrai = apps.STORE
        self._bac = tempfile.TemporaryDirectory()
        apps.STORE = Path(self._bac.name) / "applications.json"
        self.addCleanup(self._bac.cleanup)
        self.addCleanup(lambda: setattr(apps, "STORE", self._vrai))

    def _peupler(self, n=5):
        self.apps.save([
            self.apps.Application(id=f"a{i}", company=f"Boite {i}",
                                  stage=self.apps.SPOTTED)
            for i in range(n)
        ])

    # ------------------------------------------- un fichier abime ne s'efface pas

    def test_un_magasin_illisible_leve_au_lieu_de_se_lire_comme_vide(self):
        self._peupler()
        self.apps.STORE.write_text('{"applications": [ {"id": "a0"', encoding="utf-8")

        with self.assertRaises(self.apps.MagasinIllisible):
            self.apps.load()

    def test_un_magasin_illisible_n_est_pas_ecrase(self):
        """LE CHEMIN CATASTROPHIQUE. Avant : lecture -> [] -> ecriture -> tout
        est perdu, sans un message. Le fichier doit rester tel quel."""
        self._peupler()
        abime = '{"applications": [ {"id": "a0"'
        self.apps.STORE.write_text(abime, encoding="utf-8")

        for appel in (lambda: self.apps.set_stage(["a0"], self.apps.APPLIED),
                      lambda: self.apps.archive(["a0"]),
                      lambda: self.apps.upsert(self.apps.Application(id="neuf"))):
            with self.subTest(appel=appel):
                with self.assertRaises(self.apps.MagasinIllisible):
                    appel()
        self.assertEqual(self.apps.STORE.read_text(encoding="utf-8"), abime)

    def test_le_message_dit_ou_chercher_la_version_precedente(self):
        self._peupler()
        self.apps.save([self.apps.Application(id="b0", company="Suite")])
        self.apps.STORE.write_text("{cassé", encoding="utf-8")

        with self.assertRaises(self.apps.MagasinIllisible) as ctx:
            self.apps.load()
        self.assertIn(self.apps._SUFFIXE_COPIE, str(ctx.exception))
        # Et la copie existe vraiment, avec les donnees d'avant.
        copie = self.apps.STORE.with_name(self.apps.STORE.name + self.apps._SUFFIXE_COPIE)
        self.assertTrue(copie.exists())
        self.assertIn("Boite 0", copie.read_text(encoding="utf-8"))

    # --------------------------------------------------- l'ecriture est atomique

    def test_aucun_fichier_intermediaire_ne_subsiste(self):
        self._peupler()
        restes = [p.name for p in self.apps.STORE.parent.iterdir()
                  if p.name.endswith(".en-cours")]
        self.assertEqual(restes, [])

    def test_le_fichier_ecrit_est_toujours_un_json_complet(self):
        self._peupler(40)
        charge = json.loads(self.apps.STORE.read_text(encoding="utf-8"))
        self.assertEqual(len(charge["applications"]), 40)

    # ------------------------------------------------ deux ecritures paralleles

    def test_deux_deplacements_simultanes_ne_s_annulent_pas(self):
        """Le defaut vient du cycle, pas de l'ecriture : A lit, B lit, A ecrit,
        B ecrit — et la modification de A disparait. Les routes FastAPI etant
        synchrones, Starlette les execute vraiment en parallele."""
        self._peupler(2)
        barriere = threading.Barrier(2)
        soucis = []

        def deplacer(cle, etape):
            try:
                barriere.wait(timeout=5)        # forcer le croisement
                self.apps.set_stage([cle], etape)
            except Exception as exc:            # noqa: BLE001
                soucis.append(exc)

        fils = [threading.Thread(target=deplacer, args=("a0", self.apps.APPLIED)),
                threading.Thread(target=deplacer, args=("a1", self.apps.INTERVIEW))]
        for f in fils:
            f.start()
        for f in fils:
            f.join(timeout=10)

        self.assertEqual(soucis, [])
        etats = {a.id: a.stage for a in self.apps.load()}
        self.assertEqual(etats["a0"], self.apps.APPLIED, "le premier a ete perdu")
        self.assertEqual(etats["a1"], self.apps.INTERVIEW, "le second a ete perdu")

    def test_vingt_ecritures_paralleles_ne_perdent_rien(self):
        self._peupler(20)
        barriere = threading.Barrier(20)

        def archiver(i):
            barriere.wait(timeout=10)
            self.apps.archive([f"a{i}"])

        fils = [threading.Thread(target=archiver, args=(i,)) for i in range(20)]
        for f in fils:
            f.start()
        for f in fils:
            f.join(timeout=20)

        archivees = [a.id for a in self.apps.load() if a.archived]
        self.assertEqual(len(archivees), 20, f"perdues : {20 - len(archivees)}")


if __name__ == "__main__":
    unittest.main()
