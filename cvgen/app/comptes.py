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
meurt quand on le retire du dictionnaire. On paie donc le seul defaut de l'etat
en memoire — un redemarrage deconnecte tout le monde — et c'est un prix honnete
tant qu'il y a un processus. Le jour ou il y en aura deux, ce dictionnaire
devient une table, et rien d'autre ne bouge.

CE QUE LA SESSION TIENT VRAIMENT. Pas le droit d'acces : le droit vit dans le
JWT, et le JWT est verifie par Supabase, pas par nous. La session tient de quoi
en obtenir un valide — et l'identite qu'elle porte vient de la reponse
d'authentification elle-meme, jamais d'un jeton decode sur parole.
"""
from __future__ import annotations

import hashlib
import secrets
import threading
import time
from dataclasses import dataclass, field

from supabase import Client
from supabase_auth.errors import AuthApiError, AuthError

from cvgen.adapters import base
from cvgen.settings import Config

# Le jeton d'acces Supabase vit une heure. On le renouvelle avant la fin plutot
# qu'apres l'echec : une generation qui dure six minutes ne doit pas mourir a la
# cinquieme parce que le jeton a expire pendant qu'elle travaillait.
MARGE_AVANT_EXPIRATION = 10 * 60

# Une session inactive tombe. La duree est courte parce que le cookie survit a
# la fermeture de l'onglet : c'est elle, et non le navigateur, qui decide.
DUREE_SESSION = 30 * 24 * 3600

MOT_DE_PASSE_MINIMUM = 10


class CompteRefuse(RuntimeError):
    """Porte une phrase destinee a l'utilisateur, en francais, deja lisible."""


@dataclass
class Session:
    """Une personne connectee, et de quoi parler a la base en son nom."""

    id: str
    utilisateur: str
    courriel: str
    jeton: str
    rafraichir: str
    expire_a: float
    vue_le: float
    _client: Client | None = field(default=None, repr=False)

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
    """
    brut = str(getattr(exc, "message", "") or exc).lower()
    if "invalid login" in brut or "invalid credentials" in brut:
        return "adresse ou mot de passe incorrect"
    if "already registered" in brut or "already been registered" in brut:
        return "un compte existe deja avec cette adresse"
    if "password" in brut and ("short" in brut or "weak" in brut or "least" in brut):
        return f"mot de passe trop court : {MOT_DE_PASSE_MINIMUM} caracteres au minimum"
    if "email" in brut and "invalid" in brut:
        return "cette adresse ne ressemble pas a une adresse courriel"
    if "rate limit" in brut or "too many" in brut:
        return "trop de tentatives, reessaie dans quelques minutes"
    if "confirm" in brut:
        return ("compte cree : ouvre le courriel de confirmation avant "
                "de te connecter")
    return "la connexion a echoue"


class Comptes:
    """Le magasin de sessions. Un seul par processus, cree dans `web/app.py`."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self._sessions: dict[str, Session] = {}
        self._verrou = threading.RLock()

    # ----------------------------------------------------------- s'inscrire

    def inscrire(self, courriel: str, motdepasse: str) -> Session:
        courriel = (courriel or "").strip().lower()
        if not courriel or "@" not in courriel:
            raise CompteRefuse("il manque une adresse courriel valide")
        if len(motdepasse or "") < MOT_DE_PASSE_MINIMUM:
            raise CompteRefuse(
                f"choisis un mot de passe d'au moins {MOT_DE_PASSE_MINIMUM} caracteres")

        client = base.anonyme(self.config)
        try:
            reponse = client.auth.sign_up({"email": courriel, "password": motdepasse})
        except (AuthApiError, AuthError) as exc:
            raise CompteRefuse(_message(exc)) from exc
        finally:
            base.fermer(client)

        # SANS SESSION, LE COMPTE EXISTE MAIS LA PERSONNE N'ENTRE PAS. C'est le
        # cas quand la confirmation par courriel est active sur le projet. Le
        # dire franchement vaut mieux qu'un 500 ou qu'une page blanche.
        if reponse.session is None or reponse.user is None:
            raise CompteRefuse(
                "compte cree. Ouvre le courriel de confirmation, puis reviens te connecter.")
        return self._ouvrir(reponse)

    # -------------------------------------------------------------- entrer

    def entrer(self, courriel: str, motdepasse: str) -> Session:
        courriel = (courriel or "").strip().lower()
        if not courriel or not motdepasse:
            raise CompteRefuse("adresse ou mot de passe incorrect")

        client = base.anonyme(self.config)
        try:
            reponse = client.auth.sign_in_with_password(
                {"email": courriel, "password": motdepasse})
        except (AuthApiError, AuthError) as exc:
            raise CompteRefuse(_message(exc)) from exc
        finally:
            base.fermer(client)

        if reponse.session is None or reponse.user is None:
            raise CompteRefuse("adresse ou mot de passe incorrect")
        return self._ouvrir(reponse)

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
        with self._verrou:
            self._sessions[session.id] = session
        self.assurer_profil(session)
        return session

    # ------------------------------------------------------------- reprendre

    def reprendre(self, identifiant: str | None) -> Session | None:
        """Retrouve une session et garantit que son jeton est encore bon.

        Rend None plutot que de lever : une session absente n'est pas une
        erreur, c'est quelqu'un qui n'est pas connecte.
        """
        if not identifiant:
            return None
        with self._verrou:
            session = self._sessions.get(identifiant)
            if session is None:
                return None
            if time.time() - session.vue_le > DUREE_SESSION:
                self._fermer(session)
                return None
            session.vue_le = time.time()

        if session.expire_a - time.time() < MARGE_AVANT_EXPIRATION:
            if not self._renouveler(session):
                return None
        return session

    def _renouveler(self, session: Session) -> bool:
        client = base.anonyme(self.config)
        try:
            reponse = client.auth.refresh_session(session.rafraichir)
        except (AuthApiError, AuthError):
            # Le jeton de rafraichissement est mort : mot de passe change,
            # session revoquee, compte supprime. On sort la personne proprement.
            with self._verrou:
                self._fermer(session)
            return False
        finally:
            base.fermer(client)

        if reponse.session is None:
            with self._verrou:
                self._fermer(session)
            return False

        with self._verrou:
            session.jeton = reponse.session.access_token
            # LE JETON DE RAFRAICHISSEMENT TOURNE A CHAQUE USAGE. Ne pas
            # reecrire le nouveau, c'est garder un jeton deja consomme : le
            # renouvellement suivant echoue, et la personne est deconnectee au
            # bout d'une heure sans qu'on comprenne pourquoi.
            session.rafraichir = reponse.session.refresh_token or session.rafraichir
            session.expire_a = time.time() + int(reponse.session.expires_in or 3600)
            base.fermer(session._client)
            session._client = None          # il porte l'ancien jeton dans son en-tete
        return True

    # ---------------------------------------------------------------- sortir

    def sortir(self, identifiant: str | None) -> None:
        if not identifiant:
            return
        with self._verrou:
            session = self._sessions.get(identifiant)
            if session is not None:
                self._fermer(session)

    def _fermer(self, session: Session) -> None:
        """Appele sous verrou. Retire la session et rend ses sockets."""
        self._sessions.pop(session.id, None)
        base.fermer(session._client)
        session._client = None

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

        C'EST LE SEUL ENDROIT QUI A BESOIN DE LA CLE DE SERVICE POUR LIRE. Une
        extension n'a pas de JWT : elle presente une cle, et il faut savoir a
        qui elle appartient AVANT de pouvoir agir en son nom. La lecture est
        donc faite avec BYPASSRLS, sur une seule colonne indexee, et elle ne
        rend qu'un identifiant.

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

    def actives(self) -> int:
        with self._verrou:
            return len(self._sessions)

    def session_de(self, utilisateur: str) -> Session | None:
        with self._verrou:
            for session in self._sessions.values():
                if session.utilisateur == utilisateur:
                    return session
        return None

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
        n'est ouvert echoue, avec une phrase qui dit quoi faire. C'est une gene
        connue, ecrite au backlog, et de loin preferable a l'inverse.
        """
        session = self.session_de(utilisateur)
        if session is None:
            return None
        vivante = self.reprendre(session.id)
        return self.client(vivante) if vivante is not None else None
