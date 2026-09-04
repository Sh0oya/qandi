-- =============================================================================
--  Qandi — 004 : les sessions survivent au serveur
-- =============================================================================
--
--  A appliquer APRES 003_profil.sql. Idempotent : rejouable sans dommage.
--
--  POURQUOI UNE TABLE. La session vivait dans un dictionnaire Python, un par
--  processus. C'etait un prix honnete tant qu'il y avait UN processus : un
--  redemarrage deconnectait tout le monde, et c'est tout. Le jour ou il y en a
--  deux — une mise a jour sans coupure, une seconde instance — la personne
--  entree sur A n'existe pas sur B, et une capture d'extension arrivee sur B
--  rend « ouvre Qandi dans un onglet » alors que l'onglet est ouvert. Le module
--  `cvgen/app/comptes.py` l'avait annonce : « ce dictionnaire devient une
--  table, et rien d'autre ne bouge ». C'est cette table.
--
--  POURQUOI AUCUNE POLITIQUE. Cette table porte le JWT et le jeton de
--  rafraichissement de chaque personne connectee. Le RLS ordinaire (« chacun
--  voit ses lignes ») serait deja trop : la ligne se cherche a partir d'un
--  cookie qui ne porte PAS de JWT, donc il n'y a pas d'auth.uid() au moment ou
--  on la cherche. Seule la cle de service lit et ecrit ici — c'est le
--  quatrieme usage de sa liste blanche, ecrit dans `adapters/base.py`. Pour
--  anon et authenticated : `revoke all`, RLS force, et pas une politique. Une
--  table sans politique n'est pas une table sans acces : sans le `revoke`, un
--  proprietaire de table lirait tout.
--
--  POURQUOI L'EMPREINTE. Le cookie porte 32 octets aleatoires. On ne les ecrit
--  jamais : la cle primaire est leur SHA-256, comme pour la cle d'extension
--  (002). Une lecture de la table — sauvegarde egaree, cle de service qui fuit
--  — ne donne pas de quoi fabriquer un cookie valide.
--
--  CE QUE `renouvele_depuis` GARDE. Le jeton de rafraichissement de Supabase ne
--  s'utilise qu'une fois ; rejoue plus de dix secondes apres sa rotation, il
--  tue TOUTE la famille de jetons, et la personne est deconnectee « sans
--  raison » une heure plus tard. Deux instances qui renouvellent la meme
--  session au meme instant feraient exactement ca. La colonne est une
--  reservation : un seul appelant a la fois pose son horodatage (compare-and-
--  set), appelle Supabase, puis ecrit le nouveau jeton et efface la
--  reservation. Les autres attendent et relisent. Une reservation de plus de
--  soixante secondes est consideree abandonnee (l'instance est morte pendant
--  l'appel) et se reprend.
-- =============================================================================

create table if not exists public.session (
  empreinte        text primary key,
  utilisateur      uuid not null references auth.users(id) on delete cascade,
  courriel         text not null,
  jeton            text not null,
  rafraichir       text not null,
  expire_a         timestamptz not null,
  vue_le           timestamptz not null default now(),
  cree_le          timestamptz not null default now(),
  -- reservation du renouvellement : un seul appelant a la fois, toutes
  -- instances confondues
  renouvele_depuis timestamptz,
  constraint session_empreinte_hex check (empreinte ~ '^[0-9a-f]{64}$')
);

comment on table public.session is
  'Les sessions ouvertes. Lue et ecrite par la seule cle de service : aucune politique, et c''est voulu.';
comment on column public.session.empreinte is
  'SHA-256 hexadecimal de l''identifiant du cookie. Jamais l''identifiant lui-meme.';
comment on column public.session.jeton is
  'Le JWT de la personne. Il ne quitte jamais le serveur.';
comment on column public.session.rafraichir is
  'Le jeton de rafraichissement Supabase. Il tourne a chaque usage.';
comment on column public.session.vue_le is
  'Derniere requete vue. Une session inactive trente jours tombe.';
comment on column public.session.renouvele_depuis is
  'Reservation du renouvellement en cours. NULL = personne ne renouvelle.';

-- `session_de(uid)` rend la session la plus recemment vue d'une personne :
-- c'est celle que l'extension emprunte. L'index porte exactement cette
-- question.
create index if not exists session_par_utilisateur
  on public.session (utilisateur, vue_le desc);

alter table public.session enable row level security;
alter table public.session force row level security;
revoke all on public.session from anon, authenticated;
-- aucune politique : seule la cle de service (bypassrls) lit et ecrit ici.
