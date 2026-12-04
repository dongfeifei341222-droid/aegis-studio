"""Windows desktop entry point. No Python installation is needed when frozen."""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import multiprocessing
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
from urllib.request import Request, urlopen
from uuid import uuid4


class DesktopServices:
    """Own two freshly bound loopback sockets; never stop unrelated services."""
    def __init__(self):
        from backend.runtime_paths import asset_root
        from scripts.serve_frontend import create_server
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.socket.bind(("127.0.0.1", 0))
        self.api = f"http://127.0.0.1:{self.socket.getsockname()[1]}"
        try:
            self.frontend = create_server(port=0, root=asset_root(), api_url=self.api)
        except Exception:
            self.socket.close()
            raise
        self.origin = f"http://127.0.0.1:{self.frontend.server_port}"
        self.url = self.origin + "/index.html"
        os.environ["AEGIS_FRONTEND_ORIGIN"] = self.origin
        import uvicorn
        from backend.main import app
        self.backend = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_config=None, access_log=False))
        self.threads = []

    def start(self):
        self.threads = [threading.Thread(target=self.backend.run, kwargs={"sockets": [self.socket]}, daemon=True, name="aegis-api"),
                        threading.Thread(target=self.frontend.serve_forever, daemon=True, name="aegis-assets")]
        for thread in self.threads:
            thread.start()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if self.backend.started:
                health = self.request("/api/health")
                if not health.get("ok"):
                    raise RuntimeError("CAD kernel could not be loaded. See desktop.log.")
                return self
            if not self.threads[0].is_alive():
                raise RuntimeError("Local CAD service did not start. See desktop.log.")
            time.sleep(.1)
        raise RuntimeError("Local CAD service startup timed out. See desktop.log.")

    def request(self, path, payload=None):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        request = Request(self.api + path, data=data, headers={"Content-Type": "application/json", "Origin": self.origin})
        with urlopen(request, timeout=30) as response:
            return json.loads(response.read(32*1024*1024))

    def close(self):
        self.backend.should_exit = True
        if self.threads:
            self.frontend.shutdown()
            for thread in self.threads:
                thread.join(timeout=10)
        self.frontend.server_close()
        self.socket.close()


def self_test(output: Path) -> int:
    """Real frozen HTTP→spawn job→B-Rep→STEP/STL readback, with no AI calls."""
    # An isolated data directory cannot load a user's key or overwrite models.
    with tempfile.TemporaryDirectory(prefix="aegis-desktop-selftest-") as temporary:
        os.environ["AEGIS_DATA_DIR"] = temporary
        from backend.runtime_paths import asset_root
        service = DesktopServices()
        started = time.perf_counter()
        evidence = {"frozen": bool(getattr(sys, "frozen", False)), "status": "error", "remoteModelCalls": 0}
        try:
            service.start()
            evidence["health"] = service.request("/api/health")
            with urlopen(service.url, timeout=10) as response:
                html = response.read()
            evidence["publicAssets"] = service.api.encode() in html and b"const API='http://127.0.0.1:8000'" not in html
            document = {"schemaVersion":"2.0", "documentId":str(uuid4()), "name":"desktop kernel probe", "parameters":{},
                        "features":[{"id":"plate","op":"box","params":{"width":60,"depth":40,"height":8},"inputs":[]},
                                    {"id":"pocket","op":"box","params":{"width":20,"depth":12,"height":4,"position":[0,0,4]},"inputs":[]},
                                    {"id":"cut","op":"cut","params":{},"inputs":["plate","pocket"]}], "outputId":"cut"}
            job = service.request("/api/jobs", {"document":document, "export":["mesh","step","stl"], "timeoutSeconds":120})
            deadline = time.monotonic()+130
            while job["state"] in {"queued","running"} and time.monotonic() < deadline:
                time.sleep(.25)
                job = service.request("/api/jobs/"+job["id"])
            evidence["jobState"] = job["state"]
            evidence["resources"] = job.get("resources")
            result = job.get("result") or {}
            evidence["diagnostics"] = job.get("diagnostics", [])
            evidence["stats"] = result.get("stats")
            if job["state"] != "succeeded":
                raise RuntimeError("Frozen CAD worker did not succeed")
            import cadquery as cq
            evidence["exports"] = {}
            for fmt, url in result["files"].items():
                with urlopen(service.api+url, timeout=10) as response:
                    data = response.read()
                target = Path(temporary)/("probe."+fmt)
                target.write_bytes(data)
                evidence["exports"][fmt] = {"bytes":len(data), "sha256":hashlib.sha256(data).hexdigest()}
                if fmt == "step":
                    shape = cq.importers.importStep(str(target)).val()
                    evidence["stepVolumeMm3"] = shape.Volume()
                    if not shape.isValid() or abs(shape.Volume()-18240) > .01:
                        raise RuntimeError("Frozen STEP geometry does not match the pocketed plate")
            evidence["assetSha256"] = hashlib.sha256((asset_root()/"index.html").read_bytes()).hexdigest()
            evidence["status"] = "ok"
        except Exception as error:
            evidence["error"] = str(error)[:500]
        finally:
            service.close()
            evidence["elapsedSeconds"] = round(time.perf_counter()-started,3)
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(json.dumps(evidence, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
        return 0 if evidence["status"] == "ok" else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", type=Path, help="Write an isolated kernel verification report and exit")
    args = parser.parse_args()
    if args.self_test:
        return self_test(args.self_test.resolve())
    from backend.runtime_paths import asset_root, config_path, data_root
    directory = data_root()
    directory.mkdir(parents=True, exist_ok=True)
    # First run creates an empty example, never copies development credentials.
    config = config_path()
    if getattr(sys,"frozen",False) and not config.exists():
        example = (asset_root()/".env.example").read_text(encoding="utf-8")
        with config.open("x",encoding="utf-8") as handle:
            handle.write(example)
    logging.basicConfig(filename=directory/"desktop.log", level=logging.INFO, encoding="utf-8",
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    service = None
    try:
        service = DesktopServices().start()
        import webview
        webview.create_window("Aegis Studio · 自动生成 CAD", service.url, width=1440, height=960, min_size=(960,640))
        webview.start(gui="edgechromium", private_mode=False, storage_path=str(directory/"webview"))
        return 0
    except Exception:
        logging.exception("Desktop startup failed")
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, "Aegis Studio 启动失败。请确认已安装 Microsoft Edge WebView2。\n日志："+str(directory/"desktop.log"), "Aegis Studio", 0x10)
        return 1
    finally:
        if service:
            service.close()


if __name__ == "__main__":
    # PyInstaller's spawn switch must be handled before importing CAD or GUI.
    multiprocessing.freeze_support()
    if not getattr(sys,"frozen",False):
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    raise SystemExit(main())
