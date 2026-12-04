"""Package the art chair: three-view SVG + STL + numbers."""
import sys

sys.path.insert(0, ".")
sys.path.insert(0, "tmp")

from pathlib import Path

import cadquery as cq

from backend.views import render_three_views

STEP = Path("tmp/art_chair.step")
shape = cq.importers.importStep(str(STEP)).val()
box = shape.BoundingBox()
print(f"solids={len(shape.Solids())} valid={shape.isValid()} free_volume={shape.Volume()/1e6:.3f} L")
print(f"bbox={box.xlen:.1f} x {box.ylen:.1f} x {box.zlen:.1f} mm  (z {box.zmin:.1f}..{box.zmax:.1f})")

svg = render_three_views(shape, title="Art chair — band seat", scale_note="正交线框，尺寸为整体包络")
Path("tmp/chair_art_views.svg").write_text(svg, encoding="utf-8")
print("svg", Path("tmp/chair_art_views.svg").stat().st_size)

cq.exporters.export(cq.Workplane(obj=shape), "tmp/art_chair.stl", tolerance=0.2, angularTolerance=0.2)
print("stl", Path("tmp/art_chair.stl").stat().st_size)
