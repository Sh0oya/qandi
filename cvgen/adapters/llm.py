"""Appel du modele. Deux backends, meme signature.

`cli`  : pilote le binaire claude en mode headless, consomme l'abonnement Claude.
         Reserve a l'usage personnel : les CGU Consommateur d'Anthropic interdisent
         l'usage commercial (§11) et l'acces programmatique hors cle API (§3.7).
`api`  : SDK officiel, consomme des credits prepayes. Seul backend utilisable des
         qu'un tiers paie pour le service.

Les deux forcent une sortie structuree. Cote CLI via --json-schema, cote API via un
outil et tool_choice force. Aucun des deux ne parse du texte libre en premier recours.

Pourquoi un outil force plutot que `output_config.format`, qui serait plus direct :
CV_SCHEMA est trop gros pour le compilateur de grammaire des sorties structurees, qui
repond « The compiled grammar is too large ». Et `strict: true` sur l'outil est refuse
lui aussi, parce que le schema porte des bornes `minimum`/`maximum` sur les criteres de
score. Les deux ont ete essayes contre l'API avant d'ecrire ce commentaire. Les bornes
restent revalidees en Python dans `schema.validate`, donc rien n'est perdu.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
from typing import Callable

API_MODEL = "claude-opus-5"

# `CVGEN_MODEL` accepte les alias courts du CLI. Cote API il faut un identifiant
# complet : sans cette table, `CVGEN_MODEL=sonnet` partait tel quel et l'API repondait
# 404. Un identifiant deja complet traverse la table sans etre modifie.
MODEL_ALIASES = {
    "opus": "claude-opus-5",
    "sonnet": "claude-sonnet-5",
    "haiku": "claude-haiku-4-5",
}

# Effort de generation. La sortie domine le cout une fois le cache chaud (0,24 $ sur
# 0,30 $ mesure), donc c'est ici que se regle la facture, pas dans la taille du prompt.
API_EFFORT = "high"

# Plafond de sortie. Sur cette generation, il borne la reflexion ET la reponse
# ensemble : les 8000 d'origine, calibres quand la reflexion n'existait pas, coupaient
# une reponse sur deux. La sortie mesuree sur 52 traces a une mediane de 3 594 tokens.
API_MAX_TOKENS = 32000

# Generer un CV complet en sortie structuree prend 5 a 6 minutes via le CLI. Mesure :
# 291 s avec le seul profil (14 Ko de prompt), 346 s avec le corpus complet (117 Ko).
# La latence vient de la generation, pas de l'entree : le corpus ne coute presque rien.
# La marge doit donc etre large, sinon un timeout coupe un appel deja paye.
TIMEOUT = 900

TOOL_NAME = "rendre_cv"


class LLMError(RuntimeError):
    """Echec d'appel. Le message de l'API est toujours en premiere ligne."""


def _extract_json(text: str) -> dict:
    """Filet de securite si le backend rend du texte au lieu d'un objet."""
    text = (text or "").strip()
    if not text:
        raise LLMError("reponse vide du modele")
    if text.startswith("```"):
        text = text.split("```", 2)[1]
        if text.lstrip().lower().startswith("json"):
            text = text.lstrip()[4:]
    start = text.find("{")
    if start == -1:
        raise LLMError(f"aucun objet JSON dans la reponse\n{text[:400]}")
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[start : index + 1])
                except json.JSONDecodeError as exc:
                    raise LLMError(f"JSON malforme : {exc}") from exc
    raise LLMError("objet JSON non termine dans la reponse")


# --------------------------------------------------------------------------- CLI


def _claude_binary() -> str:
    found = shutil.which("claude") or shutil.which("claude.exe")
    if found:
        return found
    fallback = os.path.expanduser(r"~\.local\bin\claude.exe")
    if os.path.exists(fallback):
        return fallback
    raise LLMError(
        "binaire 'claude' introuvable dans le PATH.\n"
        "Installe Claude Code, ou bascule sur l'API avec CVGEN_ENGINE=api"
    )


def _envelope_message(raw: str) -> str | None:
    """Extrait le message lisible d'une enveloppe JSON du CLI, s'il y en a une."""
    raw = (raw or "").strip()
    if not raw.startswith("{"):
        return None
    try:
        envelope = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(envelope, dict):
        return None
    for key in ("result", "error", "message"):
        value = envelope.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


OAUTH_VAR = "CLAUDE_CODE_OAUTH_TOKEN"

# Un seul appel CLI a la fois dans tout le processus.
#
# Sans ce verrou, une passe de pre-evaluation lancee pendant une generation de CV fait
# tourner deux binaires claude en parallele : ils se disputent la ressource et la
# generation, deja longue, depasse son timeout. Observe en conditions reelles, avec un
# echec a 900 s alors que l'appel aurait abouti seul.
_CLI_LOCK = threading.Lock()


def _child_env(oauth_token: str = "") -> dict:
    """Environnement propre pour le sous-processus.

    Lance depuis une session Claude Code, le CLI enfant herite de variables qui le font
    chercher une authentification SDK inexistante et echouer sur 'Not logged in'. On les
    retire toutes, sauf le token longue duree produit par `claude setup-token`, qui est
    justement le moyen d'authentifier un process automatise.
    """
    env = dict(os.environ)
    inherited = env.get(OAUTH_VAR, "")
    for name in list(env):
        if name.startswith(("CLAUDE_CODE_", "CLAUDE_AGENT_SDK")) or name in (
            "CLAUDECODE",
            "CLAUDE_PID",
        ):
            del env[name]
    token = (oauth_token or inherited).strip()
    if token:
        env[OAUTH_VAR] = token
    return env


def auth_status(oauth_token: str = "") -> tuple[bool, str]:
    """Rend (connecte, detail). Sert au diagnostic avant de lancer un traitement."""
    try:
        binary = _claude_binary()
    except LLMError as exc:
        return False, str(exc).splitlines()[0]
    try:
        done = subprocess.run(
            [binary, "auth", "status"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=45, env=_child_env(oauth_token), check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"impossible d'interroger le CLI : {exc}"
    raw = (done.stdout or done.stderr or "").strip()
    try:
        status = json.loads(raw)
        if status.get("loggedIn"):
            return True, f"connecte ({status.get('authMethod', 'oauth')})"
        return False, (
            f"non connecte. Lance `claude setup-token` puis colle le token dans .env "
            f"sous {OAUTH_VAR}="
        )
    except json.JSONDecodeError:
        return bool(done.returncode == 0), raw.splitlines()[0] if raw else "reponse illisible"


def ping(model: str = "sonnet", oauth_token: str = "") -> tuple[bool, str]:
    """Verifie que l'authentification passe reellement, par un appel minimal.

    `claude auth status` se contente de constater la presence d'un token : il repond
    loggedIn=true meme si l'API le refusera. Seul un vrai appel tranche.
    """
    try:
        binary = _claude_binary()
    except LLMError as exc:
        return False, str(exc).splitlines()[0]
    try:
        done = subprocess.run(
            [binary, "-p", "--model", model, "--tools", "", "--strict-mcp-config",
             "--disable-slash-commands", "--no-session-persistence", "--output-format", "json"],
            input="Reponds exactement : ok",
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=120, env=_child_env(oauth_token), check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"appel de test impossible : {exc}"

    message = _envelope_message(done.stdout) or _envelope_message(done.stderr) or ""
    try:
        envelope = json.loads((done.stdout or "").strip())
        failed = bool(envelope.get("is_error"))
    except (json.JSONDecodeError, AttributeError):
        failed = done.returncode != 0
    if failed or done.returncode != 0:
        detail = message or (done.stderr or "").strip().splitlines()[:1]
        return False, str(detail if isinstance(detail, str) else (detail or ["echec"])[0])
    return True, "appel de test reussi"


def call_cli(system: str, user: str, schema: dict, model: str = "sonnet",
             oauth_token: str = "") -> dict:
    binary = _claude_binary()
    command = [
        binary,
        "-p",
        "--model", model,
        "--output-format", "json",
        "--json-schema", json.dumps(schema, ensure_ascii=False),
        # --append-system-prompt et surtout PAS --system-prompt.
        # --system-prompt remplace le prompt systeme par defaut, ce qui emporte la
        # machinerie de sortie structuree : combine a --json-schema, le CLI part en
        # attente sans fin et ne rend jamais la main. Mesure : --json-schema seul 17 s,
        # avec --append-system-prompt 22 s, avec --system-prompt aucun retour a 330 s.
        "--append-system-prompt", system,
        # L'offre est du texte non fiable : le modele ne doit disposer d'aucun outil,
        # d'aucun serveur MCP et d'aucune commande.
        "--tools", "",
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--no-session-persistence",
    ]

    # cwd neutre : evite que le CLAUDE.md d'un projet vienne polluer le contexte.
    # Le verrou serialise les appels : deux binaires claude en parallele se ralentissent
    # mutuellement jusqu'au timeout.
    with _CLI_LOCK, tempfile.TemporaryDirectory(prefix="cvgen-") as workdir:
        try:
            completed = subprocess.run(
                command,
                input=user,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=TIMEOUT,
                cwd=workdir,
                env=_child_env(oauth_token),
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise LLMError(f"le CLI claude n'a pas repondu en {TIMEOUT}s") from None
        except OSError as exc:
            raise LLMError(f"impossible de lancer le CLI claude : {exc}") from exc

    # Le CLI encapsule ses erreurs dans son enveloppe JSON sur stdout. On en sort le
    # message lisible avant toute autre chose : c'est lui qui doit arriver en premiere
    # ligne, pas le dump de l'enveloppe.
    message = _envelope_message(completed.stdout) or _envelope_message(completed.stderr)
    if message:
        lowered = message.lower()
        if "not logged in" in lowered:
            raise LLMError(
                "le CLI claude n'est pas authentifie.\n"
                "Lance `claude setup-token`, puis colle le token affiche dans .env sous "
                f"{OAUTH_VAR}=\n"
                "Sinon bascule sur l'API avec CVGEN_ENGINE=api et ANTHROPIC_API_KEY."
            )
        if "401" in lowered or "invalid bearer" in lowered or "authenticate" in lowered:
            raise LLMError(
                f"{message}\n"
                f"Le token {OAUTH_VAR} de .env est present mais refuse par l'API.\n"
                "Relance `claude setup-token` et recopie la valeur affichee : un token "
                "valide commence par 'sk-ant-oat01-'."
            )

    if completed.returncode != 0:
        if message:
            raise LLMError(f"{message}\n(claude a rendu le code {completed.returncode})")
        detail = (completed.stderr or completed.stdout or "").strip()
        first_line = detail.splitlines()[0] if detail else "aucun detail"
        raise LLMError(f"{first_line}\n(claude a rendu le code {completed.returncode})")

    raw = (completed.stdout or "").strip()
    if not raw:
        raise LLMError("le CLI claude n'a rien ecrit sur stdout")

    try:
        envelope = json.loads(raw)
    except json.JSONDecodeError:
        return _extract_json(raw)

    if isinstance(envelope, dict):
        if envelope.get("is_error"):
            message = envelope.get("result") or envelope.get("error") or "erreur non detaillee"
            raise LLMError(str(message).strip().splitlines()[0])
        for key in ("structured_output", "structuredOutput", "output", "result"):
            payload = envelope.get(key)
            if isinstance(payload, dict):
                return payload
            if isinstance(payload, str) and payload.strip():
                return _extract_json(payload)
        # Enveloppe reconnue mais sans charge utile : ne pas retomber sur _extract_json,
        # qui reparserait l'enveloppe elle-meme et rendrait un objet trompeur.
        if "session_id" in envelope or envelope.get("type") == "result":
            raise LLMError(
                "le CLI a repondu sans contenu exploitable "
                f"(cles presentes : {', '.join(sorted(envelope)[:8])})"
            )
    return _extract_json(raw)


# --------------------------------------------------------------------------- API


def resolve_model(model: str) -> str:
    """Alias court du CLI vers identifiant API. Un identifiant complet passe tel quel."""
    return MODEL_ALIASES.get((model or "").strip().lower(), model or API_MODEL)


def call_api(
    system: str,
    sources_block: str,
    user: str,
    schema: dict,
    api_key: str,
    model: str = API_MODEL,
    on_usage: Callable[[dict], None] | None = None,
) -> dict:
    """Appel API avec deux points de rupture de cache.

    L'ordre de rendu du prompt est `tools` puis `system` puis `messages`. Le premier
    point de rupture couvre donc aussi les outils, qui sont identiques pour tout le
    monde : le prefixe cache est entierement partageable.

    Les deux TTL different, et c'est mesure, pas suppose. L'ecriture coute 2x en TTL
    1 h contre 1,25x en 5 min. Le bloc systeme est mutualise sur tous les appels, il
    est toujours chaud, le 1 h y est rentable. Le bloc sources est propre a une
    personne : sur une seule generation, le TTL 1 h reviendrait a payer deux fois le
    prix sans cache. Le 5 min y perd beaucoup moins et redevient gagnant des la
    deuxieme generation.
    """
    if not api_key:
        raise LLMError("ANTHROPIC_API_KEY absente, impossible d'utiliser le backend api")

    try:
        import anthropic
    except ImportError as exc:  # pragma: no cover - dependance declaree
        raise LLMError("le paquet `anthropic` est absent : pip install anthropic") from exc

    system_blocks = [
        {
            "type": "text",
            "text": system,
            "cache_control": {"type": "ephemeral", "ttl": "1h"},
        }
    ]
    if sources_block.strip():
        system_blocks.append(
            {
                "type": "text",
                "text": sources_block,
                "cache_control": {"type": "ephemeral"},
            }
        )

    client = anthropic.Anthropic(api_key=api_key, timeout=TIMEOUT)
    try:
        # Streaming impose par la taille de max_tokens : en non-streaming le SDK refuse
        # les requetes qu'il estime au-dela de dix minutes, et une connexion inactive
        # tombe avant la fin d'une generation longue.
        with client.messages.stream(
            model=resolve_model(model),
            max_tokens=API_MAX_TOKENS,
            system=system_blocks,
            tools=[
                {
                    "name": TOOL_NAME,
                    "description": "Rend le CV cible et la lettre de motivation.",
                    "input_schema": schema,
                }
            ],
            tool_choice={"type": "tool", "name": TOOL_NAME},
            thinking={"type": "adaptive"},
            output_config={"effort": API_EFFORT},
            messages=[{"role": "user", "content": user}],
        ) as stream:
            message = stream.get_final_message()
    except anthropic.APIStatusError as exc:
        raise LLMError(f"{exc.message}\n(HTTP {exc.status_code})") from None
    except anthropic.APIConnectionError as exc:
        raise LLMError(f"appel API impossible : {exc}") from None

    if on_usage is not None:
        usage = message.usage
        on_usage(
            {
                "model": message.model,
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "cache_creation_input_tokens": getattr(
                    usage, "cache_creation_input_tokens", 0
                )
                or 0,
                "cache_read_input_tokens": getattr(usage, "cache_read_input_tokens", 0)
                or 0,
            }
        )

    # Un refus de classifieur rend un 200 avec un contenu vide : sans ce test, on
    # tomberait sur un IndexError opaque plutot que sur un message lisible.
    if message.stop_reason == "refusal":
        raise LLMError(
            "le modele a refuse de traiter cette offre "
            f"({getattr(message.stop_details, 'category', 'motif non precise')})"
        )

    for block in message.content:
        if block.type == "tool_use":
            return block.input or {}
    text = "".join(b.text for b in message.content if b.type == "text")
    if not text.strip():
        raise LLMError(
            f"l'API a repondu sans contenu exploitable (stop_reason={message.stop_reason})"
        )
    return _extract_json(text)


def call(
    engine: str,
    system: str,
    sources_block: str,
    user: str,
    schema: dict,
    model: str,
    api_key: str = "",
    oauth_token: str = "",
    on_usage: Callable[[dict], None] | None = None,
) -> dict:
    """Le bloc sources est passe a part pour pouvoir porter son propre point de rupture
    de cache cote API. Cote CLI, qui n'a pas de cache, il est simplement remis en tete
    du prompt utilisateur : le contenu envoye au modele est identique a l'ancien."""
    if engine == "api":
        return call_api(system, sources_block, user, schema, api_key, model, on_usage)
    prompt = f"{sources_block}\n{user}" if sources_block.strip() else user
    return call_cli(system, prompt, schema, model, oauth_token)
