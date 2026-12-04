import math
from dataclasses import dataclass, field

SCHEMA_VERSION = 2
RULES_VERSION = 2
ALIGNMENT_TOLERANCE_US = 10_000


@dataclass(frozen=True)
class Asset:
    sha256: str
    size: int


@dataclass(frozen=True)
class Camera:
    asset: Asset
    start_us: int
    end_us: int
    frame_pts_us: tuple[int, ...]
    clock_offset_us: int = 0


@dataclass(frozen=True)
class Step:
    index: int
    time_us: int
    state: tuple[float | None, ...]
    action: tuple[float | None, ...]


@dataclass(frozen=True)
class Correction:
    parent_id: str
    reason: str


@dataclass(frozen=True, kw_only=True)
class Episode:
    dataset: str
    source_uri: str
    revision: str
    source_license: str | None
    number: int
    task: str
    robot: str
    fps: int
    channels: tuple[str, ...]
    steps: tuple[Step, ...]
    camera: Camera | None
    raw_assets: dict[str, Asset] = field(default_factory=dict)
    action_bounds: tuple[float, float] | None = None
    correction: Correction | None = None


def validate(episode: Episode) -> dict:
    issues = []

    def issue(code: str, message: str) -> None:
        issues.append({"code": code, "message": message})

    steps = episode.steps
    if not steps:
        issue("empty_trajectory", "The episode has no recorded steps.")
    if any(step.index != index for index, step in enumerate(steps)):
        issue("step_index", "Step indices must start at zero and be contiguous.")
    if (steps and steps[0].time_us < 0) or any(
        next_step.time_us <= step.time_us for step, next_step in zip(steps, steps[1:])
    ):
        issue("timestamp_order", "Step timestamps must be nonnegative and strictly increasing.")
    if any(len(values) != len(episode.channels) for step in steps for values in (step.state, step.action)):
        issue("channel_shape", "Each step must have one state and action value per channel.")
    if any(
        value is None or not math.isfinite(value)
        for step in steps
        for value in (*step.state, *step.action)
    ):
        issue("nonfinite_signal", "The state or action stream contains missing or nonfinite values.")
    if episode.action_bounds is not None:
        low, high = episode.action_bounds
        if any(
            value is not None and math.isfinite(value) and not low <= value <= high
            for step in steps
            for value in step.action
        ):
            issue("action_bounds", "An action is outside the source's declared bounds.")

    camera = episode.camera
    max_skew = None
    if camera is None or camera.asset.size == 0:
        issue("missing_camera", "The required camera asset is missing or empty.")
    else:
        pts = camera.frame_pts_us
        if len(pts) != len(steps):
            issue("frame_count", f"The episode has {len(pts)} camera frames for {len(steps)} steps.")
        if camera.start_us >= camera.end_us or any(
            not camera.start_us <= stamp < camera.end_us for stamp in pts
        ) or any(second <= first for first, second in zip(pts, pts[1:])):
            issue("camera_timeline", "Camera timestamps must increase within the declared episode range.")
        max_skew = max(
            (abs(stamp - camera.start_us + camera.clock_offset_us - step.time_us)
             for stamp, step in zip(pts, steps)),
            default=None,
        )
        if max_skew is not None and max_skew > ALIGNMENT_TOLERANCE_US:
            issue("clock_skew", f"Camera and state differ by up to {max_skew / 1000:g} ms.")

    return {
        "status": "quarantined" if issues else "validated",
        "rules_version": RULES_VERSION,
        "tolerance_us": ALIGNMENT_TOLERANCE_US,
        "max_skew_us": max_skew,
        "issues": issues,
    }
