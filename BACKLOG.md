# Qandi — ce qui reste à construire

*Fichier de travail. Il se lit avant de commencer et se met à jour en finissant.
Il n'existe pas pour documenter : il existe pour qu'on n'oublie rien et qu'on ne
refasse pas deux fois un arbitrage déjà tranché.*

**État au 18 septembre 2026** — 500 tests Python, 24 tests Node. **La forme SaaS est là : un inconnu entre, fait son parcours, discute avec le modèle, retrouve son mot de passe, lit ce qu'on fait de ses données, et supprime son compte. Il ne reste que des réglages et du contenu.**
L'application lit et écrit dans Postgres avec le JWT de la personne ; un second compte réel,
face aux 113 candidatures en base, en voit zéro (`supabase/verifier_application.py`).
Le profil a quitté le disque pour la base. Un compte neuf passe par un parcours de
bienvenue en cinq étapes, dont une discussion avec le modèle où **il demande et ne dit rien**.

Légende : `[ ]` à faire · `[~]` en cours · `[x]` fait · `[!]` bloqué sur quelqu'un d'autre

---

## Décisions prises — ne pas les rejouer

| Décision | Pourquoi |
|---|---|
| **Passage en multi-locataire** | Décidé le 30/08. Tout le P0 en découle |
| **Supabase** (Postgres + Auth + RLS + Storage) | Le RLS transforme l'isolation en garantie de base, pas en discipline de code. Cinq endroits manquent aujourd'hui un contrôle de propriété — avec RLS, les oublier devient sans effet |
| **Pas d'auto-apply** | Le segment a brûlé la confiance. Positionnement inverse : peu de candidatures, vérifiables |
| **Tarification au trimestre**, 49–79 € | Tout le secteur le fait : l'abonnement meurt avec l'embauche |
| **Prix cible 19–29 €/mois** | 4,99 € jamais viable, 9,99 € seulement si l'optimisation est faite |
| **LinkedIn en dernier** | Exige société immatriculée, domaine, e-mail pro, site + politique de confidentialité en ligne, HTTPS et un screencast. Donc *après* la mise en ligne |
| **Casser les anciennes URL `/debrief`** | Arbitré le 30/08 : migration simple, pas de table de correspondance |
| **Ancien serveur supprimé** | Fait. 1 949 lignes, et la course entre processus avec |
| **Le cache n'est pas activé par défaut** | Une écriture jamais relue coûte +17 % (5 min) ou +69 % (1 h). Rentable seulement si l'interface provoque une rafale |

---

## P0 — sans ça, rien ne peut être mis en ligne

### Socle

- [x] **Écriture atomique + verrou + un magasin illisible qui lève** — un octet de travers effaçait 105 candidatures en silence
- [x] **SSRF fermée** — garde à chaque redirection, corps distant plus renvoyé au client
- [x] **Le noyau ne cherche plus le profil de personne** — `core/` n'atteint plus `app/`
- [x] **Cible de carrière sortie du code** — un second utilisateur n'est plus noté contre la trajectoire de Mathieu
- [x] **Ancien serveur supprimé** — plus d'écriture concurrente entre processus
- [x] **Identité des candidatures** — les 113 portent un uuid, et le document est rangé sous `<uid>/<uuid>.pdf`. Le patronyme ne survit ni dans l'identifiant ni dans la clé de stockage
- [x] **Supabase : schéma + RLS** — `supabase/001_socle.sql`, appliqué sur le projet le 30/08. Relu sous trois angles : 30 trouvailles, 19 retenues
- [x] **Authentification** — `jeton_ok` est jeté. Comptes Supabase, session opaque en cookie httponly, le JWT ne quitte jamais le serveur. Une session sortie est morte, là où un JWT resterait valable une heure
- [x] **Migration faite** — 113 candidatures (dont 8 offres résiduelles récupérées), 58 documents, 95 questions typées, chronologie préservée sur 27 jours distincts. Isolation vérifiée avec un second locataire : aucune fuite
- [x] **Propriété sur les cinq points sans contrôle** — les cinq passent par le RLS, aucun ne porte de filtre écrit à la main. `/fichier` ne reçoit même plus de chemin : il reçoit un identifiant de candidature, et la clé de stockage sort de la ligne
- [x] **Le worker n'utilise pas la clé de service** — il emprunte la session de la personne. Sous BYPASSRLS, le `load()` qui rapproche une génération d'une offre par son URL aurait rendu les candidatures de tout le monde, et un CV se serait rattaché à l'offre d'un autre
- [x] **File de travail par locataire** — chaque travail porte son propriétaire, `instantane(uid)` filtre file, attente, actif et **historique**. Le fil d'activité était la vraie fuite : il porte le nom de l'entreprise et la note. Ce qui tourne pour un autre se voit (`occupee`) sans qu'un mot de son contenu passe
- [x] **Profil et corpus par locataire** — `cvgen/app/espace.py`. Ce ne sont plus des constantes mais des fonctions **qui lèvent** quand on ne dit pas de qui on parle. Pas de valeur par défaut : un oubli plante, il ne fuit pas
- [~] **Cookie `secure`** — le code le pose déjà, `QANDI_HTTPS=1` l'active. Reste à le mettre à 1 le jour du déploiement, et pas avant : en local le serveur est en clair, un cookie `secure` n'y serait jamais renvoyé et personne ne pourrait entrer
- [x] **Quota par utilisateur** — appliqué. `cvgen/app/quota.py` est la seule porte : les deux routes de mise en file refusent en **402** (le seul code que l'extension n'interprète ni comme « attends » ni comme « clé refusée ») et `generate()` refuse avant le premier appel modèle, ce qui couvre la CLI. Le compte est UNE transaction (`compter_generation()`, `005_quota.sql`, `security invoker` sous RLS, mois en UTC), faite juste après `_rattacher` : ce qui compte, c'est un CV produit. Plafond `QANDI_GENERATIONS_PAR_MOIS`, défaut 30. Dépassement accepté et écrit : une génération par worker simultané

### Comment vérifier que ça marche

Quatre outils, quatre questions différentes. Le dernier **dépense de l'argent** :
ils appellent le modèle, ce qu'aucune suite de tests ne fait.

| | question posée | coût |
|---|---|---|
| `supabase/verifier_isolation.py` | la **base** isole-t-elle ? | gratuit |
| `supabase/verifier_application.py` | l'**application** isole-t-elle ce que la base isole ? | gratuit |
| `supabase/verifier_sessions.py` | le **magasin de sessions** tient-il contre PostgREST (réservation par compare-and-set, écriture conditionnelle) ? | gratuit |
| `supabase/verifier_parcours.py` | est-ce que **ça marche**, d'un compte vide à un CV ? | ~2 min, 5–7 appels modèle |

### Ce qui reste avant d'ouvrir à quelqu'un d'autre

- [x] **Appliquer `supabase/002_extension.sql` puis `003_profil.sql`** dans l'éditeur SQL du projet. Passées depuis, et `verifier_application.py` les exerce. Sans elles, la clé d'extension n'a pas de colonne où vivre, et le parcours de bienvenue retombe sur une déduction à partir du contenu — il fonctionne, mais ne se reprend pas au bon endroit et la visite guidée se remontre à chaque fois
- [x] **`reprise_fichiers.py`** — fait. `profile/` et `out/.depots` sont sous `donnees/<uid>/`
- [x] **`python supabase/reprise_profil.py --compte … --vraiment`** — charge `profile.json` et `corpus.txt` dans `profil.contenu` / `profil.corpus`. **Sans ça, le compte de Mathieu est vu comme neuf** : le tableau de bord renvoie au parcours de bienvenue et une génération échoue sur « ton profil est vide »
- [x] **Jusqu'à dix CV d'un coup** — `core/cv/fusion.py` les rapproche AVANT que le modèle ne reprenne la parole : une expérience vue dans huit CV est une ligne avec huit sources, et les questions se dédoublonnent par mots porteurs plutôt que par comparaison exacte. Le compte de sources n'est pas décoratif : une information confirmée par plusieurs documents vaut plus qu'une vue une fois
- [x] **Le corpus en base était lettre-espacé** — c'était un corpus de test ; un dépôt de CV le remplace, et les extractions neuves sont déserrées
- [x] **Les sessions survivent au serveur** — `public.session` (`004_sessions.sql`), lue et écrite par la clé de service (quatrième usage de sa liste blanche), zéro politique, empreinte du cookie en clé. La ligne est relue à CHAQUE requête : une sortie sur A se voit sur B à la requête suivante. Le renouvellement du refresh token est réservé (compare-and-set), verrouillé par session, et n'écrase jamais un jeton plus récent. Sans clé de service ou sans 004, repli en mémoire *en le disant* (stderr, `run()`, `doctor`, Réglages)
- [~] **Une capture d'extension échoue si aucune session n'est vivante** — conséquence assumée du refus d'utiliser la clé de service en tâche de fond. Depuis que les sessions vivent en base, « vivante » veut dire « ouverte sur n'importe quelle instance depuis moins de trente jours » : la gêne est devenue rare. Le vrai jeton de service par locataire reste la réponse complète

### Avant d'ouvrir les vannes

- [x] **Une part du corpus était de l'espace** — les extractions PDF rendaient un texte lettre-espacé : 90 730 signes pour douze CV, dont **52 % d'espaces**. `core/text.deserrer` les recolle avant normalisation : −43 % sur l'ensemble, −46 % sur un CV type, et les citations redeviennent lisibles à l'écran. Chaque lettre étant son propre jeton, le gain sur la facture est du même ordre
- [ ] **Vérifier les 62 000 jetons d'entrée avec `count_tokens`** sur le tokenizer réellement utilisé — sinon la facture est jusqu'à 30 % plus élevée qu'annoncé. À refaire *après* le déserrage : la mesure d'origine portait sur un corpus deux fois trop gros
- [ ] **Mesurer la composition de ces 62 000 jetons** — chaque tranche de 10 000 supprimée vaut 12 000 $/an à 1 000 utilisateurs. Le corpus fait 66 % de l'entrée
- [~] **Politique de confidentialité, conditions, mentions, aide** — les quatre pages existent, sans session, et n'écrivent que ce que le code fait. Restent les crochets en terre que seul l'auteur peut remplir : éditeur, hébergeur, région du projet Supabase, contact (`QANDI_CONTACT`), et le prix quand l'abonnement existera
- [ ] **Le tableau de bord Supabase** : « Site URL » = `QANDI_URL`, Redirect URLs `/confirme` et `/reinitialiser`, les trois gabarits de courriel (Confirm signup, Reset password, Change email) avec `{{ .SiteURL }}/…?token_hash={{ .TokenHash }}&type=…`, un SMTP branché (l'expéditeur intégré refuse les adresses hors projet et est limité en volume). Le README dit comment. Puis essayer avec une vraie adresse : le lien de récupération, et le double lien du changement d'adresse
- [x] **Le parcours d'accueil va au bout** (lot A-1) — constaté à la main sur un compte vierge : la lecture finie rechargeait sur le volet CV vide (l'étape restait « cv »), et le volet Discussion n'affichait jamais aucune question (le gabarit boucle sur `groupes`, la route passait `questions`). Corrigé, testé, vérifié par mutation, rejoué sur la vraie instance. Avec : les échecs de lecture visibles tout de suite, la relecture qui montre TOUT ce qui entre, la cible en placeholder (« Forward Deployed Engineer » était présenté comme valeur à tout le monde), « Je préciserai plus tard » qui n'écrit aucune cible, le retour en arrière, l'identité et la cible éditables sur Profil, l'accueil neuf sans compteurs à zéro, la visite qui ne vise plus un élément caché
- [x] **La discussion avec l'IA est un échange** (lot A-2) — les tours sont des tours (`006_entretien.sql` : `tour`, `pourquoi`, `exemple` sur `question`), `pourquoi` et `exemple` visibles, une question passée n'est plus reposée (historique annoté + dédoublonnage Python), le rangement montre CE qui est entré avec sa citation, un refus rouvre la carte pour corriger avec ses mots, le modèle peut RELANCER (une question, jamais une affirmation : même forme que `_QUESTION`, vérifiée par `test_entretien`), une carte libre pour ce que le CV ne dit pas, des intertitres par sujet. La règle anti-invention n'a pas bougé : chaque ajout cite un fragment de la réponse désignée, vérifié en Python
- [x] **Le compte tient comme un SaaS** (lot B) — page publique sur `/` sans prix ni promesse fausse ; mot de passe oublié (`/oublie` répond la même chose que l'adresse existe ou non, `/reinitialiser` ne consomme le jeton qu'au POST) ; la confirmation par courriel est un état en moutarde, plus un refus, et `/confirme` ouvre la session au retour du lien ; « un compte existe déjà » ne se dit plus ; la session expirée le dit une fois et le cookie mort part ; « Mon compte » (mot de passe, adresse) avec les gardes de la suppression ; un pied et quatre pages sans session qui n'écrivent que ce que le code garantit ; 404 et 500 lisibles
- [x] **Les écrans parlent à l'abonné** (lot C) — Réglages sans `.env` ni « mode développeur », Trouver dit d'où viennent ses requêtes, le débrief nomme la cible du compte (plus « Forward Deployed »), Suivre vide dit quoi faire, la connexion atterrit sur l'accueil, « Profil » visible sur téléphone, les retours lisibles à 390 px, apports turquoise et questions moutarde partout, les trois polices servies depuis `static/fonts/`, le README décrit le SaaS
- [ ] **Avant la mise en ligne, trois réglages** : `QANDI_HTTPS=1` derrière HTTPS ; `CVGEN_MAIL=0` ou un SMTP propre (le CV part maintenant au courriel du locataire, plus jamais à `MAIL_TO`) ; `OBSIDIAN_VAULT` vide (une note avec le CV en clair irait dans le vault de l'exploitant)
- [x] **Appliquer `supabase/004_sessions.sql` puis `005_quota.sql`** — passées le 16/09, et les quatre scripts sont verts contre la vraie instance : la table `session` refuse l'anonyme et un JWT (« permission denied »), `compter_generation` existe, une ligne `session` naît à `/entrer` et meurt à `/sortir`, `storage.list` rend bien des noms relatifs, la suppression par la route laisse zéro objet, zéro ligne, zéro répertoire, et le compare-and-set de réservation tient (`or_` PostgREST, représentation rendue par un `update`). Le détail : lancer `verifier_isolation.py` (la table `session` invisible d'anon et d'un JWT ; `compter_generation` existe) et `verifier_application.py` (une ligne `session` après `/entrer`, zéro après `/sortir`, et le nettoyage passe par `POST /api/compte/supprimer`). Jusque-là, l'application tourne en repli mémoire et le quota n'est pas compté — les deux le disent
- [x] **Appliquer `supabase/006_entretien.sql`** — passée le 18/09, et rejouée sur la vraie instance dans la foulée : tour 1 puis tour 2 (plus de « assez de tours » au second appel), six `pourquoi` sur six cartes, deux relances devenues questions ouvertes, et rien de la réponse « expert Kubernetes » inventée n'est entré. Le modèle laisse parfois l'`exemple` vide sur une question : c'est prévu (facultatif, et vidé quand il parle du cas réel de la personne)
- [x] **Suppression de compte** — `cvgen/app/compte.py`, dans l'ordre que `001_socle.sql` prescrit : refus si un travail tourne, mot de passe retapé, bucket vidé SOUS LE RLS de la personne (noms relatifs contrôlés segment par segment, jamais de pagination par offset pendant qu'on supprime, relecture vide sinon on s'arrête), file oubliée (pierre tombale : un job dépilé plus tard n'écrit ni disque ni historique), `delete_user` sous la clé de service (les cascades emportent les six tables), sessions fermées partout, `donnees/<uid>/` effacé avec un uid explicite et validé, hors de tout contexte, cookie effacé. Bob reste intact — base, bucket, disque, sessions — et la suite le prouve par mutation

---

## P1 — ce qui rend Qandi différent

*Ordre choisi : chaque élément alimente le suivant.*

- [x] **1. Questions → enrichissement du profil** — fait le 31/08.
  Le chemin manquant existe : `cvgen/app/bienvenue.py` pose les questions, les range dans
  la table `question`, et **verse les réponses au profil avec la même discipline que le
  dépôt** — chaque ajout cite un fragment exact de la réponse, vérifié en Python
  (`core/cv/entretien.py`). Deux appels séparés, et c'est le point : le même appel qui
  rédigerait aurait intérêt à ce que sa question ait été utile, et comblerait les trous
  plutôt que de les signaler.
  Depuis le 31/08 elles ont aussi **un écran permanent** : la page Profil, et plus
  seulement l'écran de première connexion. 99 attendaient en base sans qu'aucune
  interface n'en traite une seule — et elles ne s'arrêtent jamais, chaque génération
  en produit deux ou trois.
  ⚠️ *Reste de la matière ancienne* : les 97 entrées héritées sont 96 formulations
  distinctes. `core/cv/fusion.dedoublonner_questions` les rapproche maintenant par
  mots porteurs, mais seulement au dépôt — les anciennes lignes de la base ne sont
  pas repassées dessus.

- [ ] **2. Evidence Graph dans l'interface**
  Le mécanisme existe : citation exigée, vérifiée en Python, non-retrouvés affichés
  en premier. Le rendre navigable dans les deux sens — d'une phrase du CV vers sa
  preuve, et d'une exigence de l'offre vers ce qui la prouve ou son absence.
  *La feature signature.*

- [ ] **3. Trois scores : Candidate Fit / Resume Fit / Career Fit**
  J'ai déjà le premier et le troisième. Le deuxième est le nouveau, et
  conceptuellement le plus important : après génération, `Resume Fit` monte,
  `Candidate Fit` **ne bouge pas**. L'IA n'a pas rendu le candidat meilleur, elle
  l'a mieux présenté.

- [x] **4. Cible de carrière par utilisateur, de bout en bout**
  Le modèle de données (`core/cv/cible.py`), l'écran pour la définir (étape 5 du
  parcours), `profil.cible` avec « les poids totalisent 100 » vérifié par Postgres —
  et maintenant tout ce qui la lit. `profile.cible()` est la seule porte ; la cible
  compose elle-même le paragraphe du prompt (`Cible.consigne`), le bloc de schéma
  (`schema_trajectoire`), le barème (`compute_trajectory(…, cible)`) et la ligne de la
  note Obsidian. Le prompt ne nomme plus personne : un gabarit à trois trous — la
  personne, la trajectoire, le rôle visé — sans aucun chiffre de séniorité, celle-ci
  se lit dans les sources. Sans cible, le défaut : les 105 candidatures déjà notées le
  sont à l'identique. Six mutations, six chutes — `tests/test_cible_dans_l_appel.py`
  intercepte l'appel modèle lui-même, pas le noyau.

- [ ] **4b. Questions et rangement par la file**, comme le dépôt — aujourd'hui `/api/questions/suivantes` et `/verser` tiennent la requête ouverte pendant l'appel modèle (une minute) ; derrière un proxy qui coupe à soixante secondes, l'attente finit en erreur muette. En attendant : `proxy_read_timeout 600`, et la phrase d'attente dit la durée
- [ ] **5. Gap-to-job** — ce que tu as / ce que tu peux mieux démontrer / ce que tu n'as pas,
  avec le plafond honnête : *« même avec un CV parfait, ton adéquation maximale reste ~72 % »*.
  Sépare le problème de CV du problème de qualification.

- [ ] **6. Application ROI / Priority** — adéquation, trajectoire, salaire, fraîcheur,
  concurrence estimée, effort. Transforme la liste d'offres en liste de tâches.

- [ ] **7. Interview Copilot** — questions probables, meilleures preuves, STAR relié à la
  base factuelle. Et le refus utile : *« aucune expérience vérifiée ne permet de
  répondre »* → devient une question qui enrichit le profil.

---

## P2 — fermer le parcours

- [ ] **8. Autofill sans auto-submit** — l'extension prépare, l'utilisateur clique Envoyer
- [ ] **9. Réponses aux formulaires mémorisées**, sur trois niveaux : factuel vérifié (réutilisable), préférence (salaire, télétravail), contextuel (regénéré)
- [ ] **10. Salary intelligence** — annoncé / marché / ton profil
- [ ] **11. Company intelligence** — croissance, licenciements, repost de l'annonce
- [ ] **12. Referral / networking** — 1 offre → 1 stratégie de contact, jamais du volume
- [ ] **13. Fraîcheur et détection d'annonces fantômes** — repost, présence sur l'ATS de l'employeur
- [ ] **14. Plus de connecteurs ATS** — Workday, SmartRecruiters, Teamtailor, Recruitee, Personio, iCIMS, selon leurs conditions d'accès
- [ ] **15. Dossier de candidature** — une entité de la découverte à l'offre. `Application` est déjà pensée comme ça
- [!] **16. Connecteur LinkedIn** — Member Data Portability (3rd Party), scope `r_dma_portability_3rd_party`. *Bloqué : société immatriculée, domaine, e-mail pro, site + politique de confidentialité en ligne, HTTPS, screencast*

---

## P3 — ce qui devient difficile à copier

- [ ] **17. Capture des issues** — prérequis oublié de tout le reste : 13 candidatures postulées n'ont **aucune réponse enregistrée**
- [ ] **18. Apprentissage sur les résultats** — ⚠️ **9 issues connues sur 105, dont 2 ayant dépassé « postulée »**. Aucun motif ne se distingue du hasard à cette échelle. Ne pas construire l'écran avant d'avoir la matière
- [ ] **19. Professional Knowledge Graph** — compétence, preuves, récence, niveau estimé
- [ ] **20. Classement personnalisé appris**
- [ ] **21. Career Simulator** — les offres comme étapes d'un graphe de carrière

---

## Dette et détails

- [x] **Perf** : `/accueil` analysait le magasin **huit fois par affichage**. `counts()` est une requête, et elle ne relit plus rien
- [x] **Perf** : `save()` réécrivait tout le magasin pour changer un champ — ~680 Ko par glisser-déposer. Un `update` touche une ligne
- [x] **Bug déjà écrit, en attente de son cas** : l'interface passait `Entry.key` à `resolve_pdf` qui attendait `document_key`. `resolve_pdf` n'existe plus, et le client ne fournit plus de chemin du tout
- [x] **`last_run()` mentait** : il rendait `saved_at`, la dernière écriture quelconque, donc déplacer une carte rajeunissait le « dernier scan ». C'est `cree_le` de la candidature la plus récente, qui ne bouge pas quand on modifie une ligne
- [x] **La consigne anti-injection écrivait dans `missing_info`** — les non-événements (« aucune instruction suspecte détectée ») sont écartés avant de devenir des questions
- [ ] **Course sur `corpus.txt`** : `ingest.build()` le réécrit pendant que `generate()` le lit. Le refus de la file est maintenant **par locataire**, donc il ne couvre plus le cas où la même personne lance les deux depuis deux onglets
- [ ] **Le cookie meurt trente jours après l'ENTRÉE, la ligne trente jours après la dernière VUE** — `max_age` est posé une fois ; une session active plus de trente jours d'affilée perd son cookie avant sa ligne (la purge horaire la ramasse ensuite). Re-poser le cookie quand `vue_le` est réécrit
- [ ] **Le grand nombre de « Ce mois » est le compteur** : un plafond abaissé sous ce qui est déjà rédigé affiche « 42 CV rédigés sur 30 ». La phrase du refus, elle, montre bien le plafond
- [ ] **Deux threads qui reçoivent PGRST205 au même instant** — corrigé (relu sous le verrou) mais sans test : la course ne se force pas sans sonde
- [ ] **Le contrat n'est versionné nulle part** — après un changement de forme, rien dans les données ne dit à quelle version une entrée obéit
- [ ] **`judge` jette ses motifs de refus** — le panneau « écartées » est vide par honnêteté
- [x] **`box-sizing: border-box` global** — posé dans `atelier.css`, et les trois ronds dimensionnés en dur (`.chemin__rond`, `.pastille-etape`, `.vide__bol`) réécrits à leur taille rendue. Mesuré sur les huit écrans à 566 et 1280 px : aucun débordement horizontal, les contrôles font 44 px (ils en faisaient 47), `.tag` fait 30 (34). Trois colonnes ont rétréci de 72 px sur grand écran (`.profil`, `.debrief`, `.reglages`) : leur `max-width` est maintenant ce qui s'affiche
- [x] **Polices auto-hébergées** (lot C) — dix woff2 dans `cvgen/web/static/fonts/` (latin et latin-ext ; Hanken Grotesk et Newsreader sont variables, un fichier par style), `@font-face` avec `font-display: swap` dans `atelier.css`, une seule tête `_tete.html` pour les cinq coquilles, plus aucune requête vers Google : mesuré sur les neuf écrans à 390 et 1280 px
- [ ] **`watch.DEFAULT_VEILLE.titres_recherches` est la cible de l'auteur gravée dans le code** (piège 27 côté veille) : `load_config()` ne remplace que les clés non vides, donc un compte sans intitulé lance la veille sur « forward deployed », « gtm engineer », … — vingt-six requêtes qui ne sont pas les siennes. Trouver le dit (« la veille cherche sur une liste par défaut »), et `test_ecrans` tient la phrase et le code ensemble. À vider, ou à remplacer par une vraie absence de requête (la veille refuse et renvoie vers Profil), quand la décision produit sera prise
- [ ] **Renommer le paquet `cvgen/` en `qandi/`**
- [ ] **`_assert_satisfiable` s'exécute à l'import** — un schéma mal formé ne fait pas échouer un appel, il fait échouer l'import de tout le programme

---

## Pièges connus — les avoir sous les yeux avant de coder

*Chacun a déjà coûté quelque chose. Ils ne sont pas théoriques.*

1. **Un préfixe de répertoire par utilisateur ne suffit pas.** Trois choses y résistent : l'identifiant qui *est* un chemin, la file de travail globale, et `depot.dernier()` qui prend le plus récent de tous.
2. **`python-multipart` absent n'échoue pas en 500** — il empêche l'import de l'application. Plus de serveur du tout.
3. **Le worker appelle `generate()` sur tout ce qui sort de la file** si le travail ne porte pas son type.
4. **Une classe définie dans le `<style>` d'un gabarit est invisible aux autres pages.** `tests/test_gabarits.py` le vérifie maintenant.
5. **`.tag` est une pastille ronde de 30 px**, pas une pilule. `.btn` seul est transparent : le plein est `.btn--plein`.
6. **Un test qui cherche du texte dans un source ne prouve rien.** Vérifier par mutation : recasser, voir la suite tomber, restaurer.
7. **Une animation CSS l'emporte sur le style en ligne.** Un `fill: both` jamais nettoyé écrase la position d'un élément qu'on déplace à la main.
8. **`compare_digest` lève sur du non-ASCII** — comparer des octets.
9. **Les cookies ignorent le port.** `samesite` raisonne en *site* : `127.0.0.1:3000` et `127.0.0.1:8765` sont le même site.
10. **Ne jamais tester sur les données réelles.** Instance jetable, base en mémoire, port séparé.
11. **Un heredoc mange les échappements.** `\n` dans un patch appliqué par heredoc devient une vraie fin de ligne — et `str.replace` qui ne trouve rien ne dit rien. Écrire le script dans un fichier.
12. **Un double de test permissif ne prouve rien.** `tests/faux_supabase.py` applique le RLS : un faux qui rend tout laisserait passer la requête sans clause de propriétaire, celle-là même qu'on cherche.
13. **Un en-tête HTTP est du latin-1.** « Sillage — SE EMEA » dans un `Content-Disposition` levait `UnicodeEncodeError`, donc 500 sur le téléchargement, pour un intitulé parfaitement ordinaire.
14. **`contextvars` ne traverse pas un `threading.Thread`.** Le worker et les threads de veille reposent le contexte eux-mêmes. Une dépendance FastAPI `def` non plus : elle s'exécute dans un autre thread du pool que la route.
15. **La clé de service annule le RLS jusque dans le worker.** Un `load()` sans filtre y rend les candidatures de tous les locataires.
16. **`str.replace` qui ne trouve rien ne dit rien.** Trois correctifs d'un même lot ne se sont jamais appliqués, la suite est restée verte, et on l'a su en lançant le serveur à la main. Un patch scripté termine par une assertion sur son propre résultat.
17. **Un thread de fond hors de portée des tests pourrit en silence.** C'est ce qui a permis au point 16 : le worker n'avait aucun test. `tests/test_worker.py` l'exécute maintenant dans le thread du test, avec des sondes à la place du modèle.
18. **Le modèle invente la STRUCTURE, pas seulement le contenu.** Une citation exacte rangée sous une clé inventée a créé trois employeurs pour une seule expérience. La vérification de citation ne regarde pas la structure : l'énumération du schéma s'en charge.
19. **Une règle globale de boîte ne se pose pas les yeux fermés.** `max-width` + marge intérieure débordait (606 px dans une fenêtre de 566 sur `/bienvenue`), mais poser `border-box` d'un coup change la taille de tout ce qui a une largeur ET une bordure. Méthode : rendre chaque écran en HTML statique, injecter la règle dans la page, mesurer chaque élément avant/après. Vingt groupes changeaient — la plupart vers ce que la feuille écrit (44 px, 30 px), trois vers le plus petit, réécrits.
20. **Un refus hérité peut interdire ce qu'on vient d'autoriser.** `deposer` refusait d'entrer en file si le locataire y avait déjà quelque chose — règle venue de la pré-évaluation, où elle est juste (elle tourne dans un thread à côté). Un dépôt passe par la file : un seul worker la vide, les travaux se suivent quoi qu'il arrive. Le refus ne sérialisait rien et rendait le lot de dix impossible.
21. **Ne demande pas à un modèle de recopier un uuid.** Le versement lui faisait citer `bd12d43e-a621-44c3-8493-00044b4393da` : trente-six caractères sans structure ni sens. Sur un parcours réel, deux ajouts sur deux ont été refusés pour « cite une réponse qui n'existe pas », alors que leurs citations étaient exactes. Le refus était juste — on ne vérifie pas contre une source qu'on n'identifie pas — mais la faute était dans la question posée. Un enum de « 1 », « 2 », « 3 » ne se recopie pas de travers.
22. **Un compte rendu qui s'efface tout seul n'a pas été lu.** La page de profil se recharge après un rangement — le profil a changé. Le compte rendu partait avec, or c'est le message qu'il ne faut pas rater : « ces trois éléments n'ont PAS rejoint ton profil ». Il vit dans `sessionStorage` et ne part que sur une croix. Aucune minuterie : ce n'est pas une notification de succès, c'est une liste de choses à corriger.
23. **Un bouton dont le compte vient du serveur naît périmé.** « Ranger 0 réponse » était désactivé au chargement et répondre à trois questions ne le réveillait pas : il fallait recharger, ce que personne ne devine.
24. **Un panneau conditionné à son contenu devient une impasse quand on a fini.** Plus de question ouverte, plus de panneau — donc plus de bouton pour en demander d'autres ni pour ranger ce qui attend, au moment précis où la personne avait le mieux travaillé.
25. **Un message d'erreur doit nommer ce que la personne a fourni.** `extract` construisait le sien à partir du nom temporaire que *nous* choisissons : « depot.pdf est illisible », sur un lot de dix, ne dit pas lequel corriger.
26. **Une déformation d'extraction peut être irréversible.** Le corpus de production est lettre-espacé *sans* les doubles espaces qui marquaient les mots : les recoller donne « fortpourl'intégrationd'API ». Ce qui n'est plus dans la donnée ne se devine pas.
27. **Une constante « qui sera dynamique plus tard » est une biographie gravée.** Le prompt disait « pour Mathieu Haye », « environ 12 mois en entreprise », « Forward Deployed Engineer dans deux ans » ; le schéma et le barème de trajectoire étaient des constantes de module. `core/cv/cible.py` existait depuis des semaines et rien ne le lisait : un second compte était noté contre la trajectoire du premier, et aucun test ne tombait. Le test qui manquait n'est pas sur le noyau — il intercepte ce que `generate()` envoie au modèle.
28. **Une commande qu'on ne lance jamais pourrit sans bruit.** `obsidian --history` lisait `entry.pdf`, un chemin local parti dans le bucket depuis des semaines ; elle plantait au premier appel. Un test d'import ne suffit pas : ce qui n'est plus faisable doit le dire, pas lever un `KeyError`.
29. **Ce qui ne se remplit que par un script à la main est vide pour tout le monde sauf l'auteur.** Le corpus n'était écrit que par `python -m cvgen ingest`, depuis des fichiers posés sur le disque. Un compte neuf n'en avait donc aucun, et le modèle écrivait sans les mots de la personne — pour 66 % de l'entrée en moins. La donnée doit être rangée au moment où elle arrive, ici au dépôt.
30. **409 fait boucler l'extension.** Pour elle, 409 veut dire « Qandi n'est pas ouvert » : elle garde la capture et la rejoue toutes les trente secondes. Un quota en 409 aurait rejoué jusqu'à la fin du mois ; 401 et 403 veulent dire « clé refusée ». Il ne restait que 402, et un neuvième état pour le montrer.
31. **`espace.racine('')` retombe sur le locataire du contexte.** Un `rmtree(racine(uid))` appelé avec un uid vide depuis le contexte de quelqu'un d'autre efface *son* répertoire, sans erreur. Toujours un uid explicite, validé par `espace.valide`, hors de tout `with dedans` — qui recréerait l'arborescence à la sortie.
32. **Une table sans politique n'est pas une table sans accès.** Sans `revoke all from anon, authenticated`, un propriétaire de table lirait tout. RLS forcé + zéro politique + revoke : les trois, pour que seule la clé de service voie `session`. Et le faux de test doit être aussi fermé que la base, sinon un `session_de` écrit avec le client d'une personne passe vert et rend vide en production.
33. **`storage.list(prefixe)` rend des noms RELATIFS au préfixe.** Contrôler « commence par `<uid>/` » refuse tout ; reconstruire la clé puis le contrôler ne contrôle rien. On contrôle le segment (vide, `/`, `..`, `id` nul), et la défense en profondeur est le RLS : sous le client de la personne, un mauvais préfixe rend une liste vide, jamais celle des autres.
34. **Ne jamais paginer par offset pendant qu'on supprime.** La liste rétrécit sous l'offset : la moitié des objets est sautée à chaque passe. Relire la première page jusqu'à ce qu'elle soit vide, avec un plafond de tours.
35. **PostgREST ne dit pas « relation does not exist ».** Une table absente du cache de schéma est PGRST205, une fonction absente PGRST202, et un `permission denied for function compter_generation` nomme aussi la fonction. Reconnaître par le code, pas par le nom : un grant manquant n'est pas une migration absente, et l'exploitant chercherait au mauvais endroit.
36. **Un refresh token rejoué plus de dix secondes après sa rotation tue toute la famille.** Deux instances (ou deux threads) qui renouvellent la même session au même instant déconnectent la personne une heure plus tard, sans cause visible. Verrou par session, relecture avant l'appel, réservation en base par compare-and-set, écriture conditionnelle sur le jeton consommé — et l'objet reçoit le jeton neuf AVANT l'écriture, parce que le jeton présenté est déjà consommé chez Supabase quoi qu'il arrive à la base.
37. **Un faux qui rend la ligne entière quel que soit le `select` cache une colonne jamais lue.** « Les colonnes du quota ne sont jamais lues » laissait la suite verte : le faux rendait tout, PostgREST ne rend que ce qu'on demande, et le plafond n'aurait refusé personne. Le faux projette maintenant les colonnes demandées.
38. **Un destinataire global est une fuite dès le deuxième compte.** Chaque CV généré partait à `MAIL_TO`, l'adresse du `.env` du serveur — celle de l'exploitant. Le destinataire est le courriel du locataire, ou personne.
39. **Un script de mutation tué en plein vol laisse la mutation dans l'arbre.** Le `finally` qui restaure ne tourne pas quand le processus est tué. Constaté : un relecteur interrompu a laissé `effacer_compte` sans `espace.valide`, et la suite tombait sur un test juste. Avant de conclure qu'un test est faux, vérifier que chaque motif « avant » du script est présent une fois — le script le fait au départ, pas après sa mort.
40. **Un script de vérification qui cherche une classe dans le HTML ne prouve pas qu'elle s'affiche.** `verifier_parcours.py` cherchait `lu__cite` dans la page : tous les volets sont dans le HTML quel que soit celui qui s'affiche, et la page rechargeait sur le mauvais depuis des semaines. Vérifier l'ÉTAT (`data-etape`), pas la présence d'un fragment.
41. **Un gabarit inclus avec `with context` lit les variables que la route lui passe, pas celles qu'il attend.** `_questions.html` boucle sur `groupes` ; `/bienvenue` passait `questions`. Jinja itère un `Undefined` à vide, sans erreur, et le volet est resté vide pour tout le monde. Un test qui rend la page avec une question ouverte et exige `data-question` aurait suffi.
42. **Une constante partagée qui déménage casse la page qui ne charge pas sa nouvelle feuille.** `avis()` est parti dans `atelier.js`, chargé par `base.html` — la page de bienvenue n'étend pas `base.html`. « J'ai fini » plantait, et la restitution depuis `sessionStorage` blanchissait la page au rechargement. Un test de gabarit sur l'ordre des scripts, et une restitution qui oublie sa mémoire au lieu de mourir.
43. **Compter des sujets distincts n'est pas compter des tours.** Chaque question du modèle porte son propre sujet : un seul appel atteignait le plafond de quatre « tours », et l'écran affirmait en vert que « le modèle estime en savoir assez » — c'est le compteur qui refusait. Deux fins différentes ne se disent pas avec la même phrase.
