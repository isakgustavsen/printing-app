import json

import httpx
import pytest

from cardprint.secrets import (
    EnvProvider,
    InfisicalProvider,
    InfisicalSettings,
    MissingSecret,
    Secrets,
    SecretsError,
    load_secrets,
)

INFISICAL_ENV = {
    "INFISICAL_UNIVERSAL_AUTH_CLIENT_ID": "cid",
    "INFISICAL_UNIVERSAL_AUTH_CLIENT_SECRET": "csecret",
    "INFISICAL_PROJECT_ID": "proj",
    "INFISICAL_HOST": "https://infisical.example.com",
}


class FakeInfisical:
    """A mock Infisical server behind httpx.MockTransport."""

    def __init__(self, secrets, *, expires_in=7200, login_status=200):
        self.store = secrets
        self.expires_in = expires_in
        self.login_status = login_status
        self.logins = 0
        self.lookups: list[httpx.Request] = []
        self.revoked: set[str] = set()

    def token(self):
        return f"tok{self.logins}"

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/auth/universal-auth/login":
            assert request.method == "POST"
            body = json.loads(request.content)
            if self.login_status != 200 or body != {"clientId": "cid", "clientSecret": "csecret"}:
                return httpx.Response(self.login_status if self.login_status != 200 else 401)
            self.logins += 1
            return httpx.Response(
                200,
                json={"accessToken": self.token(), "expiresIn": self.expires_in,
                      "accessTokenMaxTTL": 2592000, "tokenType": "Bearer"},
            )
        prefix = "/api/v3/secrets/raw/"
        if request.url.path.startswith(prefix):
            self.lookups.append(request)
            auth = request.headers.get("authorization", "")
            if auth != f"Bearer {self.token()}" or self.token() in self.revoked:
                return httpx.Response(401)
            name = request.url.path[len(prefix):]
            if name not in self.store:
                return httpx.Response(404, json={"message": "Secret not found"})
            return httpx.Response(200, json={"secret": {"secretKey": name, "secretValue": self.store[name]}})
        return httpx.Response(500)


def provider(fake, cache_ttl=300, **env):
    settings = InfisicalSettings.from_env({**INFISICAL_ENV, **env})
    return InfisicalProvider(settings, cache_ttl=cache_ttl, transport=httpx.MockTransport(fake))


def test_env_only_when_no_identity():
    s = load_secrets({"FIONA_XAPI_KEY": "k"})
    assert [p.name for p in s.providers] == ["environment"]
    assert s.require("FIONA_XAPI_KEY") == "k"
    with pytest.raises(MissingSecret, match="FIONA_XAPI_URL"):
        s.require("FIONA_XAPI_URL")


def test_identity_without_project_is_an_error():
    with pytest.raises(SecretsError, match="PROJECT"):
        load_secrets({k: v for k, v in INFISICAL_ENV.items() if k != "INFISICAL_PROJECT_ID"})


def test_identity_without_host_is_an_error():
    with pytest.raises(SecretsError, match="INFISICAL_HOST"):
        load_secrets({k: v for k, v in INFISICAL_ENV.items() if k != "INFISICAL_HOST"})


def test_settings_defaults_and_overrides():
    s = InfisicalSettings.from_env(INFISICAL_ENV)
    assert (s.environment, s.secret_path, s.host) == ("prod", "/", "https://infisical.example.com")
    s = InfisicalSettings.from_env(
        {**INFISICAL_ENV, "INFISICAL_ENVIRONMENT": "dev", "INFISICAL_SECRET_PATH": "/cardprint",
         "INFISICAL_HOST": "https://other.example.com/"}
    )
    assert (s.environment, s.secret_path, s.host) == ("dev", "/cardprint", "https://other.example.com")


def test_lookup_request_shape():
    fake = FakeInfisical({"FIONA_XAPI_KEY": "from-infisical"})
    p = provider(fake, INFISICAL_ENVIRONMENT="dev", INFISICAL_SECRET_PATH="/cardprint")
    assert p.get("FIONA_XAPI_KEY") == "from-infisical"
    req = fake.lookups[0]
    assert req.url.host == "infisical.example.com"
    assert req.url.path == "/api/v3/secrets/raw/FIONA_XAPI_KEY"
    assert req.url.params["workspaceId"] == "proj"
    assert req.url.params["environment"] == "dev"
    assert req.url.params["secretPath"] == "/cardprint"
    assert "workspaceSlug" not in req.url.params


def test_project_slug_used_when_no_id():
    fake = FakeInfisical({"A": "1"})
    env = {k: v for k, v in INFISICAL_ENV.items() if k != "INFISICAL_PROJECT_ID"}
    p = InfisicalProvider(InfisicalSettings.from_env({**env, "INFISICAL_PROJECT_SLUG": "cardprint"}),
                          transport=httpx.MockTransport(fake))
    assert p.get("A") == "1"
    assert fake.lookups[0].url.params["workspaceSlug"] == "cardprint"


def test_missing_secret_is_none_and_one_login():
    fake = FakeInfisical({"A": "1"})
    p = provider(fake)
    assert p.get("A") == "1"
    assert p.get("MISSING") is None
    assert fake.logins == 1


def test_cache():
    fake = FakeInfisical({"A": "1"})
    p = provider(fake)
    p.get("A")
    p.get("A")
    assert len(fake.lookups) == 1
    p = provider(fake, cache_ttl=0)
    p.get("A")
    p.get("A")
    assert len(fake.lookups) == 3


def test_relogin_when_token_near_expiry():
    fake = FakeInfisical({"A": "1"}, expires_in=30)  # shorter than the refresh margin
    p = provider(fake, cache_ttl=0)
    p.get("A")
    p.get("A")
    assert fake.logins == 2


def test_relogin_on_401():
    fake = FakeInfisical({"A": "1"})
    p = provider(fake, cache_ttl=0)
    p.get("A")
    fake.revoked.add(fake.token())
    assert p.get("A") == "1"
    assert fake.logins == 2


def test_login_failure_is_reported():
    with pytest.raises(SecretsError, match="login failed"):
        provider(FakeInfisical({}, login_status=401)).get("A")


def test_forbidden_is_reported():
    def handler(request):
        if request.url.path.endswith("/login"):
            return httpx.Response(200, json={"accessToken": "t", "expiresIn": 7200})
        return httpx.Response(403)

    p = InfisicalProvider(InfisicalSettings.from_env(INFISICAL_ENV), transport=httpx.MockTransport(handler))
    with pytest.raises(SecretsError, match="403"):
        p.get("A")


def test_network_error_is_reported():
    def handler(request):
        raise httpx.ConnectError("no route")

    p = InfisicalProvider(InfisicalSettings.from_env(INFISICAL_ENV), transport=httpx.MockTransport(handler))
    with pytest.raises(SecretsError, match="Could not reach"):
        p.get("A")


def test_env_wins_over_infisical():
    fake = FakeInfisical({"FIONA_XAPI_KEY": "from-infisical", "FIONA_XAPI_URL": "https://x/api"})
    s = Secrets([EnvProvider({"FIONA_XAPI_KEY": "from-env"}), provider(fake)])
    assert s.require("FIONA_XAPI_KEY") == "from-env"
    assert s.require("FIONA_XAPI_URL") == "https://x/api"
    s.close()


def test_env_file_parsing_and_precedence(tmp_path):
    from cardprint.secrets import load_env_file

    f = tmp_path / ".env"
    f.write_text(
        "# comment\n\n"
        "INFISICAL_PROJECT_ID=proj\n"
        "export INFISICAL_UNIVERSAL_AUTH_CLIENT_ID='cid'\n"
        'INFISICAL_UNIVERSAL_AUTH_CLIENT_SECRET="from file"\n'
        "INFISICAL_ENVIRONMENT=dev  # inline comment\n"
        "# INFISICAL_HOST=https://example.invalid\n"
        "EMPTY_IN_ENV=filled\n"
    )
    env = {"INFISICAL_UNIVERSAL_AUTH_CLIENT_SECRET": "from shell", "EMPTY_IN_ENV": ""}
    assert load_env_file([tmp_path / "missing", f], env) == f
    assert env == {
        "INFISICAL_PROJECT_ID": "proj",
        "INFISICAL_UNIVERSAL_AUTH_CLIENT_ID": "cid",
        "INFISICAL_UNIVERSAL_AUTH_CLIENT_SECRET": "from shell",  # the environment wins
        "INFISICAL_ENVIRONMENT": "dev",
        "EMPTY_IN_ENV": "filled",
    }
    assert load_env_file([tmp_path / "missing"], {}) is None


def test_missing_secret_hints_at_infisical_setup():
    with pytest.raises(MissingSecret, match=r"Infisical is not configured.*\.env"):
        load_secrets({}).require("FIONA_XAPI_KEY")
