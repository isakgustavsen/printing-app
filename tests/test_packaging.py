import json
import sys
from pathlib import Path


def test_self_test_passes_from_source(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("CARDPRINT_ENV_FILE", str(tmp_path / "none.env"))  # do not read the developer's .env
    from cardprint.selftest import run

    report = tmp_path / "report.json"
    code = run(str(report))
    data = json.loads(report.read_text())
    assert code == 0, json.dumps(data, indent=1)
    assert set(data["checks"]) == {"template", "render", "evolis_sdk", "window", "settings"}
    settings = data["checks"]["settings"]["result"]  # paths and yes/no only, never secret values
    assert set(settings) == {"env_file_searched", "env_file_loaded", "infisical_configured", "fiona_in_environment"}
    assert isinstance(settings["infisical_configured"], bool) and isinstance(settings["fiona_in_environment"], bool)


def test_env_file_next_to_packaged_exe(tmp_path, monkeypatch):
    from cardprint.secrets import env_file_candidates

    monkeypatch.delenv("CARDPRINT_ENV_FILE", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "CardPrint.exe"))
    assert tmp_path.resolve() / ".env" in [Path(p) for p in env_file_candidates()]


def test_rotation_can_be_set_in_env(monkeypatch, tmp_path):
    from cardprint.app import load_template

    monkeypatch.setenv("CARDPRINT_TEMPLATE", str(tmp_path / "none.json"))  # use the bundled template
    monkeypatch.setenv("CARDPRINT_ROTATE_BACK_180", "1")
    t = load_template()
    assert t.rotate_back_180 is True and t.rotate_front_180 is False


def test_env_file_next_to_mac_app_bundle(tmp_path, monkeypatch):
    from cardprint.secrets import env_file_candidates

    exe = tmp_path / "CardPrint.app" / "Contents" / "MacOS" / "CardPrint"
    monkeypatch.delenv("CARDPRINT_ENV_FILE", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    assert tmp_path.resolve() / ".env" in [Path(p) for p in env_file_candidates()]
