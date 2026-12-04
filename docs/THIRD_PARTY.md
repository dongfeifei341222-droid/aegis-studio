# Third party inventory

Run `python scripts/build_release.py` with the project Python 3.12 environment
to regenerate `dist/SBOM.cdx.json` inside the source archive. The script walks
the direct requirements and their installed dependency metadata, retaining
components with missing license declarations as `UNKNOWN`.

The release also copies the actual license files present in the installed
distribution records into `licenses/<component>/`, with SHA-256 evidence in
`licenses/inventory.json`. It never uses a classifier to claim that a license
text was inspected. Missing files are explicitly marked for upstream review.

The bundled Three.js r160 MIT license and OCCT 7.9.3 LGPL 2.1/exception texts
were obtained from these fixed upstream references:

- https://raw.githubusercontent.com/mrdoob/three.js/r160/LICENSE
- https://raw.githubusercontent.com/Open-Cascade-SAS/OCCT/V7_9_3/LICENSE_LGPL_21.txt
- https://raw.githubusercontent.com/Open-Cascade-SAS/OCCT/V7_9_3/OCCT_LGPL_EXCEPTION.txt

`cadquery-ocp` declares Apache-2.0 for its Python binding; that declaration does
not remove the underlying OCCT kernel's LGPL 2.1 with exception terms. The
OrbitControls source appears in the Three.js namespace, but its exact upstream
revision is unverified and should be checked before commercial redistribution.

The resulting inventory is an engineering aid, not a substitute for checking
upstream notices, binary redistribution terms, export restrictions, or the
license of a deployment's exact wheel set. Review it before distributing an
EXE or serving the product commercially.
