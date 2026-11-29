# Qandi

> **In English.** Qandi turns a job posting into a CV and cover letter tailored to it,
> scores the match, and tracks the application until it gets an answer. Its core rule is
> enforced in code, not in the prompt: it never fabricates anything about the candidate.
> Unsupported claims go to `missing_info`, missing skills go to `missing_requirements`
> instead of the CV, scores are summed in Python, and quotes from uploaded CVs are checked
> against the source file. Python 3.12, Supabase (forced RLS, multi-tenant), Claude via
> the API or the headless `claude` CLI, deterministic ATS-safe PDF rendering, a Chrome
> extension. 497 Python tests + 24 Node tests. The docs below are in French.
> Licensed under AGPL-3.0.

Qandi transforme une offre d'emploi en **un CV et une lettre adaptés à cette offre**,
note l'offre sur deux axes, et suit la candidature jusqu'à sa réponse.

Il ne postule à la place de personne. Il ne cherche pas à produire beaucoup de
candidatures : il produit **peu de candidatures vérifiables**.

**Il n'invente jamais rien sur la personne.** Ce n'est pas une intention, c'est une
contrainte à trois niveaux : le modèle a l'ordre d'écrire ce qu'il ne peut pas étayer
dans `missing_info` au lieu de combler le trou ; une compétence demandée par l'offre et
absente du profil va dans `missing_requirements`, jamais dans le CV ; les scores sont
additionnés en Python, et les citations d'un CV déposé sont cherchées dans le fichier,
en Python. Le profil est la source de vérité, et aucun modèle n'a le droit d'y écrire
seul : tout ce qui vient d'un modèle est une proposition qu'un humain accepte.

Le cahier des charges (`CAHIER-DES-CHARGES.md`) décrit ce que l'outil fait, écran par
écran. Ce README dit comment le faire tourner.

---

## Ce que voit un abonné

Un compte (courriel, mot de passe), puis un parcours d'accueil en cinq volets : qui tu
es, ton CV (jusqu'à dix documents, lus et cités phrase par phrase), une relecture de ce
qui entre, une discussion avec le modèle sur ce que le CV ne dit pas, et où tu veux
aller. Ensuite quatre onglets :

| Onglet | Ce qu'il fait |
|---|---|
| **Accueil** | ce qui attend une décision, et rien d'autre : CV prêts pas envoyés, candidatures sans réponse depuis dix jours, pistes à évaluer, questions sans réponse |
| **Trouver** | trois portes vers la même chose : lancer la veille (France Travail, boards ATS), coller un lien, coller le texte d'une offre LinkedIn. Chaque offre est pré-évaluée avant de dépenser une rédaction |
| **Suivre** | le tableau, de « repérée » à « offre » ; une carte s'ouvre sur son débrief (les deux notes, ce qui a été repris, ce qui manque, la lettre) |
| **Réglages** | déposer un CV, relier l'extension Chrome, le compteur du mois, le compte (mot de passe, adresse, suppression) |

Le profil — identité, cible, ce que les CV ont donné, les questions en attente — est
derrière l'adresse en haut à droite (« Profil » sur téléphone). Thème clair et sombre.
Un pied de page mène à l'aide, la confidentialité, les conditions et les mentions ;
les crochets en terre de ces pages sont à remplir par l'éditeur avant d'ouvrir.

---

## Faire tourner Qandi

### 1. Python et dépendances

Python 3.12, puis :

```bash
pip install -r requirements.txt
cp .env.example .env
```

`.env.example` documente chaque variable ; ce qui suit ne reprend que l'essentiel.

### 2. Supabase : la base, les comptes, les documents

Qandi est multi-locataire depuis le 31 août 2026 : il n'y a pas de jeton global, il y a
des comptes. Ce que ça garantit, et comment :

- ton profil, tes offres, tes CV et tes documents n'appartiennent qu'à ton compte, et
  ce n'est pas une promesse de code : c'est Postgres qui refuse (*row level security*).
  Un filtre oublié dans l'application ne rend rien ;
- le navigateur ne reçoit **jamais** de jeton, seulement un identifiant de session
  opaque dans un cookie `httponly`, qui meurt à la déconnexion ou après trente jours ;
- l'extension a sa **propre clé**, révocable seule, qui ne sait faire qu'une chose :
  mettre une offre en file.

Crée un projet Supabase, puis dans `.env` : `SUPABASE_URL`, `SUPABASE_ANON_KEY` (celle
que porte le navigateur, qui n'ouvre rien sans RLS) et `SUPABASE_SERVICE_KEY` (celle
qui voit tout : elle ne sert qu'à une liste explicite de quatre opérations,
`adapters/base.service()`, jamais à servir une requête d'utilisateur).

Applique ensuite les six migrations de `supabase/`, dans l'ordre, dans l'éditeur SQL du
projet. Chacune est idempotente et son en-tête dit pourquoi elle existe :

| Migration | Ce qu'elle pose |
|---|---|
| `001_socle.sql` | les tables (`profil`, `candidature`, `question`, …), le RLS forcé, le bucket `documents` |
| `002_extension.sql` | l'empreinte de la clé d'extension, distincte du jeton de session |
| `003_profil.sql` | l'état du parcours d'accueil et le profil comme donnée de base |
| `004_sessions.sql` | la table `session` : les sessions survivent au serveur |
| `005_quota.sql` | `compter_generation` : le plafond mensuel s'applique en une transaction |
| `006_entretien.sql` | `tour`, `pourquoi`, `exemple` sur `question` : la discussion a des tours |

Le code **tolère** une migration absente et le dit : sans `004`, les sessions vivent en
mémoire et un redémarrage déconnecte tout le monde (le serveur l'écrit au démarrage,
`doctor` aussi) ; sans `005`, le quota n'est pas compté ; sans `006`, les questions
n'ont pas de tour. Quatre scripts vérifient la vraie instance, sans appel modèle sauf
le dernier : `verifier_isolation.py` (la base isole-t-elle ?), `verifier_application.py`
(l'application isole-t-elle ce que la base isole ?), `verifier_sessions.py` (le
magasin de sessions tient-il ?), `verifier_parcours.py` (d'un compte vide à un CV).

### 3. Le modèle

Le générateur pilote le binaire `claude` en mode headless (`CVGEN_ENGINE=cli`), ce qui
consomme un abonnement Claude, ou appelle l'API directement (`CVGEN_ENGINE=api`,
`ANTHROPIC_API_KEY`). En mode CLI :

```bash
claude setup-token
```

affiche un token longue durée à coller dans `.env` sous `CLAUDE_CODE_OAUTH_TOKEN`. Le
sous-processus est lancé avec un environnement nettoyé des variables `CLAUDE_CODE_*`
héritées, sauf celle-là, et avec `--tools ""`, `--strict-mcp-config` et
`--disable-slash-commands` : une offre qui contiendrait des instructions cachées ne
peut rien déclencher.

Compte 50 secondes par CV en `api`, 5 à 6 minutes en `cli` — l'écart vient du harnais,
qui relance un agent complet à chaque appel, pas du modèle. Le prompt est découpé en
trois blocs de durées de cache différentes (consigne, sources, offre) : sur l'API, le
second CV d'affilée relit les sources depuis le cache au lieu de les refacturer.

### 4. Vérifier

```bash
python -m cvgen --compte adresse@exemple.fr doctor
```

`--compte` se place avant la commande (ou dans `QANDI_COMPTE`) ; `doctor` demande le
mot de passe (jamais en argument ni en variable d'environnement) et vérifie, dans l'ordre : le profil du compte, le corpus, les
documents sources, le binaire `claude` et son authentification (ou la clé API), fpdf2,
les polices du PDF, chaque source de veille et le nombre de requêtes dérivées du
profil, le SMTP, la table des sessions, le plafond mensuel, l'adresse publique, le
contact, le vault Obsidian. Il décrit, il ne tombe pas : chaque ligne est `ok` ou `KO`
avec sa raison, et le code de sortie compte les `KO`.

### 5. Lancer

```bash
python -m cvgen serve
```

Le serveur écoute sur `CVGEN_PORT` (8765) ; `http://127.0.0.1:8765/` montre la page
publique à un inconnu et envoie quelqu'un d'entré sur son accueil. Sur un poste Windows,
`cvgen.bat` fait la même chose en double-clic (il vérifie Python, installe les
dépendances au premier lancement, ouvre le navigateur sur `/entrer`) ; c'est un
confort de poste, pas le mode d'exploitation.

---

## Mettre en ligne

Il ne reste que des réglages, pas du code. Dans `.env` :

| Variable | Pourquoi |
|---|---|
| `QANDI_HTTPS=1` | derrière HTTPS, le cookie de session part en `secure`. Pas avant : en local le serveur est en clair et un cookie `secure` n'y serait jamais renvoyé — personne ne pourrait entrer, sans aucun message |
| `QANDI_URL=https://…` | l'adresse publique, sans barre finale : c'est elle que portent les liens des courriels de Supabase Auth. Vide, c'est `http://127.0.0.1:<port>`, ce qui suffit en local |
| `QANDI_CONTACT` | l'adresse à laquelle écrire quand on est bloqué. Vide : aucun lien de contact dans le pied de page, et `doctor` le marque `KO` |
| `QANDI_GENERATIONS_PAR_MOIS` | le plafond de CV rédigés par compte et par mois (30). Chaque génération est un appel modèle payé |
| `CVGEN_MAIL=0`, ou un SMTP propre | le CV part **au courriel du profil de la personne**, jamais à une adresse du `.env`. `SMTP_USER` et `SMTP_APP_PASSWORD` (un mot de passe d'application, pas celui du compte) ; sans eux, tout fonctionne et le PDF reste dans Qandi |
| `OBSIDIAN_VAULT` **vide** | une note avec le CV en clair irait dans le vault de l'exploitant, hors de portée de la suppression de compte. `doctor` le marque `KO` dès que `QANDI_URL` est posée |
| `QANDI_EXPLOITANT=1` | pour toi seulement : Réglages montre alors les notes d'exploitation (« applique `004_sessions.sql` » quand les sessions vivent en mémoire). Un abonné ne les voit pas |

### Les courriels de compte

La confirmation d'inscription, le mot de passe oublié et le changement d'adresse sont
envoyés par Supabase Auth, et leurs liens doivent revenir sur Qandi avec le jeton dans
la *requête* : le `{{ .ConfirmationURL }}` des gabarits par défaut met le jeton en
fragment `#access_token`, que le serveur ne voit jamais. Dans le tableau de bord,
Authentication :

- **URL Configuration** : « Site URL » = `QANDI_URL`, et la même adresse dans
  « Redirect URLs » ;
- **Email Templates → Confirm signup** :
  `{{ .SiteURL }}/confirme?token_hash={{ .TokenHash }}&type=signup` ;
- **Email Templates → Reset password** :
  `{{ .SiteURL }}/reinitialiser?token_hash={{ .TokenHash }}&type=recovery` ;
- **Email Templates → Change email address** :
  `{{ .SiteURL }}/confirme?token_hash={{ .TokenHash }}&type=email_change` ;
- **SMTP** : l'expéditeur intégré de Supabase est limité (quelques envois par heure,
  et seulement vers les membres de l'organisation) ; brancher un SMTP dans
  Authentication → SMTP Settings avant d'ouvrir à un inconnu.

Sans ces réglages, l'inscription reste possible mais le lien du courriel n'aboutit sur
aucune page de Qandi. Si la confirmation par courriel est désactivée chez Supabase, la
personne entre directement après l'inscription.

### Ce que le code ne fait pas encore

Pas d'abonnement ni de paiement : la page publique n'affiche aucun prix, parce qu'un
prix pour un bouton qui n'encaisse rien ment. Le plafond mensuel est le seul garde-fou
de coût. Les pages légales portent des crochets en terre (`[Éditeur]`, `[Hébergeur]`,
`[Région du projet Supabase]`, `[Contact]`) que seul l'éditeur peut remplir.

---

## Exploiter

### Les sources de la veille

**Deux sources, toutes deux autorisées à être reprises.** L'API France Travail, sous
Licence Ouverte 2.0 (réutilisation commerciale explicitement autorisée) : `FT_CLIENT_ID`
et `FT_CLIENT_SECRET` dans `.env`, après inscription sur
[francetravail.io](https://francetravail.io/inscription). Les boards ATS publics
(Greenhouse, Lever, Ashby) : du JSON documenté, sans authentification, publié pour être
consommé.

Les requêtes viennent des intitulés que chaque personne a tapés à « Où tu veux aller »
(les dix premiers), et du lieu de son profil. Sans intitulé, la veille cherche sur une liste
par défaut gravée dans `watch.DEFAULT_VEILLE` — et Trouver le dit.

**Le tri se fait ici, et il porte le poids.** Un board ATS rend le catalogue mondial de
l'entreprise : mesuré à 1 880 offres récupérées pour 4 retenues. Quatre critères — le
titre hors cible, le vocabulaire de stage, d'alternance ou de séniorité, l'entreprise
exclue, la zone géographique (sans elle, 139 des 143 offres qui passaient le filtre
titre étaient à Washington, San Francisco ou Tokyo). Les motifs utilisent des bornes de
mots et ignorent les accents ; le dédoublonnage tient compte du lieu. La pertinence
affichée sur Trouver est un score de tri (titre, fraîcheur, lieu), pas un score de match
: le vrai score arrive avec l'évaluation, puis avec le CV.

**Le scraping serveur de LinkedIn a été retiré**, et l'extension refuse d'y lire. Pas à
cause des CGU seules : le droit sui generis du producteur de base de données
(art. L.342-1 CPI) s'applique indépendamment des CGU et de la finalité dès qu'on
extrait une partie substantielle de façon répétée, et c'est ce fondement qui a prospéré
dans l'arrêt LeBonCoin (CA Paris, 2 février 2021). Une offre LinkedIn entre à la main :
la personne sélectionne le texte, le colle, et le CV produit est identique.

### L'extension Chrome

Elle arrive sur le Web Store ; en attendant, elle s'installe depuis le dossier
`extension/` : `chrome://extensions`, interrupteur « Développeur », « Charger
l'extension non empaquetée ». Ses réglages ont un bouton **Connecter à Qandi** : elle
va chercher une clé dans un onglet Qandi où la personne est déjà connectée, par un appel
de même origine, sans passer par le presse-papier ni l'écran.

**Cette clé n'est pas la session.** Elle ne sait que mettre une capture en file — elle
ne lit aucun CV, aucun profil, aucune candidature. Une seule clé vive par compte ; en
refaire une invalide l'ancienne, la révoquer depuis Réglages ne déconnecte aucun onglet.
Le serveur n'en garde qu'une empreinte SHA-256, donc elle ne s'affiche qu'une fois.

| geste | ce qui se passe |
|---|---|
| clic sur l'icône, ou **Ctrl+Shift+Y** | la fenêtre s'ouvre, lit la page et **montre ce qu'elle a lu** avant d'envoyer quoi que ce soit |
| **Ctrl+Shift+U** | capture directe, sans ouvrir la fenêtre |

Elle dit par où elle a lu (un `JobPosting` structuré, un bloc reconnu, ou la page
entière) et prévient, dans le troisième cas, que la capture contient sans doute le menu
et le pied de page. Si le serveur ne répond pas, la capture est gardée dans l'extension
et repart seule dès qu'il revient. Sur LinkedIn elle n'injecte rien, affiche `STOP`, et
ouvre Qandi sur la porte de collage avec le lien déjà rempli. Le refus vit dans
`extension/garde.js`, en un seul exemplaire ; `cd extension && node --test` l'épuise.

### Sans Chrome

```bash
python -m cvgen --compte adresse@exemple.fr run --clip
python -m cvgen --compte adresse@exemple.fr run --text "texte de l'offre" --url "https://…"
python -m cvgen --compte adresse@exemple.fr run --file offres.txt
```

Même compte, même mot de passe, même RLS que le navigateur. `--file` accepte plusieurs
offres séparées par une ligne de cinq tirets. Options : `--no-mail`, `--verbose`.
`python -m cvgen --compte … ingest` reconstruit le corpus depuis les documents sources
du compte ; `… review` résume les candidatures en console et ouvre Suivre dans le
navigateur (`--no-open` pour s'en passer).

### Ce que reçoit la personne

Un courriel par offre, à l'adresse de son profil, objet
`[CV] Entreprise - Poste - match 72/100` : l'entreprise et l'intitulé exact, le score et
ce qui coûte des points, l'angle retenu, les mots-clés repris, ce que l'offre demande et
qu'elle n'a pas, l'adresse de candidature, la lettre. Le PDF en pièce jointe, avec un
DOCX à côté quand un formulaire l'accepte. Le PDF de référence vit dans le bucket
`documents`, sous `<uid>/<uuid>.pdf` ; le débrief est sur Suivre.

### Obsidian

Optionnel, **pour un poste personnel seulement** (voir « Mettre en ligne »).
`OBSIDIAN_VAULT` dans `.env`, puis `python -m cvgen --compte … obsidian` exporte le
profil et les règles dans le vault ; chaque génération y dépose ensuite sa note, avec
un frontmatter Dataview. `--import` relit le profil depuis la note. `--history` n'est
plus disponible : les documents vivent en base et dans le bucket, plus dans un dossier.

### Supprimer un compte

Depuis Réglages, mot de passe retapé : le bucket est vidé sous le RLS de la personne, le
compte part par `auth.admin.delete_user` (les cascades effacent les six tables, sessions
comprises), puis `donnees/<uid>/`. Ce qui reste hors de portée : les CV déjà envoyés par
courriel, et la clé copiée dans les options de l'extension, à retirer soi-même.

---

## Les choix, et pourquoi

**Le modèle ne fabrique jamais la mise en page.** Il rend un JSON de contenu validé par
schéma ; un renderer déterministe (fpdf2, pur Python, aucun binaire) pose le texte bloc
par bloc. Produire un tableau, une image ou un ordre de lecture non linéaire est
impossible, pas seulement découragé.

**Texte ferré à gauche, jamais justifié.** La justification étire les blancs :
l'extraction rend alors `prompt  engineering` avec deux espaces, et un ATS qui matche la
chaîne exacte rate le mot-clé. Vérifié : ça faisait échouer une expression testée sur
dix.

**Porte de contrôle après le rendu.** Le PDF écrit est rouvert, son texte ré-extrait, et
le rendu échoue bruyamment si le calque texte est vide, si le nom ou le courriel
manquent, ou si l'ordre des sections diverge de l'ordre de rendu — l'invariant
mono-colonne est testé, pas supposé.

**Deux pages au plafond, une page visée.** Le renderer tente une page aux trois corps
les plus confortables, passe à deux en repartant de la taille la plus lisible, et coupe
en dernier recours dans un ordre défini (certifications, projets, puis les puces les
plus anciennes) en disant ce qu'il a coupé.

**Le profil est filtré avant l'envoi au modèle.** Une liste blanche de clés : ce que la
personne a noté pour elle (salaires, arbitrages, offres suivies) ne quitte jamais la
base. Une clé ajoutée plus tard n'est pas envoyée tant qu'elle n'est pas autorisée.

**Pas de RAG.** Le profil est petit et stable. Les CV déposés sont extraits une fois vers
un corpus d'au plus 120 000 signes, injecté en entier.

**Les polices du site sont servies par Qandi** (`cvgen/web/static/fonts/`, woff2 latin
et latin-ext) : un site français avec une politique de confidentialité ne livre pas
l'adresse IP de chaque visiteur à Google pour trois fichiers.

---

## Garde-fous de contenu

Une réponse du modèle qui viole une règle est rejetée et redemandée, jusqu'à trois
fois. Ce n'est pas de la consigne de prompt, c'est de la validation en Python
(`cvgen/core/rules.py`). Les règles **dérivent du profil de chaque personne**, rien n'y
nomme quelqu'un :

- une certification déclarée non obtenue ne peut pas apparaître ; une certification
  en cours doit porter « (en cours) » ;
- les `garde_fous` du profil : sujets à taire, associations trompeuses, vocabulaire
  banni, chacun avec sa portée (document entier, lettre, certifications) et sa clause
  « sauf si » ;
- score hors bornes, CV sans expérience, expérience sans puce, bloc obligatoire vide,
  types incorrects (une section rendue en chaîne au lieu d'une liste produit un PDF
  illisible qui partirait quand même).

Les motifs utilisent des bornes de mots : « apprenti » n'attrape pas « apprentissage
automatique », « Chine » n'attrape pas « machine learning ». Un test de sous-chaîne
brute serait faux dans les deux sens.

---

## Ce qui est prouvé, et ce qui ne l'est pas

Une recherche multi-sources avec vérification adversariale a passé 120 affirmations au
crible sur les ATS. Cinq ont survécu, vingt ont été tuées.

**Appuyé par une source primaire** (la documentation Textkernel/Sovren, un éditeur de
parser — déclaration d'éditeur, pas mesure indépendante) : la mise en page en colonnes
est documentée comme défaut de qualité, sans être un échec de parsing ; le seul fait
qu'un document soit un PDF déclenche un signalement qualité, sans équivalent pour DOCX
(d'où l'export DOCX en complément) ; un document sans calque texte échoue durement.
C'est le seul mode d'échec dur documenté, et la seule chose qui justifie une porte de
contrôle automatique.

**Le mythe démonté.** « 75 % des CV rejetés par un robot » n'est jamais mesuré : le
white paper HBS/Accenture *Hidden Workers* attribue lui-même le chiffre à un billet de
blog d'un éditeur de logiciel de rédaction de CV. Cet outil n'optimise donc contre aucun
couperet automatique. Les chiffres défendables : 63 % des employeurs sondés utilisent un
ATS, plus de 90 % d'entre eux s'en servent pour filtrer au premier passage — auto-déclaré,
2020, grandes entreprises, France absente.

**Ce qui reste codé en dur sans preuve** : la correspondance de chaîne exacte plutôt
qu'un embedding, la contrainte d'une page, le barème. Toutes les preuves viennent d'un
seul éditeur ; rien de vérifié ne concerne Workday, Greenhouse, Lever ou Ashby.

---

## Dépannage

| Symptôme | Cause |
|---|---|
| `le CLI claude n'a pas repondu en 900s` | anormal. Vérifie que `llm.py` utilise `--append-system-prompt` et pas `--system-prompt` : la seconde forme remplace le prompt système et casse la sortie structurée |
| `le CLI claude n'est pas authentifie` | `claude setup-token`, puis le token dans `.env` sous `CLAUDE_CODE_OAUTH_TOKEN` |
| `401 Invalid bearer token` | le token de `.env` est refusé. Un token valide commence par `sk-ant-oat01-` |
| « Les sessions vivent en mémoire » au démarrage | `SUPABASE_SERVICE_KEY` absente, ou `004_sessions.sql` pas appliquée |
| Le lien du courriel de confirmation n'aboutit nulle part | gabarits Supabase pas réglés, ou `QANDI_URL` absente des Redirect URLs (voir « Les courriels de compte ») |
| Badge `OFF` dans Chrome | le serveur ne tourne pas. La capture est gardée et repart seule |
| Badge `!` | extension pas encore connectée, ou page interne du navigateur |
| Badge `STOP` | site dont les conditions interdisent aux extensions de copier les pages : colle le texte dans Trouver |
| Badge `KO` | page trop courte, ou lecture impossible. La fenêtre dit lequel des deux |
| Le courriel ne part pas | `SMTP_APP_PASSWORD` doit être un mot de passe d'application, 16 caractères |
| 402 sur une génération | le plafond mensuel est atteint ; Réglages dit quand le compteur repart |

Diagnostic complet : `python -m cvgen --compte … doctor`.

---

## Vérifier le code

```bash
python -m unittest discover -s tests      # 497 tests, sur une fausse Supabase qui applique le RLS
cd extension && node --test               # 24 tests, le refus LinkedIn et la capture
```

Chaque lot est aussi vérifié **par mutation** : un correctif recassé doit faire tomber
la suite. `ARCHITECTURE.md` décrit les quatre couches (`core` pur, `adapters`, `app`,
`web` sans logique) ; `BACKLOG.md` tient les décisions prises, ce qui reste, et les
pièges déjà payés.

## Limites connues

- Un seul travail à la fois par serveur. Cinq offres d'affilée prennent cinq fois le
  temps d'une.
- La file est en mémoire. Si le serveur s'arrête, les travaux en attente sont perdus ;
  les captures de l'extension, elles, repartent seules.
- Le corpus fait jusqu'à 120 000 signes : c'est la majorité de l'entrée. Sur l'API il
  est cacheable ; le vrai poste de coût après cache est la sortie, et le levier est
  `effort` dans `cvgen/adapters/llm.py`, pas la taille du prompt.
- Le score est produit par le modèle avec un barème imposé. C'est un indicateur de tri,
  pas une vérité.
- Le seuil de relance (dix jours) est le même pour tout le monde et ne se règle pas
  encore depuis Réglages.
