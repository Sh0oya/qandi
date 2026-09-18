"""Le parcours d'accueil, tel qu'une personne le vit : ce qui s'affiche, et quand.

CE QUE CES TESTS PROUVENT, ET POURQUOI ILS EXISTENT. Un parcours fait a la main
sur la vraie instance a montre deux bugs que la suite ne voyait pas : la lecture
finie rechargeait sur un volet CV vide, et le volet Discussion n'affichait
jamais une question — parce que tous les volets sont dans le HTML et qu'un
`assertIn("lu__cite", page)` etait vert quelle que soit l'etape ouverte. Ici,
chaque test regarde l'ETAPE rendue (`data-etape`) et le CONTENU du volet, pas
la presence d'une classe quelque part dans la page.

Meme socle que test_web : une fausse Supabase qui applique le RLS, deux comptes
qui ont fini leur parcours, et un troisieme, `neuf`, qui n'a rien fait.
"""
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_web import Socle                                 # noqa: E402

RACINE = Path(__file__).resolve().parent.parent
STATIC = RACINE / "cvgen" / "web" / "static"

# Une proposition de depot comme `depot.analyser` en rend : chaque element porte
# sa citation, et `a_confirmer` est la question que le document laisse ouverte.
PROPOSE = {
    "identite": {"nom": "Camille Durand", "titre": "Data analyst"},
    "experiences": [{
        "employeur": "Nexalis", "intitule": "Data analyst",
        "debut": "2023", "fin": "2025", "lieu": "Nantes",
        "realisations": ["Réduction du temps d’intégration de 6 semaines à 10 jours"],
        "technologies": ["Python", "dbt"],
        "citation": "Data analyst chez Nexalis, 2023-2025",
    }],
    "projets": [],
    "formation": [{"diplome": "Master MIAGE", "etablissement": "Université de Nantes",
                   "annee": "2023", "citation": "Master MIAGE, Université de Nantes"}],
    "langues": [{"langue": "Anglais", "niveau": "C1", "citation": "Anglais C1"}],
    "certifications": [{"nom": "dbt Fundamentals", "organisme": "dbt Labs",
                        "citation": "dbt Fundamentals (dbt Labs)"}],
    "technologies": {"citees": ["Python", "dbt", "Airflow"]},
    "chiffres": [{"chiffre": "10 jours", "contexte": "temps d’intégration",
                  "citation": "de 6 semaines à 10 jours"}],
    "a_confirmer": ["Sur quelle période exactement as-tu travaillé chez Nexalis ?"],
    "illisible": ["Le tableau de la page 2 n’a pas pu être lu."],
    "non_etaye": [],
}


def _etape(page: str) -> str:
    """L'etape que la page ouvre : celle de `#parcours`, pas celle d'un volet."""
    trouve = re.search(r'id="parcours"\s+data-etape="([a-z]+)"', page)
    return trouve.group(1) if trouve else ""


class Parcours(Socle):
    """Un troisieme compte, tout neuf, et les outils pour le mettre a une etape."""

    def setUp(self):
        super().setUp()
        self.neuf = self.comptes.inscrire("neuf@exemple.test", "motdepasse-neuf")
        self.vierge = self.client.__class__(self.web.app)
        self.vierge.cookies.set(self.web.COOKIE, self.neuf.id)

    # ------------------------------------------------------------ outils

    def _dans(self, compte=None):
        compte = compte or self.neuf
        return self.espace.sous(compte.utilisateur, self.comptes.client(compte))

    def _ligne(self, compte=None):
        compte = compte or self.neuf
        return [p for p in self.base.tables["profil"]
                if p["utilisateur"] == compte.utilisateur][0]

    def _poser_depot(self, propose=PROPOSE, nom="cv-camille.txt", compte=None):
        """Une lecture finie, rangee la ou le worker la range : sur le disque
        du locataire, jamais dans le profil."""
        from cvgen.app import depot

        with self._dans(compte):
            self.espace.preparer()
            return depot.enregistrer(dict(propose), nom)

    def _a_l_etape(self, etape, compte=None):
        from cvgen.app import bienvenue

        with self._dans(compte):
            bienvenue.avancer(etape)

    def _identite(self):
        r = self.vierge.post("/api/bienvenue/identite", json={
            "nom": "Camille Durand", "titre": "Alternance data & IA",
            "localisation": "Nantes"})
        self.assertEqual(r.status_code, 200, r.text)

    def _question(self, texte="Sur quelle période as-tu travaillé chez Nexalis ?",
                  compte=None, genre="profil"):
        from cvgen.app import espace

        with self._dans(compte):
            ligne = espace.base().table("question").insert({
                "utilisateur": (compte or self.neuf).utilisateur, "genre": genre,
                "texte": texte, "sujet": "depot"}).execute().data[0]
        return ligne["id"]


# =========================================================== A1 : les bugs


class LectureFinie(Parcours):
    """A1.1 — la lecture finie ouvre la relecture, pas un volet CV vide."""

    def test_une_lecture_prete_ouvre_la_relecture(self):
        """`bienvenue.js` recharge la page quand la file est vide ; le serveur
        rendait alors « cv » tel quel, et la personne voyait un champ de fichier
        vide apres avoir attendu une minute. La promotion vit cote serveur pour
        couvrir aussi « j'ai ferme l'onglet et je reviens »."""
        self._identite()
        self._poser_depot()

        page = self.vierge.get("/bienvenue").text
        self.assertEqual(_etape(page), "relecture")
        # Et elle est ecrite : la prochaine lecture de l'etat la trouve.
        self.assertEqual(self._ligne()["etape_bienvenue"], "relecture")

    def test_sans_lecture_le_volet_cv_reste_ouvert(self):
        self._identite()
        self.assertEqual(_etape(self.vierge.get("/bienvenue").text), "cv")

    def test_une_lecture_deja_acceptee_ne_ramene_pas_a_la_relecture(self):
        """Apres « C'est juste », revenir deposer un autre CV ne doit pas etre
        impossible : le depot accepte ne compte plus comme « a relire »."""
        self._identite()
        self._poser_depot()
        self.assertEqual(self.vierge.post("/api/bienvenue/accepter").status_code, 200)
        self._a_l_etape("cv")
        self.assertEqual(_etape(self.vierge.get("/bienvenue").text), "cv")


class VoletDiscussion(Parcours):
    """A1.2 — les questions s'affichent dans le volet, avec un champ."""

    def test_une_question_ouverte_s_affiche_dans_le_volet(self):
        """`_questions.html` boucle sur `groupes` ; la route passait `questions`.
        Zero `.demande` a l'ecran, et le script appelait le modele tout seul."""
        ident = self._question()
        self._a_l_etape("discussion")

        page = self.vierge.get("/bienvenue").text
        self.assertEqual(_etape(page), "discussion")
        self.assertIn(f'data-question="{ident}"', page)
        self.assertIn("Sur quelle période as-tu travaillé chez Nexalis ?", page)
        self.assertIn('data-agir="repondre"', page)
        # Compact : dans le parcours, pas d'intertitre de genre — la place est comptee.
        self.assertNotIn('class="questions__titre"', page)

    def test_le_parcours_ne_montre_que_les_questions_sur_le_parcours(self):
        """Les questions nees d'une offre ont leur place sur Profil, pas dans
        l'accueil d'un compte qui n'a encore vu aucune offre."""
        self._question("Quel volume de dossiers traitais-tu ?", genre="offre")
        self._a_l_etape("discussion")
        self.assertNotIn("Quel volume de dossiers", self.vierge.get("/bienvenue").text)

    def test_les_questions_d_un_autre_ne_s_affichent_pas_dans_le_parcours(self):
        self._question("Question très privée de Bob.", compte=self.bob)
        self._a_l_etape("discussion")
        self.assertNotIn("Question très privée de Bob.", self.vierge.get("/bienvenue").text)


class EchecDeLecture(Parcours):
    """A1.3 — un echec de lecture se voit tout de suite, pas douze minutes apres."""

    def _noter(self, entree, compte=None):
        compte = compte or self.neuf
        self.travail._noter(dict(entree), compte.utilisateur)

    def setUp(self):
        super().setUp()
        self.travail = self._file_vierge()

    def test_un_echec_note_est_rendu_par_la_route(self):
        self._noter({"id": 7, "ok": False, "type": "depot",
                     "erreur": "ce document ne fait que 40 caractères lisibles",
                     "libelle": "scan.pdf"})
        rendu = self.vierge.get("/api/bienvenue/lecture").json()
        self.assertEqual(rendu["echecs"], [
            {"fichier": "scan.pdf",
             "motif": "ce document ne fait que 40 caractères lisibles"}])
        self.assertIn("occupee", rendu)
        self.assertFalse(rendu["occupee"])

    def _echecs(self):
        return [e["fichier"] for e in self.vierge.get("/api/bienvenue/lecture").json()["echecs"]]

    def test_un_echec_corrige_et_redepose_ne_compte_plus(self):
        """La personne a corrige et redepose : l'ancien echec n'a plus rien a
        dire. Un nouveau depot est un nouveau lot, et seul le lot en cours
        compte — meme quand le nouveau lot a lui aussi un echec."""
        self._noter({"id": 1, "lot": 1, "ok": False, "type": "depot", "erreur": "vieux",
                     "libelle": "ancien.pdf"})
        self._noter({"id": 2, "lot": 2, "ok": True, "type": "depot", "resume": "CV lu"})
        self.assertEqual(self._echecs(), [])
        self._noter({"id": 3, "lot": 3, "ok": False, "type": "depot", "erreur": "récent",
                     "libelle": "nouveau.pdf"})
        self.assertEqual(self._echecs(), ["nouveau.pdf"])

    def test_un_echec_anterieur_ne_se_montre_pas_pendant_la_lecture_du_bon_fichier(self):
        """LE DEFAUT QUE LE SONDAGE REPRODUISAIT : un scan echoue, la personne
        redepose un bon fichier, et pendant sa lecture l'ecran redisait que le
        scan n'avait pas pu etre lu — rien n'avait encore reussi. Elle
        redeposait, et le CV etait lu et paye deux fois."""
        self.travail.compteur = 10
        self._noter({"id": 3, "lot": 3, "ok": False, "type": "depot",
                     "erreur": "ce document ne fait que 29 caractères lisibles",
                     "libelle": "trop-court.txt"})
        self.assertEqual(self._echecs(), ["trop-court.txt"])
        self.travail.ajouter({"type": "depot", "texte": "x" * 400, "titre": "cv.pdf",
                              "url": "", "utilisateur": self.neuf.utilisateur})
        rendu = self.vierge.get("/api/bienvenue/lecture").json()
        self.assertTrue(rendu["en_cours"])
        self.assertEqual(rendu["echecs"], [])

    def test_l_echec_d_un_lot_reste_quand_l_autre_fichier_du_lot_est_lu(self):
        """Un lot de deux : le scan echoue, le DOCX est lu. Sans ca, la relecture
        s'ouvrait sur le seul CV lu et rien ne disait que l'autre etait perdu."""
        self._noter({"id": 20, "lot": 20, "ok": False, "type": "depot",
                     "erreur": "scan sans texte", "libelle": "scan.pdf"})
        self._noter({"id": 21, "lot": 20, "ok": True, "type": "depot", "resume": "CV lu"})
        self.assertEqual(self._echecs(), ["scan.pdf"])

    def test_le_gabarit_redit_l_echec_du_lot_a_la_relecture(self):
        """Au retour apres un onglet ferme, ou apres le rechargement qui ouvre
        la relecture, le sondage ne tourne plus : c'est la page qui le dit."""
        self._identite()
        self._poser_depot()
        self._noter({"id": 20, "lot": 20, "ok": False, "type": "depot",
                     "erreur": "scan sans texte", "libelle": "scan.pdf"})
        self._noter({"id": 21, "lot": 20, "ok": True, "type": "depot", "resume": "CV lu"})
        page = self.vierge.get("/bienvenue").text
        self.assertEqual(_etape(page), "relecture")
        self.assertRegex(page, r'id="echecs-lecture"[\s\S]{0,200}scan\.pdf[\s\S]{0,40}scan sans texte')
        # Plus loin dans le parcours, ce qui a ete lu est range : l'echec
        # n'est plus une action.
        self._a_l_etape("discussion")
        self.assertNotIn('id="echecs-lecture"', self.vierge.get("/bienvenue").text)

    def test_un_lot_de_deux_porte_un_seul_numero_de_lot(self):
        """`deposer_lot` : le premier numero du lot marque tous les fichiers."""
        self.travail.compteur = 40
        ok, message = self.travail.deposer_lot([("x" * 400, "a.pdf"), ("y" * 400, "b.pdf")],
                                               self.neuf.utilisateur)
        self.assertTrue(ok, message)
        lots = [a["lot"] for a in self.travail.instantane(self.neuf.utilisateur)["attente"]]
        self.assertEqual(lots, [41, 41])

    def test_un_echec_de_generation_n_est_pas_un_echec_de_lecture(self):
        self._noter({"id": 4, "ok": False, "erreur": "profil introuvable",
                     "libelle": "Notion — FDE"})
        self.assertEqual(self.vierge.get("/api/bienvenue/lecture").json()["echecs"], [])

    def test_l_echec_d_un_autre_ne_traverse_pas(self):
        self._noter({"id": 5, "ok": False, "type": "depot", "erreur": "x",
                     "libelle": "cv-de-bob.pdf"}, compte=self.bob)
        self.assertEqual(self.vierge.get("/api/bienvenue/lecture").json()["echecs"], [])

    def test_le_script_ne_rend_la_main_que_quand_la_file_est_vide(self):
        """Pas de suite JavaScript pour le site : on verifie que le script lit
        `echecs`, coupe l'intervalle SEULEMENT quand plus rien ne tourne, et
        que la branche « d'autres CV du lot sont encore lus » ne rend ni les
        boutons ni la main — « Lire mon CV » relirait ce qui est en cours.
        Test de texte, verifie par mutation (voir mutations_bienvenue.py)."""
        source = (STATIC / "bienvenue.js").read_text(encoding="utf-8")
        self.assertRegex(source,
                         r"if \(echecs\.length && !d\.en_cours\) \{\s*\n\s*clearInterval\(sondage\);")
        encore_lus = re.search(r"if \(echecs\.length\) \{([\s\S]*?)\n\s*\}\n", source).group(1)
        self.assertIn("dire(", encore_lus)
        self.assertNotIn("boutonsDuDepot", encore_lus)
        self.assertNotIn("clearInterval", encore_lus)


class ScriptsDuParcours(Parcours):
    """A1.4 — regression : `avis()` vit dans atelier.js, que la page ne chargeait
    pas. « J'ai fini » avec des reponses rangees plantait, et la restitution
    depuis sessionStorage tuait la page au rechargement."""

    def test_atelier_est_charge_avant_discussion(self):
        page = self.vierge.get("/bienvenue").text
        atelier = page.find('src="/static/atelier.js"')
        discussion = page.find('src="/static/discussion.js"')
        self.assertGreater(atelier, -1, "atelier.js n'est pas charge")
        self.assertGreater(discussion, -1)
        self.assertLess(atelier, discussion, "atelier.js doit preceder discussion.js")

    def test_la_restitution_ne_tue_pas_la_page(self):
        """Un compte rendu memorise qui ne se relit pas s'oublie, il ne laisse
        pas une page blanche sous la barre."""
        source = (STATIC / "discussion.js").read_text(encoding="utf-8")
        self.assertRegex(source,
                         r"try\s*\{\s*this\.montrerLeVersement\(garde,\s*true\);?\s*\}"
                         r"\s*catch\s*\([a-z]+\)\s*\{\s*oublier\(\);?\s*\}")

    def test_le_parcours_n_a_qu_un_seul_gestionnaire_de_theme(self):
        """atelier.js gere `#theme` ; un second script en ligne ferait basculer
        le theme deux fois par clic, donc jamais."""
        page = self.vierge.get("/bienvenue").text
        self.assertIn('id="theme"', page)
        self.assertNotIn('localStorage.setItem("qandi-theme"', page.split("</head>")[1])


class RetourPendantLaLecture(Parcours):
    """A1.5 — fermer l'onglet pendant la lecture et revenir."""

    def setUp(self):
        super().setUp()
        self.travail = self._file_vierge()

    def test_une_lecture_en_cours_se_voit_au_retour(self):
        """Sans ce signe, le volet CV est vide, rien ne dit qu'une lecture
        tourne, et la personne redepose : lu et paye deux fois."""
        self._identite()
        self.travail.ajouter({"type": "depot", "texte": "x" * 400, "titre": "cv.pdf",
                              "url": "", "utilisateur": self.neuf.utilisateur})
        page = self.vierge.get("/bienvenue").text
        self.assertEqual(_etape(page), "cv")
        self.assertRegex(page, r'id="zone-depot"[^>]*data-lecture="oui"')

    def test_une_lecture_active_compte_aussi(self):
        """`en_file` inclut ce qui TOURNE, pas seulement ce qui attend : le
        seul CV du lot est en cours de lecture et rien n'attend derriere."""
        import time

        self._identite()
        with self.travail.verrou:
            self.travail.actif = {"type": "depot", "libelle": "cv.pdf", "etape": "lecture",
                                  "utilisateur": self.neuf.utilisateur,
                                  "depuis": time.time()}
        self.assertRegex(self.vierge.get("/bienvenue").text,
                         r'id="zone-depot"[^>]*data-lecture="oui"')

    def test_sans_lecture_en_cours_la_zone_le_dit(self):
        self._identite()
        self.assertRegex(self.vierge.get("/bienvenue").text,
                         r'id="zone-depot"[^>]*data-lecture="non"')

    def test_le_script_reprend_le_sondage_au_retour(self):
        """Le gabarit dit qu'une lecture tourne ; le script doit la suivre, pas
        attendre un clic sur « Lire mon CV » qui relirait le meme fichier."""
        source = (STATIC / "bienvenue.js").read_text(encoding="utf-8")
        self.assertRegex(source,
                         r'dataset\.lecture === "oui"\)\s*\{[\s\S]{0,400}?suivreLaLecture\(\);')

    def test_la_lecture_d_un_autre_n_est_pas_la_mienne(self):
        self._identite()
        self.travail.ajouter({"type": "depot", "texte": "x" * 400, "titre": "bob.pdf",
                              "url": "", "utilisateur": self.bob.utilisateur})
        self.assertRegex(self.vierge.get("/bienvenue").text,
                         r'id="zone-depot"[^>]*data-lecture="non"')


# ========================================================== A3 : les volets


class RetourAuVoletCv(Parcours):
    """« Deposer un autre CV » depuis la relecture : l'etape demandee est celle
    qu'on rend, ecrite une fois. La route ecrivait « cv », puis `etat()`
    re-promouvait « relecture » dans la meme requete — deux ecritures, et une
    reponse qui contredisait l'ecran."""

    def test_revenir_au_volet_cv_n_ecrit_qu_une_fois_et_dit_vrai(self):
        from cvgen.app import profile

        self._identite()
        self._poser_depot()
        self.assertEqual(_etape(self.vierge.get("/bienvenue").text), "relecture")

        ecritures = []
        vrai = profile.enregistrer

        def compter(champs):
            ecritures.append(dict(champs))
            return vrai(champs)

        profile.enregistrer = compter
        try:
            r = self.vierge.post("/api/bienvenue/etape", json={"etape": "cv"})
        finally:
            profile.enregistrer = vrai
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["etape"], "cv")
        self.assertEqual(self._ligne()["etape_bienvenue"], "cv")
        self.assertEqual([e.get("etape_bienvenue") for e in ecritures], ["cv"])
        # Au prochain chargement, la lecture qui attend ramene a la relecture :
        # c'est la promotion du retour apres un onglet ferme, et elle est voulue.
        self.assertEqual(_etape(self.vierge.get("/bienvenue").text), "relecture")


class Relecture(Parcours):
    """A3.11 — « rien n'entre sans que tu l'aies vu » : la relecture montre tout."""

    def test_la_relecture_montre_ce_qui_entre(self):
        self._identite()
        self._poser_depot()
        page = self.vierge.get("/bienvenue").text
        self.assertEqual(_etape(page), "relecture")
        for attendu in (
            "Réduction du temps d’intégration de 6 semaines à 10 jours",   # realisation
            "Master MIAGE", "Université de Nantes",                          # formation
            "Anglais", "C1",                                                 # langue
            "dbt Fundamentals",                                              # certification
            "10 jours", "temps d’intégration",                               # chiffre
            "Airflow",                                                       # technologie
            "Ce que le modèle n’a pas su lire",                              # illisible
            "Le tableau de la page 2 n’a pas pu être lu.",
        ):
            with self.subTest(attendu=attendu):
                self.assertIn(attendu, page)

    def test_sans_lecture_la_relecture_ne_promet_rien(self):
        """A3.15 — sur la relecture sans lecture : « Déposer un CV » et un bouton
        de confirmation desactive, avec son aide."""
        self._identite()
        self._a_l_etape("relecture")
        page = self.vierge.get("/bienvenue").text
        volet = page.split('data-volet="relecture"')[1].split('data-volet="discussion"')[0]
        self.assertIn("Déposer un CV", volet)
        self.assertRegex(volet, r'data-agir="accepter"[^>]*disabled')
        self.assertIn("rien à confirmer pour l’instant", volet)


class Cible(Parcours):
    """A3.4 et A3.13 — la cible n'est jamais celle de quelqu'un d'autre."""

    def test_le_defaut_est_un_placeholder_pas_une_valeur(self):
        """Un inconnu lisait que Qandi lui proposait « Forward Deployed
        Engineer » a deux ans : la cible de l'auteur, rendue comme valeur."""
        page = self.vierge.get("/bienvenue").text
        self.assertNotIn('value="Forward Deployed Engineer"', page)
        self.assertNotIn('value="deux ans"', page)
        self.assertRegex(page, r'id="role"[^>]*placeholder="Forward Deployed Engineer"')
        self.assertRegex(page, r'id="role"[^>]*value=""')

    def test_une_cible_choisie_est_preremplie(self):
        self.client.post("/api/bienvenue/cible",
                         json={"role": "Data Engineer", "titres": ["data engineer"]})
        page = self.client.get("/bienvenue").text
        self.assertRegex(page, r'id="role"[^>]*value="Data Engineer"')
        self.assertRegex(page, r'id="titres"[^>]*value="data engineer"')

    def test_les_criteres_par_defaut_n_ecrivent_aucune_cible(self):
        """Le bouton enregistrait role = « Poste vise », qui entrait dans les
        prompts et notait chaque offre. Il termine le parcours, et c'est tout :
        `profile.cible()` rend DEFAUT tout seul, `cible_actuelle()` le dit."""
        from cvgen.app import bienvenue

        self._identite()
        r = self.vierge.post("/api/bienvenue/etape", json={"etape": "fini"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["etape"], "fini")
        self.assertIsNone(self._ligne().get("cible"))
        with self._dans():
            self.assertTrue(bienvenue.cible_actuelle()["defaut"])

        # Le script n'appelle plus /api/bienvenue/cible pour ce bouton.
        source = (STATIC / "bienvenue.js").read_text(encoding="utf-8")
        self.assertRegex(source, r'quoi === "sauter-cible"\)\s*return aller\("fini"\)')
        self.assertNotIn("Poste visé", source)
        page = self.vierge.get("/bienvenue").text
        self.assertIn("Je préciserai plus tard", page)
        self.assertNotIn("Utiliser les critères par défaut", page)


class Acceptation(Parcours):
    """A3.5 — apres « C'est juste », le depot est marque accepte et Profil le dit."""

    def test_accepter_marque_le_depot_et_profil_le_dit(self):
        from cvgen.app import depot

        self._identite()
        chemin = self._poser_depot()

        avant = self.vierge.get("/profil").text
        self.assertIn("Cette proposition attend", avant)

        self.assertEqual(self.vierge.post("/api/bienvenue/accepter").status_code, 200)
        self.assertTrue(json.loads(chemin.read_text(encoding="utf-8")).get("accepte_le"))
        with self._dans():
            self.assertTrue(depot.fusionne()["accepte_le"])

        apres = self.vierge.get("/profil").text
        self.assertIn("rangé dans ton profil le", apres)
        self.assertNotIn("Cette proposition attend", apres)
        self.assertNotIn("Rien n’est encore enregistré", apres)

    def test_un_nouveau_depot_apres_acceptation_attend_a_nouveau(self):
        from cvgen.app import depot

        self._identite()
        self._poser_depot(nom="premier.txt")
        self.vierge.post("/api/bienvenue/accepter")
        self._poser_depot(nom="second.txt")
        with self._dans():
            self.assertIsNone(depot.fusionne()["accepte_le"])


class ProfilSansCv(Parcours):
    """A3.6 — /profil pour un compte sans CV n'est pas « Profil sans nom »."""

    def test_l_identite_posee_s_affiche_et_les_questions_restent_atteignables(self):
        """`{% if not propose %}` ne se declenchait jamais : `fusionne()` rend
        toujours un dict. La personne voyait « Profil sans nom », « Lu depuis »
        suivi de rien, et un sceau vert sur rien du tout."""
        self._identite()
        ident = self._question()
        self._profil_fini(self.neuf, nom="Camille Durand", titre="Alternance data & IA",
                          localisation="Nantes")

        page = self.vierge.get("/profil").text
        self.assertIn("Ton profil n’a pas encore de source", page)
        self.assertIn("Camille Durand", page)
        self.assertNotIn("Profil sans nom", page)
        self.assertNotIn("profil__sceau", page)
        # Le panneau des questions est HORS de la branche : on repond sans depot.
        self.assertIn(f'data-question="{ident}"', page)
        self.assertIn('data-agir="repondre"', page)
        self.assertIn('data-agir="verser"', page)

    def test_le_sceau_ne_s_affiche_qu_avec_des_elements(self):
        self._identite()
        self._poser_depot()
        self.assertIn("profil__sceau", self.vierge.get("/profil").text)


class IdentiteEtCible(Parcours):
    """A3.7 — l'identite et la cible s'editent depuis Profil, pour de vrai."""

    def test_les_deux_panneaux_sont_sur_profil(self):
        self.client.post("/api/bienvenue/cible", json={"role": "Data Engineer"})
        page = self.client.get("/profil").text
        self.assertIn('data-agir="identite"', page)
        self.assertIn('data-agir="cible"', page)
        self.assertRegex(page, r'id="nom"[^>]*value="Alice"')
        self.assertRegex(page, r'id="role"[^>]*value="Data Engineer"')

    def test_reposer_l_identite_ne_ramene_pas_au_parcours(self):
        """`poser_identite` avancait a « cv » : depuis Profil, un compte fini
        aurait vu son etape reculer."""
        r = self.client.post("/api/bienvenue/identite", json={"nom": "Alice Martin"})
        self.assertEqual(r.status_code, 200, r.text)
        ligne = self._ligne(self.alice)
        self.assertEqual(ligne["nom"], "Alice Martin")
        self.assertEqual(ligne["etape_bienvenue"], "fini")
        self.assertEqual(self.client.get("/accueil", follow_redirects=False).status_code, 200)

    def test_l_identite_reposee_s_affiche_en_tete_du_releve(self):
        """Le nom lu dans le CV passait avant celui que la personne venait
        d'ecrire : le champ changeait, l'en-tete non."""
        self._identite()
        self._poser_depot()                       # le CV dit « Camille Durand »
        r = self.vierge.post("/api/bienvenue/identite",
                             json={"nom": "Léa Morvan-Le Gall", "titre": "Data engineer"})
        self.assertEqual(r.status_code, 200, r.text)
        page = self.vierge.get("/profil").text
        self.assertRegex(page, r'id="t-releve">Léa Morvan-Le Gall<')
        self.assertNotRegex(page, r'id="t-releve">Camille Durand<')

    def test_reposer_la_cible_garde_la_date_de_fin(self):
        avant = self._ligne(self.alice)["bienvenue_finie_le"]
        r = self.client.post("/api/bienvenue/cible", json={"role": "Data Engineer"})
        self.assertEqual(r.status_code, 200, r.text)
        ligne = self._ligne(self.alice)
        self.assertEqual(ligne["cible"]["role"], "Data Engineer")
        self.assertEqual(ligne["bienvenue_finie_le"], avant)

    def test_la_grille_du_parcours_vit_dans_la_feuille_commune(self):
        """Elle sert a deux pages : `test_gabarits` interdit qu'elle soit locale."""
        commun = (STATIC / "mise-en-page.css").read_text(encoding="utf-8")
        for classe in (".grille", ".pleine", ".libelle", ".aide"):
            with self.subTest(classe=classe):
                self.assertIn(classe, commun)

    def test_le_volet_final_et_la_visite_disent_profil(self):
        """A3.8 — « tout se reprend depuis Reglages » etait faux."""
        page = self.client.get("/bienvenue").text
        self.assertIn("tout se reprend depuis Profil", page)
        self.assertNotIn("depuis Réglages", page)
        visite = (STATIC / "visite.js").read_text(encoding="utf-8")
        self.assertIn("ton adresse, en haut à droite", visite)
        self.assertIn('".compte-actuel"', visite)
        self.assertIn("/trouver", visite)

    def test_la_visite_ne_se_pose_pas_devant_une_cible_cachee(self):
        """A3.14 — sous 900 px l'adresse est en `display: none` : l'element
        existe, `querySelector` le trouve, et le cadre se posait devant rien.
        La garde mesure le rectangle rendu, pas la presence dans le DOM."""
        visite = (STATIC / "visite.js").read_text(encoding="utf-8")
        garde = re.search(r"function visible\(el\)\s*\{([\s\S]*?)\n  \}", visite)
        self.assertIsNotNone(garde, "pas de garde `visible(el)` dans visite.js")
        self.assertIn("getBoundingClientRect()", garde.group(1))
        self.assertRegex(garde.group(1), r"width > 0")
        self.assertRegex(visite, r"pas\.repli\s*\?")


class AccueilNeuf(Parcours):
    """A3.9 — l'accueil d'un compte neuf n'a ni compteur a zero ni entonnoir vide."""

    def test_ni_compteurs_ni_entonnoir_quand_rien_n_est_suivi(self):
        """La visite dit « pas de compteur a zero, pas de graphique decoratif »
        au-dessus de quatre zeros et d'un entonnoir vide. Le mot etait faux."""
        self._profil_fini(self.neuf)
        page = self.vierge.get("/accueil").text
        self.assertEqual(page.count('class="compteurs"'), 0)
        self.assertNotIn('role="progressbar"', page)
        self.assertIn("L’entonnoir n’a rien à montrer", page)
        self.assertIn("Rien n’est encore suivi", page)

    def test_avec_des_candidatures_les_compteurs_sont_la(self):
        page = self.client.get("/accueil").text
        self.assertIn('class="compteurs"', page)
        self.assertIn('role="progressbar"', page)
        self.assertIn("Sans CV", page)
        self.assertNotIn("En cours de rédaction", page)


class Finitions(Parcours):
    """A3.1, A3.10, A3.12, A3.15 — ce qui se lit et ce qui se touche."""

    def test_le_volet_un_dit_ce_qui_va_se_passer(self):
        page = self.vierge.get("/bienvenue").text
        volet = page.split('data-volet="identite"')[1].split('data-volet="cv"')[0]
        self.assertIn("Rien n’est inventé", volet)
        self.assertIn("dix minutes", volet)

    def test_les_libelles_et_les_liens(self):
        page = self.vierge.get("/bienvenue").text
        self.assertIn("Ranger mes réponses et continuer", page)
        self.assertNotIn("?visite=1", page)
        self.assertIn('href="/accueil"', page)
        # Le champ des liens est un <input> : on ne peut pas y aller a la ligne.
        # La meme etiquette que le panneau de Profil, qui disait vrai.
        self.assertIn("Liens, séparés par un espace", page)
        self.assertNotIn("un par ligne", page)
        source = (STATIC / "bienvenue.js").read_text(encoding="utf-8")
        self.assertIn("Qandi ne répond pas — vérifie ta connexion et réessaie", source)

    def test_on_peut_revenir_en_arriere(self):
        self._identite()
        self._a_l_etape("discussion")
        page = self.vierge.get("/bienvenue").text
        # Les pastilles franchies sont des boutons ; celles a venir non.
        self.assertRegex(page, r'data-pas="identite"[^>]*data-etat="faite"[\s\S]*?'
                               r'<button[^>]*data-agir="revenir"[^>]*data-etape="identite"(?![^>]*disabled)')
        self.assertRegex(page, r'data-pas="cible"[^>]*data-etat="reste"[\s\S]*?'
                               r'<button[^>]*data-agir="revenir"[^>]*disabled')
        self.assertIn("Revenir à", page)

    def test_les_controles_font_44_px(self):
        commun = (STATIC / "mise-en-page.css").read_text(encoding="utf-8")
        discret = re.search(r"\.discret\s*\{([^}]*)\}", commun).group(1)
        self.assertIn("min-height: 44px", discret)
        self.assertIn("inline-flex", discret)
        for croix in (".avis__fermer", ".visite__croix"):
            regle = re.search(re.escape(croix) + r"\s*\{([^}]*)\}", commun).group(1)
            with self.subTest(croix=croix):
                self.assertRegex(regle, r"width: 44px; height: 44px")
        page = self.vierge.get("/bienvenue").text
        self.assertIn('class="parcours__paire"', page)


if __name__ == "__main__":
    unittest.main()
