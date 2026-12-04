# Aegis Studio source distribution notices

This package contains Aegis Studio source code and a copy of the local web
assets used by its workbench. Third party dependency names, versions and the
license metadata visible to the build environment are recorded in
`SBOM.cdx.json`.

The package includes a portable source distribution, not a compiled executable
or a commercial release. The SBOM records metadata for review; `UNKNOWN`
means that the installed distribution did not declare a usable license in its
metadata. No legal compatibility or redistribution opinion is made here.

The bundled `vendor/three.min.js` declares Three.js r160 and MIT in its header.
`vendor/OrbitControls.js` is attributed to the Three.js upstream project; its
exact revision has not been independently verified. The complete upstream
Three.js MIT license is included in `vendor/licenses/THREE-MIT.txt`.

CadQuery and its OCCT Python binding declare Apache-2.0 in the environment
used to build this package. The underlying Open CASCADE Technology 7.9.3
kernel has separate terms: LGPL 2.1 with the OCCT exception. The upstream
texts are included in `vendor/licenses/OCCT-LGPL-2.1.txt` and
`vendor/licenses/OCCT-LGPL-EXCEPTION.txt`. Binding metadata is not a replacement
for reviewing the kernel's binary redistribution obligations.

The offline standard-part catalog includes nineteen unmodified CSV dimension tables
from Gumyr's cq_warehouse, copyright 2021-2022 Gumyr, licensed under Apache-2.0.
Upstream: https://github.com/gumyr/cq_warehouse
Pinned commit: daa46507ecc429c0e2dce11d9d5ffd09b12a42af.
Files and SHA-256 digests are recorded in `vendor/cq_warehouse/SOURCE.json`.
The full license is in `vendor/licenses/CQ-WAREHOUSE-APACHE-2.0.txt`.
The application reads these tables and creates its own editable feature graphs;
it does not bundle or execute cq_warehouse Python modules. Geometry is simplified
and is not certified against current ISO editions or manufacturing tolerances.
