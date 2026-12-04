import hashlib
import json
import math
import re
import sqlite3
import tempfile
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from .episode import SCHEMA_VERSION, Asset, Episode, Step, validate

SHA256 = re.compile(r"[a-f0-9]{64}")
DATASETS = {"demo": "Synthetic cube transfer", "aloha": "ALOHA cube transfer"}


class CatalogError(Exception):
    """An operation could not be completed against the local catalog."""


def canonical_json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def step_payload(step: Step) -> dict:
    return {
        "index": step.index,
        "time_us": step.time_us,
        "state": [value if value is not None and math.isfinite(value) else None for value in step.state],
        "action": [value if value is not None and math.isfinite(value) else None for value in step.action],
    }


class Catalog:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.objects = self.root / "objects"
        self.database = self.root / "catalog.sqlite3"
        self.objects.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS episodes (
                    id TEXT PRIMARY KEY,
                    dataset TEXT NOT NULL,
                    manifest_sha256 TEXT NOT NULL,
                    manifest BLOB NOT NULL
                );
                CREATE INDEX IF NOT EXISTS episodes_dataset ON episodes(dataset);
                CREATE TABLE IF NOT EXISTS versions (
                    id TEXT PRIMARY KEY,
                    dataset TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS supersessions (
                    parent_id TEXT PRIMARY KEY,
                    episode_id TEXT NOT NULL UNIQUE
                );
            """)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.database)
        try:
            with db:
                yield db
        finally:
            db.close()

    def object_path(self, key: str) -> Path:
        if not SHA256.fullmatch(key):
            raise CatalogError("Invalid object digest.")
        return self.objects / key

    def put_json(self, value: object) -> Asset:
        payload = canonical_json(value)
        return self._put_bytes(iter((payload,)))

    def put_file(self, path: Path) -> Asset:
        with path.open("rb") as source:
            return self._put_bytes(iter(lambda: source.read(1024 * 1024), b""))

    def _put_bytes(self, chunks) -> Asset:
        hasher = hashlib.sha256()
        size = 0
        with tempfile.NamedTemporaryFile(dir=self.objects, delete=False) as staged:
            temporary = Path(staged.name)
            try:
                for chunk in chunks:
                    staged.write(chunk)
                    hasher.update(chunk)
                    size += len(chunk)
                staged.close()
                key = hasher.hexdigest()
                target = self.object_path(key)
                if not target.exists():
                    temporary.replace(target)
                return Asset(key, size)
            finally:
                staged.close()
                temporary.unlink(missing_ok=True)

    def ingest(self, episode: Episode) -> dict:
        source = {
            "uri": episode.source_uri,
            "revision": episode.revision,
            "license": episode.source_license,
            "episode": episode.number,
        }
        identity = digest(canonical_json([episode.source_uri, episode.revision, episode.number]))
        group = digest(canonical_json([episode.source_uri, episode.number]))
        trajectory = self.put_json([step_payload(step) for step in episode.steps])
        manifest = {
            "schema_version": SCHEMA_VERSION,
            "id": identity,
            "group": group,
            "dataset": episode.dataset,
            "source": source,
            "task": episode.task,
            "robot": episode.robot,
            "fps": episode.fps,
            "channels": episode.channels,
            "step_count": len(episode.steps),
            "duration_us": (
                episode.steps[-1].time_us + round(1_000_000 / episode.fps) if episode.steps else 0
            ),
            "trajectory": asdict(trajectory),
            "camera": asdict(episode.camera) if episode.camera else None,
            "raw_assets": {name: asdict(asset) for name, asset in episode.raw_assets.items()},
            "validation": validate(episode),
        }
        with self.connection() as db:
            correction = episode.correction
            if correction is not None:
                parent = db.execute(
                    "SELECT dataset, manifest_sha256, manifest FROM episodes WHERE id = ?",
                    (correction.parent_id,),
                ).fetchone()
                if (parent is None or parent[0] != episode.dataset or correction.parent_id == identity
                        or json.loads(parent[2])["group"] != group):
                    raise CatalogError("A correction must reference an earlier recording of the same episode.")
                manifest["correction"] = {
                    "parent_id": correction.parent_id,
                    "parent_manifest_sha256": parent[1],
                    "reason": correction.reason,
                }
            encoded = canonical_json(manifest)
            manifest_sha = self._put_bytes(iter((encoded,))).sha256
            db.execute(
                "INSERT INTO episodes VALUES (?, ?, ?, ?) ON CONFLICT(id) DO NOTHING",
                (identity, episode.dataset, manifest_sha, encoded),
            )
            existing = db.execute(
                "SELECT manifest_sha256 FROM episodes WHERE id = ?", (identity,)
            ).fetchone()[0]
            if existing != manifest_sha:
                raise CatalogError(f"Episode {episode.number} conflicts with its existing source identity.")
            if correction is not None and manifest["validation"]["status"] == "validated":
                db.execute(
                    "INSERT INTO supersessions VALUES (?, ?) ON CONFLICT(parent_id) DO NOTHING",
                    (correction.parent_id, identity),
                )
                successor = db.execute(
                    "SELECT episode_id FROM supersessions WHERE parent_id = ?", (correction.parent_id,)
                ).fetchone()[0]
                if successor != identity:
                    raise CatalogError("This episode already has a validated correction.")
        return manifest

    def publish(self, dataset: str) -> dict:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("""
                SELECT manifest_sha256, manifest FROM episodes
                WHERE dataset = ? AND id NOT IN (SELECT parent_id FROM supersessions)
            """, (dataset,))
            recordings = sorted(
                ((key, json.loads(raw)) for key, raw in rows),
                key=lambda item: (item[1]["source"]["episode"], item[1]["id"]),
            )
            members = []
            quarantined = []
            for key, recording in recordings:
                entry = {"id": recording["id"], "manifest_sha256": key}
                if recording["validation"]["status"] == "validated":
                    entry["split"] = "validation" if int(recording["group"][:2], 16) < 51 else "train"
                    members.append(entry)
                else:
                    quarantined.append(entry)
            if not members:
                raise CatalogError(f"No validated episodes are available for dataset {dataset!r}.")
            manifest = {
                "schema_version": SCHEMA_VERSION,
                "dataset": dataset,
                "episodes": members,
                "quarantined": quarantined,
            }
            version = self.put_json(manifest).sha256
            db.execute(
                "INSERT INTO versions VALUES (?, ?, ?) ON CONFLICT(id) DO NOTHING",
                (version, dataset, datetime.now(timezone.utc).isoformat(timespec="seconds")),
            )
        return {"id": version, **manifest}

    def index(self) -> list[dict]:
        collections = {}
        with self.connection() as db:
            db.execute("BEGIN")
            rows = db.execute("SELECT manifest FROM episodes ORDER BY rowid")
            for (raw,) in rows:
                record = json.loads(raw)
                dataset = record["dataset"]
                collection = collections.setdefault(dataset, {
                    "id": dataset, "name": DATASETS.get(dataset, dataset),
                    "episodes": [], "versions": [],
                })
                collection["episodes"].append({
                    "id": record["id"],
                    "number": record["source"]["episode"],
                    "task": record["task"],
                    "status": record["validation"]["status"],
                    "duration_us": record["duration_us"],
                    "corrected": "correction" in record,
                })
            for version, dataset, created_at in db.execute(
                "SELECT id, dataset, created_at FROM versions ORDER BY rowid DESC"
            ):
                collections[dataset]["versions"].append({"id": version, "created_at": created_at})
        return list(collections.values())

    def recording(self, identity: str) -> dict:
        with self.connection() as db:
            row = db.execute("SELECT manifest_sha256, manifest FROM episodes WHERE id = ?", (identity,)).fetchone()
        if row is None:
            raise CatalogError("Episode not found.")
        manifest = json.loads(row[1])
        steps = json.loads(self.object_path(manifest["trajectory"]["sha256"]).read_bytes())
        return {**manifest, "manifest_sha256": row[0], "steps": steps}

    def version(self, version: str) -> dict:
        with self.connection() as db:
            row = db.execute("SELECT 1 FROM versions WHERE id = ?", (version,)).fetchone()
        if row is None:
            raise CatalogError("Dataset version not found.")
        return json.loads(self.object_path(version).read_bytes())

    def verify(self, version: str) -> int:
        manifest = self.version(version)
        keys = {version}
        pending = [entry["manifest_sha256"] for entry in manifest["episodes"] + manifest["quarantined"]]
        while pending:
            key = pending.pop()
            if key in keys:
                continue
            keys.add(key)
            recording = json.loads(self.object_path(key).read_bytes())
            keys.add(recording["trajectory"]["sha256"])
            keys.update(asset["sha256"] for asset in recording["raw_assets"].values())
            if recording["camera"] is not None:
                keys.add(recording["camera"]["asset"]["sha256"])
            if "correction" in recording:
                pending.append(recording["correction"]["parent_manifest_sha256"])
        for key in sorted(keys):
            with self.object_path(key).open("rb") as content:
                if hashlib.file_digest(content, "sha256").hexdigest() != key:
                    raise CatalogError(f"Checksum mismatch for object {key}.")
        return len(keys)
