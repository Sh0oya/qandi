"""L'interface : ce qui doit rester vrai maintenant qu'il y a des comptes.

Ces tests tournent sur une fausse Supabase EN MEMOIRE QUI APPLIQUE LE RLS
(`tests/faux_supabase.py`). C'est le point : un double permissif laisserait
passer une requete ecrite sans clause de proprietaire, et cette requete-la
rendrait les donnees de tout le monde en production.

Deux locataires existent dans chaque test, chacun avec ses candidatures. Toute
la classe `Isolation` consiste a demander celles de l'autre.
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from faux_comptes import FauxComptes                    # noqa: E402
from faux_supabase import FausseBase                    # noqa: E402


class Socle(unittest.TestCase):
    """Deux comptes, des donnees pour chacun, et un client HTTP par compte."""

    def setUp(self):
        from fastapi.testclient import TestClient

        from cvgen.app import espace
        from cvgen.web import app as web
        from cvgen.web.file import file as travail

        self.web = web
        self.espace = espace

        # L'espace disque part dans un dossier jetable : un test ne doit jamais
        # pouvoir ecrire dans les donnees de travail (piege n° 10 du backlog).
        self._tmp = tempfile.TemporaryDirectory()
        self._vraies_donnees = espace.DONNEES
        espace.DONNEES = Path(self._tmp.name)

        self.base = FausseBase()
        self._vrais_comptes = web.comptes
        self.comptes = FauxComptes(web.config, self.base)
        web.comptes = self.comptes
        travail.brancher(self.comptes)

        self.alice = self.comptes.inscrire("alice@exemple.test", "motdepasse-alice")
        self.bob = self.comptes.inscrire("bob@exemple.test", "motdepasse-bob")
        # Les deux ont deja fait leur premiere connexion. Sans ca, chaque ecran
        # renverrait vers /bienvenue — ce qui est le comportement voulu, et fait
        # l'objet de sa propre classe de tests plus bas.
        for compte in (self.alice, self.bob):
            self._profil_fini(compte)

        self.client = TestClient(web.app)
        self.client.cookies.set(web.COOKIE, self.alice.id)
        self.autre = TestClient(web.app)
        self.autre.cookies.set(web.COOKIE, self.bob.id)

        self.a_alice = self._poser(self.alice.utilisateur, [
            {"entreprise": "Marbre", "intitule": "Solutions Engineer",
             "source": "france-travail", "match_estime": 74,
             "trajectoire_estimee": 68, "etape": "reperee"},
            {"entreprise": "Sillage", "intitule": "SE EMEA", "source": "greenhouse",
             "document_cle": f"{self.alice.utilisateur}/doc-sillage.pdf",
             "match_note": 92, "trajectoire_note": 84, "etape": "postulee",
             "genere_le": "2026-08-20T10:00:00+00:00"},
            {"entreprise": "Orvault", "etape": "refusee"},
            {"entreprise": "Ecartee", "etape": "reperee", "ecartee": True},
        ])
        self.a_bob = self._poser(self.bob.utilisateur, [
            {"entreprise": "SecretDeBob", "intitule": "Analyste", "etape": "reperee"},
        ])
        self.base.objets[f"documents/{self.alice.utilisateur}/doc-sillage.pdf"] = b"%PDF-1.4 alice"

    def tearDown(self):
        from cvgen.web.file import file as travail

        self.web.comptes = self._vrais_comptes
        travail.brancher(self._vrais_comptes)
        self.espace.DONNEES = self._vraies_donnees
        self._tmp.cleanup()

    def _profil_fini(self, compte, **champs):
        for ligne in self.base.tables["profil"]:
            if ligne["utilisateur"] == compte.utilisateur:
                ligne.update({"etape_bienvenue": "fini",
                              "bienvenue_finie_le": "2026-08-31T00:00:00+00:00",
                              "nom": compte.courriel.split("@")[0].title(),
                              "contenu": {"profile": {"nom": "Fixture"}},
                              "cible": {"role": "Cible", "horizon": "deux ans",
                                        "criteres": [], "plafond": 100},
                              **champs})
                return ligne
        raise AssertionError("aucune ligne de profil pour ce compte")

    def _poser(self, utilisateur, lignes):
        creees = []
        for ligne in lignes:
            complete = {"utilisateur": utilisateur, "ecartee": False,
                        "etape": "reperee", "lieu": "", "url": None, "source": "",
                        "pertinence": 0, "motifs": [], "apports": [], "impasses": [],
                        "mots_cles": [], "exigences_absentes": [], "coupes": [],
                        "verdict": "", "angle": "", "langue": "fr", "pages": 0,
                        "match_motif": "", "trajectoire_motif": "",
                        "avertissement_exclusion": "", "contact": "", "lettre": "",
                        "intitule": "", "document_cle": None, "genere_le": None,
                        "etape_le": None, "publiee_le": None}
            complete.update(ligne)
            complete["est_estimation"] = complete.get("document_cle") is None
            creees.append(self.base.poser("candidature", complete))
        return creees

    def _file_vierge(self):
        """La file du worker, vide, et rendue telle qu'elle etait a la fin.

        Sur le socle et pas dans une seule classe : l'isolement, la cle
        d'extension et le quota mettent tous les trois quelque chose en file,
        et chacun doit repartir d'une file vide.
        """
        from cvgen.web.file import file as travail

        avant = (list(travail.attente), travail.compteur, list(travail.historique),
                 list(travail.oublies), dict(travail.veilles), travail.actif)

        def rendre():
            with travail.verrou:
                travail.attente, travail.compteur, travail.historique = (
                    avant[0], avant[1], avant[2])
                travail.oublies.clear()
                travail.oublies.extend(avant[3])
                travail.veilles = avant[4]
                travail.actif = avant[5]
            while not travail.jobs.empty():
                travail.jobs.get_nowait()
                travail.jobs.task_done()

        self.addCleanup(rendre)
        return travail


class Acces(Socle):
    def test_sans_session_rien(self):
        nu = self.client.__class__(self.web.app)
        self.assertEqual(nu.get("/api/etat").status_code, 401)
        self.assertEqual(
            nu.post("/api/etape", json={"cles": ["x"], "etape": "postulee"}).status_code,
            401)

    def test_un_navigateur_est_envoye_a_la_page_de_connexion(self):
        """Avant, c'etait une page « donne la clé » ecrite en dur. Il n'y a plus
        de cle a donner : il y a un compte, donc un ecran de connexion."""
        nu = self.client.__class__(self.web.app)
        r = nu.get("/suivre", headers={"accept": "text/html"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/entrer")

    def test_un_client_json_garde_son_json(self):
        nu = self.client.__class__(self.web.app)
        r = nu.get("/api/etat")
        self.assertEqual(r.status_code, 401)
        self.assertIn("detail", r.json())

    def test_le_navigateur_ne_recoit_jamais_le_jeton(self):
        """Un JWT lisible par un script est un JWT volable, et il reste valable
        une heure meme apres la deconnexion : un JWT ne se revoque pas. Le
        cookie ne porte qu'un identifiant opaque, qui meurt quand on le retire
        du dictionnaire des sessions."""
        r = self.client.get("/suivre")
        self.assertNotIn(self.alice.jeton, r.text)
        self.assertNotIn(self.alice.rafraichir, r.text)
        # Ni dans le corps, ni dans le moindre en-tete : un Set-Cookie compte.
        entetes = " ".join(f"{c}: {v}" for c, v in r.headers.items())
        self.assertNotIn(self.alice.jeton, entetes)
        self.assertNotIn(self.alice.jeton, self.alice.id)

    def test_entrer_et_sortir(self):
        nu = self.client.__class__(self.web.app)
        r = nu.post("/entrer", data={"courriel": "alice@exemple.test",
                                     "motdepasse": "motdepasse-alice"},
                    follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn(self.web.COOKIE, r.cookies)
        self.assertEqual(nu.get("/suivre").status_code, 200)

        nu.post("/sortir", follow_redirects=False)
        self.assertEqual(nu.get("/api/etat").status_code, 401)

    def test_un_mot_de_passe_faux_ne_dit_pas_si_le_compte_existe(self):
        """Sur un outil de recherche d'emploi, dire « cette adresse a un compte
        chez nous » est deja une information de trop."""
        nu = self.client.__class__(self.web.app)
        connu = nu.post("/entrer", data={"courriel": "alice@exemple.test",
                                         "motdepasse": "faux"})
        inconnu = nu.post("/entrer", data={"courriel": "personne@exemple.test",
                                           "motdepasse": "faux"})
        self.assertEqual(connu.status_code, inconnu.status_code)
        # La phrase du vrai code (accentuee, majuscule, point), pas une copie.
        from cvgen.app.comptes import REFUS_ENTREE

        self.assertIn(REFUS_ENTREE, connu.text)
        self.assertIn(REFUS_ENTREE, inconnu.text)

    def test_une_session_sortie_ne_se_reprend_pas(self):
        """L'interet de l'identifiant opaque : il meurt quand on le retire du
        dictionnaire, la ou un JWT resterait valable jusqu'a son expiration."""
        self.comptes.sortir(self.alice.id)
        self.assertEqual(self.client.get("/api/etat").status_code, 401)


class Isolation(Socle):
    """Ce que le multi-locataire doit garantir, demande frontalement."""

    def test_chacun_ne_voit_que_ses_candidatures(self):
        chez_alice = self.client.get("/suivre")
        chez_bob = self.autre.get("/suivre")
        self.assertIn("Marbre", chez_alice.text)
        self.assertNotIn("SecretDeBob", chez_alice.text)
        self.assertIn("SecretDeBob", chez_bob.text)
        self.assertNotIn("Marbre", chez_bob.text)

    def test_les_compteurs_ne_comptent_que_les_siens(self):
        """`counts()` etait l'un des cinq points sans controle de propriete."""
        self.assertEqual(self.client.get("/api/etat").json()["comptes"]["total"], 3)
        self.assertEqual(self.autre.get("/api/etat").json()["comptes"]["total"], 1)

    def test_deplacer_la_carte_d_un_autre_ne_fait_rien(self):
        """`set_stage` acceptait n'importe quel identifiant. Le refus ne vient
        pas d'un test dans la route : la base ne rend simplement aucune ligne."""
        cible = self.a_bob[0]["id"]
        r = self.client.post("/api/etape", json={"cles": [cible], "etape": "offre"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["changed"], 0)
        self.assertEqual(self.a_bob[0]["etape"], "reperee")

    def test_ecarter_la_carte_d_un_autre_ne_fait_rien(self):
        r = self.client.post("/api/ecarter", json={"cles": [self.a_bob[0]["id"]]})
        self.assertEqual(r.json()["changed"], 0)
        self.assertFalse(self.a_bob[0]["ecartee"])

    def test_le_debrief_d_un_autre_rend_404(self):
        """404 et pas 403 : « cet identifiant existe, mais pas chez toi » est
        deja une information."""
        r = self.client.get(f"/debrief/{self.a_bob[0]['id']}")
        self.assertEqual(r.status_code, 404)

    def test_le_document_d_un_autre_ne_se_telecharge_pas(self):
        self.base.objets[f"documents/{self.bob.utilisateur}/secret.pdf"] = b"%PDF bob"
        self.base.poser("candidature", {
            "utilisateur": self.bob.utilisateur, "entreprise": "B",
            "document_cle": f"{self.bob.utilisateur}/secret.pdf",
            "ecartee": False, "etape": "reperee"})
        vole = [c for c in self.base.tables["candidature"]
                if (c.get("document_cle") or "").startswith(self.bob.utilisateur)][0]
        r = self.client.get("/fichier", params={"cle": vole["id"]})
        self.assertEqual(r.status_code, 404)

    def test_le_document_a_soi_se_telecharge(self):
        r = self.client.get("/fichier", params={"cle": self.a_alice[1]["id"]})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, b"%PDF-1.4 alice")
        # `attachment` et pas `inline` : un PDF servi inline s'ouvre dans le
        # visualiseur du navigateur, qui execute son JavaScript.
        self.assertIn("attachment", r.headers["content-disposition"])

    def test_le_nom_du_fichier_ne_porte_pas_l_identifiant_de_stockage(self):
        """Sortir le patronyme des identifiants n'aurait servi a rien s'il
        restait dans la cle — et la cle ne doit pas revenir au client."""
        r = self.client.get("/fichier", params={"cle": self.a_alice[1]["id"]})
        self.assertNotIn(self.alice.utilisateur, r.headers["content-disposition"])
        self.assertIn("Sillage", r.headers["content-disposition"])

    def test_un_nom_hors_latin1_ne_fait_pas_tomber_le_telechargement(self):
        """Un en-tete HTTP est du latin-1. « Sillage — SE EMEA » contient un
        tiret cadratin : Starlette refusait de l'encoder, donc 500 sur le
        telechargement, pour un intitule parfaitement ordinaire."""
        self.a_alice[1]["entreprise"] = "Crédit Æther"
        self.a_alice[1]["intitule"] = "Ingénieur — données"
        r = self.client.get("/fichier", params={"cle": self.a_alice[1]["id"]})
        self.assertEqual(r.status_code, 200)
        disposition = r.headers["content-disposition"]
        self.assertIn("filename*=UTF-8''", disposition)
        disposition.encode("latin-1")     # ce qui levait avant

    def test_la_file_de_travail_ne_montre_pas_les_offres_d_un_autre(self):
        """Aucune disposition de repertoires ne corrigeait ca : la file etait un
        objet unique en memoire, et son fil d'activite montrait a B les
        entreprises et intitules de A."""
        travail = self._file_vierge()
        self.client.post("/api/generer", json={
            "texte": "o" * 240, "url": "https://x.test/1",
            "titre": "Poste tres identifiable chez Alice"})
        libelles_bob = [a["libelle"] for a in travail.instantane(self.bob.utilisateur)["attente"]]
        libelles_alice = [a["libelle"] for a in travail.instantane(self.alice.utilisateur)["attente"]]
        self.assertIn("Poste tres identifiable chez Alice", libelles_alice)
        self.assertEqual(libelles_bob, [])
        self.assertEqual(self.autre.get("/api/file").json()["en_file"], 0)

    def test_le_fil_d_activite_ne_montre_pas_les_travaux_d_un_autre(self):
        """LA FUITE QUE LE BACKLOG DECRIVAIT MOT POUR MOT : « le fil d'activite
        de l'accueil montrerait a B les entreprises et intitules de A ». Ce
        n'est pas la file d'attente, c'est l'HISTORIQUE — la liste de ce qui
        vient d'etre genere, avec le nom de la boite et la note. Un test qui ne
        couvrait que l'attente laissait passer exactement ca."""
        travail = self._file_vierge()
        travail._noter({"id": 1, "ok": True, "entreprise": "Boite tres reconnaissable",
                        "intitule": "Directeur", "note": 91}, self.alice.utilisateur)

        chez_alice = self.client.get("/accueil")
        chez_bob = self.autre.get("/accueil")
        self.assertIn("Boite tres reconnaissable", chez_alice.text)
        self.assertNotIn("Boite tres reconnaissable", chez_bob.text)
        self.assertEqual(travail.instantane(self.bob.utilisateur)["recents"], [])

    def test_un_echec_non_plus_ne_traverse_pas_les_comptes(self):
        """Une ligne d'erreur porte le libelle de l'offre : « Boite — Poste ».
        Elle fuit autant qu'un succes, et par le meme chemin."""
        travail = self._file_vierge()
        travail._noter({"id": 2, "ok": False, "erreur": "modele indisponible",
                        "libelle": "Autre boite identifiable"}, self.alice.utilisateur)
        self.assertNotIn("Autre boite identifiable", self.autre.get("/accueil").text)

    def test_ce_qui_tourne_pour_un_autre_ne_dit_pas_quoi(self):
        """Un seul worker sert tout le monde : B doit pouvoir comprendre qu'il
        attend, sans apprendre sur quoi A travaille."""
        travail = self._file_vierge()
        with travail.verrou:
            travail.actif = {"id": 9, "utilisateur": self.alice.utilisateur,
                             "libelle": "Offre confidentielle chez Alice",
                             "etape": "rendu", "depuis": 0.0, "tentative": 1}
            self.addCleanup(lambda: setattr(travail, "actif", None))
        vu = travail.instantane(self.bob.utilisateur)
        self.assertIsNone(vu["actif"])
        self.assertTrue(vu["occupee"], "B doit savoir qu'il attend")
        self.assertNotIn("Alice", str(vu))

    def test_deposer_un_cv_le_met_en_file_pour_son_proprietaire(self):
        """CE TEST N'EXISTAIT PAS, ET LA ROUTE ETAIT CASSEE. `File.deposer` a
        gagne un troisieme parametre — le proprietaire — mais le correctif avait
        ete applique par un heredoc qui a mange les echappements : `str.replace`
        n'a rien trouve, n'a rien dit, et la signature est restee a deux
        arguments. Les 197 tests passaient ; le depot rendait 500.

        Une route sans test est une route dont on apprend l'etat en production."""
        travail = self._file_vierge()
        r = self.client.post(
            "/api/profil/deposer",
            files={"fichier": ("cv.txt",
                               ("Camille Durand — " + "expérience " * 60).encode(),
                               "text/plain")})
        self.assertEqual(r.status_code, 200, r.text)
        attente = travail.instantane(self.alice.utilisateur)["attente"]
        self.assertEqual([a["libelle"] for a in attente], ["cv.txt"])
        self.assertEqual(travail.instantane(self.bob.utilisateur)["attente"], [])

    def test_dix_cv_partent_ensemble(self):
        """Plusieurs versions valent mieux qu'une : on les rapproche avant de
        poser la moindre question, ce qui evite d'en poser dix fois la meme."""
        travail = self._file_vierge()
        fichiers = [("fichier", (f"cv-{i}.txt", ("Camille " + "expérience " * 40).encode(),
                                 "text/plain")) for i in range(10)]
        r = self.client.post("/api/profil/deposer", files=fichiers)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["deposes"], 10)
        attente = travail.instantane(self.alice.utilisateur)["attente"]
        self.assertEqual(len(attente), 10)
        self.assertEqual(travail.instantane(self.bob.utilisateur)["attente"], [])

    def test_le_onzieme_est_refuse(self):
        """Au-dela de dix, on n'empile plus des versions d'un meme parcours : on
        empile des documents que personne ne relira, et chaque lecture coute un
        appel modele."""
        self._file_vierge()
        fichiers = [("fichier", (f"cv-{i}.txt", ("Camille " + "expérience " * 40).encode(),
                                 "text/plain")) for i in range(11)]
        r = self.client.post("/api/profil/deposer", files=fichiers)
        self.assertEqual(r.status_code, 409)
        self.assertIn("10", r.json()["detail"])

    def test_le_refus_nomme_le_fichier_de_la_personne(self):
        """`extract` construit son message a partir du nom temporaire que NOUS
        choisissons. Avec dix fichiers, « depot.pdf est illisible » ne dit pas
        lequel corriger."""
        self._file_vierge()
        r = self.client.post("/api/profil/deposer", files=[
            ("fichier", ("mon-vrai-cv.pdf", b"pas un PDF du tout", "application/pdf"))])
        self.assertEqual(r.status_code, 422)
        self.assertIn("mon-vrai-cv.pdf", r.json()["detail"])
        self.assertNotIn("depot.pdf", r.json()["detail"])

    def test_un_lot_dont_un_fichier_est_illisible_ne_met_rien_en_file(self):
        """Sinon la personne corrige son lot, redepose les trois, et les deux
        premiers sont lus deux fois — deux appels modele payes pour rien."""
        travail = self._file_vierge()
        r = self.client.post("/api/profil/deposer", files=[
            ("fichier", ("bon.txt", ("Camille " + "expérience " * 40).encode(), "text/plain")),
            ("fichier", ("mauvais.doc", b"peu importe", "application/msword")),
        ])
        self.assertEqual(r.status_code, 422)
        self.assertEqual(travail.instantane(self.alice.utilisateur)["attente"], [])

    def test_un_format_illisible_est_refuse_avant_la_file(self):
        r = self.client.post("/api/profil/deposer",
                             files={"fichier": ("cv.doc", b"peu importe", "application/msword")})
        self.assertEqual(r.status_code, 422)
        self.assertIn("doc", r.json()["detail"])

    def test_un_fichier_vide_est_refuse(self):
        r = self.client.post("/api/profil/deposer",
                             files={"fichier": ("cv.txt", b"", "text/plain")})
        self.assertEqual(r.status_code, 422)

    def test_un_travail_sans_locataire_est_refuse(self):
        """Pas de valeur par defaut : un oubli plante a la mise en file, il ne
        fuit pas."""
        from cvgen.app.espace import HorsLocataire
        from cvgen.web.file import file as travail

        with self.assertRaises(HorsLocataire):
            travail.ajouter({"texte": "x", "titre": "sans proprietaire"})

    def test_les_espaces_disque_sont_distincts(self):
        a = self.espace.racine(self.alice.utilisateur)
        b = self.espace.racine(self.bob.utilisateur)
        self.assertNotEqual(a, b)
        for chemin in (a, b):
            self.assertTrue(str(chemin).startswith(str(self.espace.DONNEES)))

    def test_un_chemin_sans_locataire_leve(self):
        from cvgen.app.espace import HorsLocataire

        with self.assertRaises(HorsLocataire):
            self.espace.profil_json()


class Tableau(Socle):
    def test_refusee_et_ecartee_quittent_le_tableau(self):
        """Une pile qui ne fait que grossir ne merite pas un quart de la largeur.
        Et ecarter n'est pas se faire refuser : les deux sortent, pas au meme titre."""
        r = self.client.get("/suivre")
        self.assertIn("Marbre", r.text)
        self.assertIn("Sillage", r.text)
        self.assertNotIn("Orvault", r.text)    # refusee : hors tableau, mais comptee
        self.assertNotIn("Ecartee", r.text)    # archivee : hors de tout
        self.assertIn("1 refusée de côté", r.text)

    def test_une_estimation_ne_se_lit_pas_comme_une_note(self):
        """Les deux etaient confondues dans un seul champ. La difference est
        pourtant verifiable : sans document, la note est une pre-evaluation."""
        r = self.client.get("/suivre")
        self.assertIn("≈74", r.text, "l'estimation doit porter son tilde")
        self.assertIn(">92<", r.text, "un vrai score s'affiche nu")
        self.assertNotIn("≈92", r.text)

    def test_la_source_arrive_jusqu_a_la_carte(self):
        """Elle etait perdue a la frontiere de la projection."""
        r = self.client.get("/suivre")
        self.assertIn(">FT<", r.text)
        self.assertIn(">GH<", r.text)

    def test_chaque_carte_porte_une_date(self):
        r = self.client.get("/suivre")
        self.assertIn("carte__meta", r.text)

    def test_deplacer(self):
        cible = self.a_alice[0]["id"]
        r = self.client.post("/api/etape", json={"cles": [cible], "etape": "entretien"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["changed"], 1)
        self.assertEqual(self.a_alice[0]["etape"], "entretien")

    def test_une_etape_inventee_est_refusee(self):
        r = self.client.post("/api/etape",
                             json={"cles": [self.a_alice[0]["id"]], "etape": "youpi"})
        self.assertEqual(r.status_code, 400)

    def test_ecarter_archive_au_lieu_de_refuser(self):
        self.client.post("/api/ecarter", json={"cles": [self.a_alice[0]["id"]]})
        self.assertTrue(self.a_alice[0]["ecartee"])
        self.assertNotEqual(self.a_alice[0]["etape"], "refusee")


class Ecrans(Socle):
    def test_les_quatre_ecrans_repondent(self):
        """Ce test attrape aussi un `with dedans(session)` oublie : sans lui,
        `espace` leve et la page rend 500 au lieu de 200."""
        for chemin in ("/accueil", "/trouver", "/suivre", "/reglages", "/profil"):
            with self.subTest(ecran=chemin):
                self.assertEqual(self.client.get(chemin).status_code, 200, chemin)

    def test_l_en_tete_dit_au_nom_de_qui_on_lit(self):
        """Sans lui, la seule facon de s'apercevoir qu'on est dans le mauvais
        compte serait de reconnaitre ses propres candidatures."""
        self.assertIn("alice@exemple.test", self.client.get("/suivre").text)
        self.assertIn("bob@exemple.test", self.autre.get("/suivre").text)

    def test_le_profil_a_une_porte_dans_l_en_tete(self):
        """Il n'y en avait aucune : le seul chemin etait un bouton enterre dans
        Reglages, appele « Voir la derniere lecture » — ce qui ne decrit plus la
        page depuis qu'on y repond aux questions."""
        for chemin in ("/accueil", "/trouver", "/suivre", "/reglages"):
            with self.subTest(ecran=chemin):
                self.assertIn('href="/profil"', self.client.get(chemin).text)

    def test_ce_n_est_pas_un_cinquieme_onglet(self):
        """Passer de sept onglets a quatre etait une decision. Le profil n'est
        pas une destination de travail comme Suivre ou Trouver : c'est « mes
        affaires », et cette place existe deja en haut a droite."""
        import re

        onglets = re.search(r'<nav class="onglets".*?</nav>',
                            self.client.get("/accueil").text, re.S).group(0)
        self.assertNotIn("/profil", onglets)
        self.assertEqual(onglets.count("role=\"tab\""), 4)

    def test_l_en_tete_compte_les_questions_en_attente(self):
        """Sans un chiffre quelque part, elles s'accumulent dans un ecran que
        personne n'a de raison d'ouvrir — 99 en attente, aucune reponse."""
        from cvgen.app import bienvenue, espace

        self.assertNotIn("compte-actuel__attente", self.client.get("/suivre").text)
        with espace.sous(self.alice.utilisateur, self.comptes.client(self.alice)):
            bienvenue.ouvrir_questions(["Une question qui attend une reponse."], "essai")

        page = self.client.get("/suivre").text
        self.assertIn("compte-actuel__attente", page)
        self.assertIn("1 question(s) en attente", page)
        # Et pas chez le voisin.
        self.assertNotIn("compte-actuel__attente", self.autre.get("/suivre").text)

    def test_l_accueil_liste_les_questions_a_repondre(self):
        """Une question sans reponse est un trou dans le prochain CV : elle a sa
        place dans ce qui attend une decision, au meme titre qu'une relance."""
        from cvgen.app import bienvenue, espace

        self.assertNotIn("Questions sans réponse", self.client.get("/accueil").text)
        with espace.sous(self.alice.utilisateur, self.comptes.client(self.alice)):
            bienvenue.ouvrir_questions(["Une question qui attend une reponse."], "essai")
        self.assertIn("Questions sans réponse", self.client.get("/accueil").text)

    def test_la_sortie_est_un_post_et_pas_un_lien(self):
        """Un GET qui deconnecte se declenche depuis n'importe quelle image
        distante, et suffirait a faire sortir quelqu'un a chaque page chargee."""
        texte = self.client.get("/suivre").text
        self.assertIn('action="/sortir"', texte)
        self.assertIn('method="post"', texte)
        self.assertNotIn('href="/sortir"', texte)

    def test_a_faire_ne_liste_pas_de_zero(self):
        """« Une liste de zeros n'est pas une liste de taches. »"""
        r = self.autre.get("/accueil")
        self.assertNotIn("CV prêts, pas encore envoyés", r.text)

    def test_le_debrief_existe_et_repond_404_sinon(self):
        r = self.client.get(f"/debrief/{self.a_alice[1]['id']}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Sillage", r.text)
        self.assertEqual(self.client.get("/debrief/inconnue").status_code, 404)

    def test_le_debrief_ne_montre_aucun_cout(self):
        """En SaaS l'utilisateur ne pose pas sa cle d'API : ce cout est celui de
        l'operateur, pas le sien."""
        import re
        r = self.client.get(f"/debrief/{self.a_alice[1]['id']}")
        montant = re.search(r"\d[\d\s.,]*\s*[$€]", r.text)
        self.assertIsNone(montant, f"montant trouvé : {montant.group(0) if montant else ''}")
        for mot in ("coût", "Coût", "dépense", "facturé"):
            self.assertNotIn(mot, r.text, f"« {mot} » ne doit pas figurer")

    def test_le_seuil_de_200_caracteres_dit_ce_qui_manque(self):
        r = self.client.post("/api/generer", json={"texte": "trop court"})
        self.assertEqual(r.status_code, 422)
        self.assertIn("190 caractères", r.json()["detail"])

    def test_linkedin_est_refuse_avant_tout_appel_reseau(self):
        """Ses conditions interdisent la lecture automatisee. Le refus doit
        partir du code, sans qu'une seule requete soit emise."""
        r = self.client.post("/api/veille/ajouter",
                             json={"url": "https://www.linkedin.com/jobs/view/123456"})
        self.assertEqual(r.status_code, 422)
        self.assertIn("linkedin", r.json()["detail"].lower())


class CleExtension(Socle):
    """Le troisieme secret : ni mot de passe, ni session."""

    def test_elle_ne_se_demande_que_depuis_qandi(self):
        """Un cookie ignore le port, et samesite raisonne en SITE : 127.0.0.1:3000
        et 127.0.0.1:8765 sont le meme site. Sec-Fetch-Site vaut « same-origin »
        port compris, et une page ne peut pas le falsifier."""
        for entete, attendu in (({}, 403),
                                ({"Sec-Fetch-Site": "same-site"}, 403),
                                ({"Sec-Fetch-Site": "cross-site"}, 403),
                                ({"Sec-Fetch-Site": "same-origin"}, 200)):
            with self.subTest(entete=entete):
                r = self.client.post("/api/extension/cle", headers=entete)
                self.assertEqual(r.status_code, attendu)

    def test_elle_reste_derriere_la_session(self):
        nu = self.client.__class__(self.web.app)
        r = nu.post("/api/extension/cle", headers={"Sec-Fetch-Site": "same-origin"})
        self.assertEqual(r.status_code, 401)

    def test_la_base_n_en_garde_que_l_empreinte(self):
        """Une cle stockee en clair est un mot de passe stocke en clair sous un
        autre nom."""
        cle = self.client.post("/api/extension/cle",
                               headers={"Sec-Fetch-Site": "same-origin"}).json()["cle"]
        profil = [p for p in self.base.tables["profil"]
                  if p["utilisateur"] == self.alice.utilisateur][0]
        self.assertNotIn(cle, str(profil))
        self.assertRegex(profil["cle_extension_empreinte"], r"^[0-9a-f]{64}$")

    def test_elle_met_en_file_pour_son_proprietaire_et_pas_un_autre(self):
        travail = self._file()
        cle = self.client.post("/api/extension/cle",
                               headers={"Sec-Fetch-Site": "same-origin"}).json()["cle"]
        nu = self.client.__class__(self.web.app)
        r = nu.post("/api/generer", headers={"X-Qandi-Cle": cle},
                    json={"texte": "o" * 240, "url": "https://x.test/ext",
                          "titre": "Capture depuis l’extension"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(
            [a["libelle"] for a in travail.instantane(self.bob.utilisateur)["attente"]], [])
        self.assertIn("Capture depuis l’extension",
                      [a["libelle"] for a in travail.instantane(self.alice.utilisateur)["attente"]])

    def test_une_cle_inconnue_est_refusee(self):
        nu = self.client.__class__(self.web.app)
        r = nu.post("/api/generer", headers={"X-Qandi-Cle": "qandi_pas-la-bonne"},
                    json={"texte": "o" * 240})
        self.assertEqual(r.status_code, 401)

    def test_la_revoquer_la_rend_inutilisable(self):
        """Une seule cle vive par compte, et la revoquer ne deconnecte aucun
        onglet : c'est tout l'interet d'un secret separe."""
        cle = self.client.post("/api/extension/cle",
                               headers={"Sec-Fetch-Site": "same-origin"}).json()["cle"]
        self.client.post("/api/extension/revoquer", headers={"Sec-Fetch-Site": "same-origin"})
        nu = self.client.__class__(self.web.app)
        r = nu.post("/api/generer", headers={"X-Qandi-Cle": cle},
                    json={"texte": "o" * 240})
        self.assertEqual(r.status_code, 401)
        self.assertEqual(self.client.get("/suivre").status_code, 200)

    def test_en_refaire_une_invalide_la_precedente(self):
        entete = {"Sec-Fetch-Site": "same-origin"}
        vieille = self.client.post("/api/extension/cle", headers=entete).json()["cle"]
        neuve = self.client.post("/api/extension/cle", headers=entete).json()["cle"]
        self.assertNotEqual(vieille, neuve)
        self.assertIsNone(self.comptes.resoudre_cle(vieille))
        self.assertEqual(self.comptes.resoudre_cle(neuve), self.alice.utilisateur)

    def _file(self):
        from cvgen.web.file import file as travail

        avant = (list(travail.attente), travail.compteur)

        def rendre():
            with travail.verrou:
                travail.attente, travail.compteur = avant
            while not travail.jobs.empty():
                travail.jobs.get_nowait()
                travail.jobs.task_done()

        self.addCleanup(rendre)
        return travail


class Bienvenue(Socle):
    """La premiere connexion : ce qui est bloque, et ce qui ne l'est pas."""

    def setUp(self):
        super().setUp()
        # Un troisieme compte, tout neuf : il n'a rien fait.
        self.neuf = self.comptes.inscrire("neuf@exemple.test", "motdepasse-neuf")
        self.vierge = self.client.__class__(self.web.app)
        self.vierge.cookies.set(self.web.COOKIE, self.neuf.id)

    def test_un_compte_neuf_est_envoye_au_parcours(self):
        """Un tableau de bord sans profil ne montre rien, ne genere rien, et
        n'explique pas pourquoi : « Trouver » rend une liste vide qui ressemble
        a « aucune offre ne correspond »."""
        for chemin in ("/accueil", "/trouver", "/suivre"):
            with self.subTest(ecran=chemin):
                r = self.vierge.get(chemin, headers={"accept": "text/html"},
                                    follow_redirects=False)
                self.assertEqual(r.status_code, 303)
                self.assertEqual(r.headers["location"], "/bienvenue")

    def test_reglages_et_profil_restent_atteignables(self):
        """Ce sont les deux ecrans qui servent justement a completer un profil
        incomplet : les fermer enfermerait la personne dehors."""
        for chemin in ("/reglages", "/profil", "/bienvenue"):
            with self.subTest(ecran=chemin):
                self.assertEqual(self.vierge.get(chemin).status_code, 200, chemin)

    def test_un_client_json_recoit_un_code_et_pas_une_page(self):
        """Le detour s'exprime en 303 pour un navigateur et en 409 pour du code.
        Une extension qui suivrait la redirection recevrait du HTML la ou elle
        attend du JSON, et echouerait sur une erreur d'analyse."""
        r = self.vierge.get("/suivre", headers={"accept": "application/json"},
                            follow_redirects=False)
        self.assertEqual(r.status_code, 409)
        self.assertTrue(r.json().get("bienvenue"))

    def test_les_compteurs_repondent_meme_avant_le_parcours(self):
        """`/api/etat` n'est pas garde : il rend des zeros, ce qui est vrai. Le
        garder ferait echouer l'en-tete de la page de bienvenue elle-meme."""
        r = self.vierge.get("/api/etat")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["comptes"]["total"], 0)

    def test_qui_a_fini_ne_repasse_pas_par_la(self):
        self.assertEqual(self.client.get("/suivre").status_code, 200)
        r = self.client.get("/accueil", follow_redirects=False)
        self.assertEqual(r.status_code, 200)

    # -------------------------------------------------------- les etapes

    def test_l_identite_ouvre_l_etape_suivante(self):
        r = self.vierge.post("/api/bienvenue/identite", json={
            "nom": "Camille Durand", "titre": "Alternance data",
            "localisation": "Paris", "courriel": "camille@exemple.test",
            "liens": ["https://linkedin.com/in/camille", "https://github.com/camille"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["etape"], "cv")

        profil = [p for p in self.base.tables["profil"]
                  if p["utilisateur"] == self.neuf.utilisateur][0]
        self.assertEqual(profil["nom"], "Camille Durand")
        # Le lien est reconnu par son domaine, pas par l'ordre de saisie.
        self.assertEqual(profil["contenu"]["profile"]["linkedin"],
                         "https://linkedin.com/in/camille")
        self.assertEqual(profil["contenu"]["profile"]["github"],
                         "https://github.com/camille")

    def test_sans_nom_le_parcours_refuse(self):
        """C'est le seul champ dont l'absence rend le CV impossible."""
        r = self.vierge.post("/api/bienvenue/identite", json={"nom": "  "})
        self.assertEqual(r.status_code, 422)
        self.assertIn("nom", r.json()["detail"])

    def test_une_etape_inventee_est_refusee(self):
        r = self.vierge.post("/api/bienvenue/etape", json={"etape": "youpi"})
        self.assertEqual(r.status_code, 422)

    def test_chaque_etape_est_sautable_jusqu_au_bout(self):
        """« Passage oblige, chaque etape sautable » : quatre clics doivent
        suffire a atteindre le tableau de bord."""
        self.vierge.post("/api/bienvenue/identite", json={"nom": "Camille"})
        self.vierge.post("/api/bienvenue/etape", json={"etape": "discussion"})
        self.vierge.post("/api/bienvenue/etape", json={"etape": "cible"})
        r = self.vierge.post("/api/bienvenue/cible", json={"role": "Data Engineer"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["etape"], "fini")
        self.assertEqual(self.vierge.get("/suivre").status_code, 200)

    def test_la_cible_sans_role_est_refusee(self):
        r = self.vierge.post("/api/bienvenue/cible", json={"role": ""})
        self.assertEqual(r.status_code, 422)

    def test_la_cible_ecrite_totalise_cent(self):
        """Sans ca, un 70 chez l'un ne vaut pas un 70 chez l'autre, et le
        classement des offres ne veut plus rien dire."""
        self.vierge.post("/api/bienvenue/cible",
                         json={"role": "Forward Deployed Engineer",
                               "titres": ["data analyst", "analyste IA"],
                               "lieu": "Île-de-France"})
        profil = [p for p in self.base.tables["profil"]
                  if p["utilisateur"] == self.neuf.utilisateur][0]
        cible = profil["cible"]
        self.assertEqual(cible["role"], "Forward Deployed Engineer")
        self.assertEqual(sum(c["poids"] for c in cible["criteres"]), 100)
        # Les intitules vises deviennent les requetes de la veille.
        self.assertEqual(profil["contenu"]["veille"]["titres_recherches"],
                         ["data analyst", "analyste IA"])

    # ---------------------------------------------------- les questions

    def test_repondre_a_la_question_d_un_autre_ne_fait_rien(self):
        from cvgen.app import bienvenue, espace

        with espace.sous(self.alice.utilisateur, self.comptes.client(self.alice)):
            bienvenue.ouvrir_questions(["Raconte une mission chez Marbre."], "essai")
        sienne = self.base.tables["question"][0]["id"]

        r = self.vierge.post("/api/questions/repondre",
                             json={"id": sienne, "texte": "je réponds à la place"})
        self.assertEqual(r.status_code, 422)
        self.assertIsNone(self.base.tables["question"][0].get("reponse"))

    def test_je_ne_sais_pas_ferme_la_question_sans_mentir(self):
        """Sans ce geste, une question sans reponse revient a chaque tour, et la
        seule facon d'avancer est d'inventer quelque chose."""
        from cvgen.app import bienvenue, espace

        with espace.sous(self.neuf.utilisateur, self.comptes.client(self.neuf)):
            bienvenue.ouvrir_questions(["Quelle a été ta plus grosse mission ?"], "essai")
            ouvertes = bienvenue.questions_ouvertes()
            self.assertEqual(len(ouvertes), 1)

            r = self.vierge.post("/api/questions/repondre",
                                 json={"id": ouvertes[0]["id"], "texte": "  "})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(bienvenue.questions_ouvertes(), [])

    def test_on_peut_repondre_aux_questions_depuis_le_profil(self):
        """99 questions attendaient en base et rien dans l'interface n'en
        traitait une seule. Elles naissent a chaque generation, pas seulement au
        premier jour : les loger dans l'ecran de bienvenue revenait a dire qu'on
        n'y repond qu'une fois."""
        from cvgen.app import bienvenue, espace

        with espace.sous(self.alice.utilisateur, self.comptes.client(self.alice)):
            bienvenue.ouvrir_questions(["Raconte ta mission chez Marbre."], "essai")
            ouverte = bienvenue.questions_ouvertes()[0]

        page = self.client.get("/profil")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Raconte ta mission chez Marbre.", page.text)
        self.assertIn(ouverte["id"], page.text, "la question doit porter son identifiant")
        self.assertIn("data-agir=\"repondre\"", page.text)

        r = self.client.post("/api/questions/repondre",
                             json={"id": ouverte["id"], "texte": "Trois mois, seul."})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["restantes"], 0)

    def test_les_questions_d_un_autre_ne_s_affichent_pas(self):
        from cvgen.app import bienvenue, espace

        with espace.sous(self.bob.utilisateur, self.comptes.client(self.bob)):
            bienvenue.ouvrir_questions(["Question tres privee de Bob."], "essai")
        self.assertNotIn("Question tres privee de Bob.", self.client.get("/profil").text)

    def test_une_question_nee_d_une_offre_s_affiche_aussi(self):
        """Elles sont 34 en base, genre `offre`, nees des generations. Les
        filtrer sur le seul genre `profil` en cachait les deux tiers."""
        from cvgen.app import espace

        with espace.sous(self.alice.utilisateur, self.comptes.client(self.alice)):
            espace.base().table("question").insert({
                "utilisateur": self.alice.utilisateur, "genre": "offre",
                "texte": "Quel volume de dossiers traitais-tu par mois ?",
                "sujet": "generation"}).execute()
        self.assertIn("Quel volume de dossiers", self.client.get("/profil").text)

    def test_la_visite_se_declenche_a_la_premiere_arrivee(self):
        """C'est le seul ecran d'ou les quatre espaces sont visibles a la fois."""
        self.assertIn("/static/visite.js", self.client.get("/accueil").text)

    def test_la_visite_ne_se_montre_qu_une_fois(self):
        from cvgen.app import bienvenue, espace

        self.assertEqual(self.client.post("/api/bienvenue/visite").status_code, 200)
        with espace.sous(self.alice.utilisateur, self.comptes.client(self.alice)):
            self.assertTrue(bienvenue.etat()["visite_faite"])
        self.assertNotIn("/static/visite.js", self.client.get("/accueil").text)


if __name__ == "__main__":
    unittest.main()
