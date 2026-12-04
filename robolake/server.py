import re
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from .catalog import Catalog, CatalogError, canonical_json
from .diff import compare

WEB = Path(__file__).with_name("web")
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}
BYTE_RANGE = re.compile(r"bytes=(\d*)-(\d*)")


def parse_range(value: str, size: int) -> tuple[int, int]:
    match = BYTE_RANGE.fullmatch(value)
    if not match or not any(match.groups()):
        raise ValueError("Unsupported byte range.")
    first, last = match.groups()
    if first:
        start = int(first)
        stop = min(size, int(last) + 1) if last else size
    else:
        start, stop = max(0, size - int(last)), size
    if start >= stop:
        raise ValueError("Unsatisfiable byte range.")
    return start, stop


class Viewer(BaseHTTPRequestHandler):
    def __init__(self, *args, catalog: Catalog, **kwargs):
        self.catalog = catalog
        super().__init__(*args, **kwargs)

    def do_HEAD(self):
        self.route(head=True)

    def do_GET(self):
        self.route(head=False)

    def route(self, head: bool) -> None:
        path = urlsplit(self.path).path
        try:
            if path in STATIC:
                name, mime = STATIC[path]
                self.send_bytes((WEB / name).read_bytes(), mime, head)
            elif path == "/api/catalog":
                self.send_json(self.catalog.index(), head)
            elif path.startswith("/api/episodes/"):
                self.send_json(self.catalog.recording(path.rsplit("/", 1)[1]), head)
            elif path.startswith("/api/diff/") and path.count("/") == 4:
                old, new = path.rsplit("/", 2)[1:]
                self.send_json(compare(self.catalog, old, new), head)
            elif path.startswith("/api/versions/"):
                self.send_json(self.catalog.version(path.rsplit("/", 1)[1]), head)
            elif path.startswith(("/objects/", "/media/")):
                prefix, key = path[1:].split("/", 1)
                mime = "video/mp4" if prefix == "media" else "application/octet-stream"
                self.send_object(self.catalog.object_path(key), mime, head)
            else:
                self.send_json({"error": "Page not found."}, head, status=404)
        except (CatalogError, FileNotFoundError) as exc:
            self.send_json({"error": str(exc)}, head, status=404)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def send_json(self, value: object, head: bool, status: int = 200) -> None:
        self.send_bytes(canonical_json(value), "application/json; charset=utf-8", head, status)

    def send_bytes(self, data: bytes, mime: str, head: bool, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if not head:
            self.wfile.write(data)

    def send_object(self, file: Path, mime: str, head: bool) -> None:
        with file.open("rb") as source:
            size = file.stat().st_size
            requested = self.headers.get("Range")
            try:
                start, stop = parse_range(requested, size) if requested else (0, size)
            except ValueError:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(206 if requested else 200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(stop - start))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "private, max-age=31536000, immutable")
            self.send_header("X-Content-Type-Options", "nosniff")
            if requested:
                self.send_header("Content-Range", f"bytes {start}-{stop - 1}/{size}")
            self.end_headers()
            if head:
                return
            source.seek(start)
            remaining = stop - start
            while remaining > 0:
                chunk = source.read(min(64 * 1024, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)


def serve(catalog: Catalog, host: str, port: int) -> None:
    with ThreadingHTTPServer((host, port), partial(Viewer, catalog=catalog)) as server:
        print(f"RoboLake is running at http://{host}:{server.server_port}", flush=True)
        server.serve_forever()
