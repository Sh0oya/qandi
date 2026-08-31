"""Un fichier de donnees ne doit pas pouvoir perdre ce qu'on lui a confie.

Trois defauts, tous actifs avant ces tests, tous silencieux :

1. la lecture rattrapait JSONDecodeError et rendait []. Un fichier abime se
   lisait donc « rien », et la premiere ecriture qui suivait gravait ce vide
   par-dessus les donnees.
2. l'ecriture faisait `write_text`, qui tronque PUIS ecrit. Un plantage au
   milieu laissait un JSON coupe — voir le defaut 1.
3. le cycle lire-modifier-ecrire n'avait aucun verrou, alors que les routes
   FastAPI sont declarees en `def` et donc executees en parallele dans un pool
   de threads. Deux ecritures simultanees en perdaient une.

CES TESTS ONT CHANGE DE CIBLE ET PAS DE PROPOS. Les candidatures sont passees
en base : leur durabilite est celle de Postgres, pas la notre. Mais la veille,
les propositions de depot et le profil sont toujours des fichiers, et les trois
garanties valent exactement pareil pour eux. Elles vivent maintenant dans
`cvgen/app/fichier.py`, et c'est lui qu'on eprouve ici.

Les supprimer avec le magasin aurait ete jeter la lecon avec le cas.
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
        from cvgen.app import fichier

        self.fichier = fichier
        self._bac = tempfile.TemporaryDirectory()
        self.chemin = Path(self._bac.name) / "veille.json"
        self.addCleanup(self._bac.cleanup)

    def _peupler(self, n=5):
        self.fichier.ecrire(self.chemin,
                            {"offres": [{"id": f"a{i}", "company": f"Boite {i}"}
                                        for i in range(n)]})

    # ------------------------------------------- un fichier abime ne s'efface pas

    def test_un_fichier_illisible_leve_au_lieu_de_se_lire_comme_vide(self):
        self._peupler()
        self.chemin.write_text('{"offres": [ {"id": "a0"', encoding="utf-8")
        with self.assertRaises(self.fichier.MagasinIllisible):
            self.fichier.lire(self.chemin)

    def test_un_fichier_illisible_n_est_pas_ecrase(self):
        """Le vrai degat n'etait pas la lecture ratee : c'etait l'ecriture qui
        suivait. Personne ne relit un fichier avant d'ecrire dedans."""
        self._peupler()
        abime = '{"offres": [ {"id": "a0"'
        self.chemin.write_text(abime, encoding="utf-8")
        with self.assertRaises(self.fichier.MagasinIllisible):
            donnees = self.fichier.lire(self.chemin)
            self.fichier.ecrire(self.chemin, donnees)
        self.assertEqual(self.chemin.read_text(encoding="utf-8"), abime,
                         "le fichier abime doit rester tel quel, donc reparable")

    def test_le_message_dit_ou_chercher_la_version_precedente(self):
        """Un message qui ne dit pas quoi faire oblige a lire le code."""
        self._peupler()
        self.chemin.write_text("{cassé", encoding="utf-8")
        with self.assertRaises(self.fichier.MagasinIllisible) as pris:
            self.fichier.lire(self.chemin)
        message = str(pris.exception)
        self.assertIn(".precedent", message)
        self.assertIn("Rien n'a ete ecrit", message)

    def test_l_absence_n_est_pas_une_avarie(self):
        """Un fichier qui n'existe pas encore est un debut normal, pas un
        incident : c'est la seule facon de commencer."""
        self.assertEqual(self.fichier.lire(self.chemin, {"offres": []}),
                         {"offres": []})

    # ---------------------------------------------- l'ecriture est atomique

    def test_aucun_fichier_intermediaire_ne_subsiste(self):
        self._peupler()
        restes = [p.name for p in self.chemin.parent.iterdir()
                  if p.name.endswith(".en-cours")]
        self.assertEqual(restes, [])

    def test_le_fichier_ecrit_est_toujours_un_json_complet(self):
        for n in range(1, 6):
            self._peupler(n)
            json.loads(self.chemin.read_text(encoding="utf-8"))

    def test_une_copie_de_la_version_precedente_existe(self):
        """Le remplacement atomique protege de la troncature, pas d'une erreur
        de logique qui ecrirait des donnees fausses."""
        self._peupler(3)
        self._peupler(1)
        copie = self.chemin.with_name(self.chemin.name + ".precedent")
        self.assertTrue(copie.exists())
        self.assertEqual(len(json.loads(copie.read_text(encoding="utf-8"))["offres"]), 3)

    # ------------------------------------------------ deux ecritures a la fois

    def test_vingt_ecritures_paralleles_ne_perdent_rien(self):
        """Sans verrou, deux threads qui lisent-modifient-ecrivent se relisent
        l'un l'autre et l'un des deux disparait."""
        self.fichier.ecrire(self.chemin, {"offres": []})
        barriere = threading.Barrier(20)

        def ajouter(i):
            barriere.wait()
            with self.fichier.verrou(self.chemin):
                donnees = self.fichier.lire(self.chemin)
                donnees["offres"].append({"id": f"n{i}"})
                self.fichier.ecrire(self.chemin, donnees)

        fils = [threading.Thread(target=ajouter, args=(i,)) for i in range(20)]
        for f in fils:
            f.start()
        for f in fils:
            f.join()

        ids = {o["id"] for o in self.fichier.lire(self.chemin)["offres"]}
        self.assertEqual(len(ids), 20, f"{20 - len(ids)} ecriture(s) perdue(s)")

    def test_deux_chemins_ne_se_bloquent_pas_l_un_l_autre(self):
        """Un verrou global ferait attendre le locataire B pendant que A ecrit.
        Le verrou est donc par chemin — et un espace par locataire signifie un
        chemin par locataire."""
        autre = self.chemin.with_name("autre.json")
        self.assertIsNot(self.fichier.verrou(self.chemin), self.fichier.verrou(autre))
        self.assertIs(self.fichier.verrou(self.chemin), self.fichier.verrou(self.chemin))


if __name__ == "__main__":
    unittest.main()
