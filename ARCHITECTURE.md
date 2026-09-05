# Architecture cible

*Mise à jour le 31 août 2026. Les trois défauts décrits ci-dessous sont corrigés :
le tableau « À jeter » n'est plus une intention, c'est un journal. Ce qui reste
ouvert est marqué comme tel.*

## Le problème, nommé

L'outil marchait bien pour une personne et ne pouvait pas en servir deux. Pas à cause
de sa taille — 5 600 lignes, c'est peu — mais à cause de trois défauts de structure.

**Sept magasins d'état qui ne se parlent pas.** `profile.json`, `corpus.txt`,
`out/AAAA-MM-JJ/*.{pdf,docx,md,json}`, `out/.review.json`, `out/.scout.json`,
`.cvgen_token`, et le vault Obsidian. Chacun a son format, sa façon d'être lu, et aucun
n'a de verrou. `review.load_entries()` fait un `rglob` récursif sur tout `out/` **à
chaque appel** : c'est la base de données.

**La logique métier est mélangée à ses entrées-sorties.** `render_pdf` lit
`C:\Windows\Fonts`, écrit un fichier, le rouvre pour le vérifier. `schema.validate` lit
des listes noires qui encodent la biographie d'une personne. `config` mute
`os.environ` à l'import et dérive ses chemins de `__file__` — ce qui fait du **répertoire
d'installation la frontière de tenant**.

**Le mécanisme de livraison était le programme.** `server.py` était un
`BaseHTTPRequestHandler` avec un `if route ==` par endpoint ; `ui.py` une chaîne Python
de 1 435 lignes où chaque accolade CSS devait être doublée pour survivre à
`str.format()`. Les deux ont été supprimés le 30 août 2026 au profit de
`cvgen/web/app.py` — FastAPI, Jinja2, et rien de la logique métier.

## Ce qui est du bricolage, et ce qui est le produit

La distinction gouverne toute la refonte. **On jette la plomberie, on garde le métier.**

| À jeter | Pourquoi | Remplacé par | État |
|---|---|---|---|
| `http.server` + routage par `if` | un endpoint = une branche, aucune validation d'entrée | FastAPI | **fait** (30/08) |
| `webui.py`, chaîne de 1 181 lignes | accolades doublées, aucun outillage possible | Jinja2 | **fait** (30/08) |
| `out/` parcouru en `rglob` | c'est une base de données sans index ni verrou | PostgreSQL | **fait** (31/08) |
| `.review.json` / `.scout.json` | lecture-modification-écriture concurrente non protégée | table `candidature` | **fait** (31/08) |
| `.cvgen_token`, un jeton global | un secret partagé n'est pas une authentification | sessions + Supabase Auth | **fait** (31/08) |
| `queue.Queue` en mémoire + 1 worker | une coupure perd la file ; débit plafonné à 1 | file en base (`travail`) | *table créée, pas encore lue — la file est en mémoire mais chaque travail porte son propriétaire* |
| `config.ROOT` depuis `__file__` | le dossier d'installation est la frontière de tenant | `cvgen/app/espace.py` | **fait** (31/08) |

| À garder | Pourquoi c'est le produit |
|---|---|
| `render_pdf` — géométrie, ajustement, porte d'extraction | 617 lignes de mesures au point près et un invariant mono-colonne vérifié plutôt que supposé |
| `schema` — validation et garde-fous | le moteur qui rejette et redemande ; c'est lui qui empêche d'inventer |
| `prompts` + barèmes | la méthode de rédaction et les deux rubriques de notation |
| `scout.judge` + dédoublonnage | quatre filtres et un test de recouvrement, agnostiques de la source |
| `connectors/` | écrit propre, déjà séparé |

## Comment l'isolation tient, en trois couches

Elles ne se remplacent pas, et aucune ne suffit seule.

| Couche | Dit quoi | Où | Ce qu'elle rattrape |
|---|---|---|---|
| la **session** | qui fait cette requête | `app/comptes.py`, table `session` (004) | un inconnu, une session sortie, un cookie volé après déconnexion |
| le **contexte** | au nom de qui ce code lit | `app/espace.py` | un chemin ou une requête écrits sans savoir de qui on parle : **ça lève**, il n'y a pas de valeur par défaut |
| le **RLS** | ce qui est permis | `supabase/001_socle.sql` | un filtre oublié dans une route, une clé devinée, un identifiant d'autrui |

Trois conséquences qui gouvernent le code :

1. **Le serveur crée un client par session, porteur du JWT de la personne.** La clé de
   service porte `BYPASSRLS` et `FORCE ROW LEVEL SECURITY` ne l'arrête pas : elle ne
   sert qu'à la liste explicite écrite dans `adapters/base.py` — quatre usages : la
   clé d'extension, la reprise, la suppression de compte, la table des sessions
   (qu'on cherche à partir d'un cookie sans JWT).
2. **Le worker aussi.** Il emprunte la session de la personne plutôt que la clé de
   service — parce qu'il appelle `applications.load()` pour rapprocher une génération
   d'une offre par son URL, et que sous `BYPASSRLS` ce `load()` rendrait les
   candidatures de tout le monde.
3. **Le `with dedans(session)` est répété à chaque route** au lieu d'être caché dans une
   dépendance. FastAPI exécute les dépendances `def` dans un autre thread du pool que la
   route : un `contextvars` posé là n'existerait pas ici, et tout marcherait — avec les
   droits de personne, jusqu'au jour où quelqu'un lirait les données d'un autre.

## La structure cible

Trois anneaux et **une seule règle** : `core/` n'importe rien de `adapters/`, `web/` ou
`worker/`. Un test le vérifie par analyse d'imports — c'est ce qui empêche la structure
de se re-mélanger dans six mois.

```
core/            pur. aucun réseau, aucun disque, aucune variable d'environnement.
  cv/            schéma, validation, garde-fous, barèmes
  render/        pdf et docx : dict de contenu -> octets, plus la vérification
  prompt/        construction des blocs, cache-aware
  watch/         filtre d'offres, dédoublonnage, pertinence
ports/           interfaces dont le core a besoin (Protocol) :
                 LLMClient, Storage, Mailer, OfferSource, Clock
adapters/        implémentations : anthropic, postgres, s3/fs, smtp, france_travail, ats
app/             cas d'usage : GenerateCV, RunWatch, Prescore, MoveStage, Onboard
web/             FastAPI : routes, auth, templates Jinja
worker/          exécuteur de la file
```

Ce que ça change concrètement :

- `render_pdf.render(cv, header, template) -> bytes` au lieu d'écrire un fichier. Testable
  sans disque, exécutable dans un conteneur, et les polices sont **embarquées** au lieu
  d'être cherchées dans `C:\Windows\Fonts` — le repli silencieux sur Helvetica latin-1
  qui décompose les accents disparaît.
- `validate(payload, profile, rules) -> Result`. Les règles deviennent des données, pas
  des constantes de module. C'est ce qui rend le multi-tenant possible.
- `Settings` injecté, plus de chemins dérivés de `__file__`.

## Le modèle de données

Une entité centrale, et tout s'y accroche. **`Application` remplace à elle seule
`.scout.json`, `.review.json` et le parcours de `out/`.**

```
organization ──< user ──< profile          (source de vérité, versionnée)
                    │
                    ├──< rule              (garde-fous, dérivés du profil)
                    ├──< source_connection (France Travail, boards ATS)
                    └──< application       ← l'entité centrale
                            ├─ offer_*     (source, url, entreprise, intitulé, texte)
                            ├─ stage       (repérée → postulée → entretien → offre → refusée)
                            ├─ scores      (match, trajectoire, détail)
                            └──< document  (pdf, docx, trace) → clé de stockage objet
```

`offer_raw_text` est **nullable et purgé après génération** : accumuler des annonces
reconstituerait une base de données tierce, et ferait revenir le droit sui generis que
le passage aux sources autorisées avait justement écarté.

## Décisions de simplicité

**PostgreSQL est le seul magasin, file d'attente comprise.** Un `SELECT ... FOR UPDATE
SKIP LOCKED` fait une file durable en trente lignes. Ajouter Redis pour ça, c'est un
service de plus à déployer, surveiller et sauvegarder pour un gain nul à cette échelle.
C'est la plus grosse économie de pièces mobiles de la refonte.

**Un seul déploiement.** FastAPI sert l'API *et* les pages. Jinja2 + HTMX plutôt qu'un
front séparé : pas de build, pas de second dépôt, pas de CORS à gérer. Le jour où un
vrai front s'impose, l'API est déjà là.

**Python de bout en bout.** Réécrire `render_pdf` en TypeScript, ce serait jeter les
mesures au point près et réintroduire chaque bug déjà corrigé.

**Le stockage est un port.** Système de fichiers en local, S3 en production, une seule
interface. Aucun code métier ne connaît la différence.

## Ordre d'exécution

Chaque étape laisse le dépôt vert et livrable.

1. **Extraire le noyau pur.** Déplacer schéma, rendu, prompt, filtre vers `core/`, couper
   les dépendances aux constantes de module, ajouter le test d'imports qui verrouille la
   règle. Aucun changement de comportement.
2. **`Settings` et ports.** Supprimer `config.ROOT`, injecter. Le stockage passe derrière
   un port ; les polices sont embarquées.
3. **Base et modèle.** PostgreSQL, migrations, `Application` comme entité centrale,
   reprise des données existantes depuis `out/`.
4. **API et pages.** FastAPI, authentification par session, templates. La file passe en
   base.
5. **Onboarding.** Dépôt de CV → extraction → entretien court → profil *et* règles
   générées. C'est le différenciateur produit.
6. **Facturation.** Stripe, plans, quotas appliqués avant l'appel modèle.
