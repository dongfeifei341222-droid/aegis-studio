"""Bill of materials numbers, CSV and assembly integration."""
from uuid import uuid4

import pytest

from backend.assembly import build_assembly
from backend.bom import build_bom, bom_rows, bom_summary, render_bom_csv, resolve_density

pytestmark = pytest.mark.unit


def node(fid, op, params=None, inputs=None):
    return {"id": fid, "op": op, "label": fid, "params": params or {}, "inputs": inputs or []}


def doc(features, output=None):
    return {
        "schemaVersion": "2.0",
        "documentId": str(uuid4()),
        "name": "bom-test",
        "parameters": {},
        "features": features,
        "outputId": output or features[-1]["id"],
    }


def block(side, height):
    return doc([node("base", "box", {"width": side, "depth": side, "height": height})])


BODIES = [
    {"id": "plate", "name": "底板", "stats": {"volumeMm3": 100000.0, "bboxMm": {"x": 100, "y": 100, "z": 10}}},
    {"id": "boss", "name": "凸台", "stats": {"volumeMm3": 50000.0, "bboxMm": {"x": 20, "y": 20, "z": 30}}},
]


def test_mass_uses_the_requested_material():
    rows, notes = bom_rows(BODIES, {"plate": "aluminum", "boss": "steel"})
    assert rows[0]["material"] == "aluminum"
    assert rows[0]["massKg"] == pytest.approx(100000.0 * 2.70e-6)
    assert rows[1]["massKg"] == pytest.approx(50000.0 * 7.85e-6)
    assert notes == []


def test_unknown_material_falls_back_and_says_so():
    rows, notes = bom_rows(BODIES, {"plate": "unobtainium"})
    assert rows[0]["densityKgPerMm3"] == pytest.approx(7.85e-6)
    assert rows[0]["massKg"] == pytest.approx(100000.0 * 7.85e-6)
    assert notes and "unobtainium" in notes[0]
    assert resolve_density(None)[1] == ""


def test_summary_and_csv_carry_every_part():
    bom = build_bom(BODIES, {"plate": "aluminum"})
    summary = bom["summary"]
    assert summary["partCount"] == 2
    assert summary["totalVolumeMm3"] == pytest.approx(150000.0)
    assert summary["massByMaterialKg"]["steel"] == pytest.approx(50000.0 * 7.85e-6)
    lines = bom["csv"].splitlines()
    assert lines[0].startswith("序号,零件编号,名称,材料")
    assert len(lines) == 4
    assert "底板" in lines[1] and "合计" in lines[3]


def test_names_with_commas_are_quoted():
    rows, _ = bom_rows([{"id": "x", "name": "板,带孔", "stats": {"volumeMm3": 10.0, "bboxMm": {}}}])
    text = render_bom_csv(rows, bom_summary(rows))
    assert '"板,带孔"' in text


def test_assembly_result_carries_a_bom_with_real_volumes():
    result = build_assembly(
        [
            {"id": "left", "document": block(20, 10)},
            {"id": "right", "document": block(20, 10), "placement": {"translation": [40, 0, 0]}},
        ],
        materials={"left": "aluminum"},
    )
    assert result["status"] == "ok", result["diagnostics"]
    bom = result["bom"]
    assert bom["summary"]["partCount"] == 2
    assert bom["summary"]["totalVolumeMm3"] == pytest.approx(8000.0)
    assert bom["rows"][0]["material"] == "aluminum"
    assert bom["rows"][0]["massKg"] == pytest.approx(4000.0 * 2.70e-6)
    assert "合计" in bom["csv"]
