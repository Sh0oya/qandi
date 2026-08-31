"""Dix CV disent la meme chose dix fois, et pas tout a fait pareil.

Une personne qui candidate depuis deux ans a dix versions de son CV. Les lire un
par un donne dix fois « Assistant chef de projet — Concilium » en dix nuances, et
dix questions qui demandent la meme chose avec d'autres mots. C'est ce dernier
point qui compte le plus : les 97 questions heritees de la base sont
**96 formulations distinctes**, donc indedoublonnables par comparaison exacte.

Ces tests portent sur le rapprochement, qui se fait AVANT que le modele ne
reprenne la parole — et donc sans lui.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cvgen.core.cv.fusion import (dedoublonner_questions, fusionner)  # noqa: E402


def lecture(fichier, **propose):
    base = {"identite": {}, "experiences": [], "projets": [], "formation": [],
            "langues": [], "certifications": [], "technologies": {"citees": []},
            "chiffres": [], "a_confirmer": [], "illisible": [], "non_etaye": []}
    base.update(propose)
    return {"fichier": fichier, "propose": base}


class UneExperienceVueDeuxFoisResteUne(unittest.TestCase):
    def _deux(self):
        return [
            lecture("cv-2024.pdf", experiences=[{
                "employeur": "Concilium", "intitule": "Assistant chef de projet",
                "debut": "2024", "fin": "2025",
                "realisations": ["Coordination de 150 projets"],
                "technologies": ["Notion"], "citation": "assistant chef de projet"}]),
            lecture("cv-2026.pdf", experiences=[{
                "employeur": "CONCILIUM", "intitule": "Assistant chef de projet",
                "debut": "septembre 2024", "fin": "septembre 2025", "lieu": "Paris",
                "realisations": ["Pilotage du portefeuille digital"],
                "technologies": ["Python"], "citation": "assistant chef de projet"}]),
        ]

    def test_le_meme_poste_ne_compte_qu_une_fois(self):
        """La casse et la ponctuation ne font pas deux employeurs."""
        fusion = fusionner(self._deux())
        self.assertEqual(len(fusion["experiences"]), 1)

    def test_les_realisations_se_cumulent(self):
        """C'est un reservoir de formulations deja utilisees, exactement ce que
        le corpus apporte — pas une version qui remplace l'autre."""
        exp = fusionner(self._deux())["experiences"][0]
        self.assertEqual(exp["realisations"],
                         ["Coordination de 150 projets", "Pilotage du portefeuille digital"])
        self.assertEqual(exp["technologies"], ["Notion", "Python"])

    def test_la_date_la_plus_precise_gagne(self):
        """« septembre 2024 » vaut mieux que « 2024 », et c'est verifiable sans
        rien interpreter : c'est la plus longue."""
        exp = fusionner(self._deux())["experiences"][0]
        self.assertEqual(exp["debut"], "septembre 2024")
        self.assertEqual(exp["fin"], "septembre 2025")
        self.assertEqual(exp["lieu"], "Paris")

    def test_les_sources_sont_gardees(self):
        """UNE INFORMATION CONFIRMEE PAR PLUSIEURS DOCUMENTS VAUT PLUS QU'UNE
        INFORMATION VUE UNE FOIS. Le compte n'est pas decoratif : c'est un
        signal que rien d'autre ne donne."""
        exp = fusionner(self._deux())["experiences"][0]
        self.assertEqual(exp["sources"], ["cv-2024.pdf", "cv-2026.pdf"])

    def test_le_meme_poste_ecrit_autrement_reste_un(self):
        """TROUVE SUR TROIS VRAIS CV. Le meme freelance y est ecrit
        `employeur="Freelance"` dans deux documents et
        `employeur="CONSULTANT FREELANCE"` dans le troisieme, intitule identique.
        La cle exacte en faisait deux experiences — et la reponse d'entretien
        allait ensuite dans l'une des deux, au hasard."""
        fusion = fusionner([
            lecture("a.pdf", experiences=[{
                "employeur": "Freelance",
                "intitule": "CONSULTANT FREELANCE IA, DATA & TRANSFORMATION DIGITALE",
                "debut": "OCTOBRE 2025", "fin": "AUJOURD’HUI", "realisations": []}]),
            lecture("b.pdf", experiences=[{
                "employeur": "CONSULTANT FREELANCE",
                "intitule": "CONSULTANT FREELANCE IA, DATA & TRANSFORMATION DIGITALE",
                "debut": "OCTOBRE 2025", "fin": "AUJOURD’HUI", "realisations": []}]),
        ])
        self.assertEqual(len(fusion["experiences"]), 1)
        self.assertEqual(len(fusion["experiences"][0]["sources"]), 2)

    def test_deux_employeurs_avec_le_meme_intitule_restent_deux(self):
        """LE CONTRE-EXEMPLE QUI INTERDIT LA SOLUTION FACILE. Rapprocher sur la
        concatenation employeur+intitule donne ici deux mots communs sur trois,
        au-dessus du seuil : Acme et Globex n'en feraient plus qu'un."""
        fusion = fusionner([
            lecture("a.pdf", experiences=[{"employeur": "Acme", "intitule": "Data Analyst",
                                           "realisations": []}]),
            lecture("b.pdf", experiences=[{"employeur": "Globex", "intitule": "Data Analyst",
                                           "realisations": []}]),
        ])
        self.assertEqual(len(fusion["experiences"]), 2)

    def test_sans_intitule_l_employeur_seul_ne_suffit_pas(self):
        """On prefere deux lignes a une fusion fausse : rien ne dit que deux
        passages chez le meme employeur sont le meme poste."""
        fusion = fusionner([
            lecture("a.pdf", experiences=[{"employeur": "Acme", "intitule": "",
                                           "realisations": []}]),
            lecture("b.pdf", experiences=[{"employeur": "Acme", "intitule": "Data Analyst",
                                           "realisations": []}]),
        ])
        self.assertEqual(len(fusion["experiences"]), 2)

    def test_deux_postes_chez_le_meme_employeur_restent_deux(self):
        fusion = fusionner([
            lecture("a.pdf", experiences=[
                {"employeur": "Concilium", "intitule": "Stagiaire", "realisations": []},
                {"employeur": "Concilium", "intitule": "Assistant chef de projet",
                 "realisations": []}]),
        ])
        self.assertEqual(len(fusion["experiences"]), 2)


class LesQuestionsNeSeRepetentPas(unittest.TestCase):
    def test_deux_formulations_du_meme_trou_n_en_font_qu_une(self):
        """LE POINT DE DEPART DE TOUT LE MODULE. Un dedoublonnage exact n'en
        retire aucune : les 97 questions de la base sont 96 formulations."""
        gardees = dedoublonner_questions([
            "Quelle était la durée de ta mission chez Concilium ?",
            "Combien de temps as-tu passé chez Concilium sur cette mission ?",
        ])
        self.assertEqual(len(gardees), 1)

    def test_la_formulation_la_plus_precise_est_gardee(self):
        """Entre deux facons de demander la meme chose, celle qui appelle la
        meilleure reponse."""
        gardees = dedoublonner_questions([
            "Durée de la mission Concilium ?",
            "Quelle était la durée exacte de ta mission chez Concilium, en mois ?",
        ])
        self.assertEqual(gardees,
                         ["Quelle était la durée exacte de ta mission chez Concilium, en mois ?"])

    def test_deux_questions_differentes_restent_deux(self):
        gardees = dedoublonner_questions([
            "Quelle était la taille de l'équipe chez Concilium ?",
            "Quel budget as-tu piloté chez PPC Digital ?",
        ])
        self.assertEqual(len(gardees), 2)

    def test_les_mots_outils_ne_rapprochent_pas_deux_sujets(self):
        """Sans la liste de mots vides, « quelle est la durée de ton stage » et
        « quelle est la taille de ton équipe » partagent quatre mots sur six."""
        gardees = dedoublonner_questions([
            "Quelle est la durée de ton stage ?",
            "Quelle est la taille de ton équipe ?",
        ])
        self.assertEqual(len(gardees), 2)

    def test_une_question_trop_courte_est_ecartee(self):
        self.assertEqual(dedoublonner_questions(["?", "ok", ""]), [])

    def test_le_compte_avant_fusion_est_conserve(self):
        """Pour pouvoir le DIRE a l'ecran : « 18 questions sont devenues 6 »."""
        fusion = fusionner([
            lecture("a.pdf", a_confirmer=["Quelle était la durée chez Concilium ?"]),
            lecture("b.pdf", a_confirmer=["Combien de temps chez Concilium ?",
                                          "Quel budget chez PPC Digital ?"]),
        ])
        self.assertEqual(fusion["questions_avant_fusion"], 3)
        self.assertEqual(len(fusion["a_confirmer"]), 2)


class LeResteSeCumuleSansDoublon(unittest.TestCase):
    def test_l_identite_se_complete_sans_ecraser(self):
        """Le premier CV donne le squelette, les suivants comblent les trous.
        Un CV recent sans telephone ne doit pas effacer celui d'avant."""
        fusion = fusionner([
            lecture("a.pdf", identite={"nom": "Mathieu Haye", "telephone": "+33 6"}),
            lecture("b.pdf", identite={"nom": "M. Haye", "courriel": "m@exemple.fr"}),
        ])
        self.assertEqual(fusion["identite"]["nom"], "Mathieu Haye")
        self.assertEqual(fusion["identite"]["telephone"], "+33 6")
        self.assertEqual(fusion["identite"]["courriel"], "m@exemple.fr")

    def test_les_technologies_s_unissent(self):
        fusion = fusionner([
            lecture("a.pdf", technologies={"citees": ["Python", "SQL"]}),
            lecture("b.pdf", technologies={"citees": ["sql", "Notion"]}),
        ])
        self.assertEqual(fusion["technologies"]["citees"], ["Python", "SQL", "Notion"])

    def test_un_projet_vu_deux_fois_garde_ses_deux_sources(self):
        fusion = fusionner([
            lecture("a.pdf", projets=[{"nom": "Scraper", "quoi": "x",
                                       "technologies": ["Python"]}]),
            lecture("b.pdf", projets=[{"nom": "scraper", "quoi": "y",
                                       "technologies": ["Playwright"]}]),
        ])
        self.assertEqual(len(fusion["projets"]), 1)
        self.assertEqual(fusion["projets"][0]["technologies"], ["Python", "Playwright"])
        self.assertEqual(len(fusion["projets"][0]["sources"]), 2)

    def test_un_seul_cv_passe_par_le_meme_chemin(self):
        """La fusion d'une liste d'un element rend cet element, plus les
        sources. Sans ca, le cas le plus courant aurait un code a part."""
        fusion = fusionner([lecture("seul.pdf", experiences=[
            {"employeur": "Acme", "intitule": "SE", "realisations": ["une"]}])])
        self.assertEqual(fusion["fichiers"], ["seul.pdf"])
        self.assertEqual(fusion["experiences"][0]["sources"], ["seul.pdf"])

    def test_aucune_lecture_rend_une_forme_vide_mais_complete(self):
        """L'ecran boucle sur chaque cle : une cle absente le ferait tomber."""
        fusion = fusionner([])
        for cle in ("identite", "experiences", "projets", "a_confirmer", "fichiers"):
            self.assertIn(cle, fusion)
        self.assertEqual(fusion["experiences"], [])

    def test_une_proposition_abimee_n_arrete_pas_les_autres(self):
        fusion = fusionner([
            {"fichier": "casse.pdf", "propose": "pas un objet"},
            lecture("bon.pdf", experiences=[{"employeur": "Acme", "intitule": "SE",
                                             "realisations": []}]),
        ])
        self.assertEqual(len(fusion["experiences"]), 1)


if __name__ == "__main__":
    unittest.main()
