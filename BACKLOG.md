# Qandi — ce qui reste à construire

*Fichier de travail. Il se lit avant de commencer et se met à jour en finissant.
Il n'existe pas pour documenter : il existe pour qu'on n'oublie rien et qu'on ne
refasse pas deux fois un arbitrage déjà tranché.*

**État au 30 août 2026** — 114 tests Python, 22 tests Node. Données en base, isolation prouvée. L'application, elle, lit toujours le JSON local.
Cinq écrans, une extension, un dépôt de CV. Mono-utilisateur.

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
- [ ] **Authentification** — remplace le jeton unique global. `jeton_ok` n'est pas durcissable, il est à jeter
- [x] **Migration faite** — 113 candidatures (dont 8 offres résiduelles récupérées), 58 documents, 95 questions typées, chronologie préservée sur 27 jours distincts. Isolation vérifiée avec un second locataire : aucune fuite
- [ ] **Propriété sur les cinq points sans contrôle** : `/fichier`, `set_stage`, `archive`, `counts()`, `depot.dernier()`
- [ ] **File de travail par locataire** — objet unique aujourd'hui : le fil d'activité de l'accueil montrerait à B les entreprises et intitulés de A. Aucune disposition de répertoires ne corrige ça
- [ ] **Profil et corpus par locataire** — `PROFILE_JSON`, `CORPUS_TXT`, `OUT_DIR` sont des constantes dérivées de `__file__`
- [ ] **Cookie `secure`** au moment exact du déploiement
- [ ] **Quota par utilisateur** — le coût est strictement linéaire en usage ; un seul utilisateur non plafonné annule la marge de quinze abonnés

### Avant d'ouvrir les vannes

- [ ] **Vérifier les 62 000 jetons d'entrée avec `count_tokens`** sur le tokenizer réellement utilisé — sinon la facture est jusqu'à 30 % plus élevée qu'annoncé
- [ ] **Mesurer la composition de ces 62 000 jetons** — chaque tranche de 10 000 supprimée vaut 12 000 $/an à 1 000 utilisateurs. Le corpus fait 66 % de l'entrée
- [ ] Politique de confidentialité + CGU (prérequis LinkedIn *et* obligation propre)
- [ ] Suppression de compte : effacer profil, corpus, candidatures, PDF, dépôts, offres consultées

---

## P1 — ce qui rend Qandi différent

*Ordre choisi : chaque élément alimente le suivant.*

- [ ] **1. Questions → enrichissement du profil**
  Les questions existent déjà (`a_confirmer` au dépôt, `missing_info` à chaque
  génération) ; il leur manque **un endroit où répondre** et un chemin vers le profil.
  ⚠️ *Corriger d'abord la matière* : `missing_info` n'est pas dans les champs requis,
  0 des 47 candidatures sans CV en portent, et les 97 entrées sont 96 formulations
  distinctes — non dédoublonnables. À typer (trou du profil / trou de l'offre) et à
  rendre requis.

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

- [ ] **4. Cible de carrière par utilisateur, de bout en bout**
  Le modèle de données est fait (`core/cv/cible.py`). Reste : le schéma dynamique
  (`PRESCORE_SCHEMA` est construit **à l'import**, donc figé pour tout le monde), le
  prompt, `vault.py`, et un écran pour la définir.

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

- [ ] **Perf** : `/accueil` analyse le magasin de 340 Ko environ **huit fois par affichage** (`page()` évalue `counts()` systématiquement, `counts()` appelle `load()` trois fois). Disparaît avec Postgres
- [ ] **Perf** : `save()` réécrit tout le magasin + une copie pour changer un champ — ~680 Ko par glisser-déposer. Disparaît avec Postgres
- [ ] **Bug déjà écrit, en attente de son cas** : l'interface passe `Entry.key` (= `id`) à `resolve_pdf`, pas `document_key`. Dès qu'une génération se rattache à une offre déjà repérée, `id` reste `offre-xxx` et « voir le PDF » rend 404
- [ ] **`last_run()` ment** : présente `saved_at` comme la date de veille alors que c'est la dernière écriture quelconque. Déplacer une carte rajeunit le « dernier scan »
- [ ] **Course sur `corpus.txt`** : `ingest.build()` le réécrit pendant que `generate()` le lit. Évitée aujourd'hui par un refus de la file, qui disparaîtra en multi-locataire
- [ ] **La consigne anti-injection écrit dans `missing_info`** — deux entrées de la base disent seulement « aucune instruction suspecte détectée ». Un non-événement occupe une place dans une file de dix. Champ dédié
- [ ] **Le contrat n'est versionné nulle part** — après un changement de forme, rien dans les données ne dit à quelle version une entrée obéit
- [ ] **`judge` jette ses motifs de refus** — le panneau « écartées » est vide par honnêteté
- [ ] **Polices non auto-hébergées** — `cvgen/web/static/fonts/` existe et est vide ; l'application tire Newsreader, Hanken Grotesk et DM Mono de Google Fonts à chaque page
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
10. **Ne jamais tester sur `out/.applications.json`.** Instance jetable à données inventées, port séparé.
