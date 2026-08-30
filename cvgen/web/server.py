"""Serveur local qui recoit les captures de l'extension Chrome.

Il ecoute uniquement sur 127.0.0.1 et exige un token partage. Il repond immediatement
et empile le travail : c'est ce qui permet d'enchainer plusieurs offres d'affilee sans
attendre. Un seul worker consomme la file, en serie, pour ne pas lancer trois appels
modele en parallele.
"""
from __future__ import annotations

import json
import queue
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from cvgen.adapters import vault as obsidian
from cvgen.app import prescore as prescore
from cvgen.app import tracking as review
from cvgen.app import watch as scout
from cvgen.web import ui as webui
from cvgen.settings import Config
from cvgen.app.generate import generate

MAX_BODY = 4 * 1024 * 1024


class _State:
    def __init__(self) -> None:
        self.jobs: "queue.Queue[dict]" = queue.Queue()
        self.history: list[dict] = []
        self.lock = threading.Lock()
        self.counter = 0
        self.active: dict | None = None
        self.waiting: list[dict] = []
        self.scout = {"running": False, "line": "", "found": 0}

    def enqueue(self, payload: dict) -> int:
        with self.lock:
            self.counter += 1
            job_id = self.counter
            self.waiting.append({"id": job_id, "label": payload.get("title") or payload.get("url") or "offre"})
        self.jobs.put({"id": job_id, **payload})
        return job_id

    def start(self, job: dict) -> None:
        with self.lock:
            self.waiting = [w for w in self.waiting if w["id"] != job["id"]]
            self.active = {
                "id": job["id"],
                "label": (job.get("title") or job.get("url") or "offre")[:110],
                "step": "demarrage",
                "since": time.time(),
            }

    def step(self, message: str) -> None:
        with self.lock:
            if self.active:
                self.active["step"] = message

    def finish(self) -> None:
        with self.lock:
            self.active = None

    def record(self, entry: dict) -> None:
        with self.lock:
            entry["at"] = datetime.now().strftime("%H:%M:%S")
            self.history.append(entry)
            del self.history[:-30]

    def snapshot(self) -> dict:
        with self.lock:
            active = dict(self.active) if self.active else None
            if active:
                active["elapsed"] = int(time.time() - active["since"])
                active.pop("since", None)
            return {
                "queue": self.jobs.qsize(),
                "active": active,
                "waiting": list(self.waiting),
                "recent": self.history[-10:][::-1],
                "scout": dict(self.scout),
            }


def say(*parts: object) -> None:
    """Ecrit sur la console sans jamais lever.

    Un titre d'offre LinkedIn contient regulierement un emoji ou un caractere hors
    cp1252. Sur une console Windows, un print brut leve alors UnicodeEncodeError. Si
    ca arrive dans le worker, le thread meurt : le serveur continue d'accepter des jobs
    et n'en traite plus aucun, en silence.
    """
    text = " ".join(str(p) for p in parts)
    stream = sys.stdout
    encoding = getattr(stream, "encoding", None) or "utf-8"
    try:
        stream.write(text + "\n")
    except UnicodeEncodeError:
        stream.write(text.encode(encoding, errors="replace").decode(encoding) + "\n")
    stream.flush()


def _worker(state: _State, config: Config) -> None:
    while True:
        job = state.jobs.get()
        try:
            _run_job(state, config, job)
        except Exception as exc:  # noqa: BLE001 - le worker ne doit jamais mourir
            say(f"          job {job.get('id', '?')} | ECHEC inattendu : "
                f"{type(exc).__name__} {exc}")
        finally:
            state.jobs.task_done()


def _run_job(state: _State, config: Config, job: dict) -> None:
        label = job.get("title") or job.get("url") or "offre"
        stamp = datetime.now().strftime("%H:%M:%S")
        say(f"\n[{stamp}] job {job['id']} : {label[:90]}")
        state.start(job)

        def log(message: str, job_id: int = job["id"]) -> None:
            say(f"          job {job_id} | {message}")
            state.step(message)

        try:
            outcome = generate(job.get("text", ""), job.get("url", ""), config, log)
            result = outcome["result"]
            say(
                f"          job {job['id']} | OK {result.get('company')} "
                f"- {result.get('job_title')} - {result.get('match_score')}/100"
            )
            say(f"          job {job['id']} | {outcome['pdf']}")
            state.record({
                "id": job["id"],
                "ok": True,
                "company": result.get("company"),
                "title": result.get("job_title"),
                "score": result.get("match_score"),
                "pdf": str(outcome["pdf"]),
                "mail": outcome["mail"],
            })
        except Exception as exc:  # noqa: BLE001 - on remonte le message, pas le payload
            first = str(exc).splitlines()[0] if str(exc) else exc.__class__.__name__
            say(f"          job {job['id']} | ECHEC : {first}")
            state.record({"id": job["id"], "ok": False, "error": first,
                          "label": label[:70]})
        finally:
            state.finish()


def _scout_thread(state: _State) -> None:
    """Lance une veille en tache de fond. Une seule a la fois."""
    with state.lock:
        if state.scout["running"]:
            return
        state.scout = {"running": True, "line": "demarrage", "found": 0}

    def log(message: str) -> None:
        say(f"          veille | {message}")
        with state.lock:
            state.scout["line"] = str(message)[:120]

    try:
        offers = scout.run(log=log)
        scout.save(offers)
        with state.lock:
            state.scout = {"running": False, "line": f"{len(offers)} offres retenues",
                           "found": len(offers)}
    except Exception as exc:  # noqa: BLE001 - la veille ne doit jamais tuer le serveur
        first = str(exc).splitlines()[0] if str(exc) else exc.__class__.__name__
        say(f"          veille | ECHEC : {first}")
        with state.lock:
            state.scout = {"running": False, "line": f"echec : {first}", "found": 0}


def _prescore_thread(state: _State, config: Config) -> None:
    """Evalue les offres non encore notees, une par une, dans l'ordre de pertinence."""
    with state.lock:
        if state.scout["running"]:
            return
        # Une generation de CV monopolise deja le CLI : une pre-evaluation lancee en
        # parallele ferait tourner deux binaires claude et les ralentirait tous les deux.
        if state.active or state.jobs.qsize():
            state.scout = {"running": False, "found": 0,
                           "line": "un CV est en cours, relance l'evaluation apres"}
            return
        state.scout = {"running": True, "line": "pre-evaluation", "found": 0}

    pending = scout.pending_prescore()
    pending.sort(key=lambda o: -int(o.get("score") or 0))
    done = 0
    try:
        for index, data in enumerate(pending, start=1):
            label = f"{data.get('company', '?')} - {data.get('title', '')}"[:70]
            with state.lock:
                state.scout["line"] = f"{index}/{len(pending)} : {label}"
            say(f"          evaluation | {index}/{len(pending)} {label}")
            try:
                known = {f for f in scout.Offer.__dataclass_fields__}
                offer = scout.Offer(**{k: v for k, v in data.items() if k in known})
                text = scout.fetch_description(offer)
                if len(text.strip()) < 200:
                    scout.update(offer.id, {"verdict": "description trop courte"})
                    continue
                result = prescore.evaluate(text, config)
                scout.update(offer.id, {
                    "match_estimate": result["match_estimate"],
                    "trajectory_estimate": result["trajectory_estimate"],
                    "verdict": result["verdict"],
                    "apports": result["apports"],
                    "impasses": result["impasses"],
                })
                done += 1
                say(f"          evaluation | match {result['match_estimate']} "
                    f"trajectoire {result['trajectory_estimate']}")
            except Exception as exc:  # noqa: BLE001 - une offre ratee n'arrete pas la passe
                first = str(exc).splitlines()[0] if str(exc) else exc.__class__.__name__
                say(f"          evaluation | echec sur {label} : {first}")
    finally:
        with state.lock:
            state.scout = {"running": False, "found": done,
                           "line": f"{done} offre(s) evaluee(s)"}


def _health(config: Config) -> dict:
    """Etat de la configuration, affiche dans le bandeau du tableau de bord.

    Volontairement sans appel modele : ce controle est rejoue a chaque chargement de
    page, il doit rester instantane. Le test d'authentification reel reste dans doctor.
    """
    from cvgen.settings import CORPUS_TXT, PROFILE_JSON
    from cvgen.app.profile import sources_present

    vault = ""
    if config.vault:
        try:
            vault = str(obsidian.resolve(config.vault) or "")
        except obsidian.VaultError as exc:
            vault = f"erreur : {exc}"
    return {
        "profil": PROFILE_JSON.exists(),
        "corpus_ko": CORPUS_TXT.stat().st_size // 1024 if CORPUS_TXT.exists() else 0,
        "sources": len(sources_present()),
        "moteur": config.engine,
        "modele": config.model,
        "auth": bool(config.oauth_token or config.api_key),
        "mail": config.mail_ready,
        "mail_to": config.mail_to,
        "vault": vault,
        "port": config.port,
    }


def _handler(state: _State, config: Config):
    class Handler(BaseHTTPRequestHandler):
        server_version = "cvgen"

        def log_message(self, *args) -> None:  # silence du log HTTP par defaut
            return

        def _cors(self) -> None:
            """CORS uniquement pour /capture, dont l'extension a besoin.

            Les routes de relecture n'en ont pas : sans en-tete CORS, une page web
            ouverte par ailleurs dans le navigateur peut declencher la requete mais pas
            en lire la reponse. Les CV ne fuitent pas vers un onglet tiers.
            """
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "content-type, x-cvgen-token")
            self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")

        def _reply(self, code: int, payload: dict, cors: bool = True) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            if cors:
                self._cors()
            self.end_headers()
            self.wfile.write(body)

        def _send(self, code: int, body: bytes, content_type: str,
                  disposition: str = "") -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            if disposition:
                self.send_header("Content-Disposition", disposition)
            # Pas de CORS, pas de mise en cache : contenu personnel.
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _query_token_ok(self, query: dict) -> bool:
            return (query.get("token") or [""])[0] == config.token

        def _read_json(self) -> dict | None:
            """Lit un corps JSON borne. Repond et rend None en cas de probleme."""
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if length <= 0 or length > MAX_BODY:
                self._reply(413, {"error": f"corps de requete invalide ({length} octets)"})
                return None
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8", errors="replace"))
            except json.JSONDecodeError as exc:
                self._reply(400, {"error": f"JSON invalide : {exc}"})
                return None
            if not isinstance(payload, dict):
                self._reply(400, {"error": "objet JSON attendu"})
                return None
            return payload

        def do_OPTIONS(self) -> None:  # noqa: N802
            self.send_response(204)
            if self.path.startswith("/capture"):
                self._cors()
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            route = parsed.path
            query = parse_qs(parsed.query)

            if route.startswith("/health"):
                self._reply(200, {"ok": True, **state.snapshot()})
                return

            if route in ("/", "/review", "/dashboard"):
                if not self._query_token_ok(query):
                    self._send(401, webui.unauthorized_page(config.port).encode("utf-8"),
                               "text/html; charset=utf-8")
                    return
                html_page = webui.page(review.load_entries(), config.token, _health(config))
                self._send(200, html_page.encode("utf-8"), "text/html; charset=utf-8")
                return

            if route == "/api/status":
                if not self._query_token_ok(query):
                    self._reply(401, {"error": "token invalide"}, cors=False)
                    return
                payload = state.snapshot()
                payload["counts"] = review.counts()
                self._reply(200, payload, cors=False)
                return

            if route == "/api/scout":
                if not self._query_token_ok(query):
                    self._reply(401, {"error": "token invalide"}, cors=False)
                    return
                self._reply(200, scout.load(), cors=False)
                return

            if route == "/review/data":
                if not self._query_token_ok(query):
                    self._reply(401, {"error": "token invalide"}, cors=False)
                    return
                self._reply(200, {"entries": [e.as_dict() for e in review.load_entries()],
                                  "counts": review.counts()}, cors=False)
                return

            if route == "/review/file":
                if not self._query_token_ok(query):
                    self._reply(401, {"error": "token invalide"}, cors=False)
                    return
                path = review.resolve_pdf((query.get("key") or [""])[0])
                if path is None:
                    self._reply(404, {"error": "PDF introuvable"}, cors=False)
                    return
                self._send(200, path.read_bytes(), "application/pdf",
                           f'inline; filename="{path.name}"')
                return

            self._reply(404, {"error": "route inconnue"})

        def do_POST(self) -> None:  # noqa: N802
            route = urlparse(self.path).path

            if route in ("/review/stage", "/review/mark"):
                if self.headers.get("X-CVGEN-Token", "") != config.token:
                    self._reply(401, {"error": "token invalide"}, cors=False)
                    return
                payload = self._read_json()
                if payload is None:
                    return
                keys = payload.get("keys")
                stage = str(payload.get("stage") or payload.get("status") or "")
                if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
                    self._reply(400, {"error": "'keys' doit etre une liste de chaines"}, cors=False)
                    return
                try:
                    outcome = review.set_stage(keys, stage)
                except ValueError as exc:
                    self._reply(400, {"error": str(exc)}, cors=False)
                    return
                say(f"          suivi | {outcome['changed']} carte(s) vers '{stage}'")
                self._reply(200, outcome, cors=False)
                return

            if route.startswith("/api/scout/"):
                if self.headers.get("X-CVGEN-Token", "") != config.token:
                    self._reply(401, {"error": "token invalide"}, cors=False)
                    return
                action = route.rsplit("/", 1)[-1]

                if action == "run":
                    threading.Thread(target=_scout_thread, args=(state,), daemon=True).start()
                    self._reply(202, {"started": True}, cors=False)
                    return

                if action == "score":
                    pending = len(scout.pending_prescore())
                    threading.Thread(target=_prescore_thread, args=(state, config),
                                     daemon=True).start()
                    self._reply(202, {"started": True, "pending": pending}, cors=False)
                    return

                payload = self._read_json()
                if payload is None:
                    return

                if action == "add-url":
                    try:
                        offer = scout.add_from_url(str(payload.get("url") or ""))
                    except scout.ScoutError as exc:
                        self._reply(422, {"error": str(exc)}, cors=False)
                        return
                    say(f"          veille | ajoutee par lien : {offer.company} - {offer.title[:50]}")
                    # Meme raison que sur /api/veille/ajouter du nouveau serveur :
                    # as_dict() emporte `description`, c'est-a-dire le corps de la
                    # page lue. Les deux serveurs partagent le meme puits reseau, ils
                    # doivent partager la meme retenue.
                    lu = offer.as_dict()
                    self._reply(200, {"added": {c: lu.get(c) for c in (
                        "id", "company", "title", "location", "url", "source")}}, cors=False)
                    return

                if action in ("ignore", "restore"):
                    ids = [str(i) for i in (payload.get("ids") or [])]
                    target = "ignore" if action == "ignore" else "nouveau"
                    self._reply(200, {"changed": scout.set_status(ids, target)}, cors=False)
                    return

                if action == "generate":
                    offer = scout.find(str(payload.get("id") or ""))
                    if offer is None:
                        self._reply(404, {"error": "offre introuvable"}, cors=False)
                        return
                    try:
                        text = scout.fetch_description(offer)
                    except scout.ScoutError as exc:
                        self._reply(502, {"error": str(exc)}, cors=False)
                        return
                    if len(text.strip()) < 200:
                        self._reply(422, {"error": "description trop courte, ouvre l'offre"},
                                    cors=False)
                        return
                    job_id = state.enqueue({
                        "text": text, "url": offer.url,
                        "title": f"{offer.company} - {offer.title}"[:110],
                    })
                    scout.set_status([offer.id], "envoye")
                    self._reply(202, {"queued": job_id, "size": state.jobs.qsize()}, cors=False)
                    return

                self._reply(404, {"error": "action inconnue"}, cors=False)
                return

            if route != "/capture":
                self._reply(404, {"error": "route inconnue"})
                return
            if self.headers.get("X-CVGEN-Token", "") != config.token:
                self._reply(401, {"error": "token invalide"})
                return
            payload = self._read_json()
            if payload is None:
                return

            text = str(payload.get("text") or "")
            if len(text.strip()) < 200:
                self._reply(422, {"error": "page trop courte, capture incomplete"})
                return

            job_id = state.enqueue({
                "text": text,
                "url": str(payload.get("url") or ""),
                "title": str(payload.get("title") or ""),
            })
            self._reply(202, {"queued": job_id, "size": state.jobs.qsize()})

    return Handler


def serve(config: Config) -> None:
    state = _State()
    threading.Thread(target=_worker, args=(state, config), daemon=True).start()
    httpd = ThreadingHTTPServer(("127.0.0.1", config.port), _handler(state, config))
    say(f"cvgen ecoute sur http://127.0.0.1:{config.port}")
    say(f"relecture : http://127.0.0.1:{config.port}/review?token={config.token}")
    say(f"token extension : {config.token}")
    say("Ctrl+C pour arreter.\n")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        say("\narret demande, attente de la fin des jobs en cours")
        deadline = time.time() + 30
        while not state.jobs.empty() and time.time() < deadline:
            time.sleep(0.5)
        httpd.shutdown()
