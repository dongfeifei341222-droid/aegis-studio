"""Engineering checks beyond a valid solid and a matching bounding box."""

import json
from pathlib import Path

import pytest

from scripts.verify_geometry import check_negative
from scripts.verify_phase1 import check_build

GOLDEN = Path(__file__).parent / "golden"
INVALID = Path(__file__).parent / "golden_invalid"


@pytest.mark.golden
@pytest.mark.roundtrip
@pytest.mark.parametrize("path", sorted(GOLDEN.glob("*.json")), ids=lambda path: path.stem)
def test_engineering_geometry_and_exports(client, path, tmp_path):
    case = json.loads(path.read_text(encoding="utf-8"))
    result = check_build(client, case, tmp_path)
    assert result["passed"], f"{case['id']}: {result['errors']}"
    assert result["materialProbes"]
    assert all(probe["passed"] for probe in result["materialProbes"])
    assert result["stlParsed"]["triangleCount"] > 0


@pytest.mark.contract
@pytest.mark.parametrize("path", sorted(INVALID.glob("*.json")), ids=lambda path: path.stem)
def test_illegal_geometry_and_true_kernel_failure(client, path):
    result = check_negative(client, json.loads(path.read_text(encoding="utf-8")))
    assert result["passed"], f"{path.stem}: {result['errors']}"

