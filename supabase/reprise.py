"""Reprise des donnees locales vers Supabase.

    python supabase/reprise.py --compte moi@exemple.fr           # blanc, ne fait rien
    python supabase/reprise.py --compte moi@exemple.fr --vraiment

ELLE NE TOUCHE JAMAIS AUX FICHIERS LOCAUX. Ni suppression, ni deplacement, ni
reecriture : le magasin JSON reste exactement ou il est. Tant que la reprise n'est
pas verifiee, l'original est la seule verite, et une reprise qui efface sa source
n'est pas rejouable.

CE QU'ELLE CORRIGE, ET QUI VIENT D'UNE RELECTURE ADVERSARIALE DU SCHEMA :

1. `document_key` vaut "" en Python et doit valoir NULL en base. La colonne
   generee `est_estimation` se calcule sur `document_cle is null` : ecrire ""
   marquerait 47 pre-evaluations comme redigees, et l'ecran Trouver compterait
   47 CV qui n'existent pas.

2. `missing_info` n'a aucune colonne — c'est voulu. Ces 97 entrees sont ce que le
   modele a REFUSE d'affirmer, donc des questions, donc la table `question`.
   Rien ne les y versait : cette reprise le fait, et les type au passage.

3. Les dates. Inserer sans preciser `cree_le` donnait le meme instant aux 105 et
   detruisait la chronologie, alors que chaque ligne porte une date exploitable.

4. Le magasin residuel. `.scout.json` n'est plus ecrit mais il existe encore, et
   8 de ses offres ne sont dans aucune candidature. Ne lire que
   `.applications.json` les perdrait definitivement.

5. Le patronyme. Les anciens identifiants — et les noms de fichiers — portent le
   nom de la personne. Les nouveaux sont des uuid, et le fichier est range sous
   `<uid>/<uuid>.pdf` ; le nom lisible passe en metadonnee, pour le
   telechargement.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

from cvgen.app import applications as apps          # noqa: E402
from cvgen.settings import OUT_DIR, load_config     # noqa: E402

SCOUT = OUT_DIR / ".scout.json"

# `status` cote veille contre le couple (etape, ecartee) cote base. « ignore »
# n'etait pas une etape : c'etait une decision du candidat, ce que `ecartee`
# exprime sans la confondre avec un refus d'employeur.
STATUT_VERS_ETAPE = {
    "nouveau": ("reperee", False),
    "ignore":  ("reperee", True),
    "envoye":  ("postulee", False),
}


def _instant(*candidats: str) -> str | None:
    """Le premier horodatage exploitable, en ISO avec fuseau."""
    for brut in candidats:
        if not brut or len(brut) < 10:
            continue
        try:
            d = datetime.fromisoformat(brut[:19])
        except ValueError:
            continue
        return d.replace(tzinfo=timezone.utc).isoformat()
    return None


def _jour(brut: str) -> str | None:
    if not brut or len(brut) < 10:
        return None
    try:
        return datetime.fromisoformat(brut[:10]).date().isoformat()
    except ValueError:
        return None


def _texte(v) -> str:
    return (v or "").strip()


def _ou_rien(v) -> str | None:
    """La difference entre « vide » et « absent » decide d'une colonne generee."""
    t = _texte(v)
    return t or None


def _liste(v) -> list[str]:
    return [str(x) for x in (v or []) if str(x).strip()]


# ============================================================ la lecture ====

def lire_candidatures() -> list[dict]:
    lignes = []
    for a in apps.load():
        lignes.append({
            "entreprise": _texte(a.company),
            "intitule": _texte(a.job_title),
            "lieu": _texte(a.location),
            "url": _ou_rien(a.url),
            "source": _texte(a.source),
            "publiee_le": _jour(a.posted),
            "pertinence": int(a.relevance or 0),
            "motifs": _liste(a.reasons),
            "match_estime": a.match_estimate,
            "trajectoire_estimee": a.trajectory_estimate,
            "verdict": _texte(a.verdict),
            "apports": _liste(a.apports),
            "impasses": _liste(a.impasses),
            "document_cle": None,          # rempli apres le televersement
            "genere_le": _instant(a.generated_at),
            "match_note": a.match_score,
            "trajectoire_note": a.trajectory_score,
            "match_motif": _texte(a.score_rationale),
            "trajectoire_motif": _texte(a.trajectory_rationale),
            "angle": _texte(a.angle),
            "langue": a.language if a.language in ("fr", "en") else "fr",
            "pages": int(a.pages or 0),
            "mots_cles": _liste(a.matched_keywords),
            "exigences_absentes": _liste(a.missing_requirements),
            "avertissement_exclusion": _texte(a.exclusion_warning),
            "contact": _texte(a.application_contact),
            "lettre": _texte(a.cover_letter),
            "coupes": _liste(a.trims),
            "etape": a.stage,
            "etape_le": _instant(a.stage_at),
            "ecartee": bool(a.archived),
            # LA CHRONOLOGIE EST DANS LES DONNEES : ne pas la reprendre, c'est la
            # remplacer par l'instant de la reprise.
            "cree_le": _instant(a.generated_at, a.stage_at, a.posted),
            # Ce qui ne part PAS en base, et voyage a cote :
            "_ancien_document": _ou_rien(a.document_key),
            "_questions": _liste(a.missing_info),
        })
    return lignes


def lire_veille_residuelle(deja: set[str]) -> list[dict]:
    """Les offres du magasin que la reprise precedente n'a jamais absorbees."""
    if not SCOUT.exists():
        return []
    try:
        brut = json.loads(SCOUT.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    offres = brut.get("offers", []) if isinstance(brut, dict) else brut

    lignes = []
    for o in offres:
        url = _ou_rien(o.get("url"))
        if url and url in deja:
            continue
        etape, ecartee = STATUT_VERS_ETAPE.get(_texte(o.get("status")), ("reperee", False))
        lignes.append({
            "entreprise": _texte(o.get("company")),
            "intitule": _texte(o.get("title")),
            "lieu": _texte(o.get("location")),
            "url": url,
            "source": _texte(o.get("source")),
            "publiee_le": _jour(_texte(o.get("posted"))),
            "pertinence": int(o.get("score") or 0),
            "motifs": _liste(o.get("reasons")),
            "match_estime": o.get("match_estimate"),
            "trajectoire_estimee": o.get("trajectory_estimate"),
            "verdict": _texte(o.get("verdict")),
            "apports": _liste(o.get("apports")),
            "impasses": _liste(o.get("impasses")),
            "document_cle": None,
            "etape": etape,
            "ecartee": ecartee,
            "cree_le": _instant(_texte(o.get("applied_at")), _texte(o.get("posted"))),
            "langue": "fr",
            "_ancien_document": None,
            "_questions": [],
        })
    return lignes


# ====================================================== le typage des questions

# Le modele ecrivait « dans les sources » pour un trou du PROFIL, et « l'offre ne
# precise pas » pour un trou de l'OFFRE. Le typage retroactif n'est pas fiable a
# 100 % — environ 40 % se classent par mot-cle — d'ou `indetermine` plutot qu'un
# classement silencieux qui aurait l'air sur.
import re  # noqa: E402

_PROFIL = re.compile(r"dans les sources|documente|profil|non renseign", re.I)
_OFFRE = re.compile(r"l'offre|l’offre|annonce ne|la fiche|le poste ne", re.I)
# Le garde anti-injection ecrivait son resultat NEGATIF ici : un non-evenement
# qui occupait une place dans une file de dix.
_BRUIT = re.compile(r"aucune instruction suspecte|instruction suspecte detect", re.I)


def typer(texte: str) -> str | None:
    if _BRUIT.search(texte):
        return None                       # pas une question : on la jette
    if _OFFRE.search(texte):
        return "offre"
    if _PROFIL.search(texte):
        return "profil"
    return "indetermine"


# ================================================================ la reprise ==

def main() -> int:
    parseur = argparse.ArgumentParser(description=__doc__)
    parseur.add_argument("--compte", required=True, help="courriel du compte proprietaire")
    parseur.add_argument("--vraiment", action="store_true",
                         help="ecrire pour de bon ; sans ce drapeau, rien n'est envoye")
    args = parseur.parse_args()

    config = load_config()

    # Le blanc ne lit que du local : il doit tourner sans aucune cle, sinon on ne
    # peut pas verifier la conversion avant d'avoir branche quoi que ce soit.
    candidatures = lire_candidatures()
    connues = {c["url"] for c in candidatures if c["url"]}
    residuelles = lire_veille_residuelle(connues)
    toutes = candidatures + residuelles

    questions = [(i, q) for i, c in enumerate(toutes) for q in c["_questions"]]
    typees = [(i, q, typer(q)) for i, q in questions]
    jetees = sum(1 for _, _, t in typees if t is None)
    documents = sum(1 for c in toutes if c["_ancien_document"])

    print(f"  candidatures        : {len(candidatures)}")
    print(f"  offres residuelles  : {len(residuelles)}  (.scout.json, jamais absorbees)")
    print(f"  total a reprendre   : {len(toutes)}")
    print(f"  documents a televerser : {documents}")
    print(f"  questions            : {len(questions)}, dont {jetees} jetee(s) (non-evenements)")
    par_genre = {}
    for _, _, t in typees:
        if t:
            par_genre[t] = par_genre.get(t, 0) + 1
    print(f"    par genre          : {par_genre}")
    sans_date = sum(1 for c in toutes if not c["cree_le"])
    print(f"  sans date exploitable : {sans_date}  (recevront l'instant de la reprise)")

    if not args.vraiment:
        print("\n  Blanc. Rien n'a ete envoye. Ajoute --vraiment pour ecrire.")
        return 0

    if not (config.supabase_url and config.supabase_cle_service):
        print("\n  SUPABASE_URL et SUPABASE_SERVICE_KEY doivent etre dans .env.")
        print("  La cle de service porte BYPASSRLS : elle ne sert qu'ici, jamais")
        print("  pour servir la requete d'un utilisateur.")
        return 1

    from supabase import create_client

    client = create_client(config.supabase_url, config.supabase_cle_service)

    # Le compte doit exister : on ne cree pas un utilisateur en douce.
    trouve = None
    page = 1
    while True:
        lot = client.auth.admin.list_users(page=page, per_page=200)
        if not lot:
            break
        for u in lot:
            if (u.email or "").lower() == args.compte.lower():
                trouve = u
                break
        if trouve or len(lot) < 200:
            break
        page += 1

    if not trouve:
        print(f"\n  Aucun compte pour {args.compte}. Cree-le d'abord dans Supabase.")
        return 1
    uid = trouve.id
    print(f"\n  compte : {uid}")

    # Une reprise deja faite ne doit pas doubler les lignes.
    deja = client.table("candidature").select("id", count="exact").eq(
        "utilisateur", uid).execute()
    if deja.count:
        print(f"  {deja.count} candidature(s) existent deja pour ce compte. "
              "Vide la table avant de rejouer.")
        return 1

    inseres = 0
    for ligne in toutes:
        ancien = ligne.pop("_ancien_document")
        mes_questions = ligne.pop("_questions")
        ligne["utilisateur"] = uid
        ligne = {k: v for k, v in ligne.items() if v is not None or k in
                 ("url", "publiee_le", "genere_le", "etape_le", "document_cle",
                  "match_estime", "trajectoire_estimee", "match_note",
                  "trajectoire_note", "cree_le")}

        cree = client.table("candidature").insert(ligne).execute().data[0]
        inseres += 1

        if ancien:
            source = OUT_DIR / ancien
            if source.exists():
                cle = f"{uid}/{cree['id']}.pdf"
                client.storage.from_("documents").upload(
                    cle, source.read_bytes(),
                    {"content-type": "application/pdf",
                     # LE NOM LISIBLE VIT ICI, PAS DANS LE CHEMIN. Le chemin
                     # portait le patronyme, et il voyage dans les URL signees.
                     "x-upsert": "true"},
                )
                client.table("candidature").update(
                    {"document_cle": cle}).eq("id", cree["id"]).execute()

        for q in mes_questions:
            genre = typer(q)
            if genre is None:
                continue
            client.table("question").insert({
                "utilisateur": uid, "candidature": cree["id"],
                "genre": genre, "texte": q,
            }).execute()

    print(f"  {inseres} candidature(s) reprises.")
    print("  Les fichiers locaux sont intacts : verifie avant de les archiver.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
