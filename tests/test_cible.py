"""La cible de carriere sort du code sans que rien ne change.

CE QUE CES TESTS PROUVENT. Le bareme de trajectoire etait ecrit en dur : les
criteres d'une seule personne, un plafond commente « critere zero de Mathieu », et
un prompt qui nommait « Forward Deployed Engineer dans DEUX ANS ». Tant qu'il y a
un utilisateur c'est juste ; des qu'il y en a deux, le second est note contre la
trajectoire de quelqu'un d'autre.

L'extraction n'a donc de valeur que si elle ne change RIEN pour l'existant : les
105 candidatures deja notees doivent garder leur note. C'est ce que verifie
`Equivalence` — le defaut reproduit l'ancien bareme a l'identique.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class Equivalence(unittest.TestCase):
    """Le defaut reproduit exactement ce qui etait code en dur."""

    def test_le_bareme_est_identique(self):
        from cvgen.core.cv import contract
        from cvgen.core.cv.cible import DEFAUT

        self.assertEqual(DEFAUT.bareme(), contract.TRAJECTORY)

    def test_le_plafond_est_identique(self):
        from cvgen.core.cv import contract
        from cvgen.core.cv.cible import DEFAUT

        self.assertEqual(DEFAUT.plafond, contract.INTERNAL_CAP)

    def test_le_schema_derive_est_identique(self):
        from cvgen.core.cv import contract
        from cvgen.core.cv.cible import DEFAUT

        dur = contract.CV_SCHEMA["properties"]["trajectory"]
        self.assertEqual(set(DEFAUT.proprietes_schema()), set(dur["properties"]))
        self.assertEqual(set(DEFAUT.cles_requises()), set(dur["required"]))

    def test_les_notes_deja_calculees_ne_bougent_pas(self):
        """Le seul controle qui compte vraiment : on rejoue le calcul."""
        from cvgen.core.cv.contract import compute_trajectory

        cas = [
            {"contact_client_externe": 25, "profondeur_technique": 20,
             "exposition_ia_appliquee": 15, "echelle_et_complexite": 10,
             "signal_marche": 12},
            {"contact_client_externe": 0, "profondeur_technique": 25,
             "exposition_ia_appliquee": 20, "echelle_et_complexite": 15,
             "signal_marche": 15, "role_interne": True},      # plafonne a 45
            {},                                                # tout absent
            {"contact_client_externe": 99},                    # au-dessus du poids
        ]
        attendus = [82, 45, 0, 25]
        for donnees, attendu in zip(cas, attendus):
            with self.subTest(donnees=donnees):
                note, _ = compute_trajectory(donnees)
                self.assertEqual(note, attendu)


class Coherence(unittest.TestCase):
    """Une cible mal formee doit etre refusee a la construction, pas produire une
    note incomparable a celle du voisin."""

    def test_les_poids_doivent_totaliser_cent(self):
        from cvgen.core.cv.cible import Cible, Critere

        with self.assertRaises(ValueError) as ctx:
            Cible(role="X", horizon="deux ans",
                  criteres=(Critere("a", 50, "a"), Critere("b", 30, "b")))
        self.assertIn("100", str(ctx.exception))

    def test_deux_criteres_ne_peuvent_pas_partager_une_cle(self):
        from cvgen.core.cv.cible import Cible, Critere

        with self.assertRaises(ValueError):
            Cible(role="X", horizon="deux ans",
                  criteres=(Critere("a", 50, "a"), Critere("a", 50, "encore a")))

    def test_une_cible_differente_reste_utilisable(self):
        """Le but de tout ce module : un autre utilisateur, un autre bareme."""
        from cvgen.core.cv.cible import Cible, Critere

        designer = Cible(
            role="Design Lead", horizon="trois ans",
            criteres=(
                Critere("recherche_utilisateur", 30, "entretiens et tests menes"),
                Critere("systeme_de_design", 30, "composants tenus dans la duree"),
                Critere("influence_produit", 25, "poids sur les arbitrages"),
                Critere("encadrement", 15, "designers accompagnes"),
            ),
        )
        self.assertEqual(len(designer.bareme()), 4)
        self.assertIn("recherche_utilisateur", designer.proprietes_schema())
        # Aucun critere de Mathieu ne doit avoir survecu.
        self.assertNotIn("exposition_ia_appliquee", designer.proprietes_schema())


class HorsDuCode(unittest.TestCase):
    def test_le_defaut_nomme_la_cible_au_lieu_de_la_coder(self):
        from cvgen.core.cv.cible import DEFAUT

        self.assertEqual(DEFAUT.role, "Forward Deployed Engineer")
        self.assertEqual(DEFAUT.horizon, "deux ans")

    def test_le_module_reste_pur(self):
        """core/ ne lit ni fichier ni reseau : la cible est APPORTEE par le
        profil, ce module ne fait que la decrire."""
        import inspect

        from cvgen.core.cv import cible

        source = inspect.getsource(cible)
        for interdit in ("open(", "Path(", "requests", "urllib", "json.load"):
            self.assertNotIn(interdit, source, interdit)


if __name__ == "__main__":
    unittest.main()
