"""La nouvelle interface : ce qui doit rester vrai apres la bascule.

Ces tests ecrivent dans un magasin temporaire. Ecrire dans le magasin reel puis
le restaurer parait anodin, mais le serveur tourne pendant les tests : une carte
deplacee dans l'interface au mauvais moment serait ecrasee par la restauration.
Un test ne doit jamais pouvoir detruire une donnee de travail.
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class Interface(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient

        from cvgen.app import applications as apps
        from cvgen.web import app as web

        self.apps = apps
        self.web = web
        self._vrai = apps.STORE
        self._tmp = tempfile.TemporaryDirectory()
        apps.STORE = Path(self._tmp.name) / "applications.json"

        apps.save([
            apps.Application(id="a", company="Marbre", job_title="Solutions Engineer",
                             source="france-travail", match_estimate=74,
                             trajectory_estimate=68, stage=apps.SPOTTED),
            apps.Application(id="b.pdf", company="Sillage", job_title="SE EMEA",
                             document_key="b.pdf", source="greenhouse",
                             match_score=92, trajectory_score=84, stage=apps.APPLIED),
            apps.Application(id="c", company="Orvault", stage=apps.REJECTED),
            apps.Application(id="d", company="Ecartee", stage=apps.SPOTTED, archived=True),
        ])
        self.client = TestClient(web.app)
        self.jeton = web.config.token

    def tearDown(self):
        self.apps.STORE = self._vrai
        self._tmp.cleanup()

    # ------------------------------------------------------------- l'acces

    def test_sans_jeton_rien(self):
        """Le serveur n'ecoute que sur 127.0.0.1, mais un onglet ouvert sur la
        machine ne doit pas suffire a lire les candidatures."""
        self.assertEqual(self.client.get("/suivre").status_code, 401)
        self.assertEqual(self.client.post("/api/etape", json={"cles": ["a"], "etape": "postulee"}).status_code, 401)

    def test_le_jeton_ne_reste_pas_dans_l_url(self):
        """L'ancienne interface le remettait dans chaque lien, ce qui le faisait
        apparaitre dans l'historique du navigateur a chaque navigation."""
        r = self.client.get("/suivre", params={"token": self.jeton})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn(self.jeton, r.text)
        self.assertIn("qandi_token", r.cookies)

    # ------------------------------------------------------------ le tableau

    def test_refusee_et_ecartee_quittent_le_tableau(self):
        """Une pile qui ne fait que grossir ne merite pas un quart de la largeur.
        Et ecarter n'est pas se faire refuser : les deux sortent, pas au meme titre."""
        r = self.client.get("/suivre", params={"token": self.jeton})
        self.assertIn("Marbre", r.text)
        self.assertIn("Sillage", r.text)
        self.assertNotIn("Orvault", r.text)    # refusee : hors tableau, mais comptee
        self.assertNotIn("Ecartee", r.text)    # archivee : hors de tout
        self.assertIn("1 refusée de côté", r.text)

    def test_une_estimation_ne_se_lit_pas_comme_une_note(self):
        """Les deux etaient confondues dans un seul champ. La difference est
        pourtant verifiable : sans document, la note est une pre-evaluation."""
        r = self.client.get("/suivre", params={"token": self.jeton})
        self.assertIn("≈74", r.text, "l'estimation doit porter son tilde")
        self.assertIn(">92<", r.text, "un vrai score s'affiche nu")
        self.assertNotIn("≈92", r.text)

    def test_la_source_arrive_jusqu_a_la_carte(self):
        """Elle etait perdue a la frontiere de la projection."""
        r = self.client.get("/suivre", params={"token": self.jeton})
        self.assertIn(">FT<", r.text)
        self.assertIn(">GH<", r.text)

    def test_chaque_carte_porte_une_date(self):
        """Trois jours et trois mois se ressemblaient : la carte n'affichait
        ni generated_at ni stage_at."""
        r = self.client.get("/suivre", params={"token": self.jeton})
        self.assertIn("carte__meta", r.text)

    # -------------------------------------------------------------- agir

    def test_deplacer(self):
        r = self.client.post("/api/etape", params={"token": self.jeton},
                             json={"cles": ["a"], "etape": "entretien"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual({a.id: a.stage for a in self.apps.load()}["a"], "entretien")

    def test_une_etape_inventee_est_refusee(self):
        r = self.client.post("/api/etape", params={"token": self.jeton},
                             json={"cles": ["a"], "etape": "youpi"})
        self.assertEqual(r.status_code, 400)

    def test_ecarter_archive_au_lieu_de_refuser(self):
        self.client.post("/api/ecarter", params={"token": self.jeton}, json={"cles": ["a"]})
        a = {x.id: x for x in self.apps.load()}["a"]
        self.assertTrue(a.archived)
        self.assertNotEqual(a.stage, self.apps.REJECTED)

    # ----------------------------------------------------------- la traversee

    def test_le_pdf_ne_sort_pas_de_out(self):
        """Le parametre vient d'une URL. Sans les trois verifications de
        resolve_pdf, un '../..' donnerait a lire n'importe quel fichier."""
        for mauvais in ("../../etc/passwd", "..\\..\\windows\\system32\\config",
                        "", "pas-un-pdf.txt"):
            with self.subTest(cle=mauvais):
                r = self.client.get("/fichier", params={"token": self.jeton, "cle": mauvais})
                self.assertEqual(r.status_code, 404)


if __name__ == "__main__":
    unittest.main()
