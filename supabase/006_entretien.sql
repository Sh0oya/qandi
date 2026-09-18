-- =============================================================================
--  Qandi — 006 : la discussion a des tours, et chaque question dit pourquoi
-- =============================================================================
--
--  A appliquer APRES 005_quota.sql. Idempotent : rejouable sans dommage.
--
--  CE QUE 001 AVAIT LAISSE. La table `question` porte un `sujet` pour regrouper
--  et rien pour compter. Le code comptait les TOURS de discussion en comptant
--  les sujets distincts — or chaque question du modele porte son propre sujet
--  (« experience:concilium », « chiffres:reporting »), et le depot ajoute
--  « depot ». Un seul appel au modele suffisait donc a atteindre le plafond de
--  quatre tours, et l'ecran affirmait en vert que « le modele estime en savoir
--  assez » alors qu'il n'avait rien estime : c'est le compteur qui refusait.
--
--  POURQUOI UNE COLONNE SUR LA QUESTION ET PAS UN COMPTEUR SUR LE PROFIL. Un
--  tour est un lot de questions posees ensemble ; le numero sur chaque ligne
--  dit de quel lot elle vient, ce qu'un compteur global ne dirait pas. Le
--  nombre de tours joues est alors `count(distinct tour)`, et une relance nee
--  d'un rangement rejoint le tour courant sans en ouvrir un.
--
--  `pourquoi` ET `exemple` EXISTAIENT DEJA, MAIS SEULEMENT DANS LE PROMPT. Le
--  schema de questions exige du modele un `pourquoi` (ce que la reponse va
--  changer) et prevoit un `exemple` (le niveau de detail attendu) ; la table ne
--  les gardait pas, donc la personne repondait a des questions nues, sans
--  savoir a quoi ca sert ni jusqu'ou aller. Les deux colonnes sont du texte
--  libre venu du modele : elles s'affichent, elles n'entrent jamais dans le
--  profil.
--
--  LE CODE TOLERE L'ABSENCE DE CETTE MIGRATION. `cvgen/app/bienvenue.py` relit
--  sans ces colonnes si PostgREST les refuse, insere sans elles, et retombe sur
--  l'ancien comptage par sujet en l'ecrivant dans le journal. Rien ne devient
--  blanc parce qu'un `alter table` attend — mais la discussion ne compte juste
--  qu'une fois 006 appliquee.
-- =============================================================================

alter table public.question
  add column if not exists tour     smallint,
  add column if not exists pourquoi text,
  add column if not exists exemple  text;

comment on column public.question.tour is
  'Le lot de questions posees ensemble. Le nombre de tours joues est count(distinct tour) ; '
  'les questions du depot (sujet « depot ») et les reprises n''en ont pas.';
comment on column public.question.pourquoi is
  'Ce que la reponse va changer, en une phrase du modele. Affiche, jamais verse au profil.';
comment on column public.question.exemple is
  'Une reponse-type sur un cas invente, pour montrer le niveau de detail attendu. '
  'Affiche en placeholder, jamais verse au profil.';
