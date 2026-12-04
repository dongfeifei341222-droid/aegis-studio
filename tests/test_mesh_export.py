"""GLB / 3MF writers validate the mesh and produce loadable files."""
import io
import json
import struct
import zipfile

import pytest

from backend.mesh_export import MeshExportError, glb_bytes, threemf_bytes, write_3mf, write_glb

pytestmark = pytest.mark.unit

# A unit cube: 8 corners, 12 triangles, viewport layout used by the kernel.
CUBE_VERTICES = [
    [0.0, 0.0, 0.0], [10.0, 0.0, 0.0], [10.0, 10.0, 0.0], [0.0, 10.0, 0.0],
    [0.0, 0.0, 10.0], [10.0, 0.0, 10.0], [10.0, 10.0, 10.0], [0.0, 10.0, 10.0],
]
CUBE_FACES = [
    [0, 2, 1], [0, 3, 2],
    [4, 5, 6], [4, 6, 7],
    [0, 1, 5], [0, 5, 4],
    [1, 2, 6], [1, 6, 5],
    [2, 3, 7], [2, 7, 6],
    [3, 0, 4], [3, 4, 7],
]
CUBE = {"vertices": CUBE_VERTICES, "faces": CUBE_FACES, "normals": [], "units": "mm"}


def parse_glb(blob):
    magic, version, length = struct.unpack("<4sII", blob[:12])
    assert magic == b"glTF"
    assert version == 2
    assert length == len(blob)
    json_length, json_type = struct.unpack("<I4s", blob[12:20])
    assert json_type == b"JSON"
    document = json.loads(blob[20 : 20 + json_length].decode("utf-8"))
    binary_length, binary_type = struct.unpack("<I4s", blob[20 + json_length : 28 + json_length])
    assert binary_type == b"BIN\x00"
    binary = blob[28 + json_length : 28 + json_length + binary_length]
    return document, binary


def test_glb_declares_one_mesh_with_matching_accessors():
    document, binary = parse_glb(glb_bytes(CUBE))
    assert document["asset"]["version"] == "2.0"
    assert document["meshes"][0]["primitives"][0]["mode"] == 4
    position, normal, indices = document["accessors"]
    assert position["count"] == len(CUBE_VERTICES)
    assert normal["count"] == len(CUBE_VERTICES)
    assert indices["count"] == len(CUBE_FACES) * 3
    assert len(binary) == document["buffers"][0]["byteLength"]
    assert position["min"] == [0.0, 0.0, 0.0]
    assert position["max"] == [10.0, 10.0, 10.0]


def test_glb_accepts_flat_arrays_and_produces_unit_normals():
    flat = {"vertices": [value for point in CUBE_VERTICES for value in point],
            "faces": [index for face in CUBE_FACES for index in face]}
    document, binary = parse_glb(glb_bytes(flat))
    normal = document["accessors"][1]
    # every stored normal must be unit length
    start = document["bufferViews"][1]["byteOffset"]
    values = struct.unpack(f"<{normal['count'] * 3}f", binary[start : start + normal["count"] * 12])
    for index in range(0, len(values), 3):
        length = (values[index] ** 2 + values[index + 1] ** 2 + values[index + 2] ** 2) ** 0.5
        assert length == pytest.approx(1.0, abs=1e-5)


def test_3mf_is_a_package_with_the_same_triangle_count():
    with zipfile.ZipFile(io.BytesIO(threemf_bytes(CUBE, name="cube"))) as archive:
        assert set(archive.namelist()) == {"[Content_Types].xml", "_rels/.rels", "3D/3dmodel.model"}
        model = archive.read("3D/3dmodel.model").decode("utf-8")
    assert 'unit="millimeter"' in model
    assert model.count("<vertex ") == len(CUBE_VERTICES)
    assert model.count("<triangle ") == len(CUBE_FACES)
    assert "<metadata name=\"Title\">cube</metadata>" in model


def test_writers_reject_an_empty_mesh():
    with pytest.raises(MeshExportError):
        glb_bytes({"vertices": [], "faces": []})
    with pytest.raises(MeshExportError):
        threemf_bytes({"vertices": [0.0, 0.0, 0.0], "faces": []})


def test_writers_reject_out_of_range_indices():
    bad = {"vertices": CUBE_VERTICES, "faces": [[0, 1, 99]]}
    with pytest.raises(MeshExportError):
        glb_bytes(bad)


def test_writers_create_files_atomically(tmp_path):
    glb_path = write_glb(CUBE, tmp_path / "cube.glb")
    three_mf_path = write_3mf(CUBE, tmp_path / "cube.3mf")
    assert glb_path.read_bytes()[:4] == b"glTF"
    with zipfile.ZipFile(three_mf_path) as archive:
        assert "3D/3dmodel.model" in archive.namelist()
    assert not list(tmp_path.glob("*.partial"))
