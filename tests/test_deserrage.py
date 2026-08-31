"""Recoller un PDF lettre-espace, sans jamais coller ce qu'il ne faut pas.

MESURE A L'ORIGINE DE CE MODULE, sur les douze CV du depot : 90 730 caracteres
extraits, dont 52 % d'espaces. `pypdf` rend « V a i r e s - s u r - M a r n e »
la ou le document affiche « Vaires-sur-Marne » — le crenage du PDF est encode
comme de l'espacement de caracteres, et l'extraction le prend au mot.

Ce que ca coutait : le corpus pese 66 % de l'entree d'une generation, soit
~41 300 jetons. Un texte lettre-espace en consomme a peu pres le double, chaque
lettre devenant son propre jeton. Et les citations remontaient illisibles a
l'ecran de relecture — c'est par la qu'on l'a vu.

LE PIEGE, TROUVE SUR LES DONNEES REELLES ET PAS EN THEORIE : le corpus deja en
production porte la meme deformation SANS les doubles espaces, une normalisation
anterieure les ayant reduits a un. Recoller cette ligne-la donne
« fortpourl'integrationd'API » : on aurait echange un texte illisible par un
humain contre un texte illisible par tout le monde.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cvgen.core.text import deserrer, part_espaces      # noqa: E402


class OnRecolleCeQuiEstRecollable(unittest.TestCase):
    def test_une_ligne_lettre_espacee_se_recolle(self):
        brut = "V a i r e s - s u r - M a r n e  /  P e r m i s  B"
        self.assertEqual(deserrer(brut), "Vaires-sur-Marne / Permis B")

    def test_le_double_espace_marque_le_mot(self):
        brut = "A S S I S T A N T  C H E F  D E  P R O J E T S  |  C O N C I L I U M"
        self.assertEqual(deserrer(brut), "ASSISTANT CHEF DE PROJETS | CONCILIUM")

    def test_le_gain_est_de_l_ordre_de_la_moitie(self):
        brut = "\n".join(["  ".join(" ".join(mot) for mot in
                          ["COORDINATION", "DE", "PROJETS", "DIGITAUX", "PAR", "AN", "CHEZ"])] * 4)
        net = deserrer(brut)
        self.assertLess(len(net), len(brut) * 0.6)
        self.assertLess(part_espaces(net), 0.25)
        self.assertGreater(part_espaces(brut), 0.45)

    def test_chaque_ligne_est_jugee_seule(self):
        """Un document mixte — un tableau lettre-espace, de la prose a cote — ne
        doit pas voir sa prose recollee."""
        brut = ("C O O R D I N A T I O N  D E  P R O J E T S  D I G I T A U X\n"
                "J'ai piloté cent cinquante projets digitaux par an chez Concilium.")
        lignes = deserrer(brut).split("\n")
        self.assertEqual(lignes[0], "COORDINATION DE PROJETS DIGITAUX")
        self.assertEqual(lignes[1],
                         "J'ai piloté cent cinquante projets digitaux par an chez Concilium.")


class OnNeCollePasLeReste(unittest.TestCase):
    def test_du_texte_normal_ne_bouge_pas(self):
        for phrase in (
            "Bonjour, j'ai 3 ans d'XP en Python et SQL sur des projets data.",
            "Nom : Camille\nPoste : Data Analyst\nLieu : Paris, France",
            "Coordination de 150+ projets digitaux par an, dont 40 en autonomie.",
            "",
        ):
            with self.subTest(phrase=phrase[:40]):
                self.assertEqual(deserrer(phrase), phrase)

    def test_sans_double_espace_on_ne_touche_a_rien(self):
        """LE CAS TROUVE EN PRODUCTION. La frontiere de mot n'existe plus dans
        la donnee : elle n'est pas devinable, donc on ne devine pas."""
        brut = "f o r t p o u r l i n t e g r a t i o n d A P I R E S T w e b h o o k s"
        self.assertEqual(deserrer(brut), brut)

    def test_une_ligne_courte_ne_declenche_rien(self):
        """« A B C » peut etre trois initiales. Le seuil protege le doute."""
        for court in ("A B C", "M. X", "1 2 3 4 5"):
            with self.subTest(ligne=court):
                self.assertEqual(deserrer(court), court)

    def test_le_corpus_de_production_reste_intact(self):
        """Il porte la deformation SANS les doubles espaces : le recoller
        detruirait ses mots. On le verifie sur le vrai fichier s'il est la."""
        corpus = (Path(__file__).resolve().parent.parent / "donnees")
        trouves = list(corpus.glob("*/profil/corpus.txt")) if corpus.exists() else []
        if not trouves:
            self.skipTest("aucun corpus local a verifier")
        for chemin in trouves:
            texte = chemin.read_text(encoding="utf-8", errors="replace")
            with self.subTest(corpus=chemin.parent.parent.name[:8]):
                self.assertEqual(deserrer(texte), texte,
                                 "un corpus deja normalise ne doit plus etre touche")


class L_extractionEnBeneficie(unittest.TestCase):
    def test_extract_deserre_avant_de_rendre(self):
        """L'ordre compte : `deserrer` doit passer AVANT la normalisation, qui
        reduit les suites d'espaces a un seul — donc detruit la frontiere de mot
        dont le recollage a besoin."""
        import inspect

        from cvgen.app import ingest

        source = inspect.getsource(ingest.extract)
        self.assertIn("deserrer(", source)
        self.assertEqual(source.count("deserrer("), 4,
                         "les quatre chemins de lecture doivent en beneficier")


if __name__ == "__main__":
    unittest.main()
