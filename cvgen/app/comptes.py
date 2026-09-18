"""Les comptes et les sessions. Ce qui remplace le jeton unique global.

`jeton_ok` comparait la requete a UN secret, le meme pour tout le monde, affiche
au demarrage du serveur. Ce n'etait pas une authentification faible : ce n'etait
pas une authentification. Il n'y avait personne derriere, donc rien a isoler.

Ici, trois objets qu'il ne faut pas confondre :

    le mot de passe   ne quitte jamais le navigateur que pour aller a Supabase.
                      Nous ne le stockons pas, ne le journalisons pas, et ne le
                      voyons qu'en transit.
    la session        un identifiant opaque de 32 octets, dans un cookie
                      httponly. Le navigateur ne porte JAMAIS le JWT.
    la cle d'extension  un troisieme secret, revocable seul, qui ne sert qu'a
                      mettre une capture en file.

POURQUOI LE JWT NE VA PAS DANS LE NAVIGATEUR. C'est la pratique courante et elle
a une bonne raison — pas de session cote serveur, donc rien a repartir entre
plusieurs machines. Elle a aussi un cout : un JWT lisible par du JavaScript est
un JWT volable par une injection, et il reste valable une heure meme apres la
deconnexion, parce qu'un JWT ne se revoque pas. Un identifiant opaque, lui,
meurt quand on retire sa ligne.

LE DICTIONNAIRE EST DEVENU UNE TABLE, ET RIEN D'AUTRE N'A BOUGE. La premiere
version gardait les sessions dans un `dict` du processus, en disant que le jour
ou il y aurait deux processus, ce dictionnaire deviendrait une table. C'est
fait : `public.session` (004_sessions.sql), lue et ecrite par la cle de service
parce qu'on cherche justement le JWT a partir d'un cookie qui n'en porte pas. La
ligne est indexee par l'EMPREINTE de l'identifiant, jamais par l'identifiant.
Le dictionnaire reste, comme CACHE des objets `Session` — il porte le client
Supabase, qui ne se serialise pas — mais LA VERITE EST LE MAGASIN : la ligne
est relue a chaque requete, pour qu'une revocation faite sur une instance soit
vue par l'autre a la requete suivante. Sans cle de service, ou sans la
migration, on retombe sur le dictionnaire seul, en le disant.

CE QUE LA SESSION TIENT VRAIMENT. Pas le droit d'acces : le droit vit dans le
JWT, et le JWT est verifie par Supabase, pas par nous. La session tient de quoi
en obtenir un valide — et l'identite qu'elle porte vient de la reponse
d'authentification elle-meme, jamais d'un jeton decode sur parole.
"""
from __future__ import annotations

import hashlib
import re
import secrets
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Protocol

from supabase import Client
from supabase_auth.errors import AuthApiError, AuthError

from cvgen.adapters import base
from cvgen.app import espace
from cvgen.settings import Config

# Le jeton d'acces Supabase vit une heure. On le renouvelle avant la fin plutot
# qu'apres l'echec : une generation qui dure six minutes ne doit pas mourir a la
# cinquieme parce que le jeton a expire pendant qu'elle travaillait.
MARGE_AVANT_EXPIRATION = 10 * 60

# Une session inactive tombe. La duree est courte parce que le cookie survit a
# la fermeture de l'onglet : c'est elle, et non le navigateur, qui decide.
DUREE_SESSION = 30 * 24 * 3600

# `vue_le` n'est reecrit que s'il a plus de cinq minutes : une ecriture par
# requete doublerait le trafic vers la base pour une precision dont personne
# n'a besoin — l'inactivite se compte en jours.
INTERVALLE_VUE = 5 * 60

# Une reservation de renouvellement plus vieille que ca est abandonnee :
# l'instance qui l'a posee est morte pendant l'appel. Un appel a Supabase
# prend une seconde ; soixante laissent de la marge sans bloquer personne.
RESERVATION_MAXIMALE = 60

# Combien de temps un appelant qui a perdu la reservation attend que le
# gagnant ecrive, et a quel rythme il relit.
ATTENTE_RENOUVELLEMENT = 5.0
PAS_DE_RELECTURE = 0.25

# Les lignes mortes (cookie disparu, navigateur reinitialise) se purgent au
# passage, au plus une fois par heure. Pas de thread : ce serait un processus
# de plus a surveiller pour une poignee de lignes par mois.
INTERVALLE_PURGE = 3600

MOT_DE_PASSE_MINIMUM = 10

EMPREINTE_HEX = re.compile(r"^[0-9a-f]{64}$")

# Les trois genres de lien qu'un courriel de Supabase Auth peut porter, et que
# la route /confirme accepte. Tout autre `type` est un lien qu'on ne connait
# pas — jamais transmis tel quel a `verify_otp`.
GENRES_DE_LIEN = ("signup", "recovery", "email_change")

# LES PHRASES MONTREES. Ce sont des textes pour la personne, pas du code : elles
# portent leurs accents, leur majuscule et leur point, comme le reste de la
# porte. Elles sont nommees pour que le double de test dise exactement la meme
# chose que le vrai code — deux formulations, c'est une qui derive.
REFUS_ENTREE = "Adresse ou mot de passe incorrect."
ADRESSE_INVALIDE = "Il manque une adresse courriel valide."
MOT_DE_PASSE_COURT = f"Choisis un mot de passe d’au moins {MOT_DE_PASSE_MINIMUM} caractères."
TROP_DE_TENTATIVES = "Trop de tentatives, réessaie dans quelques minutes."
NON_CONFIRMEE = ("Ton adresse n’est pas encore confirmée : ouvre le courriel reçu, "
                 "ou demande-le à nouveau.")
CONNEXION_ECHOUEE = "La connexion a échoué."
LIEN_PERIME = ("Ce lien a déjà servi ou a expiré. Si ton adresse est confirmée, entre "
               "avec ton mot de passe ; sinon, demande un nouveau courriel.")
LIEN_SANS_SESSION = ("Ce lien est pris en compte. S’il reste un courriel à ouvrir sur "
                     "l’autre adresse, ouvre-le aussi, puis entre.")
MEME_MOT_DE_PASSE = "Le nouveau mot de passe est le même que l’ancien."
MEME_ADRESSE = "C’est déjà l’adresse de ton compte."


class CompteRefuse(RuntimeError):
    """Porte une phrase destinee a l'utilisateur, en francais, deja lisible."""


class MotDePasseFaux(CompteRefuse):
    """Le mot de passe retape n'est pas celui du compte. Un refus a part : la
    route le rend en 403, pas en 400, comme la suppression de compte."""

    def __init__(self) -> None:
        super().__init__("Ce n’est pas ton mot de passe actuel.")


@dataclass(frozen=True)
class EnAttenteDeConfirmation:
    """L'inscription a abouti sans ouvrir de session : un courriel doit etre
    ouvert avant d'entrer. UN RESULTAT, PAS UNE EXCEPTION : c'est un succes, et
    le rendre comme un refus (bloc terre, statut 400) faisait croire que
    l'inscription avait echoue.

    C'est AUSSI ce que rend `inscrire` quand l'adresse a deja un compte. La
    porte d'entree refuse de dire si une adresse a un compte ; la porte de
    creation ne peut pas le dire non plus, sinon c'est la meme information par
    une autre fenetre. La phrase montree vaut pour les deux cas : « si cette
    adresse n'a pas encore de compte, un courriel vient de partir ».
    """

    courriel: str


@dataclass
class Session:
    """Une personne connectee, et de quoi parler a la base en son nom.

    `id` est l'identifiant du cookie ; `empreinte` son SHA-256, la seule chose
    ecrite en base. Un objet reconstruit depuis une ligne (une capture
    d'extension sur une instance qui n'a jamais vu le cookie) porte un `id`
    vide et une empreinte : c'est l'empreinte qui indexe le cache.
    """

    id: str
    utilisateur: str
    courriel: str
    jeton: str
    rafraichir: str
    expire_a: float
    vue_le: float
    empreinte: str = ""
    _client: Client | None = field(default=None, repr=False)
    # LE COOKIE DOIT ETRE RE-POSE. `reprendre` vient de reecrire `vue_le` : la
    # ligne vit trente jours de plus, mais le cookie, lui, garde le `max_age`
    # de sa pose — quelqu'un qui vient tous les jours etait deconnecte au
    # trente-et-unieme, par le navigateur, sans raison visible. Le drapeau est
    # leve ici, lu par `web/app.py`, et baisse une fois le cookie re-pose.
    repose: bool = field(default=False, repr=False)

    def __post_init__(self) -> None:
        if not self.empreinte and self.id:
            self.empreinte = _empreinte(self.id)

    def __repr__(self) -> str:                     # pragma: no cover — confort de debug
        # Ni le jeton ni l'identifiant de session dans une trace : une trace
        # finit dans un journal, et un journal se lit.
        return f"Session({self.courriel} · {self.utilisateur[:8]}…)"


def _empreinte(cle: str) -> str:
    return hashlib.sha256(cle.encode("utf-8")).hexdigest()


def _message(exc: Exception) -> str:
    """Traduit une erreur Supabase en une phrase qui dit quoi faire.

    Les messages d'origine sont en anglais et parlent au developpeur
    (« Invalid login credentials »). Ils sont traduits ici plutot qu'a
    l'affichage : c'est la seule couche qui sache de quelle operation ils
    viennent.

    LE MEME REFUS POUR UN COURRIEL INCONNU ET UN MOT DE PASSE FAUX. Distinguer
    les deux dit a un inconnu si une adresse a un compte chez nous — sur un
    outil de recherche d'emploi, c'est une information qu'on ne donne pas.
    « Already registered » n'a pas de phrase ici pour la meme raison : les
    appelants qui peuvent le recevoir (`inscrire`, `changer_courriel`) le
    reconnaissent avec `_deja_inscrit` et repondent comme au succes.
    """
    brut = str(getattr(exc, "message", "") or exc).lower()
    if "invalid login" in brut or "invalid credentials" in brut:
        return REFUS_ENTREE
    if "password" in brut and ("short" in brut or "weak" in brut or "least" in brut):
        return MOT_DE_PASSE_COURT
    if "email" in brut and "invalid" in brut:
        return "Cette adresse ne ressemble pas à une adresse courriel."
    if "rate limit" in brut or "too many" in brut:
        return TROP_DE_TENTATIVES
    if "confirm" in brut:
        # « Email not confirmed » a l'entree : la personne a cree son compte
        # et n'a pas ouvert le courriel. Ce n'est pas un message
        # d'inscription, c'est la marche a suivre.
        return NON_CONFIRMEE
    return CONNEXION_ECHOUEE


def _deja_inscrit(exc: Exception) -> bool:
    """Supabase dit qu'un compte existe avec cette adresse — ce qu'on ne
    repete pas a la personne."""
    brut = str(getattr(exc, "message", "") or exc).lower()
    return ("already registered" in brut or "already been registered" in brut
            or "already exists" in brut or getattr(exc, "code", "") == "email_exists")


def _table_absente(exc: Exception) -> bool:
    """La migration 004 n'est pas appliquee.

    POSTGREST NE DIT PAS « relation does not exist ». Pour une table absente de
    son cache de schema il rend PGRST205, « Could not find the table
    'public.session' in the schema cache ». Reconnaitre la phrase de Postgres
    aurait laisse passer l'erreur, et tout aurait casse avant la migration —
    l'inverse de ce que le repli promet.

    ET SEULEMENT LA TABLE. Une colonne absente (PGRST204, « Could not find the
    'renouvele_depuis' column of 'session' in the schema cache ») parle aussi
    de « schema cache » et de « session » : une 004 appliquee a moitie, ou un
    cache PostgREST en retard, basculerait toutes les sessions en memoire en
    disant « applique 004 » alors que la table existe. Le repli marcherait, le
    diagnostic serait faux. D'ou la sous-chaine qui nomme « the table ».
    """
    return (getattr(exc, "code", "") == "PGRST205"
            or "Could not find the table" in str(exc))


# ---------------------------------------------------------------- le magasin


class Magasin(Protocol):
    """Ou vivent les lignes de session. Une ligne est un dict a plat :

        empreinte, utilisateur, courriel, jeton, rafraichir,
        expire_a (epoch float), vue_le (epoch float), renouvele_depuis (float | None)

    Les horodatages sont des floats epoch de ce cote-ci ; la conversion vers
    timestamptz se fait au bord du magasin en base, et nulle part ailleurs.
    """

    def lire(self, empreinte: str) -> dict | None: ...
    def ecrire(self, ligne: dict) -> None: ...
    def toucher(self, empreinte: str, vue_le: float) -> None: ...
    def reserver_renouvellement(self, empreinte: str) -> dict | None: ...
    def renouveler(self, empreinte: str, ancien_rafraichir: str, jeton: str,
                   rafraichir: str, expire_a: float) -> bool: ...
    def liberer_reservation(self, empreinte: str, ancien_rafraichir: str) -> None: ...
    def fermer(self, empreinte: str) -> None: ...
    def fermer_tout(self, utilisateur: str) -> None: ...
    def fermer_autres(self, utilisateur: str, sauf: str) -> None: ...
    def changer_courriel(self, utilisateur: str, courriel: str) -> None: ...
    def derniere_de(self, utilisateur: str) -> dict | None: ...
    def purger(self, avant: float) -> None: ...


class MagasinMemoire:
    """Le dictionnaire d'avant, avec les memes semantiques que la table.

    Le repli quand la cle de service manque ou que 004 n'est pas appliquee. Il
    tient les memes promesses — compare-and-set compris — pour que le code de
    `Comptes` n'ait pas deux chemins.
    """

    def __init__(self) -> None:
        self._lignes: dict[str, dict] = {}
        self._verrou = threading.RLock()

    def lire(self, empreinte: str) -> dict | None:
        with self._verrou:
            ligne = self._lignes.get(empreinte)
            return dict(ligne) if ligne else None

    def ecrire(self, ligne: dict) -> None:
        with self._verrou:
            self._lignes[ligne["empreinte"]] = dict(ligne, renouvele_depuis=None)

    def toucher(self, empreinte: str, vue_le: float) -> None:
        with self._verrou:
            ligne = self._lignes.get(empreinte)
            if ligne:
                ligne["vue_le"] = vue_le

    def reserver_renouvellement(self, empreinte: str) -> dict | None:
        with self._verrou:
            ligne = self._lignes.get(empreinte)
            if ligne is None:
                return None
            depuis = ligne.get("renouvele_depuis")
            if depuis is not None and time.time() - depuis < RESERVATION_MAXIMALE:
                return None
            ligne["renouvele_depuis"] = time.time()
            return dict(ligne)

    def renouveler(self, empreinte, ancien_rafraichir, jeton, rafraichir, expire_a) -> bool:
        with self._verrou:
            ligne = self._lignes.get(empreinte)
            if ligne is None or ligne["rafraichir"] != ancien_rafraichir:
                return False
            ligne.update(jeton=jeton, rafraichir=rafraichir, expire_a=expire_a,
                         renouvele_depuis=None)
            return True

    def liberer_reservation(self, empreinte: str, ancien_rafraichir: str) -> None:
        with self._verrou:
            ligne = self._lignes.get(empreinte)
            if ligne is not None and ligne["rafraichir"] == ancien_rafraichir:
                ligne["renouvele_depuis"] = None

    def fermer(self, empreinte: str) -> None:
        with self._verrou:
            self._lignes.pop(empreinte, None)

    def fermer_tout(self, utilisateur: str) -> None:
        utilisateur = espace.valide(utilisateur)
        with self._verrou:
            for empreinte in [e for e, l in self._lignes.items()
                              if l["utilisateur"] == utilisateur]:
                del self._lignes[empreinte]

    def fermer_autres(self, utilisateur: str, sauf: str) -> None:
        utilisateur = espace.valide(utilisateur)
        with self._verrou:
            for empreinte in [e for e, l in self._lignes.items()
                              if l["utilisateur"] == utilisateur and e != sauf]:
                del self._lignes[empreinte]

    def changer_courriel(self, utilisateur: str, courriel: str) -> None:
        utilisateur = espace.valide(utilisateur)
        with self._verrou:
            for ligne in self._lignes.values():
                if ligne["utilisateur"] == utilisateur:
                    ligne["courriel"] = courriel

    def derniere_de(self, utilisateur: str) -> dict | None:
        with self._verrou:
            siennes = [l for l in self._lignes.values() if l["utilisateur"] == utilisateur]
            if not siennes:
                return None
            return dict(max(siennes, key=lambda l: l["vue_le"]))

    def purger(self, avant: float) -> None:
        with self._verrou:
            for empreinte in [e for e, l in self._lignes.items() if l["vue_le"] < avant]:
                del self._lignes[empreinte]


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="microseconds")


def _epoch(iso) -> float | None:
    if not iso:
        return None
    return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()


class MagasinBase:
    """La table `session`, sous la cle de service.

    `fabrique_service` rend un client de service : `lambda: base.service(config)`
    en production, le double de la fausse base dans les tests. Le client est
    construit UNE fois, sous verrou, a la premiere operation — et `postgrest`
    est touche une fois sous ce meme verrou, parce que la construction
    paresseuse de supabase-py n'est pas atomique : deux threads qui y arrivent
    ensemble fabriquent deux pools HTTP, dont un fuit. Les requetes elles-memes
    ne sont pas sous verrou : le client httpx se partage entre threads.

    JAMAIS UN DELETE SANS FILTRE VALIDE. Ce client porte BYPASSRLS : un delete
    dont le `.eq` manque, ou dont la valeur est vide sur une colonne texte,
    vide la table des sessions de tout le monde. `fermer_tout` valide donc
    l'identifiant comme `espace` le fait pour un chemin, et `fermer` refuse
    une empreinte qui n'est pas 64 hexa — la meme regle que la contrainte SQL.
    """

    def __init__(self, fabrique_service: Callable[[], object]) -> None:
        self._fabrique = fabrique_service
        self._client = None
        self._verrou = threading.Lock()

    def _service(self):
        with self._verrou:
            if self._client is None:
                client = self._fabrique()
                getattr(client, "postgrest", None)     # construit le pool, une fois
                self._client = client
            return self._client

    def _table(self):
        return self._service().table("session")

    @staticmethod
    def _vers_python(ligne: dict) -> dict:
        return {
            "empreinte": ligne["empreinte"],
            "utilisateur": str(ligne["utilisateur"]),
            "courriel": ligne.get("courriel") or "",
            "jeton": ligne["jeton"],
            "rafraichir": ligne["rafraichir"],
            "expire_a": _epoch(ligne["expire_a"]),
            "vue_le": _epoch(ligne["vue_le"]),
            "renouvele_depuis": _epoch(ligne.get("renouvele_depuis")),
        }

    def lire(self, empreinte: str) -> dict | None:
        lignes = self._table().select("*").eq("empreinte", empreinte).limit(1).execute().data
        return self._vers_python(lignes[0]) if lignes else None

    def ecrire(self, ligne: dict) -> None:
        self._table().insert({
            "empreinte": ligne["empreinte"],
            "utilisateur": ligne["utilisateur"],
            "courriel": ligne["courriel"],
            "jeton": ligne["jeton"],
            "rafraichir": ligne["rafraichir"],
            "expire_a": _iso(ligne["expire_a"]),
            "vue_le": _iso(ligne["vue_le"]),
        }).execute()

    def toucher(self, empreinte: str, vue_le: float) -> None:
        self._table().update({"vue_le": _iso(vue_le)}).eq("empreinte", empreinte).execute()

    def reserver_renouvellement(self, empreinte: str) -> dict | None:
        # Compare-and-set : la ligne n'est prise que si personne ne la tient,
        # ou si celui qui la tenait a depasse le delai. L'horodatage vient
        # d'ici et non de `now()` cote base : la comparaison se fait sur la
        # meme horloge que celle qui a pose la reservation.
        maintenant = time.time()
        limite = _iso(maintenant - RESERVATION_MAXIMALE)
        lignes = self._table().update({"renouvele_depuis": _iso(maintenant)}).eq(
            "empreinte", empreinte,
        ).or_(f'renouvele_depuis.is.null,renouvele_depuis.lt."{limite}"').execute().data
        return self._vers_python(lignes[0]) if lignes else None

    def renouveler(self, empreinte, ancien_rafraichir, jeton, rafraichir, expire_a) -> bool:
        # Compare-and-set sur le jeton consomme : zero ligne touchee veut dire
        # qu'une autre instance a tourne entre-temps, et qu'on ne doit pas
        # ecraser son jeton par le notre.
        lignes = self._table().update({
            "jeton": jeton, "rafraichir": rafraichir, "expire_a": _iso(expire_a),
            "renouvele_depuis": None,
        }).eq("empreinte", empreinte).eq("rafraichir", ancien_rafraichir).execute().data
        return bool(lignes)

    def liberer_reservation(self, empreinte: str, ancien_rafraichir: str) -> None:
        # Le gagnant n'a pas pu parler a Supabase (coupure reseau) : sans ca,
        # la reservation resterait posee RESERVATION_MAXIMALE secondes et
        # chaque requete sur cette session, sur toute instance, attendrait
        # ATTENTE_RENOUVELLEMENT secondes. Conditionnel sur le jeton : si
        # quelqu'un a tourne entre-temps, sa ligne ne nous regarde plus.
        self._table().update({"renouvele_depuis": None}).eq(
            "empreinte", empreinte).eq("rafraichir", ancien_rafraichir).execute()

    def fermer(self, empreinte: str) -> None:
        if not EMPREINTE_HEX.match(empreinte or ""):
            raise ValueError("empreinte de session mal formee")
        self._table().delete().eq("empreinte", empreinte).execute()

    def fermer_tout(self, utilisateur: str) -> None:
        utilisateur = espace.valide(utilisateur)
        self._table().delete().eq("utilisateur", utilisateur).execute()

    def fermer_autres(self, utilisateur: str, sauf: str) -> None:
        # Les deux filtres sont valides : l'uid comme partout, et l'empreinte
        # gardee comme dans `fermer` — un `neq` sur une chaine vide laisserait
        # passer toutes les lignes de la personne, ce qui est `fermer_tout`,
        # pas ceci.
        utilisateur = espace.valide(utilisateur)
        if not EMPREINTE_HEX.match(sauf or ""):
            raise ValueError("empreinte de session mal formee")
        self._table().delete().eq("utilisateur", utilisateur).neq("empreinte", sauf).execute()

    def changer_courriel(self, utilisateur: str, courriel: str) -> None:
        utilisateur = espace.valide(utilisateur)
        self._table().update({"courriel": courriel}).eq("utilisateur", utilisateur).execute()

    def derniere_de(self, utilisateur: str) -> dict | None:
        # La meme regle que `fermer_tout` : ce qui passe sous la cle de service
        # porte un uid valide par `espace.valide`. Une lecture n'efface rien,
        # mais un uid mal forme ferait un 500 (type uuid) la ou « personne »
        # est la reponse.
        try:
            utilisateur = espace.valide(utilisateur)
        except espace.HorsLocataire:
            return None
        lignes = self._table().select("*").eq("utilisateur", utilisateur).order(
            "vue_le", desc=True).limit(1).execute().data
        return self._vers_python(lignes[0]) if lignes else None

    def purger(self, avant: float) -> None:
        self._table().delete().lt("vue_le", _iso(avant)).execute()


# ------------------------------------------------------------------ comptes


class Comptes:
    """Les sessions : leur cache local, et le magasin qui dit la verite.

    Un seul par processus, cree dans `web/app.py`. Le magasin se choisit A LA
    PREMIERE OPERATION, jamais ici : `web/app.py` construit `Comptes(config)` a
    l'import, les scripts et la CLI aussi, et aucun d'eux ne doit toucher le
    reseau — ni echouer — pour un simple import.
    """

    def __init__(self, config: Config, magasin: Magasin | None = None) -> None:
        self.config = config
        self._magasin: Magasin | None = magasin
        self._magasin_confirme = False
        # Le cache des objets `Session`, INDEXE PAR EMPREINTE. Il existe pour
        # `_client`, qui ne se serialise pas. Il ne fait jamais foi.
        self._sessions: dict[str, Session] = {}
        self._verrou = threading.RLock()
        # Un verrou par session : deux threads de ce processus ne doivent
        # jamais envoyer deux fois le meme jeton de rafraichissement.
        self._renouvellements: dict[str, threading.Lock] = {}
        self._derniere_purge = 0.0

    # ----------------------------------------------------------- le magasin

    def _avertir(self, raison: str) -> None:
        # Sur stderr et non dans une exception : le repli marche, il faut juste
        # savoir qu'on y est. `run()` et `doctor` le redisent a leur tour.
        sys.stderr.write(f"  ATTENTION : sessions en memoire — {raison}\n")

    def _choisir(self) -> Magasin:
        with self._verrou:
            if self._magasin is None:
                if not self.config.supabase_cle_service:
                    self._magasin = MagasinMemoire()
                    self._magasin_confirme = True
                    self._avertir("SUPABASE_SERVICE_KEY absente, un redemarrage "
                                  "deconnecte tout le monde")
                else:
                    config = self.config
                    self._magasin = MagasinBase(lambda: base.service(config))
            return self._magasin

    def _ope(self, nom: str, *args):
        """Une operation du magasin, avec le repli si 004 n'est pas appliquee.

        Le repli ne se declenche QUE sur la table absente, et seulement tant
        qu'aucune operation n'a reussi : toute autre erreur remonte. Un repli
        qui avalerait une base muette serait un repli qu'on ne voit pas.
        """
        magasin = self._choisir()
        try:
            resultat = getattr(magasin, nom)(*args)
        except Exception as exc:  # noqa: BLE001 — seule la table absente est un repli
            if self._magasin_confirme or not _table_absente(exc):
                raise
            with self._verrou:
                # RELU SOUS LE VERROU. Deux threads qui recoivent PGRST205 au
                # meme instant, a la toute premiere operation d'un processus
                # sans 004, construiraient chacun un MagasinMemoire : le second
                # remplacerait le premier, et l'entree que le premier venait
                # d'y ecrire serait perdue — un 401 a la requete suivante.
                if not self._magasin_confirme:
                    self._magasin = MagasinMemoire()
                    self._magasin_confirme = True
                    self._avertir("applique supabase/004_sessions.sql")
                magasin = self._magasin
            return getattr(magasin, nom)(*args)
        self._magasin_confirme = True
        return resultat

    def persistant(self) -> bool:
        """Les sessions survivent-elles a ce processus ? Sonde le magasin s'il
        n'a pas encore ete confirme, pour que `doctor` et `run()` puissent le
        dire avant la premiere connexion."""
        if not self._magasin_confirme:
            self._ope("lire", "0" * 64)
        return not isinstance(self._magasin, MagasinMemoire)

    def purger(self) -> None:
        with self._verrou:
            self._derniere_purge = time.time()
        self._purger_avant(time.time() - DUREE_SESSION)

    def _purger_si_besoin(self) -> None:
        with self._verrou:
            if time.time() - self._derniere_purge < INTERVALLE_PURGE:
                return
            self._derniere_purge = time.time()
        self._purger_avant(time.time() - DUREE_SESSION)

    def _purger_avant(self, avant: float) -> None:
        """La table, puis le cache local.

        LE CACHE AUSSI. Un objet `Session` (JWT, jeton de rafraichissement, et
        parfois un client avec son pool HTTP) ne sortait du dictionnaire que
        si son empreinte etait presentee de nouveau — jamais, pour un cookie
        expire ou une sortie faite sur l'autre instance. Avec deux instances,
        chaque `sortir` fait ailleurs laissait ici un fantome, indefiniment.
        Sans `base.fermer` : un thread de veille tient peut-etre encore le
        client, et le pool se libere a la collecte, comme dans `_adopter`.
        """
        self._ope("purger", avant)
        with self._verrou:
            mortes = [e for e, s in self._sessions.items() if s.vue_le < avant]
            for empreinte in mortes:
                self._sessions.pop(empreinte, None)
                self._renouvellements.pop(empreinte, None)

    # ----------------------------------------------------------- s'inscrire

    def _lien(self, chemin: str) -> str:
        """L'adresse de retour que portera un courriel de Supabase : l'adresse
        publique de Qandi, plus la route qui sait lire le jeton."""
        return self.config.url_publique + chemin

    def _inscrire_gotrue(self, courriel: str, motdepasse: str):
        """L'UNIQUE COUTURE RESEAU de l'inscription : la reponse de `sign_up`,
        ou l'erreur de Supabase telle quelle. La traduction en resultat ou en
        refus vit dans `inscrire`, pour qu'un double ne la reecrive pas."""
        client = base.anonyme(self.config)
        try:
            return client.auth.sign_up({
                "email": courriel, "password": motdepasse,
                # Le lien du courriel de confirmation revient ICI, sur la
                # route qui sait lire le jeton. Sans lui, Supabase renvoie
                # sur sa « Site URL » avec le jeton en fragment `#…`, que le
                # serveur ne voit jamais.
                "options": {"email_redirect_to": self._lien("/confirme")},
            })
        finally:
            base.fermer(client)

    def inscrire(self, courriel: str, motdepasse: str) -> Session | EnAttenteDeConfirmation:
        """Cree le compte. Rend une `Session` quand la personne entre tout de
        suite (confirmation par courriel desactivee sur le projet), et
        `EnAttenteDeConfirmation` sinon — OU quand l'adresse a deja un compte.

        LA FUITE QUI RESTE, ET POURQUOI. Quand la confirmation est desactivee,
        une adresse neuve entre (303) et une adresse connue recoit la page
        d'attente (200) : la difference se voit. Elle est inevitable — on ne
        peut pas ouvrir une session a quelqu'un qui n'a pas le mot de passe
        du compte existant — et c'est la raison de plus pour laisser la
        confirmation active en ligne : Supabase y rend alors un utilisateur
        factice sans erreur, et les deux cas sont indistinguables.
        """
        courriel = (courriel or "").strip().lower()
        if not courriel or "@" not in courriel:
            raise CompteRefuse(ADRESSE_INVALIDE)
        if len(motdepasse or "") < MOT_DE_PASSE_MINIMUM:
            raise CompteRefuse(MOT_DE_PASSE_COURT)

        try:
            reponse = self._inscrire_gotrue(courriel, motdepasse)
        except (AuthApiError, AuthError) as exc:
            if _deja_inscrit(exc):
                return EnAttenteDeConfirmation(courriel)
            raise CompteRefuse(_message(exc)) from exc

        # SANS SESSION, LE COMPTE EXISTE MAIS LA PERSONNE N'ENTRE PAS : la
        # confirmation par courriel est active. C'est un succes qui attend,
        # pas un refus — il etait rendu en bloc terre et statut 400.
        if reponse.session is None or reponse.user is None:
            return EnAttenteDeConfirmation(courriel)
        return self._ouvrir(reponse)

    def _renvoyer_confirmation(self, courriel: str) -> None:
        """COUTURE RESEAU : `resend` du courriel d'inscription."""
        client = base.anonyme(self.config)
        try:
            client.auth.resend({"type": "signup", "email": courriel,
                                "options": {"email_redirect_to": self._lien("/confirme")}})
        finally:
            base.fermer(client)

    def renvoyer_confirmation(self, courriel: str) -> None:
        """Renvoie le courriel d'inscription. LA MEME REPONSE QUOI QU'IL
        ARRIVE : une adresse deja confirmee, inconnue, ou une limite de debit
        font une erreur chez Supabase, et la dire dirait si l'adresse attend
        une confirmation — c'est-a-dire si elle a un compte."""
        courriel = (courriel or "").strip().lower()
        if not courriel or "@" not in courriel:
            return
        try:
            self._renvoyer_confirmation(courriel)
        except (AuthApiError, AuthError):
            return

    # -------------------------------------------------------------- entrer

    def _entrer_gotrue(self, courriel: str, motdepasse: str):
        """L'UNIQUE COUTURE RESEAU de l'entree : la reponse de
        `sign_in_with_password`, ou l'erreur de Supabase telle quelle."""
        client = base.anonyme(self.config)
        try:
            return client.auth.sign_in_with_password(
                {"email": courriel, "password": motdepasse})
        finally:
            base.fermer(client)

    def entrer(self, courriel: str, motdepasse: str) -> Session:
        courriel = (courriel or "").strip().lower()
        if not courriel or not motdepasse:
            raise CompteRefuse(REFUS_ENTREE)

        try:
            reponse = self._entrer_gotrue(courriel, motdepasse)
        except (AuthApiError, AuthError) as exc:
            raise CompteRefuse(_message(exc)) from exc

        if reponse.session is None or reponse.user is None:
            raise CompteRefuse(REFUS_ENTREE)
        return self._ouvrir(reponse)

    # ------------------------------------------------- les liens des courriels

    def _verifier_jeton(self, token_hash: str, genre: str):
        """L'UNIQUE COUTURE RESEAU des liens de courriel : `verify_otp` avec
        le `token_hash` du lien. Rend `(client, reponse)` — le client porte
        alors la session GoTrue que le jeton a ouverte, et c'est sur CE client
        que `update_user` peut agir. L'appelant le ferme. L'erreur de Supabase
        remonte telle quelle : un jeton consomme, perime ou inconnu."""
        client = base.anonyme(self.config)
        try:
            reponse = client.auth.verify_otp({"token_hash": token_hash, "type": genre})
        except Exception:  # noqa: BLE001 — le client est rendu, l'erreur remonte telle quelle
            base.fermer(client)
            raise
        return client, reponse

    def _poser_mot_de_passe(self, client, nouveau: str) -> None:
        """COUTURE RESEAU : `update_user` sur un client qui porte une session
        GoTrue (verify_otp ou sign_in_with_password l'y a mise)."""
        client.auth.update_user({"password": nouveau})

    def _poser_courriel(self, client, nouveau: str) -> None:
        """COUTURE RESEAU : `update_user` avec la nouvelle adresse. Supabase
        envoie un courriel de confirmation (deux, avec « secure email change »),
        dont le lien revient sur /confirme avec `type=email_change`."""
        client.auth.update_user({"email": nouveau},
                                {"email_redirect_to": self._lien("/confirme")})

    def confirmer(self, token_hash: str, genre: str) -> Session:
        """Le lien d'un courriel : inscription, changement d'adresse — ou, par
        egard pour un gabarit Supabase qui enverrait aussi la recuperation ici,
        un lien de mot de passe oublie, qui ouvre alors la session sans
        changer le mot de passe (la personne le change depuis Reglages).

        LE JETON NE VA NULLE PART. Il est consomme aupres de Supabase, et ce
        qui en sort est une session comme apres une entree ordinaire : le
        cookie ne porte que l'identifiant opaque, jamais le jeton du lien ni
        le JWT.
        """
        if genre not in GENRES_DE_LIEN or not token_hash:
            raise CompteRefuse(LIEN_PERIME)
        try:
            client, reponse = self._verifier_jeton(token_hash, genre)
        except (AuthApiError, AuthError) as exc:
            raise CompteRefuse(LIEN_PERIME) from exc
        try:
            if reponse.session is None or reponse.user is None:
                # Avec « secure email change », le premier des deux liens
                # accepte sans ouvrir de session : il faut aussi l'autre.
                raise CompteRefuse(LIEN_SANS_SESSION)
            session = self._ouvrir(reponse)
        finally:
            base.fermer(client)
        if genre == "email_change":
            # Les autres sessions de la personne portent encore l'ancienne
            # adresse, et `mot_de_passe_ok` s'en sert : elles sont reecrites.
            self._renommer(session.utilisateur, session.courriel)
        return session

    def _envoyer_reinitialisation(self, courriel: str) -> None:
        """COUTURE RESEAU : `reset_password_for_email`. Le lien du courriel
        revient sur /reinitialiser."""
        client = base.anonyme(self.config)
        try:
            client.auth.reset_password_for_email(
                courriel, {"redirect_to": self._lien("/reinitialiser")})
        finally:
            base.fermer(client)

    def oublier(self, courriel: str) -> None:
        """Demande le courriel de reinitialisation. NE REND RIEN, ET C'EST LE
        POINT : que l'adresse existe ou non, qu'un courriel parte ou non, la
        personne lit la meme phrase. Une erreur de Supabase (adresse inconnue,
        limite de debit) est avalee ici pour cette raison ; une base muette
        (reseau) remonte, parce qu'elle est la meme pour tout le monde."""
        courriel = (courriel or "").strip().lower()
        if not courriel or "@" not in courriel:
            return
        try:
            self._envoyer_reinitialisation(courriel)
        except (AuthApiError, AuthError):
            return

    def reinitialiser(self, token_hash: str, nouveau: str) -> Session:
        """Le lien de mot de passe oublie, plus le nouveau mot de passe.

        `verify_otp` ouvre une session GoTrue sur le client anonyme ; c'est
        cette session qui autorise `update_user`, puis qui devient la session
        Qandi. TOUTES LES AUTRES TOMBENT AVANT : un mot de passe qu'on
        reinitialise est un mot de passe qu'on croit compromis, et une session
        ouverte ailleurs par quelqu'un d'autre ne doit pas survivre au
        changement. La verification de longueur passe AVANT de consommer le
        jeton : un jeton consomme par un mot de passe trop court laisserait la
        personne avec un lien mort et rien de change.
        """
        if len(nouveau or "") < MOT_DE_PASSE_MINIMUM:
            raise CompteRefuse(MOT_DE_PASSE_COURT)
        if not token_hash:
            raise CompteRefuse(LIEN_PERIME)
        try:
            client, reponse = self._verifier_jeton(token_hash, "recovery")
        except (AuthApiError, AuthError) as exc:
            raise CompteRefuse(LIEN_PERIME) from exc
        try:
            if reponse.session is None or reponse.user is None:
                raise CompteRefuse(LIEN_PERIME)
            try:
                self._poser_mot_de_passe(client, nouveau)
            except (AuthApiError, AuthError) as exc:
                raise CompteRefuse(_message(exc)) from exc
        except CompteRefuse:
            self._refermer_gotrue(client)
            raise
        else:
            base.fermer(client)
        self.fermer_tout(str(reponse.user.id))
        return self._ouvrir(reponse)

    # ------------------------------------------------------------ mon compte

    def _ouvrir_gotrue(self, courriel: str, motdepasse: str):
        """COUTURE RESEAU : un client anonyme qui porte la session GoTrue de
        cette personne — ou None si Supabase refuse le mot de passe. C'est la
        verification du mot de passe ET le seul moyen d'agir sur le compte
        (`update_user` exige une session sur le client qui l'appelle).
        L'appelant referme par `_refermer_gotrue` — sauf apres un changement
        de mot de passe, ou cette session est la seule qui reste et devient
        celle de la personne (`changer_mot_de_passe`)."""
        client = base.anonyme(self.config)
        try:
            reponse = client.auth.sign_in_with_password(
                {"email": courriel, "password": motdepasse})
        except (AuthApiError, AuthError):
            base.fermer(client)
            return None
        if reponse.session is None:
            base.fermer(client)
            return None
        return client

    @staticmethod
    def _refermer_gotrue(client) -> None:
        """LA SESSION GOTRUE OUVERTE POUR VERIFIER EST FERMEE. Une connexion
        reussie fabrique une famille de jetons cote Supabase ; jetee sans
        `sign_out`, elle resterait vivante dans `auth.sessions` sans que
        personne ne la tienne — une par verification. `scope: local` ne touche
        que celle-la : les sessions de la personne dans ses navigateurs
        continuent."""
        try:
            client.auth.sign_out({"scope": "local"})
        except Exception:  # noqa: BLE001 — verifie ; une revocation ratee ne le defait pas
            pass
        base.fermer(client)

    def _verifie(self, session: Session, motdepasse: str):
        """Le client GoTrue de CETTE session, ou `MotDePasseFaux`.

        LE COURRIEL VIENT DE LA SESSION, JAMAIS DU CORPS. Un corps qui
        porterait l'adresse permettrait de verifier le mot de passe de
        quelqu'un d'autre depuis sa propre session.
        """
        client = self._ouvrir_gotrue(session.courriel, motdepasse) if motdepasse else None
        if client is None:
            raise MotDePasseFaux()
        return client

    def changer_mot_de_passe(self, session: Session, actuel: str, nouveau: str) -> None:
        """L'ancien mot de passe, retape, puis le nouveau. Les autres sessions
        de la personne tombent — celle qui fait le geste reste : c'est elle
        qui vient de prouver le mot de passe.

        LA SESSION GOTRUE QUI A FAIT LE CHANGEMENT DEVIENT CELLE DE LA
        PERSONNE. Sur `update_user({"password"})`, GoTrue revoque toutes les
        sessions du compte SAUF celle qui fait l'appel — y compris celle dont
        le jeton de rafraichissement est dans notre ligne `session`, ouverte a
        l'entree. La version d'avant refermait le client de verification
        (`sign_out local`) et gardait la ligne telle quelle : elle repondait
        encore une heure sur son JWT, puis le renouvellement recevait « Refresh
        Token Not Found » et la personne lisait « ta session a expire » juste
        apres « celle-ci continue ». Le client de verification est le seul
        survivant : ses jetons sont adoptes dans la session courante, l'objet
        d'abord, la ligne ensuite, comme `_renouveler`. Il est rendu SANS
        `sign_out` : ce serait fermer la seule session qui reste.
        """
        if len(nouveau or "") < MOT_DE_PASSE_MINIMUM:
            raise CompteRefuse(MOT_DE_PASSE_COURT)
        if nouveau == actuel:
            raise CompteRefuse(MEME_MOT_DE_PASSE)
        client = self._verifie(session, actuel)
        try:
            self._poser_mot_de_passe(client, nouveau)
        except (AuthApiError, AuthError) as exc:
            # Rien n'a change : la session de verification, elle, se referme.
            self._refermer_gotrue(client)
            raise CompteRefuse(_message(exc)) from exc
        survivante = client.auth.get_session()
        base.fermer(client)
        if survivante is not None:
            self._adopter_les_jetons(session, survivante)
        self.fermer_autres(session)

    def _adopter_les_jetons(self, session: Session, neuve) -> None:
        """Les jetons d'une session GoTrue neuve deviennent ceux de la session
        Qandi, objet d'abord, ligne ensuite — sous le verrou de renouvellement
        de la session, pour ne pas croiser un `_renouveler` du meme processus.

        L'ecriture est le compare-and-set de `_renouveler`. S'il refuse, une
        autre instance a renouvele entre la verification et l'ecriture : son
        jeton est revoque lui aussi (GoTrue n'a garde que le notre), donc la
        ligne est reecrite contre ce qu'elle porte maintenant — et recreee si
        ce renouvellement a echoue et l'a supprimee.
        """
        jeton, rafraichir = neuve.access_token, neuve.refresh_token
        expire_a = time.time() + int(neuve.expires_in or 3600)
        with self._verrou_de(session.empreinte):
            ancien = session.rafraichir
            with self._verrou:
                session.jeton = jeton
                session.rafraichir = rafraichir
                session.expire_a = expire_a
                session._client = None      # il porte l'ancien jeton dans son en-tete
            if self._ecrire_le_renouvellement(session.empreinte, ancien, jeton, rafraichir, expire_a):
                return
            ligne = self._ope("lire", session.empreinte)
            if ligne is None:
                self._ope("ecrire", self._ligne_de(session))
            else:
                self._ope("renouveler", session.empreinte, ligne["rafraichir"],
                          jeton, rafraichir, expire_a)

    def changer_courriel(self, session: Session, actuel: str, nouveau: str) -> None:
        """Demande le changement d'adresse. Rien ne change ici : Supabase
        envoie ses courriels, et l'adresse ne bouge qu'au retour du lien
        (`confirmer`, type `email_change`). LA MEME REPONSE si la nouvelle
        adresse a deja un compte : le dire, c'est dire qu'elle en a un."""
        nouveau = (nouveau or "").strip().lower()
        if not nouveau or "@" not in nouveau:
            raise CompteRefuse(ADRESSE_INVALIDE)
        if nouveau == session.courriel:
            raise CompteRefuse(MEME_ADRESSE)
        client = self._verifie(session, actuel)
        try:
            self._poser_courriel(client, nouveau)
        except (AuthApiError, AuthError) as exc:
            if _deja_inscrit(exc):
                return
            raise CompteRefuse(_message(exc)) from exc
        finally:
            self._refermer_gotrue(client)

    def _renommer(self, utilisateur: str, courriel: str) -> None:
        """La nouvelle adresse, sur toutes les lignes de la personne et dans le
        cache de cette instance."""
        self._ope("changer_courriel", utilisateur, courriel)
        with self._verrou:
            for s in self._sessions.values():
                if s.utilisateur == utilisateur:
                    s.courriel = courriel

    def _ouvrir(self, reponse) -> Session:
        """Fabrique la session a partir de la reponse d'authentification.

        L'IDENTITE VIENT DE LA REPONSE, PAS DU JETON. On pourrait lire `sub`
        dans la charge utile du JWT sans le verifier — c'est ce que font
        beaucoup d'exemples, et ca marche. Mais alors l'identifiant de locataire
        vient d'une chaine non verifiee, et tout ce qui s'y appuie hors du RLS
        (un chemin de fichier, une file, un compteur) est faux si elle ment.
        Ici l'identifiant sort de la reponse HTTPS de Supabase : rien a
        verifier, il n'a jamais transite par le client.
        """
        session = Session(
            id=secrets.token_urlsafe(32),
            utilisateur=str(reponse.user.id),
            courriel=str(reponse.user.email or ""),
            jeton=reponse.session.access_token,
            rafraichir=reponse.session.refresh_token,
            expire_a=time.time() + int(reponse.session.expires_in or 3600),
            vue_le=time.time(),
        )
        self._enregistrer(session)
        self.assurer_profil(session)
        return session

    def _enregistrer(self, session: Session) -> None:
        """Ecrit la ligne, puis met l'objet en cache. Dans cet ordre : une
        session qui n'est pas en base n'existe pas pour l'autre instance."""
        self._purger_si_besoin()
        self._ope("ecrire", self._ligne_de(session))
        with self._verrou:
            self._sessions[session.empreinte] = session

    @staticmethod
    def _ligne_de(session: Session) -> dict:
        return {
            "empreinte": session.empreinte,
            "utilisateur": session.utilisateur,
            "courriel": session.courriel,
            "jeton": session.jeton,
            "rafraichir": session.rafraichir,
            "expire_a": session.expire_a,
            "vue_le": session.vue_le,
        }

    # ------------------------------------------------------------- reprendre

    def reprendre(self, identifiant: str | None) -> Session | None:
        """Retrouve une session et garantit que son jeton est encore bon.

        Rend None plutot que de lever : une session absente n'est pas une
        erreur, c'est quelqu'un qui n'est pas connecte.
        """
        if not identifiant:
            return None
        return self._reprendre_par_empreinte(_empreinte(identifiant), identifiant)

    def _reprendre_par_empreinte(self, empreinte: str, identifiant: str = "") -> Session | None:
        """LA LIGNE EST RELUE A CHAQUE APPEL. Pas de duree de validite du cache :
        une revocation faite sur l'instance A doit etre vue par B a la requete
        suivante, et le cout est une lecture par cle primaire."""
        self._purger_si_besoin()
        ligne = self._ope("lire", empreinte)
        if ligne is None:
            self._oublier(empreinte)
            return None

        maintenant = time.time()
        if maintenant - ligne["vue_le"] > DUREE_SESSION:
            self._ope("fermer", empreinte)
            self._oublier(empreinte)
            return None

        with self._verrou:
            session = self._sessions.get(empreinte)
            if session is None:
                session = self._depuis_ligne(ligne)
                self._sessions[empreinte] = session
            elif session.jeton != ligne["jeton"]:
                # Une autre instance a renouvele : on adopte sa ligne.
                self._adopter(session, ligne)
            else:
                # Meme jeton, mais la ligne fait foi pour le reste aussi.
                session.rafraichir = ligne["rafraichir"]
                session.expire_a = ligne["expire_a"]
            if identifiant and not session.id:
                session.id = identifiant
            session.vue_le = ligne["vue_le"]

        if maintenant - ligne["vue_le"] > INTERVALLE_VUE:
            self._ope("toucher", empreinte, maintenant)
            session.vue_le = maintenant
            # La ligne vient de gagner trente jours ; le cookie doit suivre.
            session.repose = True

        if session.expire_a - maintenant < MARGE_AVANT_EXPIRATION:
            if not self._renouveler(session):
                return None
        return session

    @staticmethod
    def _depuis_ligne(ligne: dict) -> Session:
        return Session(
            id="", utilisateur=ligne["utilisateur"], courriel=ligne["courriel"],
            jeton=ligne["jeton"], rafraichir=ligne["rafraichir"],
            expire_a=ligne["expire_a"], vue_le=ligne["vue_le"],
            empreinte=ligne["empreinte"],
        )

    @staticmethod
    def _adopter(session: Session, ligne: dict) -> None:
        """Prend le jeton de la ligne. SANS `base.fermer` sur l'ancien client :
        un thread de veille le tient peut-etre encore par reference, et lui
        couper les sockets sous les pieds n'est pas une adoption. Le pool se
        libere quand plus personne ne le reference ; on ne ferme que dans
        `sortir` et `fermer_tout`."""
        session.jeton = ligne["jeton"]
        session.rafraichir = ligne["rafraichir"]
        session.expire_a = ligne["expire_a"]
        session._client = None

    def _oublier(self, empreinte: str) -> Session | None:
        with self._verrou:
            self._renouvellements.pop(empreinte, None)
            return self._sessions.pop(empreinte, None)

    def _verrou_de(self, empreinte: str) -> threading.Lock:
        with self._verrou:
            return self._renouvellements.setdefault(empreinte, threading.Lock())

    # ---------------------------------------------------------- renouveler

    def _rafraichir(self, rafraichir: str):
        """L'UNIQUE COUTURE RESEAU du renouvellement : rend la session Supabase
        neuve, ou None si le jeton est refuse. Le double de test ne remplace
        que cette methode, pour que toute la logique autour soit celle qu'on
        met en production."""
        client = base.anonyme(self.config)
        try:
            reponse = client.auth.refresh_session(rafraichir)
        except (AuthApiError, AuthError):
            return None
        finally:
            base.fermer(client)
        return reponse.session

    def _renouveler(self, session: Session) -> bool:
        """Obtient un jeton neuf, en s'entendant avec les autres appelants.

        LE JETON DE RAFRAICHISSEMENT NE S'UTILISE QU'UNE FOIS. Rejoue plus de
        dix secondes apres sa rotation, il tue toute la famille : la personne
        est deconnectee une heure plus tard, sans cause visible. Deux threads
        ou deux instances qui renouvellent la meme session au meme instant
        feraient exactement ca. D'ou, dans l'ordre : un verrou par session
        pour les threads de ce processus ; la relecture de la ligne, qui evite
        tout appel si quelqu'un a deja renouvele ; la reservation en base, qui
        ne laisse qu'un seul appelant parler a Supabase ; et l'ecriture
        conditionnelle, qui refuse d'ecraser un jeton plus recent que le
        notre.

        Un echec n'est une deconnexion que si la ligne porte encore le jeton
        qu'on vient de presenter : alors la famille est morte chez Supabase et
        la ligne est supprimee. Sinon, quelqu'un a gagne la course, et on
        adopte son jeton.
        """
        empreinte = session.empreinte
        with self._verrou_de(empreinte):
            # Le thread qui attendait le verrou arrive apres un renouvellement
            # reussi : il n'a plus rien a faire.
            if session.expire_a - time.time() >= MARGE_AVANT_EXPIRATION:
                return True

            ligne = self._ope("lire", empreinte)
            if ligne is None:
                self._oublier(empreinte)
                return False
            if ligne["rafraichir"] != session.rafraichir:
                with self._verrou:
                    self._adopter(session, ligne)
                return True

            if self._ope("reserver_renouvellement", empreinte) is None:
                return self._attendre_le_gagnant(session)

            ancien = session.rafraichir
            try:
                neuve = self._rafraichir(ancien)
            except Exception:  # noqa: BLE001 — remonte, sans laisser la reservation posee
                # Une coupure reseau vers GoTrue (httpx) n'est pas un refus :
                # `_rafraichir` la laisse passer, a dessein. Mais la reservation
                # resterait posee RESERVATION_MAXIMALE secondes, et pendant ce
                # temps chaque requete sur cette session, sur toute instance,
                # attendrait ATTENTE_RENOUVELLEMENT secondes avant de rendre le
                # jeton courant.
                self._liberer_sans_bruit(empreinte, ancien)
                raise
            if neuve is not None:
                jeton = neuve.access_token
                # LE JETON DE RAFRAICHISSEMENT TOURNE A CHAQUE USAGE. Ne pas
                # reecrire le nouveau, c'est garder un jeton deja consomme : le
                # renouvellement suivant echoue, et la personne est deconnectee
                # au bout d'une heure sans qu'on comprenne pourquoi.
                rafraichir = neuve.refresh_token or ancien
                expire_a = time.time() + int(neuve.expires_in or 3600)
                # L'OBJET D'ABORD, LA LIGNE ENSUITE. Le jeton presente vient
                # d'etre consomme chez Supabase : quoi qu'il arrive a l'ecriture,
                # cette instance sert cette requete avec le jeton neuf.
                with self._verrou:
                    session.jeton = jeton
                    session.rafraichir = rafraichir
                    session.expire_a = expire_a
                    session._client = None      # il porte l'ancien jeton dans son en-tete
                if self._ecrire_le_renouvellement(empreinte, ancien, jeton, rafraichir, expire_a):
                    return True
                # Quelqu'un a tourne entre notre reservation et notre ecriture :
                # sa ligne est plus recente que la notre.
                return self._adopter_la_ligne(session)

            # Echec : course perdue, ou famille morte. La ligne tranche.
            ligne = self._ope("lire", empreinte)
            if ligne is None:
                self._oublier(empreinte)
                return False
            if ligne["rafraichir"] != ancien:
                with self._verrou:
                    self._adopter(session, ligne)
                return True
            self._ope("fermer", empreinte)
            self._oublier(empreinte)
            return False

    def _ecrire_le_renouvellement(self, empreinte, ancien, jeton, rafraichir, expire_a) -> bool:
        """L'ecriture du jeton neuf, avec UN nouvel essai.

        Si elle echoue apres un `_rafraichir` reussi, la ligne garde un jeton
        deja consomme : le renouvellement suivant le rejoue, et au-dela de dix
        secondes GoTrue tue la famille — la personne est deconnectee une heure
        plus tard, le symptome que tout ce module existe pour supprimer. Un
        second essai couvre la coupure d'un instant ; au-dela, l'erreur
        remonte, parce qu'une base muette doit se voir.
        """
        try:
            return self._ope("renouveler", empreinte, ancien, jeton, rafraichir, expire_a)
        except Exception:  # noqa: BLE001 — un seul nouvel essai, puis l'erreur remonte
            return self._ope("renouveler", empreinte, ancien, jeton, rafraichir, expire_a)

    def _liberer_sans_bruit(self, empreinte: str, ancien: str) -> None:
        try:
            self._ope("liberer_reservation", empreinte, ancien)
        except Exception:  # noqa: BLE001 — l'erreur d'origine remonte, pas celle-ci
            pass

    def _adopter_la_ligne(self, session: Session) -> bool:
        ligne = self._ope("lire", session.empreinte)
        if ligne is None:
            self._oublier(session.empreinte)
            return False
        with self._verrou:
            self._adopter(session, ligne)
        return True

    def _attendre_le_gagnant(self, session: Session) -> bool:
        """Un autre appelant renouvelle : on relit jusqu'a voir son jeton.

        Ne pas le voir a temps N'EST PAS une deconnexion : le jeton actuel vit
        encore MARGE minutes, et la requete suivante retentera.
        """
        limite = time.monotonic() + ATTENTE_RENOUVELLEMENT
        while time.monotonic() < limite:
            time.sleep(PAS_DE_RELECTURE)
            ligne = self._ope("lire", session.empreinte)
            if ligne is None:
                self._oublier(session.empreinte)
                return False
            if ligne["rafraichir"] != session.rafraichir:
                with self._verrou:
                    self._adopter(session, ligne)
                return True
        return True

    # ---------------------------------------------------------------- sortir

    def sortir(self, identifiant: str | None) -> None:
        if not identifiant:
            return
        empreinte = _empreinte(identifiant)
        self._ope("fermer", empreinte)
        session = self._oublier(empreinte)
        if session is not None:
            base.fermer(session._client)
            session._client = None

    def fermer_tout(self, utilisateur: str) -> None:
        """Toutes les sessions d'une personne, sur toutes les instances.

        L'identifiant est valide AVANT tout : sous la cle de service, un filtre
        vide effacerait les sessions de tout le monde.
        """
        utilisateur = espace.valide(utilisateur)
        self._ope("fermer_tout", utilisateur)
        with self._verrou:
            siennes = [s for s in self._sessions.values() if s.utilisateur == utilisateur]
            for session in siennes:
                self._sessions.pop(session.empreinte, None)
                self._renouvellements.pop(session.empreinte, None)
        for session in siennes:
            base.fermer(session._client)
            session._client = None

    def fermer_autres(self, session: Session) -> None:
        """Toutes les sessions de la personne SAUF celle-ci, sur toutes les
        instances : ce qui suit un changement de mot de passe."""
        utilisateur = espace.valide(session.utilisateur)
        self._ope("fermer_autres", utilisateur, session.empreinte)
        with self._verrou:
            autres = [s for s in self._sessions.values()
                      if s.utilisateur == utilisateur and s.empreinte != session.empreinte]
            for autre in autres:
                self._sessions.pop(autre.empreinte, None)
                self._renouvellements.pop(autre.empreinte, None)
        for autre in autres:
            base.fermer(autre._client)
            autre._client = None

    # ------------------------------------------------------------ supprimer

    def mot_de_passe_ok(self, session: Session, motdepasse: str) -> bool:
        """Le mot de passe est-il celui de CETTE session ?

        La verification est un `sign_in_with_password` aupres de Supabase
        (`_ouvrir_gotrue`) : on ne compare rien ici, on ne stocke rien. Le
        courriel vient de la session, jamais du corps. La session GoTrue
        ouverte pour verifier est refermee aussitot, y compris quand la suite
        echoue.
        """
        try:
            client = self._verifie(session, motdepasse)
        except MotDePasseFaux:
            return False
        self._refermer_gotrue(client)
        return True

    def _service(self):
        """Le client de service. Une methode pour qu'un double puisse la
        remplacer : la route ne doit jamais appeler `base.service` en dur."""
        return base.service(self.config)

    def effacer_compte(self, utilisateur: str) -> None:
        """`auth.admin.delete_user`, dur. Usage n° 3 de la liste blanche de
        `base.service()` — et le SEUL geste de la suppression sous cette cle :
        le stockage a ete vide avant, sous le RLS de la personne.

        L'identifiant est valide AVANT : `delete_user` ne verifie que la
        forme d'un uuid, et c'est ici que la regle « rien ne passe sous la cle
        de service sans un uid valide » est tenue.
        """
        utilisateur = espace.valide(utilisateur)
        service = self._service()
        try:
            service.auth.admin.delete_user(utilisateur)
        finally:
            base.fermer(service)

    # ---------------------------------------------------------------- client

    def client(self, session: Session) -> Client:
        """Le client Supabase de cette personne, construit une fois par jeton."""
        with self._verrou:
            if session._client is None:
                session._client = base.du_locataire(self.config, session.jeton)
            return session._client

    def assurer_profil(self, session: Session) -> None:
        """Cree la ligne de profil a la premiere requete authentifiee.

        Ce que 001_socle.sql a explicitement refuse de faire avec un trigger sur
        `auth.users` : a l'inscription, `auth.uid()` est NULL, donc soit la
        politique refuse l'insertion, soit elle passe grace a un proprietaire
        qui porte BYPASSRLS — et « FORCE ROW LEVEL SECURITY » ne veut alors plus
        rien dire a cet endroit precis.

        Ici auth.uid() est renseigne : la politique d'insertion s'applique
        normalement, et rien ne contourne rien.
        """
        try:
            self.client(session).table("profil").upsert(
                {"utilisateur": session.utilisateur},
                on_conflict="utilisateur", ignore_duplicates=True,
            ).execute()
        except Exception:              # noqa: BLE001
            # Un profil deja la, ou une base momentanement muette, ne doit pas
            # empecher d'entrer. La suite echouera bruyamment si c'est reel.
            pass

    # ------------------------------------------------------- cle d'extension

    def emettre_cle(self, session: Session) -> str:
        """Fabrique une cle, en garde l'empreinte, rend la cle UNE seule fois.

        Emettre remplace : une seule cle vive par compte. C'est le geste de
        revocation le plus simple qui existe — refaire une cle invalide
        l'ancienne, sans ecran ni liste a gerer.
        """
        cle = "qandi_" + secrets.token_urlsafe(32)
        self.client(session).table("profil").update({
            "cle_extension_empreinte": _empreinte(cle),
            "cle_extension_le": "now()",
            "cle_extension_vue_le": None,
        }).eq("utilisateur", session.utilisateur).execute()
        return cle

    def revoquer_cle(self, session: Session) -> None:
        self.client(session).table("profil").update({
            "cle_extension_empreinte": None,
            "cle_extension_le": None,
            "cle_extension_vue_le": None,
        }).eq("utilisateur", session.utilisateur).execute()

    def etat_cle(self, session: Session) -> dict:
        lignes = self.client(session).table("profil").select(
            "cle_extension_le, cle_extension_vue_le"
        ).eq("utilisateur", session.utilisateur).limit(1).execute().data
        ligne = lignes[0] if lignes else {}
        return {
            "existe": bool(ligne.get("cle_extension_le")),
            "emise_le": (ligne.get("cle_extension_le") or "")[:10],
            "vue_le": (ligne.get("cle_extension_vue_le") or "")[:10],
        }

    def resoudre_cle(self, cle: str) -> str | None:
        """Rend le proprietaire d'une cle d'extension, ou None.

        C'EST LE PREMIER USAGE DE LA CLE DE SERVICE POUR LIRE. Une extension
        n'a pas de JWT : elle presente une cle, et il faut savoir a qui elle
        appartient AVANT de pouvoir agir en son nom. La lecture est donc faite
        avec BYPASSRLS, sur une seule colonne indexee, et elle ne rend qu'un
        identifiant. (Le magasin de sessions est l'autre usage de lecture, pour
        la meme raison : le cookie ne porte pas de JWT.)

        La comparaison porte sur l'empreinte : une cle volee dans la base n'en
        est pas une. Et l'egalite sur un index unique de 64 hexa ne fuit rien
        d'exploitable — il n'y a pas de prefixe a deviner, la cle fait 32 octets
        aleatoires.
        """
        if not cle or not cle.startswith("qandi_"):
            return None
        service = base.service(self.config)
        try:
            lignes = service.table("profil").select("utilisateur").eq(
                "cle_extension_empreinte", _empreinte(cle)).limit(1).execute().data
            if not lignes:
                return None
            uid = str(lignes[0]["utilisateur"])
            service.table("profil").update({"cle_extension_vue_le": "now()"}).eq(
                "utilisateur", uid).execute()
            return uid
        except Exception:              # noqa: BLE001 — une base muette n'authentifie personne
            return None
        finally:
            base.fermer(service)

    # ------------------------------------------------------------- inventaire

    def session_de(self, utilisateur: str) -> Session | None:
        """La session la plus recemment vue de cette personne, vivante, ou None.

        C'est celle que l'extension emprunte. Elle passe par `reprendre` :
        une ligne qu'une autre instance vient de renouveler, ou de fermer, doit
        se voir ici aussi.
        """
        ligne = self._ope("derniere_de", utilisateur)
        if ligne is None:
            return None
        return self._reprendre_par_empreinte(ligne["empreinte"])

    def client_vivant(self, utilisateur: str):
        """Le client d'un locataire pour du travail de fond, ou None.

        LE WORKER N'UTILISE JAMAIS LA CLE DE SERVICE, ET C'EST LA DECISION
        CENTRALE DE CE MODULE. Elle serait pratique : elle marche toujours, sans
        session, sans jeton a renouveler. Elle porte aussi BYPASSRLS — et le
        worker appelle `applications.load()` pour rapprocher une generation
        d'une offre par son URL. Sous la cle de service, ce `load()` rend les
        candidatures de TOUT LE MONDE, et un CV se rattache a l'offre d'un
        autre. Le trou ne serait visible dans aucun test a un seul locataire.

        Le travail de fond emprunte donc la session de la personne. Consequence
        assumee : une capture d'extension arrivee alors qu'aucun onglet Qandi
        n'est ouvert echoue, avec une phrase qui dit quoi faire. Depuis que les
        sessions vivent en base, « ouvert » veut dire « ouvert sur n'importe
        quelle instance, et depuis moins de trente jours » — ce qui est une
        gene bien plus rare.
        """
        session = self.session_de(utilisateur)
        return self.client(session) if session is not None else None
