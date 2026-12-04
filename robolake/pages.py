import re
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from .catalog import Catalog, canonical_json
from .demo import load_demo, repair_demo
from .diff import compare
from .server import WEB


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(canonical_json(value))


def build_pages(output: Path, repository: str | None = None) -> None:
    if repository is not None and not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+", repository):
        raise ValueError("A GitHub repository must use OWNER/NAME format.")

    output.mkdir(parents=True, exist_ok=True)
    data = output / "data"
    with TemporaryDirectory() as directory:
        catalog = Catalog(Path(directory))
        before = load_demo(catalog)
        after = repair_demo(catalog)
        original = catalog.recording(before["quarantined"][0]["id"])
        prior_members = {entry["id"] for entry in before["episodes"]}
        corrected = catalog.recording(next(
            entry["id"] for entry in after["episodes"] if entry["id"] not in prior_members
        ))
        labels = {before["id"]: "V1 · Timing fault", after["id"]: "V2 · Corrected"}
        collections = catalog.index()
        for collection in collections:
            collection["versions"] = [
                {"id": version["id"], "label": labels[version["id"]]}
                for version in collection["versions"]
            ]
        write_json(data / "catalog.json", collections)
        write_json(data / "case.json", {
            "before": {
                "version": before["id"], "episode": original["id"],
                "skew_us": original["validation"]["max_skew_us"],
                "validated": len(before["episodes"]),
            },
            "after": {
                "version": after["id"], "episode": corrected["id"],
                "skew_us": corrected["validation"]["max_skew_us"],
                "validated": len(after["episodes"]),
            },
            "tolerance_us": original["validation"]["tolerance_us"],
            "camera_sha256": original["camera"]["asset"]["sha256"],
            "repository_url": f"https://github.com/{repository}" if repository else None,
        })
        for version in (before, after):
            catalog.verify(version["id"])
            write_json(data / "versions" / f'{version["id"]}.json', catalog.version(version["id"]))
        for old, new in ((before, after), (after, before)):
            write_json(data / "diffs" / f'{old["id"]}-{new["id"]}.json', compare(catalog, old["id"], new["id"]))
        for episode in collections[0]["episodes"]:
            record = catalog.recording(episode["id"])
            write_json(data / "episodes" / f'{episode["id"]}.json', record)
            asset = record["camera"]["asset"]["sha256"]
            media = data / "media" / f"{asset}.mp4"
            media.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(catalog.object_path(asset), media)

    for name in ("style.css", "app.js"):
        shutil.copyfile(WEB / name, output / name)
    html = (WEB / "index.html").read_text(encoding="utf-8")
    html = html.replace('<html lang="en">', '<html lang="en" data-mode="pages">', 1)
    html = html.replace('<h1 class="explorer-title">Episode explorer</h1>',
                        '<h2 class="explorer-title">Episode explorer</h2>', 1)
    (output / "index.html").write_text(html, encoding="utf-8")
    (output / ".nojekyll").write_bytes(b"")
