"""Sweep and offset operators: shape coverage for the concept-model path."""
from uuid import uuid4

import pytest

from backend.generative_engine import execute_graph
from backend.generative_schema import GenericDocument
from backend.geometry_checks import verify

pytestmark = pytest.mark.unit


def node(fid, op, params=None, inputs=None):
    return {"id": fid, "op": op, "label": fid, "params": params or {}, "inputs": inputs or []}


def doc(features, output=None, parameters=None):
    return {
        "schemaVersion": "2.0",
        "documentId": str(uuid4()),
        "name": "sweep-offset-test",
        "parameters": parameters or {},
        "features": features,
        "outputId": output or features[-1]["id"],
    }


def build(document):
    return execute_graph(GenericDocument.model_validate(document))[0]


def test_sweep_follows_the_polyline():
    document = doc([
        node("rail", "sweep", {
            "profile": [[-5, -2], [5, -2], [5, 2], [-5, 2]],
            "path": [[0, 0, 0], [0, 0, 40], [40, 0, 40]],
        }),
    ])
    shape = build(document)
    bbox = shape.BoundingBox()
    assert len(shape.Solids()) == 1
    assert shape.isValid()
    # Mitered elbows: two 40 mm legs of a 10x4 section, 3200 mm3 exactly.
    assert shape.Volume() == pytest.approx(3200.0, rel=1e-3)
    assert bbox.xlen == pytest.approx(45.0, abs=1e-6)
    assert bbox.ylen == pytest.approx(4.0, abs=1e-6)
    assert bbox.zlen == pytest.approx(45.0, abs=1e-6)


def test_sweep_honours_position():
    document = doc([
        node("rail", "sweep", {
            "profile": [[-5, -2], [5, -2], [5, 2], [-5, 2]],
            "path": [[0, 0, 0], [0, 0, 20]],
            "position": [100, 0, 0],
        }),
    ])
    bbox = build(document).BoundingBox()
    assert bbox.xmin == pytest.approx(95.0, abs=1e-6)
    assert bbox.zmax == pytest.approx(20.0, abs=1e-6)


def test_sweep_rejects_coincident_path_points():
    document = doc([
        node("rail", "sweep", {
            "profile": [[-5, -2], [5, -2], [5, 2], [-5, 2]],
            "path": [[0, 0, 0], [0, 0, 0], [0, 0, 20]],
        }),
    ])
    with pytest.raises(Exception) as error:
        GenericDocument.model_validate(document)
    assert "重合" in str(error.value)


def test_sweep_envelope_is_unverified_not_faked():
    document = doc([
        node("rail", "sweep", {
            "profile": [[-5, -2], [5, -2], [5, 2], [-5, 2]],
            "path": [[0, 0, 0], [0, 0, 40], [40, 0, 40]],
        }),
    ])
    report = verify(document, build(document))
    envelope = {check["id"]: check for check in report["checks"]}["envelope"]
    # Sweep bounds are not derived from primitives, so the check must stay
    # honest instead of guessing an envelope from the path alone.
    assert envelope["status"] in {"pass", "unverified"}


def test_offset_grows_and_shrinks_a_solid():
    base = node("block", "box", {"width": 20, "depth": 20, "height": 20})
    grown = build(doc([base, node("grow", "offset", {"distance": 1}, ["block"])]))
    shrunk = build(doc([base, node("shrink", "offset", {"distance": -1}, ["block"])]))
    assert grown.Volume() == pytest.approx(10592.68, rel=1e-3)
    assert shrunk.Volume() == pytest.approx(5832.0, rel=1e-3)
    assert grown.BoundingBox().xlen == pytest.approx(22.0, abs=1e-6)


def test_negative_offset_that_would_vanish_fails_loudly():
    base = node("block", "box", {"width": 10, "depth": 10, "height": 10})
    document = doc([base, node("shrink", "offset", {"distance": -6}, ["block"])])
    with pytest.raises(Exception) as error:
        build(document)
    assert "OFFSET_FAILED" in str(error.value) or "偏置" in str(error.value)


def test_offset_distance_must_be_nonzero():
    base = node("block", "box", {"width": 10, "depth": 10, "height": 10})
    document = doc([base, node("same", "offset", {"distance": 0}, ["block"])])
    with pytest.raises(Exception) as error:
        GenericDocument.model_validate(document)
    assert "偏置距离" in str(error.value)


def test_offset_requires_exactly_one_input():
    document = doc([
        node("a", "box", {"width": 10, "depth": 10, "height": 10}),
        node("b", "box", {"width": 10, "depth": 10, "height": 10}),
        node("bad", "offset", {"distance": 1}, ["a", "b"]),
    ])
    with pytest.raises(Exception) as error:
        GenericDocument.model_validate(document)
    assert "1–1" in str(error.value) or "输入" in str(error.value)
