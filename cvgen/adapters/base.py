"""L'acces a Supabase : un client PAR REQUETE, porte par le JWT de la personne.

C'est la seule facon de faire compter le RLS. Un serveur qui se connecte avec la
cle de service et filtre ensuite `where utilisateur = ...` en Python n'a pas de
RLS : il a une convention, et une convention s'oublie. Cinq endroits de cette
application l'avaient deja oubliee.

    cle anonyme + JWT de la personne  ->  auth.uid() est renseigne, les vingt
                                          politiques s'appliquent, un oubli de
                                          filtre ne rend rien
    cle de service                    ->  BYPASSRLS. Elle voit tout, et
                                          « FORCE ROW LEVEL SECURITY » ne
                                          l'arrete pas

La deuxieme n'est pas une version confortable de la premiere : c'est un autre
outil. Elle sert a quatre choses, ecrites en toutes lettres dans `service()`,
et a rien d'autre.

POURQUOI UN CLIENT PAR SESSION ET NON PAR REQUETE. Construire un `Client`
construit aussi ses clients HTTP, donc son pool de connexions ; en faire un par
requete et l'abandonner fuit des sockets. Le client vit donc aussi longtemps que
la session qui le porte, et il est reconstruit quand le jeton tourne — une fois
par heure, pas une fois par clic. `fermer()` existe pour que la deconnexion
rende ce qu'elle a pris.
"""
from __future__ import annotations

from supabase import Client, create_client
from supabase.lib.client_options import SyncClientOptions

from cvgen.settings import Config


class BaseIndisponible(RuntimeError):
    """Supabase n'est pas configure, ou ne repond pas.

    Deliberement une exception, et non un repli silencieux vers le disque local.
    Un repli qui marche est un repli qu'on ne voit pas, et un jour on met en
    ligne une application qui ecrit dans un fichier que personne ne sauvegarde.
    """


def _exige(config: Config) -> None:
    if not config.supabase_prete:
        raise BaseIndisponible(
            "SUPABASE_URL et SUPABASE_ANON_KEY manquent dans .env — "
            "Qandi ne sait plus ou vivent les donnees.")


def _options(entetes: dict[str, str] | None = None) -> SyncClientOptions:
    """Sans persistance ni rafraichissement automatique.

    Les deux existent pour un navigateur, ou il n'y a qu'un utilisateur. Ici un
    meme processus sert plusieurs personnes : un client qui memorise « la »
    session en ecrirait une par-dessus l'autre. C'est nous qui tenons les
    sessions, une par locataire, dans `app/comptes.py`.
    """
    return SyncClientOptions(
        headers=entetes or {},
        auto_refresh_token=False,
        persist_session=False,
    )


def anonyme(config: Config) -> Client:
    """Le client sans personne derriere : il ne sert qu'a s'inscrire et a entrer.

    Il ne lit aucune donnee. Les politiques le refusent partout — ce qui a ete
    verifie plutot que suppose (`supabase/verifier_isolation.py`).
    """
    _exige(config)
    return create_client(config.supabase_url, config.supabase_cle, _options())


def du_locataire(config: Config, jeton: str) -> Client:
    """Le client d'une personne : cle anonyme, et SON jeton dans l'en-tete.

    `_get_auth_headers` de supabase-py respecte une Authorization deja posee
    dans les options et ne remet pas la cle anonyme par-dessus — verifie contre
    le source de la 2.31, parce que l'inverse aurait rendu ce module inutile
    sans rien casser de visible : tout aurait marche, avec les droits de la cle
    anonyme, et le RLS aurait tout refuse au premier acces.
    """
    _exige(config)
    if not jeton:
        raise BaseIndisponible("client demande sans jeton")
    return create_client(
        config.supabase_url, config.supabase_cle,
        _options({"Authorization": f"Bearer {jeton}"}),
    )


def service(config: Config) -> Client:
    """BYPASSRLS. Quatre usages, et aucun autre.

    1. resoudre une cle d'extension vers son proprietaire — l'extension n'a pas
       de JWT, il faut bien savoir a qui elle appartient avant d'en fabriquer un ;
    2. la reprise des donnees (`supabase/reprise_profil.py --service`) ;
    3. la suppression de compte : `auth.admin.delete_user`, et rien d'autre.
       Le stockage est vide AVANT, sous le RLS de la personne, avec son
       propre client — la cle de service verrait tout, et un prefixe faux
       rendrait la liste des autres au lieu d'une liste vide ;
    4. lire et ecrire la table des sessions (`004_sessions.sql`), parce qu'on
       cherche justement le JWT a partir d'un cookie qui n'en porte pas — il
       n'y a pas d'auth.uid() au moment ou on le cherche.

    Les appelants reels : `cvgen/app/comptes.py` (usages 1, 3 et 4 — le 4 par
    `MagasinBase`, qui recoit ce constructeur en fabrique) et
    `supabase/reprise_profil.py` (usage 2).

    Tout le reste passe par `du_locataire`. Si une cinquieme raison apparait,
    elle s'ecrit ici avant d'etre codee ailleurs : c'est la liste qui tient la
    garantie, pas la bonne volonte de celui qui appelle.
    """
    _exige(config)
    if not config.supabase_cle_service:
        raise BaseIndisponible("SUPABASE_SERVICE_KEY manque dans .env")
    return create_client(config.supabase_url, config.supabase_cle_service, _options())


def fermer(client: Client | None) -> None:
    """Rend les sockets. Ne leve jamais : on ferme, on ne negocie pas."""
    if client is None:
        return
    for morceau in ("postgrest", "_storage", "auth"):
        objet = getattr(client, morceau, None)
        fin = getattr(objet, "close", None) or getattr(objet, "aclose", None)
        if callable(fin):
            try:
                fin()
            except Exception:      # noqa: BLE001 — une fermeture ratee n'est pas un incident
                pass
