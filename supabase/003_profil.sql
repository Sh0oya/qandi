-- =============================================================================
--  Qandi — 003 : la premiere connexion, et le profil comme donnee de base
-- =============================================================================
--
--  A appliquer APRES 002_extension.sql. Idempotent : rejouable sans dommage.
--
--  DEUX CHANGEMENTS, ET LE SECOND DECOULE DU PREMIER.
--
--  1. Un compte neuf n'a rien. Pas de profil, pas de corpus, donc pas de CV
--     possible : la premiere generation echouait sur « profil introuvable ».
--     C'etait invisible tant qu'un seul compte existait, avec un profil pose a
--     la main des le depart. La table apprend donc ou en est quelqu'un dans son
--     accueil — pas pour l'empecher d'avancer, mais pour savoir ou le reprendre
--     quand il ferme l'onglet au milieu.
--
--  2. Le profil vivait dans un fichier. `profil.contenu`, `profil.corpus` et
--     `profil.cible` existaient depuis 001 et personne ne les lisait : le code
--     lisait toujours `profil/profile.json` et `profil/corpus.txt` sur le
--     disque. Ca marche sur une machine. Ca cesse de marcher au deuxieme
--     serveur, et ca ne se voit qu'a ce moment-la — c'est-a-dire trop tard.
--     Rien a ajouter ici pour ca : les colonnes sont deja les bonnes. Ce qui
--     change est du cote application (`cvgen/app/profile.py`).
-- =============================================================================

alter table public.profil
  add column if not exists etape_bienvenue text not null default 'identite',
  add column if not exists bienvenue_finie_le timestamptz,
  add column if not exists visite_faite_le    timestamptz;

comment on column public.profil.etape_bienvenue is
  'Ou en est la personne dans son premier parcours. Sert a la reprendre au bon endroit.';
comment on column public.profil.bienvenue_finie_le is
  'Quand le parcours a ete termine. NULL = jamais alle au bout.';
comment on column public.profil.visite_faite_le is
  'Quand la visite guidee du tableau de bord a ete vue. On ne la remontre pas.';

-- Les etapes sont une liste fermee. Un texte libre finirait par contenir une
-- valeur qu'aucun ecran ne sait afficher, et la personne serait bloquee sur une
-- page blanche sans que rien ne le signale.
do $$
begin
  if not exists (select 1 from pg_constraint where conname = 'etape_bienvenue_connue') then
    alter table public.profil
      add constraint etape_bienvenue_connue
      check (etape_bienvenue in ('identite', 'cv', 'relecture', 'discussion',
                                 'cible', 'fini'));
  end if;
end $$;


-- ====================================================== les questions ouvertes

-- LE GENRE « profil » EXISTAIT DEJA ET N'AVAIT NULLE PART OU VIVRE. La reprise
-- a type 27 questions comme telles ; aucun ecran ne les posait, aucune reponse
-- ne pouvait etre saisie, et rien ne les versait au profil. La discussion de
-- premiere connexion est ce chemin manquant.
--
-- `sujet` sert a regrouper : les 97 entrees d'origine sont 96 formulations
-- distinctes, donc indedoublonnables telles quelles. Un sujet stable
-- (« experience:concilium », « techno:python ») rend le regroupement possible
-- sans avoir a comparer des phrases.

create index if not exists question_profil_ouvertes
  on public.question (utilisateur, cree_le)
  where genre = 'profil' and reponse is null;

-- Une question versee ne se verse pas deux fois. L'index partiel rend la
-- recherche des reponses en attente de versement immediate, quelle que soit la
-- taille de l'historique.
create index if not exists question_a_verser
  on public.question (utilisateur, repondue_le)
  where reponse is not null and versee_le is null;
