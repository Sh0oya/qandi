"""Les ecrans parlent a l'abonne (lot C).

CE QUE CES TESTS TIENNENT. Un lecteur qui n'a jamais vu le code a lu les huit
ecrans et a releve ce qui s'adressait au developpeur ou a l'auteur : le debrief
de tout le monde disait « Forward Deployed » (la cible de l'auteur gravee dans
le gabarit), Trouver expliquait la veille par `profile.json`, Reglages parlait
du `.env` et du « mode developpeur », chaque carte sans CV portait un bouton
« Rediger » mort, la connexion deposait sur quatre colonnes vides, et sur
telephone la porte du profil etait un ovale sans texte. Chaque test ici est un
de ces constats, retourne en promesse — et chacun tombe si on remet le defaut
(`mutations_ecrans.py`).

Meme socle que test_web : une fausse Supabase qui applique le RLS, deux comptes
qui ont fini leur parcours. Un troisieme, `carole`, n'a aucune candidature :
c'est elle qui voit le tableau vide.
"""
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_web import Socle                                 # noqa: E402

RACINE = Path(__file__).resolve().parent.parent
WEB = RACINE / "cvgen" / "web"
STATIC = WEB / "static"
GABARITS = WEB / "templates"

TITRES_VISES = ["Solutions Engineer", "Sales Engineer"]


class Ecrans(Socle):
    def setUp(self):
        super().setUp()
        # Les intitules qu'Alice a tapes a « Ou tu veux aller » : c'est ce que
        # Trouver doit montrer a la place d'un nom de fichier.
        ligne = [p for p in self.base.tables["profil"]
                 if p["utilisateur"] == self.alice.utilisateur][0]
        ligne["contenu"] = dict(ligne["contenu"],
                                veille={"titres_recherches": list(TITRES_VISES)})
        # Une cible CHOISIE : sans critere, `Cible.depuis` rend le defaut du
        # bareme, et le debrief dirait « Bareme par defaut » a juste titre.
        ligne["cible"] = {"role": "Cible", "horizon": "deux ans", "plafond": 100,
                          "criteres": [{"cle": "client", "poids": 100,
                                        "quoi": "du client externe"}]}
        # Carole : parcours fini, aucune candidature.
        self.carole = self.comptes.inscrire("carole@exemple.test", "motdepasse-carole")
        self._profil_fini(self.carole)
        self.vide = self.client.__class__(self.web.app)
        self.vide.cookies.set(self.web.COOKIE, self.carole.id)

    # ----------------------------------------------------------- C3 debrief

    def test_le_debrief_porte_la_cible_du_compte_et_pas_celle_de_l_auteur(self):
        """Piege 27 : « Rapprochement d'un poste Forward Deployed a deux ans »
        etait ecrit dans le gabarit, pour tout le monde."""
        page = self.client.get(f"/debrief/{self.a_alice[1]['id']}").text
        self.assertIn("Rapprochement de Cible à deux ans", page)
        self.assertNotIn("Forward Deployed", page)

    def test_sans_cible_choisie_le_debrief_dit_bareme_par_defaut(self):
        """La cible par defaut du bareme s'appelle « Forward Deployed Engineer » :
        sans choix de la personne, on dit que c'est le defaut, on ne la nomme
        pas comme si elle l'avait choisie."""
        ligne = [p for p in self.base.tables["profil"]
                 if p["utilisateur"] == self.alice.utilisateur][0]
        ligne["cible"] = None
        page = self.client.get(f"/debrief/{self.a_alice[1]['id']}").text
        self.assertIn("Barème par défaut", page)
        self.assertIn('href="/profil"', page)
        self.assertNotIn("Forward Deployed", page)

    def test_les_apports_du_debrief_sont_turquoise_comme_sur_trouver(self):
        """Deux ecrans ne peuvent pas colorer « Ce que ce poste construit »
        de deux teintes : c'est la trajectoire, donc turquoise (C8)."""
        self.a_alice[1]["apports"] = ["Un premier apport"]
        page = self.client.get(f"/debrief/{self.a_alice[1]['id']}").text
        bloc = re.search(r'<div class="bandeau ([a-z-]+)"><h2>Ce que ce poste construit</h2>', page)
        self.assertIsNotNone(bloc, "le bandeau des apports doit exister")
        self.assertEqual(bloc.group(1), "bandeau--turquoise")
        self.assertRegex(page, r"\.signe--turquoise\s*\{\s*color:\s*var\(--turquoise-fonce\)")

    # ----------------------------------------------------------- C2 trouver

    def test_trouver_montre_les_intitules_vises_et_un_lien_pour_les_modifier(self):
        """Le chapeau parlait de `veille.titres_recherches` dans `profile.json`,
        un fichier que l'abonne n'a pas. Il a tape ses intitules au parcours :
        il doit les revoir ici, en pastilles, avec le chemin pour les changer."""
        page = self.client.get("/trouver").text
        self.assertIn("Les requêtes viennent des intitulés que tu vises", page)
        for titre in TITRES_VISES:
            self.assertRegex(page, r'class="etiquette etiquette--neutre">' + re.escape(titre) + "<")
        self.assertRegex(page, r'<a class="discret" href="/profil">Modifier</a>')
        self.assertNotIn("profile.json", page)
        self.assertNotIn("titres_recherches", page)

    def test_trouver_sans_intitule_dit_que_la_veille_cherche_sur_la_liste_par_defaut(self):
        """L'ecran disait « la veille n'a rien a chercher » : faux. Sans
        intitule, `watch.load_config()` retombe sur `DEFAULT_VEILLE`, la liste
        de l'auteur gravee dans le code (piege 27 cote veille), et la veille
        construit bel et bien des requetes. L'ecran dit ce que le code fait —
        et ce test tient les deux ensemble : si la liste par defaut est un jour
        videe, il tombe, et la phrase doit changer avec."""
        from cvgen.app import watch
        with self.web.dedans(self.bob):
            self.assertEqual(self.web.parcours.cible_actuelle()["titres"], [])
            self.assertTrue(watch.load_config()["titres_recherches"],
                            "sans intitule, la veille cherche sur DEFAULT_VEILLE")
        page = self.autre.get("/trouver").text
        self.assertIn("aucun intitulé pour l’instant", page)
        self.assertRegex(page, r"la veille cherche sur une liste\s+par défaut tant que tu n’en as pas donné")
        self.assertNotIn("n’a rien à chercher", page)
        self.assertIn('href="/profil"', page)

    def test_un_intitule_long_se_plie_au_lieu_de_faire_defiler_la_page(self):
        """La pastille commune ne se coupe jamais (nowrap, flex-shrink 0) : un
        intitule de 57 signes debordait de 9 px a 390 px, et la page defilait
        de cote (piege 19). Dans le chapeau, elle se plie."""
        page = self.client.get("/trouver").text
        self.assertRegex(page, r"\.chapeau__cibles \.etiquette \{ max-width: 100%; white-space: normal;"
                               r" height: auto;")

    def test_les_intitules_d_un_autre_ne_s_affichent_pas(self):
        page = self.autre.get("/trouver").text
        for titre in TITRES_VISES:
            self.assertNotIn(titre, page)

    # ------------------------------------------------------------ C4 suivre

    def test_un_tableau_sans_carte_a_un_seul_etat_vide_qui_mene_a_trouver(self):
        """Quatre colonnes qui disent « fais glisser une carte » a quelqu'un
        qui n'en a aucune, c'est quatre fois la meme phrase fausse."""
        page = self.vide.get("/suivre").text
        self.assertEqual(page.count('class="vide"'), 1)
        self.assertIn("Rien n’est encore suivi", page)
        self.assertRegex(page, r'<a class="btn btn--plein" href="/trouver">')
        self.assertNotIn("Fais glisser une carte", page)
        self.assertNotIn('class="colonne"', page)

    def test_un_tableau_dont_tout_est_refuse_ne_dit_pas_que_rien_n_est_suivi(self):
        """La barre dit « 1 candidatures · 1 refusee de cote » ; le tableau,
        juste dessous, disait « Rien n'est encore suivi ». L'etat vide dit ou
        sont les candidatures, et le bouton vers Trouver reste."""
        self._poser(self.carole.utilisateur, [{"entreprise": "Ombre", "etape": "refusee"}])
        page = self.vide.get("/suivre").text
        self.assertEqual(page.count('class="vide"'), 1)
        self.assertIn("Rien sur le tableau&nbsp;: ta candidature est refusée, de côté.", page)
        self.assertNotIn("Rien n’est encore suivi", page)
        self.assertRegex(page, r'<a class="btn btn--plein" href="/trouver">')
        self.assertNotIn('class="colonne"', page)
        self._poser(self.carole.utilisateur, [{"entreprise": "Ombre 2", "etape": "refusee"}])
        page = self.vide.get("/suivre").text
        self.assertIn("Rien sur le tableau&nbsp;: tes 2 candidatures sont refusées, de côté.", page)

    def test_un_tableau_avec_des_cartes_garde_ses_quatre_colonnes(self):
        page = self.client.get("/suivre").text
        self.assertEqual(page.count('<section class="colonne"'), 4)
        self.assertNotIn("Rien n’est encore suivi", page)

    def test_aucun_bouton_rediger_desactive_sur_les_cartes(self):
        """Un bouton mort sur chaque carte sans CV annoncait une fonction pas
        construite. Rediger est le geste de Trouver ; ici, le debrief."""
        page = self.client.get("/suivre").text
        self.assertNotRegex(page, r"<button[^>]*disabled[^>]*>\s*Rédiger")
        self.assertNotIn("Rédiger</button>", page)
        self.assertNotIn("La génération arrive", page)
        # La carte sans CV (Marbre) mene a son debrief.
        marbre = self.a_alice[0]["id"]
        self.assertRegex(page, r'<a class="btn btn--contour" href="/debrief/'
                               + re.escape(marbre) + r'">Le débrief</a>')

    def test_la_connexion_atterrit_sur_l_accueil(self):
        """La connexion deposait sur /suivre : pour un compte neuf, quatre
        colonnes vides. L'accueil est l'ecran « ce qu'il y a a faire »."""
        for chemin in ("/", "/entrer", "/creer"):
            with self.subTest(chemin=chemin):
                r = self.client.get(chemin, headers={"accept": "text/html"},
                                    follow_redirects=False)
                self.assertEqual(r.status_code, 303)
                self.assertEqual(r.headers["location"], "/accueil")
        r = self.client.post("/entrer", data={"courriel": "alice@exemple.test",
                                              "motdepasse": "motdepasse-alice"},
                             follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/accueil")

    # ---------------------------------------------------------- C1 reglages

    def test_reglages_ne_parle_plus_au_developpeur(self):
        page = self.client.get("/reglages").text
        for mot in (".env", "mode développeur", "au démarrage", "extension\\", "profile.json"):
            self.assertNotIn(mot, page, f"« {mot} » parle au developpeur, pas a l'abonne")
        self.assertIn("la candidature remonte à l’accueil", page)
        self.assertIn("Ctrl+Shift+Y", page)
        self.assertIn("<details", page)
        self.assertIn("Web Store", page)
        # Le pli se voit : `display: flex` sur <summary> efface le triangle de
        # Chrome, et « Installer l'extension » se lisait comme un intertitre
        # nu. Un chevron en ::before qui tourne, et le libelle souligne.
        self.assertRegex(page, r"\.pli summary::before \{ content: '▸';")
        self.assertRegex(page, r"\.pli\[open\] summary::before \{ transform: rotate\(90deg\); \}")
        self.assertRegex(page, r"\.pli summary > span \{ text-decoration: underline;")
        self.assertIn("<summary><span>Installer l’extension</span></summary>", page)
        # Le bloc CSS orphelin (deux lignes sans selecteur) est parti, et
        # `.seuil` reprend son display: flex.
        self.assertNotRegex(page, r"\n\s+column-gap: 14px; row-gap: 3px")
        self.assertRegex(page, r"\.seuil \{ display: flex;")
        self.assertNotIn(".hors-vue {", page)

    def test_la_note_sql_ne_s_affiche_qu_a_l_exploitant(self):
        """« Applique supabase/004_sessions.sql » ne sert qu'a qui tient le
        serveur : un abonne ne peut rien en faire."""
        self.comptes.persistant = lambda: False
        avant = self.web.config.exploitant
        try:
            self.web.config.exploitant = False
            self.assertNotIn("004_sessions.sql", self.client.get("/reglages").text)
            self.web.config.exploitant = True
            page = self.client.get("/reglages").text
            self.assertIn("004_sessions.sql", page)
            self.assertIn("Note d’exploitation", page)
        finally:
            self.web.config.exploitant = avant

    def test_l_accueil_dit_que_le_seuil_se_lit_et_non_qu_il_se_regle(self):
        """Reglages n'a pas de formulaire : l'accueil ne peut pas promettre
        qu'on y regle le seuil."""
        self.a_alice[1]["etape_le"] = "2026-01-01T00:00:00+00:00"
        page = self.client.get("/accueil").text
        self.assertIn("Le seuil se lit dans Réglages", page)
        self.assertNotIn("se règle dans Réglages", page)

    # ----------------------------------------------------------- C6 en-tete

    def test_l_en_tete_a_un_mot_court_pour_le_telephone(self):
        """Sous 900 px l'adresse s'efface : sans ce mot, le lien du profil
        etait un ovale vide."""
        for chemin in ("/accueil", "/trouver", "/suivre", "/reglages", "/profil"):
            with self.subTest(ecran=chemin):
                page = self.client.get(chemin).text
                self.assertRegex(page, r'<a class="compte-actuel__lien" href="/profil"[\s\S]{0,400}?'
                                       r'<span class="compte-actuel__court">Profil</span>')
        feuille = (STATIC / "mise-en-page.css").read_text(encoding="utf-8")
        self.assertRegex(feuille, r"\.compte-actuel__court \{ display: none;")
        self.assertRegex(feuille, r"@media \(max-width: 900px\) \{[^@]*?\.compte-actuel__court \{ display: inline; \}")
        # Et la porte fait 44 px au doigt : le mot court la rendait visible,
        # mais la cible tactile restait celle de l'ancien ovale (40 px).
        self.assertRegex(feuille, r"@media \(max-width: 900px\) \{[^@]*?"
                                  r"\.compte-actuel__lien, \.compte-actuel__sortir \{ min-height: 44px; \}")

    # ------------------------------------------------- C7 retours et panne

    def test_les_retours_et_la_panne_prennent_toute_la_largeur_sous_720(self):
        """Un element en fixe centre par `left: 50%` n'a que la moitie de
        l'ecran pour largeur : a 390 px, une erreur devenait une pilule de
        195 px sur huit lignes."""
        feuille = (STATIC / "mise-en-page.css").read_text(encoding="utf-8")
        self.assertRegex(feuille, r"@media \(max-width: 720px\) \{\s*\.retours \{ left: 16px; right: 16px;[^}]*transform: none;")
        self.assertRegex(feuille, r"@media \(max-width: 720px\) \{\s*\.panne \{ left: 16px; right: 16px;[^}]*transform: none;")
        self.assertRegex(feuille, r"\.retours \{[^}]*max-width: min\(640px, calc\(100vw - 32px\)\)")
        self.assertRegex(feuille, r"\.panne \{[^}]*max-width: min\(640px, calc\(100vw - 32px\)\)")

    # ------------------------------------------------------------ C8 teintes

    def test_les_questions_sont_moutarde_partout(self):
        """Elles attendent une reponse : la teinte du badge de l'en-tete et de
        « Questions sans reponse ». Elles etaient turquoise sur Profil et dans
        le parcours."""
        feuille = (STATIC / "mise-en-page.css").read_text(encoding="utf-8")
        self.assertRegex(feuille, r"\.demande \{[^}]*background: var\(--moutarde-pale\)")
        self.assertRegex(feuille, r"\.questions__sujet \{[^}]*color: var\(--moutarde-fonce\)")
        profil = self.client.get("/profil").text
        self.assertRegex(profil, r'<div class="bandeau bandeau--moutarde">\s*<h2 id="t-questions">')
        bienvenue = GABARITS.joinpath("bienvenue.html").read_text(encoding="utf-8")
        volet = bienvenue.split('data-volet="discussion"')[1].split('data-volet="cible"')[0]
        self.assertIn("bandeau--moutarde", volet)
        self.assertNotIn("bandeau--turquoise", volet)

    def test_la_cible_est_turquoise_quand_elle_est_choisie_et_moutarde_tant_qu_elle_attend(self):
        """« Ou tu veux aller » etait moutarde sur Profil et dans le parcours,
        alors que le debrief colore « Trajectoire » en turquoise : la cible EST
        la trajectoire. Le moutarde ne dit vrai que pour la cible par defaut."""
        ligne = [p for p in self.base.tables["profil"]
                 if p["utilisateur"] == self.alice.utilisateur][0]
        page = self.client.get("/profil").text
        self.assertRegex(page, r'<div class="bandeau bandeau--turquoise">\s*<h2 id="t-ou">')
        ligne["cible"] = None
        page = self.client.get("/profil").text
        self.assertRegex(page, r'<div class="bandeau bandeau--moutarde">\s*<h2 id="t-ou">')
        bienvenue = GABARITS.joinpath("bienvenue.html").read_text(encoding="utf-8")
        volet = bienvenue.split('data-volet="cible"')[1]
        self.assertIn("bandeau--{{ 'moutarde' if cible.defaut else 'turquoise' }}", volet)

    # ---------------------------------------------------- C9 feuille commune

    def test_la_feuille_commune_n_a_plus_ses_doublons(self):
        feuille = (STATIC / "mise-en-page.css").read_text(encoding="utf-8")
        self.assertEqual(len(re.findall(r"^\.questions \{", feuille, re.M)), 1)
        self.assertNotIn(".questions li", feuille)
        self.assertEqual(len(re.findall(r"^\.profil__mot \{", feuille, re.M)), 1)
        self.assertEqual(len(re.findall(r"^\.etiquette--neutre \{", feuille, re.M)), 1)
        trouver = GABARITS.joinpath("trouver.html").read_text(encoding="utf-8")
        self.assertNotIn(".etiquette--neutre {", trouver)
        # `.chantier` sert : les pages de texte l'etendent.
        self.assertIn('class="chantier"', GABARITS.joinpath("chantier.html").read_text(encoding="utf-8"))

    # ----------------------------------------------------------- C10 polices

    def test_aucune_page_ne_charge_une_police_chez_google(self):
        """Une politique de confidentialite a ecrire, et l'adresse IP de chaque
        visiteur livree a Google pour trois fichiers de police."""
        neuf = self.comptes.inscrire("neuf@exemple.test", "motdepasse-neuf")
        vierge = self.client.__class__(self.web.app)
        vierge.cookies.set(self.web.COOKIE, neuf.id)
        nu = self.client.__class__(self.web.app)
        pages = [(self.client, c) for c in ("/accueil", "/trouver", "/suivre", "/reglages",
                                            "/profil", f"/debrief/{self.a_alice[1]['id']}")]
        pages += [(nu, c) for c in ("/", "/entrer", "/creer", "/aide", "/confidentialite",
                                    "/conditions", "/mentions", "/nulle-part")]
        pages += [(vierge, "/bienvenue")]
        for client, chemin in pages:
            with self.subTest(page=chemin):
                texte = client.get(chemin, headers={"accept": "text/html"}).text
                self.assertNotIn("fonts.googleapis.com", texte)
                self.assertNotIn("gstatic.com", texte)
                self.assertIn('href="/static/atelier.css"', texte)
        for gabarit in GABARITS.glob("*.html"):
            self.assertNotIn("googleapis", gabarit.read_text(encoding="utf-8"), gabarit.name)

    def test_les_trois_familles_sont_servies_par_qandi(self):
        css = (STATIC / "atelier.css").read_text(encoding="utf-8")
        for famille in ("Newsreader", "Hanken Grotesk", "DM Mono"):
            with self.subTest(famille=famille):
                self.assertRegex(css, r"@font-face \{\s*font-family: '" + famille + "'")
        blocs = re.findall(r"@font-face \{(.*?)\}", css, re.S)
        self.assertGreaterEqual(len(blocs), 10)
        for bloc in blocs:
            self.assertIn("font-display: swap", bloc)
            chemin = re.search(r"url\('(/static/fonts/[^']+\.woff2)'\)", bloc).group(1)
            with self.subTest(fichier=chemin):
                r = self.client.get(chemin)
                self.assertEqual(r.status_code, 200)
                self.assertEqual(r.headers["content-type"].split(";")[0], "font/woff2")
                self.assertEqual(r.content[:4], b"wOF2")
                self.assertGreater(len(r.content), 5000)

    def test_la_tete_est_un_seul_include(self):
        """Cinq <head> recopies, c'est cinq endroits ou oublier de retirer
        Google Fonts."""
        for nom in ("base", "entrer", "porte", "chantier", "bienvenue"):
            with self.subTest(gabarit=nom):
                source = GABARITS.joinpath(f"{nom}.html").read_text(encoding="utf-8")
                tete = re.search(r"<head>(.*?)</head>", source, re.S).group(1)
                self.assertIn('{% include "_tete.html" %}', tete)
                self.assertNotIn("atelier.css", tete)
        tete = GABARITS.joinpath("_tete.html").read_text(encoding="utf-8")
        self.assertIn('<meta charset="utf-8">', tete)
        self.assertIn('href="/static/atelier.css"', tete)

    def test_la_confidentialite_ne_dit_plus_que_les_polices_viennent_de_google(self):
        page = self.client.__class__(self.web.app).get("/confidentialite").text
        self.assertNotIn("Google Fonts", page)
        self.assertIn("servies par Qandi", page)

    def test_les_portes_de_trouver_n_ont_pas_la_hauteur_de_la_fenetre(self):
        """La coquille pleine page de l'entree s'appelait `.porte` — comme les
        trois portes de Trouver. Le jour ou elle est montee dans la feuille
        commune, chaque porte a pris `min-height: 100vh` : trois colonnes de la
        hauteur de l'ecran, un bouton cloue au pied, un mur de vide au milieu.
        Rien ne tombait. Un nom pour chaque chose, et un test qui le tient."""
        feuille = STATIC.joinpath("mise-en-page.css").read_text(encoding="utf-8")
        regles = re.findall(r"^\.porte\s*\{[^}]*\}", feuille, re.M)
        self.assertEqual(regles, [], "la feuille commune ne doit poser aucune regle sur `.porte` nu")
        self.assertIn(".seuil-page {", feuille)
        for nom in ("entrer", "porte", "chantier"):
            gabarit = GABARITS.joinpath(f"{nom}.html").read_text(encoding="utf-8")
            self.assertIn('class="seuil-page"', gabarit, nom)
            self.assertNotRegex(gabarit, r'class="porte[" ]', nom)
        # Et l'ecran Trouver se borne comme l'accueil : pas de colonnes d'un metre.
        trouver = GABARITS.joinpath("trouver.html").read_text(encoding="utf-8")
        self.assertIn(".trouver { max-width: 1320px", trouver)
        self.assertIn("align-items: start", trouver.split(".portes {", 1)[1][:200])

    def test_rediger_est_le_geste_visible_de_trouver(self):
        """Le seul bouton qui redige un CV depuis un texte colle etait en contour,
        noye dans une porte en terre — la teinte du refus, pour le geste
        principal du produit. « Rien pour generer le CV ?? »"""
        page = self.client.get("/trouver").text
        self.assertRegex(page, r'class="btn btn--plein" data-coller>\s*Rédiger le CV')
        self.assertIn("Coller une offre et rédiger", page)
        self.assertNotIn("porte--linkedin { background: var(--terre-pale)", page)


if __name__ == "__main__":
    unittest.main()
