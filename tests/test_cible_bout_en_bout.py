"""La cible de carriere traverse tout : prompt, schema, bareme, validation.

`core/cv/cible.py` existait pour que la cible soit une DONNEE, et rien ne le
lisait : le prompt disait « pour Mathieu Haye », « face a environ 12 mois en
entreprise plus 10 mois de freelance », « vers un poste de Forward Deployed
Engineer dans deux ans », et le schema de trajectoire etait une constante de
module. Un deuxieme compte etait note contre la biographie et la trajectoire du
premier — et son ecran « Ou tu veux aller » n'avait aucun effet.

C'est le mensonge le plus silencieux que le produit portait : rien ne plantait,
les notes sortaient, elles etaient simplement celles de quelqu'un d'autre.

Ces tests posent une AUTRE cible, et verifient qu'elle arrive partout ou la
premiere etait ecrite en dur.
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from faux_comptes import FauxComptes                    # noqa: E402
from faux_supabase import FausseBase                    # noqa: E402

from cvgen.core.cv.cible import DEFAUT, Cible, Critere  # noqa: E402

PRODUIT = Cible(
    role="Product Manager", horizon="trois ans",
    criteres=(
        Critere("impact_produit", 60, "decisions produit prises et mesurees"),
        Critere("exposition_clients", 40, "contact direct avec les utilisateurs"),
    ),
    condition_plafond="sans_utilisateurs",
    libelle_plafond="poste sans aucun contact utilisateur",
    plafond=30,
)


class LaCibleFaitL_AllerRetour(unittest.TestCase):
    def test_en_dict_puis_depuis_rend_la_meme_cible(self):
        self.assertEqual(Cible.depuis(PRODUIT.en_dict()), PRODUIT)

    def test_sans_donnees_c_est_le_defaut(self):
        """Un compte sans cible est note comme avant : c'est ce qui rend le
        changement verifiable sur les 105 candidatures deja calculees."""
        self.assertIs(Cible.depuis(None), DEFAUT)
        self.assertIs(Cible.depuis({}), DEFAUT)
        self.assertIs(Cible.depuis({"role": "X", "criteres": []}), DEFAUT)

    def test_une_cible_dont_les_poids_ne_font_pas_cent_leve(self):
        """Mieux vaut un ecran qui dit « ta cible est invalide » qu'un
        classement faux en silence."""
        donnees = PRODUIT.en_dict()
        donnees["criteres"][0]["poids"] = 50
        with self.assertRaises(ValueError):
            Cible.depuis(donnees)


class LeNoyauLaRecoit(unittest.TestCase):
    def test_la_consigne_nomme_le_role_l_horizon_et_chaque_critere(self):
        texte = PRODUIT.consigne()
        for attendu in ("Product Manager", "trois ans", "impact_produit",
                        "exposition_clients", "sans_utilisateurs",
                        "decisions produit prises et mesurees"):
            with self.subTest(attendu=attendu):
                self.assertIn(attendu, texte)
        self.assertNotIn("Forward Deployed", texte)

    def test_le_schema_est_celui_de_la_cible_et_ne_touche_pas_au_partage(self):
        """UNE COPIE, PAS UNE MUTATION. `CV_SCHEMA` est partage par tout le
        processus : y ecrire le bloc d'un locataire le poserait pour le suivant.
        « Construit a l'import, donc fige pour tout le monde » finirait dans
        l'autre sens : construit par le dernier, donc impose a tous."""
        from cvgen.core.cv.contract import CV_SCHEMA, schema_cv, schema_prescore

        bloc = schema_cv(PRODUIT)["properties"]["trajectory"]
        self.assertEqual(bloc["properties"]["impact_produit"]["maximum"], 60)
        self.assertIn("sans_utilisateurs", bloc["properties"])
        self.assertIn("impact_produit", bloc["required"])
        self.assertNotIn("contact_client_externe", bloc["properties"])

        partage = CV_SCHEMA["properties"]["trajectory"]["properties"]
        self.assertIn("contact_client_externe", partage)
        self.assertNotIn("impact_produit", partage)

        pre = schema_prescore(PRODUIT)["properties"]["trajectory"]["properties"]
        self.assertIn("exposition_clients", pre)

    def test_le_bareme_et_le_plafond_sont_ceux_de_la_cible(self):
        from cvgen.core.cv.contract import compute_trajectory

        note, detail = compute_trajectory(
            {"impact_produit": 55, "exposition_clients": 35}, PRODUIT)
        self.assertEqual(note, 90)
        self.assertTrue(any("decisions produit" in d for d in detail))

        plafonne, detail = compute_trajectory(
            {"impact_produit": 55, "exposition_clients": 35, "sans_utilisateurs": True},
            PRODUIT)
        self.assertEqual(plafonne, 30)
        self.assertTrue(any("30" in d for d in detail))

    def test_sans_cible_le_calcul_est_celui_d_avant(self):
        from cvgen.core.cv.contract import INTERNAL_CAP, TRAJECTORY, compute_trajectory

        self.assertEqual(TRAJECTORY, DEFAUT.bareme())
        self.assertEqual(INTERNAL_CAP, DEFAUT.plafond)
        note, _ = compute_trajectory({"contact_client_externe": 25, "profondeur_technique": 25,
                                      "exposition_ia_appliquee": 20,
                                      "echelle_et_complexite": 15, "signal_marche": 15,
                                      "role_interne": True})
        self.assertEqual(note, DEFAUT.plafond)

    def test_le_prompt_de_generation_ne_nomme_plus_personne_en_dur(self):
        from cvgen.core.prompt import SYSTEM_PROMPT, systeme

        for interdit in ("Mathieu", "12 mois", "10 mois de freelance"):
            with self.subTest(interdit=interdit):
                self.assertNotIn(interdit, SYSTEM_PROMPT)
        texte = systeme(PRODUIT, "Camille Durand")
        self.assertIn("Camille Durand", texte)
        self.assertIn("Product Manager", texte)
        self.assertIn("impact_produit", texte)
        self.assertNotIn("Forward Deployed", texte)
        self.assertNotIn("contact_client_externe", texte)

    def test_le_prompt_de_pre_evaluation_non_plus(self):
        from cvgen.app.prescore import systeme

        texte = systeme(PRODUIT, "Camille Durand")
        self.assertNotIn("Mathieu", texte)
        self.assertNotIn("12 mois", texte)
        self.assertIn("Product Manager", texte)
        self.assertIn("exposition_clients", texte)

    def test_la_validation_verifie_contre_la_cible_donnee(self):
        """Une reponse notee sur les criteres de la cible PRODUIT est valide
        pour elle et invalide pour le defaut — et reciproquement. Sans ca, on
        pourrait poser une cible et faire noter l'autre."""
        from cvgen.core.cv.contract import ContentError, compute_trajectory

        bloc_produit = {"impact_produit": 40, "exposition_clients": 20,
                        "sans_utilisateurs": False, "rationale": "r",
                        "apports": [], "impasses": []}
        note, _ = compute_trajectory(bloc_produit, PRODUIT)
        self.assertEqual(note, 60)
        # Contre le defaut, ces cles n'existent pas : tout vaut zero.
        note_defaut, _ = compute_trajectory(bloc_produit)
        self.assertEqual(note_defaut, 0)
        self.assertTrue(issubclass(ContentError, ValueError))


class L_ApplicationLaLitDansLaBase(unittest.TestCase):
    MOI = "11111111-1111-4111-8111-111111111111"

    def setUp(self):
        from cvgen.app import espace

        self.espace = espace
        self.base = FausseBase()
        self.base.poser("profil", {"utilisateur": self.MOI, "contenu": {}, "corpus": "",
                                   "cible": None, "garde_fous": []})
        self._ctx = espace.sous(self.MOI, self.base.client(self.MOI))
        self._ctx.__enter__()
        self.addCleanup(lambda: self._ctx.__exit__(None, None, None))

    def _profil(self):
        return next(p for p in self.base.tables["profil"] if p["utilisateur"] == self.MOI)

    def test_sans_cible_en_base_c_est_le_defaut(self):
        from cvgen.app import profile

        self.assertIs(profile.cible(), DEFAUT)

    def test_la_cible_posee_a_l_accueil_est_celle_que_lit_la_generation(self):
        """L'ecran « Ou tu veux aller » ecrit `profil.cible` ; `profile.cible()`
        est la seule porte par laquelle la generation et la pre-evaluation la
        lisent. Si les deux ne se parlent pas, l'ecran ment."""
        from cvgen.app import bienvenue, profile

        bienvenue.poser_cible({"role": "Product Manager", "horizon": "trois ans",
                               "criteres": [c.__dict__ for c in PRODUIT.criteres],
                               "condition_plafond": "sans_utilisateurs",
                               "libelle_plafond": "poste sans aucun contact utilisateur",
                               "plafond": 30})
        lue = profile.cible()
        self.assertEqual(lue.role, "Product Manager")
        self.assertEqual(lue.plafond, 30)
        self.assertEqual([c.cle for c in lue.criteres], ["impact_produit", "exposition_clients"])
        self.assertFalse(bienvenue.cible_actuelle().get("defaut"))

    def test_l_ecran_sait_quand_c_est_le_defaut(self):
        from cvgen.app import bienvenue

        self.assertTrue(bienvenue.cible_actuelle().get("defaut"))


class LeCorpusSeNourritDesDepots(unittest.TestCase):
    """Un CV depose est un ancien CV. Un compte neuf n'avait AUCUN corpus : seul
    `python -m cvgen ingest` l'ecrivait, depuis des fichiers poses a la main. Le
    modele redigeait donc sans le reservoir de formulations — qui pese 66 % de
    l'entree d'une generation chez le seul compte qui en avait un."""

    MOI = "11111111-1111-4111-8111-111111111111"

    def setUp(self):
        from cvgen.app import espace

        self.espace = espace
        self.base = FausseBase()
        self.base.poser("profil", {"utilisateur": self.MOI, "contenu": {}, "corpus": ""})
        self._ctx = espace.sous(self.MOI, self.base.client(self.MOI))
        self._ctx.__enter__()
        self.addCleanup(lambda: self._ctx.__exit__(None, None, None))

    def test_un_document_rejoint_le_corpus_avec_son_en_tete(self):
        from cvgen.app import profile

        profile.ajouter_au_corpus("cv-2024.pdf", "Assistant chef de projet chez Concilium.")
        corpus = profile.load_corpus()
        self.assertIn("--- DOCUMENT : cv-2024.pdf ---", corpus)
        self.assertIn("Concilium", corpus)

    def test_le_meme_nom_ne_compte_qu_une_fois(self):
        from cvgen.app import profile

        profile.ajouter_au_corpus("cv.pdf", "Texte A, assez long pour compter.")
        profile.ajouter_au_corpus("cv.pdf", "Texte B, un autre contenu entierement.")
        self.assertEqual(profile.load_corpus().count("--- DOCUMENT : cv.pdf ---"), 1)

    def test_le_meme_texte_sous_deux_noms_ne_compte_qu_une_fois(self):
        """Dix versions d'un CV portent dix noms et parfois le meme texte."""
        from cvgen.app import profile

        texte = "Coordination de cent cinquante projets digitaux par an chez Concilium."
        profile.ajouter_au_corpus("v1.pdf", texte)
        profile.ajouter_au_corpus("v2.pdf", texte)
        self.assertEqual(profile.load_corpus().count("Coordination de cent"), 1)

    def test_le_corpus_est_borne(self):
        from cvgen.app import profile

        for i in range(40):
            profile.ajouter_au_corpus(f"cv-{i}.pdf", f"doc {i} " + ("x" * 5000))
        self.assertLessEqual(len(profile.load_corpus()), profile.MAX_CORPUS + 40)
        self.assertIn("corpus tronque", profile.load_corpus())

    def test_le_worker_alimente_le_corpus_a_chaque_depot(self):
        """Le chemin reel : un depot par l'ecran passe par le worker, et c'est
        la que le corpus doit se remplir — pas seulement dans une fonction
        qu'on aurait pu appeler."""
        from cvgen.app import depot as lecture
        from cvgen.app import profile
        from cvgen.web import file as fichier
        from cvgen.web.app import config

        self._ctx.__exit__(None, None, None)          # le worker pose son propre contexte
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        vraies = self.espace.DONNEES
        self.espace.DONNEES = Path(tmp.name)
        self.addCleanup(lambda: setattr(self.espace, "DONNEES", vraies))

        comptes = FauxComptes(config, self.base)
        moi = comptes.inscrire("moi@exemple.test", "motdepasse-moi")
        travail = fichier.File()
        travail.brancher(comptes)

        vrai = lecture.analyser
        lecture.analyser = lambda *a, **k: {
            "identite": {"nom": "Moi"}, "experiences": [], "projets": [],
            "a_confirmer": [], "illisible": [], "non_etaye": [],
            "technologies": {"citees": []}}
        self.addCleanup(lambda: setattr(lecture, "analyser", vrai))

        texte = "Assistant chef de projets web chez Concilium, septembre 2024 a septembre 2025."
        travail.deposer(texte, "mon-cv.pdf", moi.utilisateur)
        travail._executer(travail.jobs.get_nowait(), config)

        with self.espace.sous(moi.utilisateur, comptes.client(moi)):
            corpus = profile.load_corpus()
        self.assertIn("--- DOCUMENT : mon-cv.pdf ---", corpus)
        self.assertIn("Concilium", corpus)
        # Et l'aller-retour dans l'autre sens : c'est ce corpus que la generation lit.
        with self.espace.sous(moi.utilisateur, comptes.client(moi)):
            self.assertIn("Concilium", profile.load_corpus())


if __name__ == "__main__":
    unittest.main()
