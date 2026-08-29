"""L'entite unique du suivi, et la reprise des trois anciens magasins.

Ce qui est verifie ici est ce qui justifiait l'unification : une candidature peut
exister sans document, une offre reconnue enrichit une candidature au lieu de la
dupliquer, et un abandon volontaire ne devient pas un refus d'employeur.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class Modele(unittest.TestCase):
    def test_candidature_sans_document(self):
        """Le cas que l'ancien modele ne savait pas representer : une piste reperee,
        pas encore redigee. Elle vivait dans .scout.json, invisible du suivi."""
        from cvgen.app.applications import SPOTTED, Application

        a = Application(id="offre-1", company="Acme", job_title="SE")
        self.assertFalse(a.has_document)
        self.assertEqual(a.stage, SPOTTED)
        self.assertIn("has_document", a.as_dict())

    def test_document_implique_candidature(self):
        from cvgen.app.applications import Application

        a = Application(id="2026-01-01/cv.pdf", document_key="2026-01-01/cv.pdf")
        self.assertTrue(a.has_document)

    def test_archive_et_refus_sont_distincts(self):
        """Abandonner une piste et se faire refuser sont deux faits differents.
        L'ancien modele les confondait, ce qui ecrivait une histoire fausse."""
        from cvgen.app.applications import REJECTED, Application

        abandon = Application(id="a", archived=True)
        refus = Application(id="b", stage=REJECTED)
        self.assertTrue(abandon.archived)
        self.assertNotEqual(abandon.stage, REJECTED)
        self.assertFalse(refus.archived)


class Projection(unittest.TestCase):
    def test_score_retombe_sur_l_estimation(self):
        """Sans CV, on affiche la pre-evaluation plutot que rien. Les confondre
        serait faux ; ne rien montrer, inutile."""
        from cvgen.app.applications import Application
        from cvgen.app.tracking import _to_entry

        e = _to_entry(Application(id="x", match_estimate=71))
        self.assertEqual(e.score, 71)
        self.assertFalse(e.has_document)

        e2 = _to_entry(Application(id="y", match_estimate=71, match_score=64,
                                   document_key="d.pdf"))
        self.assertEqual(e2.score, 64, "le score du CV prime sur l'estimation")


class Reprise(unittest.TestCase):
    """La reprise doit etre sans perte : une offre sans CV reste une piste, un CV
    sans offre reste une candidature reelle."""

    def test_aucune_perte(self):
        from cvgen.app import migration

        rapport = migration.run(dry=True)
        attendu = rapport["depuis_traces"] + rapport["offres_sans_cv"]
        self.assertEqual(rapport["total"], attendu,
                         "chaque trace et chaque offre non fusionnee doit survivre")

    def test_fusion_par_url_puis_metier(self):
        from cvgen.app import migration

        rapport = migration.run(dry=True)
        # Les fusions evitent les doublons : elles doivent exister sans tout absorber.
        self.assertGreaterEqual(rapport["fusions_par_url"], 0)
        self.assertLessEqual(
            rapport["fusions_par_url"] + rapport["fusions_par_entreprise_intitule"],
            rapport["total"])

    def test_chaque_trace_donne_un_document(self):
        from cvgen.app import migration

        rapport = migration.run(dry=True)
        self.assertEqual(rapport["avec_document"], rapport["depuis_traces"])


class Traversee(unittest.TestCase):
    def test_resolve_pdf_reste_dans_out(self):
        from cvgen.app.tracking import resolve_pdf

        for mauvais in ("../../etc/passwd", "..\\..\\windows\\system32\\config",
                        "", "pas-un-pdf.txt"):
            with self.subTest(cle=mauvais):
                self.assertIsNone(resolve_pdf(mauvais))



class VeilleVersMagasinUnique(unittest.TestCase):
    """Un scan ne doit jamais effacer ce qui a ete acquis. La pertinence et la
    fraicheur viennent de la source et se rafraichissent ; la pre-evaluation, l'etape
    et le document ont ete payes ou decides, ils se preservent."""

    def setUp(self):
        """Magasin temporaire. Ecrire dans le magasin reel puis le restaurer parait
        anodin, mais le serveur tourne pendant les tests : une carte deplacee dans
        l'interface au mauvais moment serait ecrasee par la restauration. Un test ne
        doit jamais pouvoir detruire une donnee de travail."""
        from cvgen.app import applications as apps

        self.apps = apps
        self._vrai_store = apps.STORE
        self._tmp = tempfile.TemporaryDirectory()
        apps.STORE = Path(self._tmp.name) / "applications.json"

    def tearDown(self):
        self.apps.STORE = self._vrai_store
        self._tmp.cleanup()

    def _offre(self, **kw):
        from cvgen.app.watch import Offer

        base = dict(id="t1", source="test", title="Solutions Engineer",
                    company="Acme", location="Paris, France",
                    url="https://exemple.test/1", posted="2026-08-01",
                    score=77, reasons=["titre"])
        base.update(kw)
        return Offer(**base)

    def test_offre_neuve_devient_candidature(self):
        from cvgen.app import watch

        self.apps.save([])
        watch.save([self._offre()])
        toutes = self.apps.load()
        self.assertEqual(len(toutes), 1)
        self.assertEqual(toutes[0].company, "Acme")
        self.assertFalse(toutes[0].has_document, "une piste n'a pas encore de CV")

    def test_rescan_rafraichit_sans_effacer(self):
        from cvgen.app import watch

        self.apps.save([])
        watch.save([self._offre()])
        cible = self.apps.load()[0]
        cible.match_estimate = 67
        cible.stage = self.apps.APPLIED
        self.apps.save([cible])

        watch.save([self._offre(score=42, reasons=["nouveau scan"])])
        apres = self.apps.load()[0]
        self.assertEqual(apres.relevance, 42, "la pertinence vient de la source")
        self.assertEqual(apres.match_estimate, 67, "l'evaluation payee se preserve")
        self.assertEqual(apres.stage, self.apps.APPLIED, "l'etape decidee se preserve")

    def test_rescan_n_ecrase_pas_un_document(self):
        from cvgen.app import watch

        self.apps.save([self.apps.Application(
            id="2026-01-01/cv.pdf", url="https://exemple.test/1",
            company="Acme", document_key="2026-01-01/cv.pdf")])
        watch.save([self._offre()])
        toutes = self.apps.load()
        self.assertEqual(len(toutes), 1, "l'offre rejoint la candidature, ne la double pas")
        self.assertEqual(toutes[0].document_key, "2026-01-01/cv.pdf")

    def test_ignorer_archive_au_lieu_de_refuser(self):
        """Ecarter une piste n'est pas se faire refuser : l'ancien modele confondait
        les deux, ce qui ecrivait une histoire fausse."""
        from cvgen.app import watch

        self.apps.save([])
        watch.save([self._offre()])
        oid = self.apps.load()[0].id
        watch.set_status([oid], "ignore")
        a = self.apps.load()[0]
        self.assertTrue(a.archived)
        self.assertNotEqual(a.stage, self.apps.REJECTED)

    def test_separation_repose_sur_un_fait(self):
        """`load()` ne s'appuie plus sur un statut a maintenir a la main mais sur la
        presence d'un document, qui est verifiable."""
        from cvgen.app import watch

        self.apps.save([
            self.apps.Application(id="offre-a", company="Sans CV"),
            self.apps.Application(id="b.pdf", company="Avec CV", document_key="b.pdf"),
        ])
        d = watch.load()
        self.assertEqual([o["company"] for o in d["offers"]], ["Sans CV"])
        self.assertEqual([o["company"] for o in d["applied"]], ["Avec CV"])


if __name__ == "__main__":
    unittest.main()
