import os
import tempfile

import pytest

# Tests must never traverse or mutate a real profile.
_TEST_PROFILE = tempfile.TemporaryDirectory(prefix="pts-sandbox-")
os.environ["PTS_HOME"] = _TEST_PROFILE.name
os.environ["PYTEST_QT_API"] = "pyside6"


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    from studio import settings, store, vocabulary

    monkeypatch.setattr(store, "DB", tmp_path / "tasks.sqlite")
    monkeypatch.setattr(vocabulary, "PATH", tmp_path / "vocab" / "current.json")
    monkeypatch.setattr(settings, "FILE", tmp_path / "preferences.json")
    store.initialize()
