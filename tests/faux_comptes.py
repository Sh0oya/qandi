"""Des comptes de test, poses sur la fausse base.

CE QUI EST DOUBLE ET CE QUI NE L'EST PAS. Seuls les trois points qui parlent
reellement au reseau sont remplaces : `inscrire`, `entrer` et `_renouveler`.
Tout le reste — la duree de vie d'une session, le renouvellement anticipe, la
fermeture, l'emission et la resolution d'une cle d'extension — est le vrai code
de `cvgen/app/comptes.py`. Un double qui reimplemente la logique qu'il pretend
tester ne teste rien.
"""
from __future__ import annotations

import secrets
import time
import uuid

from cvgen.app.comptes import Comptes, CompteRefuse, MOT_DE_PASSE_MINIMUM, Session


class FauxComptes(Comptes):
    def __init__(self, config, base) -> None:
        super().__init__(config)
        self.faux = base
        self._identites: dict[str, tuple[str, str]] = {}   # courriel -> (uid, mdp)

    # --------------------------------------------------------- l'inscription

    def inscrire(self, courriel: str, motdepasse: str) -> Session:
        courriel = (courriel or "").strip().lower()
        if not courriel or "@" not in courriel:
            raise CompteRefuse("il manque une adresse courriel valide")
        if len(motdepasse or "") < MOT_DE_PASSE_MINIMUM:
            raise CompteRefuse(
                f"choisis un mot de passe d'au moins {MOT_DE_PASSE_MINIMUM} caracteres")
        if courriel in self._identites:
            raise CompteRefuse("un compte existe deja avec cette adresse")
        self._identites[courriel] = (str(uuid.uuid4()), motdepasse)
        return self.entrer(courriel, motdepasse)

    def entrer(self, courriel: str, motdepasse: str) -> Session:
        courriel = (courriel or "").strip().lower()
        connu = self._identites.get(courriel)
        if not connu or connu[1] != motdepasse:
            raise CompteRefuse("adresse ou mot de passe incorrect")
        session = Session(
            id=secrets.token_urlsafe(32), utilisateur=connu[0], courriel=courriel,
            jeton="jwt-" + connu[0], rafraichir="refresh-" + connu[0],
            expire_a=time.time() + 3600, vue_le=time.time(),
        )
        with self._verrou:
            self._sessions[session.id] = session
        self.assurer_profil(session)
        return session

    def _renouveler(self, session: Session) -> bool:
        session.expire_a = time.time() + 3600
        return True

    # LE CLIENT VIENT DE LA FAUSSE BASE, MAIS IL EST LIE AU MEME IDENTIFIANT
    # QUE LA SESSION : c'est ce lien-la qui est teste, pas la fabrication du
    # client. Le dissocier ferait passer les tests d'isolation pour de mauvaises
    # raisons.
    def client(self, session: Session):
        with self._verrou:
            if session._client is None:
                session._client = self.faux.client(session.utilisateur)
            return session._client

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
