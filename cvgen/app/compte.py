"""La suppression de compte, complete : la base, le stockage, la file, le disque.

CE QUE 001_socle.sql PRESCRIT, ET POURQUOI IL NE LE FAIT PAS LUI-MEME. Les
cascades effacent les tables. Le stockage, non : supprimer une ligne de
`storage.objects` retire la METADONNEE, pas le fichier — l'octet reste chez le
fournisseur, et le compte est declare efface alors qu'il ne l'est pas. Le
schema ecrit donc la sequence sans la coder : lister les objets sous `<uid>/`
et les supprimer par l'API, verifier que la liste est vide, et seulement alors
supprimer l'utilisateur. C'est cette sequence-ci, avec ce que le schema ne
peut pas voir : la file du worker, et `donnees/<uid>/` sur le disque.

L'ORDRE N'EST PAS ARBITRAIRE. Chaque etape est placee la ou son echec coute le
moins :

    0. la file        un travail en cours pour ce compte a deja son client (le
                      JWT vaut une heure) et son contexte : il ecrirait un CV
                      complet dans `donnees/<uid>/` APRES le rmtree, et une
                      entree d'historique apres la purge. On refuse tant qu'il
                      tourne ou attend — la personne recommence dans une minute.
                      ET LA PIERRE TOMBALE SE POSE ICI, DU MEME GESTE : un
                      controle seul laissait les etapes 1 et 2 (des secondes de
                      reseau) ouvertes a un travail injecte par la cle
                      d'extension, qui demarrait avant l'etape 3. Si une etape
                      echoue avant le `delete_user`, `gracier` la retire ;
    1. le mot de passe   retape, verifie aupres de Supabase, jamais compare ici.
                      Le courriel vient de la SESSION, pas du corps ;
    2. le bucket      vide SOUS LE RLS DE LA PERSONNE, avec son client. La cle
                      de service verrait tout et un prefixe faux rendrait la
                      liste des autres ; sous RLS, un prefixe faux rend une liste
                      vide, et c'est la defense — pas le controle de nom. Si le
                      bucket ne se vide pas, on s'arrete ICI : rien d'autre n'a
                      ete touche, la personne relance, c'est idempotent ;
    3. la file        la purge : l'attente, l'historique et la veille de ce
                      compte partent. La pierre tombale est deja posee (0) ;
                      un travail deja dans la Queue ressortira, et ne doit ni
                      s'executer ni laisser une trace ;
    4. le compte      `auth.admin.delete_user`, le seul geste sous la cle de
                      service. Les cascades effacent les six tables, sessions
                      comprises. Un echec ici laisse la personne CONNECTEE, avec
                      ses documents deja retires : elle reessaie ;
    5. les sessions   les lignes sont deja parties par cascade ; on purge le
                      cache local et on ferme les clients, sur cette instance ;
    6. le disque      HORS de tout contexte de locataire, avec un uid explicite
                      et valide. `espace.racine('')` et `racine(None)` retombent
                      sur le locataire du contexte — s'il y en a un, c'est le
                      sien, et sinon ca leve — et `dedans()` recree
                      l'arborescence a l'entree : un rmtree dans le `with`
                      serait defait par la requete suivante.

    Le cookie est l'affaire de la route : c'est elle qui l'a pose.

LE CONTROLE PORTE SUR LE SEGMENT, PAS SUR LE PREFIXE. `storage.list('<uid>/')`
rend des noms RELATIFS au prefixe (« abc.pdf », jamais « <uid>/abc.pdf ») :
un controle « commence par <uid>/ » refuserait tout, et un controle sur la cle
reconstruite ne refuserait jamais rien. Ce qu'on refuse, c'est un segment qui
n'est pas un nom de fichier a plat sous `<uid>/` — un `/`, un `..`, un vide, ou
une entree sans `id` (un dossier : Qandi n'en ecrit pas, `tracking.televerser`
range tout a plat).

JAMAIS D'OFFSET CROISSANT PENDANT QU'ON SUPPRIME. La liste retrecit a chaque
`remove` : un offset qui avance saute la moitie des objets restants a chaque
passe. On relit toujours la PREMIERE page, jusqu'a ce qu'elle soit vide, avec
un plafond de tours pour qu'un `remove` qui echouerait en silence ne boucle
pas sans fin.
"""
from __future__ import annotations

import shutil
import sys

from cvgen.app import espace
from cvgen.app.tracking import BUCKET

# Une page a la fois, et toujours la premiere. 100 est la taille par defaut
# de l'API ; 50 tours couvrent 5 000 objets, cent fois ce qu'un compte porte.
PAGE = 100
TOURS_MAX = 50


class Occupe(RuntimeError):
    """Un travail de cette personne tourne ou attend : on ne supprime pas
    sous les pieds du worker. `str()` est la phrase montree."""

    def __init__(self) -> None:
        super().__init__("un CV est en cours de rédaction, attends la fin puis recommence")


class MotDePasseFaux(RuntimeError):
    def __init__(self) -> None:
        super().__init__("mot de passe incorrect")


class StockageNonVide(RuntimeError):
    """Le bucket n'a pas pu etre vide, ou a rendu une entree qu'on n'attend
    pas. On s'arrete avant d'avoir touche quoi que ce soit d'autre."""

    def __init__(self) -> None:
        super().__init__("le stockage n’a pas pu être vidé")


class SuppressionEchouee(RuntimeError):
    """`delete_user` a echoue. Les documents sont partis, le compte existe
    encore, la personne est toujours connectee."""

    def __init__(self) -> None:
        super().__init__("la suppression a échoué : tes documents ont été retirés, "
                         "le compte existe encore. Réessaie.")


def supprimer(session, comptes, file, motdepasse: str, config=None) -> dict:
    """La sequence, dans l'ordre du module. Rend `{"supprime": True, "disque": bool}`.

    `uid` vient de la session et de nulle part ailleurs : un corps de requete
    qui porterait un identifiant serait un moyen de supprimer quelqu'un d'autre.
    `config` n'est lu par aucune etape aujourd'hui ; la route le passe pour que
    la signature ne bouge pas le jour ou une etape en aura besoin.
    """
    uid = espace.valide(session.utilisateur)
    # HORS DE TOUT CONTEXTE, ET CE N'EST PAS UNE CONVENTION : un `with
    # dedans(session)` autour de cet appel a recree l'arborescence a son entree
    # et rend `racine()` sans argument valide — le chemin qu'on efface. Une
    # convention s'oublie ; une garde, non.
    if espace.pose():
        raise RuntimeError("la suppression s'execute hors de tout contexte de locataire")

    # 0. Rien ne doit tourner ni attendre pour ce compte, et plus rien ne doit
    #    pouvoir commencer : le controle et la pierre tombale, d'un seul geste.
    if not file.condamner(uid):
        raise Occupe()

    try:
        # 1. Le mot de passe, retape. Rien n'est touche avant.
        if not comptes.mot_de_passe_ok(session, motdepasse):
            raise MotDePasseFaux()

        # 2. Le bucket, sous le RLS de la personne.
        vider_le_stockage(comptes.client(session), uid)

        # 3. La purge de la file.
        file.oublier(uid)

        # 4. Le compte, sous la cle de service. Les cascades font le reste.
        try:
            comptes.effacer_compte(uid)
        except Exception as exc:  # noqa: BLE001 — quelle que soit la cause, la phrase est la meme
            raise SuppressionEchouee() from exc
    except Exception:  # noqa: BLE001 — le compte existe encore : il retravaille
        # Tant que `delete_user` n'a pas abouti, la personne est la et reste
        # connectee : la pierre tombale ne doit pas lui interdire sa file.
        file.gracier(uid)
        raise

    # 5. Les sessions de cette instance : cache et clients.
    comptes.fermer_tout(uid)

    # 6. Le disque, hors contexte.
    return {"supprime": True, "disque": effacer_le_disque(uid)}


def vider_le_stockage(client, uid: str) -> None:
    """Vide `documents/<uid>/` avec le client de la personne, et le prouve.

    Toujours la premiere page (voir l'en-tete du module), un controle de
    SEGMENT sur chaque entree, et une relecture finale qui doit rendre vide —
    sinon `StockageNonVide`, et on s'arrete la.
    """
    uid = espace.valide(uid)
    seau = client.storage.from_(BUCKET)
    prefixe = f"{uid}/"
    for _tour in range(TOURS_MAX):
        page = seau.list(prefixe, {"limit": PAGE, "offset": 0})
        if not page:
            break
        cles = []
        for entree in page:
            nom = entree.get("name") or ""
            if not nom or nom == "." or "/" in nom or ".." in nom or entree.get("id") is None:
                raise StockageNonVide()
            cles.append(f"{uid}/{nom}")
        seau.remove(cles)
    if seau.list(prefixe, {"limit": 1}):
        raise StockageNonVide()


def effacer_le_disque(uid: str) -> bool:
    """`donnees/<uid>/`, avec un uid explicite et valide. Rend True si le
    repertoire n'existe plus — la seule verification honnete sous Windows, ou
    un fichier encore ouvert fait echouer `rmtree` sans lever."""
    uid = espace.valide(uid)
    racine = espace.racine(uid)
    shutil.rmtree(racine, ignore_errors=True)
    disque = not racine.exists()
    if not disque:
        sys.stderr.write(f"  residu disque : donnees/{uid}\n")
    return disque
