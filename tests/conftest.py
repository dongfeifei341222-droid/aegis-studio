"""Shared test client and the ten initial legal regression documents."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.main import app


GOLDEN_DIR = Path(__file__).parent / "golden"


@pytest.fixture
def client():
    # No connection to/restart of the user's running server is required.
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(params=sorted(GOLDEN_DIR.glob("*.json")), ids=lambda p: p.stem)
def golden_case(request):
    return json.loads(request.param.read_text(encoding="utf-8"))

