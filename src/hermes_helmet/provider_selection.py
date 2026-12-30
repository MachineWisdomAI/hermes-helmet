"""Non-secret operational provider selection, projected onto native Hermes config.

Transport implementations own authentication, persistence and application. Native
Hermes owns retry, fallback and primary recovery; this module is not a router.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from typing import Mapping, Sequence

CODEX_APP_SERVER = "codex_app_server"
_MODEL_TRANSPORT_KEYS = ("base_url", "api_key", "api_key_env", "api_mode", "transport")


class ProviderSelectionError(ValueError):
    pass


def _identifier(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 200:
        raise ProviderSelectionError(f"{field} must be a non-empty identifier")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/+-]*", value):
        raise ProviderSelectionError(f"{field} contains unsupported characters")
    return value


def validate_route_identifiers(provider: object, model: object) -> tuple[str, str]:
    provider_id = _identifier(provider, "provider")
    if (provider_id == "openrouter" and isinstance(model, str) and len(model) <= 200
            and re.fullmatch(r"~[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.:/+-]*", model)):
        return provider_id, model
    return provider_id, _identifier(model, "model")


def validate_openai_runtime(provider: str, runtime: object) -> None:
    if runtime is not None and (provider != "openai-codex" or runtime != CODEX_APP_SERVER):
        raise ProviderSelectionError("codex_app_server requires provider openai-codex")


def validate(selection: object) -> dict:
    if not isinstance(selection, dict) or set(selection) != {"version", "routes", "selected"}:
        raise ProviderSelectionError("selection requires version, routes and selected only")
    if type(selection["version"]) is not int or selection["version"] != 1:
        raise ProviderSelectionError("unsupported selection version")
    routes = selection["routes"]
    if not isinstance(routes, list) or not 1 <= len(routes) <= 16:
        raise ProviderSelectionError("configure between one and sixteen ordered routes")
    names: set[str] = set()
    identities: set[tuple[str, str]] = set()
    for route in routes:
        required = {"name", "provider", "model"}
        if not isinstance(route, dict) or not required <= set(route) <= required | {"openai_runtime"}:
            raise ProviderSelectionError("each route requires name, provider and model; only openai_runtime is optional")
        name = _identifier(route["name"], "route name")
        provider, model = validate_route_identifiers(route["provider"], route["model"])
        if "openai_runtime" in route:
            if route["openai_runtime"] != CODEX_APP_SERVER:
                raise ProviderSelectionError("only codex_app_server is supported as a route runtime")
            validate_openai_runtime(provider, route["openai_runtime"])
        if name == "auto" or name in names or (provider, model) in identities:
            raise ProviderSelectionError("route names and provider/model pairs must be unique; auto is reserved")
        names.add(name)
        identities.add((provider, model))
    if not isinstance(selection["selected"], str) or (selection["selected"] != "auto" and selection["selected"] not in names):
        raise ProviderSelectionError("selected route is not configured")
    if selection["selected"] == "auto" and all("openai_runtime" in route for route in routes):
        raise ProviderSelectionError("auto requires a native route; select an App Server route by name")
    return copy.deepcopy(selection)


def configure(specs: Sequence[str], *, codex_app_server: Sequence[str] = (), selected: str = "auto") -> dict:
    routes = []
    for spec in specs:
        try:
            name, pair = spec.split("=", 1)
            provider, model = pair.split(":", 1)
        except ValueError as exc:
            raise ProviderSelectionError("use --route NAME=PROVIDER:MODEL in priority order") from exc
        route = {"name": name, "provider": provider, "model": model}
        if name in codex_app_server:
            route["openai_runtime"] = CODEX_APP_SERVER
        routes.append(route)
    if set(codex_app_server) - {route["name"] for route in routes}:
        raise ProviderSelectionError("--codex-app-server must name a configured route")
    return validate({"version": 1, "routes": routes, "selected": selected})


def choose(selection: dict, name: str) -> dict:
    return validate({**selection, "selected": name})


def effective(selection: dict) -> tuple[dict, list[dict]]:
    selection = validate(selection)
    routes = selection["routes"]
    if selection["selected"] == "auto":
        primary, *backups = [route for route in routes if "openai_runtime" not in route]
    else:
        primary = next(route for route in routes if route["name"] == selection["selected"])
        backups = []  # An explicit manual pin does not borrow the automatic chain.
    return primary, [{"provider": route["provider"], "model": route["model"]} for route in backups]


def project_policy(policy: Mapping, selection: dict) -> dict:
    primary, _ = effective(selection)
    result = copy.deepcopy(dict(policy))
    result.update(inference_provider=primary["provider"], inference_model=primary["model"])
    result.pop("inference_openai_runtime", None)
    if primary.get("openai_runtime") == CODEX_APP_SERVER:
        roles = result.get("worker_roles")
        if not isinstance(roles, dict):
            raise ProviderSelectionError("the App Server route requires managed worker roles")
        result["inference_openai_runtime"] = CODEX_APP_SERVER
        # This named pin is shared by all roles. Native role overrides remain
        # available in the deployment's unprojected policy.
        roles.pop("inference_overrides", None)
    executor = (result.get("model_lanes") or {}).get("hermes_executor")
    if executor is not None:
        # Endpoint-bound executor lanes need an explicit deployment migration.
        if executor.get("base_url"):
            raise ProviderSelectionError("provider switching cannot replace an endpoint-bound executor lane")
        executor.update(provider=primary["provider"], model=primary["model"])
    return result


def check_model_transport(model: dict) -> None:
    if any(model.get(key) for key in _MODEL_TRANSPORT_KEYS):
        raise ProviderSelectionError("profile has endpoint or credential overrides; migrate those before switching providers")


def apply_openai_runtime(config: dict, openai_runtime: str | None) -> None:
    """Apply the route's runtime to one worker config in memory."""
    model = config["model"]
    validate_openai_runtime(model["provider"], openai_runtime)
    if openai_runtime == CODEX_APP_SERVER:
        check_model_transport(model)
        model["openai_runtime"] = CODEX_APP_SERVER
        config["fallback_providers"] = []
        config.pop("fallback_model", None)
    elif str(model.get("openai_runtime", "")).strip().lower() == CODEX_APP_SERVER:
        model.pop("openai_runtime")
        model.pop("codex_bin", None)


def project_config(config: dict, selection: dict, *, effort: str | None = None) -> dict:
    primary, backups = effective(selection)
    result = copy.deepcopy(config)
    if isinstance(result.get("model"), str):
        result["model"] = {}
    model = result.setdefault("model", {})
    if not isinstance(model, dict):
        raise ProviderSelectionError("profile model config must be a mapping or model name")
    # Neither carry an old endpoint/key across providers nor discard credentials.
    check_model_transport(model)
    model.update(provider=primary["provider"], default=primary["model"])
    result["fallback_providers"] = backups
    result.pop("fallback_model", None)  # Hermes appends legacy entries otherwise.
    apply_openai_runtime(result, primary.get("openai_runtime"))
    if effort is not None:
        overrides = result.setdefault("agent", {}).setdefault("reasoning_overrides", {})
        for route in validate(selection)["routes"]:
            overrides[route["model"]] = effort
    sonnet = result.get("agent", {}).get("helmet_sonnet_55_effort")
    if sonnet is not None:
        from .effort_policy import migrate_config
        result = migrate_config(result, sonnet)
    return result


def read_selection(path: Path) -> dict | None:
    if path.is_symlink():
        raise ProviderSelectionError("selection file must not be a symlink")
    if not path.exists():
        return None
    try:
        return validate(json.loads(path.read_text()))
    except (OSError, ValueError) as exc:
        raise ProviderSelectionError("cannot read valid provider selection") from exc


def write_selection(path: Path, selection: dict) -> None:
    selection = validate(selection)
    if path.is_symlink():
        raise ProviderSelectionError("selection file must not be a symlink")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".providers-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(selection, stream, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def configure_profile(path: Path, selection: dict) -> None:
    """Update one existing worker-owned profile; never copy auth or sessions."""
    from hermes_helmet.worker_role_runtime import _read_config, _yaml_dump

    config = project_config(_read_config(path), selection)
    fd, name = tempfile.mkstemp(prefix=".provider-config-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            stream.write(_yaml_dump(config))
        os.replace(name, path)
        if _read_config(path) != config:
            raise ProviderSelectionError("profile selection readback failed")
    finally:
        Path(name).unlink(missing_ok=True)


def transport_request(command: Sequence[str], request: dict) -> dict:
    if not command:
        raise ProviderSelectionError("configure HERMES_HELMET_WORKER_RUNTIME or --worker-runtime")
    try:
        result = subprocess.run(
            [*command, "providers", json.dumps(request)],
            capture_output=True, text=True, timeout=900,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ProviderSelectionError("provider transport failed; inspect the deployment before retrying") from exc
    if result.returncode:
        # A transport may include diagnostics, never raw provider credentials.
        raise ProviderSelectionError("provider transport rejected the operation; run providers status and check Captain identity, paused dispatch and drained tasks")
    try:
        payload = json.loads(result.stdout)
    except ValueError as exc:
        raise ProviderSelectionError("provider transport did not return JSON") from exc
    if not isinstance(payload, dict):
        raise ProviderSelectionError("provider transport must return an object")
    return payload
