"""Serve only public workbench assets, never source/config/runtime files."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import argparse
import logging
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]


def public_path(url: str, root: Path = ROOT) -> Path | None:
    path = unquote(urlsplit(url).path)
    if path in {"/", "/index.html"}:
        return root / "index.html"
    if not path.startswith(("/vendor/", "/assets/")) or "\\" in path:
        return None
    segments = path.lstrip("/").split("/")
    if any(segment in {"", ".", ".."} or segment.startswith(".") for segment in segments):
        return None
    candidate = root.joinpath(*segments)
    if candidate.is_symlink() or any(parent.is_symlink() or (hasattr(parent, "is_junction") and parent.is_junction()) for parent in [candidate, *candidate.parents] if parent != root):
        return None
    resolved = candidate.resolve()
    if root not in resolved.parents or not resolved.is_file() or resolved.suffix.lower() not in {".js", ".css", ".png", ".jpg", ".jpeg", ".webp", ".svg", ".woff", ".woff2", ".ico"}:
        return None
    return resolved


class PublicAssets(SimpleHTTPRequestHandler):
    def __init__(self, *args, public_root: Path = ROOT, api_url: str | None = None, **kwargs):
        self.public_root = public_root
        self.api_url = api_url
        super().__init__(*args, **kwargs)

    def log_message(self, fmt, *args):
        # A windowed frozen executable has no stderr. Never let request logging
        # abort the response (SimpleHTTPRequestHandler writes to stderr).
        logging.getLogger("aegis.assets").info(fmt, *args)

    def do_GET(self):
        if public_path(self.path, self.public_root) is None:
            self.send_error(404)
            return
        if self.api_url and urlsplit(self.path).path in {"/", "/index.html"}:
            data = (self.public_root / "index.html").read_bytes().replace(b"const API='http://127.0.0.1:8000';", f"const API='{self.api_url}';".encode("ascii"))
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        super().do_GET()

    def do_HEAD(self):
        if public_path(self.path, self.public_root) is None:
            self.send_error(404)
            return
        super().do_HEAD()

    def translate_path(self, path):
        return str(public_path(path, self.public_root) or self.public_root / "__not_public__")

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


def create_server(host: str = "127.0.0.1", port: int = 4173, root: Path = ROOT, api_url: str | None = None) -> ThreadingHTTPServer:
    root = Path(root).resolve()
    if not (root / "index.html").is_file():
        raise FileNotFoundError(f"public workbench is missing: {root / 'index.html'}")
    if api_url is not None and not re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{0,4}", api_url):
        raise ValueError("Desktop API URL must be a local loopback service")
    handler = partial(PublicAssets, directory=str(root), public_root=root, api_url=api_url)
    return ThreadingHTTPServer((host, port), handler)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=4173)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    create_server(args.host, args.port, args.root).serve_forever()
