# cvgen

Tu es sur une offre. Tu cliques. Trente secondes plus tard tu as un mail avec un CV PDF
taillé pour cette offre, un score de match calculé sévèrement, et une lettre prête à
copier-coller.

Pas de soumission automatique. Pas de tableau de bord. Rien d'autre.

---

## Installation

```bash
pip install -r requirements.txt
```

### 1. Authentifier le CLI Claude

Le générateur pilote le binaire `claude` en mode headless, ce qui consomme ton abonnement
Max au lieu de crédits API. L'auth de l'app Claude Desktop ne compte pas : elle vit dans
l'app, pas dans le CLI.

```bash
claude setup-token
```

La commande affiche un token longue durée. Elle ne le persiste pas, elle te le donne à
placer dans l'environnement. Colle-le dans `.env` :

```
CLAUDE_CODE_OAUTH_TOKEN=sk-ant-oat01-...
```

Le sous-processus est lancé avec un environnement nettoyé de toutes les variables
`CLAUDE_CODE_*` héritées, sauf celle-là. C'est ce qui permet à `cvgen` de tourner même
depuis une session Claude Code, où le CLI enfant échouerait sinon sur `Not logged in`.

Vérifie :

```bash
python -m cvgen doctor
```

### 2. Configurer

```bash
cp .env.example .env
```

Le seul champ vraiment obligatoire est `SMTP_APP_PASSWORD` si tu veux les mails. C'est un
mot de passe d'application Google, pas ton mot de passe de compte :
https://myaccount.google.com/apppasswords

Sans lui, tout fonctionne, les PDF atterrissent juste dans `out/` sans partir par mail.

Le destinataire n'est pas un réglage : chaque CV part **au courriel du profil de la
personne** qui l'a demandé, jamais à une adresse du `.env`. `MAIL_TO` n'existe plus — il
envoyait le CV de chaque compte à la même boîte, celle de l'exploitant. Et
`OBSIDIAN_VAULT` reste **vide en production** : la note contient le CV en clair, dans le
vault de l'exploitant, hors de portée de la suppression de compte.

### 3. Alimenter les sources

`profile/profile.json` contient déjà ton profil. Tes anciens CV sont dans
`profile/sources/`. À relancer seulement quand un document change :

```bash
python -m cvgen ingest
```

---

## Usage quotidien

### Double-clic

```
cvgen.bat
```

C'est tout. Le lanceur vérifie Python, installe les dépendances au premier lancement,
démarre le serveur et ouvre l'écran de connexion. Fermer la fenêtre arrête le serveur.

**Il faut un compte.** Depuis le 31 août 2026, Qandi est multi-locataire : il n'y a plus
de jeton unique affiché au démarrage, il y a des comptes. Le premier écran propose d'en
créer un. Ce que ça change, concrètement :

- ton profil, tes offres, tes CV et tes documents n'appartiennent qu'à ton compte, et
  ce n'est pas une promesse de code : c'est Postgres qui refuse (`row level security`) ;
- le navigateur ne reçoit **jamais** de jeton, seulement un identifiant de session
  opaque dans un cookie `httponly`, qui meurt à la déconnexion ;
- l'extension a sa **propre clé**, révocable seule, qui ne sait faire qu'une chose :
  mettre une offre en file.

Configuration requise dans `.env` : `SUPABASE_URL`, `SUPABASE_ANON_KEY` et
`SUPABASE_SERVICE_KEY` — voir `.env.example`. Le schéma est dans `supabase/`, en
quatre migrations à appliquer dans l'ordre (`001_socle`, `002_extension`,
`003_profil`, `004_sessions`).

Les sessions vivent dans la table `session` (`004_sessions.sql`), lue avec la
clé de service : sans `SUPABASE_SERVICE_KEY`, ou sans cette migration, elles
retombent en mémoire et **un redémarrage du serveur déconnecte tout le monde**.
Le serveur le dit au démarrage, `python -m cvgen doctor` aussi.

**Les courriels de compte** (confirmation d'inscription, mot de passe oublié,
changement d'adresse) sont envoyés par Supabase Auth, et leurs liens doivent
revenir sur Qandi avec le jeton dans la *requête* — le `{{ .ConfirmationURL }}`
des gabarits par défaut met le jeton en fragment `#access_token`, que le serveur
ne voit jamais. À régler dans le tableau de bord, Authentication :

- **URL Configuration** : « Site URL » = `QANDI_URL` (voir `.env.example`), et
  la même adresse dans « Redirect URLs » ;
- **Email Templates → Confirm signup** : le lien devient
  `{{ .SiteURL }}/confirme?token_hash={{ .TokenHash }}&type=signup` ;
- **Email Templates → Reset password** :
  `{{ .SiteURL }}/reinitialiser?token_hash={{ .TokenHash }}&type=recovery` ;
- **Email Templates → Change email address** :
  `{{ .SiteURL }}/confirme?token_hash={{ .TokenHash }}&type=email_change` ;
- **SMTP** : l'expéditeur intégré de Supabase est limité (quelques envois par
  heure, et seulement vers les membres de l'organisation) ; brancher un SMTP
  dans Authentication → SMTP Settings avant d'ouvrir à un inconnu.

Sans ces réglages, l'inscription reste possible mais le lien du courriel
n'aboutit sur aucune page de Qandi. Le pied de page et les mentions lisent
`QANDI_CONTACT` ; `python -m cvgen doctor` dit ce qui manque.

Un compte se supprime depuis Réglages, mot de passe retapé : le bucket est vidé
sous le RLS de la personne, le compte part par `auth.admin.delete_user` (les
cascades effacent les six tables, sessions comprises), puis `donnees/<uid>/`.
Ce qui reste hors de portée : les CV déjà envoyés par courriel, et la clé copiée
dans les options de l'extension Chrome, à retirer soi-même.

Le tableau de bord tient en quatre onglets : **Accueil**, **Trouver**, **Suivre**,
**Réglages**. Thème clair et sombre, au choix.

> ⚠️ La suite de ce README décrit encore l'ancienne interface à sept onglets et le
> chemin par jeton. Elle n'a pas été réécrite après la refonte : ce qui suit est juste
> sur le fond — la veille, le tri, la notation, les coûts — et périmé sur les gestes.

### La veille

Onglet Veille, bouton **Lancer la veille**. Chaque offre retenue a un bouton qui lance
la génération du CV, sans copier-coller.

**Les requêtes viennent de ton profil, pas d'une liste figée dans le code.**
`veille.titres_recherches` dans `profile.json` décrit ce que tu vises ; les dix premiers
intitulés deviennent les requêtes, et le lieu vient de `profile.localisation`. Renseigner
`veille.requetes` reprend la main dessus.

**Deux sources, toutes deux autorisées à être reprises :**

| Source | Statut | Ce qu'il faut |
|---|---|---|
| API France Travail | **Licence Ouverte 2.0**, réutilisation commerciale explicitement autorisée | `FT_CLIENT_ID` / `FT_CLIENT_SECRET` dans `.env`, après inscription sur [francetravail.io](https://francetravail.io/inscription) |
| Boards ATS publics | JSON documenté, sans authentification, publié pour être consommé | la liste des entreprises suivies dans `veille.boards` |

**Le scraping serveur de LinkedIn a été retiré.** Pas à cause des CGU — l'arrêt LeBonCoin
(CA Paris, 2 février 2021) les a écartées pour un visiteur anonyme, et *hiQ v. LinkedIn*
a écarté le CFAA sur de la donnée publique. Mais le **droit sui generis du producteur de
base de données** (art. L.342-1 CPI) s'applique indépendamment des CGU *et* de la
finalité, dès qu'on extrait une partie substantielle de façon répétée. C'est ce fondement
qui a prospéré dans LeBonCoin. Tolérable pour une veille perso à seize requêtes par clic,
intenable dès qu'un tiers paie. LinkedIn reste accessible par le chemin manuel.

**Le tri se fait ici, et il porte le poids.** Un board ATS rend le catalogue mondial de
l'entreprise : mesuré à 1 880 offres récupérées pour 4 retenues. Quatre critères :

- titre hors cible, comparé à tes intitulés visés
- vocabulaire de stage, d'alternance ou de séniorité (`stage`, `stg`, `intern`, `senior`,
  `sr`, `head of`, `lead`, `VIE`, `confirmé`…)
- entreprise dans tes exclusions : défense, aéronautique, grands cabinets, luxe, finance
- **zone géographique**, ajoutée avec les boards ATS : sans elle, 139 des 143 offres qui
  passaient le filtre titre étaient à Washington, San Francisco ou Tokyo. Un lieu absent
  passe — c'est une inconnue, pas un refus. `Remote, US` est en revanche écarté, sans quoi
  le mot *remote* suffirait à le faire passer.

Les motifs utilisent des bornes de mots et ignorent les accents. C'est ce qui fait que
`Hermès` est reconnu comme `hermes`, que `(Sr.)` est attrapé, et qu'`Asia Pacific Labs`
n'est pas confondu avec `Sia`. Le dédoublonnage tient compte du lieu : sans ça, le poste
parisien disparaît derrière son homonyme à Séoul.

`python -m unittest discover tests` couvre ces quatre filtres et le dédoublonnage.

Le score affiché est une **pertinence de tri**, pas un score de match. Il combine la force
de correspondance du titre, la fraîcheur de l'annonce et la localisation. Le vrai score de
match arrive avec le CV.

Tout se règle dans `profile.json`, bloc `veille` : `requetes`, `titres_recherches`,
`titres_exclus`, `entreprises_exclues`, `lieux_acceptes`, `lieux_exclus`, `boards`. Sans
ce bloc, les valeurs par défaut de `cvgen/scout.py` s'appliquent. Ce bloc reste local,
il n'est jamais envoyé au modèle.

### Le chemin Chrome

Charge l'extension une fois, `chrome://extensions` → mode développeur → « Charger
l'extension non empaquetée » → dossier `extension/`.

Ouvre ses réglages et clique **Connecter à Qandi** : l'extension va chercher une clé dans
un onglet Qandi où tu es déjà connecté, par un appel de même origine. Elle ne transite
donc ni par le presse-papier ni par l'écran.

**Cette clé n'est pas ta session**, et c'est le point. Elle ne sait que mettre une
capture en file — elle ne lit aucun CV, aucun profil, aucune candidature. Une seule clé
vive par compte : en refaire une invalide l'ancienne, et la révoquer depuis Réglages ne
déconnecte aucun onglet. Le serveur n'en garde qu'une empreinte SHA-256, donc elle ne
s'affiche qu'une fois, à sa création.

Ensuite, `cvgen.bat` lancé, tu es sur une offre Welcome to the Jungle, Lever, Ashby,
Greenhouse, une page carrière ou n'importe quelle page.

| geste | ce qui se passe |
|---|---|
| clic sur l'icône, ou **Ctrl+Shift+Y** | la fenêtre s'ouvre, lit la page et **montre ce qu'elle a lu** avant d'envoyer quoi que ce soit |
| **Ctrl+Shift+U** | capture directe, sans ouvrir la fenêtre |

La fenêtre dit aussi **par où** elle a lu : une description structurée `JobPosting`, un
bloc reconnu, ou la page entière — trois qualités de capture qui ne se valent pas, et que
le code distinguait déjà sans jamais le dire. Sur le troisième cas elle prévient que la
capture contient sans doute le menu et le pied de page.

Si le serveur ne répond pas, la capture est **gardée dans l'extension** et repart toute
seule dès qu'il revient. Rien n'est perdu.

**Sauf sur LinkedIn.** Le §8.2 de son User Agreement interdit de « develop, support or
use software, devices, scripts, robots or any other means or processes (such as crawlers,
**browser plugins and add-ons** or any other technology) to scrape or copy the Services ».
Les plugins de navigateur sont nommés, et les trois verbes engagent l'auteur de
l'extension autant que son utilisateur. L'extension refuse donc de lire ces pages : elle
n'injecte rien, affiche `STOP`, et ouvre le tableau de bord sur l'onglet de collage avec
le lien déjà rempli. Tu sélectionnes le texte de l'offre, tu le colles, le CV produit est
identique. Un humain qui copie une annonce à laquelle il compte postuler n'actionne aucun
des moyens automatisés que vise la clause.

Le test porte sur le domaine enregistrable et pas sur une sous-chaîne : une page dont
l'URL contient `linkedin` en paramètre reste capturable. Le refus vit dans
`extension/garde.js`, en un seul exemplaire — il était appliqué des deux côtés, le
raccourci clavier par le service worker et la fenêtre par le popup, donc vérifiable
d'aucun. `cd extension && node --test` l'épuise, et vérifie en plus qu'aucune injection
n'est **émise** sur un domaine bloqué : pas une injection annulée ensuite, aucune.

**Compte 50 secondes par offre sur le backend `api`, 5 à 6 minutes sur `cli`.** L'écart
ne vient pas du modèle mais du harnais : le CLI relance un agent complet à chaque appel.
Mesures : 291 s en CLI avec le seul profil, 346 s avec le corpus, contre 51 s en API avec
les deux, corpus compris.

Le prompt est découpé en trois blocs qui n'ont pas la même durée de vie en cache — la
consigne générique, tes sources, puis l'offre. Sur le second CV d'affilée, 61 400 tokens
sont relus depuis le cache au lieu d'être refacturés : **0,297 $ à froid, 0,086 $ à
chaud** sur Sonnet 5 (0,495 $ et 0,144 $ sur Opus 5). Chaque génération écrit sa dépense
réelle dans le bloc `spend` de son `.json`.

Tu peux enchaîner cinq onglets d'affilée sans attendre : le serveur répond tout de suite
et empile. Un seul job tourne à la fois derrière, pour ne pas lancer cinq appels modèle
en parallèle.

### Sans Chrome

```bash
python -m cvgen run --clip
```

Lit l'offre dans le presse-papier. Autres entrées :

```bash
python -m cvgen run --text "texte de l'offre" --url "https://..."
python -m cvgen run --file offres.txt
```

Le mode `--file` accepte plusieurs offres séparées par une ligne de cinq tirets. Une URL
seule sur la première ligne d'un bloc est prise comme source.

Options utiles : `--no-mail`, `--verbose`.

---

## Ce que tu reçois

Un mail par offre, au courriel de ton profil, objet `[CV] Entreprise - Poste - match 72/100`. Dans le corps :
l'entreprise et l'intitulé exact, le score et ce qui coûte des points, l'angle retenu,
les mots-clés de l'offre effectivement repris dans le CV, ce que l'offre demande et que
tu n'as pas, l'adresse de candidature, la lettre. Le PDF en pièce jointe.

Tout est aussi écrit dans `out/AAAA-MM-JJ/` : le PDF, un `.md` avec le même débriefing,
un `.json` avec la trace complète.

---

## Obsidian

Optionnel. Renseigne `OBSIDIAN_VAULT` dans `.env`, puis :

```bash
cd "C:\Users\mathi\Documents\Projets Perso\CV" ; python -m cvgen obsidian --history
```

Ça crée dans le vault :

```
CV/
├─ 00 - Profil.md          ton profil en JSON dans un bloc éditable
├─ 00 - Regles.md          les garde-fous appliqués en Python
└─ Candidatures/
   └─ 2026-08-01 - chain_of_events - gtm_engineer.md
```

Chaque note de candidature porte un frontmatter interrogeable en Dataview (`entreprise`,
`poste`, `score`, `statut`, `date`, `langue`, `angle`, `contact`, `url`), puis le CV en
clair, la lettre, les mots-clés repris et les manques. Ensuite chaque génération y dépose
sa note automatiquement.

Le profil fait l'aller-retour : tu modifies le bloc JSON dans Obsidian, `--import` le
relit et écrase `profile/profile.json`. Ce que tu écris **en dehors** des marqueurs
`<!-- cvgen:debut -->` et `<!-- cvgen:fin -->` n'est jamais écrasé, tu peux annoter la
note librement.

Un vault absent ou mal renseigné ne fait jamais échouer une génération : le PDF et le
mail partent quand même, le pipeline se contente de signaler que le vault est ignoré.

## Ce qui est prouvé, et ce qui ne l'est pas

Une recherche multi-sources avec vérification adversariale a passé 120 affirmations au
crible. **5 ont survécu, 20 ont été tuées.** Autant écrire ce qui tient et ce qui ne tient
pas, plutôt que de répéter le folklore ATS.

**Ce qui est appuyé par une source primaire** (documentation Textkernel/Sovren Tx, un
éditeur de parser, donc déclaration d'éditeur et non mesure indépendante) :

- La mise en page en colonnes est documentée comme un défaut du CV, code qualité 433,
  bande « Fatal Problems Found ». Nuance importante : « fatal » note la qualité de
  rédaction, **pas** un échec de parsing. La doc précise que ces constats « may not have
  caused an actual parsing problem ». Une contrainte gratuite à respecter, pas un couperet.
- Le seul fait qu'un document soit un PDF déclenche un signalement qualité, code 300,
  bande « Major ». Il n'existe **aucun code équivalent pour DOCX, RTF ou TXT** dans tout
  le référentiel. Le même éditeur écrit : « If you want to minimize conversion problems,
  don't use PDF documents ». D'où l'export DOCX en complément.
- Un document sans calque texte échoue **durement** : classé `ovIsImage` parmi les
  erreurs, aux côtés de `ovCorrupt` et `ovIsEncrypted`, lisible uniquement via une option
  OCR payante. C'est le seul mode d'échec dur documenté, et la seule chose qui justifie
  une porte de contrôle automatique.

**Le mythe démonté.** Le « 99 % des Fortune 500 utilisent un ATS » et son dérivé
« 75 % des CV rejetés par un robot » ne sont jamais mesurés. Le white paper HBS/Accenture
*Hidden Workers*, source académique que tout le monde cite en aval, attribue lui-même le
chiffre à un billet de blog de Jobscan, un éditeur de logiciel de rédaction de CV
(note de fin 79). Le chiffre marketing d'un vendeur a été blanchi en citation
universitaire. Cet outil n'optimise donc contre aucun couperet automatique.

Les chiffres défendables sont ailleurs : 63 % des employeurs sondés utilisent un système
de gestion des candidatures, plus de 90 % d'entre eux s'en servent pour filtrer ou classer
au premier passage, et 88 % à 94 % déclarent écarter des candidats qualifiés faute de
correspondance exacte avec la fiche de poste. Auto-déclaré, collecté en janvier-février
2020, échantillon massivement grandes entreprises, France absente.

**Ce qui n'est appuyé par rien et reste codé en dur ici** : que le matching soit une
correspondance de chaîne exacte plutôt qu'un embedding sémantique, la contrainte d'une
page, le barème de scoring. Les deux thèses opposées sur le matching ont été réfutées 0-3.
Le ferré à gauche reste justifié indépendamment : des blancs étirés dégradent l'extraction
quelle que soit la méthode de correspondance en aval.

**Ce qui a été explicitement écarté après réfutation** : le choix d'une bibliothèque
d'extraction sur la foi de benchmarks, un seuil chiffré de détection de casse d'encodage,
et le filtre automatique sur trou d'emploi de plus de six mois. Aucun ne déclenche de
changement ici.

Limite honnête : toutes les preuves de la première liste viennent d'**un seul éditeur**.
Rien de vérifié ne concerne les parsers de Workday, Greenhouse, Lever, Ashby ou
SmartRecruiters, qui sont précisément ceux que tu rencontreras. Ne présente jamais ces
constats comme « le comportement des ATS ».

## Les choix, et pourquoi

**Le modèle ne fabrique jamais la mise en page.** Il rend un JSON de contenu validé par
schéma, un renderer déterministe pose le texte bloc par bloc. C'est ce qui rend l'ATS-safety
structurelle : produire un tableau, une image ou un ordre de lecture non linéaire est
impossible, pas seulement découragé.

**fpdf2 plutôt que WeasyPrint, Typst ou Chrome headless.** Pur Python, aucun binaire
système à installer, aucune dépendance réseau.

**Le template est répliqué au point près.** La géométrie vient de
`CV_Mathieu_Haye_AI_Builder_Prose_ATS`, mesurée dans le PDF d'origine : bandeaux `#E6EBEF`
de 24 pt de 47,2 à 548,1 pt, nom 22 pt gras, corps 8,9 pt, interligne 12,7 pt, intitulés
de poste en majuscules séparés par des barres, descriptif d'entreprise en italique, amorces
en gras dans les puces, pied de page avec contact et pagination.

**Arial embarquée, pas Poppins.** Poppins n'est pas installée sur la machine et la version
présente dans le PDF de référence est un sous-ensemble incomplet, inutilisable pour du
texte arbitraire. Arial est la plus proche visuellement, présente partout, et s'extrait
sans surprise. Repli automatique sur Calibri puis sur Helvetica si elle manque.

**Texte ferré à gauche, jamais justifié.** `multi_cell` justifie par défaut, ce qui étire
les blancs : l'extraction rend alors `prompt  engineering` avec deux espaces, et un ATS qui
matche la chaîne exacte rate le mot-clé. Vérifié, ça faisait échouer 1 expression testée
sur 10. En ferré à gauche, les 10 passent.

**Porte de contrôle après le rendu.** Le PDF écrit est rouvert, son texte ré-extrait, et
le rendu échoue bruyamment si le calque texte est vide, si le nom ou l'email manquent, ou
si l'ordre d'apparition des sections diverge de l'ordre de rendu. Ce dernier point est
l'invariant mono-colonne testé plutôt que supposé : le jour où quelqu'un ajoute un encadré
latéral, ça casse ici et pas chez le recruteur. Le résultat remonte dans le mail et dans
la file de relecture.

**Un DOCX à côté du PDF.** Produit depuis le même dictionnaire de contenu, une colonne,
aucun tableau, aucune image, mêmes intitulés de section. Le PDF reste le format par défaut
pour un envoi à un humain, le DOCX se joint quand un formulaire l'accepte.

**Deux pages au plafond, une page visée.** Le renderer tente d'abord une seule page aux
trois corps les plus confortables. S'il n'y arrive pas, il passe à deux pages en repartant
de la taille la plus lisible, plutôt que d'écraser le texte pour tenir. En dernier recours
il coupe dans un ordre défini (certifications, projets, puis les puces des expériences les
plus anciennes) et te dit ce qu'il a coupé dans le mail.

**Extension Chrome plutôt que scraping serveur.** L'extension lit la page que tu consultes
déjà, dans ta propre session : le site ne voit qu'une navigation humaine. Pas de
`host_permissions` sur un site d'emploi, `activeTab` seul, injection déclenchée par ton
geste et par rien d'autre. Le capteur privilégie le bloc JSON-LD `JobPosting` que la
plupart des sites publient, et retombe sur une liste de sélecteurs classés par priorité —
pas par taille, sans quoi une page de recherche ferait capturer les 25 offres de la
colonne de gauche plutôt que celle qui est ouverte.

**Et un refus dur sur LinkedIn**, dont les conditions nomment explicitement les extensions
de navigateur. Détecter pour bloquer plutôt que pour avertir : un avertissement
franchissable n'exonère de rien et prouve au contraire qu'on avait identifié le cas. Le
repli est le collage manuel, qui reste hors de portée de la clause.

**Pas de RAG.** Ton profil est petit et stable. Les anciens CV sont extraits une fois vers
`profile/corpus.txt` et injectés en entier. Relance `ingest` quand un document change.

**Le profil est filtré avant l'envoi au modèle.** `cvgen/sources.py` applique une whitelist
de clés. La voie Asie, les fourchettes de salaire, les arbitrages en cours et les offres
suivies ne quittent jamais ta machine. Une clé ajoutée plus tard au JSON n'est pas envoyée
tant qu'elle n'est pas explicitement autorisée.

**L'offre est traitée comme une donnée hostile.** Le CLI est lancé avec `--tools ""`,
`--strict-mcp-config` et `--disable-slash-commands`. Une offre qui contiendrait des
instructions cachées ne peut rien déclencher, et le modèle a pour consigne de le signaler.

---

## Garde-fous de contenu

Une réponse du modèle qui viole une de ces règles est rejetée et redemandée, jusqu'à trois
fois. Ce n'est pas de la consigne de prompt, c'est de la validation en Python. Ça compte,
parce que le corpus injecté contient réellement les formulations fautives : 8 occurrences
d'« alternance », 5 de « chinois », 4 de « mandarin », et des niveaux d'anglais chiffrés.

- e-Enfance / 3018 associé à Salesforce sans mention d'un build custom. Le contrôle porte
  sur tout le document, lettre comprise, par fenêtre glissante autour de chaque mention.
  « remplacement » seul ne suffit pas à désarmer la règle
- PPC Digital présenté comme une agence, une startup ou une co-fondation
- Bloomberg Market Concepts, double diplôme GEM, MSc Albert School x Mines Paris-PSL
- vocabulaire d'alternance : alternance, alternant, apprenti, work-study, contrat de pro
- Chine, chinois, mandarin, Singapour, HSK, V.I.E. dans le CV ou la lettre
- diplôme en cours sur un CV CDI temps plein
- niveau d'anglais chiffré tant que le Cambridge n'est pas passé
- certification absente des sources, ou présentée comme acquise sans « (en cours) »
- score hors bornes, CV sans expérience, expérience sans puce, bloc obligatoire vide
- types incorrects : une section `languages` rendue en chaîne au lieu d'une liste produit
  un PDF illisible qui partirait quand même par mail. Le schéma du CLI ne couvre pas le
  chemin de repli où la réponse est extraite en texte, donc les types sont revérifiés

Les motifs utilisent des bornes de mots. C'est ce qui distingue « **apprenti** » de
« apprentissage automatique », et « **Chine** » de « ma**chine** learning. Un test de
sous-chaîne brute est faux dans les deux sens et bloquerait toutes les offres qui parlent
de machine learning.

---

## Dépannage

| Symptôme | Cause |
|---|---|
| `le CLI claude n'a pas repondu en 900s` | anormal. Vérifie que `llm.py` utilise bien `--append-system-prompt` et pas `--system-prompt` : la seconde forme remplace le prompt système par défaut, ce qui casse la sortie structurée et fait attendre le CLI indéfiniment |
| `le CLI claude n'est pas authentifie` | `claude setup-token`, puis le token dans `.env` sous `CLAUDE_CODE_OAUTH_TOKEN` |
| `401 Invalid bearer token` | le token de `.env` est refusé. Un token valide commence par `sk-ant-oat01-` |
| Badge `OFF` dans Chrome | le serveur ne tourne pas, double-clique `cvgen.bat`. La capture est gardée et repart seule |
| Badge `!` | extension pas encore connectée, ou page interne du navigateur (`chrome://`, `about:`) |
| Badge `STOP` | site dont les conditions interdisent aux extensions de copier les pages. La fenêtre affiche la marche à suivre : sélectionne le texte de l'offre et colle-le dans Qandi |
| Badge `KO` | page trop courte, ou lecture impossible. La fenêtre dit lequel des deux, et combien de signes il manque |
| `page trop courte, capture incomplete` | l'offre n'était pas encore chargée, recharge et recommence |
| Le mail ne part pas | `SMTP_APP_PASSWORD` doit être un mot de passe d'application, 16 caractères |

Diagnostic complet : `python -m cvgen doctor`.

---

## Limites connues

- Un seul job à la fois. Cinq offres d'affilée prennent cinq fois le temps d'une.
- La file est en mémoire. Si tu coupes le serveur, les jobs en attente sont perdus.
- Le template autorise deux pages et le pied de page, deux choses que ton brief interdisait
  au nom de l'ATS. C'est un arbitrage assumé. Techniquement ça reste extractible : bandeaux
  et pied de page sont du vectoriel et du vrai texte, aucune image, ordre de lecture
  linéaire vérifié. Le risque résiduel porte sur les parseurs anciens.
- Le corpus fait environ 86 000 caractères, soit 41 313 tokens, **66 % de l'entrée**.
  Sur l'abonnement il ne coûte rien ; sur l'API il est cacheable et ne coûte donc plus
  grand-chose non plus une fois chaud. Le vrai poste de coût après cache est la
  **sortie** : 0,064 $ sur les 0,086 $ d'une génération à chaud. Le levier est `effort`
  dans `cvgen/llm.py`, pas la taille du prompt.
- Le TTL de cache est volontairement différent selon le bloc. Une heure sur la consigne
  générique, qui est partagée par tous les appels et donc toujours chaude ; cinq minutes
  sur tes sources, parce que l'écriture en TTL 1 h coûte 2× et qu'une génération isolée
  paierait alors le double du prix sans cache. Mesuré, pas supposé.
- Le score est produit par le modèle avec un barème imposé. C'est un indicateur de tri,
  pas une vérité.
