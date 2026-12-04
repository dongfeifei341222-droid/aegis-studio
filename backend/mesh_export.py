"""Dependency-free GLB and 3MF writers for viewport meshes.

The kernel already produces one triangle mesh per build (``vertices`` as
``[x, y, z]`` triples in the viewport frame, ``faces`` as index triples,
``normals`` per face). Both writers consume that same mesh so the viewport,
STEP, STL, GLB and 3MF all describe one shape.
"""

from __future__ import annotations

import json
import struct
import zipfile
from pathlib import Path
from typing import Any, Mapping, Sequence


class MeshExportError(RuntimeError):
    """The mesh was empty or malformed and no file was written."""


def _flatten(values: Sequence[Any]) -> list[float]:
    """Accept both ``[x, y, z, ...]`` and ``[[x, y, z], ...]`` layouts."""

    flat: list[float] = []
    for value in values:
        if isinstance(value, (list, tuple)):
            flat.extend(float(component) for component in value)
        else:
            flat.append(float(value))
    return flat


def _vertex_normals(vertices: Sequence[float], faces: Sequence[int]) -> list[float]:
    """Area-weighted vertex normals; the kernel only reports one normal per face."""

    count = len(vertices) // 3
    accumulated = [[0.0, 0.0, 0.0] for _ in range(count)]
    for index in range(0, len(faces), 3):
        a, b, c = faces[index], faces[index + 1], faces[index + 2]
        ax, ay, az = vertices[3 * a : 3 * a + 3]
        bx, by, bz = vertices[3 * b : 3 * b + 3]
        cx, cy, cz = vertices[3 * c : 3 * c + 3]
        ux, uy, uz = bx - ax, by - ay, bz - az
        vx, vy, vz = cx - ax, cy - ay, cz - az
        nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        for vertex in (a, b, c):
            accumulated[vertex][0] += nx
            accumulated[vertex][1] += ny
            accumulated[vertex][2] += nz
    normals: list[float] = []
    for nx, ny, nz in accumulated:
        length = (nx * nx + ny * ny + nz * nz) ** 0.5
        if length < 1e-12:
            normals.extend((0.0, 0.0, 1.0))
        else:
            normals.extend((nx / length, ny / length, nz / length))
    return normals


def _validate(mesh: Mapping[str, Any]) -> tuple[list[float], list[int], list[float]]:
    vertices = _flatten(mesh.get("vertices") or [])
    faces = [int(index) for index in _flatten(mesh.get("faces") or [])]
    if not vertices or not faces:
        raise MeshExportError("mesh 为空，未生成任何三角形")
    if len(vertices) % 3 != 0:
        raise MeshExportError("顶点数组长度不是 3 的倍数")
    if len(faces) % 3 != 0:
        raise MeshExportError("索引数组长度不是 3 的倍数")
    if max(faces) >= len(vertices) // 3 or min(faces) < 0:
        raise MeshExportError("索引超出顶点范围")
    return vertices, faces, []


def glb_bytes(mesh: Mapping[str, Any]) -> bytes:
    """Binary glTF 2.0 (one mesh, one primitive, POSITION + NORMAL + indices)."""

    vertices, faces, _unused = _validate(mesh)
    vertex_count = len(vertices) // 3
    normals = _vertex_normals(vertices, faces)

    positions_blob = struct.pack(f"<{len(vertices)}f", *vertices)
    normals_blob = struct.pack(f"<{len(normals)}f", *normals)
    indices_blob = struct.pack(f"<{len(faces)}I", *faces)
    max_index = max(faces)
    if max_index >= vertex_count:
        raise MeshExportError("索引超出顶点范围")

    float_bytes = struct.calcsize("<f")
    uint_bytes = struct.calcsize("<I")
    position_offset = 0
    normal_offset = len(positions_blob)
    index_offset = normal_offset + len(normals_blob)
    index_padding = (4 - index_offset % 4) % 4
    buffer_blob = positions_blob + normals_blob + (b"\x00" * index_padding) + indices_blob

    xs = vertices[0::3]
    ys = vertices[1::3]
    zs = vertices[2::3]
    document = {
        "asset": {"version": "2.0", "generator": "Aegis Studio"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "name": "part"}],
        "meshes": [
            {
                "primitives": [
                    {
                        "attributes": {"POSITION": 0, "NORMAL": 1},
                        "indices": 2,
                        "mode": 4,
                    }
                ],
                "name": "part",
            }
        ],
        "buffers": [{"byteLength": len(buffer_blob)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": position_offset, "byteLength": len(positions_blob), "target": 34962},
            {"buffer": 0, "byteOffset": normal_offset, "byteLength": len(normals_blob), "target": 34962},
            {"buffer": 0, "byteOffset": index_offset + index_padding, "byteLength": len(indices_blob), "target": 34963},
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": vertex_count,
                "type": "VEC3",
                "min": [min(xs), min(ys), min(zs)],
                "max": [max(xs), max(ys), max(zs)],
            },
            {"bufferView": 1, "componentType": 5126, "count": vertex_count, "type": "VEC3"},
            {"bufferView": 2, "componentType": 5125, "count": len(faces), "type": "SCALAR"},
        ],
    }
    json_blob = json.dumps(document, separators=(",", ":")).encode("utf-8")
    json_padding = (4 - len(json_blob) % 4) % 4
    json_blob += b" " * json_padding
    binary_padding = (4 - len(buffer_blob) % 4) % 4
    buffer_blob += b"\x00" * binary_padding

    total = 12 + 8 + len(json_blob) + 8 + len(buffer_blob)
    glb = bytearray()
    glb += struct.pack("<4sII", b"glTF", 2, total)
    glb += struct.pack("<I4s", len(json_blob), b"JSON") + json_blob
    glb += struct.pack("<I4s", len(buffer_blob), b"BIN\x00") + buffer_blob
    if float_bytes != 4 or uint_bytes != 4:  # pragma: no cover - platform guard
        raise MeshExportError("仅支持 32 位 float/uint 平台")
    return bytes(glb)


_3MF_CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
</Types>
"""

_3MF_RELS = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
</Relationships>
"""


def threemf_bytes(mesh: Mapping[str, Any], *, name: str = "part") -> bytes:
    """Minimal 3MF package (millimetre units, one mesh object, one build item)."""

    import io

    vertices, faces, _normals = _validate(mesh)
    vertex_lines = []
    for index in range(0, len(vertices), 3):
        vertex_lines.append(
            f'<vertex x="{vertices[index]:.6f}" y="{vertices[index + 1]:.6f}" z="{vertices[index + 2]:.6f}"/>'
        )
    triangle_lines = []
    for index in range(0, len(faces), 3):
        triangle_lines.append(f'<triangle v1="{faces[index]}" v2="{faces[index + 1]}" v3="{faces[index + 2]}"/>')
    safe_name = "".join(character for character in name if character.isalnum() or character in "-_ ")[:60] or "part"
    model = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<model unit="millimeter" xml:lang="en-US" '
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">\n'
        f'  <metadata name="Title">{safe_name}</metadata>\n'
        "  <resources>\n"
        '    <object id="1" type="model">\n'
        "      <mesh>\n        <vertices>\n          " + "\n          ".join(vertex_lines) + "\n        </vertices>\n"
        "        <triangles>\n          " + "\n          ".join(triangle_lines) + "\n        </triangles>\n"
        "      </mesh>\n"
        "    </object>\n"
        "  </resources>\n"
        '  <build><item objectid="1"/></build>\n'
        "</model>\n"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", _3MF_CONTENT_TYPES)
        archive.writestr("_rels/.rels", _3MF_RELS)
        archive.writestr("3D/3dmodel.model", model)
    return buffer.getvalue()


def write_glb(mesh: Mapping[str, Any], path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.stem}-{target.suffix}.partial")
    try:
        temporary.write_bytes(glb_bytes(mesh))
        temporary.replace(target)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return target


def write_3mf(mesh: Mapping[str, Any], path: str | Path, *, name: str = "part") -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.stem}-{target.suffix}.partial")
    try:
        temporary.write_bytes(threemf_bytes(mesh, name=name))
        temporary.replace(target)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return target


def normalize_mesh(vertices: Sequence[float], faces: Sequence[Sequence[int]], normals: Sequence[Sequence[float]] | None = None) -> dict[str, Any]:
    """Flatten an indexed face list into the kernel mesh layout."""

    flat_faces: list[int] = []
    for face in faces:
        if len(face) != 3:
            raise MeshExportError("只支持三角面")
        flat_faces.extend(int(index) for index in face)
    flat_normals: list[float] = []
    for normal in normals or []:
        flat_normals.extend(float(component) for component in normal)
    return {
        "vertices": [float(value) for value in vertices],
        "faces": flat_faces,
        "normals": flat_normals,
        "units": "mm",
    }
