"""Setup codes: the Infisical machine identity as one string to paste into the app.

    uv run python -m cardprint.setup_code

asks for the machine identity and prints a code. The operator pastes it into the
app once, and it is kept in the operating system's credential store (see
``credentials``). A code is only encoded, not encrypted: treat it like a password.

Format: ``CARDPRINT1-`` + base64url(crc32 of the JSON + JSON). The checksum
catches codes that were cut off or mistyped.
"""

from __future__ import annotations

import base64
import binascii
import getpass
import json
import os
import sys
import zlib

from .secrets import InfisicalSettings, SecretsError, load_env_file

PREFIX = "CARDPRINT1-"

# JSON key -> InfisicalSettings field. Defaults are left out to keep codes short.
_FIELDS = {"i": "client_id", "s": "client_secret", "p": "project_id", "g": "project_slug",
           "e": "environment", "f": "secret_path", "h": "host"}
_DEFAULTS = {"environment": "prod", "secret_path": "/"}


class InvalidSetupCode(SecretsError):
    pass


def encode(settings: InfisicalSettings) -> str:
    data = {}
    for key, field in _FIELDS.items():
        value = getattr(settings, field)
        if value and value != _DEFAULTS.get(field):
            data[key] = value
    body = json.dumps(data, separators=(",", ":")).encode()
    raw = zlib.crc32(body).to_bytes(4, "big") + body
    return PREFIX + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode(code: str) -> InfisicalSettings:
    """Raises InvalidSetupCode. Its messages never contain the code."""
    code = "".join(code.split())  # mail and chat apps may wrap long lines
    if not code:
        raise InvalidSetupCode("Paste the setup code first.")
    if not code.startswith(PREFIX):
        raise InvalidSetupCode(f"This is not a setup code. It should start with {PREFIX}")
    text = code[len(PREFIX):]
    try:
        raw = base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)
        checksum, body = raw[:4], raw[4:]
        if zlib.crc32(body).to_bytes(4, "big") != checksum:
            raise ValueError("checksum")
        data = json.loads(body)
        fields = {field: data[key] for key, field in _FIELDS.items() if key in data}
        if not all(isinstance(v, str) for v in fields.values()):
            raise ValueError("types")
    except (ValueError, binascii.Error, TypeError, AttributeError):
        raise InvalidSetupCode("The setup code is incomplete or damaged. Copy the whole code and try again.") from None
    if not fields.get("host") or not fields.get("client_id") or not fields.get("client_secret") or not (
        fields.get("project_id") or fields.get("project_slug")
    ):
        raise InvalidSetupCode("The setup code has missing settings. Ask for a new one.")
    settings = InfisicalSettings(**fields)
    if not settings.host.startswith("https://"):
        raise InvalidSetupCode("The setup code has an insecure server address. Ask for a new one.")
    return settings


def main() -> int:
    """Ask for the machine identity (defaults from the environment or .env) and print its setup code."""
    load_env_file()

    def ask(label: str, name: str) -> str:
        default = os.environ.get(name, "")
        print(f"{label}{f' [{default}]' if default else ''}: ", end="", file=sys.stderr, flush=True)
        return sys.stdin.readline().strip() or default

    env = dict(os.environ)
    env["INFISICAL_HOST"] = ask("Infisical server URL", "INFISICAL_HOST")
    env["INFISICAL_UNIVERSAL_AUTH_CLIENT_ID"] = ask("Client ID", "INFISICAL_UNIVERSAL_AUTH_CLIENT_ID")
    # Never defaults to the secret in .env: each computer should get its own, so it can be revoked alone.
    env["INFISICAL_UNIVERSAL_AUTH_CLIENT_SECRET"] = getpass.getpass(
        "Client secret made for this computer (hidden): ").strip()
    if not env.get("INFISICAL_PROJECT_SLUG"):
        env["INFISICAL_PROJECT_ID"] = ask("Project ID", "INFISICAL_PROJECT_ID")
    try:
        settings = InfisicalSettings.from_env(env)
        if settings is None:
            raise SecretsError("The client ID and client secret are both needed")
        code = encode(settings)
        decode(code)  # refuse to hand out a code the app would reject
    except SecretsError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print("\nSetup code (treat it like a password):", file=sys.stderr)
    print(code)
    return 0


if __name__ == "__main__":
    sys.exit(main())
