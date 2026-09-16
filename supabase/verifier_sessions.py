"""Le magasin de sessions tient-il contre PostgREST ?

`verifier_application.py` prouve qu'une ligne `session` nait a l'entree et
meurt a la sortie. Il ne prouve PAS ce qui se passe entre les deux quand un
jeton approche de l'expiration : la reservation du renouvellement
(compare-and-set sur `renouvele_depuis`, ecrite avec un `or_` PostgREST), et
l'ecriture conditionnelle sur le jeton consomme — parce qu'un JWT neuf vit une
heure et qu'aucun parcours de deux minutes ne l'approche. Or c'est la que
deux instances se departageraient, et un `or_` mal ecrit rendrait la
reservation toujours gagnante, sans qu'aucun test en memoire le voie.

    python supabase/verifier_sessions.py

Compte jetable, cle de service, tout est efface a la fin. Rien n'est ecrit dans
les donnees de personne.
"""
from __future__ import annotations

import sys
import time
import uuid
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from cvgen.adapters import base                                              # noqa: E402
from cvgen.app.comptes import MagasinBase, RESERVATION_MAXIMALE, _empreinte, _iso  # noqa: E402
from cvgen.settings import load_config                                       # noqa: E402


def main() -> int:
    config = load_config()
    service = base.service(config)
    echecs = 0

    def verifier(quoi: str, condition: bool, detail: str = "") -> None:
        nonlocal echecs
        print(f"    {'ok  ' if condition else '!!  '} {quoi}" + (f"   ({detail})" if detail else ""))
        echecs += 0 if condition else 1

    cree = service.auth.admin.create_user({
        "email": f"essai-sessions-{uuid.uuid4().hex[:10]}@exemple.invalid",
        "password": uuid.uuid4().hex + "Aa1!", "email_confirm": True})
    uid = cree.user.id
    print(f"\n  locataire jetable : {uid[:8]}…\n")

    magasin = MagasinBase(lambda: service)
    empreinte = _empreinte("cookie-" + uuid.uuid4().hex)
    maintenant = time.time()
    try:
        magasin.ecrire({"empreinte": empreinte, "utilisateur": uid,
                        "courriel": "x@exemple.invalid",
                        "jeton": "jwt-1", "rafraichir": "refresh-1",
                        "expire_a": maintenant + 300, "vue_le": maintenant})
        ligne = magasin.lire(empreinte)
        verifier("la ligne se relit, horodatages convertis",
                 ligne is not None and abs(ligne["expire_a"] - (maintenant + 300)) < 1)

        print("\n  La reservation (compare-and-set sur `renouvele_depuis`) :")
        premiere = magasin.reserver_renouvellement(empreinte)
        verifier("le premier appelant obtient la ligne (representation rendue)",
                 premiere is not None and premiere["rafraichir"] == "refresh-1")
        seconde = magasin.reserver_renouvellement(empreinte)
        verifier("le second, dans les 60 s, n'obtient RIEN", seconde is None)

        # Une reservation abandonnee : on la vieillit a la main, sous la cle
        # de service, comme le ferait une instance morte pendant l'appel.
        ancienne = time.time() - RESERVATION_MAXIMALE - 5
        service.table("session").update({"renouvele_depuis": _iso(ancienne)}).eq(
            "empreinte", empreinte).execute()
        troisieme = magasin.reserver_renouvellement(empreinte)
        verifier("une reservation de plus de 60 s se reprend", troisieme is not None)

        print("\n  L'ecriture conditionnelle sur le jeton consomme :")
        perdue = magasin.renouveler(empreinte, "refresh-PERIME", "jwt-2", "refresh-2",
                                    maintenant + 3600)
        verifier("avec un ancien jeton qui n'est pas celui de la ligne : zero ligne, False",
                 perdue is False)
        verifier("et la ligne n'a pas bouge", magasin.lire(empreinte)["jeton"] == "jwt-1")
        gagnee = magasin.renouveler(empreinte, "refresh-1", "jwt-2", "refresh-2",
                                    maintenant + 3600)
        verifier("avec le bon ancien jeton : True", gagnee is True)
        apres = magasin.lire(empreinte)
        verifier("la ligne porte le jeton neuf et la reservation est effacee",
                 apres["jeton"] == "jwt-2" and apres["rafraichir"] == "refresh-2"
                 and apres["renouvele_depuis"] is None)

        print("\n  `liberer_reservation`, conditionnel lui aussi :")
        magasin.reserver_renouvellement(empreinte)
        magasin.liberer_reservation(empreinte, "refresh-AUTRE")
        verifier("avec un autre jeton : la reservation reste",
                 magasin.lire(empreinte)["renouvele_depuis"] is not None)
        magasin.liberer_reservation(empreinte, "refresh-2")
        verifier("avec le bon : elle part",
                 magasin.lire(empreinte)["renouvele_depuis"] is None)

        print("\n  `derniere_de` et `fermer_tout` :")
        verifier("derniere_de rend la ligne",
                 (magasin.derniere_de(uid) or {}).get("empreinte") == empreinte)
        magasin.fermer_tout(uid)
        verifier("fermer_tout l'efface", magasin.lire(empreinte) is None)
    finally:
        service.auth.admin.delete_user(uid)
        base.fermer(service)
        print(f"\n  locataire jetable efface : {uid[:8]}…")

    print("\n  " + ("Le compare-and-set tient contre PostgREST."
                    if not echecs else f"{echecs} ECHEC(S)."))
    return 1 if echecs else 0


if __name__ == "__main__":
    raise SystemExit(main())
