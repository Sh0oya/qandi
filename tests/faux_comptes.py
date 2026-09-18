"""Des comptes de test, poses sur la fausse base.

CE QUI EST DOUBLE ET CE QUI NE L'EST PAS. Seuls les points qui parlent
reellement au reseau sont remplaces, et ce sont les COUTURES du vrai code, pas
ses methodes publiques : `_inscrire_gotrue` (sign_up), `_entrer_gotrue`
(sign_in_with_password), `_rafraichir` (refresh_session), `_ouvrir_gotrue`
(la verification du mot de passe, un sign_in), `_poser_mot_de_passe` et
`_poser_courriel` (update_user), `_verifier_jeton` (verify_otp),
`_envoyer_reinitialisation` (reset_password_for_email),
`_renvoyer_confirmation` (resend), `client`, `resoudre_cle` et `_service`.
Tout le reste — `inscrire`, `entrer`, `oublier`, `reinitialiser`, `confirmer`,
`changer_mot_de_passe`, `changer_courriel`, `mot_de_passe_ok`, le magasin de
sessions et son compare-and-set, la relecture de la ligne a chaque requete, la
reservation du renouvellement, l'adoption d'un jeton renouvele ailleurs,
l'inactivite, la fermeture, la purge — est le vrai code de
`cvgen/app/comptes.py`, branche sur `MagasinBase` avec le client de service de
la fausse base. Un double qui reimplemente la logique qu'il pretend tester ne
teste rien : c'est ce que faisaient les anciens `inscrire` et `entrer` du
double, et « already registered » y avait sa propre phrase, differente du vrai
code.

POURQUOI `_rafraichir` ET NON `_renouveler`. L'ancien double remplacait
`_renouveler` en entier : la relecture avant l'appel reseau, la reservation et
l'ecriture conditionnelle ne s'executaient jamais en test, et compter les
appels a Supabase etait impossible. La couture est maintenant sur l'appel
seul ; `self.rafraichis` compte combien de fois il a eu lieu.

CE QUE GOTRUE FERAIT, IMITE AU PLUS PRES. `confirmation` (False par defaut)
dit si le projet exige la confirmation par courriel : a True, `sign_up` rend
un utilisateur sans session et l'entree refuse « Email not confirmed » tant
que le jeton `signup` n'est pas passe par `_verifier_jeton`. Une adresse deja
inscrite leve « User already registered » quand la confirmation est
desactivee, et rend un utilisateur factice sans session quand elle est active
— comme Supabase, qui masque alors l'existence du compte. Les jetons de lien
sont fabriques ici (`jetons`), et chaque envoi de courriel est note dans
`reinitialisations` ou `renvois`, sans qu'aucun courriel ne parte.

CHAQUE SESSION GOTRUE A SES JETONS, ET UN CHANGEMENT DE MOT DE PASSE REVOQUE
LES AUTRES. L'ancien double rendait le meme `refresh-<uid>` a chaque entree
et `_rafraichir` acceptait tout : le vrai code pouvait jeter la session qui
avait fait `update_user` et garder une ligne dont GoTrue venait de revoquer
le jeton, et la suite restait verte — la personne, elle, etait deconnectee
une heure plus tard (sonde contre la vraie instance : « Refresh Token Not
Found »). Ici chaque `sign_in`, `verify_otp` et `refresh` emet un jeton
distinct note dans `_emis` ; `_poser_mot_de_passe` met dans `revoques` tous
ceux de l'identite sauf celui du client qui fait l'appel ; `_rafraichir`
refuse un jeton revoque, comme GoTrue.
"""
from __future__ import annotations

import re
import secrets
import uuid
from types import SimpleNamespace

from supabase_auth.errors import AuthApiError

from cvgen.app.comptes import Comptes, MagasinBase, Session

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def _reponse(uid: str, courriel: str, session=None):
    """Ce que `parse_auth_response` rend : un utilisateur, et une session ou
    None."""
    return SimpleNamespace(user=SimpleNamespace(id=uid, email=courriel), session=session)


class _FauxGoTrue:
    """Le `.auth` d'un client anonyme qui porte une session : ce que
    `sign_out({"scope": "local"})` ferme, et ce que `get_session()` rend."""

    def __init__(self, journal: list, session) -> None:
        self._journal = journal
        self.session = session
        self.ferme = False

    def sign_out(self, options=None) -> None:
        self.ferme = True
        self._journal.append(("sign_out", (options or {}).get("scope", "global")))

    def get_session(self):
        return None if self.ferme else self.session


class _FauxClientGoTrue:
    def __init__(self, journal: list, courriel: str, session) -> None:
        self.auth = _FauxGoTrue(journal, session)
        self.courriel = courriel


class FauxComptes(Comptes):
    def __init__(self, config, base) -> None:
        # Le magasin est injecte : le vrai `MagasinBase`, mais dont le client
        # de service vient de la fausse base. Sans cette injection, le vrai
        # `__init__` construirait `base.service(config)` sur le .env reel.
        super().__init__(config, magasin=MagasinBase(base.service))
        self.faux = base
        self._identites: dict[str, tuple[str, str]] = {}   # courriel -> (uid, mdp)
        self.non_confirmees: set[str] = set()
        self.confirmation = False
        # token_hash -> (genre, courriel, nouvelle adresse ou None)
        self.jetons: dict[str, tuple[str, str, str | None]] = {}
        self.reinitialisations: list[str] = []
        self.renvois: list[str] = []
        self.gotrue: list[tuple] = []          # sign_out, update_user, verify…
        self.rafraichis = 0
        self._tours = 0
        self._emis: dict[str, set[str]] = {}   # uid -> jetons de rafraichissement emis
        self.revoques: set[str] = set()

    # ------------------------------------------------------------ outils

    def _uid_de(self, courriel: str) -> str | None:
        connu = self._identites.get(courriel)
        return connu[0] if connu else None

    def _session_neuve(self, uid: str, prefixe: str = "jwt"):
        """Une session GoTrue distincte a chaque ouverture, comme Supabase :
        les jetons portent l'uid (`_rafraichir` le relit) et un numero. Le
        prefixe (`jwt` a l'ouverture, `jwt2` au renouvellement) distingue
        aussi les jetons de deux instances qui comptent chacune de leur cote
        (`test_sessions`) : sans lui, le premier renouvellement de B rendrait
        le meme jeton que la premiere entree sur A."""
        self._tours += 1
        session = SimpleNamespace(access_token=f"{prefixe}-{uid}-{self._tours}",
                                  refresh_token=f"{prefixe.replace('jwt', 'refresh')}"
                                                f"-{uid}-{self._tours}",
                                  expires_in=3600)
        self._emis.setdefault(uid, set()).add(session.refresh_token)
        return session

    def jeton_pour(self, courriel: str, genre: str, nouveau: str | None = None) -> str:
        """Fabrique le `token_hash` que le courriel de Supabase porterait."""
        jeton = f"{genre}-" + secrets.token_urlsafe(18)
        self.jetons[jeton] = (genre, courriel, nouveau)
        return jeton

    # --------------------------------------------------------- l'inscription

    def _inscrire_gotrue(self, courriel: str, motdepasse: str):
        if courriel in self._identites:
            if self.confirmation:
                # Supabase masque l'existence du compte : un utilisateur
                # factice, sans session, sans erreur.
                return _reponse(str(uuid.uuid4()), courriel)
            raise AuthApiError("User already registered", 422, "user_already_exists")
        uid = str(uuid.uuid4())
        self._identites[courriel] = (uid, motdepasse)
        if self.confirmation:
            self.non_confirmees.add(courriel)
            self.jeton_pour(courriel, "signup")
            return _reponse(uid, courriel)
        return _reponse(uid, courriel, self._session_neuve(uid))

    def _renvoyer_confirmation(self, courriel: str) -> None:
        if courriel not in self.non_confirmees:
            raise AuthApiError("Email address already confirmed", 400, "email_exists")
        self.renvois.append(courriel)

    def _entrer_gotrue(self, courriel: str, motdepasse: str):
        connu = self._identites.get(courriel)
        if not connu or connu[1] != motdepasse:
            raise AuthApiError("Invalid login credentials", 400, "invalid_credentials")
        if courriel in self.non_confirmees:
            raise AuthApiError("Email not confirmed", 400, "email_not_confirmed")
        return _reponse(connu[0], courriel, self._session_neuve(connu[0]))

    # ------------------------------------------------- les liens des courriels

    def _verifier_jeton(self, token_hash: str, genre: str):
        connu = self.jetons.pop(token_hash, None)
        self.gotrue.append(("verify_otp", genre))
        if connu is None or connu[0] != genre:
            raise AuthApiError("Email link is invalid or has expired", 403, "otp_expired")
        _, courriel, nouveau = connu
        uid = self._uid_de(courriel)
        if uid is None:
            raise AuthApiError("Email link is invalid or has expired", 403, "otp_expired")
        if genre == "signup":
            self.non_confirmees.discard(courriel)
        if genre == "email_change" and nouveau:
            # L'adresse change chez GoTrue : le mot de passe suit l'identite.
            self._identites[nouveau] = self._identites.pop(courriel)
            courriel = nouveau
        # Le client et la reponse portent la MEME session : c'est sur elle
        # que `reinitialiser` fait `update_user`, puis qu'il ouvre la session.
        session = self._session_neuve(uid)
        return _FauxClientGoTrue(self.gotrue, courriel, session), _reponse(uid, courriel, session)

    def _envoyer_reinitialisation(self, courriel: str) -> None:
        if courriel not in self._identites:
            # Ce qu'une version de GoTrue repond pour une adresse inconnue ;
            # une autre repond 200 sans rien faire. Le vrai code doit rendre
            # la meme chose dans les deux cas : c'est le cas teste.
            raise AuthApiError("User not found", 404, "user_not_found")
        self.reinitialisations.append(courriel)
        self.jeton_pour(courriel, "recovery")

    # ------------------------------------------------------ le renouvellement

    def _rafraichir(self, rafraichir: str):
        """Le seul appel reseau du renouvellement. Rend une session Supabase
        neuve, avec un jeton qui tourne a chaque tour — ou None pour un jeton
        revoque (« Refresh Token Not Found »)."""
        self.rafraichis += 1
        if rafraichir in self.revoques:
            return None
        trouve = UUID.search(rafraichir or "")
        uid = trouve.group(0) if trouve else "inconnu"
        return self._session_neuve(uid, "jwt2")

    # LE CLIENT VIENT DE LA FAUSSE BASE, MAIS IL EST LIE AU MEME IDENTIFIANT
    # QUE LA SESSION : c'est ce lien-la qui est teste, pas la fabrication du
    # client. Le dissocier ferait passer les tests d'isolation pour de mauvaises
    # raisons.
    def client(self, session: Session):
        with self._verrou:
            if session._client is None:
                session._client = self.faux.client(session.utilisateur)
            return session._client

    # -------------------------------------------------------- mon compte

    def _ouvrir_gotrue(self, courriel: str, motdepasse: str):
        """Ce que Supabase repondrait a `sign_in_with_password` : un client qui
        porte la session, ou None."""
        connu = self._identites.get(courriel)
        if not (connu and motdepasse and connu[1] == motdepasse):
            return None
        return _FauxClientGoTrue(self.gotrue, courriel, self._session_neuve(connu[0]))

    def _poser_mot_de_passe(self, client, nouveau: str) -> None:
        """Ce que GoTrue fait sur `update_user({"password"})` : le mot de
        passe change, et toutes les sessions du compte sont revoquees SAUF
        celle du client qui fait l'appel."""
        uid, _ = self._identites[client.courriel]
        self._identites[client.courriel] = (uid, nouveau)
        self.gotrue.append(("update_user", "password"))
        self.revoques |= self._emis.get(uid, set()) - {client.auth.session.refresh_token}

    def _poser_courriel(self, client, nouveau: str) -> None:
        self.gotrue.append(("update_user", "email"))
        if nouveau in self._identites:
            raise AuthApiError("A user with this email address has already been registered",
                               422, "email_exists")
        self.jeton_pour(client.courriel, "email_change", nouveau)

    # ------------------------------------------------------- la suppression

    def _service(self):
        return self.faux.service()

    def effacer_compte(self, utilisateur: str) -> None:
        """Le vrai `effacer_compte` (validation, `delete_user`, fermeture), puis
        l'identite disparait : GoTrue ne connait plus ce compte."""
        super().effacer_compte(utilisateur)
        for courriel, (uid, _) in list(self._identites.items()):
            if uid == utilisateur:
                del self._identites[courriel]
                self.non_confirmees.discard(courriel)

    def resoudre_cle(self, cle: str) -> str | None:
        """Le seul endroit qui lit avec la cle de service : ici, la base entiere."""
        if not cle or not cle.startswith("qandi_"):
            return None
        from cvgen.app.comptes import _empreinte

        empreinte = _empreinte(cle)
        for ligne in self.faux.tables["profil"]:
            if ligne.get("cle_extension_empreinte") == empreinte:
                ligne["cle_extension_vue_le"] = "2026-08-31T00:00:00+00:00"
                return str(ligne["utilisateur"])
        return None
