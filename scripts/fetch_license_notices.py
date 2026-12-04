"""Download fixed upstream license texts, never code, into vendor/licenses."""
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
TARGETS = {
    "THREE-MIT.txt":"https://raw.githubusercontent.com/mrdoob/three.js/r160/LICENSE",
    "OCCT-LGPL-2.1.txt":"https://raw.githubusercontent.com/Open-Cascade-SAS/OCCT/V7_9_3/LICENSE_LGPL_21.txt",
    "OCCT-LGPL-EXCEPTION.txt":"https://raw.githubusercontent.com/Open-Cascade-SAS/OCCT/V7_9_3/OCCT_LGPL_EXCEPTION.txt",
}

if __name__ == "__main__":
    target = ROOT / "vendor" / "licenses"
    target.mkdir(parents=True,exist_ok=True)
    for name,url in TARGETS.items():
        data = urlopen(url,timeout=20).read(100_000)
        if len(data) < 100 or len(data) >= 100_000:
            raise ValueError("Unexpected upstream license response")
        (target/name).write_bytes(data)
        print(f"Saved {name}: {len(data)} bytes")
