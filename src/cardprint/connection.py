"""Connects to Fiona with the configured secrets."""

from __future__ import annotations

from .fiona import FionaClient
from .secrets import InfisicalProvider, InfisicalSettings, Secrets, load_secrets


def _client(secrets: Secrets) -> FionaClient:
    try:
        return FionaClient(secrets.require("FIONA_XAPI_URL"), secrets.require("FIONA_XAPI_KEY"))
    finally:
        secrets.close()


def connect() -> FionaClient:
    """A client from the environment, .env or the credential store. Does not contact Fiona."""
    return _client(load_secrets())


def connect_with(settings: InfisicalSettings) -> FionaClient:
    """A client from these settings only, after checking that Infisical and Fiona both accept them."""
    client = _client(Secrets([InfisicalProvider(settings)]))
    try:
        client.list_guestbooks()
    except Exception:
        client.close()
        raise
    return client
