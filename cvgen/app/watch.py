"""Veille d'offres : recherche, filtre, dedoublonne, classe.

CHOIX STRUCTURANT : on n'interroge que des sources qui publient leurs offres pour
etre reprises. L'API France Travail, sous Licence Ouverte 2.0, qui autorise
explicitement la reutilisation commerciale ; et les boards ATS publics, que leurs
editeurs documentent pour cet usage.

Ce qui a ete retire, et pourquoi. La version precedente interrogeait l'endpoint
invite de LinkedIn avec un User-Agent de navigateur usurpe. Les CGU n'y etaient
probablement pas opposables a un visiteur anonyme, et le CFAA ne mord pas sur de la
donnee publique. Mais le droit sui generis du producteur de base de donnees
(art. L.342-1 CPI) s'applique independamment des CGU *et* de la finalite, des lors
qu'on extrait une partie substantielle de maniere repetee. C'est le fondement qui a
prospere dans l'arret LeBonCoin. Acceptable pour une veille personnelle a seize
requetes par clic ; intenable comme colonne vertebrale d'un service.

LinkedIn reste accessible, mais par le chemin push : l'extension lit la page que
l'utilisateur consulte, ou il colle le texte. Rien ne part du serveur.

Le tri serieux se fait ici et pas a la source : une recherche 'Forward Deployed
Engineer' remonte partout des intitules hors cible. Ce module est agnostique de la
source, c'est ce qui lui permet de survivre au changement de couche de recuperation.
"""
from __future__ import annotations

import hashlib
import json
import re
import urllib.error
import urllib.parse
import socket
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from html import unescape
from pathlib import Path

from cvgen.adapters import offers as connectors
from cvgen.core.adresse import adresse_publique, scheme_permis
from . import applications as _apps
from . import espace
from . import profile as _profil
from cvgen.adapters.offers.base import UA, ConnectorError

# `.scout.json` a disparu : les offres vivent desormais dans le magasin unique.


DEFAULT_VEILLE = {
    # Vide par defaut : les requetes sont derivees de `titres_recherches`, donc du
    # profil. Renseigner cette cle reprend la main dessus.
    "requetes": [],
    "titres_recherches": [
        "forward deployed", "fde", "gtm engineer", "go to market engineer",
        "growth engineer", "solutions engineer", "solution engineer",
        "sales engineer", "customer engineer", "applied ai", "ai engineer",
        "ai builder", "ai automation", "automation engineer", "implementation",
        "professional services", "revops", "revenue operations", "business operations",
        "growth ops", "ai adoption", "ai enablement", "ai transformation",
        "customer success engineer", "technical account", "integration engineer",
    ],
    "titres_exclus": [
        # Stages et alternances. 'stg' est l'abreviation reellement rencontree.
        "stage", "stg", "stagiaire", "internship", "intern", "trainee",
        "alternance", "alternant", "apprenti", "apprenticeship", "work-study",
        "graduate program", "vie", "v.i.e",
        # Seniorite. 'sr' apparait sous la forme '(Sr.)'.
        "senior", "sr", "snr", "lead", "team lead", "head of", "director", "directeur",
        "vp", "vice president", "principal", "staff", "chief", "cto", "cpo", "cro",
        "expert", "expérimenté", "experimente", "confirme", "confirmé",
        # Faux emplois.
        "freelance", "independant", "indépendant", "portage", "sous-traitance",
    ],
    # Zone geographique acceptee. Indispensable depuis le passage aux boards ATS :
    # ils rendent le catalogue mondial de l'entreprise, la ou une recherche LinkedIn
    # portait deja un parametre de lieu. Sans ce filtre, 139 offres sur 143 sont a
    # Washington, San Francisco ou Tokyo. Un lieu vide passe : c'est une inconnue,
    # pas un refus.
    "lieux_acceptes": [
        "france", "paris", "ile-de-france", "idf", "lyon", "marseille", "toulouse",
        "bordeaux", "lille", "nantes", "rennes", "strasbourg", "montpellier", "nice",
        "remote", "teletravail", "hybrid", "hybride", "emea", "europe",
    ],
    # Teste avant la liste d'acceptation : « Remote, US » contient 'remote' et
    # passerait sinon, alors qu'un poste remote ancre aux Etats-Unis n'est pas
    # ouvert depuis la France.
    "lieux_exclus": [
        "us", "usa", "u.s.", "united states", "canada", "japan", "japon", "singapore",
        "singapour", "korea", "coree", "india", "inde", "china", "australia",
        "brazil", "bresil", "mexico", "israel", "uae", "dubai",
    ],
    "entreprises_exclues": [
        # Defense et renseignement
        "chapsvision", "orasio", "thales", "dassault", "naval group", "dga",
        "safran", "mbda", "nexter", "arquus",
        # Aeronautique
        "airbus", "ata", "liebherr aerospace",
        # Grands cabinets, filtrent sur les grandes ecoles
        "wavestone", "kpmg", "deloitte", "ernst", "young", "pwc", "capgemini",
        "accenture", "sopra", "steria", "atos", "cgi", "sia", "sia partners",
        "eleven strategy", "mckinsey", "bcg", "bain", "roland berger", "onepoint",
        "devoteam", "talan", "keyrus", "micropole", "sqli",
        # Luxe
        "lvmh", "dior", "chanel", "hermes", "kering", "cartier", "richemont",
        "balenciaga", "saint laurent", "louis vuitton",
        # Finance pure
        "bnp paribas", "societe generale", "credit agricole", "amundi", "axa",
        "natixis", "rothschild", "lazard",
    ],
}


@dataclass
class Offer:
    id: str
    source: str
    title: str
    company: str
    location: str
    url: str
    posted: str = ""
    description: str = ""
    score: int = 0                # pertinence de tri : titre, fraicheur, lieu
    reasons: list[str] = field(default_factory=list)
    status: str = "nouveau"       # nouveau | ignore | envoye (= CV genere, postule)
    applied_at: str = ""
    # Renseignes par la passe de pre-evaluation, None tant qu'elle n'a pas tourne.
    match_estimate: int | None = None
    trajectory_estimate: int | None = None
    verdict: str = ""
    apports: list[str] = field(default_factory=list)
    impasses: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return self.__dict__.copy()


class ScoutError(RuntimeError):
    pass


def load_config() -> dict:
    """Config de veille, lue directement dans profile.json.

    Deliberement hors de la whitelist de sources.py : c'est de la configuration de
    recherche, elle n'a rien a faire dans le prompt du modele.
    """
    try:
        raw = _profil.ligne().get("contenu") or {}
    except Exception:                                          # noqa: BLE001
        return dict(DEFAULT_VEILLE)
    veille = raw.get("veille")
    if not isinstance(veille, dict):
        return dict(DEFAULT_VEILLE)
    merged = dict(DEFAULT_VEILLE)
    merged.update({k: v for k, v in veille.items() if v})
    return merged


# ------------------------------------------------------------------ recuperation


# Un serveur ne lit pas 400 Mo parce qu'une page le lui propose. Une offre d'emploi
# tient tres large dans 2 Mo ; la description est de toute facon coupee a 40 000
# caracteres juste apres.
MAX_OCTETS = 2 * 1024 * 1024

# Assez pour les redirections legitimes (http vers https, apex vers www, suivi de
# campagne), trop peu pour promener le serveur.
MAX_SAUTS = 5


class _SansRedirection(urllib.request.HTTPRedirectHandler):
    """Coupe le suivi automatique : on veut examiner CHAQUE saut.

    C'etait le trou principal. urlopen suit jusqu'a dix redirections tout seul, et
    aucune des validations d'entree n'etait rejouee sur les sauts 2 a 10 : il
    suffisait qu'une page publique reponde « Location: http://169.254.169.254/... »
    pour que le serveur y aille. Le refus de LinkedIn tombait par le meme chemin.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _verifier(url: str) -> None:
    """Refuse une URL qui sort du web public. Leve, ou ne rend rien.

    La verification porte sur TOUTES les adresses derriere le nom : un nom qui rend a
    la fois une adresse publique et une adresse privee passerait sinon sur la
    premiere, et la connexion pourrait partir sur la seconde.
    """
    morceaux = urllib.parse.urlsplit(url)
    if not scheme_permis(morceaux.scheme):
        raise ScoutError("ce n'est pas un lien valide, il doit commencer par https://")

    hote = morceaux.hostname
    if not hote:
        raise ScoutError("ce lien n'a pas de domaine lisible")

    port = morceaux.port or (443 if morceaux.scheme.lower() == "https" else 80)
    try:
        infos = socket.getaddrinfo(hote, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        raise ScoutError("ce domaine est introuvable") from None

    for famille, _type, _proto, _nom, adresse in infos:
        if not adresse_publique(adresse[0]):
            # On ne dit pas CE qu'on a trouve : le message serait un scanner de
            # reseau interne a lui tout seul.
            raise ScoutError("ce lien ne pointe pas vers le web public")


def _get(url: str, timeout: int = 25) -> str:
    """Lit une page d'offre dont le lien vient de l'exterieur.

    DEUX CHEMINS Y MENENT, ET LE SECOND N'EXIGE AUCUN CLIC. Le premier est « Ajouter
    une offre par son lien ». Le second est `fetch_description`, qui relit l'URL
    stockee d'une offre quand sa description est trop courte — or cette URL vient du
    champ `absolute_url` / `hostedUrl` / `urlOrigine` d'une API tierce, c'est-a-dire
    d'un texte que remplit l'employeur. La passe de pre-evaluation la suit toute
    seule. Le garde ne pouvait donc pas vivre dans la route.
    """
    ouvreur = urllib.request.build_opener(_SansRedirection)
    vus = []

    for saut in range(MAX_SAUTS + 1):
        _verifier(url)                       # a l'aller ET a chaque redirection
        if url in vus:
            raise ScoutError("ce lien tourne en rond")
        vus.append(url)

        request = urllib.request.Request(url, headers={
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
        })
        try:
            with ouvreur.open(request, timeout=timeout) as reponse:
                brut = reponse.read(MAX_OCTETS + 1)
                if len(brut) > MAX_OCTETS:
                    raise ScoutError("cette page est trop lourde pour etre lue")
                return brut.decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            if exc.code in (301, 302, 303, 307, 308):
                suite = exc.headers.get("Location")
                if not suite:
                    raise ScoutError("le site redirige sans dire vers ou") from None
                url = urllib.parse.urljoin(url, suite)
                continue
            if exc.code == 429:
                raise ScoutError(
                    "le site limite le debit (429). Reessaie dans quelques minutes."
                ) from None
            raise ScoutError(
                f"HTTP {exc.code} en lisant {urllib.parse.urlsplit(url).hostname}"
            ) from None
        except urllib.error.URLError:
            # `exc.reason` distinguait connexion refusee, hote inconnu et delai
            # depasse : c'etait un scanner de ports rendu au client. Le detail reste
            # dans la trace du serveur, il ne remonte plus.
            raise ScoutError("ce site est injoignable") from None

    raise ScoutError("le site redirige trop de fois")


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()


def _jsonld_jobposting(html: str) -> dict | None:
    """Extrait le bloc JSON-LD JobPosting d'une page d'offre.

    Welcome to the Jungle, Greenhouse, Lever et Workday publient tous ce bloc : titre,
    entreprise, date, lieu et description complete, dans un format normalise. C'est
    infiniment plus solide que des selecteurs CSS, qui cassent a chaque refonte.
    """
    for match in re.finditer(
        r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', html, re.S
    ):
        try:
            data = json.loads(match.group(1))
        except json.JSONDecodeError:
            continue
        for node in (data if isinstance(data, list) else [data]):
            if isinstance(node, dict) and node.get("@type") == "JobPosting":
                return node
    return None


def _text_from_html(html: str) -> str:
    body = re.sub(r"(?is)<(script|style|nav|footer|header)[^>]*>.*?</\1>", " ", html)
    body = re.sub(r"<(br|/p|/li|/div|/h\d)[^>]*>", "\n", body)
    body = unescape(re.sub(r"<[^>]+>", "", body))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(l.strip() for l in body.split("\n"))).strip()


def from_url(url: str) -> Offer:
    """Construit une offre a partir de son lien, quel que soit le site.

    Sert pour tout ce que la recherche LinkedIn ne trouve pas : Welcome to the Jungle,
    une page carriere, un lien recu par mail.
    """
    url = str(url or "").strip()
    # Le scheme et l'adresse sont verifies dans _get, a l'aller comme sur chaque
    # redirection. Les tester ici en plus donnerait l'illusion que c'est ici que ca
    # se joue, et le prochain chemin d'appel oublierait de le faire.

    # LinkedIn interdit explicitement aux outils automatises de copier ses pages
    # (User Agreement 8.2, qui nomme les extensions de navigateur). On ne lit donc
    # rien depuis le serveur, et on renvoie vers le geste manuel, qui lui n'actionne
    # aucun moyen automatise et reste hors de portee de la clause.
    # SUR hostname, PAS SUR netloc. netloc conserve le port et le userinfo, ce
    # qui laissait passer trois formes : « linkedin.com:443 » (le port colle au
    # domaine et l'ancre de fin ne matche plus), « user@linkedin.com » (le
    # caractere precedent est @, que (^|\.) refuse), et « linkedin.com. » sous sa
    # forme pleinement qualifiee. Trois contournements pour un refus qui est la
    # piece a decharge du produit. Le garde de l'extension, lui, les traitait
    # deja : les deux se ressemblent maintenant.
    hote = (urllib.parse.urlparse(url).hostname or "").lower().rstrip(".")
    if hote == "linkedin.com" or hote.endswith(".linkedin.com"):
        raise ScoutError(
            "LinkedIn n'autorise pas la lecture automatisee de ses pages. Ouvre "
            "l'offre, selectionne le texte (Ctrl+A puis Ctrl+C) et colle-le dans "
            "« Trouver » : le CV produit est identique."
        )

    html = _get(url, timeout=30)
    posting = _jsonld_jobposting(html)

    if posting:
        org = posting.get("hiringOrganization") or {}
        place = posting.get("jobLocation")
        if isinstance(place, list):
            place = place[0] if place else {}
        address = (place or {}).get("address") or {} if isinstance(place, dict) else {}
        description = _text_from_html(str(posting.get("description") or ""))
        title = _clean(str(posting.get("title") or ""))
        company = _clean(str(org.get("name") or "")) if isinstance(org, dict) else ""
        location = _clean(str(address.get("addressLocality") or "")) if isinstance(address, dict) else ""
        posted = str(posting.get("datePosted") or "")[:10]
    else:
        # Repli : pas de JSON-LD, on prend le texte de la page et le titre HTML.
        description = _text_from_html(html)
        title_match = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
        title = _clean(title_match.group(1)) if title_match else "Offre"
        company, location, posted = "", "", ""

    if len(description) < 200:
        raise ScoutError(
            "je n'arrive pas a lire cette offre depuis son lien. Ouvre la page et "
            "utilise Ctrl+Shift+Y, ou colle le texte dans « Trouver »."
        )

    host = urllib.parse.urlparse(url).netloc.lower()
    source = "wttj" if "welcometothejungle" in host else host.replace("www.", "")
    if not company:
        company = source
    return Offer(
        id=hashlib.sha1(url.encode("utf-8")).hexdigest()[:16],
        source=source, title=title or "Offre", company=company,
        location=location, url=url, posted=posted,
        description=f"{title}\n{company}\n{location}\n\n{description}"[:40000],
    )


def fetch_description(offer: Offer) -> str:
    """Recupere le texte complet d'une offre. Necessaire pour generer un CV.

    France Travail et les boards ATS rendent deja la description a la recherche : le
    cas courant ne declenche aucune requete supplementaire. Le repli par l'URL ne sert
    qu'aux offres ajoutees par lien.
    """
    if offer.description and len(offer.description) > 200:
        return offer.description
    if offer.url:
        return from_url(offer.url).description
    return offer.description


# ------------------------------------------------------------------ filtrage


def _fold(text: str) -> str:
    """Minuscules sans accents. 'Hermes' doit matcher 'Hermes' comme 'Hermès'."""
    import unicodedata

    text = unicodedata.normalize("NFD", str(text or "").lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def _has_word(haystack: str, needle: str) -> bool:
    """Bornes de mots. Sans elles, 'intern ' rate 'Solution Engineer Intern' en fin de
    chaine, et un stage remonte avec un bon score."""
    needle = needle.strip()
    if not needle:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(needle)}(?![a-z0-9])", haystack) is not None


def judge(offer: Offer, config: dict) -> tuple[bool, int, list[str]]:
    """Rend (garder, score, raisons). Le tri serieux, celui que LinkedIn ne fait pas."""
    title = _fold(offer.title)
    company = _fold(offer.company)
    reasons: list[str] = []

    for banned in config["entreprises_exclues"]:
        if _has_word(company, _fold(banned)):
            return False, 0, [f"entreprise exclue : {offer.company}"]

    for banned in config["titres_exclus"]:
        if _has_word(title, _fold(banned)):
            return False, 0, [f"titre exclu : '{banned.strip()}'"]

    matches = [t for t in config["titres_recherches"] if _has_word(title, _fold(t))]
    if not matches:
        return False, 0, ["titre hors cible"]

    # Zone geographique. Un lieu absent n'est pas un refus : beaucoup d'annonces ne le
    # renseignent pas et le modele tranchera a la lecture. Un lieu renseigne mais hors
    # zone, lui, est une perte de temps certaine.
    lieu = _fold(offer.location)
    if lieu:
        for banni in config.get("lieux_exclus") or []:
            if _has_word(lieu, _fold(banni)):
                return False, 0, [f"hors zone : {offer.location}"]
        acceptes = config.get("lieux_acceptes") or []
        if acceptes and not any(_has_word(lieu, _fold(a)) for a in acceptes):
            return False, 0, [f"hors zone : {offer.location}"]

    score = 55 + min(25, 12 * len(matches))
    reasons.append("titre : " + ", ".join(matches[:3]))

    # Fraicheur : une offre de plus de trois semaines est souvent deja pourvue.
    if offer.posted:
        try:
            age = (datetime.now() - datetime.strptime(offer.posted[:10], "%Y-%m-%d")).days
            if age <= 3:
                score += 15
                reasons.append(f"publiee il y a {age} j")
            elif age <= 10:
                score += 8
                reasons.append(f"publiee il y a {age} j")
            elif age > 25:
                score -= 12
                reasons.append(f"ancienne, {age} j")
        except ValueError:
            pass

    if re.search(r"\b(paris|ile-de-france|remote|teletravail|france)\b", _fold(offer.location)):
        score += 6
    return True, max(0, min(100, score)), reasons


# ------------------------------------------------------------------ execution


def _profile_raw() -> dict:
    """Profil brut, pour en tirer le lieu de recherche.

    Hors whitelist de sources.py : cette lecture ne part pas vers le modele, elle
    sert a construire des requetes.
    """
    try:
        return _profil.ligne().get("contenu") or {}
    except Exception:                                          # noqa: BLE001
        return {}


def _to_offer(brut) -> Offer:
    return Offer(
        id=brut.id, source=brut.source, title=brut.title, company=brut.company,
        location=brut.location, url=brut.url, posted=brut.posted,
        description=brut.description,
    )


def run(config: dict | None = None, log=print) -> list[Offer]:
    """Interroge chaque source activee, filtre, dedoublonne, classe.

    Le filtre local est ce qui rend l'ensemble utilisable : les boards ATS rendent
    tout leur catalogue et France Travail fait du matching large. On recupere donc
    beaucoup et on ecarte beaucoup, plutot que de faire confiance a la pertinence
    d'une source.
    """
    config = config or load_config()
    queries = connectors.build_queries(config, _profile_raw())
    if not queries:
        log("aucune requete : renseigne veille.titres_recherches dans profile.json")
        return []

    log(f"{len(queries)} requete(s) derivee(s) du profil : "
        + ", ".join(q.terms for q in queries[:4])
        + (" ..." if len(queries) > 4 else ""))

    seen: dict[str, Offer] = {}
    rejected = 0
    for source in connectors.build_sources(config):
        ok, raison = source.available()
        if not ok:
            log(f"{source.label} : ignoree, {raison}")
            continue
        log(f"{source.label}")
        try:
            bruts = source.search(queries, log=log)
        except ConnectorError as exc:
            log(f"  echec : {exc}")
            continue
        for brut in bruts:
            offer = _to_offer(brut)
            if offer.id in seen:
                continue
            keep, score, reasons = judge(offer, config)
            if not keep:
                rejected += 1
                continue
            offer.score = score
            offer.reasons = reasons
            seen[offer.id] = offer

    offers = _dedupe(sorted(seen.values(), key=lambda o: (-o.score, o.company.lower())), log)
    log(f"veille terminee : {len(offers)} offres retenues, {rejected} ecartees au filtre")
    return offers


_NOISE = re.compile(
    r"\b(h/?f|f/?h|m/?w|w/?m|m/?f|cdi|cdd|full|remote|france|paris|based|the|and|des|de|du)\b"
)


def _words(title: str) -> set[str]:
    """Mots porteurs d'un intitule, parentheses ouvertes.

    Volontairement sans supprimer le contenu entre parentheses : le meme poste republie
    ecrit 'Forward Deployed Engineer (Sante)' puis 'Forward Deployed Engineer (FDE) -
    Full Remote - Sante / IA'. Retirer les parentheses ferait diverger les deux.
    """
    text = _NOISE.sub(" ", _fold(title))
    text = re.sub(r"[^a-z ]", " ", text)
    return {w for w in text.split() if len(w) > 2}


def _same_job(a: Offer, b: Offer) -> bool:
    """Deux annonces de la meme entreprise decrivant le meme poste.

    Test de recouvrement plutot que d'egalite : un cabinet republie le meme poste avec
    un libelle plus long, et l'un est alors strictement inclus dans l'autre.

    Le lieu fait partie de l'identite du poste. Sans ce test, un catalogue ATS fait
    disparaitre « Forward Deployed Software Engineer » a Seattle derriere son homonyme
    a Seoul : meme intitule, poste different, et c'est celui qui est a portee qui se
    fait ecraser. Un lieu absent des deux cotes reste un doublon, comme avant.
    """
    if _fold(a.company) != _fold(b.company):
        return False
    la, lb = _fold(a.location), _fold(b.location)
    if la and lb and la != lb:
        return False
    wa, wb = _words(a.title), _words(b.title)
    if not wa or not wb:
        return False
    return len(wa & wb) / min(len(wa), len(wb)) >= 0.8


def _dedupe(offers: list[Offer], log) -> list[Offer]:
    kept: list[Offer] = []
    for offer in offers:
        twin = next((k for k in kept if _same_job(k, offer)), None)
        if twin is None:
            kept.append(offer)
            continue
        loser, winner = (twin, offer) if offer.score > twin.score else (offer, twin)
        if winner is offer:
            kept[kept.index(twin)] = offer
        log(f"  doublon ecarte : {loser.company} - {loser.title[:46]}")
    return sorted(kept, key=lambda o: (-o.score, o.company.lower()))


# ------------------------------------------------------------------ persistance


# ---------------------------------------------------------------- persistance
#
# `Offer` est un type de PASSAGE : ce qu'une source rend, ce que `judge` note. Le type
# STOCKE est `Application`. La distinction n'est pas cosmetique : c'est elle qui a fait
# disparaitre `.scout.json`, et avec lui la synchronisation implicite entre deux
# fichiers qui laissait 51 CV sans offre et 53 offres sans CV.


def _vers_application(offer: Offer) -> _apps.Application:
    return _apps.Application(
        id="",                  # la base attribue l'uuid : voir plus bas
        company=offer.company, job_title=offer.title, location=offer.location,
        url=offer.url, source=offer.source, posted=offer.posted,
        relevance=offer.score, reasons=list(offer.reasons),
        match_estimate=offer.match_estimate,
        trajectory_estimate=offer.trajectory_estimate,
        verdict=offer.verdict, apports=list(offer.apports),
        impasses=list(offer.impasses),
        stage=_apps.SPOTTED,
    )


def _vers_offre(a: _apps.Application) -> Offer:
    return Offer(
        id=a.id, source=a.source, title=a.job_title, company=a.company,
        location=a.location, url=a.url, posted=a.posted,
        score=a.relevance, reasons=list(a.reasons),
        status="envoye" if a.has_document else ("ignore" if a.archived else "nouveau"),
        applied_at=a.generated_at,
        match_estimate=a.match_estimate, trajectory_estimate=a.trajectory_estimate,
        verdict=a.verdict, apports=list(a.apports), impasses=list(a.impasses),
    )


# L'ANCIEN `_app_id` A DISPARU, ET C'EST LE PASSAGE EN BASE QUI L'A TUE. Il
# fabriquait `offre-<id de la source>` pour qu'un rescan retrouve la meme ligne.
# C'etait un identifiant qui portait sa provenance — donc une donnee dans une
# cle, exactement ce que la reprise a passe son temps a defaire. L'identifiant
# vient maintenant de `gen_random_uuid()`, et le rapprochement se fait sur ce
# qui identifie reellement une offre pour un candidat : son lien.
#
# CE N'EST PAS UNE CONTRAINTE D'UNICITE, ET LA DIFFERENCE COMPTE. Les donnees
# reelles refusaient `unique (utilisateur, url)` : neuf candidatures partagent
# `jobs.example.com`, et cinq sont de vraies re-candidatures chez le meme
# employeur. On rapproche donc au scan, ou une correspondance approximative est
# utile, sans l'imposer au schema, ou elle serait fausse.
def _par_url(toutes: list[_apps.Application]) -> dict[str, _apps.Application]:
    return {a.url: a for a in toutes if a.url}


def save(offers: list[Offer]) -> None:
    """Verse les resultats d'un scan dans le magasin unique.

    Une offre deja connue est *rafraichie*, pas remplacee : la pertinence et la
    fraicheur viennent de la source, mais la pre-evaluation, l'etape du pipeline
    et le document eventuel ont ete acquis et ne doivent jamais etre effaces par
    un nouveau scan.

    UNE ECRITURE PAR OFFRE CHANGEE, PLUS UNE REECRITURE DU MAGASIN ENTIER. La
    version fichier rendait ~680 Ko a chaque scan, y compris quand rien n'avait
    bouge.
    """
    connues = _par_url(_apps.load())

    for offer in offers:
        cible = connues.get(offer.url) if offer.url else None
        if cible is None:
            creee = _apps.upsert(_vers_application(offer))
            if creee.url:
                connues[creee.url] = creee
            continue

        change: dict = {
            "pertinence": offer.score,
            "motifs": [str(r) for r in offer.reasons if str(r).strip()],
        }
        if offer.posted:
            change["publiee_le"] = offer.posted[:10]
        if offer.location:
            change["lieu"] = offer.location
        if not cible.source and offer.source:
            change["source"] = offer.source
        # Ce qui a ete acquis se preserve.
        if cible.match_estimate is None and offer.match_estimate is not None:
            change["match_estime"] = offer.match_estimate
        if cible.trajectory_estimate is None and offer.trajectory_estimate is not None:
            change["trajectoire_estimee"] = offer.trajectory_estimate
        if not cible.verdict and offer.verdict:
            change["verdict"] = offer.verdict
        _apps.mettre_a_jour(cible.id, change)


def load() -> dict:
    """Deux listes pour l'interface : ce qui reste a traiter, ce qui a un CV.

    La separation ne repose pas sur un statut a maintenir a la main mais sur un
    fait verifiable : la candidature a-t-elle un document.
    """
    actives = _apps.load(inclure_ecartees=False)
    a_traiter = [_vers_offre(a).as_dict() for a in actives if not a.has_document]
    redigees = [_vers_offre(a).as_dict() for a in actives if a.has_document]
    a_traiter.sort(key=lambda o: (-int(o.get("score", 0)), str(o.get("company", "")).lower()))
    redigees.sort(key=lambda o: str(o.get("applied_at", "")), reverse=True)
    return {"offers": a_traiter, "applied": redigees,
            "ran_at": _apps.last_run(), "total": len(actives)}


def add_from_url(url: str) -> Offer:
    """Importe une offre par son lien et la place en tete de la liste de travail."""
    offer = from_url(url)
    if offer.url:
        for a in _apps.load():
            if a.url and a.url == offer.url:
                raise ScoutError(f"cette offre est deja dans ta liste ({a.company})")
    offer.score = 90            # un lien ajoute a la main est une intention forte
    offer.reasons = ["ajoutee par lien"]
    creee = _apps.upsert(_vers_application(offer))
    # L'identifiant rendu est celui de la BASE : c'est lui que l'interface
    # renverra pour demander une redaction, et il n'existait pas avant l'insert.
    offer.id = creee.id
    return offer


# Les champs que la pre-evaluation ecrit, traduits une seule fois. Sans cette
# table, `update()` posait des noms de champs Python dans un `update` SQL et la
# base repondait « column match_estimate does not exist » — au milieu d'une
# passe d'evaluation, donc sur une offre au hasard.
_PRESCORE_VERS_BASE = {
    "match_estimate": "match_estime",
    "trajectory_estimate": "trajectoire_estimee",
    "verdict": "verdict",
    "apports": "apports",
    "impasses": "impasses",
}


def update(candidature_id: str, fields: dict) -> None:
    """Applique une pre-evaluation a une candidature."""
    change = {_PRESCORE_VERS_BASE[k]: v for k, v in fields.items()
              if k in _PRESCORE_VERS_BASE}
    _apps.mettre_a_jour(candidature_id, change)


def pending_prescore() -> list[dict]:
    """Candidatures sans CV et sans pre-evaluation : celles qui meritent une passe."""
    return [_vers_offre(a).as_dict() for a in _apps.load(inclure_ecartees=False)
            if not a.has_document and a.match_estimate is None]


def set_status(ids: list[str], status: str) -> int:
    """Compatibilite avec l'ancien vocabulaire de statuts.

    `ignore` devient un archivage, ce qui est ce qu'il a toujours voulu dire :
    ecarter une piste n'est pas se faire refuser. `envoye` n'existe plus comme
    statut : la presence d'un document en tient lieu, et un fait vaut mieux
    qu'un drapeau.
    """
    if status == "ignore":
        return _apps.archive(list(ids), True)["changed"]
    if status in ("nouveau", "restore"):
        return _apps.archive(list(ids), False)["changed"]
    return 0


def find(candidature_id: str) -> Offer | None:
    a = _apps.get(candidature_id)
    return _vers_offre(a) if a else None
