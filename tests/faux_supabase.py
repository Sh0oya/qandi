"""Une fausse Supabase, EN MEMOIRE ET QUI APPLIQUE LE RLS.

Ce double n'existe pas pour rendre les tests rapides — il existe pour qu'ils
prouvent quelque chose. Un faux permissif, qui rendrait tout ce qu'on lui
demande, laisserait passer exactement le defaut qu'on cherche : une requete
ecrite sans filtre de proprietaire. Elle marcherait en test, et rendrait les
donnees de tout le monde en production, ou le vrai RLS n'est pas la pour
corriger le code mais pour le rattraper.

Ici, chaque client porte un utilisateur, et le magasin applique les memes regles
que les vingt politiques de `001_socle.sql` :

    select      ne rend que les lignes dont `utilisateur` est l'appelant
    insert      refuse une ligne dont `utilisateur` n'est pas l'appelant
    update      ne touche que les lignes de l'appelant, et refuse de changer
                leur proprietaire (le WITH CHECK du schema)
    delete      idem
    stockage    refuse tout objet dont le premier segment n'est pas l'appelant,
                les sauts de repertoire et les chemins absolus compris

Ce n'est pas Postgres : il n'y a ni contrainte, ni type, ni cle etrangere
composite. Ce que ce double couvre, c'est le comportement de `cvgen/app` et
`cvgen/web` face a une base qui isole. Les contraintes, elles, sont verifiees
contre la vraie base par `supabase/verifier_isolation.py`.
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone


class RefusRLS(RuntimeError):
    """Ce que rend PostgREST quand une politique refuse une ecriture."""


def _maintenant() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class FausseBase:
    """Le serveur : des tables partagees, et des objets de stockage."""

    def __init__(self) -> None:
        self.tables: dict[str, list[dict]] = {
            "profil": [], "candidature": [], "question": [],
            "depot": [], "travail": [],
        }
        self.objets: dict[str, bytes] = {}
        # Pour verifier, dans un test, ce que la base a REELLEMENT vu passer.
        self.requetes: list[tuple[str, str, str]] = []

    def client(self, utilisateur: str) -> "FauxClient":
        return FauxClient(self, utilisateur)

    def poser(self, table: str, ligne: dict) -> dict:
        """Insere sans passer par le RLS : sert a preparer l'etat d'un test."""
        ligne = dict(ligne)
        ligne.setdefault("id", str(uuid.uuid4()))
        ligne.setdefault("cree_le", _maintenant())
        self.tables[table].append(ligne)
        return ligne


class FauxClient:
    def __init__(self, base: FausseBase, utilisateur: str) -> None:
        self._base = base
        self._utilisateur = utilisateur
        self.storage = FauxStockage(base, utilisateur)

    def table(self, nom: str) -> "FausseRequete":
        return FausseRequete(self._base, self._utilisateur, nom)


class Reponse:
    def __init__(self, data, count=None) -> None:
        self.data = data
        self.count = count


class FausseRequete:
    def __init__(self, base: FausseBase, utilisateur: str, table: str) -> None:
        self._base = base
        self._moi = utilisateur
        self._table = table
        self._verbe = "select"
        self._charge = None
        self._filtres: list = []
        self._ordre = None
        self._limite = None
        self._nie = False

    # ------------------------------------------------------------- les verbes

    def select(self, *_colonnes, count=None):
        self._verbe = "select"
        self._compter = count
        return self

    def insert(self, charge):
        self._verbe = "insert"
        self._charge = charge
        return self

    def update(self, charge):
        self._verbe = "update"
        self._charge = charge
        return self

    def upsert(self, charge, on_conflict=None, ignore_duplicates=False):
        self._verbe = "upsert"
        self._charge = charge
        self._ignore = ignore_duplicates
        return self

    def delete(self):
        self._verbe = "delete"
        return self

    # ------------------------------------------------------------ les filtres

    def eq(self, colonne, valeur):
        self._filtres.append(("eq", colonne, valeur))
        return self

    def neq(self, colonne, valeur):
        self._filtres.append(("neq", colonne, valeur))
        return self

    def in_(self, colonne, valeurs):
        self._filtres.append(("in", colonne, list(valeurs)))
        return self

    def is_(self, colonne, valeur):
        self._filtres.append(("nis" if self._nie else "is", colonne, valeur))
        self._nie = False
        return self

    @property
    def not_(self):
        """`not_.is_(colonne, "null")` : la negation porte sur le filtre suivant."""
        self._nie = True
        return self

    def order(self, colonne, desc=False):
        self._ordre = (colonne, desc)
        return self

    def limit(self, n):
        self._limite = n
        return self

    # ------------------------------------------------------------ l'execution

    def _lisibles(self) -> list[dict]:
        """LA POLITIQUE DE LECTURE, ET ELLE EST LA PREMIERE CHOSE APPLIQUEE.

        Pas apres les filtres de l'appelant : avant. C'est ce qui fait qu'une
        requete sans clause de proprietaire ne rend rien de plus.
        """
        return [l for l in self._base.tables[self._table]
                if l.get("utilisateur") == self._moi]

    def _correspond(self, ligne: dict) -> bool:
        for genre, colonne, valeur in self._filtres:
            actuelle = ligne.get(colonne)
            if genre == "eq" and actuelle != valeur:
                return False
            if genre == "neq" and actuelle == valeur:
                return False
            if genre == "in" and actuelle not in valeur:
                return False
            if genre == "is" and valeur == "null" and actuelle is not None:
                return False
            if genre == "nis" and valeur == "null" and actuelle is None:
                return False
        return True

    def execute(self) -> Reponse:
        self._base.requetes.append((self._verbe, self._table, self._moi))
        methode = getattr(self, f"_faire_{self._verbe}")
        return methode()

    def _faire_select(self) -> Reponse:
        lignes = [l for l in self._lisibles() if self._correspond(l)]
        if self._ordre:
            colonne, desc = self._ordre
            lignes.sort(key=lambda l: str(l.get(colonne) or ""), reverse=desc)
        total = len(lignes)
        if self._limite is not None:
            lignes = lignes[: self._limite]
        return Reponse([dict(l) for l in lignes], count=total)

    def _faire_insert(self) -> Reponse:
        charges = self._charge if isinstance(self._charge, list) else [self._charge]
        creees = []
        for brute in charges:
            ligne = dict(brute)
            # WITH CHECK : on n'insere pas pour quelqu'un d'autre.
            if ligne.get("utilisateur") != self._moi:
                raise RefusRLS(
                    "new row violates row-level security policy "
                    f"for table \"{self._table}\"")
            ligne.setdefault("id", str(uuid.uuid4()))
            ligne.setdefault("cree_le", _maintenant())
            if self._table == "candidature":
                ligne["est_estimation"] = ligne.get("document_cle") is None
            self._base.tables[self._table].append(ligne)
            creees.append(dict(ligne))
        return Reponse(creees)

    def _faire_update(self) -> Reponse:
        if "utilisateur" in self._charge and self._charge["utilisateur"] != self._moi:
            raise RefusRLS("new row violates row-level security policy")
        touchees = []
        for ligne in self._lisibles():
            if not self._correspond(ligne):
                continue
            ligne.update(self._charge)
            if self._table == "candidature":
                ligne["est_estimation"] = ligne.get("document_cle") is None
            touchees.append(dict(ligne))
        return Reponse(touchees)

    def _faire_upsert(self) -> Reponse:
        charges = self._charge if isinstance(self._charge, list) else [self._charge]
        rendues = []
        for brute in charges:
            ligne = dict(brute)
            if ligne.get("utilisateur") != self._moi:
                raise RefusRLS("new row violates row-level security policy")
            cle = "utilisateur" if self._table == "profil" else "id"
            existante = next(
                (l for l in self._lisibles() if l.get(cle) == ligne.get(cle)
                 and ligne.get(cle) is not None), None)
            if existante is not None:
                if not getattr(self, "_ignore", False):
                    existante.update(ligne)
                    if self._table == "candidature":
                        existante["est_estimation"] = existante.get("document_cle") is None
                rendues.append(dict(existante))
                continue
            ligne.setdefault("id", str(uuid.uuid4()))
            ligne.setdefault("cree_le", _maintenant())
            if self._table == "candidature":
                ligne["est_estimation"] = ligne.get("document_cle") is None
            self._base.tables[self._table].append(ligne)
            rendues.append(dict(ligne))
        return Reponse(rendues)

    def _faire_delete(self) -> Reponse:
        gardees, otees = [], []
        for ligne in self._base.tables[self._table]:
            if ligne.get("utilisateur") == self._moi and self._correspond(ligne):
                otees.append(dict(ligne))
            else:
                gardees.append(ligne)
        self._base.tables[self._table] = gardees
        return Reponse(otees)


# ------------------------------------------------------------------ stockage


SAUT = re.compile(r"(^|/)\.\.(/|$)")


class FauxStockage:
    def __init__(self, base: FausseBase, utilisateur: str) -> None:
        self._base = base
        self._moi = utilisateur

    def from_(self, bucket: str) -> "FauxSeau":
        return FauxSeau(self._base, self._moi, bucket)


class FauxSeau:
    def __init__(self, base: FausseBase, utilisateur: str, bucket: str) -> None:
        self._base = base
        self._moi = utilisateur
        self._bucket = bucket

    def _permis(self, nom: str) -> bool:
        """La transcription de `objet_du_locataire` : meme trois refus."""
        if not nom or nom.startswith("/") or SAUT.search(nom):
            return False
        return nom.split("/")[0] == self._moi

    def upload(self, cle: str, contenu, options=None):
        if not self._permis(cle):
            raise RefusRLS("new row violates row-level security policy")
        self._base.objets[f"{self._bucket}/{cle}"] = bytes(contenu)
        return {"path": cle}

    def download(self, cle: str) -> bytes:
        if not self._permis(cle):
            raise RefusRLS("Object not found")
        octets = self._base.objets.get(f"{self._bucket}/{cle}")
        if octets is None:
            raise RefusRLS("Object not found")
        return octets

    def list(self, prefixe: str = "", options=None):
        depart = f"{self._bucket}/{prefixe}"
        return [{"name": c.split("/")[-1]} for c in self._base.objets
                if c.startswith(depart)]

    def remove(self, cles):
        for cle in cles:
            self._base.objets.pop(f"{self._bucket}/{cle}", None)
        return []
