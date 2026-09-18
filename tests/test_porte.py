"""Le compte tient comme un SaaS : la page publique, le mot de passe oublie,
la confirmation par courriel, la session expiree, « Mon compte », le pied et
les pages legales, le 404.

CE QUE CES TESTS PROUVENT, ET LA REGLE QUI LES TIENT. Aucune reponse de la
porte ne dit si une adresse a un compte : /oublie, /creer et le renvoi du
courriel rendent le meme statut et le meme corps pour une adresse connue et
une inconnue, et c'est compare a l'octet pres. Le jeton d'un lien de courriel
ne va ni dans une page ni dans un cookie. Un 401 avec un cookie mort dit
« expiree », et le JavaScript n'a qu'un seul endroit qui le traite.

Meme socle que test_web : une fausse Supabase qui applique le RLS, deux
comptes qui ont fini leur parcours, et `FauxComptes`, dont seules les
coutures reseau sont doublees — `inscrire`, `entrer`, `oublier`,
`reinitialiser`, `confirmer`, `changer_mot_de_passe` sont le vrai code.
"""
import re
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_web import Socle                                 # noqa: E402

from cvgen.app import comptes as _comptes                  # noqa: E402

RACINE = Path(__file__).resolve().parent.parent
STATIC = RACINE / "cvgen" / "web" / "static"
GABARITS = RACINE / "cvgen" / "web" / "templates"

PAGE = {"accept": "text/html"}
DEPUIS_QANDI = {"Sec-Fetch-Site": "same-origin"}
JSON = {"accept": "application/json"}


class SocleDeLaPorte(Socle):
    def setUp(self):
        super().setUp()
        self.nu = self.client.__class__(self.web.app)

    def _page(self, chemin, client=None, **kw):
        return (client or self.nu).get(chemin, headers=PAGE, follow_redirects=False, **kw)

    def _neuf(self):
        """Un compte qui n'a pas fait son parcours, et son client."""
        session = self.comptes.inscrire("neuf@exemple.test", "motdepasse-neuf")
        client = self.client.__class__(self.web.app)
        client.cookies.set(self.web.COOKIE, session.id)
        return session, client

    def _ligne_session(self, session):
        return next(l for l in self.base.tables["session"] if l["empreinte"] == session.empreinte)


# ============================================================ la page publique


class PagePublique(SocleDeLaPorte):
    def test_la_racine_anonyme_rend_la_page_publique_et_pas_une_redirection(self):
        r = self._page("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn('href="/creer"', r.text)
        self.assertIn('href="/entrer"', r.text)
        self.assertIn("Créer un compte", r.text)
        self.assertIn("Il n’invente jamais rien sur toi", r.text)
        # Les trois blocs de la promesse, et la ligne sur les donnees.
        for mot in ("Une offre → un CV", "Deux notes", "Un suivi", "Anthropic"):
            self.assertIn(mot, r.text)
        # Pas de prix tant que l'abonnement n'existe pas dans le code.
        self.assertNotIn("€", r.text)
        self.assertNotIn("par mois", r.text)
        self.assertIn('class="pied"', r.text)

    def test_la_racine_connectee_envoie_a_l_accueil_ou_au_parcours(self):
        r = self._page("/", self.client)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/accueil")
        _, neuf = self._neuf()
        r = self._page("/", neuf)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/bienvenue")

    def test_creer_connecte_est_renvoye_comme_entrer(self):
        self.assertEqual(self._page("/creer", self.client).status_code, 303)
        self.assertEqual(self._page("/entrer", self.client).status_code, 303)
        self.assertEqual(self._page("/creer").status_code, 200)

    def test_la_porte_en_mode_entrer_a_une_ligne_de_contexte_et_le_lien_oublie(self):
        page = self._page("/entrer").text
        self.assertIn("ce que c’est, en une page", page)
        self.assertIn('href="/"', page)
        self.assertIn('href="/oublie"', page)
        self.assertIn("Mot de passe oublié", page)

    def test_creer_porte_la_phrase_des_conditions_sous_le_bouton(self):
        page = self._page("/creer").text
        self.assertIn("En créant un compte, tu acceptes", page)
        self.assertIn('href="/conditions"', page)
        self.assertIn('href="/confidentialite"', page)
        # Pas de case a cocher (decision produit) : une phrase.
        self.assertNotIn('type="checkbox"', page)

    def test_la_marque_est_un_lien(self):
        self.assertIn('<a class="marque" href="/accueil">', self._page("/suivre", self.client).text)
        self.assertIn('<a class="marque" href="/">', self._page("/entrer").text)


# ========================================================= mot de passe oublie


class MotDePasseOublie(SocleDeLaPorte):
    def test_oublie_rend_la_meme_page_pour_une_adresse_connue_et_une_inconnue(self):
        connu = self.nu.post("/oublie", data={"courriel": "alice@exemple.test"}, headers=PAGE)
        inconnu = self.nu.post("/oublie", data={"courriel": "personne@exemple.test"}, headers=PAGE)
        self.assertEqual(connu.status_code, 200)
        self.assertEqual(connu.status_code, inconnu.status_code)
        self.assertEqual(connu.text, inconnu.text, "le corps est identique a l'octet pres")
        self.assertIn(self.web.ATTENTE_OUBLI, connu.text)
        self.assertIn('class="seuil-page__attente"', connu.text)
        self.assertNotIn('class="seuil-page__refus"', connu.text)
        # Et pourtant, seul le compte connu a recu quelque chose.
        self.assertEqual(self.comptes.reinitialisations, ["alice@exemple.test"])

    def test_oublie_a_sa_page_et_son_lien_depuis_l_entree(self):
        page = self._page("/oublie").text
        self.assertEqual(self._page("/oublie").status_code, 200)
        self.assertIn('action="/oublie"', page)
        self.assertIn('name="courriel"', page)
        self.assertNotIn('name="motdepasse"', page)

    def test_reinitialiser_change_le_mot_de_passe_ouvre_la_session_et_ferme_les_autres(self):
        jeton = self.comptes.jeton_pour("alice@exemple.test", "recovery")
        lien = f"/reinitialiser?token_hash={jeton}&type=recovery"

        page = self._page(lien)
        self.assertEqual(page.status_code, 200)
        self.assertIn("Nouveau mot de passe", page.text)
        # LE JETON NE VA NULLE PART : ni dans la page, ni dans un en-tete.
        self.assertNotIn(jeton, page.text)
        self.assertNotIn(jeton, " ".join(f"{c}: {v}" for c, v in page.headers.items()))
        self.assertIn('action=""', page.text, "le formulaire poste sur l'URL du lien")
        # Ouvrir le lien ne consomme rien : seul le POST le fait.
        self.assertIn(jeton, self.comptes.jetons)

        r = self.nu.post(f"/reinitialiser?token_hash={jeton}",
                         data={"motdepasse": "nouveau-mot-de-passe"},
                         headers=PAGE, follow_redirects=False)
        self.assertEqual(r.status_code, 303, r.text)
        self.assertIn(self.web.COOKIE, r.cookies)
        self.assertNotIn(jeton, r.headers.get("set-cookie", ""))
        self.assertEqual(self.nu.get("/api/etat").status_code, 200, "la session est ouverte")

        # L'ancien mot de passe ne vaut plus, le nouveau si.
        autre = self.client.__class__(self.web.app)
        ancien = autre.post("/entrer", data={"courriel": "alice@exemple.test",
                                             "motdepasse": "motdepasse-alice"})
        self.assertEqual(ancien.status_code, 401)
        nouveau = autre.post("/entrer", data={"courriel": "alice@exemple.test",
                                              "motdepasse": "nouveau-mot-de-passe"},
                             follow_redirects=False)
        self.assertEqual(nouveau.status_code, 303)
        # La session d'avant (celle du socle) est tombee : un mot de passe
        # qu'on reinitialise est un mot de passe qu'on croit compromis.
        self.assertEqual(self.client.get("/api/etat").status_code, 401)
        self.assertNotIn(jeton, self.comptes.jetons, "consomme")

    def test_reinitialiser_verifie_la_longueur_avant_de_consommer_le_jeton(self):
        jeton = self.comptes.jeton_pour("alice@exemple.test", "recovery")
        r = self.nu.post(f"/reinitialiser?token_hash={jeton}", data={"motdepasse": "court"},
                         headers=PAGE, follow_redirects=False)
        self.assertEqual(r.status_code, 400)
        self.assertIn(_comptes.MOT_DE_PASSE_COURT, r.text)
        self.assertNotIn(self.web.COOKIE, r.cookies)
        self.assertIn(jeton, self.comptes.jetons, "le jeton n'a pas ete grille")
        self.assertEqual(self.comptes._identites["alice@exemple.test"][1], "motdepasse-alice")

    def test_un_jeton_inconnu_ou_rejoue_rend_la_porte_sans_cookie(self):
        r = self.nu.post("/reinitialiser?token_hash=jeton-inconnu-XYZ",
                         data={"motdepasse": "nouveau-mot-de-passe"},
                         headers=PAGE, follow_redirects=False)
        self.assertEqual(r.status_code, 400)
        self.assertIn(_comptes.LIEN_PERIME, r.text)
        self.assertNotIn(self.web.COOKIE, r.cookies)
        self.assertNotIn("jeton-inconnu-XYZ", r.text)
        # Sans type recovery, ou sans jeton, la page ne s'ouvre pas.
        self.assertEqual(self._page("/reinitialiser").status_code, 400)
        self.assertEqual(self._page("/reinitialiser?token_hash=x&type=signup").status_code, 400)


# ==================================================== confirmation par courriel


class ConfirmationParCourriel(SocleDeLaPorte):
    def setUp(self):
        super().setUp()
        self.comptes.confirmation = True

    def _creer(self, courriel, client=None):
        return (client or self.nu).post("/creer", data={"courriel": courriel,
                                                        "motdepasse": "motdepasse-neuf"},
                                        headers=PAGE, follow_redirects=False)

    def test_une_inscription_a_confirmer_est_un_succes_en_moutarde(self):
        r = self._creer("neuf@exemple.test")
        self.assertEqual(r.status_code, 200, "un succes, pas un refus")
        self.assertIn("bandeau--moutarde", r.text)
        self.assertNotIn('class="seuil-page__refus"', r.text)
        self.assertIn("neuf@exemple.test", r.text, "l'adresse est rappelee")
        self.assertIn("Renvoyer le courriel", r.text)
        self.assertIn('action="/confirmer/renvoyer"', r.text)
        self.assertNotIn(self.web.COOKIE, r.cookies, "personne n'entre avant le courriel")
        self.assertIn("neuf@exemple.test", self.comptes.non_confirmees)

    def test_une_adresse_deja_inscrite_recoit_la_meme_page_qu_une_inscription(self):
        """Miroir de `test_un_mot_de_passe_faux_ne_dit_pas_si_le_compte_existe`
        pour /creer : la page de creation ne peut pas dire ce que la page
        d'entree refuse de dire."""
        connue = self._creer("alice@exemple.test")
        neuve = self._creer("neuve@exemple.test")
        self.assertEqual(connue.status_code, neuve.status_code)
        self.assertEqual(connue.text.replace("alice@exemple.test", "X"),
                         neuve.text.replace("neuve@exemple.test", "X"))
        self.assertNotIn("existe", connue.text.lower())
        self.assertNotIn("déjà un compte", connue.text)
        self.assertEqual(self.comptes._identites["alice@exemple.test"][1], "motdepasse-alice",
                         "le compte d'Alice n'a pas bouge")

    def test_sans_confirmation_une_adresse_deja_inscrite_ne_fuit_pas_non_plus(self):
        self.comptes.confirmation = False
        r = self._creer("alice@exemple.test")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('class="seuil-page__refus"', r.text)
        self.assertNotIn("existe", r.text.lower())
        self.assertIn("Si cette adresse n’a pas encore de compte", r.text)
        self.assertNotIn(self.web.COOKIE, r.cookies)

    def test_le_lien_du_courriel_ouvre_la_session_et_l_entree_le_disait(self):
        self._creer("neuf@exemple.test")
        jeton = next(j for j, (genre, c, _) in self.comptes.jetons.items()
                     if genre == "signup" and c == "neuf@exemple.test")

        # Avant le lien : « Email not confirmed », dit en francais.
        r = self.nu.post("/entrer", data={"courriel": "neuf@exemple.test",
                                          "motdepasse": "motdepasse-neuf"}, headers=PAGE)
        self.assertEqual(r.status_code, 401)
        self.assertIn(_comptes.NON_CONFIRMEE, r.text)

        r = self._page(f"/confirme?token_hash={jeton}&type=signup")
        self.assertEqual(r.status_code, 303, r.text)
        self.assertEqual(r.headers["location"], "/bienvenue")
        self.assertIn(self.web.COOKIE, r.cookies)
        self.assertNotIn(jeton, r.headers.get("set-cookie", ""))
        self.assertEqual(self.nu.get("/api/etat").status_code, 200)
        self.assertNotIn("neuf@exemple.test", self.comptes.non_confirmees)

        # Rejoue, le lien ne vaut plus rien : la porte, sans cookie.
        autre = self.client.__class__(self.web.app)
        r = self._page(f"/confirme?token_hash={jeton}&type=signup", autre)
        self.assertEqual(r.status_code, 400)
        self.assertIn(_comptes.LIEN_PERIME, r.text)
        self.assertNotIn(self.web.COOKIE, r.cookies)

    def test_un_type_inconnu_n_atteint_jamais_verify_otp(self):
        self._creer("neuf@exemple.test")
        jeton = next(iter(self.comptes.jetons))
        self.comptes.gotrue.clear()
        for genre in ("magiclink", "", "sms"):
            with self.subTest(genre=genre):
                r = self._page(f"/confirme?token_hash={jeton}&type={genre}")
                self.assertEqual(r.status_code, 400)
                self.assertNotIn(self.web.COOKIE, r.cookies)
        self.assertEqual(self.comptes.gotrue, [])
        self.assertIn(jeton, self.comptes.jetons)

    def test_renvoyer_rend_la_meme_page_que_l_adresse_attende_ou_non(self):
        self._creer("neuf@exemple.test")
        attend = self.nu.post("/confirmer/renvoyer", data={"courriel": "neuf@exemple.test"},
                              headers=PAGE)
        confirmee = self.nu.post("/confirmer/renvoyer", data={"courriel": "alice@exemple.test"},
                                 headers=PAGE)
        self.assertEqual(attend.status_code, 200)
        self.assertEqual(attend.status_code, confirmee.status_code)
        self.assertEqual(attend.text.replace("neuf@exemple.test", "X"),
                         confirmee.text.replace("alice@exemple.test", "X"))
        self.assertIn(self.web.ATTENTE_RENVOI, attend.text)
        self.assertEqual(self.comptes.renvois, ["neuf@exemple.test"])


# ============================================================ session expiree


class SessionExpiree(SocleDeLaPorte):
    def test_un_cookie_mort_est_envoye_a_entrer_avec_la_raison(self):
        mort = self.client.__class__(self.web.app)
        mort.cookies.set(self.web.COOKIE, "un-identifiant-qui-ne-vaut-plus-rien")
        r = mort.get("/suivre", headers=PAGE, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/entrer?raison=expiree")
        # Le cookie mort part avec la redirection : la phrase se lit une fois,
        # pas a chaque page protegee jusqu'a la prochaine entree.
        biscuit = r.headers.get("set-cookie", "")
        self.assertIn(self.web.COOKIE + "=", biscuit)
        self.assertIn("max-age=0", biscuit.lower())
        self.assertIn("path=/", biscuit.lower())
        # Sans cookie du tout : l'entree, sans mot — personne n'a rien perdu.
        r = self.nu.get("/suivre", headers=PAGE, follow_redirects=False)
        self.assertEqual(r.headers["location"], "/entrer")
        # Une API garde son 401 JSON, et le chemin d'origine n'est jamais dans l'URL.
        self.assertEqual(mort.get("/api/etat").status_code, 401)
        self.assertNotIn("suivre", r.headers["location"])

    def test_la_page_d_entree_dit_la_phrase_en_moutarde(self):
        r = self._page("/entrer?raison=expiree")
        self.assertEqual(r.status_code, 200)
        self.assertIn(self.web.SESSION_EXPIREE, r.text)
        self.assertIn('class="seuil-page__attente"', r.text)
        self.assertNotIn('class="seuil-page__refus"', r.text)
        # Un lien retape : la page, sans le mot, pas un 422.
        r = self._page("/entrer?raison=x")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn(self.web.SESSION_EXPIREE, r.text)

    def test_un_seul_endroit_javascript_traite_le_401(self):
        atelier = (STATIC / "atelier.js").read_text(encoding="utf-8")
        self.assertIn("window.Atelier.sur401 = sur401", atelier)
        self.assertIn('location.assign("/entrer?raison=expiree")', atelier)
        for script in sorted(STATIC.glob("*.js")):
            if script.name == "atelier.js":
                continue
            source = script.read_text(encoding="utf-8")
            if "fetch(" not in source:
                continue
            with self.subTest(script=script.name):
                self.assertIn("Atelier.sur401", source, "chaque fetch passe par atelier.js")
                self.assertNotIn("raison=expiree", source, "et nulle part ailleurs")
        # atelier.js est charge avant tout script qui s'en sert, sur chaque page.
        for gabarit in ("base.html", "bienvenue.html"):
            page = (GABARITS / gabarit).read_text(encoding="utf-8")
            self.assertLess(page.find("/static/atelier.js"), page.find("{% block scripts")
                            if gabarit == "base.html" else page.find("/static/discussion.js"))

    def test_le_cookie_est_repose_quand_vue_le_vient_d_etre_reecrit(self):
        """La ligne gagne trente jours ; le cookie doit suivre, sinon le
        navigateur le jette au trente-et-unieme jour d'une visite quotidienne.
        Pour une route JSON comme pour une page : c'est un middleware."""
        for chemin, entetes in (("/api/etat", JSON), ("/suivre", PAGE)):
            with self.subTest(chemin=chemin):
                self._ligne_session(self.alice)["vue_le"] = _comptes._iso(time.time() - 10 * 60)
                r = self.client.get(chemin, headers=entetes)
                self.assertEqual(r.status_code, 200)
                biscuit = r.headers.get("set-cookie", "")
                self.assertIn(self.web.COOKIE + "=", biscuit)
                self.assertIn("max-age=" + str(_comptes.DUREE_SESSION), biscuit.lower())
                self.assertIn("httponly", biscuit.lower())
                self.assertNotIn(self.alice.jeton, biscuit)
                # La requete suivante, deux minutes plus tard : rien a re-poser.
                r = self.client.get(chemin, headers=entetes)
                self.assertNotIn(self.web.COOKIE + "=", r.headers.get("set-cookie", ""))


# ================================================================= mon compte


class MonCompte(SocleDeLaPorte):
    def _mdp(self, actuel, nouveau, entetes=DEPUIS_QANDI, client=None):
        return (client or self.client).post("/api/compte/mot-de-passe",
                                            json={"actuel": actuel, "nouveau": nouveau},
                                            headers=entetes)

    def _courriel(self, actuel, nouveau, entetes=DEPUIS_QANDI):
        return self.client.post("/api/compte/courriel",
                                json={"actuel": actuel, "nouveau": nouveau}, headers=entetes)

    def test_changer_le_mot_de_passe_exige_l_ancien_et_la_provenance(self):
        # Une autre session d'Alice, sur un autre navigateur.
        autre = self.comptes.entrer("alice@exemple.test", "motdepasse-alice")
        ailleurs = self.client.__class__(self.web.app)
        ailleurs.cookies.set(self.web.COOKIE, autre.id)

        self.assertEqual(self._mdp("faux", "nouveau-mot-de-passe").status_code, 403)
        self.assertEqual(self._mdp("", "nouveau-mot-de-passe").status_code, 403)
        self.assertEqual(self._mdp("motdepasse-alice", "nouveau-mot-de-passe",
                                   entetes={}).status_code, 403)
        self.assertEqual(self._mdp("motdepasse-alice", "court").status_code, 400)
        self.assertEqual(self.comptes._identites["alice@exemple.test"][1], "motdepasse-alice")
        self.assertEqual(ailleurs.get("/api/etat").status_code, 200, "rien n'a bouge")
        self.assertNotIn(("update_user", "password"), self.comptes.gotrue)

        ancien_rafraichir = self.alice.rafraichir
        r = self._mdp("motdepasse-alice", "nouveau-mot-de-passe")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"change": True})
        self.assertEqual(self.comptes._identites["alice@exemple.test"][1], "nouveau-mot-de-passe")
        # Celle-ci reste ; l'autre tombe, en base et dans le cache.
        self.assertEqual(self.client.get("/api/etat").status_code, 200)
        self.assertEqual(ailleurs.get("/api/etat").status_code, 401)
        self.assertEqual(self.autre.get("/api/etat").status_code, 200, "Bob n'a rien demande")
        # LA SESSION GOTRUE QUI A FAIT LE CHANGEMENT EST LA SEULE SURVIVANTE :
        # GoTrue a revoque les autres, dont celle de la ligne d'Alice. Elle
        # n'est pas refermee, elle est adoptee — objet et ligne.
        self.assertNotIn(("sign_out", "local"), self.comptes.gotrue)
        self.assertIn(ancien_rafraichir, self.comptes.revoques)
        session = self.comptes.reprendre(self.alice.id)
        self.assertNotEqual(session.rafraichir, ancien_rafraichir)
        self.assertNotIn(session.rafraichir, self.comptes.revoques)
        self.assertEqual(self._ligne_session(self.alice)["rafraichir"], session.rafraichir)

        nu = self.client.__class__(self.web.app)
        self.assertEqual(nu.post("/entrer", data={"courriel": "alice@exemple.test",
                                                  "motdepasse": "motdepasse-alice"}).status_code, 401)
        self.assertEqual(nu.post("/entrer", data={"courriel": "alice@exemple.test",
                                                  "motdepasse": "nouveau-mot-de-passe"},
                                 follow_redirects=False).status_code, 303)

    def test_la_session_courante_survit_au_changement_de_mot_de_passe_au_dela_du_jwt(self):
        """Le scenario constate contre la vraie instance : « Tes autres
        sessions sont fermees ; celle-ci continue », puis, moins d'une heure
        apres, « ta session a expire » — parce que GoTrue avait revoque le
        jeton de rafraichissement de la ligne et que le JWT seul la tenait.
        Ici le JWT arrive sous la marge apres le changement : le
        renouvellement doit passer, avec le jeton adopte."""
        self.assertEqual(self._mdp("motdepasse-alice", "nouveau-mot-de-passe").status_code, 200)
        # La ligne fait foi : `reprendre` relit `expire_a` et renouvelle.
        self._ligne_session(self.alice)["expire_a"] = _comptes._iso(time.time() + 60)
        appels = self.comptes.rafraichis
        self.assertEqual(self.client.get("/api/etat").status_code, 200)
        self.assertEqual(self.comptes.rafraichis, appels + 1, "un renouvellement a eu lieu")
        self.assertIsNotNone(self._ligne_session(self.alice), "et la ligne est toujours la")
        self.assertEqual(self._page("/suivre", self.client).status_code, 200)

    def test_changer_l_adresse_passe_par_le_lien_et_reecrit_les_sessions(self):
        self.assertEqual(self._courriel("faux", "alice2@exemple.test").status_code, 403)
        # La meme garde que la suppression : sans Sec-Fetch-Site, refuse
        # avant tout — le bon mot de passe n'y change rien.
        self.assertEqual(self._courriel("motdepasse-alice", "alice2@exemple.test",
                                        entetes={}).status_code, 403)
        self.assertEqual(self._courriel("motdepasse-alice", "pas-une-adresse").status_code, 400)
        self.assertEqual(self._courriel("motdepasse-alice", "alice@exemple.test").status_code, 400)
        self.assertEqual(self.comptes.jetons, {})
        self.assertNotIn(("update_user", "email"), self.comptes.gotrue)

        r = self._courriel("motdepasse-alice", "alice2@exemple.test")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"envoye": True})
        # Rien n'a change avant le lien.
        self.assertEqual(self.comptes.reprendre(self.alice.id).courriel, "alice@exemple.test")
        jeton = next(j for j, (genre, _, _) in self.comptes.jetons.items() if genre == "email_change")

        # Une adresse deja prise : la meme reponse.
        pris = self._courriel("motdepasse-alice", "bob@exemple.test")
        self.assertEqual((pris.status_code, pris.json()), (r.status_code, r.json()))

        r = self._page(f"/confirme?token_hash={jeton}&type=email_change")
        self.assertEqual(r.status_code, 303, r.text)
        # La session d'avant porte la nouvelle adresse : c'est elle que
        # `mot_de_passe_ok` presente a Supabase.
        session = self.comptes.reprendre(self.alice.id)
        self.assertEqual(session.courriel, "alice2@exemple.test")
        self.assertEqual(self._ligne_session(self.alice)["courriel"], "alice2@exemple.test")
        self.assertTrue(self.comptes.mot_de_passe_ok(session, "motdepasse-alice"))
        self.assertEqual(self.client.get("/api/etat").status_code, 200)
        self.assertIn("alice2@exemple.test", self._page("/suivre", self.client).text)

    def test_reglages_porte_mon_compte_au_dessus_de_la_suppression(self):
        page = self._page("/reglages", self.client).text
        self.assertLess(page.index('id="t-moncompte"'), page.index('id="t-compte"'))
        for ident in ("mdp-actuel", "mdp-nouveau", "mdp-changer", "courriel-nouveau",
                      "courriel-mdp", "courriel-changer"):
            self.assertIn(f'id="{ident}"', page)
        self.assertIn('id="mdp-changer" disabled', page)
        self.assertIn('autocomplete="new-password"', page)
        self.assertIn('src="/static/compte.js"', page)
        source = (STATIC / "compte.js").read_text(encoding="utf-8")
        for route in ("/api/compte/mot-de-passe", "/api/compte/courriel", "/api/compte/supprimer"):
            self.assertIn(route, source)


# =========================================================== le pied, les pages


class PiedEtPagesLegales(SocleDeLaPorte):
    def test_le_pied_est_sur_chaque_page(self):
        _, neuf = self._neuf()
        pages = [self._page("/suivre", self.client), self._page("/reglages", self.client),
                 self._page("/bienvenue", neuf), self._page("/entrer"), self._page("/creer"),
                 self._page("/"), self._page("/aide"), self._page("/mentions")]
        for r in pages:
            with self.subTest(url=str(r.url)):
                self.assertEqual(r.status_code, 200)
                self.assertIn('class="pied"', r.text)
                for lien in ("/aide", "/confidentialite", "/conditions", "/mentions"):
                    self.assertIn(f'href="{lien}"', r.text)

    def test_le_contact_n_apparait_que_s_il_est_configure(self):
        avant = self.web.config.contact
        try:
            self.web.config.contact = ""
            self.assertNotIn("mailto:", self._page("/entrer").text)
            self.assertIn("[Contact]", self._page("/mentions").text)
            self.web.config.contact = "bonjour@exemple.test"
            self.assertIn('href="mailto:bonjour@exemple.test"', self._page("/entrer").text)
            self.assertIn('href="mailto:bonjour@exemple.test"', self._page("/suivre", self.client).text)
            self.assertNotIn("[Contact]", self._page("/mentions").text)
        finally:
            self.web.config.contact = avant

    def test_les_pages_legales_se_lisent_sans_session_et_disent_ce_que_le_code_fait(self):
        for chemin in ("/aide", "/confidentialite", "/conditions", "/mentions"):
            with self.subTest(chemin=chemin):
                r = self._page(chemin)
                self.assertEqual(r.status_code, 200)
                self.assertIn('class="chantier"', r.text)
        confidentialite = self._page("/confidentialite").text
        for fait in ("Anthropic", "France Travail", "Supabase", "120", "trente jours",
                     "qandi_session", "servies par Qandi"):
            self.assertIn(fait, confidentialite)
        # Les polices sont auto-hebergees : la page ne nomme plus Google.
        self.assertNotIn("Google Fonts", confidentialite)
        # Ce que seul l'auteur sait reste entre crochets, en terre.
        for crochet in ("[Éditeur", "[Région du projet Supabase]"):
            self.assertIn(crochet, confidentialite)
        self.assertRegex(confidentialite, r'class="a-remplir">\[Éditeur')
        mentions = self._page("/mentions").text
        for crochet in ("[Éditeur", "[Hébergeur", "[Région du projet Supabase]"):
            self.assertIn(crochet, mentions)
        conditions = self._page("/conditions").text
        self.assertNotIn("€", conditions, "pas de prix tant que l'abonnement n'existe pas")
        self.assertIn("[Prix", conditions)
        aide = self._page("/aide").text
        for titre in ("Accueil", "Trouver", "Suivre", "Réglages", "Profil",
                      "Mot de passe oublié", "Supprimer mon compte"):
            self.assertIn(f"<h2>{titre}</h2>", aide)
        # Ce que la page ne dit pas parce que le code ne le fait pas : le CV
        # ne va « qu'au modele et a ta boite » — pas « a rien d'autre », il
        # transite par le compte d'envoi de l'exploitant.
        self.assertIn("compte d’envoi de l’exploitant", confidentialite)
        self.assertIn("de rafraîchissement, ton adresse", confidentialite)
        self.assertNotIn("à rien d’autre", self._page("/").text)
        self.assertNotIn("arrivent les CV", conditions)

    def test_doctor_refuse_un_vault_obsidian_avec_une_adresse_publique(self):
        """La page Confidentialite dit que le CV ne part qu'au modele et a la
        boite de la personne. Un OBSIDIAN_VAULT renseigne en ligne ecrirait
        aussi le CV en clair dans le vault de l'exploitant : `doctor` le dit
        en KO, pour que la page reste vraie une fois en ligne."""
        import io
        import os
        from contextlib import contextmanager, redirect_stdout
        from types import SimpleNamespace

        from cvgen import __main__ as cli

        moi = self.alice.utilisateur

        @contextmanager
        def dans_le_compte(_args):
            with self.espace.sous(moi, self.base.client(moi)):
                self.espace.preparer()
                yield SimpleNamespace(utilisateur=moi)

        vrai_compte, vraie_config = cli._dans_le_compte, cli.load_config
        cli._dans_le_compte = dans_le_compte
        self.addCleanup(lambda: setattr(cli, "_dans_le_compte", vrai_compte))
        self.addCleanup(lambda: setattr(cli, "load_config", vraie_config))
        url_avant = os.environ.get("QANDI_URL")
        self.addCleanup(lambda: os.environ.update({"QANDI_URL": url_avant})
                        if url_avant is not None else os.environ.pop("QANDI_URL", None))

        cas = ((None, "", "[ok ] vault Obsidian : absent"),
               (None, r"C:\vault", "[ok ] vault Obsidian : en local, pour soi"),
               ("https://qandi.example", "", "[ok ] vault Obsidian : absent"),
               ("https://qandi.example", r"C:\vault", "[KO ] vault Obsidian : OBSIDIAN_VAULT"))
        for url, vault, attendu in cas:
            with self.subTest(url=url, vault=vault):
                if url is None:
                    os.environ.pop("QANDI_URL", None)
                else:
                    os.environ["QANDI_URL"] = url
                cli.load_config = lambda v=vault: type(vraie_config())(**{
                    **vraie_config().__dict__, "engine": "api", "api_key": "x",
                    "supabase_cle_service": "", "vault": v})
                sortie = io.StringIO()
                with redirect_stdout(sortie):
                    cli.cmd_doctor(SimpleNamespace(compte="", verbose=False))
                self.assertIn(attendu, sortie.getvalue())


# ================================================================== 404 et 500


class Introuvable(SocleDeLaPorte):
    def test_404_rend_une_page_a_un_navigateur_et_du_json_a_une_api(self):
        r = self._page("/nimportequoi")
        self.assertEqual(r.status_code, 404)
        self.assertIn("Cette page n’existe pas", r.text)
        self.assertIn('class="chantier"', r.text)
        self.assertIn('href="/accueil"', r.text)
        r = self.nu.get("/nimportequoi", headers=JSON)
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.headers["content-type"].split(";")[0], "application/json")
        self.assertIn("detail", r.json())
        # Une candidature qui n'existe pas (ou qui est a quelqu'un d'autre) :
        # la meme page, sans dire laquelle des deux.
        r = self._page("/debrief/inexistante", self.client)
        self.assertEqual(r.status_code, 404)
        self.assertIn("Cette page n’existe pas", r.text)

    def test_500_rend_une_page_sans_la_trace(self):
        def casse():
            raise RuntimeError("secret du serveur")

        vrai = self.web.suivi.load_entries
        self.web.suivi.load_entries = casse
        try:
            client = self.client.__class__(self.web.app, raise_server_exceptions=False)
            client.cookies.set(self.web.COOKIE, self.alice.id)
            r = client.get("/suivre", headers=PAGE)
            self.assertEqual(r.status_code, 500)
            self.assertTrue(r.headers["content-type"].startswith("text/html"))
            self.assertIn('class="chantier"', r.text)
            self.assertIn("n’a pas pu répondre", r.text)
            self.assertNotIn("secret du serveur", r.text)
            r = client.get("/suivre", headers=JSON)
            self.assertEqual(r.status_code, 500)
            self.assertTrue(r.headers["content-type"].startswith("application/json"))
            self.assertNotIn("secret du serveur", r.text)
            self.assertIn("detail", r.json())
        finally:
            self.web.suivi.load_entries = vrai


class LaPorteEnFrancais(unittest.TestCase):
    """Les phrases montrees portent accents, majuscule et point ; le double de
    test dit les memes que le vrai code."""

    def test_les_phrases_de_message_sont_accentuees(self):
        class Faux(Exception):
            def __init__(self, message):
                super().__init__(message)
                self.message = message

        for brut, attendu in (("Invalid login credentials", _comptes.REFUS_ENTREE),
                              ("Email not confirmed", _comptes.NON_CONFIRMEE),
                              ("Password should be at least 6 characters", _comptes.MOT_DE_PASSE_COURT),
                              ("rate limit exceeded", _comptes.TROP_DE_TENTATIVES),
                              ("something else", _comptes.CONNEXION_ECHOUEE)):
            with self.subTest(brut=brut):
                phrase = _comptes._message(Faux(brut))
                self.assertEqual(phrase, attendu)
                self.assertTrue(phrase[0].isupper() and phrase.endswith("."), phrase)
        # « Already registered » n'a pas de phrase : il ne se dit pas.
        self.assertTrue(_comptes._deja_inscrit(Faux("User already registered")))
        self.assertNotIn("existe", _comptes._message(Faux("User already registered")))
        # Celles dont les mots portent un accent ou une apostrophe les ont.
        for phrase in (_comptes.MOT_DE_PASSE_COURT, _comptes.LIEN_PERIME,
                       _comptes.NON_CONFIRMEE, _comptes.TROP_DE_TENTATIVES):
            self.assertTrue(re.search(r"[éèàçêô’]", phrase), phrase)


if __name__ == "__main__":
    unittest.main()
