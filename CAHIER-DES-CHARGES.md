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

Un JSON filtré par liste blanche : une clé inconnue **n'est pas envoyée au
modèle**, même si elle apparaît plus tard dans le fichier.

Aujourd'hui, il contient notamment 12 chiffres vérifiés, 5 formulations fortes,
7 lacunes assumées, 6 exclusions dures et 45 garde-fous.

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

### Note de trajectoire — « ce poste rapproche-t-il du but à deux ans ? »

Elle ne juge pas ce que la personne sait déjà : elle juge **ce que le poste lui
ferait acquérir**.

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

Relances, extension, sources, **et le dépôt de CV**.

### Profil — *ce qu'un CV déposé contient*

Sous Réglages, pas un cinquième onglet.

---

## 6. Le dépôt de CV

**Construit.** PDF, DOCX, TXT — 12 Mo au plus, borne appliquée **à la lecture**,
pas sur l'en-tête déclaré.

Le document est lu, puis un modèle en extrait identité, expériences, projets,
formation, langues, certifications, technologies et chiffres.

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

**Il n'écrit jamais le profil.** La proposition est rangée à part.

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
| **IA conversationnelle d'accueil** | Les questions existent (`a_confirmer` au dépôt, `missing_info` à chaque génération) ; il leur manque **un endroit où répondre** et un chemin vers le profil |
| **Connecteur LinkedIn** | Une seule voie légale : l'API *Member Data Portability (3rd Party)*, scope `r_dma_portability_3rd_party`, réservée aux membres de l'EEE. **Bloqué sur l'enregistrement d'une application chez LinkedIn** |
| **Portail entreprises** | Non commencé. Attention : il transforme la pré-évaluation en produit *N offres × M profils*, soit ~39 $/utilisateur/mois — à plafonner par conception |

---

## 10. Ce qui bloque la mise en production

Ce ne sont pas des finitions.

1. **Aucune notion d'utilisateur.** Une clé unique et globale ; rien dans le code
   d'authentification n'est réutilisable en multi-locataire. Ce n'est pas un
   durcissement, c'est un remplacement.
2. **`GET /fichier` ne vérifie pas la propriété.** Le confinement au dossier de
   sortie est solide et testé, mais rien ne relie la clé demandée à la
   candidature de l'appelant. C'est la fuite inter-locataires la plus directe le
   jour où le produit s'ouvre.
3. **Course à l'écriture sur le magasin JSON.** Cycle lire-modifier-écrire sans
   verrou ni écriture atomique, sur des routes exécutées en parallèle. Ce n'est
   pas un risque futur : c'est une perte de données active, dont le mode de
   défaillance est le silence — un fichier corrompu se lit comme « aucune
   candidature ».
4. **Cookie sans `secure`** — bénin en local, grave dès l'exposition.

---

## 11. Ce qui est vérifié

**98 tests Python, 22 tests Node.** Les plus importants ne testent pas des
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
