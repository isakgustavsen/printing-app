"""Where the app gets its secrets (FIONA_XAPI_URL, FIONA_XAPI_KEY, ...).

Lookup order for each secret name:

1. **Environment variables.** Covers local dev and ``infisical run -- <cmd>``,
   which injects Infisical secrets as env vars.
2. **Infisical**, through its REST API with a machine identity (Universal
   Auth). Used when ``INFISICAL_UNIVERSAL_AUTH_CLIENT_ID`` and
   ``INFISICAL_UNIVERSAL_AUTH_CLIENT_SECRET`` are set. Otherwise the
   identity comes from the setup code pasted into the app, which is kept in
   the operating system's credential store (see ``credentials``).

Before that, ``load_secrets()`` reads a ``.env`` file into the environment
(see ``load_env_file``), so the Infisical settings can live there. Variables
already set in the environment win over the file.

Infisical settings (env vars):

    INFISICAL_UNIVERSAL_AUTH_CLIENT_ID      machine identity client id
    INFISICAL_UNIVERSAL_AUTH_CLIENT_SECRET  machine identity client secret
    INFISICAL_PROJECT_ID                    project id (or INFISICAL_PROJECT_SLUG)
    INFISICAL_ENVIRONMENT                   environment slug, default "prod"
    INFISICAL_SECRET_PATH                   folder, default "/"
    INFISICAL_HOST                          default https://secrets.gustavsen.app
                                            (our self-hosted Infisical)
"""

from __future__ import annotations

import os
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Protocol
from urllib.parse import quote

import httpx
from platformdirs import user_data_dir


DEFAULT_INFISICAL_HOST = "https://secrets.gustavsen.app"


class SecretsError(Exception):
    pass


class MissingSecret(SecretsError):
    pass


class NotConfigured(MissingSecret):
    """There is no Infisical identity at all: this computer has not been set up."""


class SecretProvider(Protocol):
    name: str

    def get(self, key: str) -> str | None: ...


def env_file_candidates() -> list[Path]:
    """Where a .env file is looked for: $CARDPRINT_ENV_FILE, else ./.env, then next to the
    packaged app's executable, then the app data folder."""
    explicit = os.environ.get("CARDPRINT_ENV_FILE")
    if explicit:
        return [Path(explicit)]
    out = [Path.cwd() / ".env"]
    if getattr(sys, "frozen", False):  # PyInstaller build: the folder with CardPrint.exe
        out.append(Path(sys.executable).resolve().parent / ".env")
    out.append(Path(user_data_dir("cardprint", appauthor=False)) / ".env")
    return list(dict.fromkeys(out))


def read_env_file(path: str | Path) -> dict[str, str]:
    """Parse KEY=VALUE lines; skips blanks and # comments, allows ``export`` and quoted values."""
    out: dict[str, str] = {}
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()  # inline comment
        if key:
            out[key] = value
    return out


def load_env_file(paths: list[Path] | None = None, environ: dict[str, str] | None = None) -> Path | None:
    """Load the first .env file found into the environment. Returns its path, or None.

    Variables that are already set (and not empty) are left alone, so the
    shell and ``infisical run`` take precedence over the file.
    """
    env = os.environ if environ is None else environ
    for path in env_file_candidates() if paths is None else paths:
        if path.is_file():
            for key, value in read_env_file(path).items():
                if not env.get(key):
                    env[key] = value
            return path
    return None


class EnvProvider:
    name = "environment"

    def __init__(self, environ: Mapping[str, str] | None = None):
        self._env = os.environ if environ is None else environ

    def get(self, key: str) -> str | None:
        value = self._env.get(key)
        return value if value else None


@dataclass(frozen=True)
class InfisicalSettings:
    client_id: str
    client_secret: str
    project_id: str | None = None
    project_slug: str | None = None
    environment: str = "prod"
    secret_path: str = "/"
    host: str = DEFAULT_INFISICAL_HOST

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> InfisicalSettings | None:
        env = os.environ if environ is None else environ
        cid = env.get("INFISICAL_UNIVERSAL_AUTH_CLIENT_ID")
        secret = env.get("INFISICAL_UNIVERSAL_AUTH_CLIENT_SECRET")
        if not cid or not secret:
            return None
        project_id, project_slug = env.get("INFISICAL_PROJECT_ID"), env.get("INFISICAL_PROJECT_SLUG")
        if not project_id and not project_slug:
            raise SecretsError("Infisical credentials are set but INFISICAL_PROJECT_ID (or _SLUG) is missing")
        return cls(
            client_id=cid,
            client_secret=secret,
            project_id=project_id or None,
            project_slug=project_slug or None,
            environment=env.get("INFISICAL_ENVIRONMENT") or "prod",
            secret_path=env.get("INFISICAL_SECRET_PATH") or "/",
            host=(env.get("INFISICAL_HOST") or DEFAULT_INFISICAL_HOST).rstrip("/"),
        )


class InfisicalProvider:
    """Reads secrets from Infisical's REST API with a Universal Auth machine identity.

    Two calls, made directly with httpx:

    1. ``POST /api/v1/auth/universal-auth/login`` with ``{clientId, clientSecret}``
       returns ``{accessToken, expiresIn, ...}``.
    2. ``GET /api/v3/secrets/raw/{name}?workspaceId=&environment=&secretPath=``
       with ``Authorization: Bearer <accessToken>`` returns ``{secret: {secretValue, ...}}``.

    Logs in on first use, again shortly before the token expires, and once
    more if Infisical answers 401. Values are cached for ``cache_ttl`` seconds.
    """

    name = "Infisical"
    _REFRESH_MARGIN = 60  # seconds before expiry to log in again

    def __init__(
        self,
        settings: InfisicalSettings,
        *,
        cache_ttl: float = 300,
        timeout: float = 15.0,
        transport: httpx.BaseTransport | None = None,
    ):
        self.settings = settings
        self._cache_ttl = cache_ttl
        self._cache: dict[str, tuple[float, str | None]] = {}
        self._token: str | None = None
        self._token_expires_at = 0.0
        self._lock = threading.Lock()
        self._http = httpx.Client(base_url=settings.host, timeout=timeout, transport=transport)

    def _request(self, method: str, path: str, **kw: Any) -> httpx.Response:
        try:
            return self._http.request(method, path, **kw)
        except httpx.HTTPError as e:
            raise SecretsError(f"Could not reach Infisical at {self.settings.host}: {e}") from e

    def _login(self) -> None:
        resp = self._request(
            "POST",
            "/api/v1/auth/universal-auth/login",
            json={"clientId": self.settings.client_id, "clientSecret": self.settings.client_secret},
        )
        if resp.status_code != 200:
            raise SecretsError(
                f"Infisical login failed ({resp.status_code}): check the machine identity client id/secret"
            )
        body = resp.json()
        self._token = body["accessToken"]
        self._token_expires_at = time.monotonic() + float(body.get("expiresIn") or 0)

    def _fetch(self, key: str) -> httpx.Response:
        params = {
            "environment": self.settings.environment,
            "secretPath": self.settings.secret_path,
            "expandSecretReferences": "true",
            "include_imports": "true",
        }
        if self.settings.project_id:
            params["workspaceId"] = self.settings.project_id
        else:
            params["workspaceSlug"] = self.settings.project_slug or ""
        return self._request(
            "GET",
            f"/api/v3/secrets/raw/{quote(key, safe='')}",
            params=params,
            headers={"Authorization": f"Bearer {self._token}"},
        )

    def get(self, key: str) -> str | None:
        with self._lock:
            now = time.monotonic()
            cached = self._cache.get(key)
            if cached and now - cached[0] < self._cache_ttl:
                return cached[1]
            if self._token is None or now >= self._token_expires_at - self._REFRESH_MARGIN:
                self._login()
            resp = self._fetch(key)
            if resp.status_code == 401:  # token revoked or expired early
                self._login()
                resp = self._fetch(key)
            if resp.status_code == 404:
                value = None
            elif resp.status_code == 200:
                value = resp.json().get("secret", {}).get("secretValue") or None
            elif resp.status_code == 403:
                raise SecretsError(f"The machine identity may not read {key} (403): check its project role")
            else:
                raise SecretsError(f"Infisical error reading {key} ({resp.status_code}): {resp.text[:200]}")
            self._cache[key] = (now, value)
            return value

    def close(self) -> None:
        self._http.close()


class Secrets:
    """Asks each provider in order; the first that has a value wins."""

    def __init__(self, providers: list[SecretProvider]):
        self.providers = providers

    def get(self, key: str, default: str | None = None) -> str | None:
        for p in self.providers:
            value = p.get(key)
            if value is not None:
                return value
        return default

    def require(self, key: str) -> str:
        value = self.get(key)
        if value is None:
            where = ", ".join(p.name for p in self.providers)
            hint, error = "", MissingSecret
            if not any(isinstance(p, InfisicalProvider) for p in self.providers):
                error = NotConfigured
                places = "\n".join(f"  {p}" for p in env_file_candidates())
                hint = (". Infisical is not configured: paste a setup code in the app "
                        "(Settings > Fiona connection), or put INFISICAL_UNIVERSAL_AUTH_CLIENT_ID/_SECRET and "
                        "INFISICAL_PROJECT_ID in .env (see .env.example) or in the environment.\n"
                        f"Looked for .env in:\n{places}")
            raise error(f"Secret {key} not found (looked in: {where}){hint}")
        return value

    def close(self) -> None:
        for p in self.providers:
            close = getattr(p, "close", None)
            if close:
                close()


def fiona_in_environment() -> bool:
    return bool(os.environ.get("FIONA_XAPI_URL") and os.environ.get("FIONA_XAPI_KEY"))


def configured_by_environment() -> bool:
    """Whether the environment or .env decides the connection, so a saved setup code is not used."""
    return fiona_in_environment() or bool(
        os.environ.get("INFISICAL_UNIVERSAL_AUTH_CLIENT_ID")
        and os.environ.get("INFISICAL_UNIVERSAL_AUTH_CLIENT_SECRET")
    )


def load_secrets(environ: Mapping[str, str] | None = None) -> Secrets:
    """Environment first, then Infisical if a machine identity is configured.

    With the real environment (``environ`` not given), a .env file is loaded first, and
    the identity saved by the app is used if the environment has none.
    """
    if environ is None:
        load_env_file()
    providers: list[SecretProvider] = [EnvProvider(environ)]
    settings = InfisicalSettings.from_env(environ)
    if settings is None and environ is None and not fiona_in_environment():
        from . import credentials

        settings = credentials.load()
    if settings is not None:
        providers.append(InfisicalProvider(settings))
    return Secrets(providers)
