"""La suppression de compte : tout part, rien d'autre, et pas n'importe comment.

CE QUE CES TESTS PROUVENT. La sequence de `cvgen/app/compte.py` sur la fausse
base qui applique le RLS : le bucket se vide sous le client de la personne,
avec des noms RELATIFS au prefixe et une page a la fois ; le compte part par
`auth.admin.delete_user` et les cascades ; les sessions, la file et le disque
suivent ; et Bob, qui n'a rien demande, garde tout. Puis les refus : un mot de
passe faux ne touche a rien, une requete qui ne vient pas de Qandi non plus,
un travail en cours bloque, une liste de stockage qui rend autre chose qu'un
nom de fichier a plat arrete tout avant `delete_user`.

ET LE COURRIEL. Chaque CV partait a MAIL_TO, l'adresse globale du .env : le
CV du second locataire arrivait chez l'exploitant. Le destinataire est le
courriel du profil de la personne, et rien ne part s'il manque.
"""
import re
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import faux_supabase                                       # noqa: E402
from faux_supabase import FausseBase                       # noqa: E402
from test_quota import OFFRE, PAYLOAD, PRODUIT, PROFIL     # noqa: E402
from test_web import Socle                                 # noqa: E402

from cvgen.app import compte                               # noqa: E402
from cvgen.app.comptes import _iso                         # noqa: E402
from cvgen.app.espace import HorsLocataire                 # noqa: E402

DEPUIS_QANDI = {"Sec-Fetch-Site": "same-origin"}
TABLES = ("profil", "candidature", "question", "depot", "travail", "session")


class Suppression(Socle):
    """Alice supprime son compte. Bob regarde."""

    def setUp(self):
        super().setUp()
        self.travail = self._file_vierge()
        # Les deux ont un espace disque et un objet dans le bucket : c'est ce
        # qui doit partir pour l'une et rester pour l'autre.
        for compte_ in (self.alice, self.bob):
            self.espace.preparer(compte_.utilisateur)
            (self.espace.racine(compte_.utilisateur) / "profil" / "corpus.txt").write_text(
                "corpus", encoding="utf-8")
        self.base.objets[f"documents/{self.bob.utilisateur}/doc-bob.pdf"] = b"%PDF-1.4 bob"
        self.base.poser("session", {"empreinte": "f" * 64, "utilisateur": self.alice.utilisateur,
                                    "courriel": "alice@exemple.test", "jeton": "j",
                                    "rafraichir": "r", "expire_a": "2099-01-01T00:00:00+00:00",
                                    "vue_le": "2026-09-01T00:00:00+00:00"})
        for table in ("question", "depot", "travail"):
            self.base.poser(table, {"utilisateur": self.alice.utilisateur, "texte": "a"})
            self.base.poser(table, {"utilisateur": self.bob.utilisateur, "texte": "b"})

    # ------------------------------------------------------------- outils

    def _supprimer(self, motdepasse="motdepasse-alice", entetes=DEPUIS_QANDI, client=None):
        return (client or self.client).post("/api/compte/supprimer",
                                            json={"motdepasse": motdepasse}, headers=entetes)

    def _lignes_de(self, compte_) -> dict[str, int]:
        return {t: sum(1 for l in self.base.tables[t]
                       if str(l.get("utilisateur")) == compte_.utilisateur) for t in TABLES}

    def _objets_de(self, compte_) -> list[str]:
        return sorted(c for c in self.base.objets
                      if c.startswith(f"documents/{compte_.utilisateur}/"))

    def _supprimes(self) -> list[tuple]:
        return [r for r in self.base.requetes if r[0] == "delete_user"]

    def _etat(self):
        """Tout ce qui doit rester identique quand la suppression est refusee."""
        return (self._lignes_de(self.alice), self._lignes_de(self.bob),
                sorted(self.base.objets), dict(self.comptes._identites),
                self.espace.racine(self.alice.utilisateur).exists(),
                self.espace.racine(self.bob.utilisateur).exists(),
                self.base.supprimes[:], sorted(self.base.tables["session"], key=str))

    def _rien_n_a_bouge(self, avant):
        self.assertEqual(self._etat(), avant)
        self.assertIsNotNone(self.comptes.reprendre(self.alice.id), "Alice reste connectee")
        self.assertEqual(self.client.get("/api/etat").status_code, 200)

    # --------------------------------------------------- 1. tout part

    def test_1_le_bon_mot_de_passe_efface_tout(self):
        self.assertTrue(all(self._lignes_de(self.alice).values()), "la fixture est complete")
        r = self._supprimer()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"supprime": True, "disque": True})

        self.assertEqual(self._lignes_de(self.alice), {t: 0 for t in TABLES})
        self.assertEqual(self._objets_de(self.alice), [])
        self.assertNotIn("alice@exemple.test", self.comptes._identites)
        self.assertFalse(self.espace.racine(self.alice.utilisateur).exists())
        self.assertEqual(self.base.supprimes, [self.alice.utilisateur])
        # La pierre tombale reste : un travail qui ressortirait de la Queue
        # ne doit ni tourner ni se noter.
        self.assertIn(self.alice.utilisateur, self.travail.oublies)

        # Le cookie est efface avec les memes attributs qu'a la pose.
        biscuit = r.headers.get("set-cookie", "")
        self.assertIn(self.web.COOKIE + "=", biscuit)
        self.assertIn("max-age=0", biscuit.lower())
        self.assertIn("path=/", biscuit.lower())

        # Plus de session : ni en cache (AVANT toute relecture, qui purgerait
        # le cache d'elle-meme), ni en base, ni pour le worker.
        self.assertNotIn(self.alice.empreinte, self.comptes._sessions)
        self.assertIsNone(self.comptes.reprendre(self.alice.id))
        self.assertIsNone(self.comptes.client_vivant(self.alice.utilisateur))
        self.assertEqual(self.client.get("/api/etat").status_code, 401)

    def test_1d_le_cookie_n_est_pas_repose_par_dessus_son_effacement(self):
        """Le cas courant : on lit Reglages, on hesite, on supprime — `vue_le`
        a plus de cinq minutes, `reprendre` leve `repose`, et le middleware
        ajoutait un second Set-Cookie de trente jours apres l'effacement. Le
        navigateur gardait le dernier : un cookie mort, et « ta session a
        expire » a la visite suivante, pour un compte qu'on venait de
        supprimer."""
        ligne = next(l for l in self.base.tables["session"]
                     if l["empreinte"] == self.alice.empreinte)
        ligne["vue_le"] = _iso(time.time() - 10 * 60)
        r = self._supprimer()
        self.assertEqual(r.status_code, 200, r.text)
        # UN SEUL Set-Cookie, et c'est l'effacement : un navigateur applique
        # le dernier. (Le pot de cookies du client de test ne joue pas ce
        # role — il garde celui pose a la main quel que soit l'en-tete — donc
        # c'est l'en-tete qui est verifie, pas la visite suivante.)
        biscuits = r.headers.get_list("set-cookie")
        self.assertEqual(len(biscuits), 1, biscuits)
        self.assertIn("max-age=0", biscuits[0].lower())

    def test_1b_le_bucket_se_vide_sous_le_client_de_la_personne(self):
        """Jamais sous la cle de service : la liste et le retrait sont
        journalises au nom d'Alice, et `delete_user` est le seul geste du
        service."""
        self._supprimer()
        listes = [r for r in self.base.requetes if r[0] == "list"]
        retraits = [r for r in self.base.requetes if r[0] == "remove"]
        self.assertTrue(listes and all(r[2] == self.alice.utilisateur for r in listes))
        self.assertTrue(retraits and all(r[2] == self.alice.utilisateur for r in retraits))
        service = [r for r in self.base.requetes if r[2] == "service" and r[0] != "delete_user"]
        self.assertTrue(all(r[1] == "session" for r in service),
                        f"la cle de service n'a rien a faire ailleurs : {service}")

    def test_1c_le_retrait_vient_avant_delete_user(self):
        """Le bucket d'abord : apres `delete_user`, le JWT est celui d'un
        compte qui n'existe plus, et plus rien ne se vide sous RLS."""
        self._supprimer()
        verbes = [r[0] for r in self.base.requetes if r[0] in ("remove", "delete_user")]
        self.assertEqual(verbes[-1], "delete_user")
        self.assertIn("remove", verbes[:-1])

    # ------------------------------------------------- 2. mot de passe faux

    def test_2_un_mot_de_passe_faux_ne_touche_a_rien(self):
        avant = self._etat()
        r = self._supprimer("pas-le-bon")
        self.assertEqual(r.status_code, 403)
        self.assertIn("mot de passe incorrect", r.json()["detail"])
        self._rien_n_a_bouge(avant)
        self.assertNotIn("set-cookie", {k.lower() for k in r.headers})

    def test_2b_un_mot_de_passe_vide_est_faux(self):
        avant = self._etat()
        self.assertEqual(self._supprimer("").status_code, 403)
        self._rien_n_a_bouge(avant)

    # -------------------------------------------------- 3. pas depuis Qandi

    def test_3_sans_sec_fetch_site_c_est_refuse_avant_tout(self):
        avant = self._etat()
        for entetes in ({}, {"Sec-Fetch-Site": "same-site"}, {"Sec-Fetch-Site": "cross-site"}):
            with self.subTest(entetes=entetes):
                self.assertEqual(self._supprimer(entetes=entetes).status_code, 403)
        self._rien_n_a_bouge(avant)

    def test_3b_sans_session_c_est_401(self):
        nu = self.client.__class__(self.web.app)
        self.assertEqual(self._supprimer(client=nu).status_code, 401)

    # -------------------------------------------------------- 4. bob intact

    def test_4_bob_garde_tout(self):
        lignes, objets = self._lignes_de(self.bob), self._objets_de(self.bob)
        self.assertTrue(all(lignes.values()) and objets)
        self.assertEqual(self._supprimer().status_code, 200)

        self.assertEqual(self._lignes_de(self.bob), lignes)
        self.assertEqual(self._objets_de(self.bob), objets)
        self.assertTrue(self.espace.racine(self.bob.utilisateur).exists())
        self.assertTrue((self.espace.racine(self.bob.utilisateur) / "profil" / "corpus.txt").exists())
        self.assertIsNotNone(self.comptes.reprendre(self.bob.id))
        self.assertIsNotNone(self.comptes.client_vivant(self.bob.utilisateur))
        self.assertEqual(self.autre.get("/api/etat").status_code, 200)
        self.assertIn("bob@exemple.test", self.comptes._identites)

    def test_4b_le_faux_stockage_liste_relatif_et_sous_le_rls(self):
        """Ce sur quoi tout repose : `list` rend des noms relatifs au prefixe,
        et le prefixe d'un autre rend une liste vide, pas la sienne."""
        bob = self.base.client(self.bob.utilisateur).storage.from_("documents")
        alice = self.base.client(self.alice.utilisateur).storage.from_("documents")
        self.assertEqual(bob.list(f"{self.alice.utilisateur}/"), [])
        siens = alice.list(f"{self.alice.utilisateur}/")
        self.assertEqual([e["name"] for e in siens], ["doc-sillage.pdf"])
        self.assertIsNotNone(siens[0]["id"])
        self.assertEqual(alice.list(""), [])

    # ---------------------------------------------- 5. une liste suspecte

    def test_5_une_entree_qui_n_est_pas_un_fichier_a_plat_arrete_tout(self):
        """Le controle porte sur le SEGMENT : un `..`, un `/`, un dossier (id
        null) ne sont pas ce que Qandi ecrit sous <uid>/. On s'arrete avant
        `delete_user`, et la personne reste connectee."""
        vrai = faux_supabase.FauxSeau.list
        self.addCleanup(lambda: setattr(faux_supabase.FauxSeau, "list", vrai))
        cas = ({"name": f"../{self.bob.utilisateur}/x.pdf", "id": "e5d1"},
               {"name": "dossier", "id": None},
               {"name": "sous/dossier.pdf", "id": "e5d2"},
               {"name": "", "id": "e5d3"})
        for entree in cas:
            with self.subTest(entree=entree):
                def injectee(seau, prefixe="", options=None, _e=entree):
                    if seau._moi == self.alice.utilisateur:
                        return [dict(_e)]
                    return vrai(seau, prefixe, options)
                faux_supabase.FauxSeau.list = injectee
                avant = self._etat()
                del self.base.requetes[:]
                r = self._supprimer()
                self.assertEqual(r.status_code, 500)
                self.assertIn("stockage", r.json()["detail"])
                self._rien_n_a_bouge(avant)
                self.assertEqual(self._supprimes(), [])
                # Le refus vient AVANT tout retrait : pas du RLS du faux.
                self.assertEqual([q for q in self.base.requetes if q[0] == "remove"], [])
                self.assertEqual(self._objets_de(self.bob),
                                 [f"documents/{self.bob.utilisateur}/doc-bob.pdf"])

    # ----------------------------------------------- 6. un travail en cours

    def test_6_un_travail_actif_bloque_la_suppression(self):
        with self.travail.verrou:
            self.travail.actif = {"id": 1, "utilisateur": self.alice.utilisateur,
                                  "type": "generation", "libelle": "Offre", "etape": "x",
                                  "depuis": 0, "tentative": 1}
        avant = self._etat()
        r = self._supprimer()
        self.assertEqual(r.status_code, 409)
        self.assertIn("en cours", r.json()["detail"])
        self._rien_n_a_bouge(avant)

    def test_6b_un_travail_en_attente_bloque_aussi(self):
        self.travail.ajouter({"texte": "o" * 240, "titre": "Offre",
                              "utilisateur": self.alice.utilisateur})
        avant = self._etat()
        self.assertEqual(self._supprimer().status_code, 409)
        self._rien_n_a_bouge(avant)

    def test_6d_une_veille_qui_tourne_bloque_aussi(self):
        self.travail.veilles[self.alice.utilisateur] = {"tourne": True, "ligne": "", "trouvees": 0}
        avant = self._etat()
        self.assertEqual(self._supprimer().status_code, 409)
        self._rien_n_a_bouge(avant)

    def test_6e_le_travail_de_bob_ne_bloque_pas_alice(self):
        self.travail.ajouter({"texte": "o" * 240, "titre": "Offre de Bob",
                              "utilisateur": self.bob.utilisateur})
        self.assertEqual(self._supprimer().status_code, 200)

    def test_6c_un_travail_depile_apres_la_suppression_ne_laisse_rien(self):
        """`oublier` ne peut rien retirer de la Queue : le travail ressort. Il
        ne doit ni s'executer (il recreerait `donnees/<uid>/` avec un CV), ni
        se noter (l'historique porterait le titre de l'offre), et plus rien
        ne doit pouvoir entrer pour ce compte."""
        from cvgen.web import file as fichier

        uid = self.alice.utilisateur
        f = fichier.File()
        f.brancher(self.comptes)
        f.ajouter({"texte": "o" * 240, "titre": "Offre secrete", "utilisateur": uid})
        f.veilles[uid] = {"tourne": False, "ligne": "3 offres", "trouvees": 3}
        job = f.jobs.get_nowait()
        appels = []
        vrai = fichier.generate
        fichier.generate = lambda *a, **k: appels.append(1)
        self.addCleanup(lambda: setattr(fichier, "generate", vrai))

        f.oublier(uid)
        shutil.rmtree(self.espace.racine(uid))
        self.assertEqual(f.attente, [])
        self.assertEqual(f.veille_de(uid), fichier.VEILLE_AU_REPOS)

        f._executer(job, self.web.config)
        self.assertEqual(appels, [], "rien ne tourne pour un compte supprime")
        self.assertFalse(self.espace.racine(uid).exists(), "le disque n'est pas recree")
        self.assertEqual(f.instantane(uid)["recents"], [])
        self.assertIsNone(f.instantane(uid)["actif"])

        # Un travail qui avait commence AVANT : son compte rendu ne s'inscrit pas.
        f._noter({"id": job["id"], "ok": False, "erreur": "x", "libelle": "Offre secrete"}, uid)
        self.assertEqual(f.instantane(uid)["recents"], [])
        self.assertEqual([h for h in f.historique if h.get("utilisateur") == uid], [])

        with self.assertRaises(ValueError):
            f.ajouter({"texte": "o" * 240, "titre": "Encore", "utilisateur": uid})
        ok, message = f.deposer("un CV", "cv.pdf", uid)
        self.assertFalse(ok)
        self.assertIn("supprimé", message)
        # Bob, lui, entre toujours.
        f.ajouter({"texte": "o" * 240, "titre": "Offre", "utilisateur": self.bob.utilisateur})

    def test_6g_rien_n_entre_ni_ne_tourne_pendant_la_verification(self):
        """LA FENETRE ENTRE L'ETAPE 0 ET L'ETAPE 3. Le mot de passe et le
        bucket prennent des secondes de reseau ; un travail injecte par la cle
        d'extension pendant ce temps entrait, le worker le depilait, obtenait
        un client (le compte existe encore) et ecrivait un CV complet dans
        `donnees/<uid>/` APRES le rmtree. La pierre tombale se pose des
        l'etape 0, du meme geste que le controle : pendant la verification,
        rien n'entre et rien ne tourne pour ce compte — Bob, si. Et si la
        verification echoue, la pierre est retiree : le compte existe encore."""
        from cvgen.web import file as fichier

        uid = self.alice.utilisateur
        appels = []
        vrai = fichier.generate
        fichier.generate = lambda *a, **k: appels.append(1)
        self.addCleanup(lambda: setattr(fichier, "generate", vrai))
        passages = []

        def pendant(session, motdepasse):
            # Un travail qui arrive par l'extension : refuse.
            with self.assertRaises(ValueError):
                self.travail.ajouter({"texte": "o" * 240, "titre": "Tard", "utilisateur": uid})
            # Un travail deja dans la Queue, qui ressort maintenant : saute.
            self.travail._executer({"id": 999, "texte": "o" * 240, "titre": "Tard",
                                    "utilisateur": uid}, self.web.config)
            self.assertEqual(appels, [], "rien ne tourne pendant la suppression")
            self.assertIsNone(self.travail.actif)
            self.assertEqual(self.travail.instantane(uid)["recents"], [])
            # Bob, lui, entre.
            self.travail.ajouter({"texte": "o" * 240, "titre": "Offre de Bob",
                                  "utilisateur": self.bob.utilisateur})
            passages.append(1)
            return False

        self.comptes.mot_de_passe_ok = pendant
        self.addCleanup(lambda: self.comptes.__dict__.pop("mot_de_passe_ok", None))
        r = self._supprimer()
        self.assertEqual(r.status_code, 403)
        self.assertEqual(passages, [1], "la verification a bien eu lieu")
        # Mot de passe faux : la pierre tombale est retiree, Alice retravaille.
        self.assertNotIn(uid, self.travail.oublies)
        self.travail.ajouter({"texte": "o" * 240, "titre": "Encore", "utilisateur": uid})

    def test_6h_un_echec_avant_delete_user_rend_sa_file_a_la_personne(self):
        """Le compte existe encore, la personne est connectee : elle doit
        pouvoir mettre un CV en file, sinon « Réessaie » est un mensonge."""
        uid = self.alice.utilisateur
        for panne in ("delete_user", "remove"):
            with self.subTest(panne=panne):
                if panne == "delete_user":
                    self.base.admin_echec = RuntimeError("gotrue muet")
                else:
                    self.base.admin_echec = None
                    # Le premier sous-cas a vide le bucket : il faut quelque
                    # chose a retirer pour qu'un retrait inerte se voie.
                    self.base.objets[f"documents/{uid}/doc-encore.pdf"] = b"%PDF-1.4"
                    vrai = faux_supabase.FauxSeau.remove
                    faux_supabase.FauxSeau.remove = lambda seau, cles: []
                    self.addCleanup(lambda: setattr(faux_supabase.FauxSeau, "remove", vrai))
                self.assertEqual(self._supprimer().status_code, 500)
                self.assertNotIn(uid, self.travail.oublies)
                r = self.client.post("/api/generer", json={"texte": "o" * 240, "url": ""})
                self.assertEqual(r.status_code, 200, r.text)
                with self.travail.verrou:
                    self.travail.attente = [a for a in self.travail.attente
                                            if a["utilisateur"] != uid]

    def test_6f_mettre_en_file_pour_un_compte_supprime_rend_409(self):
        self.travail.oublier(self.alice.utilisateur)
        r = self.client.post("/api/generer", json={"texte": "o" * 240, "url": ""})
        self.assertEqual(r.status_code, 409)
        self.assertIn("supprimé", r.json()["detail"])

    # --------------------------------------------- 7. beaucoup d'objets

    def test_7_deux_cent_cinquante_objets_partent_tous(self):
        """Pages de cent, sans offset croissant : la liste retrecit a chaque
        retrait, et un offset qui avancerait sauterait la moitie des objets."""
        uid = self.alice.utilisateur
        for i in range(250):
            self.base.objets[f"documents/{uid}/{i:04d}.pdf"] = b"%PDF"
        r = self._supprimer()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self._objets_de(self.alice), [])
        retraits = [q for q in self.base.requetes if q[0] == "remove"]
        self.assertGreaterEqual(len(retraits), 3, "au moins trois pages de cent")
        self.assertEqual(self._objets_de(self.bob),
                         [f"documents/{self.bob.utilisateur}/doc-bob.pdf"])

    def test_7b_un_retrait_qui_ne_retire_rien_arrete_tout(self):
        """La relecture finale est ce qui fait de « vide » une preuve : un
        `remove` inerte doit finir en 500, pas en compte supprime."""
        vrai = faux_supabase.FauxSeau.remove
        faux_supabase.FauxSeau.remove = lambda seau, cles: []
        self.addCleanup(lambda: setattr(faux_supabase.FauxSeau, "remove", vrai))
        avant = self._etat()
        r = self._supprimer()
        self.assertEqual(r.status_code, 500)
        self.assertIn("stockage", r.json()["detail"])
        self._rien_n_a_bouge(avant)
        self.assertEqual(self._supprimes(), [])

    # ------------------------------------------------ 8. delete_user echoue

    def test_8_si_delete_user_echoue_la_personne_reste_connectee(self):
        self.base.admin_echec = RuntimeError("gotrue muet")
        r = self._supprimer()
        self.assertEqual(r.status_code, 500)
        self.assertIn("la suppression a échoué", r.json()["detail"])
        self.assertIn("le compte existe encore", r.json()["detail"])
        # Les documents sont partis — la phrase le dit — le reste est la.
        self.assertEqual(self._objets_de(self.alice), [])
        self.assertIn("alice@exemple.test", self.comptes._identites)
        self.assertTrue(all(self._lignes_de(self.alice).values()))
        self.assertTrue(self.espace.racine(self.alice.utilisateur).exists())
        self.assertIsNotNone(self.comptes.reprendre(self.alice.id))
        self.assertEqual(self.client.get("/api/etat").status_code, 200)
        self.assertNotIn("set-cookie", {k.lower() for k in r.headers})

    def test_8b_effacer_compte_exige_un_uid_valide(self):
        for mauvais in ("", "   ", "pas-un-uuid", "'; delete from auth.users; --"):
            with self.subTest(uid=mauvais):
                with self.assertRaises(HorsLocataire):
                    self.comptes.effacer_compte(mauvais)
        self.assertEqual(self._supprimes(), [])

    # ---------------------------------------------------- 9. l'au revoir

    def test_9_la_page_d_entree_dit_au_revoir(self):
        nu = self.client.__class__(self.web.app)
        r = nu.get("/entrer?parti=1")
        self.assertEqual(r.status_code, 200)
        self.assertIn("supprimé", r.text)
        self.assertNotIn('class="seuil-page__refus"', r.text)
        self.assertNotIn("attendent", r.text)
        # Et sans le parametre, le mot d'accueil habituel.
        r = nu.get("/entrer")
        self.assertIn("attendent", r.text)
        self.assertNotIn("supprimé", r.text)
        # Un lien tronque ou retape : la page, pas un 422 JSON de validation.
        r = nu.get("/entrer?parti=x")
        self.assertEqual(r.status_code, 200)
        self.assertIn("attendent", r.text)
        self.assertNotIn("supprimé", r.text)

    # ---------------------------------------------------------- l'ecran

    def test_reglages_porte_le_dernier_panneau(self):
        page = self.client.get("/reglages").text
        self.assertIn('id="t-compte"', page)
        self.assertIn("Supprimer mon compte", page)
        self.assertIn('id="compte-mdp"', page)
        self.assertIn('autocomplete="current-password"', page)
        self.assertIn('id="compte-supprimer" disabled', page)
        self.assertIn("options de l’extension Chrome", page)
        self.assertIn('src="/static/compte.js"', page)
        # Pas de confirm() natif : dans le code, les commentaires retires.
        source = (Path(self.web.ICI) / "static" / "compte.js").read_text(encoding="utf-8")
        code = re.sub(r"/\*.*?\*/|//[^\n]*", "", source, flags=re.S)
        self.assertNotIn("confirm(", code)
        bandeau = page[page.index('aria-labelledby="t-compte"'):page.index('id="t-compte"')]
        self.assertIn("bandeau--terre", bandeau)

    def test_un_seul_constructeur_d_avis(self):
        static = Path(self.web.ICI) / "static"
        self.assertIn("window.Atelier.avis = avis", (static / "atelier.js").read_text(encoding="utf-8"))
        for nom in ("discussion.js", "compte.js"):
            source = (static / nom).read_text(encoding="utf-8")
            self.assertIn("Atelier.avis(", source)
            self.assertNotIn('className = "avis avis--"', source)


class Sequence(unittest.TestCase):
    """`compte.supprimer` a nu : les gardes qui ne passent pas par HTTP."""

    def test_le_uid_vient_de_la_session_et_doit_etre_valide(self):
        class Bidon:
            utilisateur = "../autre"
            courriel = "x@y"

        with self.assertRaises(HorsLocataire):
            compte.supprimer(Bidon(), None, None, "mdp")

    def test_la_sequence_refuse_de_tourner_dans_un_contexte(self):
        """Un `with dedans(session)` autour recreerait `donnees/<uid>/` a son
        entree : la garde le dit, plutot que de compter sur la relecture."""
        from cvgen.app import espace

        class Bidon:
            utilisateur = "11111111-1111-4111-8111-111111111111"
            courriel = "x@y"

        with espace.sous(Bidon.utilisateur, object()):
            with self.assertRaises(RuntimeError) as cm:
                compte.supprimer(Bidon(), None, None, "mdp")
        self.assertIn("contexte", str(cm.exception))

    def test_effacer_le_disque_refuse_un_uid_vide_meme_dans_un_contexte(self):
        """`racine('')` et `racine(None)` retombent sur le locataire du
        contexte : un uid vide efface alors l'espace de quelqu'un. La garde
        doit lever AVANT, et l'espace du contexte doit rester intact."""
        from cvgen.app import espace

        uid = "11111111-1111-4111-8111-111111111111"
        with tempfile.TemporaryDirectory() as bac:
            vraies, espace.DONNEES = espace.DONNEES, Path(bac)
            try:
                with espace.sous(uid, object()):
                    espace.preparer()
                    for mauvais in ("", None, "..", "   "):
                        with self.subTest(uid=mauvais):
                            with self.assertRaises(HorsLocataire):
                                compte.effacer_le_disque(mauvais)
                            self.assertTrue(espace.racine(uid).exists(),
                                            "l'espace du contexte n'a pas bouge")
            finally:
                espace.DONNEES = vraies


# ------------------------------------------------------------- le courriel


class LeCourrielVaAuLocataire(unittest.TestCase):
    """Deux locataires generent : chacun recoit le sien, jamais une adresse du
    .env. C'est la fuite que la critique a trouvee dans « ce qui part »."""

    ALICE = "11111111-1111-4111-8111-111111111111"
    BOB = "22222222-2222-4222-8222-222222222222"

    def setUp(self):
        from cvgen.adapters import fonts, llm, mail
        from cvgen.app import espace
        from cvgen.core.render import docx as render_docx
        from cvgen.core.render import pdf as render_pdf

        self.espace = espace
        self._tmp = tempfile.TemporaryDirectory()
        self._vraies = espace.DONNEES
        espace.DONNEES = Path(self._tmp.name)
        self.addCleanup(lambda: setattr(espace, "DONNEES", self._vraies))
        self.addCleanup(self._tmp.cleanup)

        self.base = FausseBase()
        self.profils = {}
        for uid, courriel in ((self.ALICE, "alice@exemple.test"), (self.BOB, "bob@exemple.test")):
            self.profils[uid] = self.base.poser("profil", {
                "utilisateur": uid, "courriel": courriel, "contenu": PROFIL, "corpus": "",
                "cible": PRODUIT.en_dict(), "garde_fous": []})

        self.envois = []
        sondes = (
            (llm, "call", lambda *a, **k: __import__("copy").deepcopy(PAYLOAD)),
            (render_pdf, "render", lambda *a, **k: (b"%PDF-1.4", {"pages": 1, "trims": []})),
            (render_docx, "render", lambda *a, **k: b"docx"),
            (fonts, "resolve", lambda: {}),
            (mail, "send", lambda config, destinataire, *a, **k: self.envois.append(destinataire)),
        )
        for module, nom, remplacant in sondes:
            original = getattr(module, nom)
            setattr(module, nom, remplacant)
            self.addCleanup(lambda m=module, n=nom, o=original: setattr(m, n, o))
        self.journal = []

    def _config(self):
        from cvgen.web.app import config

        return type(config)(**{**config.__dict__, "engine": "api", "mail_enabled": True,
                               "smtp_user": "serveur@exemple.test", "smtp_password": "secret",
                               "vault": "", "generations_par_mois": 30})

    def _generer(self, uid):
        from cvgen.app.generate import generate

        with self.espace.sous(uid, self.base.client(uid)):
            self.espace.preparer()
            return generate(OFFRE, "", self._config(), self.journal.append)

    def test_10_chacun_recoit_le_sien(self):
        issue = self._generer(self.ALICE)
        self.assertEqual(self.envois, ["alice@exemple.test"])
        self.assertEqual(issue["mail"], "envoye a alice@exemple.test")
        self._generer(self.BOB)
        self.assertEqual(self.envois, ["alice@exemple.test", "bob@exemple.test"])

    def test_10b_sans_courriel_rien_ne_part_et_le_journal_le_dit(self):
        self.profils[self.ALICE]["courriel"] = ""
        issue = self._generer(self.ALICE)
        self.assertEqual(self.envois, [])
        self.assertIn("sans destinataire", issue["mail"])
        self.assertTrue(any("sans destinataire" in l for l in self.journal))

    def test_10c_la_configuration_ne_connait_plus_de_destinataire(self):
        """MAIL_TO n'existe plus : un serveur qui sert plusieurs comptes n'a
        pas de destinataire. Et le modele de .env ne le propose plus."""
        from cvgen.settings import Config

        self.assertNotIn("mail_to", Config.__dataclass_fields__)
        modele = (Path(__file__).resolve().parent.parent / ".env.example").read_text(encoding="utf-8")
        self.assertNotRegex(modele, r"(?m)^MAIL_TO=")
        self.assertIn("OBSIDIAN_VAULT", modele)
        self.assertRegex(modele, r"(?i)vide en production")


if __name__ == "__main__":
    unittest.main()
