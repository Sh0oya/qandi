"""Des comptes de test, poses sur la fausse base.

CE QUI EST DOUBLE ET CE QUI NE L'EST PAS. Seuls les points qui parlent
reellement au reseau sont remplaces : `inscrire`, `entrer`, `_rafraichir` (le
seul appel a Supabase du renouvellement), `client`, `resoudre_cle`,
`mot_de_passe_ok` (un `sign_in_with_password` en vrai) et `_service` (le
client de service, pour `effacer_compte` — qui reste le vrai code). Tout le
reste — le magasin de sessions et son compare-and-set, la relecture de la ligne
a chaque requete, la reservation du renouvellement, l'adoption d'un jeton
renouvele ailleurs, l'inactivite, la fermeture, la purge — est le vrai code de
`cvgen/app/comptes.py`, branche sur `MagasinBase` avec le client de service de
la fausse base. Un double qui reimplemente la logique qu'il pretend tester ne
teste rien.

POURQUOI `_rafraichir` ET NON `_renouveler`. L'ancien double remplacait
`_renouveler` en entier : la relecture avant l'appel reseau, la reservation et
l'ecriture conditionnelle ne s'executaient jamais en test, et compter les
appels a Supabase etait impossible. La couture est maintenant sur l'appel
seul ; `self.rafraichis` compte combien de fois il a eu lieu.
"""
from __future__ import annotations

import re
import secrets
import time
import uuid
from types import SimpleNamespace

from cvgen.app.comptes import (Comptes, CompteRefuse, MOT_DE_PASSE_MINIMUM,
                               MagasinBase, Session)

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


class FauxComptes(Comptes):
    def __init__(self, config, base) -> None:
        # Le magasin est injecte : le vrai `MagasinBase`, mais dont le client
        # de service vient de la fausse base. Sans cette injection, le vrai
        # `__init__` construirait `base.service(config)` sur le .env reel.
        super().__init__(config, magasin=MagasinBase(base.service))
        self.faux = base
        self._identites: dict[str, tuple[str, str]] = {}   # courriel -> (uid, mdp)
        self.rafraichis = 0
        self._tours = 0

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
        # Par le magasin, comme `_ouvrir` : jamais dans `_sessions` en direct.
        self._enregistrer(session)
        self.assurer_profil(session)
        return session

    # ------------------------------------------------------ le renouvellement

    def _rafraichir(self, rafraichir: str):
        """Le seul appel reseau du renouvellement. Rend une session Supabase
        neuve, avec un jeton qui tourne a chaque tour."""
        self.rafraichis += 1
        self._tours += 1
        trouve = UUID.search(rafraichir or "")
        uid = trouve.group(0) if trouve else "inconnu"
        return SimpleNamespace(
            access_token=f"jwt2-{uid}-{self._tours}",
            refresh_token=f"refresh2-{uid}-{self._tours}",
            expires_in=3600,
        )

    # LE CLIENT VIENT DE LA FAUSSE BASE, MAIS IL EST LIE AU MEME IDENTIFIANT
    # QUE LA SESSION : c'est ce lien-la qui est teste, pas la fabrication du
    # client. Le dissocier ferait passer les tests d'isolation pour de mauvaises
    # raisons.
    def client(self, session: Session):
        with self._verrou:
            if session._client is None:
                session._client = self.faux.client(session.utilisateur)
            return session._client

    # ------------------------------------------------------- la suppression

    def mot_de_passe_ok(self, session: Session, motdepasse: str) -> bool:
        """Ce que Supabase repondrait a `sign_in_with_password` : le courriel
        vient de la SESSION, comme dans le vrai code."""
        connu = self._identites.get(session.courriel)
        return bool(connu and motdepasse and connu[1] == motdepasse)

    def _service(self):
        return self.faux.service()

    def effacer_compte(self, utilisateur: str) -> None:
        """Le vrai `effacer_compte` (validation, `delete_user`, fermeture), puis
        l'identite disparait : GoTrue ne connait plus ce compte."""
        super().effacer_compte(utilisateur)
        for courriel, (uid, _) in list(self._identites.items()):
            if uid == utilisateur:
                del self._identites[courriel]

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
