"""Package the hand-built Tesla model: three-view SVG + STL + summary numbers."""
import sys

sys.path.insert(0, ".")
sys.path.insert(0, "tmp")

from pathlib import Path

import cadquery as cq

from backend.views import render_three_views

STEP = Path("tmp/tesla_model.step")
svg_path = Path("tmp/tesla_three_views.svg")
stl_path = Path("tmp/tesla_model.stl")

shape = cq.importers.importStep(str(STEP)).val()
box = shape.BoundingBox()
print(f"solids={len(shape.Solids())} valid={shape.isValid()}")
print(f"volume={shape.Volume() / 1e6:.3f} L  bbox={box.xlen:.1f} x {box.ylen:.1f} x {box.zlen:.1f} mm")

svg = render_three_views(shape, title="Tesla-style sedan 1:1 (mm)", scale_note="正交线框，尺寸为整体包络；未做隐藏线消除")
svg_path.write_text(svg, encoding="utf-8")
print(f"svg {svg_path} ({svg_path.stat().st_size} bytes)")

cq.exporters.export(cq.Workplane(obj=shape), str(stl_path), tolerance=0.35, angularTolerance=0.25)
print(f"stl {stl_path} ({stl_path.stat().st_size} bytes)")
