"""Une fausse Supabase, EN MEMOIRE ET QUI APPLIQUE LE RLS.

Ce double n'existe pas pour rendre les tests rapides — il existe pour qu'ils
prouvent quelque chose. Un faux permissif, qui rendrait tout ce qu'on lui
demande, laisserait passer exactement le defaut qu'on cherche : une requete
ecrite sans filtre de proprietaire. Elle marcherait en test, et rendrait les
donnees de tout le monde en production, ou le vrai RLS n'est pas la pour
corriger le code mais pour le rattraper.

Ici, chaque client porte un utilisateur, et le magasin applique les memes regles
que les vingt politiques de `001_socle.sql` :

    select      ne rend que les lignes dont `utilisateur` est l'appelant, et
                que les COLONNES demandees (une colonne oubliee dans un
                `select` n'arrive pas par magie, comme avec PostgREST)
    insert      refuse une ligne dont `utilisateur` n'est pas l'appelant
    update      ne touche que les lignes de l'appelant, et refuse de changer
                leur proprietaire (le WITH CHECK du schema)
    delete      idem
    stockage    refuse tout objet dont le premier segment n'est pas l'appelant,
                les sauts de repertoire et les chemins absolus compris ;
                `list` rend des noms RELATIFS au prefixe, tries, une page a
                la fois (`limit`/`offset`), comme `storage.search` ; un
                sous-dossier a `id` null, comme dans l'API
    admin       `service().auth.admin.delete_user(uid)` fait ce que les
                cascades font : les lignes des six tables et les objets
                `documents/<uid>/` partent. `FausseBase.admin_echec` le fait
                echouer, `FausseBase.supprimes` compte ses appels
    session     N'A AUCUNE POLITIQUE (004) : un client de personne n'y lit
                rien et n'y ecrit rien, quel que soit le filtre. Seul le
                client de service (`FausseBase.service()`) y passe

UNE TABLE SANS POLITIQUE N'EST PAS UNE TABLE OU LE FAUX PEUT ETRE PERMISSIF.
Sans `SANS_POLITIQUE`, ce double rendrait a un client de personne les lignes
`session` dont `utilisateur` est le sien — plus que la vraie base, qui rend
zero. Un `session_de` ecrit par erreur avec le client de la personne passerait
vert ici et rendrait vide en production.

Ce n'est pas Postgres : il n'y a ni contrainte, ni type, ni cle etrangere
composite. Ce que ce double couvre, c'est le comportement de `cvgen/app` et
`cvgen/web` face a une base qui isole. Les contraintes, elles, sont verifiees
contre la vraie base par `supabase/verifier_isolation.py`.
"""
from __future__ import annotations

import re
import threading
import uuid
from datetime import datetime, timezone

from postgrest.exceptions import APIError

# Les tables de 004 : RLS force, `revoke all` pour anon et authenticated, et
# pas une politique. Seule la cle de service y passe.
SANS_POLITIQUE = {"session"}


class RefusRLS(RuntimeError):
    """Ce que rend PostgREST quand une politique refuse une ecriture."""


def _table_absente(nom: str) -> APIError:
    """Ce que PostgREST rend pour une table hors de son cache de schema : PAS
    « relation does not exist » (ca, c'est Postgres), mais PGRST205."""
    return APIError({
        "code": "PGRST205",
        "message": f"Could not find the table 'public.{nom}' in the schema cache",
        "hint": None, "details": None,
    })


def _fonction_absente(nom: str) -> APIError:
    """PGRST202 : la fonction n'est pas dans le cache de schema — 005 n'est
    pas appliquee. Le message nomme la fonction, comme le vrai PostgREST : c'est
    sur ce nom que `app/quota.py` reconnait le cas."""
    return APIError({
        "code": "PGRST202",
        "message": f"Could not find the function public.{nom} without parameters "
                   "in the schema cache",
        "hint": None, "details": None,
    })


def _maintenant() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class FausseBase:
    """Le serveur : des tables partagees, et des objets de stockage."""

    def __init__(self) -> None:
        self.tables: dict[str, list[dict]] = {
            "profil": [], "candidature": [], "question": [],
            "depot": [], "travail": [], "session": [],
        }
        self.objets: dict[str, bytes] = {}
        # Les fonctions SQL que la base connait (005). Un test qui en retire
        # une simule une migration non appliquee : l'appel rend PGRST202.
        self.fonctions: set[str] = {"compter_generation"}
        # L'administration : les uid passes a `delete_user`, et l'exception a
        # lever a la place (None : ca marche). Sur la base et non sur le client
        # de service, parce que `Comptes._service()` en fabrique un par appel.
        self.supprimes: list[str] = []
        self.admin_echec: Exception | None = None
        # Pour verifier, dans un test, ce que la base a REELLEMENT vu passer.
        # Le troisieme element est l'appelant : un identifiant, ou "service".
        # Un appel de fonction se journalise ("rpc", <nom>, appelant).
        self.requetes: list[tuple[str, str, str]] = []
        # UNE REQUETE A LA FOIS, comme Postgres verrouille une ligne pendant un
        # update. Sans ca, deux threads qui font le compare-and-set de la
        # reservation de renouvellement pourraient tous deux lire « libre »
        # entre `_correspond` et `ligne.update` : le test qui prouve qu'un
        # seul renouvelle passerait ou tomberait selon l'ordonnanceur.
        self._verrou = threading.RLock()

    def client(self, utilisateur: str) -> "FauxClient":
        return FauxClient(self, utilisateur)

    def service(self) -> "FauxClientService":
        """Le client de service : BYPASSRLS, personne derriere."""
        return FauxClientService(self)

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

    def rpc(self, nom: str, params=None) -> "FausseFonction":
        """`client.rpc(nom, params).execute()`, comme supabase-py. Le faux ne
        connait que les fonctions de `FausseBase.fonctions` ; les autres rendent
        ce que PostgREST rend pour une fonction hors de son cache : PGRST202."""
        return FausseFonction(self._base, self._utilisateur, nom, params or {})


class FauxClientService(FauxClient):
    """Le client de service : il saute `_lisibles` et le controle de
    proprietaire, et ses requetes se journalisent sous "service"."""

    def __init__(self, base: FausseBase) -> None:
        super().__init__(base, utilisateur=None)
        self.auth = _FauxAuthService(base)

    def table(self, nom: str) -> "FausseRequete":
        return FausseRequete(self._base, None, nom, service=True)

    @property
    def postgrest(self):                     # touche par MagasinBase, comme le vrai
        return self


class _FauxAuthService:
    """`service.auth.admin.delete_user`, et ce que la vraie base fait ensuite.

    GoTrue supprime la ligne d'`auth.users` ; les cles etrangeres des six
    tables cascadent (001, 004). Le stockage, lui, ne cascade PAS en vrai —
    le schema le dit en toutes lettres — mais les objets partent quand meme
    ici, pour que le faux ne soit pas plus severe que la base sur un point
    qui n'est pas celui teste : ce qui est teste, c'est que le code vide le
    bucket AVANT, sous le RLS de la personne, et `FausseBase.requetes` en
    garde la trace.
    """

    def __init__(self, base: FausseBase) -> None:
        self._base = base
        self.admin = self

    def delete_user(self, uid: str, should_soft_delete: bool = False) -> None:
        self._base.requetes.append(("delete_user", "auth.users", "service"))
        if not re.match(r"^[0-9a-f-]{36}$", str(uid or "")):
            raise ValueError(f"delete_user : identifiant mal forme {uid!r}")
        if self._base.admin_echec is not None:
            raise self._base.admin_echec
        self._base.supprimes.append(uid)
        with self._base._verrou:
            for table, lignes in self._base.tables.items():
                self._base.tables[table] = [l for l in lignes
                                            if str(l.get("utilisateur")) != uid]
            for cle in [c for c in self._base.objets if c.startswith(f"documents/{uid}/")]:
                del self._base.objets[cle]


class Reponse:
    def __init__(self, data, count=None) -> None:
        self.data = data
        self.count = count


class FausseRequete:
    def __init__(self, base: FausseBase, utilisateur, table: str,
                 service: bool = False) -> None:
        self._base = base
        self._moi = utilisateur
        self._service = service
        self._table = table
        self._verbe = "select"
        self._charge = None
        self._filtres: list = []
        self._ordre = None
        self._limite = None
        self._nie = False
        self._colonnes: list[str] | None = None      # None : tout, comme « * »

    # ------------------------------------------------------------- les verbes

    def select(self, *colonnes, count=None):
        self._verbe = "select"
        self._compter = count
        # LA PROJECTION EST APPLIQUEE, COMME POSTGREST. Le faux rendait la
        # ligne entiere quelle que soit la liste demandee : une colonne oubliee
        # dans `profile.COLONNES` arrivait quand meme, la suite restait verte,
        # et en production `etat()` aurait lu zero pour tout le monde — le
        # plafond n'aurait jamais refuse personne. « * » et les ressources
        # imbriquees (« table(colonne) ») rendent tout, comme avant.
        demandees = [c.strip() for c in ",".join(str(c) for c in colonnes).split(",")
                     if c.strip()]
        if not demandees or "*" in demandees or any("(" in c for c in demandees):
            self._colonnes = None
        else:
            self._colonnes = demandees
        return self

    def _projeter(self, ligne: dict) -> dict:
        if self._colonnes is None:
            return dict(ligne)
        # Une colonne absente du dict vaut NULL, comme une colonne sans
        # valeur en base : le faux n'applique pas les `default`.
        return {c: ligne.get(c) for c in self._colonnes}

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

    def lt(self, colonne, valeur):
        self._filtres.append(("lt", colonne, valeur))
        return self

    def or_(self, filtres: str):
        """`or_('a.is.null,b.lt."x"')` : la syntaxe de PostgREST, ou une valeur
        entre guillemets peut porter des points et des virgules."""
        branches = []
        for morceau in re.findall(r'[^,]+?\.[a-z]+\."[^"]*"|[^,]+', filtres):
            colonne, genre, valeur = morceau.split(".", 2)
            if valeur.startswith('"') and valeur.endswith('"'):
                valeur = valeur[1:-1]
            branches.append((genre, colonne, valeur))
        self._filtres.append(("or", branches, None))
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
        lignes = self._base.tables[self._table]
        if self._service:
            return lignes                           # BYPASSRLS : tout
        if self._table in SANS_POLITIQUE:
            return []                               # aucune politique : rien
        return [l for l in lignes if l.get("utilisateur") == self._moi]

    def _ecriture_permise(self, ligne: dict | None = None) -> None:
        """Le WITH CHECK, et le `revoke all` des tables sans politique."""
        if self._service:
            return
        if self._table in SANS_POLITIQUE:
            raise RefusRLS(f"permission denied for table {self._table}")
        if ligne is not None and ligne.get("utilisateur") != self._moi:
            raise RefusRLS(
                "new row violates row-level security policy "
                f"for table \"{self._table}\"")

    @staticmethod
    def _un(genre, colonne, valeur, ligne) -> bool:
        actuelle = ligne.get(colonne)
        if genre == "eq":
            return actuelle == valeur
        if genre == "neq":
            return actuelle != valeur
        if genre == "in":
            return actuelle in valeur
        if genre == "lt":
            return actuelle is not None and str(actuelle) < str(valeur)
        if genre == "is" and valeur == "null":
            return actuelle is None
        if genre == "nis" and valeur == "null":
            return actuelle is not None
        return True

    def _correspond(self, ligne: dict) -> bool:
        for genre, colonne, valeur in self._filtres:
            if genre == "or":
                if not any(self._un(g, c, v, ligne) for g, c, v in colonne):
                    return False
            elif not self._un(genre, colonne, valeur, ligne):
                return False
        return True

    def execute(self) -> Reponse:
        self._base.requetes.append(
            (self._verbe, self._table, "service" if self._service else self._moi))
        if self._table not in self._base.tables:
            raise _table_absente(self._table)
        methode = getattr(self, f"_faire_{self._verbe}")
        with self._base._verrou:
            return methode()

    def _faire_select(self) -> Reponse:
        lignes = [l for l in self._lisibles() if self._correspond(l)]
        if self._ordre:
            colonne, desc = self._ordre
            lignes.sort(key=lambda l: str(l.get(colonne) or ""), reverse=desc)
        total = len(lignes)
        if self._limite is not None:
            lignes = lignes[: self._limite]
        return Reponse([self._projeter(l) for l in lignes], count=total)

    def _faire_insert(self) -> Reponse:
        charges = self._charge if isinstance(self._charge, list) else [self._charge]
        creees = []
        for brute in charges:
            ligne = dict(brute)
            # WITH CHECK : on n'insere pas pour quelqu'un d'autre.
            self._ecriture_permise(ligne)
            ligne.setdefault("id", str(uuid.uuid4()))
            ligne.setdefault("cree_le", _maintenant())
            if self._table == "candidature":
                ligne["est_estimation"] = ligne.get("document_cle") is None
            self._base.tables[self._table].append(ligne)
            creees.append(dict(ligne))
        return Reponse(creees)

    def _faire_update(self) -> Reponse:
        self._ecriture_permise(self._charge if "utilisateur" in self._charge else None)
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
            self._ecriture_permise(ligne)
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
        self._ecriture_permise()
        gardees, otees = [], []
        lisibles = self._lisibles()
        for ligne in self._base.tables[self._table]:
            if any(ligne is l for l in lisibles) and self._correspond(ligne):
                otees.append(dict(ligne))
            else:
                gardees.append(ligne)
        self._base.tables[self._table] = gardees
        return Reponse(otees)


# ----------------------------------------------------------------- fonctions


class FausseFonction:
    """Un appel `rpc(nom, params)`. Le seul double est `compter_generation`,
    transcrit de `supabase/005_quota.sql` : `security invoker`, donc SOUS LE RLS
    de l'appelant — la ligne touchee est celle dont `utilisateur` vaut
    auth.uid(), et un client sans personne derriere (le service, en vrai un
    JWT absent) n'en touche aucune et rend NULL."""

    def __init__(self, base: FausseBase, utilisateur, nom: str, params: dict) -> None:
        self._base = base
        self._moi = utilisateur
        self._nom = nom
        self._params = params

    def execute(self) -> Reponse:
        self._base.requetes.append(
            ("rpc", self._nom, "service" if self._moi is None else self._moi))
        if self._nom not in self._base.fonctions:
            raise _fonction_absente(self._nom)
        methode = getattr(self, f"_faire_{self._nom}")
        with self._base._verrou:
            return methode()

    def _faire_compter_generation(self) -> Reponse:
        # Le mois est celui de `now() at time zone 'utc'` : le meme que
        # `quota.mois_courant()`. Remise a 1 si le mois a change, +1 sinon.
        mois = datetime.now(timezone.utc).strftime("%Y-%m-01")
        for ligne in self._base.tables["profil"]:
            if self._moi is None or ligne.get("utilisateur") != self._moi:
                continue
            if str(ligne.get("mois_compte") or "")[:10] == mois:
                ligne["generations_du_mois"] = int(ligne.get("generations_du_mois") or 0) + 1
            else:
                ligne["generations_du_mois"] = 1
            ligne["mois_compte"] = mois
            return Reponse(ligne["generations_du_mois"])
        return Reponse(None)                      # aucune ligne : NULL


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
        """Ce que `storage.search` rend, dans la forme qui compte.

        LES NOMS SONT RELATIFS AU PREFIXE : « abc.pdf », jamais
        « <uid>/abc.pdf ». Un sous-dossier apparait une fois, avec `id` null.
        Le prefixe est un dossier (storage-api ajoute la barre s'il manque),
        il passe par la politique comme un objet — un prefixe qui n'est pas
        le sien rend une liste VIDE, jamais celle des autres — et la page est
        vraiment une page : `limit` et `offset` s'appliquent, tries par nom.
        Sans ca, le test des 250 objets ne prouverait rien.
        """
        self._base.requetes.append(("list", self._bucket, self._moi))
        options = {"limit": 100, "offset": 0, **(options or {})}
        prefixe = prefixe or ""
        if prefixe and not prefixe.endswith("/"):
            prefixe += "/"
        if not self._permis(prefixe):
            return []
        depart = f"{self._bucket}/{prefixe}"
        fichiers, dossiers = [], {}
        for cle in self._base.objets:
            if not cle.startswith(depart):
                continue
            relatif = cle[len(depart):]
            if "/" in relatif:
                dossiers.setdefault(relatif.split("/")[0], None)
            else:
                fichiers.append({"name": relatif,
                                 "id": str(uuid.uuid5(uuid.NAMESPACE_URL, cle)),
                                 "metadata": {"size": len(self._base.objets[cle])}})
        entrees = ([{"name": d, "id": None} for d in sorted(dossiers)]
                   + sorted(fichiers, key=lambda e: e["name"]))
        debut = int(options["offset"])
        return entrees[debut: debut + int(options["limit"])]

    def remove(self, cles):
        """La politique `documents_suppression`, cle par cle. Rend les retirees."""
        self._base.requetes.append(("remove", self._bucket, self._moi))
        retirees = []
        for cle in cles:
            if not self._permis(cle):
                raise RefusRLS("new row violates row-level security policy")
            if self._base.objets.pop(f"{self._bucket}/{cle}", None) is not None:
                retirees.append({"name": cle, "bucket_id": self._bucket})
        return retirees
