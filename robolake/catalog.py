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

from . import episode as rules
from .episode import SCHEMA_VERSION, Asset, Camera, Episode, Step, validate

SHA256 = re.compile(r"[a-f0-9]{64}")
DATASETS = {"demo": "Synthetic cube transfer", "aloha": "ALOHA cube transfer"}
# Bump whenever stored episode manifests change shape.
CATALOG_FORMAT = 3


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


def stored_episode(manifest: dict, steps: list[dict]) -> Episode:
    """Rebuild an episode's validation inputs from its stored manifest and trajectory."""
    source = manifest["source"]
    camera = manifest["camera"]
    bounds = manifest["action_bounds"]
    return Episode(
        dataset=manifest["dataset"],
        source_uri=source["uri"],
        revision=source["revision"],
        source_license=source["license"],
        number=source["episode"],
        task=manifest["task"],
        robot=manifest["robot"],
        fps=manifest["fps"],
        channels=tuple(manifest["channels"]),
        steps=tuple(
            Step(step["index"], step["time_us"], tuple(step["state"]), tuple(step["action"]))
            for step in steps
        ),
        camera=None if camera is None else Camera(
            asset=Asset(**camera["asset"]),
            start_us=camera["start_us"],
            end_us=camera["end_us"],
            frame_pts_us=tuple(camera["frame_pts_us"]),
            clock_offset_us=camera["clock_offset_us"],
        ),
        action_bounds=None if bounds is None else (bounds[0], bounds[1]),
        speed_limits=None if manifest["speed_limits"] is None else tuple(manifest["speed_limits"]),
    )


class Catalog:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.objects = self.root / "objects"
        self.database = self.root / "catalog.sqlite3"
        self.objects.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            catalog_format = db.execute("PRAGMA user_version").fetchone()[0]
            if catalog_format > CATALOG_FORMAT:
                raise CatalogError(f"The catalog in {self.root} needs a newer version of RoboLake.")
            if catalog_format < CATALOG_FORMAT and db.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'episodes'"
            ).fetchone() and db.execute("SELECT 1 FROM episodes LIMIT 1").fetchone():
                raise CatalogError(
                    f"The catalog in {self.root} was created by an earlier version of RoboLake "
                    f"(format {catalog_format}) and can't be upgraded in place. "
                    "Choose a new directory with --root, or move this one aside and import again."
                )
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
                CREATE TABLE IF NOT EXISTS validations (
                    episode_id TEXT NOT NULL,
                    rules_version INTEGER NOT NULL,
                    report_sha256 TEXT NOT NULL,
                    report BLOB NOT NULL,
                    PRIMARY KEY (episode_id, rules_version)
                );
            """)
            db.execute(f"PRAGMA user_version = {CATALOG_FORMAT}")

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

    def _validation(self, db: sqlite3.Connection, record: dict, manifest_sha: str,
                    steps: list[dict] | None = None) -> tuple[str, dict]:
        """Return the episode's report under the current rules, validating it first if needed."""
        query = "SELECT report_sha256, report FROM validations WHERE episode_id = ? AND rules_version = ?"
        key = (record["id"], rules.RULES_VERSION)
        row = db.execute(query, key).fetchone()
        if row is None:
            if steps is None:
                steps = json.loads(self.object_path(record["trajectory"]["sha256"]).read_bytes())
            report = {
                "episode_id": record["id"],
                "episode_manifest_sha256": manifest_sha,
                **validate(stored_episode(record, steps)),
            }
            encoded = canonical_json(report)
            report_sha = self._put_bytes(iter((encoded,))).sha256
            db.execute(
                "INSERT INTO validations VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (*key, report_sha, encoded),
            )
            row = db.execute(query, key).fetchone()
        return row[0], json.loads(row[1])

    def ingest(self, episode: Episode) -> dict:
        source = {
            "uri": episode.source_uri,
            "revision": episode.revision,
            "license": episode.source_license,
            "episode": episode.number,
        }
        identity = digest(canonical_json([episode.source_uri, episode.revision, episode.number]))
        group = digest(canonical_json([episode.source_uri, episode.number]))
        steps = [step_payload(step) for step in episode.steps]
        trajectory = self.put_json(steps)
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
            "action_bounds": episode.action_bounds,
            "speed_limits": episode.speed_limits,
            "raw_assets": {name: asdict(asset) for name, asset in episode.raw_assets.items()},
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
            if correction is not None:
                # A correction replaces its parent whether or not it passes validation,
                # so each physical episode has one current recording.
                db.execute(
                    "INSERT INTO supersessions VALUES (?, ?) ON CONFLICT(parent_id) DO NOTHING",
                    (correction.parent_id, identity),
                )
                successor = db.execute(
                    "SELECT episode_id FROM supersessions WHERE parent_id = ?", (correction.parent_id,)
                ).fetchone()[0]
                if successor != identity:
                    raise CatalogError("This episode already has a correction. Correct its latest recording instead.")
            record = json.loads(encoded)
            report_sha, report = self._validation(db, record, manifest_sha, steps)
        return {**record, "manifest_sha256": manifest_sha, "validation": report, "validation_sha256": report_sha}

    def publish(self, dataset: str) -> dict:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("""
                SELECT manifest_sha256, manifest FROM episodes
                WHERE dataset = ? AND id NOT IN (SELECT parent_id FROM supersessions)
            """, (dataset,)).fetchall()
            groups: dict[str, list[tuple[str, dict]]] = {}
            for key, raw in rows:
                recording = json.loads(raw)
                groups.setdefault(recording["group"], []).append((key, recording))
            for candidates in groups.values():
                if len(candidates) > 1:
                    number = candidates[0][1]["source"]["episode"]
                    revisions = ", ".join(sorted(recording["source"]["revision"] for _, recording in candidates))
                    raise CatalogError(
                        f"Episode {number} has {len(candidates)} recordings that don't supersede each other "
                        f"(revisions {revisions}). Ingest the newer recording as a correction of the older one."
                    )
            recordings = sorted(
                (candidates[0] for candidates in groups.values()),
                key=lambda item: (item[1]["source"]["episode"], item[1]["id"]),
            )
            members = []
            quarantined = []
            for key, recording in recordings:
                report_sha, report = self._validation(db, recording, key)
                entry = {"id": recording["id"], "manifest_sha256": key, "validation_sha256": report_sha}
                if report["status"] == "validated":
                    entry["split"] = "validation" if int(recording["group"][:2], 16) < 51 else "train"
                    members.append(entry)
                else:
                    quarantined.append(entry)
            if not members:
                raise CatalogError(f"No validated episodes are available for dataset {dataset!r}.")
            manifest = {
                "schema_version": SCHEMA_VERSION,
                "dataset": dataset,
                "rules_version": rules.RULES_VERSION,
                "episodes": members,
                "quarantined": quarantined,
            }
            version = self.put_json(manifest).sha256
            db.execute(
                "INSERT INTO versions VALUES (?, ?, ?) ON CONFLICT(id) DO NOTHING",
                (version, dataset, datetime.now(timezone.utc).isoformat(timespec="seconds")),
            )
        return {"id": version, **manifest}

    def revalidate(self, dataset: str) -> dict:
        """Apply the current rules to every recording of a dataset and count the outcomes."""
        counts = {"rules_version": rules.RULES_VERSION, "validated": 0, "quarantined": 0}
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute(
                "SELECT manifest_sha256, manifest FROM episodes WHERE dataset = ?", (dataset,)
            ).fetchall()
            if not rows:
                raise CatalogError(f"No episodes have been ingested for dataset {dataset!r}.")
            for key, raw in rows:
                _, report = self._validation(db, json.loads(raw), key)
                counts[report["status"]] += 1
        return counts

    def index(self) -> list[dict]:
        collections = {}
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("SELECT manifest_sha256, manifest FROM episodes ORDER BY rowid").fetchall()
            for key, raw in rows:
                record = json.loads(raw)
                _, report = self._validation(db, record, key)
                dataset = record["dataset"]
                collection = collections.setdefault(dataset, {
                    "id": dataset, "name": DATASETS.get(dataset, dataset),
                    "episodes": [], "versions": [],
                })
                collection["episodes"].append({
                    "id": record["id"],
                    "number": record["source"]["episode"],
                    "task": record["task"],
                    "status": report["status"],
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
            report_sha, report = self._validation(db, manifest, row[0], steps)
        return {
            **manifest, "manifest_sha256": row[0], "validation": report,
            "validation_sha256": report_sha, "steps": steps,
        }

    def version(self, version: str) -> dict:
        with self.connection() as db:
            row = db.execute("SELECT 1 FROM versions WHERE id = ?", (version,)).fetchone()
        if row is None:
            raise CatalogError("Dataset version not found.")
        return json.loads(self.object_path(version).read_bytes())

    def verify(self, version: str) -> int:
        manifest = self.version(version)
        entries = manifest["episodes"] + manifest["quarantined"]
        keys = {version, *(entry["validation_sha256"] for entry in entries)}
        pending = [entry["manifest_sha256"] for entry in entries]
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
