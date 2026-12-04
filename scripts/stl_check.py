"""Parse binary STL triangles with stdlib; no independent CAD compatibility claim."""

from __future__ import annotations

import math
import struct


def parse_binary_stl(data: bytes):
    if len(data) < 84:
        raise ValueError("binary STL header is truncated")
    triangle_count = struct.unpack_from("<I", data, 80)[0]
    if triangle_count == 0:
        raise ValueError("binary STL has zero triangles")
    if len(data) != 84 + triangle_count * 50:
        raise ValueError("binary STL size does not match triangle count")
    minima, maxima = [math.inf]*3, [-math.inf]*3
    signed_six_volume, minimum_area, normal_errors = 0.0, math.inf, 0
    for index in range(triangle_count):
        values = struct.unpack_from("<12fH", data, 84 + index * 50)
        if not all(math.isfinite(v) for v in values[:12]):
            raise ValueError(f"binary STL triangle {index} contains NaN/Infinity")
        normal, p, q, r = values[:3], values[3:6], values[6:9], values[9:12]
        for point in (p, q, r):
            for axis in range(3):
                minima[axis], maxima[axis] = min(minima[axis], point[axis]), max(maxima[axis], point[axis])
        ux, uy, uz = (q[i]-p[i] for i in range(3))
        vx, vy, vz = (r[i]-p[i] for i in range(3))
        nx, ny, nz = uy*vz-uz*vy, uz*vx-ux*vz, ux*vy-uy*vx
        magnitude = math.sqrt(nx*nx + ny*ny + nz*nz)
        minimum_area = min(minimum_area, magnitude/2)
        if magnitude <= 2e-12:
            raise ValueError(f"binary STL triangle {index} is degenerate")
        # A stored normal may be omitted (all zero); nonzero normals must
        # point along the triangle winding and have unit length.
        normal_length = math.sqrt(sum(v*v for v in normal))
        if normal_length > 0 and (abs(normal_length-1) > 0.001 or sum(a*b for a,b in zip(normal,(nx,ny,nz)))/magnitude < 0.99):
            normal_errors += 1
        signed_six_volume += p[0]*(q[1]*r[2]-q[2]*r[1]) + p[1]*(q[2]*r[0]-q[0]*r[2]) + p[2]*(q[0]*r[1]-q[1]*r[0])
    if normal_errors:
        raise ValueError(f"binary STL has {normal_errors} inconsistent facet normals")
    return {"format": "binary-stl", "triangleCount": triangle_count,
            "bboxMm": {axis: maxima[i]-minima[i] for i,axis in enumerate(("x","y","z"))},
            "volumeMm3": abs(signed_six_volume)/6, "minimumTriangleAreaMm2": minimum_area,
            "normalErrorCount": normal_errors,
            "verification": "stdlib binary triangle parser; not an independent CAD import test"}

