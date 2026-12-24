"""Finding the installed Meko: its installer's folder is not on every PATH."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from dejafix import meko


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("PATH", str(tmp_path / "nothing-here"))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    return tmp_path


def test_meko_is_found_where_its_installer_puts_it(home: Path) -> None:
    command = home / ".local/bin/meko"
    command.parent.mkdir(parents=True)
    command.write_text("#!/bin/sh\n")
    assert meko.meko_command() == str(command)


def test_a_missing_meko_is_said_in_one_sentence(home: Any) -> None:
    with pytest.raises(meko.MekoError, match="Meko is not installed"):
        meko.meko_command()
