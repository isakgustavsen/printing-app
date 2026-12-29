import base64
import json
import os
import zlib

import pytest

from cardprint import credentials, dialogs, setup_code
from cardprint.options import OPTIONS, Options
from cardprint.secrets import InfisicalSettings, NotConfigured, SecretsError, load_secrets
from cardprint.setup_code import PREFIX, InvalidSetupCode, decode, encode

SETTINGS = InfisicalSettings("cid", "csecret-æ", "https://infisical.example.com", project_id="proj")


@pytest.fixture
def no_env(monkeypatch, tmp_path):
    """No settings in the environment, and none left behind by a loaded .env."""
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("INFISICAL_", "FIONA_", "CARDPRINT_"))}
    clean.update(CARDPRINT_ENV_FILE=str(tmp_path / "none.env"), QT_QPA_PLATFORM="offscreen")
    monkeypatch.setattr(os, "environ", clean)


@pytest.fixture
def qt(no_env, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication(["test"])


def _code(data):
    body = json.dumps(data).encode()
    return PREFIX + base64.urlsafe_b64encode(zlib.crc32(body).to_bytes(4, "big") + body).decode().rstrip("=")


# -- setup codes --


@pytest.mark.parametrize("settings", [
    SETTINGS,
    InfisicalSettings("c", "s", "https://h.example", project_slug="slug", environment="dev", secret_path="/x"),
])
def test_code_round_trip(settings):
    code = encode(settings)
    assert decode(code) == settings
    assert decode(f"  {code[:20]}\r\n{code[20:]}\n") == settings  # wrapped by a mail app


@pytest.mark.parametrize("damage", [lambda c: c[:-3], lambda c: c[:30] + ("A" if c[30] != "A" else "B") + c[31:],
                                    lambda c: PREFIX, lambda c: c + "é", lambda c: "hello", lambda c: ""])
def test_damaged_codes_are_refused_without_echoing_them(damage):
    code = damage(encode(SETTINGS))
    with pytest.raises(InvalidSetupCode) as e:
        decode(code)
    assert len(code) < 12 or code[11:] not in str(e.value)


@pytest.mark.parametrize("data", [[], {"i": "c", "s": "s", "p": "p"}, {"i": "c", "s": "s", "h": "https://h"},
                                  {"i": "c", "p": "p", "h": "https://h"},
                                  {"i": 1, "s": "s", "p": "p", "h": "https://h"},
                                  {"i": "c", "s": "s", "p": "p", "h": "http://plain.example"}])
def test_codes_with_bad_contents_are_refused(data):
    with pytest.raises(InvalidSetupCode):
        decode(_code(data))


def test_command_prints_only_the_code_on_stdout(no_env, monkeypatch, capsys):
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO("https://h.example\ncid\nproj\n"))
    monkeypatch.setattr("getpass.getpass", lambda prompt: "new-secret")
    assert setup_code.main() == 0
    out = capsys.readouterr()
    assert decode(out.out.strip()) == InfisicalSettings("cid", "new-secret", "https://h.example", project_id="proj")
    assert "new-secret" not in out.err


# -- where the settings come from --


def test_saved_code_is_used_when_there_is_no_env(no_env):
    with pytest.raises(NotConfigured):
        load_secrets().require("FIONA_XAPI_URL")
    credentials.save(SETTINGS)
    assert load_secrets().providers[1].settings == SETTINGS


def test_environment_wins_over_saved_code(no_env, monkeypatch):
    credentials.save(SETTINGS)
    for key, value in {"CLIENT_ID": "env", "CLIENT_SECRET": "env"}.items():
        monkeypatch.setitem(os.environ, f"INFISICAL_UNIVERSAL_AUTH_{key}", value)
    monkeypatch.setitem(os.environ, "INFISICAL_PROJECT_ID", "env")
    monkeypatch.setitem(os.environ, "INFISICAL_HOST", "https://env.example")
    assert load_secrets().providers[1].settings.client_id == "env"


def test_broken_credential_store_is_not_reported_as_a_new_computer(no_env, monkeypatch):
    def broken(*_):
        raise RuntimeError("locked")

    monkeypatch.setattr("keyring.get_password", broken)
    with pytest.raises(SecretsError, match="locked") as e:
        load_secrets()
    assert not isinstance(e.value, NotConfigured)


# -- dialogs --


class FakeClient:
    closed = False

    def close(self):
        self.closed = True


class Later:
    """Stands in for MainWindow._run: the test decides when the job finishes."""

    def __call__(self, fn, done, failed):
        self.done, self.failed = done, failed


def test_dialog_saves_only_after_the_check_passes(qt):
    run = Later()
    d = dialogs.ConnectionDialog(run)
    d.code.setText(encode(SETTINGS))
    d._connect()
    assert not d.connect_btn.isEnabled() and credentials.load() is None
    run.failed("Infisical login failed (401)")
    assert "401" in d.status.text() and d.connect_btn.isEnabled() and credentials.load() is None
    d._connect()
    client = FakeClient()
    run.done(client)
    assert d.client is client and d.result() and credentials.load() == SETTINGS


def test_enter_connects(qt):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeyEvent

    run = Later()
    d = dialogs.ConnectionDialog(run)
    d.show()
    d.code.setText(encode(SETTINGS))
    qt.sendEvent(d, QKeyEvent(QKeyEvent.KeyPress, Qt.Key_Return, Qt.NoModifier))
    assert hasattr(run, "done") and d.isVisible()
    d.reject()


def test_dialog_cancelled_during_the_check_saves_nothing(qt):
    run, client = Later(), FakeClient()
    d = dialogs.ConnectionDialog(run)
    d.code.setText(encode(SETTINGS))
    d._connect()
    d.reject()
    run.done(client)
    assert credentials.load() is None and client.closed and d.client is None


def test_dialog_is_disabled_when_env_decides(qt, monkeypatch):
    monkeypatch.setattr(dialogs, "configured_by_environment", lambda: True)
    d = dialogs.ConnectionDialog(Later())
    assert not d.connect_btn.isEnabled() and ".env" in d.status.text()


CURRENT = {"rotate_front_180": False, "rotate_back_180": False, "manual_duplex": True, "manual_input": "MANUAL"}


def test_options_dialog_saves_only_changes(qt, tmp_path):
    path = tmp_path / "options.json"
    d = dialogs.OptionsDialog(Options(path), CURRENT)
    d.back.setChecked(True)
    d.feed.setCurrentIndex(1)
    d._save()
    assert json.loads(path.read_text()) == {"rotate_back_180": True, "manual_input": "FEEDER"}
    assert Options(path).get("rotate_back_180", False) is True


def test_options_env_wins_and_locks_the_control(qt, tmp_path, monkeypatch):
    path = tmp_path / "options.json"
    Options(path).save({"rotate_back_180": True})
    monkeypatch.setitem(os.environ, "CARDPRINT_ROTATE_BACK_180", "0")
    o = Options(path)
    assert o.get("rotate_back_180", True) is False
    d = dialogs.OptionsDialog(o, CURRENT)
    assert not d.back.isEnabled() and d.front.isEnabled()


@pytest.mark.parametrize("text", ["{broken", "[]", '{"rotate_back_180": "yes", "other": 1}', '{"manual_input": []}'])
def test_bad_options_file_is_ignored(tmp_path, text):
    path = tmp_path / "options.json"
    path.write_text(text)
    assert all(Options(path).get(name, "default") == "default" for name in OPTIONS)


def test_options_apply_without_a_restart(qt, tmp_path, monkeypatch):
    from PySide6.QtCore import QThreadPool

    from cardprint.app import Backends, MainWindow, load_template
    from cardprint.fiona import CardHolder, PersonKind
    from cardprint.service import CardService, PreparedCard, PrintLog, render_card

    monkeypatch.setattr(MainWindow, "reload_people", lambda self: None)
    monkeypatch.setattr(MainWindow, "reload_printers", lambda self: None)
    options = Options(tmp_path / "options.json")
    service = CardService(None, load_template(options), PrintLog(tmp_path / "log"))
    w = MainWindow(service, Backends(tmp_path, options), None, options)
    holder = CardHolder(PersonKind.ACCREDITATION, "1", "Test", badge_type="Press", qr_code="Q", ref_code="Q")
    w._show_prepared(PreparedCard(holder, None, render_card(holder, None, service.template)))
    before = w.prepared.card.printer_images()[1].tobytes()
    options.save({"rotate_back_180": True, "manual_duplex": False, "manual_input": "FEEDER"})
    w._apply_options()
    assert w.prepared.card.printer_images()[1].tobytes() != before
    assert service.manual_duplex is False
    if w.backends.evolis is not None:
        assert w.backends.evolis.manual_input == "FEEDER"
    QThreadPool.globalInstance().waitForDone(5000)
    w.close()


# -- the connection check --


@pytest.mark.parametrize("fiona_status", [200, 401])
def test_connect_with_checks_infisical_and_fiona(monkeypatch, fiona_status):
    import httpx

    from cardprint import connection
    from cardprint.fiona import FionaClient, FionaError

    def server(request):
        if request.url.host == "fiona.example":
            assert request.headers["X-ApiKey"] == "key"
            return httpx.Response(fiona_status, json=[])
        if request.url.path.endswith("/login"):
            return httpx.Response(200, json={"accessToken": "t", "expiresIn": 7200})
        value = "https://fiona.example/api" if request.url.path.endswith("_URL") else "key"
        return httpx.Response(200, json={"secret": {"secretValue": value}})

    transport = httpx.MockTransport(server)
    provider = connection.InfisicalProvider
    monkeypatch.setattr(connection, "InfisicalProvider", lambda s: provider(s, transport=transport))
    monkeypatch.setattr(connection, "FionaClient", lambda url, key: FionaClient(url, key, transport=transport))
    if fiona_status == 200:
        connection.connect_with(SETTINGS).close()
    else:
        with pytest.raises(FionaError, match="API key"):
            connection.connect_with(SETTINGS)
