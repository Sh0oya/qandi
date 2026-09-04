"""Le quota mensuel : le plafond s'applique, et le compteur compte.

Deux colonnes existaient depuis 002_extension.sql et rien ne les lisait : le
plafond etait un reglage sans effet. Ces tests prouvent trois choses, chacune
sur la fausse base qui applique le RLS :

    - les trois portes refusent au plafond : les deux routes de mise en file
      (402, ET RIEN D'AUTRE — 409 fait boucler l'extension, 401/403 lui font
      dire « cle refusee ») et `generate()`, qui couvre la CLI et le worker ;
    - le compteur bouge quand un CV est PRODUIT — apres `_rattacher`, jamais
      sur un appel modele qui echoue — par la fonction SQL, une fois ;
    - la remise a zero se LIT sur `mois_compte` : un compteur du mois dernier
      vaut zero, une colonne absente aussi.

Le nombre affiche dans la phrase est le PLAFOND, jamais le compteur.
"""
import io
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import faux_supabase                                       # noqa: E402
from faux_supabase import FausseBase                       # noqa: E402
from test_web import Socle                                 # noqa: E402

from cvgen.app import quota                                # noqa: E402
from cvgen.core.cv.cible import Critere, Cible             # noqa: E402

RACINE = Path(__file__).resolve().parent.parent


def _mois_precedent() -> str:
    quand = datetime.now(timezone.utc)
    annee, mois = (quand.year - 1, 12) if quand.month == 1 else (quand.year, quand.month - 1)
    return f"{annee:04d}-{mois:02d}-01"


# ----------------------------------------------------------- les deux portes HTTP


class LesRoutesRefusentAuPlafond(Socle):
    PLAFOND = 30

    def setUp(self):
        super().setUp()
        # LE PLAFOND SE POSE, IL NE SE SUPPOSE PAS. `config` vient du .env du
        # poste (load_dotenv a l'import de settings) : un exploitant qui y met
        # QANDI_GENERATIONS_PAR_MOIS=50 verrait dix tests tomber sur une
        # fixture, pas sur le code. `Config` est un dataclass mutable, et
        # `cmd_run` le modifie deja de la meme facon.
        self._plafond = self.web.config.generations_par_mois
        self.web.config.generations_par_mois = self.PLAFOND
        self.addCleanup(setattr, self.web.config, "generations_par_mois", self._plafond)

    def _compteur(self, compte, faites, mois=None):
        return self._profil_fini(compte, generations_du_mois=faites,
                                 mois_compte=mois or quota.mois_courant())

    def _ecritures_hors_session(self, depuis: int) -> list:
        # `reprendre` lit et parfois touche la table des sessions sous la cle
        # de service : ce n'est pas ce qu'on compte. Tout le reste, si.
        return [r for r in self.base.requetes[depuis:]
                if r[0] in ("update", "upsert", "insert", "rpc") and r[1] != "session"]

    def test_1_au_plafond_generer_rend_402_et_ne_met_rien_en_file(self):
        travail = self._file_vierge()
        self._compteur(self.alice, 30)
        depuis = len(self.base.requetes)
        r = self.client.post("/api/generer", json={"texte": "o" * 240, "url": "https://x.test/1",
                                                   "titre": "Une offre de plus"})
        self.assertEqual(r.status_code, 402, r.text)
        detail = r.json()["detail"]
        self.assertIn("plafond", detail)
        self.assertIn("repart à zéro", detail)
        self.assertTrue(detail.startswith("30 CV"), "le nombre affiche est le plafond")
        self.assertEqual(travail.instantane(self.alice.utilisateur)["attente"], [])
        self.assertTrue(travail.jobs.empty())
        self.assertEqual(self._ecritures_hors_session(depuis), [],
                         "un refus n'ecrit rien et ne compte rien")

    def test_2_au_plafond_generer_offre_rend_402_aussi(self):
        travail = self._file_vierge()
        self._compteur(self.alice, 30)
        depuis = len(self.base.requetes)
        r = self.client.post("/api/generer-offre", json={"id": self.a_alice[0]["id"]})
        self.assertEqual(r.status_code, 402, r.text)
        self.assertIn("plafond", r.json()["detail"])
        self.assertEqual(travail.instantane(self.alice.utilisateur)["attente"], [])
        self.assertEqual(self._ecritures_hors_session(depuis), [])

    def test_3_par_cle_d_extension_c_est_402_pas_409(self):
        """409 veut dire « ouvre Qandi » pour l'extension : elle garderait la
        capture et la rejouerait toutes les trente secondes jusqu'a la fin du
        mois. 401/403 lui feraient dire que la cle n'est plus acceptee."""
        travail = self._file_vierge()
        self._compteur(self.alice, 30)
        cle = self.client.post("/api/extension/cle",
                               headers={"Sec-Fetch-Site": "same-origin"}).json()["cle"]
        nu = self.client.__class__(self.web.app)
        r = nu.post("/api/generer", headers={"X-Qandi-Cle": cle},
                    json={"texte": "o" * 240, "url": "https://x.test/ext", "titre": "Capture"})
        self.assertEqual(r.status_code, 402, r.text)
        self.assertIn("plafond", r.json()["detail"])
        self.assertEqual(travail.instantane(self.alice.utilisateur)["attente"], [])

    def test_4_a_vingt_neuf_ca_passe(self):
        travail = self._file_vierge()
        self._compteur(self.alice, 29)
        r = self.client.post("/api/generer", json={"texte": "o" * 240, "url": "https://x.test/1"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(travail.instantane(self.alice.utilisateur)["attente"]), 1)

    def test_5_le_compteur_du_mois_dernier_vaut_zero(self):
        """La remise a zero se LIT : `mois_compte` d'un autre mois, compteur 30,
        et la personne repart de zero sans qu'une ecriture ait eu lieu."""
        travail = self._file_vierge()
        self._compteur(self.alice, 30, mois=_mois_precedent())
        r = self.client.post("/api/generer", json={"texte": "o" * 240, "url": "https://x.test/1"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(travail.instantane(self.alice.utilisateur)["attente"]), 1)
        self.assertEqual(quota.etat(self.PLAFOND, {"generations_du_mois": 30,
                                                   "mois_compte": _mois_precedent()})["faites"], 0)

    def test_6_une_colonne_absente_vaut_zero(self):
        """002 non appliquee : PostgREST refuse la colonne, `profile.ligne()`
        relit sans elle, et personne n'est refuse pour un compteur qui n'existe
        pas. Le faux ne connait pas le schema : on lui fait dire l'erreur."""
        travail = self._file_vierge()
        vrai = faux_supabase.FausseRequete.select

        def select_sans_quota(requete, *colonnes, count=None):
            if any("generations_du_mois" in str(c) for c in colonnes):
                raise faux_supabase.APIError({
                    "code": "42703",
                    "message": "column profil.generations_du_mois does not exist",
                    "hint": None, "details": None})
            return vrai(requete, *colonnes, count=count)

        faux_supabase.FausseRequete.select = select_sans_quota
        self.addCleanup(lambda: setattr(faux_supabase.FausseRequete, "select", vrai))

        r = self.client.post("/api/generer", json={"texte": "o" * 240, "url": "https://x.test/1"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(travail.instantane(self.alice.utilisateur)["attente"]), 1)
        # La ligne relue garde le reste : le parcours n'est pas perdu avec le compteur.
        from cvgen.app import espace
        from cvgen.app import profile
        with espace.sous(self.alice.utilisateur, self.comptes.client(self.alice)):
            ligne = profile.ligne()
        self.assertEqual(ligne.get("etape_bienvenue"), "fini")
        self.assertNotIn("generations_du_mois", ligne)

    def test_6b_une_ligne_sans_compteur_vaut_zero(self):
        """Le profil cree par `assurer_profil` n'a pas la cle : `None` n'est
        pas zero en Python, il l'est ici."""
        travail = self._file_vierge()
        for ligne in self.base.tables["profil"]:
            ligne.pop("generations_du_mois", None)
            ligne.pop("mois_compte", None)
        r = self.client.post("/api/generer", json={"texte": "o" * 240, "url": "https://x.test/1"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(travail.instantane(self.alice.utilisateur)["attente"]), 1)

    def test_le_plafond_de_l_un_ne_refuse_pas_l_autre(self):
        travail = self._file_vierge()
        self._compteur(self.alice, 30)
        r = self.autre.post("/api/generer", json={"texte": "o" * 240, "url": "https://x.test/b"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(travail.instantane(self.bob.utilisateur)["attente"]), 1)

    def test_reglages_montre_le_mois_en_terre_seulement_au_plafond(self):
        self._compteur(self.alice, 24)
        page = self.client.get("/reglages").text
        self.assertIn("Ce mois", page)
        self.assertIn("CV rédigés sur 30", page)
        self.assertIn(">24<", page)
        self.assertIn("Il t’en reste 6", page)
        self.assertNotIn("bandeau--terre", page.split('id="t-mois"')[0][-400:])
        self.assertNotIn("bandeau--moutarde", page.split("Ce mois")[1][:600])

        self._compteur(self.alice, 30)
        page = self.client.get("/reglages").text
        entete = page.split('id="t-mois"')[0][-400:]
        self.assertIn("bandeau bandeau--terre", entete)
        self.assertNotIn("Il t’en reste", page)
        self.assertIn(f"repart à zéro le {quota.prochaine_remise()}", page)

    def test_reglages_dit_ce_qui_attend_en_file(self):
        travail = self._file_vierge()
        self._compteur(self.alice, 3)
        self.client.post("/api/generer", json={"texte": "o" * 240, "url": "https://x.test/1"})
        self.client.post("/api/generer", json={"texte": "o" * 240, "url": "https://x.test/2"})
        page = self.client.get("/reglages").text
        self.assertIn("2 en file, qui compteront", page)
        self.assertEqual(len(travail.instantane(self.alice.utilisateur)["attente"]), 2)
        # Bob n'a rien en file : la ligne n'apparait pas chez lui.
        self.assertNotIn("en file, qui compteront", self.autre.get("/reglages").text)

    def test_reglages_ne_compte_pas_un_depot_de_cv_en_file(self):
        """Un depot de CV passe par la meme file qu'une generation, et il ne
        compte pas : « 1 en file, qui compteront » sur un depot annoncerait un
        CV que personne ne redige. Ni en attente, ni pendant qu'il tourne."""
        travail = self._file_vierge()
        self._compteur(self.alice, 3)
        travail.deposer("x" * 300, "ancien-cv.pdf", self.alice.utilisateur)
        self.assertNotIn("en file, qui compteront", self.client.get("/reglages").text)

        self.client.post("/api/generer", json={"texte": "o" * 240, "url": "https://x.test/1"})
        page = self.client.get("/reglages").text
        self.assertIn("1 en file, qui compteront", page)
        self.assertNotIn("2 en file", page)
        instant = travail.instantane(self.alice.utilisateur)
        self.assertEqual((instant["en_file"], instant["generations_en_file"]), (2, 1))

        with travail.verrou:
            travail.actif = {"id": 99, "utilisateur": self.alice.utilisateur, "type": "depot",
                             "libelle": "ancien-cv.pdf", "etape": "lecture", "depuis": 0.0,
                             "tentative": 1}
            self.addCleanup(lambda: setattr(travail, "actif", None))
        self.assertIn("1 en file, qui compteront", self.client.get("/reglages").text)


# ------------------------------------------------------------- generate() compte


PRODUIT = Cible(
    role="Product Manager", horizon="trois ans",
    criteres=(Critere("impact_produit", 60, "decisions produit"),
              Critere("exposition_clients", 40, "contact utilisateurs")),
)

PROFIL = {
    "profile": {"nom": "Camille Durand", "contact": "camille@exemple.test",
                "localisation": "Paris", "positionnement": "Product"},
    "experience": {"acme": {"employeur": "Acme", "intitule": "PM",
                            "realisations": ["Lancement d'une offre"]}},
}

OFFRE = "Product Manager senior. " * 30

# Le strict minimum que `validate()` accepte : chaque cle requise, une
# experience avec une puce, un bareme note critere par critere, et aucun
# marqueur de langue ni de diplome en cours qui ferait refuser le contenu.
PAYLOAD = {
    "company": "Acme", "job_title": "Product Manager", "language": "fr",
    "angle": "produit", "angle_rationale": "le poste est produit",
    "score_rationale": "profil produit", "matched_keywords": ["produit"],
    "missing_requirements": [], "cover_letter": "Bonjour, je candidate.",
    "cv": {
        "headline": "Product Manager", "profile": "Chef de produit.",
        "skills": [{"name": "Produit", "items": ["Roadmap"]}],
        "experiences": [{"role": "PM", "employer": "Acme", "dates": "2020 - 2024",
                         "blocks": [{"bullets": [{"text": "Lancement d'une offre"}]}]}],
        "education": [{"title": "Diplome", "school": "Ecole", "dates": "2018"}],
        "languages": ["Français"],
    },
    "score_breakdown": {"competences_techniques": 30, "seniorite": 20,
                        "nature_du_role": 15, "formation": 8, "contraintes_pratiques": 8},
    "trajectory": {"impact_produit": 50, "exposition_clients": 30,
                   "rationale": "produit", "apports": [], "impasses": []},
}


class Sonde(RuntimeError):
    """Levee par la fausse `llm.call` quand on veut que la generation s'arrete la."""


class GenerateCompte(unittest.TestCase):
    MOI = "11111111-1111-4111-8111-111111111111"
    PLAFOND = 30

    def setUp(self):
        from cvgen.adapters import fonts, llm
        from cvgen.app import espace
        from cvgen.core.render import docx as render_docx
        from cvgen.core.render import pdf as render_pdf

        self._tmp = tempfile.TemporaryDirectory()
        self._vraies = espace.DONNEES
        espace.DONNEES = Path(self._tmp.name)
        self.addCleanup(lambda: setattr(espace, "DONNEES", self._vraies))
        self.addCleanup(self._tmp.cleanup)

        self.base = FausseBase()
        self.profil = self.base.poser("profil", {
            "utilisateur": self.MOI, "contenu": PROFIL, "corpus": "",
            "cible": PRODUIT.en_dict(), "garde_fous": []})
        self._ctx = espace.sous(self.MOI, self.base.client(self.MOI))
        self._ctx.__enter__()
        self.addCleanup(lambda: self._ctx.__exit__(None, None, None))
        espace.preparer()

        self.appels = 0
        self.rendre = None          # None : la sonde leve ; sinon ce qu'elle rend
        vrai = llm.call

        def sonde(engine, system, sources_block, user, schema, model,
                  api_key="", oauth_token="", on_usage=None):
            self.appels += 1
            if self.rendre is None:
                raise Sonde("sonde")
            return __import__("copy").deepcopy(self.rendre)

        llm.call = sonde
        self.addCleanup(lambda: setattr(llm, "call", vrai))

        # Le rendu n'est pas le sujet : un PDF et un DOCX de trois octets.
        for module, nom, remplacant in (
                (render_pdf, "render", lambda *a, **k: (b"%PDF-1.4", {"pages": 1, "trims": []})),
                (render_docx, "render", lambda *a, **k: b"docx"),
                (fonts, "resolve", lambda: {})):
            original = getattr(module, nom)
            setattr(module, nom, remplacant)
            self.addCleanup(lambda m=module, n=nom, o=original: setattr(m, n, o))

        self.journal: list[str] = []

    def _config(self, **surcharges):
        from cvgen.web.app import config

        # `engine="api"` : le repli cli->api de `_ask` ne s'applique pas. Le
        # plafond est pose, pas herite du .env du poste (voir le setUp des routes).
        return type(config)(**{**config.__dict__, "engine": "api", "mail_enabled": False,
                               "vault": "", "generations_par_mois": self.PLAFOND,
                               **surcharges})

    def _rpc(self):
        return [r for r in self.base.requetes if r[0] == "rpc"]

    def test_7_un_appel_modele_qui_echoue_ne_compte_pas(self):
        from cvgen.app.generate import generate

        with self.assertRaises(Sonde):
            generate(OFFRE, "https://exemple.test/pm", self._config(), self.journal.append)
        self.assertEqual(self.appels, 1)
        self.assertEqual(self._rpc(), [], "rien n'a ete produit, rien n'est compte")
        self.assertNotIn("generations_du_mois", self.profil)

    def test_8_un_cv_produit_compte_une_fois(self):
        from cvgen.app.generate import generate

        self.rendre = PAYLOAD
        issue = generate(OFFRE, "https://exemple.test/pm", self._config(), self.journal.append)

        self.assertEqual(self._rpc(), [("rpc", "compter_generation", self.MOI)],
                         "une generation, un appel, sous le locataire courant")
        self.assertEqual(self.profil["generations_du_mois"], 1)
        self.assertEqual(self.profil["mois_compte"], quota.mois_courant())
        # Et le CV est bien la : le compte suit la production, il ne la precede pas.
        self.assertTrue(Path(issue["pdf"]).exists())
        self.assertEqual(len(self.base.tables["candidature"]), 1)
        self.assertTrue(any(k.startswith(f"documents/{self.MOI}/") for k in self.base.objets))
        rpc_avant_rattachement = [r for r in self.base.requetes
                                  if r[0] == "rpc" or (r[0] == "insert" and r[1] == "candidature")]
        self.assertEqual([r[0] for r in rpc_avant_rattachement], ["insert", "rpc"],
                         "le compte vient APRES la candidature")

        # Un second CV : +1, pas une remise a 1.
        generate(OFFRE, "https://exemple.test/pm-2", self._config(), self.journal.append)
        self.assertEqual(self.profil["generations_du_mois"], 2)

    def test_8b_un_compteur_du_mois_dernier_repart_a_un(self):
        from cvgen.app.generate import generate

        self.profil.update({"generations_du_mois": 17, "mois_compte": _mois_precedent()})
        self.rendre = PAYLOAD
        generate(OFFRE, "", self._config(), self.journal.append)
        self.assertEqual(self.profil["generations_du_mois"], 1)
        self.assertEqual(self.profil["mois_compte"], quota.mois_courant())

    def test_8c_le_compte_touche_la_ligne_du_locataire_courant_et_aucune_autre(self):
        """`compter_generation()` est `security invoker` : la ligne touchee est
        celle d'auth.uid(), et le faux doit le montrer — un double qui
        incrementerait la premiere ligne venue laisserait passer un compte
        porte au mauvais locataire."""
        from cvgen.app import espace

        AUTRE = "33333333-3333-4333-8333-333333333333"
        autre = self.base.poser("profil", {"utilisateur": AUTRE, "contenu": {}, "corpus": ""})

        self.assertEqual(quota.compter(self.journal.append), 1)
        self.assertEqual(self.profil["generations_du_mois"], 1)
        self.assertNotIn("generations_du_mois", autre, "la ligne de l'autre n'a pas bouge")

        with espace.sous(AUTRE, self.base.client(AUTRE)):
            self.assertEqual(quota.compter(self.journal.append), 1)
        self.assertEqual(autre["generations_du_mois"], 1)
        self.assertEqual(self.profil["generations_du_mois"], 1, "et pas 2")
        self.assertEqual(self._rpc(), [("rpc", "compter_generation", self.MOI),
                                       ("rpc", "compter_generation", AUTRE)])
        self.assertEqual(self.journal, [])

    def test_9_au_plafond_generate_leve_avant_tout_appel_modele(self):
        """La garde de generate() couvre la CLI, qui ne passe par aucune
        route, et le travail mis en file a 29/30 quand un autre a pris la
        derniere place entre-temps. Pas un centime avant le refus."""
        from cvgen.app.generate import generate

        self.profil.update({"generations_du_mois": 30, "mois_compte": quota.mois_courant()})
        self.rendre = PAYLOAD
        with self.assertRaises(quota.PlafondAtteint) as pris:
            generate(OFFRE, "", self._config(), self.journal.append)
        self.assertEqual(self.appels, 0, "la sonde n'a jamais ete appelee")
        self.assertEqual(self._rpc(), [])
        phrase = str(pris.exception)
        self.assertTrue(phrase.startswith("30 CV rédigés ce mois-ci"), phrase)
        self.assertIn("c’est le plafond de ton abonnement", phrase)
        self.assertIn(f"repart à zéro le {quota.prochaine_remise()}", phrase)
        # La premiere ligne EST la phrase : c'est elle que l'accueil affiche.
        self.assertEqual(phrase.splitlines()[0], phrase)

    def test_9b_le_nombre_affiche_est_le_plafond_pas_le_compteur(self):
        from cvgen.app.generate import generate

        self.profil.update({"generations_du_mois": 42, "mois_compte": quota.mois_courant()})
        with self.assertRaises(quota.PlafondAtteint) as pris:
            generate(OFFRE, "", self._config(generations_par_mois=30), self.journal.append)
        self.assertTrue(str(pris.exception).startswith("30 CV"))
        self.assertNotIn("42", str(pris.exception))

    def test_9c_la_ligne_de_profil_n_est_lue_qu_une_fois_avant_le_refus(self):
        """Le quota et le profil vivent sur la meme ligne : la lire pour l'un
        puis la relire pour l'autre coutait un select par CV — et le second
        porte le corpus. Au plafond : exactement une lecture, puis le refus."""
        from cvgen.app.generate import generate

        self.profil.update({"generations_du_mois": 30, "mois_compte": quota.mois_courant()})
        depuis = len(self.base.requetes)
        with self.assertRaises(quota.PlafondAtteint):
            generate(OFFRE, "", self._config(), self.journal.append)
        lectures = [r for r in self.base.requetes[depuis:] if r[:2] == ("select", "profil")]
        self.assertEqual(lectures, [("select", "profil", self.MOI)])

    def test_10_sans_005_la_generation_reussit_et_le_journal_le_dit(self):
        """Une fonction absente n'est pas un CV perdu : le PDF est ecrit et la
        candidature existe quand on compte. Un compteur en retard vaut mieux
        qu'une generation notee « echec » apres avoir paye."""
        from cvgen.app.generate import generate

        self.base.fonctions.discard("compter_generation")
        self.rendre = PAYLOAD
        issue = generate(OFFRE, "", self._config(), self.journal.append)
        self.assertTrue(Path(issue["pdf"]).exists())
        self.assertEqual(len(self._rpc()), 1, "l'appel a eu lieu, c'est la base qui l'a refuse")
        self.assertNotIn("generations_du_mois", self.profil)
        self.assertEqual([l for l in self.journal if "005_quota.sql" in l],
                         ["quota non compte : applique supabase/005_quota.sql"])

    def test_10b_un_profil_sans_ligne_se_dit_sans_lever(self):
        """auth.uid() sans ligne : l'UPDATE ne touche rien, la fonction rend
        NULL, `data` vaut None. On journalise, on ne casse pas."""
        self.base.tables["profil"].clear()
        self.assertIsNone(quota.compter(self.journal.append))
        self.assertEqual(len(self.journal), 1)
        self.assertIn("aucune ligne de profil", self.journal[0])

    def test_10c_une_autre_erreur_se_journalise_et_on_continue(self):
        from cvgen.app import espace

        class Muette:
            def rpc(self, nom, params=None):
                raise ConnectionError("le reseau a lache\ndeuxieme ligne")

        with espace.sous(self.MOI, Muette()):
            self.assertIsNone(quota.compter(self.journal.append))
        self.assertEqual(self.journal, ["quota non compte : le reseau a lache"])

    def test_10e_un_grant_manquant_n_est_pas_une_migration_absente(self):
        """« permission denied for function compter_generation » nomme la
        fonction, et 005 est pourtant appliquee : c'est le grant qui manque.
        Dire « applique 005 » enverrait l'exploitant chercher au mauvais
        endroit. Le faux ne rend que PGRST202 : on fait dire l'erreur."""
        from cvgen.app import espace

        class SansGrant:
            def rpc(self, nom, params=None):
                raise faux_supabase.APIError({
                    "code": "42501",
                    "message": "permission denied for function compter_generation",
                    "hint": None, "details": None})

        with espace.sous(self.MOI, SansGrant()):
            self.assertIsNone(quota.compter(self.journal.append))
        self.assertEqual(self.journal, [
            "quota non compte : permission denied for function compter_generation"])


class CompterExigeUnLocataire(unittest.TestCase):
    def test_10d_hors_contexte_compter_leve_au_lieu_de_journaliser(self):
        """`compter` tolere la base, pas le code : appele sans locataire, il
        leve `HorsLocataire` comme tout ce qui touche la base hors contexte.
        Une ligne de journal a la place masquerait un defaut d'isolement."""
        from cvgen.app import espace

        journal: list[str] = []
        self.assertFalse(espace.pose())
        with self.assertRaises(espace.HorsLocataire):
            quota.compter(journal.append)
        self.assertEqual(journal, [])


# ------------------------------------------------------------- la date et le .env


class LaRemiseAZero(unittest.TestCase):
    def test_11_novembre_puis_decembre(self):
        novembre = datetime(2026, 11, 14, 10, 0, tzinfo=timezone.utc)
        decembre = datetime(2026, 12, 31, 23, 59, tzinfo=timezone.utc)
        self.assertEqual(quota.prochaine_remise(novembre), "1er décembre")
        self.assertEqual(quota.prochaine_remise(decembre), "1er janvier 2027")
        self.assertEqual(quota.prochaine_remise(datetime(2026, 9, 4, tzinfo=timezone.utc)),
                         "1er octobre")

    def test_le_mois_courant_est_en_utc(self):
        # 23:30 a Paris le 30 septembre, c'est encore le 30 en UTC : le mois
        # compte est celui du serveur, pas celui de la personne.
        quand = datetime(2026, 9, 30, 23, 30, tzinfo=timezone.utc)
        self.assertEqual(quota.mois_courant(quand), "2026-09-01")
        self.assertEqual(quota.mois_courant(datetime(2026, 10, 1, 0, 1, tzinfo=timezone.utc)),
                         "2026-10-01")

    def test_la_phrase_porte_le_plafond_et_la_date(self):
        exc = quota.PlafondAtteint(12, remise="1er mars")
        self.assertEqual(str(exc), "12 CV rédigés ce mois-ci : c’est le plafond de ton "
                                   "abonnement. Le compteur repart à zéro le 1er mars.")

    def test_etat_lit_la_ligne(self):
        mois = quota.mois_courant()
        self.assertEqual(quota.etat(30, {"generations_du_mois": 24, "mois_compte": mois}),
                         {"faites": 24, "plafond": 30, "reste": 6, "atteint": False,
                          "remise": quota.prochaine_remise()})
        self.assertTrue(quota.etat(30, {"generations_du_mois": 31, "mois_compte": mois})["atteint"])
        self.assertEqual(quota.etat(30, {"generations_du_mois": 31, "mois_compte": mois})["reste"], 0)
        self.assertEqual(quota.etat(30, {})["faites"], 0)
        self.assertEqual(quota.etat(30, {"generations_du_mois": None, "mois_compte": mois})["faites"], 0)


class LeReglage(unittest.TestCase):
    def test_12_le_modele_de_configuration_porte_le_plafond(self):
        """Un reglage, pas un secret : il a une valeur dans .env.example, et
        `ModeleDeConfiguration` (test_architecture) l'autorise nommement."""
        from test_architecture import ModeleDeConfiguration

        lignes = (RACINE / ".env.example").read_text(encoding="utf-8").splitlines()
        self.assertIn("QANDI_GENERATIONS_PAR_MOIS=30", [l.strip() for l in lignes])
        self.assertIn("QANDI_GENERATIONS_PAR_MOIS", ModeleDeConfiguration.AUTORISEES)

    def test_12b_la_config_lit_la_variable_et_retombe_sur_trente(self):
        import os

        from cvgen.settings import load_config

        avant = os.environ.pop("QANDI_GENERATIONS_PAR_MOIS", None)
        self.addCleanup(lambda: os.environ.update(
            {"QANDI_GENERATIONS_PAR_MOIS": avant}) if avant is not None else None)
        self.assertEqual(load_config().generations_par_mois, 30)
        os.environ["QANDI_GENERATIONS_PAR_MOIS"] = "12"
        self.assertEqual(load_config().generations_par_mois, 12)
        os.environ["QANDI_GENERATIONS_PAR_MOIS"] = "douze"
        self.assertEqual(load_config().generations_par_mois, 30, "illisible : le defaut")
        os.environ.pop("QANDI_GENERATIONS_PAR_MOIS", None)

    def test_12c_doctor_affiche_le_plafond_et_signale_un_zero(self):
        """`doctor` n'est pas un test de source : on le fait tourner, avec le
        compte et la base remplaces, et on lit ce qu'il imprime."""
        from contextlib import contextmanager

        from cvgen import __main__ as cli
        from cvgen.app import espace

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        vraies = espace.DONNEES
        espace.DONNEES = Path(tmp.name)
        self.addCleanup(lambda: setattr(espace, "DONNEES", vraies))

        base = FausseBase()
        moi = "22222222-2222-4222-8222-222222222222"
        base.poser("profil", {"utilisateur": moi, "contenu": {}, "corpus": ""})

        @contextmanager
        def dans_le_compte(_args):
            with espace.sous(moi, base.client(moi)):
                espace.preparer()
                yield SimpleNamespace(utilisateur=moi)

        vrai_compte, vraie_config = cli._dans_le_compte, cli.load_config
        cli._dans_le_compte = dans_le_compte
        self.addCleanup(lambda: setattr(cli, "_dans_le_compte", vrai_compte))
        self.addCleanup(lambda: setattr(cli, "load_config", vraie_config))

        for plafond, attendu in ((30, "[ok ] plafond mensuel : 30 CV par mois"),
                                 (0, "[KO ] plafond mensuel : 0 CV par mois")):
            with self.subTest(plafond=plafond):
                cli.load_config = lambda p=plafond: type(vraie_config())(**{
                    **vraie_config().__dict__, "engine": "api", "api_key": "x",
                    "supabase_cle_service": "", "generations_par_mois": p})
                sortie = io.StringIO()
                with redirect_stdout(sortie):
                    cli.cmd_doctor(SimpleNamespace(compte="", verbose=False))
                self.assertIn(attendu, sortie.getvalue())


if __name__ == "__main__":
    unittest.main()
