# Legacy baseline before phase 1 refactor

Python: 3.12.2; CadQuery: 2.8.0; OCP: 7.9.3.1.1

| Template | Plan HTTP | Build HTTP | Engine/status | Wall ms | STEP solid count | STEP valid |
| --- | --- | --- | --- | --- | --- | --- |
| bracket | 200 | 200 | cadquery-occt/ok | 184.8 | 1 | True |
| flange | 200 | 200 | cadquery-occt/ok | 259.4 | 1 | True |
| gearbox | 200 | 200 | cadquery-occt/ok | 200.2 | 1 | True |

## Known risks

- Formal mesh is hand-built preview_mesh, not B-Rep tessellation.
- stats only contains vertices/triangles/units; valid/solidCount/volumeMm3/bboxMm/buildMs missing.
- Fillet exceptions swallowed; requested radius may not be applied.
- Features in response are labels/plan, not executed graph.
- Bracket ribs may remain disconnected and produce multiple solids.
