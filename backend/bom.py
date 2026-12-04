"""Bill of materials for an assembly: per-part volume, mass, envelope, placement.

Density is a design input, not something the kernel can infer, so an unknown
material is reported against the fallback and flagged rather than silently
treated as a known one.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

DENSITIES_KG_PER_MM3: dict[str, float] = {
    "steel": 7.85e-6,
    "stainless": 8.00e-6,
    "aluminum": 2.70e-6,
    "brass": 8.50e-6,
    "abs": 1.04e-6,
    "pla": 1.24e-6,
    "nylon": 1.15e-6,
    "petg": 1.27e-6,
}
DEFAULT_MATERIAL = "steel"


def resolve_density(material: str | None) -> tuple[float, str]:
    """Return ``(density, note)``; unknown materials fall back and say so."""

    key = (material or DEFAULT_MATERIAL).strip().lower()
    if key in DENSITIES_KG_PER_MM3:
        return DENSITIES_KG_PER_MM3[key], ""
    return (
        DENSITIES_KG_PER_MM3[DEFAULT_MATERIAL],
        f"材料 {material!r} 未收录，按 {DEFAULT_MATERIAL} 密度 {DENSITIES_KG_PER_MM3[DEFAULT_MATERIAL]:g} kg/mm³ 估算",
    )


def bom_rows(
    bodies: Sequence[Mapping[str, Any]],
    materials: Mapping[str, str] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """One row per body: volume, mass, envelope and placement, in mm/kg."""

    materials = materials or {}
    rows: list[dict[str, Any]] = []
    notes: list[str] = []
    for index, body in enumerate(bodies, start=1):
        body_id = str(body.get("id") or f"part{index}")
        stats = body.get("stats") or {}
        volume = float(stats.get("volumeMm3") or 0.0)
        material = materials.get(body_id)
        density, note = resolve_density(material)
        if note and note not in notes:
            notes.append(note)
        rows.append(
            {
                "item": index,
                "id": body_id,
                "name": body.get("name") or body_id,
                "material": (material or DEFAULT_MATERIAL).strip().lower(),
                "densityKgPerMm3": density,
                "volumeMm3": round(volume, 3),
                "massKg": round(volume * density, 6),
                "bboxMm": {
                    "x": round(float((stats.get("bboxMm") or {}).get("x") or 0.0), 3),
                    "y": round(float((stats.get("bboxMm") or {}).get("y") or 0.0), 3),
                    "z": round(float((stats.get("bboxMm") or {}).get("z") or 0.0), 3),
                },
                "placement": body.get("placement") or {},
            }
        )
    return rows, notes


def bom_summary(rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    rows = list(rows)
    by_material: dict[str, float] = {}
    for row in rows:
        by_material[row["material"]] = round(by_material.get(row["material"], 0.0) + row["massKg"], 6)
    return {
        "partCount": len(rows),
        "totalVolumeMm3": round(sum(row["volumeMm3"] for row in rows), 3),
        "totalMassKg": round(sum(row["massKg"] for row in rows), 6),
        "massByMaterialKg": by_material,
    }


def render_bom_csv(rows: Sequence[Mapping[str, Any]], summary: Mapping[str, Any] | None = None) -> str:
    """CSV with a header, one row per part and an optional total line."""

    lines = ["序号,零件编号,名称,材料,密度kg/mm3,体积mm3,质量kg,包络X,包络Y,包络Z"]
    for row in rows:
        lines.append(
            ",".join(
                str(value)
                for value in (
                    row["item"],
                    row["id"],
                    _csv(row["name"]),
                    row["material"],
                    f"{row['densityKgPerMm3']:.6g}",
                    f"{row['volumeMm3']:.3f}",
                    f"{row['massKg']:.6f}",
                    f"{row['bboxMm']['x']:.3f}",
                    f"{row['bboxMm']['y']:.3f}",
                    f"{row['bboxMm']['z']:.3f}",
                )
            )
        )
    if summary:
        lines.append(f"合计,,{summary['partCount']} 件,,,{summary['totalVolumeMm3']:.3f},{summary['totalMassKg']:.6f},,,")
    return "\n".join(lines) + "\n"


def _csv(value: Any) -> str:
    text = str(value)
    if any(character in text for character in ',"\n'):
        return '"' + text.replace('"', '""') + '"'
    return text


def build_bom(
    bodies: Sequence[Mapping[str, Any]],
    materials: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Rows + summary + notes for display, and the CSV text for download."""

    rows, notes = bom_rows(bodies, materials)
    summary = bom_summary(rows)
    return {
        "rows": rows,
        "summary": summary,
        "notes": notes,
        "csv": render_bom_csv(rows, summary),
    }
