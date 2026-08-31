-- =============================================================================
--  Qandi — 002 : la cle d'extension, distincte du jeton de session
-- =============================================================================
--
--  A appliquer APRES 001_socle.sql. Idempotent : rejouable sans dommage.
--
--  POURQUOI UNE CLE A PART. L'ancienne route /api/extension/cle rendait a du
--  JavaScript le contenu d'un cookie httponly — c'est-a-dire qu'elle defaisait
--  exactement ce que httponly protege. C'etait tenable tant qu'il y avait un
--  seul utilisateur et un seul secret affiche au demarrage du serveur. Avec des
--  comptes, ce secret devient la session : le rendre lisible par un script,
--  c'est offrir le compte entier a la premiere extension curieuse installee a
--  cote.
--
--  La cle d'extension est donc un troisieme objet, ni mot de passe ni session :
--
--    - elle ne sert qu'a une chose, mettre une capture en file ;
--    - elle se revoque seule, sans deconnecter les navigateurs ;
--    - elle ne se relit jamais. On la montre une fois, a la creation. Si elle
--      se perd, on en refait une — c'est moins cher que de la stocker en clair.
--
--  ON NE GARDE QUE L'EMPREINTE. Une cle en clair dans une table, c'est un mot
--  de passe en clair avec un autre nom : une lecture de la base (sauvegarde
--  egaree, cle de service qui fuit) donnerait acces aux comptes. On stocke le
--  SHA-256 ; on compare des empreintes. Le sel serait inutile ici — la cle fait
--  32 octets aleatoires, elle n'est pas devinable par dictionnaire.
-- =============================================================================

alter table public.profil
  add column if not exists cle_extension_empreinte text,
  add column if not exists cle_extension_le        timestamptz,
  add column if not exists cle_extension_vue_le    timestamptz;

comment on column public.profil.cle_extension_empreinte is
  'SHA-256 hexadecimal de la cle d''extension. Jamais la cle elle-meme.';
comment on column public.profil.cle_extension_le is
  'Quand la cle a ete emise. Une cle ancienne se remplace.';
comment on column public.profil.cle_extension_vue_le is
  'Derniere capture recue avec cette cle. Une cle jamais vue se revoque sans risque.';

-- L'empreinte fait 64 caracteres hexadecimaux, ou rien. Une colonne texte libre
-- accepterait « admin » sans broncher.
do $$
begin
  if not exists (select 1 from pg_constraint where conname = 'cle_extension_bien_formee') then
    alter table public.profil
      add constraint cle_extension_bien_formee
      check (cle_extension_empreinte is null
             or cle_extension_empreinte ~ '^[0-9a-f]{64}$');
  end if;
end $$;

-- UNIQUE, et pas seulement indexe. Deux comptes qui partagent une empreinte,
-- c'est une collision de SHA-256 (impossible) ou une erreur d'ecriture (tres
-- possible) — et dans le second cas la resolution rendrait le mauvais
-- proprietaire. Mieux vaut que l'ecriture echoue.
create unique index if not exists profil_cle_extension
  on public.profil (cle_extension_empreinte)
  where cle_extension_empreinte is not null;


-- ============================================================ le quota ======
--
-- Le cout de Qandi est strictement lineaire en usage : chaque generation est un
-- appel modele paye. Un seul utilisateur non plafonne annule la marge de quinze
-- abonnes. Le compteur vit ici plutot qu'en memoire pour la meme raison que le
-- reste : un redemarrage ne doit pas remettre les compteurs a zero.
--
-- Il n'est pas encore lu par l'application — la colonne existe pour que la
-- limite ait un endroit ou se poser quand elle arrivera, et pour que la mesure
-- commence maintenant plutot qu'au moment ou elle manquera.

alter table public.profil
  add column if not exists generations_du_mois int not null default 0,
  add column if not exists mois_compte         date;

comment on column public.profil.generations_du_mois is
  'Generations facturables du mois en cours. Remis a zero quand mois_compte change.';


-- ==================================================== ce que 001 promettait ==
--
-- Le profil se cree a la premiere requete authentifiee, avec le JWT de la
-- personne. C'est ecrit dans 001_socle.sql et c'est l'application qui le fait,
-- dans `cvgen/app/comptes.py` :
--
--   insert into profil (utilisateur) values (auth.uid())
--   on conflict (utilisateur) do nothing;
--
-- Rien a ajouter ici : le rappeler suffit, parce que c'est ici qu'on relira le
-- schema en se demandant pourquoi la table peut etre vide.
