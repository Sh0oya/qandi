"""Le quota mensuel : la porte entre le plafond de l'abonnement et la generation.

Le cout de Qandi est lineaire en usage — chaque CV est un appel modele paye — et
un seul compte non plafonne annule la marge de quinze abonnes. Le compteur
existait depuis 002_extension.sql (`profil.generations_du_mois`,
`profil.mois_compte`) et rien ne le lisait ni ne l'incrementait : le plafond
etait un reglage sans effet. Ce module est le seul endroit qui le lit et le
fait compter.

CE QUI COMPTE. Un CV effectivement produit, c'est-a-dire juste apres
`_rattacher(...)` dans `generate()` : la candidature existe en base, le PDF est
dans le bucket. Ni la mise en file (un travail peut ne jamais partir : session
expiree), ni l'appel modele (jusqu'a trois par CV quand la validation refuse),
ni le depot de CV, ni la pre-evaluation — qui appellent le modele sans
produire de CV.

TROIS PORTES, UNE SEULE PHRASE. Le refus se leve dans les deux routes de mise en
file (402, le seul code que l'extension n'interprete ni comme « attends » ni
comme « cle refusee ») ET dans `generate()`, qui couvre la CLI et le worker.
Une seule exception, `PlafondAtteint`, dont `str()` EST la phrase montree :
deux formulations divergeraient, et la premiere ligne de `str(exc)` est ce que
l'accueil affiche pour un travail echoue.

LE NOMBRE AFFICHE EST LE PLAFOND, JAMAIS LE COMPTEUR. Si le plafond est abaisse
dans .env sous ce qui a deja ete redige, « 42 CV rediges » pour un plafond de 30
dirait a la personne que c'est elle qui a depasse.

`web/app.py` n'a pas de logique : il appelle `verifier` et traduit l'exception.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable

from cvgen.app import espace
from cvgen.app import profile

Logger = Callable[[str], None]

# Les libelles affiches : avec accents, parce qu'ils sont montres. Aucun
# formatage de mois en francais n'existait cote affichage, et strftime("%B")
# depend de la locale de la machine (« October » sur une console Windows en C).
MOIS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
        "septembre", "octobre", "novembre", "décembre")

SQL_ABSENTE = "quota non compte : applique supabase/005_quota.sql"


def _maintenant(maintenant: datetime | None) -> datetime:
    return maintenant or datetime.now(timezone.utc)


def mois_courant(maintenant: datetime | None = None) -> str:
    """Le mois compte, `YYYY-MM-01`, EN UTC : la meme convention que
    `compter_generation()` (`now() at time zone 'utc'`). Le depot compare deja
    ses dates en UTC (`bienvenue.py`) ; un mois local ici ferait diverger les
    deux compteurs autour de minuit le 1er."""
    return _maintenant(maintenant).strftime("%Y-%m-01")


def prochaine_remise(maintenant: datetime | None = None) -> str:
    """« 1er octobre », ou « 1er janvier 2027 » quand l'annee change.

    Calcule en UTC, comme le compteur. La personne, elle, vit a Paris : a 01:00
    le 1er chez elle, le serveur est encore au 30 a 23:00 UTC, et elle lit
    « repart a zero le 1er » alors que c'est deja le 1er. L'ecart maximal est de
    deux heures autour de minuit le 1er, et dans le sens qui lui est favorable :
    son compteur repart AVANT le moment annonce, jamais apres.
    """
    quand = _maintenant(maintenant)
    if quand.month == 12:
        return f"1er janvier {quand.year + 1}"
    return f"1er {MOIS[quand.month]}"          # l'indice 0 est janvier : month vaut le suivant


class PlafondAtteint(RuntimeError):
    """Le plafond du mois est atteint. `str()` est la phrase montree, partout."""

    def __init__(self, plafond: int, remise: str | None = None) -> None:
        self.plafond = int(plafond)
        self.remise = remise or prochaine_remise()
        super().__init__(
            f"{self.plafond} CV rédigés ce mois-ci : c’est le plafond de ton "
            f"abonnement. Le compteur repart à zéro le {self.remise}.")


def etat(plafond: int, ligne: dict | None = None) -> dict:
    """{faites, plafond, reste, atteint, remise} pour le locataire courant.

    Lu sur la ligne de profil (`profile.ligne()`, sous le RLS de la personne).
    Un `mois_compte` d'un autre mois vaut zero : la remise a zero est LUE ici et
    ECRITE par `compter_generation()`, et les deux comparent le meme mois UTC.
    Une colonne absente (002 non appliquee) vaut zero aussi : `profile.ligne()`
    relit sans elle, et l'absence de compteur ne doit pas refuser tout le monde.
    """
    if ligne is None:
        ligne = profile.ligne()
    faites = 0
    if str(ligne.get("mois_compte") or "")[:10] == mois_courant():
        faites = int(ligne.get("generations_du_mois") or 0)
    plafond = int(plafond)
    return {
        "faites": faites,
        "plafond": plafond,
        "reste": max(plafond - faites, 0),
        "atteint": faites >= plafond,
        "remise": prochaine_remise(),
    }


def verifier(plafond: int, ligne: dict | None = None) -> None:
    """Leve `PlafondAtteint` si le mois est plein. A appeler DANS le contexte.

    LE DEPASSEMENT ACCEPTE, ECRIT. La verification (ce select) et le compte
    (l'update de `compter_generation()`) sont deux transactions : deux
    generations en vol peuvent lire 29/30 toutes les deux, et le mois finit a
    31. La borne est d'UNE generation par worker simultane — un worker par
    instance, plus la CLI. Porter le plafond dans la fonction SQL (reservation
    avant le premier appel modele, remboursement en cas d'echec) fermerait la
    fenetre au prix de deux ecritures et d'un compteur qui monte pour des CV
    jamais produits ; a un worker par instance, ce n'est pas le bon echange.
    """
    if etat(plafond, ligne)["atteint"]:
        raise PlafondAtteint(plafond)


def _fonction_absente(exc: Exception) -> bool:
    """005 n'est pas appliquee : PostgREST rend PGRST202, « Could not find the
    function public.compter_generation ... in the schema cache ».

    PAR LE CODE, PAS PAR LE NOM DE LA FONCTION. Un « permission denied for
    function compter_generation » (le grant a authenticated manque, ou a ete
    revoque — les deux lignes de 005 qui peuvent sauter) nomme aussi la
    fonction : le reconnaitre au nom enverrait l'exploitant appliquer une
    migration deja appliquee au lieu de regarder le grant. La sous-chaine en
    second, comme `comptes._table_absente` : un APIError sans `code` existe.
    """
    return (getattr(exc, "code", "") == "PGRST202"
            or "Could not find the function" in str(exc))


def compter(log: Logger = print) -> int | None:
    """Compte UN CV produit pour le locataire courant. Rend le compteur, ou None.

    NE LEVE JAMAIS. Le CV existe deja — PDF ecrit, candidature en base — quand
    on arrive ici. Une fonction absente (005 non appliquee), un reseau qui
    tousse, un profil sans ligne : dans chaque cas, un compteur en retard vaut
    mieux qu'un CV perdu et une generation notee « echec » apres avoir paye.
    Chaque cas laisse une ligne de journal, parce que c'est un souci
    d'exploitation qui doit se lire quelque part.
    """
    # HORS DU try. L'absence de contexte n'est pas un souci d'exploitation,
    # c'est une erreur de programmation, et elle leve (`HorsLocataire`) : la
    # tolerance ci-dessous vaut pour la base, pas pour un appelant qui compte
    # sans savoir au nom de qui. Avalee, elle deviendrait une ligne de journal
    # qui masque un defaut d'isolement.
    base = espace.base()
    try:
        reponse = base.rpc("compter_generation", {}).execute()
    except Exception as exc:                                   # noqa: BLE001
        if _fonction_absente(exc):
            log(SQL_ABSENTE)
        else:
            # `APIError.message` est la phrase ; `str(exc)` est le dict entier.
            texte = str(getattr(exc, "message", "") or exc)
            premiere = texte.splitlines()[0] if texte else type(exc).__name__
            log(f"quota non compte : {premiere}")
        return None
    compteur = getattr(reponse, "data", None)
    if compteur is None:
        # L'UPDATE n'a touche aucune ligne : le profil manque, ou auth.uid()
        # est NULL (un client sans JWT). La generation a reussi ; on le note.
        log("quota non compte : aucune ligne de profil pour ce compte")
        return None
    return int(compteur)
