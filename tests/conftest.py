from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import SyntheticGame, create_synthetic_game  # noqa: E402


@pytest.fixture(scope="session")
def synthetic_game(tmp_path_factory: pytest.TempPathFactory) -> SyntheticGame:
    root = tmp_path_factory.mktemp("synthetic")
    return create_synthetic_game(root)
