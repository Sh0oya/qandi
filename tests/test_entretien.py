"""L'entretien : le modele demande, il n'affirme pas — et on le verifie.

Ces tests portent sur le seul endroit ou la garantie tient vraiment : la
verification en Python. « Ne cite que ce qui est ecrit » est une phrase dans un
prompt ; « ce fragment se retrouve-t-il dans la reponse » est un test. Seul le
second survit a un changement de modele.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cvgen.core.cv.entretien import (BLOCS, MIN_CITATION, QUESTIONS_SCHEMA,  # noqa: E402
                                     VERSEMENT_SCHEMA, etayes, verifier_versement)


class LeSchemaNePermetPasD_Affirmer(unittest.TestCase):
    """La forme fait le travail que la consigne ne peut pas faire.

    On pourrait ecrire « ne rends que des questions » et esperer. Le schema, lui,
    n'offre aucun champ ou ecrire une affirmation : ce n'est pas une consigne que
    le modele peut ignorer, c'est une case qui n'existe pas.
    """

    def test_une_question_n_a_pas_de_champ_reponse(self):
        question = QUESTIONS_SCHEMA["properties"]["questions"]["items"]
        self.assertNotIn("reponse", question["properties"])
        self.assertNotIn("valeur", question["properties"])
        self.assertFalse(question["additionalProperties"],
                         "sans ce faux, le modele ajoute le champ qui lui manque")

    def test_une_question_dit_pourquoi_on_la_pose(self):
        """Une question dont on ne voit pas l'usage se repond mal, ou pas."""
        question = QUESTIONS_SCHEMA["properties"]["questions"]["items"]
        self.assertIn("pourquoi", question["required"])

    def test_le_modele_doit_dire_s_il_en_sait_assez(self):
        """Sans ce champ, la conversation n'a aucune condition d'arret et c'est
        la personne qui doit deviner quand s'arreter."""
        self.assertIn("suffisant", QUESTIONS_SCHEMA["required"])

    def test_un_ajout_doit_porter_sa_citation_et_sa_source(self):
        ajout = VERSEMENT_SCHEMA["properties"]["ajouts"]["items"]
        self.assertIn("citation", ajout["required"])
        self.assertIn("question", ajout["required"],
                      "sans l'identifiant, on ne sait pas dans quelle reponse chercher")

    def test_la_cle_ne_peut_designer_qu_une_experience_existante(self):
        """SUR UN VRAI APPEL, le modele a rendu `cle: "concilium_pipeline"` — un
        identifiant de sujet, pas de ligne — et le profil s'est retrouve avec
        trois employeurs pour une seule experience. Chaque citation etait
        pourtant exacte : c'est la STRUCTURE qui avait ete inventee, et la
        verification de citation ne regarde pas la structure."""
        from cvgen.core.cv.entretien import schema_versement

        ajout = schema_versement(("concilium", "ppc_digital"))[
            "properties"]["ajouts"]["items"]
        self.assertEqual(ajout["properties"]["cle"]["enum"],
                         ["", "concilium", "ppc_digital"])
        self.assertIn("cle", ajout["required"])

    def test_la_question_citee_est_un_repere_court_pas_un_uuid(self):
        """VU SUR UN PARCOURS DE BOUT EN BOUT. On demandait au modele de recopier
        `bd12d43e-a621-44c3-8493-00044b4393da` : trente-six caracteres sans
        structure ni sens. Deux ajouts sur deux ont ete refuses avec « cite une
        reponse qui n'existe pas », alors que leurs citations etaient exactes.

        Le refus etait juste — on ne verifie pas contre une source qu'on
        n'identifie pas — mais la faute etait dans la question posee."""
        from cvgen.core.cv.entretien import schema_versement

        ajout = schema_versement((), ("1", "2", "3"))["properties"]["ajouts"]["items"]
        self.assertEqual(ajout["properties"]["question"]["enum"], ["1", "2", "3"])

    def test_sans_repere_le_champ_reste_libre(self):
        """Le repli quand rien n'est en attente : un enum vide serait invalide."""
        from cvgen.core.cv.entretien import schema_versement

        ajout = schema_versement()["properties"]["ajouts"]["items"]
        self.assertNotIn("enum", ajout["properties"]["question"])

    def test_sans_experience_connue_seule_la_cle_vide_est_permise(self):
        from cvgen.core.cv.entretien import schema_versement

        ajout = schema_versement()["properties"]["ajouts"]["items"]
        self.assertEqual(ajout["properties"]["cle"]["enum"], [""])

    def test_une_relance_est_une_question_pas_une_affirmation(self):
        """Le modele peut relancer sur une reponse floue, mais seulement DEMANDER :
        la relance a la forme d'une question (texte, pourquoi, repere) et aucun
        champ ou ecrire ce qu'il a compris. Distinct de `signale`, qui reste
        une note."""
        from cvgen.core.cv.entretien import MAX_RELANCES, schema_versement

        schema = schema_versement((), ("1", "2"))
        self.assertIn("relances", schema["required"])
        relances = schema["properties"]["relances"]
        self.assertEqual(relances["maxItems"], MAX_RELANCES)
        relance = relances["items"]
        self.assertEqual(set(relance["properties"]), {"texte", "pourquoi", "repere"})
        self.assertEqual(set(relance["required"]), {"texte", "pourquoi", "repere"})
        self.assertFalse(relance["additionalProperties"])
        for interdit in ("reponse", "valeur", "citation", "bloc"):
            self.assertNotIn(interdit, relance["properties"])
        self.assertEqual(relance["properties"]["repere"]["enum"], ["1", "2"],
                         "la relance designe la reponse qui l'a provoquee, par son repere")
        # Le schema de versement entier n'offre toujours aucun champ hors
        # ajouts cites, notes et questions.
        self.assertEqual(set(schema["properties"]), {"ajouts", "signale", "relances"})

    def test_les_blocs_ecrivables_sont_une_liste_fermee(self):
        """Un modele ne doit pas pouvoir ecrire dans `cv_rules` ni
        `hard_exclusions` : ce sont eux qui decident du comportement du
        generateur, pas du contenu."""
        ajout = VERSEMENT_SCHEMA["properties"]["ajouts"]["items"]
        self.assertEqual(set(ajout["properties"]["bloc"]["enum"]), set(BLOCS))
        for interdit in ("cv_rules", "hard_exclusions", "profile"):
            self.assertNotIn(interdit, BLOCS)


class LaCitationEstVerifiee(unittest.TestCase):
    REPONSES = {
        "q1": "J'ai construit le pipeline de reporting de Concilium, qui faisait "
              "passer la production du bilan mensuel de trois jours a quatre heures.",
        "q2": "J'utilise Python tous les jours depuis deux ans, surtout pandas.",
    }

    def _ajout(self, **kw):
        base = {"bloc": "experience", "cle": "concilium",
                "valeur": "Pipeline de reporting", "question": "q1",
                "citation": "faisait passer la production du bilan mensuel"}
        base.update(kw)
        return {"ajouts": [base], "signale": []}

    def test_une_citation_presente_passe(self):
        self.assertEqual(verifier_versement(self._ajout(), self.REPONSES), [])
        self.assertEqual(len(etayes(self._ajout(), self.REPONSES)), 1)

    def test_une_citation_absente_est_refusee(self):
        propose = self._ajout(citation="a divise par dix le temps de traitement")
        souci = verifier_versement(propose, self.REPONSES)
        self.assertEqual(len(souci), 1)
        self.assertIn("pas dans ta réponse", souci[0]["motif"])
        # Le refus est STRUCTURE : l'ecran doit savoir quelle carte rouvrir.
        self.assertEqual(souci[0]["repere"], "q1")
        self.assertEqual(souci[0]["valeur"], "Pipeline de reporting")
        self.assertEqual(etayes(propose, self.REPONSES), [])

    def test_une_citation_prise_dans_UNE_AUTRE_reponse_est_refusee(self):
        """C'est tout l'interet de l'identifiant de question. Sans lui, la
        verification porterait sur la concatenation de toutes les reponses — donc
        serait presque toujours vraie, donc inutile."""
        propose = self._ajout(citation="J'utilise Python tous les jours depuis deux ans")
        self.assertEqual(len(verifier_versement(propose, self.REPONSES)), 1)

    def test_une_citation_trop_courte_est_refusee(self):
        """« Python » se retrouve dans n'importe quelle reponse qui parle de
        code : une citation courte ne prouve rien."""
        propose = self._ajout(citation="Python")
        souci = verifier_versement(propose, self.REPONSES)
        self.assertIn("trop courte", souci[0]["motif"])
        self.assertLess(len("Python"), MIN_CITATION)

    def test_une_question_inconnue_est_refusee(self):
        propose = self._ajout(question="q-inventee")
        souci = verifier_versement(propose, self.REPONSES)
        self.assertIn("n’existe pas", souci[0]["motif"])
        self.assertEqual(souci[0]["repere"], "", "aucune carte a rouvrir : la reponse n'existe pas")

    def test_la_ponctuation_et_les_accents_ne_font_pas_echouer(self):
        """Une reponse tapee dans un navigateur passe par le presse-papier, des
        guillemets typographiques, des espaces insecables. On compare ce qui a
        ete DIT, pas la facon dont ca a ete encode."""
        reponses = {"q1": "On est passés de 3 jours à 4 heures — sur 200 dossiers/mois."}
        propose = self._ajout(citation="passes de 3 jours a 4 heures, sur 200 dossiers")
        self.assertEqual(verifier_versement(propose, reponses), [])

    def test_un_bloc_hors_liste_ne_passe_pas_meme_bien_cite(self):
        propose = self._ajout(bloc="cv_rules")
        self.assertEqual(etayes(propose, self.REPONSES), [],
                         "une citation valide ne donne pas le droit d'ecrire n'importe où")


class LeVersementRangeAuBonEndroit(unittest.TestCase):
    def test_une_realisation_rejoint_son_experience(self):
        from cvgen.app.bienvenue import _poser_ajout

        contenu = {"experience": {"concilium": {"employeur": "Concilium",
                                                "realisations": ["déjà là"]}}}
        sortie = _poser_ajout(contenu, {
            "bloc": "experience", "cle": "concilium",
            "valeur": "Pipeline de reporting, 3 jours → 4 heures"})
        self.assertEqual(sortie["experience"]["concilium"]["realisations"],
                         ["déjà là", "Pipeline de reporting, 3 jours → 4 heures"])

    def test_une_technologie_confirmee_ne_se_melange_pas_aux_citees(self):
        """Un CV qui ecrit « Python » ne dit pas « expert Python ». Les deux
        listes restent distinctes : le niveau vient de la discussion, pas du
        document."""
        from cvgen.app.bienvenue import _poser_ajout

        contenu = {"tech_stack": {"citees_cv": ["Python", "SQL"]}}
        sortie = _poser_ajout(contenu, {"bloc": "tech_stack", "valeur": "Python, 2 ans"})
        self.assertEqual(sortie["tech_stack"]["citees_cv"], ["Python", "SQL"])
        self.assertEqual(sortie["tech_stack"]["confirmees"], ["Python, 2 ans"])

    def test_une_cle_inconnue_ne_cree_pas_un_employeur(self):
        """La deuxieme moitie de la fermeture : meme si un schema bypasse
        l'enum, l'ecriture refuse de fabriquer une ligne d'experience."""
        from cvgen.app.bienvenue import _poser_ajout

        contenu = {"experience": {"concilium": {"employeur": "Concilium",
                                                "realisations": []}}}
        sortie = _poser_ajout(contenu, {
            "bloc": "experience", "cle": "concilium_pipeline",
            "valeur": "Pipeline de reporting, 3 jours → 4 heures"})
        self.assertEqual(list(sortie["experience"]), ["concilium"],
                         "aucun employeur ne doit apparaître")
        self.assertIn("Pipeline de reporting, 3 jours → 4 heures", sortie["atouts"],
                      "la réalisation est vraie et citée : on la range, on ne la jette pas")

    def test_un_ajout_ne_remplace_jamais(self):
        from cvgen.app.bienvenue import _poser_ajout

        contenu = {"atouts": ["premier"]}
        sortie = _poser_ajout(contenu, {"bloc": "atouts", "valeur": "second"})
        self.assertEqual(sortie["atouts"], ["premier", "second"])

    def test_deux_fois_la_meme_valeur_n_entre_qu_une_fois(self):
        from cvgen.app.bienvenue import _poser_ajout

        contenu = {"atouts": ["Python avancé"]}
        sortie = _poser_ajout(contenu, {"bloc": "atouts", "valeur": "python avancé"})
        self.assertEqual(len(sortie["atouts"]), 1)


if __name__ == "__main__":
    unittest.main()


class LesGardeFousFontL_AllerRetour(unittest.TestCase):
    """`profil.garde_fous` est un `text[]`, une regle est un OBJET.

    MESURE AU MOMENT DU DEFAUT : 45 regles ecrites avec `str(dict)`, 4 relues.
    Les 41 perdues sont exactement celles qui interdisent d'ecrire une
    certification non obtenue sur un CV — c'est-a-dire le coeur du dispositif
    anti-invention. Rien n'aurait signale la perte : le CV serait simplement
    devenu plus flatteur.
    """

    REGLES = [
        {"kind": "terme", "target": "bloomberg market concepts",
         "scope": "tout", "reason": "certification interdite"},
        {"kind": "mot", "target": "expert", "reason": "niveau non demontrable"},
    ]

    def test_un_objet_survit_a_la_colonne_texte(self):
        from cvgen.app.profile import decoder_gardes, encoder_gardes

        encodees = encoder_gardes(self.REGLES)
        self.assertTrue(all(isinstance(e, str) for e in encodees),
                        "une colonne text[] n'accepte que du texte")
        self.assertEqual(decoder_gardes(encodees), self.REGLES)

    def test_str_dict_ne_survit_pas(self):
        """La preuve que le format compte : `str()` produit du Python litteral,
        que rien ne relit."""
        from cvgen.app.profile import decoder_gardes

        self.assertEqual(decoder_gardes([str(r) for r in self.REGLES]), [])

    def test_une_entree_illisible_est_ignoree_pas_devinee(self):
        from cvgen.app.profile import decoder_gardes

        self.assertEqual(decoder_gardes(["{cassé", "", "[]", '{"reason": "sans cible"}']), [])

    def test_les_regles_relues_derivent_comme_le_fichier(self):
        from cvgen.app.profile import decoder_gardes, encoder_gardes
        from cvgen.core import rules as _rules

        profil = {"profile": {"nom": "X"}, "garde_fous": self.REGLES}
        depuis_fichier = _rules.derive(profil)
        depuis_base = _rules.derive(
            {"profile": {"nom": "X"},
             "garde_fous": decoder_gardes(encoder_gardes(self.REGLES))})
        self.assertEqual([str(r) for r in depuis_base],
                         [str(r) for r in depuis_fichier])
        self.assertEqual(len(depuis_base), 2)
