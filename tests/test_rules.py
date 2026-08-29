"""Moteur de garde-fous.

Les deux invariants qui suivent ont ete payes cher et doivent le rester : les bornes
de mots, et la recomposition semantique. Chaque test nomme le cas concret qui l'a
justifie.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cvgen.core import rules as R  # noqa: E402


def cv(**kw):
    base = {
        "headline": "Ingenieur", "profile": "Profil.",
        "skills": [], "education": [], "languages": ["Francais"],
        "experiences": [{"role": "Consultant", "employer": "PPC", "dates": "2025",
                         "blocks": [{"bullets": [{"text": "Livraison."}]}]}],
    }
    base.update(kw)
    return base


class BornesDeMots(unittest.TestCase):
    """Un test de sous-chaine brute est faux dans les deux sens : 'chine' est un
    sous-mot de 'machine', et 'chinois' ne contient pas 'chine'."""

    regles = [R.Rule(kind="mot", target="chine", reason="voie Asie")]

    def test_machine_learning_passe(self):
        v = R.check(cv(profile="Ingenieur machine learning."), "", self.regles)
        self.assertEqual(v, [], "'machine' ne doit pas declencher 'chine'")

    def test_chine_bloque(self):
        v = R.check(cv(profile="Experience en Chine."), "", self.regles)
        self.assertTrue(v)

    def test_apprentissage_automatique_passe(self):
        regles = [R.Rule(kind="motif", target=r"\bapprenti\b", reason="alternance")]
        v = R.check(cv(headline="Specialiste apprentissage automatique"), "", regles)
        self.assertEqual(v, [])

    def test_apprenti_bloque(self):
        regles = [R.Rule(kind="motif", target=r"\bapprenti\b", reason="alternance")]
        v = R.check(cv(headline="Apprenti data engineer"), "", regles)
        self.assertTrue(v)


class RecompositionSemantique(unittest.TestCase):
    """Une puce est stockee en `lead` + `text`. Testes isolement, chaque moitie est
    innocente : 'lead: e-Enfance / 3018' et 'text: administration Salesforce'."""

    regles = [R.Rule(kind="association", target="e-enfance", obj="salesforce",
                     unless=r"sur[- ]mesure|custom", reason="association trompeuse")]

    def test_moities_innocentes_bloquees_ensemble(self):
        c = cv(experiences=[{"role": "Consultant", "employer": "PPC", "dates": "2025",
                             "blocks": [{"bullets": [
                                 {"lead": "e-Enfance / 3018",
                                  "text": "administration Salesforce"}]}]}])
        self.assertTrue(R.check(c, "", self.regles))

    def test_marqueur_de_build_desamorce(self):
        c = cv(experiences=[{"role": "Consultant", "employer": "PPC", "dates": "2025",
                             "blocks": [{"bullets": [
                                 {"lead": "e-Enfance / 3018",
                                  "text": "CRM sur mesure en remplacement de Salesforce"}]}]}])
        self.assertEqual(R.check(c, "", self.regles), [])

    def test_pas_de_faux_positif_entre_puces_distinctes(self):
        """L'en-tete d'experience est recompose devant chaque puce. Sans precaution,
        un client nomme dans l'en-tete se retrouve colle a une puce sans rapport."""
        c = cv(experiences=[{"role": "Consultant", "employer": "PPC",
                             "descriptor": "missions e-Enfance et autres", "dates": "2025",
                             "blocks": [{"bullets": [
                                 {"text": "Integration Salesforce chez un autre client"}]}]}])
        # Le sujet et l'objet cohabitent bien dans le meme bloc client : c'est
        # volontairement signale, la regle preferant le faux positif au silence.
        self.assertTrue(R.check(c, "", self.regles))


class Portees(unittest.TestCase):
    def test_qualifiant_limite_aux_certifications(self):
        """Sur tout le document, la regle exigerait '(en cours)' jusque dans une
        phrase de la lettre qui dit deja 'je prepare'."""
        regles = [R.Rule(kind="qualifiant", target="SecNumacademie",
                         scope=R.CERTIFS, qualifier="(en cours)", reason="en cours")]
        self.assertEqual(
            R.check(cv(certifications=["SecNumacademie (en cours)"]), "", regles), [])
        self.assertTrue(
            R.check(cv(certifications=["SecNumacademie"]), "", regles))
        # mentionnee dans la lettre sans le qualifiant : hors portee, donc pas d'alerte
        self.assertEqual(
            R.check(cv(certifications=["SecNumacademie (en cours)"]),
                    "Je prepare SecNumacademie.", regles), [])

    def test_portee_payload_couvre_les_justifications(self):
        regles = [R.Rule(kind="terme", target="albert school", scope=R.PAYLOAD,
                         reason="diplome faux")]
        payload = {"cv": cv(), "cover_letter": "",
                   "score_rationale": "J'ai evite de citer Albert School."}
        self.assertTrue(R.check(payload["cv"], "", regles, payload))
        # la meme regle en portee document ne voit pas la justification
        doc = [R.Rule(kind="terme", target="albert school", scope=R.DOCUMENT,
                      reason="diplome faux")]
        self.assertEqual(R.check(payload["cv"], "", doc, payload), [])


class DerivationDepuisLeProfil(unittest.TestCase):
    """Le multi-tenant se joue ici : rien de ce que produit `derive` ne nomme une
    personne, et un profil different produit mecaniquement d'autres regles."""

    def test_certifications_non_obtenues_bannies(self):
        profil = {"certifications": {"a_planifier_non_obtenues": ["Cambridge C1 Advanced"]}}
        regles = R.derive(profil)
        self.assertTrue(R.check(cv(certifications=["Cambridge C1 Advanced"]), "", regles))

    def test_certifications_en_cours_qualifiees(self):
        profil = {"certifications": {"en_cours": ["TryHackMe"]}}
        regles = R.derive(profil)
        self.assertTrue(R.check(cv(certifications=["TryHackMe"]), "", regles))
        self.assertEqual(R.check(cv(certifications=["TryHackMe (en cours)"]), "", regles), [])

    def test_garde_fous_explicites_repris(self):
        profil = {"garde_fous": [{"kind": "mot", "target": "innovorder",
                                  "reason": "engagement concurrent"}]}
        regles = R.derive(profil)
        self.assertTrue(R.check(cv(profile="Mission chez Innovorder."), "", regles))

    def test_prose_non_derivee(self):
        """`faux_a_ne_jamais_affirmer` contient des phrases descriptives, pas des
        termes recherchables. Les deriver donnerait l'illusion d'un controle."""
        profil = {"education": {"faux_a_ne_jamais_affirmer": [
            "double diplome Grenoble Ecole de Management"]}}
        self.assertEqual(R.derive(profil), [])

    def test_profil_vide_ne_produit_rien(self):
        self.assertEqual(R.derive({}), [])


if __name__ == "__main__":
    unittest.main()
