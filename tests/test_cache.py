"""Tests for cache counters and the /api/cache endpoints."""
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.generative_engine import (
    build_generated,
    clear_generated_cache,
    generated_cache_info,
)
from backend.main import app

pytestmark = pytest.mark.unit


def doc(name="cache probe"):
    return {
        "schemaVersion": "2.0",
        "documentId": str(uuid4()),
        "name": name,
        "parameters": {"w": 60, "h": 8},
        "features": [
            {"id": "plate", "op": "box", "label": "plate",
             "params": {"width": "$w", "depth": 40, "height": "$h"}, "inputs": []},
            {"id": "bore", "op": "cylinder", "label": "bore",
             "params": {"diameter": 20, "height": "$h", "position": [0, 0, -2]}, "inputs": []},
            {"id": "cut", "op": "cut", "label": "cut", "params": {}, "inputs": ["plate", "bore"]},
        ],
        "outputId": "cut",
    }


def test_second_identical_build_hits_the_shape_cache():
    clear_generated_cache()
    first = build_generated(doc(), exports=("mesh",))
    second = build_generated(doc(), exports=("mesh",))

    assert first["status"] == "ok" and second["status"] == "ok"
    assert first["stats"]["cacheHits"] == 0
    assert second["stats"]["cacheHits"] == 3
    info = generated_cache_info()
    assert info["hits"] == 3
    assert info["misses"] == 3
    assert info["entries"] == 3
    assert info["hitRate"] == pytest.approx(0.5)


def test_changed_parameter_misses_and_clearing_resets_counters():
    clear_generated_cache()
    build_generated(doc(), exports=("mesh",))
    changed = doc()
    changed["parameters"]["w"] = 80
    build_generated(changed, exports=("mesh",))
    info = generated_cache_info()
    # Only the plate changes; the bore is untouched and the cut inherits the new
    # parent hash, so one feature is still a cache hit.
    assert info["misses"] == 5 and info["hits"] == 1

    clear_generated_cache()
    cleared = generated_cache_info()
    assert cleared == {"entries": 0, "maxEntries": 128, "hits": 0, "misses": 0, "lookups": 0, "hitRate": 0.0}


def test_cache_endpoints_report_and_clear():
    clear_generated_cache()
    with TestClient(app) as client:
        build_generated(doc(), exports=("mesh",))
        build_generated(doc(), exports=("mesh",))

        status = client.get("/api/cache")
        assert status.status_code == 200
        payload = status.json()
        assert payload["hits"] == 3 and payload["entries"] == 3

        cleared = client.post("/api/cache/clear")
        assert cleared.status_code == 200
        assert cleared.json()["cache"]["entries"] == 0
        assert client.get("/api/cache").json()["hits"] == 0
