"""Keeps the setup code in the operating system's credential store.

Windows Credential Manager on Windows, the login Keychain on macOS, and the
Secret Service (e.g. GNOME Keyring) on Linux, through ``keyring``.
"""

from __future__ import annotations

from .secrets import InfisicalSettings, SecretsError

SERVICE = "cardprint"
ACCOUNT = "infisical"


def save(settings: InfisicalSettings) -> None:
    from .setup_code import encode

    try:
        import keyring

        keyring.set_password(SERVICE, ACCOUNT, encode(settings))
    except Exception as e:  # backends raise their own types besides KeyringError
        raise SecretsError(f"Could not save to this computer's credential store: {e}") from e


def load() -> InfisicalSettings | None:
    """The saved settings, or None if this computer has not been set up."""
    from .setup_code import decode

    try:
        import keyring

        code = keyring.get_password(SERVICE, ACCOUNT)
    except Exception as e:
        raise SecretsError(f"Could not read this computer's credential store: {e}") from e
    return decode(code) if code else None


def check() -> str:
    """Write, read and delete a dummy value. Returns the backend's name (for the self-test)."""
    import keyring

    service, value = f"{SERVICE}-self-test", "x" * 400  # about as long as a real setup code
    keyring.set_password(service, ACCOUNT, value)
    try:
        if keyring.get_password(service, ACCOUNT) != value:
            raise RuntimeError("the credential store returned another value than was saved")
    finally:
        keyring.delete_password(service, ACCOUNT)
    return keyring.get_keyring().name
