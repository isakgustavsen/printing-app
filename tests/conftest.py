import keyring
import pytest
from keyring.backend import KeyringBackend


class MemoryKeyring(KeyringBackend):
    priority = 1
    name = "memory"

    def __init__(self):
        super().__init__()
        self.values = {}

    def get_password(self, service, username):
        return self.values.get((service, username))

    def set_password(self, service, username, password):
        self.values[service, username] = password

    def delete_password(self, service, username):
        del self.values[service, username]


@pytest.fixture(autouse=True)
def isolated(tmp_path_factory, monkeypatch):
    """Keep tests away from the developer's credential store and app data folder."""
    home = str(tmp_path_factory.mktemp("appdata"))
    monkeypatch.setattr("cardprint.service.user_data_dir", lambda *a, **k: home)
    monkeypatch.setattr("cardprint.secrets.user_data_dir", lambda *a, **k: home)
    previous, memory = keyring.get_keyring(), MemoryKeyring()
    keyring.set_keyring(memory)
    yield memory
    keyring.set_keyring(previous)
