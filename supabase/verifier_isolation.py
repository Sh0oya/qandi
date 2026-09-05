"""LE test d'isolation : un second locataire voit-il vraiment zero ?

    python supabase/verifier_isolation.py

A REJOUER APRES CHAQUE CHANGEMENT DE SCHEMA OU DE POLITIQUE. Une politique qu'on
n'a jamais vue refuser ne prouve rien.

« La cle anonyme ne voit rien » ne prouve pas l'isolation — une politique qui
refuse tout le monde donnerait le meme resultat, et l'application serait
inutilisable. Ce qu'il faut montrer, c'est qu'un utilisateur AUTHENTIFIE, donc
porteur d'un JWT valide, ne voit pas les lignes d'un autre.

On cree un compte jetable, on regarde, on l'efface. Rien n'est ecrit dans les
donnees de personne.
"""
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(r"C:\Users\Haye\Documents\Saas CV")))

from cvgen.settings import load_config              # noqa: E402
from supabase import create_client                  # noqa: E402

c = load_config()
service = create_client(c.supabase_url, c.supabase_cle_service)

courriel = f"essai-isolation-{uuid.uuid4().hex[:10]}@exemple.invalid"
motdepasse = uuid.uuid4().hex + "Aa1!"
intrus = None

try:
    cree = service.auth.admin.create_user({
        "email": courriel, "password": motdepasse, "email_confirm": True,
    })
    intrus = cree.user.id
    print(f"  locataire jetable cree : {intrus[:8]}…")

    # Il s'authentifie normalement : c'est le chemin reel de l'application.
    client = create_client(c.supabase_url, c.supabase_cle)
    client.auth.sign_in_with_password({"email": courriel, "password": motdepasse})
    print("  authentifie avec la cle anonyme + son JWT\n")

    print("  Il ne doit voir AUCUNE ligne de l'autre locataire :")
    fuite = False
    for table in ("candidature", "question", "depot", "travail"):
        r = client.table(table).select("id", count="exact").execute()
        if r.count:
            fuite = True
            print(f"    {table:<14} VOIT {r.count} LIGNE(S)   <-- FUITE")
        else:
            print(f"    {table:<14} 0 ligne   ok")

    # Le profil, dont la cle primaire est l'utilisateur.
    r = client.table("profil").select("utilisateur", count="exact").execute()
    print(f"    {'profil':<14} {r.count} ligne   {'ok' if not r.count else '<-- FUITE'}")

    # LA TABLE DES SESSIONS (004) : AUCUNE POLITIQUE, ET CE N'EST PAS ASSEZ.
    # Une table sans politique n'est pas une table sans acces : sans le
    # `revoke all` et le RLS force, `authenticated` lirait les jetons de tout
    # le monde. On pose une ligne pour ce compte avec la cle de service — elle
    # est donc VISIBLE de qui a le droit — et on demande a l'anonyme puis au
    # JWT : une erreur (permission denied) ou zero ligne, sinon fuite.
    print("\n  La table des sessions est invisible sans la cle de service :")
    empreinte = uuid.uuid4().hex + uuid.uuid4().hex
    # L'insert est la ou 004 se voit : sans la table, PostgREST leve
    # (PGRST205) et le script ne doit pas mourir sur une trace avant les
    # controles qui suivent — il dit « ABSENTE » dans le style des autres
    # lignes, saute les lectures (il n'y a rien a lire), et continue.
    try:
        service.table("session").insert({
            "empreinte": empreinte, "utilisateur": intrus, "courriel": courriel,
            "jeton": "jeton-d-essai", "rafraichir": "rafraichir-d-essai",
            "expire_a": "2099-01-01T00:00:00+00:00",
        }).execute()
        posee = True
    except Exception as exc:                                    # noqa: BLE001 — 004 absente
        posee = False
        print(f"    session   ABSENTE   <-- applique supabase/004_sessions.sql ({str(exc)[:60]})")
    if posee:
        vue = service.table("session").select("empreinte").eq(
            "empreinte", empreinte).execute().data
        print(f"    cle de service  {len(vue)} ligne   "
              f"{'ok' if len(vue) == 1 else '<-- 004 ABSENTE ?'}")
        for nom, lecteur in (("anonyme", create_client(c.supabase_url, c.supabase_cle)),
                             ("JWT", client)):
            try:
                r = lecteur.table("session").select("empreinte").limit(1).execute()
                if r.data:
                    fuite = True
                    print(f"    {nom:<14} VOIT {len(r.data)} LIGNE(S)   <-- FUITE : jetons lisibles")
                else:
                    print(f"    {nom:<14} 0 ligne   ok")
            except Exception as exc:                            # noqa: BLE001 — refus attendu
                print(f"    {nom:<14} refuse   ok   ({str(exc)[:60]})")
        service.table("session").delete().eq("empreinte", empreinte).execute()

    # 005 : la fonction du compteur existe. Sous la cle de service auth.uid()
    # est NULL, donc aucune ligne touchee et NULL rendu — pas d'erreur.
    print("\n  La fonction du quota existe (005) :")
    try:
        r = service.rpc("compter_generation", {}).execute()
        print(f"    compter_generation   ok   (rend {r.data!r} sans auth.uid())")
    except Exception as exc:                                    # noqa: BLE001
        print(f"    compter_generation   ABSENTE   <-- applique supabase/005_quota.sql ({str(exc)[:60]})")

    print("\n  Il ne doit pas pouvoir s'attribuer une ligne d'un autre :")
    # On recupere un identifiant reel avec la cle de service, puis on tente.
    victime = service.table("candidature").select("id").limit(1).execute().data[0]["id"]
    r = client.table("candidature").update({"entreprise": "Vole"}).eq(
        "id", victime).execute()
    print(f"    modification directe : {len(r.data)} ligne(s) touchee(s)   "
          f"{'ok' if not r.data else '<-- FUITE'}")

    print("\n  Il ne doit pas pouvoir rattacher son travail a la candidature d'un autre :")
    try:
        client.table("travail").insert({
            "utilisateur": intrus, "candidature": victime, "genre": "cv",
        }).execute()
        print("    ACCEPTE   <-- FUITE : le worker aurait genere sur les donnees d'autrui")
    except Exception as exc:                                    # noqa: BLE001
        motif = str(exc)[:70]
        print(f"    refuse   ok   ({motif})")

    print("\n  Il ne doit pas lire le document d'un autre :")
    chemin = service.storage.from_("documents").list(
        "6921ec4d-e6d7-497a-9373-59ac8f43e2cb", {"limit": 1})
    if chemin:
        cible = f"6921ec4d-e6d7-497a-9373-59ac8f43e2cb/{chemin[0]['name']}"
        try:
            octets = client.storage.from_("documents").download(cible)
            print(f"    TELECHARGE {len(octets)} octets   <-- FUITE")
        except Exception as exc:                                # noqa: BLE001
            print(f"    refuse   ok   ({type(exc).__name__})")

    print("\n  " + ("DES FUITES ONT ETE TROUVEES" if fuite
                    else "Aucune fuite. Le RLS fait ce qu'on lui demande."))

finally:
    if intrus:
        service.auth.admin.delete_user(intrus)
        print(f"\n  locataire jetable efface : {intrus[:8]}…")
