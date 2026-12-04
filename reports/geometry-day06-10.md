# Extended geometry regression evidence

Geometry gate: **PASS**. Complete Day 6-10 plan: **INCOMPLETE**.

Golden: 30/30; negatives: 27/27; engineering material/void probes: 311.

| Case | Template | Valid | Solids | STEP | STL | Probe count | Result |
| --- | --- | --- | --- | --- | --- | --- | --- |
| bracket-default | bracket | True | 1 | True | True | 8 | PASS |
| bracket-four-ribs-fillet3 | bracket | True | 1 | True | True | 10 | PASS |
| bracket-inner-fillet2 | bracket | True | 1 | True | True | 7 | PASS |
| bracket-large | bracket | True | 1 | True | True | 9 | PASS |
| bracket-no-holes | bracket | True | 1 | True | True | 7 | PASS |
| bracket-no-rib | bracket | True | 1 | True | True | 7 | PASS |
| bracket-single-hole | bracket | True | 1 | True | True | 7 | PASS |
| bracket-small | bracket | True | 1 | True | True | 7 | PASS |
| bracket-two-holes | bracket | True | 1 | True | True | 7 | PASS |
| bracket-wide-shallow | bracket | True | 1 | True | True | 8 | PASS |
| flange-default | flange | True | 1 | True | True | 15 | PASS |
| flange-eight-holes | flange | True | 1 | True | True | 19 | PASS |
| flange-four-holes | flange | True | 1 | True | True | 11 | PASS |
| flange-long | flange | True | 1 | True | True | 15 | PASS |
| flange-no-holes | flange | True | 1 | True | True | 5 | PASS |
| flange-one-hole | flange | True | 1 | True | True | 7 | PASS |
| flange-short | flange | True | 1 | True | True | 15 | PASS |
| flange-sixteen-holes-small-bore | flange | True | 1 | True | True | 35 | PASS |
| flange-slender-long-key | flange | True | 1 | True | True | 15 | PASS |
| flange-twelve-holes-small-bore | flange | True | 1 | True | True | 27 | PASS |
| gearbox-default | gearbox | True | 1 | True | True | 7 | PASS |
| gearbox-large | gearbox | True | 1 | True | True | 7 | PASS |
| gearbox-near-solid-wall | gearbox | True | 1 | True | True | 7 | PASS |
| gearbox-no-fillet | gearbox | True | 1 | True | True | 7 | PASS |
| gearbox-small | gearbox | True | 1 | True | True | 7 | PASS |
| gearbox-tall-narrow | gearbox | True | 1 | True | True | 7 | PASS |
| gearbox-thick-wall | gearbox | True | 1 | True | True | 7 | PASS |
| gearbox-thin-wall | gearbox | True | 1 | True | True | 7 | PASS |
| gearbox-tiny-fillets | gearbox | True | 1 | True | True | 7 | PASS |
| gearbox-wide-flat | gearbox | True | 1 | True | True | 7 | PASS |

## Measured errors

- meshBBoxMaxErrorMm: 0.049723151243100006
- stepBBoxMaxErrorMm: 0.0
- stepVolumeMaxRelativeError: 6.809350726524324e-14
- meshVolumeMaxRelativeError: 0.0016567273411712486
- stlBBoxMaxErrorMm: 0.049724578857421875
- stlVolumeMaxRelativeError: 0.0016567293024455862

Actual STEP FILE_SCHEMA: 'AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'

STL evidence is a stdlib binary triangle parse plus bounds/volume/normal checks, not an independent CAD reader.

## Expected failures

| Case | HTTP | Diagnostic | Result |
| --- | --- | --- | --- |
| bracket-fractional-ribs | 422 | PARAM_OUT_OF_RANGE | PASS |
| bracket-hole-crosses-wall | 422 | PARAM_OUT_OF_RANGE | PASS |
| bracket-hole-crosses-y-edge | 422 | PARAM_OUT_OF_RANGE | PASS |
| bracket-infinite-height | 422 | DSL_INVALID | PASS |
| bracket-negative-width | 422 | PARAM_OUT_OF_RANGE | PASS |
| bracket-oversized-width | 422 | PARAM_OUT_OF_RANGE | PASS |
| bracket-radius-limit | 422 | PARAM_OUT_OF_RANGE | PASS |
| bracket-three-holes | 422 | PARAM_OUT_OF_RANGE | PASS |
| bracket-too-many-ribs | 422 | PARAM_OUT_OF_RANGE | PASS |
| bracket-zero-base | 422 | PARAM_OUT_OF_RANGE | PASS |
| flange-diameter-not-larger-than-shaft | 422 | PARAM_OUT_OF_RANGE | PASS |
| flange-fractional-hole-count | 422 | PARAM_OUT_OF_RANGE | PASS |
| flange-holes-cross-rim | 422 | PARAM_OUT_OF_RANGE | PASS |
| flange-holes-hit-shaft | 422 | PARAM_OUT_OF_RANGE | PASS |
| flange-key-depth-exceeds-journal | 422 | PARAM_OUT_OF_RANGE | PASS |
| flange-key-too-long | 422 | PARAM_OUT_OF_RANGE | PASS |
| flange-key-width-exceeds-journal | 422 | PARAM_OUT_OF_RANGE | PASS |
| flange-no-shaft-between-ends | 422 | PARAM_OUT_OF_RANGE | PASS |
| flange-overlapping-sixteen-holes | 422 | PARAM_OUT_OF_RANGE | PASS |
| gearbox-corner-fillet-conflict | 200 | FILLET_FAILED | PASS |
| gearbox-floor-exceeds-height | 422 | PARAM_OUT_OF_RANGE | PASS |
| gearbox-nan-width | 422 | DSL_INVALID | PASS |
| gearbox-negative-wall | 422 | PARAM_OUT_OF_RANGE | PASS |
| gearbox-no-inner-cavity | 422 | PARAM_OUT_OF_RANGE | PASS |
| gearbox-radius-half-height | 422 | PARAM_OUT_OF_RANGE | PASS |
| gearbox-wall-below-manufacturing-minimum | 422 | PARAM_OUT_OF_RANGE | PASS |
| gearbox-zero-floor | 422 | PARAM_OUT_OF_RANGE | PASS |

## Remaining gaps

- The complete Day 6-10 checklist still needs an individual acceptance audit; this report covers the stated geometry checks only.
- The kernel executes canonical template stages, not arbitrary FeatureGraph operations planned for a later phase.
- Chamfer is unsupported; it is not counted as geometry coverage.
- STEP read-back uses the same OCCT family; SolidWorks/FreeCAD/Onshape interoperability is unverified.
- Valid gearbox wallThicknessBox=15 radius=3 can fail at the fillet stage; this is a tracked kernel negative.

Observed 1.5 mm housing wall: HTTP 422, status=error, valid=None, blockedAsPlanned=True.
