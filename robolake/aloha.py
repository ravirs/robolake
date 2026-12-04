import json
import shutil
import tempfile
from bisect import bisect_left
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.request import urlopen

from .catalog import Catalog, CatalogError
from .episode import Asset, Camera, Episode, Step

SOURCE = "https://huggingface.co/datasets/lerobot/aloha_sim_transfer_cube_human"
REVISION = "6a43d500f101255823a9d2b9dc244eeb01a2cd31"
CAMERA_KEY = "observation.images.top"
VIDEO_META = f"videos/{CAMERA_KEY}"
EPISODES_META = "meta/episodes/chunk-000/file-000.parquet"


@dataclass(frozen=True)
class CachedFile:
    path: Path
    asset: Asset


def download(path: Path, relative: str, progress: Callable[[str], None]) -> None:
    if path.is_file() and path.stat().st_size > 0:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    progress(f"Downloading {relative}")
    with urlopen(f"{SOURCE}/resolve/{REVISION}/{relative}", timeout=60) as remote:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as staged:
            temporary = Path(staged.name)
            try:
                shutil.copyfileobj(remote, staged, length=1024 * 1024)
                staged.close()
                expected = remote.headers.get("Content-Length")
                received = temporary.stat().st_size
                if received == 0 or (expected is not None and received != int(expected)):
                    raise CatalogError(f"Incomplete download for {relative}.")
                temporary.replace(path)
            finally:
                staged.close()
                temporary.unlink(missing_ok=True)


def absolute_time_us(seconds: float) -> int:
    return round(seconds * 1_000_000)


def import_aloha(catalog: Catalog, limit: int, progress: Callable[[str], None]) -> dict:
    try:
        import av
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise CatalogError('Install the ALOHA dependencies with python -m pip install ".[aloha]".') from exc

    cache = catalog.root / "downloads" / "aloha" / REVISION
    files: dict[str, CachedFile] = {}

    def fetch(relative: str) -> CachedFile:
        if relative not in files:
            path = cache / relative
            download(path, relative, progress)
            files[relative] = CachedFile(path, catalog.put_file(path))
        return files[relative]

    info_file = fetch("meta/info.json")
    episode_file = fetch(EPISODES_META)
    info = json.loads(info_file.path.read_text(encoding="utf-8"))
    if info["codebase_version"] != "v3.0" or not 1 <= limit <= info["total_episodes"]:
        raise CatalogError("The pinned LeRobot metadata or requested episode count is invalid.")
    channels = tuple(info["features"]["observation.state"]["names"]["motors"])
    action_channels = tuple(info["features"]["action"]["names"]["motors"])
    if channels != action_channels:
        raise CatalogError("The state and action channel order differs in the source metadata.")

    selected = sorted(
        pq.read_table(episode_file.path).to_pylist(), key=lambda row: row["episode_index"]
    )[:limit]
    latest_end: dict[str, int] = {}

    def video_path(row: dict) -> str:
        return info["video_path"].format(
            video_key=CAMERA_KEY,
            chunk_index=row[f"{VIDEO_META}/chunk_index"],
            file_index=row[f"{VIDEO_META}/file_index"],
        )

    for row in selected:
        path = video_path(row)
        end = absolute_time_us(row[f"{VIDEO_META}/to_timestamp"])
        latest_end[path] = max(latest_end.get(path, 0), end)

    timelines: dict[str, list[int]] = {}
    for relative, stop in latest_end.items():
        media = fetch(relative)
        times = []
        progress(f"Reading camera timestamps from {relative}")
        try:
            with av.open(str(media.path)) as video:
                for frame in video.decode(video=0):
                    if frame.pts is None or frame.is_corrupt:
                        raise CatalogError(f"An unreadable camera frame was found in {relative}.")
                    stamp = absolute_time_us(frame.pts * frame.time_base)
                    if stamp >= stop:
                        break
                    times.append(stamp)
        except av.FFmpegError as exc:
            raise CatalogError(f"Could not decode {relative}: {exc}") from exc
        timelines[relative] = times

    fields = ["frame_index", "timestamp", "observation.state", "action"]
    for row in selected:
        number = row["episode_index"]
        relative = info["data_path"].format(
            chunk_index=row["data/chunk_index"], file_index=row["data/file_index"]
        )
        table = fetch(relative)
        samples = pq.read_table(
            table.path, columns=fields, filters=[("episode_index", "=", number)]
        ).to_pylist()
        if len(samples) != row["length"]:
            raise CatalogError(f"Episode {number} does not match its declared Parquet row count.")
        steps = tuple(
            Step(
                sample["frame_index"], absolute_time_us(sample["timestamp"]),
                tuple(sample["observation.state"]), tuple(sample["action"]),
            )
            for sample in samples
        )
        media_path = video_path(row)
        start = absolute_time_us(row[f"{VIDEO_META}/from_timestamp"])
        end = absolute_time_us(row[f"{VIDEO_META}/to_timestamp"])
        pts = timelines[media_path]
        camera = Camera(
            fetch(media_path).asset, start, end, tuple(pts[bisect_left(pts, start):bisect_left(pts, end)])
        )
        catalog.ingest(Episode(
            dataset="aloha",
            source_uri=SOURCE,
            revision=REVISION,
            source_license="MIT",
            number=number,
            task=row["tasks"][0],
            robot="ALOHA dual arm",
            fps=info["fps"],
            channels=channels,
            steps=steps,
            camera=camera,
            raw_assets={
                "meta/info.json": info_file.asset,
                EPISODES_META: episode_file.asset,
                relative: table.asset,
            },
        ))
    return catalog.publish("aloha")
