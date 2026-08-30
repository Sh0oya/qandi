-- =============================================================================
-- Qandi — socle multi-locataire
--
-- CE QUE CE SCHEMA CHOISIT, ET POURQUOI.
--
-- 1. LE RLS EST LA GARANTIE POUR LE TRAFIC PORTEUR D'UN JWT UTILISATEUR — ET
--    POUR LUI SEUL. L'audit avait trouve cinq endroits sans controle de
--    proprietaire : /fichier, set_stage, archive, counts et depot.dernier.
--    Ecrits a la main, ces controles sont un probleme de discipline : il suffit
--    qu'une route future oublie un WHERE. Ici la ligne n'est pas visible, meme
--    quand le code oublie de filtrer.
--
--    MAIS CETTE GARANTIE A UNE LIMITE PRECISE, ET IL FAUT LA CONNAITRE AVANT DE
--    S'Y FIER. FORCE ne retire que l'exemption du PROPRIETAIRE de la table. Un
--    role portant BYPASSRLS ignore la securite de ligne en toutes circonstances,
--    FORCE compris — et `service_role` porte BYPASSRLS. Toute requete faite avec
--    la cle de service voit donc TOUT, et les cinq trous de l'audit se
--    rouvriraient exactement a l'identique.
--
--    Deux regles en decoulent, et elles sont dans le code, pas ici :
--      - le serveur cree un client PAR REQUETE avec le JWT de l'utilisateur ;
--      - la cle de service ne sert qu'a une liste explicite d'operations, et le
--        worker qui depile un travail porte toujours
--        « where utilisateur = travail.utilisateur ».
--    Le RLS attrape l'oubli ordinaire ; il n'attrape pas l'usage de la mauvaise
--    cle. C'est ce que ce commentaire affirmait a tort.
--
-- 2. UNE SEULE TABLE POUR TOUT LE CYCLE. Il y avait deux magasins decrivant la
--    meme chose — l'offre reperee par la veille, et la candidature — relies
--    apres coup par l'URL. Ce raccordement produit deja un bug : l'interface
--    passe l'identifiant a resolve_pdf, et des qu'une generation se rattache a
--    une offre deja reperee, l'identifiant reste celui de l'offre et le bouton
--    « voir le PDF » rend 404. Une seule entite, dont « reperee » est le premier
--    etat, supprime le raccordement et le bug avec.
--
-- 3. LES IDENTIFIANTS SONT OPAQUES. 58 des 105 identifiants actuels sont des
--    chemins de fichier contenant le nom de la personne, et ils apparaissent
--    dans les URL. Une cle partagee fuitait l'identite avant meme d'ouvrir le
--    PDF.
--
-- 4. CE QUI EST DERIVE RESTE DERIVE. « Une note sans document est une
--    pre-evaluation » etait une deduction faite sur un fait verifiable plutot
--    que sur un champ declaratif qu'on peut oublier de mettre a jour. La colonne
--    generee garde cette propriete.
-- =============================================================================

create extension if not exists "pgcrypto";

-- ============================================================ les etapes ====

-- Cinq etapes, dont quatre sur le tableau. « refusee » en sort sans y etre
-- comptee comme un echec de suivi : elle est comptee ailleurs.
create type etape_candidature as enum (
  'reperee', 'postulee', 'entretien', 'offre', 'refusee'
);

-- Par ou la page a ete lue. Trois qualites de capture qui ne se valent pas, et
-- que le produit savait deja distinguer sans jamais le dire.
create type provenance_lecture as enum ('jsonld', 'selecteur', 'page', 'colle');

-- Un trou du PROFIL se demande a la personne. Un trou de l'OFFRE se pose en
-- entretien. Les confondre, c'est poser a quelqu'un une question dont il n'a pas
-- la reponse.
create type genre_question as enum ('profil', 'offre', 'indetermine');


-- ============================================================== le profil ===

create or replace function public.poids_cible_valides(c jsonb)
returns boolean
language sql
immutable
as $$
  select c is null
      or coalesce((select sum((e->>'poids')::int)
                     from jsonb_array_elements(c->'criteres') e), -1) = 100;
$$;


create table public.profil (
  utilisateur   uuid primary key references auth.users(id) on delete cascade,

  nom           text not null default '',
  titre         text not null default '',
  localisation  text not null default '',
  courriel      text not null default '',
  telephone     text not null default '',
  liens         text[] not null default '{}',

  -- Le profil filtre envoye au modele. Liste blanche appliquee a l'ecriture :
  -- une cle inconnue n'atteint jamais le prompt.
  contenu       jsonb not null default '{}'::jsonb,

  -- Les garde-fous, lus HORS liste blanche. Le prompt recoit une version filtree
  -- ou ils n'ont rien a faire ; la validation, elle, a besoin de la liste exacte.
  garde_fous    text[] not null default '{}',

  -- LA CIBLE DE CARRIERE. Elle etait ecrite dans le code source — le prompt
  -- nommait « Forward Deployed Engineer dans DEUX ANS ». Des qu'il y a deux
  -- utilisateurs, le second serait note contre la trajectoire du premier.
  cible         jsonb,

  corpus        text not null default '',
  cree_le       timestamptz not null default now(),
  modifie_le    timestamptz not null default now(),

  -- Les poids d'une cible totalisent 100, sinon deux utilisateurs ont des notes
  -- qui ne se comparent pas. La regle vit dans le code ET ici : une donnee qui
  -- n'est vraie que si l'application y pense n'est pas une donnee vraie.
  --
  -- Par une fonction et non en ligne : PostgreSQL refuse toute sous-requete dans
  -- un CHECK, et sommer un tableau JSON en demande une. La fonction est IMMUTABLE
  -- et ne lit que son argument — un CHECK qui consulterait une autre table serait
  -- faux des la premiere restauration de sauvegarde.
  constraint cible_totalise_cent check (public.poids_cible_valides(cible))
);

comment on column public.profil.contenu is
  'Profil filtre par liste blanche. Source de verite : aucun modele n''y ecrit seul.';


-- ========================================================= la candidature ===

create table public.candidature (
  id             uuid primary key default gen_random_uuid(),
  utilisateur    uuid not null references auth.users(id) on delete cascade,

  -- --- l'offre, comme attributs et non comme entite separee ---
  entreprise     text not null default '',
  intitule       text not null default '',
  lieu           text not null default '',
  url            text,
  source         text not null default '',
  publiee_le     date,
  -- Pertinence de tri, calculee en local et gratuitement. A ne pas confondre
  -- avec les deux notes du modele.
  pertinence     int not null default 0,
  motifs         text[] not null default '{}',
  provenance     provenance_lecture,

  -- --- pre-evaluation, avant toute generation ---
  match_estime      int check (match_estime between 0 and 100),
  trajectoire_estimee int check (trajectoire_estimee between 0 and 100),
  verdict        text not null default '',
  apports        text[] not null default '{}',
  impasses       text[] not null default '{}',

  -- --- generation, absente tant que le CV n'est pas redige ---
  document_cle   text,
  genere_le      timestamptz,
  match_note     int check (match_note between 0 and 100),
  trajectoire_note int check (trajectoire_note between 0 and 100),
  match_detail   jsonb,
  trajectoire_detail jsonb,
  match_motif    text not null default '',
  trajectoire_motif text not null default '',
  angle          text not null default '',
  langue         text not null default 'fr' check (langue in ('fr', 'en')),
  pages          int not null default 0,
  mots_cles      text[] not null default '{}',
  exigences_absentes text[] not null default '{}',
  avertissement_exclusion text not null default '',
  contact        text not null default '',
  lettre         text not null default '',
  coupes         text[] not null default '{}',

  -- --- le cycle ---
  etape          etape_candidature not null default 'reperee',
  etape_le       timestamptz,
  -- ECARTER N'EST PAS SE FAIRE REFUSER. Les deux sortent du tableau, pas au meme
  -- titre : l'un est une decision du candidat, l'autre celle d'un employeur.
  -- Les confondre ecrivait une histoire fausse.
  ecartee        boolean not null default false,

  cree_le        timestamptz not null default now(),
  modifie_le     timestamptz not null default now(),

  -- Le texte de l'offre est EPHEMERE : l'accumuler re-declenche le droit sui
  -- generis du producteur de base de donnees. Il est purge apres generation.
  texte_offre    text,
  texte_purge_le timestamptz,

  -- « Une note sans document est une pre-evaluation. » Deduit d'un fait
  -- verifiable, jamais declare : un champ declaratif finit par mentir.
  est_estimation boolean generated always as (document_cle is null) stored,

  -- PAS D'UNICITE SUR L'URL, et c'est la donnee qui l'a dit. Elle paraissait
  -- evidente ; les 105 candidatures existantes la contredisent de deux facons.
  -- Neuf d'entre elles partagent « jobs.example.com », une URL bouche-trou saisie
  -- a la main. Et cinq autres paires sont de vraies RE-candidatures au meme
  -- poste, a des etapes differentes — refusee puis reperee de nouveau. Une URL
  -- n'est donc pas une identite : c'est un lien.
  --
  -- Le doublon reste un signal utile, mais c'est a l'interface de le dire, pas a
  -- la base de le refuser.
  constraint url_absolue check (url is null or url ~ '^https?://'),

  -- Une chaine vide n'est pas une absence de document, et la colonne generee
  -- ci-dessus en depend : sans cette contrainte, 47 lignes migrees avec
  -- document_key = '' se declareraient « pas une estimation » alors qu'elles
  -- n'ont aucun CV.
  constraint document_cle_non_vide check (document_cle is null or document_cle <> ''),

  -- Sert de cible aux cles etrangeres composites de `question` et `travail`.
  -- Sans elle, A peut rattacher son propre travail a la candidature de B : la
  -- politique passe (le travail appartient bien a A), la cle etrangere passe (la
  -- ligne de B existe), et le worker genere pour A un CV a partir des donnees de
  -- B. Une verification d'integrite referentielle contourne toujours le RLS.
  constraint candidature_id_utilisateur unique (id, utilisateur)
);

create index candidature_par_tableau
  on public.candidature (utilisateur, etape)
  where not ecartee;

create index candidature_recentes
  on public.candidature (utilisateur, cree_le desc);

-- Pour retrouver une offre deja vue et prevenir « tu as deja postule ici ».
create index candidature_par_url
  on public.candidature (utilisateur, url)
  where url is not null;

-- Le tri par pertinence sur les offres non encore evaluees : le cas exact de
-- l'ecran Trouver.
create index candidature_a_evaluer
  on public.candidature (utilisateur, pertinence desc)
  where match_estime is null and not ecartee;


-- ============================================================ les questions =

-- CE QUE LE MODELE A REFUSE D'AFFIRMER. C'est l'actif du produit : une preuve,
-- pas une promesse. Une table plutot qu'un tableau JSON parce qu'on veut y
-- REPONDRE, et qu'une reponse a une date et un auteur.
create table public.question (
  id           uuid primary key default gen_random_uuid(),
  utilisateur  uuid not null references auth.users(id) on delete cascade,
  candidature  uuid,

  genre        genre_question not null default 'indetermine',
  texte        text not null,
  -- Le sujet, pour regrouper : les 97 entrees actuelles sont 96 formulations
  -- distinctes, donc indedoublonnables telles quelles.
  sujet        text,

  reponse      text,
  repondue_le  timestamptz,
  -- Une reponse ne rejoint le profil que si quelqu'un l'accepte. Le profil est
  -- la source de verite : aucun modele n'y ecrit seul.
  versee_le    timestamptz,

  cree_le      timestamptz not null default now(),

  -- COMPOSITE, ET C'EST TOUT L'INTERET : la candidature designee doit appartenir
  -- au meme utilisateur. Le moteur le refuse, donc aucune route ne peut
  -- l'oublier. Ca ferme aussi un oracle d'existence — sans cette forme, la
  -- reussite ou l'echec de l'insertion disait a A si un identifiant donne
  -- existait chez quelqu'un d'autre.
  constraint question_meme_proprietaire
    foreign key (candidature, utilisateur)
    references public.candidature (id, utilisateur) on delete cascade
);

create index question_ouvertes
  on public.question (utilisateur, genre, cree_le desc)
  where reponse is null;


-- ============================================================== les depots ==

-- Un depot PROPOSE, il n'ecrit jamais le profil. Si un modele ecrivait
-- directement dans le profil, le CV genere serait verifie contre des donnees
-- elles-memes produites par un modele : les garde-fous n'auraient plus de sol.
create table public.depot (
  id            uuid primary key default gen_random_uuid(),
  utilisateur   uuid not null references auth.users(id) on delete cascade,

  fichier       text not null,
  propose       jsonb not null,
  -- Les elements dont la citation est INTROUVABLE dans le document. Recherche
  -- faite en Python, pas par le modele. C'est la forme que prend une invention.
  non_etaye     text[] not null default '{}',
  illisible     text[] not null default '{}',

  accepte_le    timestamptz,
  cree_le       timestamptz not null default now()
);

create index depot_recents on public.depot (utilisateur, cree_le desc);


-- ================================================================ la file ===

-- La file etait un objet de module UNIQUE : une veille lancee par A renvoyait
-- 409 a B, et le fil d'activite de l'accueil montrait a B les entreprises et
-- intitules des travaux de A. Une fuite dans l'interface, pas un probleme
-- d'ordonnancement — et aucune disposition de repertoires ne la corrigeait.
create table public.travail (
  id           uuid primary key default gen_random_uuid(),
  utilisateur  uuid not null references auth.users(id) on delete cascade,
  candidature  uuid,

  genre        text not null check (genre in ('cv', 'depot', 'veille', 'evaluation')),
  libelle      text not null default '',
  etat         text not null default 'attente'
                 check (etat in ('attente', 'en_cours', 'fini', 'echoue')),
  etape        text not null default '',
  resume       text not null default '',
  erreur       text not null default '',
  tentative    int not null default 1,

  charge       jsonb,
  cree_le      timestamptz not null default now(),
  demarre_le   timestamptz,
  fini_le      timestamptz,

  -- Meme raison que pour `question`, et l'enjeu est plus grand ici : un travail
  -- rattache a la candidature d'un autre ferait generer un CV a partir de ses
  -- donnees, et le rendrait au demandeur.
  constraint travail_meme_proprietaire
    foreign key (candidature, utilisateur)
    references public.candidature (id, utilisateur) on delete cascade
);

create index travail_en_attente
  on public.travail (utilisateur, cree_le)
  where etat in ('attente', 'en_cours');


-- ================================================== la mise a jour des dates

create or replace function public.marquer_modifie()
returns trigger
language plpgsql
as $$
begin
  new.modifie_le := now();
  return new;
end;
$$;

create trigger profil_modifie before update on public.profil
  for each row execute function public.marquer_modifie();
create trigger candidature_modifiee before update on public.candidature
  for each row execute function public.marquer_modifie();


-- =============================================================== LE RLS =====
--
-- ENABLE seul ne suffit pas : le proprietaire de la table contourne ses propres
-- politiques. FORCE le lui interdit, y compris depuis une migration ou un script
-- lance avec le mauvais role.

alter table public.profil       enable row level security;
alter table public.candidature  enable row level security;
alter table public.question     enable row level security;
alter table public.depot        enable row level security;
alter table public.travail      enable row level security;

alter table public.profil       force row level security;
alter table public.candidature  force row level security;
alter table public.question     force row level security;
alter table public.depot        force row level security;
alter table public.travail      force row level security;

-- Une politique par table et par verbe plutot qu'un FOR ALL : WITH CHECK ne
-- s'applique qu'aux ecritures, et le melanger a la lecture rend la regle
-- illisible au moment ou on la relit pour de mauvaises raisons.

-- profil : la cle primaire EST l'utilisateur.
create policy profil_lecture on public.profil
  for select using ((select auth.uid()) = utilisateur);
create policy profil_insertion on public.profil
  for insert with check ((select auth.uid()) = utilisateur);
create policy profil_modification on public.profil
  for update using ((select auth.uid()) = utilisateur)
              with check ((select auth.uid()) = utilisateur);
create policy profil_suppression on public.profil
  for delete using ((select auth.uid()) = utilisateur);

create policy candidature_lecture on public.candidature
  for select using ((select auth.uid()) = utilisateur);
create policy candidature_insertion on public.candidature
  for insert with check ((select auth.uid()) = utilisateur);
create policy candidature_modification on public.candidature
  for update using ((select auth.uid()) = utilisateur)
              with check ((select auth.uid()) = utilisateur);
create policy candidature_suppression on public.candidature
  for delete using ((select auth.uid()) = utilisateur);

create policy question_lecture on public.question
  for select using ((select auth.uid()) = utilisateur);
create policy question_insertion on public.question
  for insert with check ((select auth.uid()) = utilisateur);
create policy question_modification on public.question
  for update using ((select auth.uid()) = utilisateur)
              with check ((select auth.uid()) = utilisateur);
create policy question_suppression on public.question
  for delete using ((select auth.uid()) = utilisateur);

create policy depot_lecture on public.depot
  for select using ((select auth.uid()) = utilisateur);
create policy depot_insertion on public.depot
  for insert with check ((select auth.uid()) = utilisateur);
create policy depot_modification on public.depot
  for update using ((select auth.uid()) = utilisateur)
              with check ((select auth.uid()) = utilisateur);
create policy depot_suppression on public.depot
  for delete using ((select auth.uid()) = utilisateur);

create policy travail_lecture on public.travail
  for select using ((select auth.uid()) = utilisateur);
create policy travail_insertion on public.travail
  for insert with check ((select auth.uid()) = utilisateur);
create policy travail_modification on public.travail
  for update using ((select auth.uid()) = utilisateur)
              with check ((select auth.uid()) = utilisateur);
create policy travail_suppression on public.travail
  for delete using ((select auth.uid()) = utilisateur);


-- ====================================================== le profil a l'arrivee

-- PAS DE TRIGGER SUR auth.users, ET C'EST UN CHOIX. Il en existait un ici, et il
-- posait deux problemes qu'aucune ecriture soignee ne resolvait :
--
--   - il inserait dans une table en FORCE RLS pendant l'inscription, un moment
--     ou auth.uid() est NULL. Soit la politique refuse et l'inscription echoue,
--     soit elle passe parce que le proprietaire de la fonction porte BYPASSRLS
--     — et alors FORCE ne veut plus rien dire a cet endroit. Aucune des deux
--     issues n'est bonne ;
--   - il supposait le droit de creer un trigger dans le schema auth, qui
--     n'appartient pas a la migration.
--
-- Le profil est donc cree par le serveur a la premiere requete authentifiee,
-- avec le JWT de la personne : auth.uid() est renseigne, la politique
-- d'insertion s'applique normalement, et rien ne contourne rien.
--
--   insert into profil (utilisateur) values (auth.uid())
--   on conflict (utilisateur) do nothing;


-- ============================================================ le stockage ===

-- Les PDF et DOCX generes. Prive : aucune lecture anonyme.
-- CORRECTIF, PAS PASSIF. Avec « do nothing », un bucket deja cree en public — par
-- le tableau de bord, ou par une version precedente de ce fichier — le restait,
-- et le commentaire ci-dessus devenait un mensonge : sur un bucket public,
-- /storage/v1/object/public/... sert l'objet SANS evaluer storage.objects. Les
-- quatre politiques ecrites plus bas ne sont alors jamais atteintes, et
-- n'importe qui lit le CV de n'importe qui avec la seule URL.
--
-- Les deux dernieres colonnes ferment un autre chemin : sans liste de types, un
-- locataire depose un HTML sous son prefixe et le fait servir depuis l'origine
-- du projet, partagee par tous.
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('documents', 'documents', false, 12582912,
        array['application/pdf',
              'application/vnd.openxmlformats-officedocument.wordprocessingml.document'])
on conflict (id) do update set
  public            = false,
  file_size_limit   = excluded.file_size_limit,
  allowed_mime_types = excluded.allowed_mime_types;

-- Le chemin est <uid>/<uuid de la candidature>.pdf — et le nom lisible par un
-- humain vit dans les metadonnees de l'objet, pas dans la cle.
--
-- SORTIR LE PATRONYME DE L'IDENTIFIANT NE SERVAIT A RIEN S'IL RESTAIT DANS LE
-- CHEMIN. Les identifiants de candidature deviennent des uuid parce que les
-- anciens contenaient le nom de la personne ; ecrire ensuite
-- <uid>/2026-08-30/CV_mathieu_haye_entreprise.pdf remettait exactement la meme
-- donnee au meme endroit, dans une cle qui voyage dans les URL signees.
--
-- Le prefixe est compare a l'identifiant de l'utilisateur, mais foldername ne
-- normalise rien : « <uid>/../<autre>/cv.pdf » a bien <uid> pour premier
-- segment. D'ou le refus explicite des sauts de repertoire.
create or replace function public.objet_du_locataire(nom text)
returns boolean
language sql
stable
as $$
  select nom is not null
     and nom !~ '(^|/)\.\.(/|$)'          -- aucun saut de repertoire
     and nom !~ '^/'                       -- aucun chemin absolu
     and (storage.foldername(nom))[1] = (select auth.uid())::text;
$$;

create policy documents_lecture on storage.objects
  for select using (bucket_id = 'documents' and public.objet_du_locataire(name));
create policy documents_depot on storage.objects
  for insert with check (bucket_id = 'documents' and public.objet_du_locataire(name));
-- USING dit ce qu'on a le droit de modifier, WITH CHECK ce qu'on a le droit
-- d'obtenir apres modification. Sans le second, un renommage vers le prefixe d'un
-- autre serait accepte — Postgres retombe aujourd'hui sur USING, mais c'est un
-- repli, pas une intention ecrite.
create policy documents_remplacement on storage.objects
  for update using (bucket_id = 'documents' and public.objet_du_locataire(name))
              with check (bucket_id = 'documents' and public.objet_du_locataire(name));
create policy documents_suppression on storage.objects
  for delete using (bucket_id = 'documents' and public.objet_du_locataire(name));


-- ================================================ la suppression de compte ==

-- CE QUE SQL NE PEUT PAS FAIRE, ET QU'IL NE FAUT PAS FAIRE SEMBLANT DE FAIRE.
--
-- Les cascades effacent les tables. Le stockage, non : supprimer une ligne de
-- storage.objects retire la METADONNEE, pas le fichier — l'octet reste chez le
-- fournisseur, et le compte est declare efface alors qu'il ne l'est pas. Un
-- trigger qui faisait ce DELETE donnait donc une fausse assurance, ce qui est
-- pire que de ne rien faire.
--
-- L'effacement passe par l'API de stockage (storage.remove), depuis le serveur ou
-- une fonction edge, AVANT la suppression du compte. La sequence est :
--
--   1. lister les objets sous <uid>/ et les supprimer par l'API ;
--   2. verifier que la liste est vide ;
--   3. seulement alors, supprimer l'utilisateur — les cascades font le reste.
--
-- Elle est ecrite ici plutot qu'ailleurs parce que c'est ici qu'on la cherchera.
-- Reste a couvrir, et ce n'est pas dans cette base : les PDF deja envoyes par
-- courriel, et le corpus si un export existe.


-- ================================================= qui peut appeler quoi ====

-- Une fonction est executable par PUBLIC par defaut. Aucune de celles-ci n'a de
-- raison de l'etre : elles servent aux contraintes et aux politiques, jamais a un
-- appelant.
revoke execute on function public.poids_cible_valides(jsonb) from public;
revoke execute on function public.objet_du_locataire(text) from public;
revoke execute on function public.marquer_modifie() from public;
