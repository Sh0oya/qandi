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
