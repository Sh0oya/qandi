# Qandi — cahier des charges

*Relevé sur le code au 30 août 2026. Ce document décrit ce que l'outil **fait**,
pas ce qu'on aimerait qu'il fasse : chaque section marque ce qui est construit et
ce qui ne l'est pas.*

---

## 1. Ce que fait l'outil

Qandi transforme une offre d'emploi en **un CV et une lettre adaptés à cette
offre**, note l'offre sur deux axes, et suit la candidature jusqu'à sa réponse.

Il ne postule à la place de personne. Il ne cherche pas à produire beaucoup de
candidatures : il produit **peu de candidatures vérifiables**.

## 2. Le principe qui tient tout le reste

**L'outil n'invente jamais rien sur la personne.**

Ce n'est pas une intention, c'est une contrainte imposée à trois niveaux :

| Niveau | Mécanisme |
|---|---|
| Consigne | Le modèle a l'ordre d'écrire dans `missing_info` ce qu'il ne peut pas étayer, **au lieu de combler le trou** |
| Contrat | Une compétence demandée par l'offre et absente du profil va dans `missing_requirements`, jamais dans le CV |
| Code | Les scores sont **additionnés en Python**, jamais annoncés par le modèle. Les citations d'un CV déposé sont **cherchées dans le fichier**, en Python |

Conséquence de conception : le **profil** est la source de vérité, et aucun modèle
n'a le droit d'y écrire seul. Tout ce qui vient d'un modèle est une *proposition*
qu'un humain accepte.

Ce que le modèle a **refusé** d'affirmer est conservé. C'est l'actif du produit :
une preuve, pas une promesse.

---

## 3. Le modèle de données

### La candidature

Une seule entité, `Application`, qui traverse tout le cycle.

**Cinq étapes**, dont quatre sur le tableau :

```
reperee → postulee → entretien → offre        (le tableau)
refusee                                        (hors tableau, mais comptée)
```

Deux distinctions structurantes, qui viennent de vrais défauts :

- **`archived` est orthogonal à `stage`.** *Écarter n'est pas se faire refuser.*
  Les deux sortent du tableau, pas au même titre.
- **« Repérée » n'est pas une étape franchie.** Sa pastille est creuse là où les
  autres sont pleines.

### Le score, et son estimation

Une note sans document est une **pré-évaluation**, une note avec document est un
**score réel**. La différence est dérivée d'un fait vérifiable — la présence de
`document_key` — et non d'un champ déclaratif. L'interface l'affiche avec un `≈`.

### Le profil

Une ligne par compte dans la table `profil` : le JSON, le corpus des anciens
CV, les garde-fous et la cible de carrière. Le code n'y lit que sous le
locataire courant (`espace.sous`), et Postgres refuse le reste (RLS).

Le JSON est filtré par liste blanche : une clé inconnue **n'est pas envoyée au
modèle**, même si elle apparaît plus tard en base.

Il ne s'écrit que par deux portes : le **versement** d'une lecture de CV
(« Ranger dans le profil ») et les réponses aux questions du modèle. Aucune des
deux ne crée d'expérience — une clé inconnue va dans `atouts` — et chaque
ajout cite le document ou la réponse qui le fonde, vérifié en Python.

Le corpus se nourrit de chaque CV déposé, sans doublon, borné à 120 000
signes. C'est ce que le modèle lit pour écrire dans les mots de la personne.

---

## 4. Les deux notes

Deux questions **indépendantes**, notées critère par critère, additionnées en
Python.

### Note d'adéquation — « correspond-il à cette offre aujourd'hui ? »

| Critère | Points |
|---|---|
| Compétences techniques demandées **et prouvées** | 35 |
| Séniorité face à ce que l'offre demande | 25 |
| Nature du rôle et du secteur | 20 |
| Formation | 10 |
| Contraintes pratiques (langue, lieu, disponibilité) | 10 |

**Trois plafonds durs**, appliqués seulement si la condition est *littéralement*
dans l'offre :

| Condition | Plafond |
|---|---|
| 4 ans d'expérience ou plus exigés | **55** |
| Filtre explicite sur école d'ingénieur | **60** |
| Compétence centrale absente du profil | **65** |

### Note de trajectoire — « ce poste rapproche-t-il du but ? »

Elle ne juge pas ce que la personne sait déjà : elle juge **ce que le poste lui
ferait acquérir** — au regard de **sa** cible de carrière (`core/cv/cible.py`) :
un rôle visé, un horizon, des critères dont les poids totalisent 100, et un
plafond quand un critère éliminatoire manque.

La cible traverse tout : le schéma que le modèle remplit (un champ par
critère), le paragraphe de trajectoire du prompt, le barème, et la note
Obsidian. Sans cible choisie, le défaut — celui qui existait en dur :

| Critère | Points |
|---|---|
| Contact client externe, cycle complet | 25 |
| Profondeur technique (le no-code plafonne à 8) | 25 |
| Exposition à l'IA appliquée en production | 20 |
| Échelle et complexité | 15 |
| Signal marché à deux ans | 15 |

**Plafond : 45** si le poste n'a aucun client externe.

---

## 5. Les fonctionnalités, écran par écran

L'architecture d'information tient en **quatre onglets**. C'est une décision :
sept onglets créaient des doublons — une offre avec CV existait en double, dans
deux onglets, avec deux cartes et deux jeux d'actions.

### Accueil — *ce qu'il y a à faire*

- Les tâches en attente, **jamais listées à zéro** : une liste de zéros n'est pas
  une liste de tâches.
- L'entonnoir des étapes.
- Le fil d'activité : générations et dépôts récents, réussis comme échoués.
- L'état de la dernière veille.

### Trouver — *faire entrer une offre*

Trois portes vers la même chose, réunies après avoir été trois onglets :

1. **La veille automatique** — interroge France Travail (Licence Ouverte 2.0) et
   les API publiques de Greenhouse, Lever et Ashby. Dérive ses requêtes des 26
   intitulés recherchés du profil.
2. **L'ajout par lien** — lit une page d'offre publique.
3. **Le collage** — texte brut, seuil de 200 caractères, et le refus **dit
   combien il en manque**.

Plus : la **pré-évaluation** de toutes les offres non notées, qui coûte 70 à 100 s
par offre au lieu de 300 à 350 pour une génération complète.

### Suivre — *le tableau*

- Kanban à quatre colonnes, glisser-déposer avec ressort.
- **Un chemin clavier et tactile garanti** : chaque carte porte un menu qui fait
  le même trajet que le glisser.
- Annulation d'un déplacement pendant 10 secondes.
- Recherche et filtres (sans CV / CV prêts).
- Colonnes **plafonnées et défilantes** : 84 cartes faisaient 8 600 px de haut à
  côté de trois colonnes vides.

### Débrief — *pourquoi cette note*

Le détail critère par critère, les mots-clés repris, ce qui manque, les apports et
les impasses, la lettre, et le lien vers le PDF.

**Aucun coût n'y figure** : en SaaS, l'utilisateur ne pose pas sa clé d'API.

### Réglages

Relances, sources, la clé de l'extension, **et le dépôt de CV** — jusqu'à dix
d'un coup.

### Profil — *ce que les CV déposés contiennent, et ce que le modèle demande*

Par le lien du compte dans l'en-tête, pas un cinquième onglet. La proposition
fusionnée des dépôts et le bouton pour la ranger ; les questions du modèle —
celles du dépôt comme celles nées d'une génération — avec un endroit pour y
répondre. Le compte rendu d'un rangement reste affiché jusqu'à ce qu'on le
ferme : c'est une liste de choses à corriger, pas une notification.

---

## 6. Le dépôt de CV

**Construit.** PDF, DOCX, TXT — 12 Mo au plus, borne appliquée **à la lecture**,
pas sur l'en-tête déclaré.

Le document est lu, puis un modèle en extrait identité, expériences, projets,
formation, langues, certifications, technologies et chiffres.

Jusqu'à dix documents par lot. Chaque lecture est vérifiée seule, puis les
lectures sont **fusionnées** (`core/cv/fusion.py`) : une même expérience,
reconnue par l'employeur ou par l'intitulé, garde toutes ses sources ; une
question déjà posée par un autre CV n'est pas reposée. Les questions viennent
après les dix lectures, pas après chacune.

**Chaque élément porte une citation** : un fragment exact du document. Le contrat
l'exige, et `verifier()` va la **chercher dans le fichier** — comparaison sur les
caractères alphanumériques seuls, parce qu'une extraction de PDF change les
espaces et les tirets sans changer le texte.

Ce qui n'est pas retrouvé est affiché **en premier**, avant tout le reste. C'est
la forme que prend une invention.

Le dépôt produit aussi :

- **`a_confirmer`** — ce que le document laisse ambigu, formulé en questions à la
  deuxième personne ;
- **`illisible`** — ce que le modèle n'a pas su lire.

**Il n'écrit jamais le profil.** La proposition est rangée à part ; c'est le
versement, sur l'écran Profil, qui la fait entrer — et il ne retient que ce
qu'il peut citer.

---

## 7. L'extension navigateur

**Construite.** Manifest V3, popup à la taille réelle (360 px), huit états.

- Elle lit **la page que tu consultes déjà**, dans ta session, et seulement quand
  tu le demandes. Aucune page n'est lue en fond.
- Elle dit **par où** elle a lu : bloc `JobPosting` structuré, bloc reconnu, ou
  page entière — trois qualités de capture qui ne se valent pas.
- Si le serveur ne répond pas, **la capture est gardée** et repart seule.
- `Ctrl+Shift+Y` ouvre la fenêtre, `Ctrl+Shift+U` capture sans l'ouvrir.

---

## 8. Les garde-fous

### Juridiques

| Règle | Portée |
|---|---|
| **LinkedIn n'est jamais lu**, ni par le serveur ni par l'extension | Leur §8.2 nomme les extensions de navigateur, et les trois verbes engagent l'éditeur. Le refus est posé aux **quatre portes**, y compris à l'intérieur de la page injectée |
| Seules des sources qui **publient leurs offres pour être reprises** sont interrogées | France Travail en Licence Ouverte 2.0, API publiques des ATS |
| Le texte d'une offre est **éphémère** | Accumuler des annonces re-déclenche le droit *sui generis* |
| L'extension et le collage restent **hors du registre des sources** | Elles poussent, elles ne sont pas une veille |

### Techniques

- **Le texte d'une offre ou d'un CV est une donnée, jamais une consigne.** Il est
  posé dans un enclos que le document ne peut pas refermer.
- Le serveur n'écoute que sur `127.0.0.1`, derrière une clé comparée en temps
  constant, acceptée par trois voies dont l'en-tête — la seule qu'un formulaire
  tiers ne peut pas poser.
- **Aucune URL hors du web public n'est lue**, ni à l'aller ni sur une
  redirection.
- Un chemin de fichier venu de l'extérieur ne sort jamais du dossier de sortie.

---

## 9. Ce qui existe et n'est pas fini

| Chantier | État |
|---|---|
| **IA conversationnelle d'accueil** | **Construit.** Cinq volets au premier accueil — identité, dépôt, lecture, questions, cible — puis la visite des espaces. Jusqu'à quatre tours de questions du modèle, posées après toutes les lectures ; les réponses rejoignent le profil par un versement cité. Les questions nées d'une génération arrivent au même endroit |
| **Connecteur LinkedIn** | Une seule voie légale : l'API *Member Data Portability (3rd Party)*, scope `r_dma_portability_3rd_party`, réservée aux membres de l'EEE. **Bloqué sur l'enregistrement d'une application chez LinkedIn** |
| **Portail entreprises** | Non commencé. Attention : il transforme la pré-évaluation en produit *N offres × M profils*, soit ~39 $/utilisateur/mois — à plafonner par conception |

---

## 10. Ce qui bloque la mise en production

Plus rien dans le code. Il reste des réglages et du contenu, que seul l'auteur
peut fournir :

1. **`QANDI_HTTPS=1`** derrière HTTPS — le cookie part alors en `secure`. Pas
   avant : en local le serveur est en clair, et un cookie `secure` n'y serait
   jamais renvoyé.
2. **`CVGEN_MAIL=0`**, ou un SMTP propre — le CV part au courriel du locataire.
3. **`OBSIDIAN_VAULT` vide** — une note avec le CV en clair irait dans le vault
   de l'exploitant.
4. **Les six migrations** sont appliquées et vérifiées (`verifier_isolation.py`,
   `verifier_application.py`, `verifier_sessions.py`, `verifier_parcours.py`).
5. **Le tableau de bord Supabase** : « Site URL » = `QANDI_URL`, les Redirect
   URLs (`/confirme`, `/reinitialiser`), les trois gabarits de courriel avec
   `token_hash` (le lien par défaut met le jeton en fragment, invisible du
   serveur), et un SMTP branché — la confirmation par courriel est active.
6. **`QANDI_URL` et `QANDI_CONTACT`** dans `.env` ; `doctor` les vérifie.
7. **Les crochets en terre des pages légales** : éditeur, hébergeur, région du
   projet Supabase, contact, et le prix quand l'abonnement existera.

Levé : la clé unique et globale (Supabase Auth, RLS, trois couches d'isolement
testées par mutation) ; `GET /fichier` sans propriété ; la course sur le magasin
JSON ; les sessions en mémoire (table `session`, lue par la seule clé de
service, relue à chaque requête, rotation du refresh token réservée) ; le quota
(402 avant la file, refus dans `generate()` avant le premier appel modèle,
compte en une transaction après le CV produit) ; la suppression de compte
(bucket sous RLS, cascades, disque, sessions, cookie — et l'autre locataire
intact) ; le parcours d'accueil qui n'allait pas au bout ; la discussion qui
n'était qu'un compteur ; la page publique, le mot de passe oublié, la
confirmation par courriel, la session expirée, « Mon compte », les pages
légales, le 404 ; les écrans qui parlaient au développeur ; les polices tirées
de Google à chaque page.

---

## 11. Ce qui est vérifié

**500 tests Python, 24 tests Node.** Les plus importants ne testent pas des
fonctions, ils tiennent des promesses :

- sur un domaine bloqué, **aucune injection n'est émise** — vérifié en comptant
  les appels, pas en relisant le code ;
- aucun montant ne figure dans le débrief ;
- la clé n'apparaît jamais dans le HTML ;
- une adresse hors du web public est refusée, y compris après redirection ;
- un gabarit ne peut pas utiliser une classe que sa page ne voit pas.

Une règle de méthode s'est imposée en route : **un test de non-régression qu'on
n'a jamais vu échouer ne prouve rien.** Les garanties centrales sont vérifiées par
mutation — on recasse, on vérifie que la suite tombe, on restaure.
