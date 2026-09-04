-- =============================================================================
--  Qandi — 005 : le quota s'applique
-- =============================================================================
--
--  A appliquer APRES 004_sessions.sql. Idempotent : rejouable sans dommage.
--
--  CE QUE 002 AVAIT LAISSE. Les deux colonnes existent depuis 002_extension.sql
--  — `profil.generations_du_mois` et `profil.mois_compte` — et le commentaire
--  disait lui-meme qu'elles n'etaient « pas encore lues par l'application ».
--  Rien ne les incrementait : ni Python, ni trigger. Le plafond etait un
--  reglage sans effet. Cette migration ajoute la seule chose qui manquait :
--  UN COMPTEUR QUI S'INCREMENTE EN UNE TRANSACTION.
--
--  POURQUOI UNE FONCTION ET PAS UN LIRE-PUIS-ECRIRE. `update ... set n = n + 1`
--  est atomique sous Postgres : deux workers qui comptent au meme instant
--  s'enchainent sur la ligne verrouillee, et le compteur vaut bien +2. Un
--  `select` suivi d'un `update` depuis Python, lui, perdrait un des deux — et
--  la fausse base des tests ne saurait jamais montrer cette course. La remise a
--  zero au changement de mois vit au meme endroit, pour la meme raison : c'est
--  UNE ecriture, pas deux.
--
--  POURQUOI `security invoker`. La fonction tourne sous le role de l'appelant,
--  donc sous le JWT de la personne : `auth.uid()` est renseigne, et la politique
--  `profil_modification` de 001 (`auth.uid() = utilisateur`) s'applique a
--  l'UPDATE comme a n'importe quel autre. `where utilisateur = auth.uid()` est
--  donc une ceinture par-dessus les bretelles du RLS, pas la seule garde. En
--  `security definer`, la fonction porterait les droits de son proprietaire —
--  BYPASSRLS — et un `auth.uid()` NULL pourrait toucher n'importe quelle ligne.
--
--  POURQUOI `anon` EST NOMME. Sur un projet Supabase, les privileges par defaut
--  du schema `public` accordent EXECUTE sur toute nouvelle fonction a anon,
--  authenticated et service_role, independamment de PUBLIC. `revoke ... from
--  public` seul laisserait donc anon appeler la fonction : sans JWT, auth.uid()
--  est NULL, l'UPDATE ne touche rien, c'est inoffensif — mais l'intention
--  ecrite (« seul authenticated ») serait fausse. On le nomme.
--
--  LE MOIS EST EN UTC, ET IL EST ECRIT. `now()` est en UTC sur ce projet (la
--  valeur par defaut de Supabase ; `show timezone` le confirme en une ligne
--  dans l'editeur SQL), mais rien dans 001-004 ne le fige : un `alter database set timezone` un jour ferait
--  diverger le mois SQL du mois Python (`quota.mois_courant()`, en UTC) autour
--  de minuit le 1er. `at time zone 'utc'` rend la fonction independante du
--  fuseau de la session : le mois compte est le meme des deux cotes, quoi qu'il
--  arrive au reglage.
--
--  CE QUE LA FONCTION NE FAIT PAS. Elle ne verifie pas le plafond : la
--  verification (un select dans `quota.verifier`) et le compte (cet update) sont
--  deux transactions, et deux generations en vol peuvent passer toutes deux a
--  29/30. Le depassement accepte est d'une generation par worker simultane —
--  un worker par instance, plus la CLI. C'est ecrit dans `cvgen/app/quota.py`.
-- =============================================================================

create or replace function public.compter_generation() returns int
language sql
security invoker
as $$
  with mois as (
    select date_trunc('month', now() at time zone 'utc')::date as m
  )
  update public.profil
     set generations_du_mois = case when mois_compte = (select m from mois)
                                    then generations_du_mois + 1
                                    else 1 end,
         mois_compte = (select m from mois)
   where utilisateur = auth.uid()
  returning generations_du_mois;
$$;

comment on function public.compter_generation() is
  'Compte un CV produit pour la personne du JWT : +1 dans le mois courant (UTC), '
  'ou 1 si le mois a change. Rend le compteur, ou rien si la ligne de profil manque.';

-- anon recoit EXECUTE par les privileges par defaut du schema ; on le nomme.
revoke execute on function public.compter_generation() from public, anon;
grant execute on function public.compter_generation() to authenticated;
