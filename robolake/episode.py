import math
import statistics
from dataclasses import dataclass, field

SCHEMA_VERSION = 3
RULES_VERSION = 3
ALIGNMENT_TOLERANCE_US = 10_000
FPS_TOLERANCE = 0.05
GAP_FACTOR = 1.5
STALE_US = 500_000
IDLE_RANGE = 1e-3
MIN_DURATION_US = 1_000_000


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
    speed_limits: tuple[float, ...] | None = None
    correction: Correction | None = None


def finite(value: float | None) -> bool:
    return value is not None and math.isfinite(value)


def milliseconds(us: float) -> str:
    return f"{us / 1000:g} ms"


def plural(count: int, noun: str) -> str:
    return f"{count} {noun}" + ("" if count == 1 else "s")


def gaps(stamps: tuple[int, ...] | list[int], period: float) -> tuple[int, int, int] | None:
    """Count intervals longer than GAP_FACTOR periods and locate the widest one."""
    late = [
        (second - first, index)
        for index, (first, second) in enumerate(zip(stamps, stamps[1:]))
        if second - first > GAP_FACTOR * period
    ]
    if not late:
        return None
    width, index = max(late)
    return len(late), width, index


def validate(episode: Episode) -> dict:
    issues = []

    def issue(code: str, message: str) -> None:
        issues.append({"code": code, "message": message})

    steps = episode.steps
    if not steps:
        issue("empty_trajectory", "The episode has no recorded steps.")
    if any(step.index != index for index, step in enumerate(steps)):
        issue("step_index", "Step indices must start at zero and be contiguous.")
    ordered = not ((steps and steps[0].time_us < 0) or any(
        next_step.time_us <= step.time_us for step, next_step in zip(steps, steps[1:])
    ))
    if not ordered:
        issue("timestamp_order", "Step timestamps must be nonnegative and strictly increasing.")
    if any(len(values) != len(episode.channels) for step in steps for values in (step.state, step.action)):
        issue("channel_shape", "Each step must have one state and action value per channel.")
    if any(not finite(value) for step in steps for value in (*step.state, *step.action)):
        issue("nonfinite_signal", "The state or action stream contains missing or nonfinite values.")
    if episode.action_bounds is not None:
        low, high = episode.action_bounds
        if any(finite(value) and not low <= value <= high for step in steps for value in step.action):
            issue("action_bounds", "An action is outside the source's declared bounds.")

    # Gap checks measure against the declared rate only after the steps confirm it.
    period = 1_000_000 / episode.fps if episode.fps > 0 else None
    on_rate = False
    if period is None:
        issue("fps_mismatch", "The declared frame rate must be positive.")
    elif ordered and len(steps) > 1:
        measured = statistics.median(second.time_us - first.time_us for first, second in zip(steps, steps[1:]))
        if abs(measured - period) > FPS_TOLERANCE * period:
            issue("fps_mismatch", f"Steps are {milliseconds(measured)} apart, "
                                  f"but {episode.fps} fps implies {milliseconds(period)}.")
        else:
            on_rate = True
            found = gaps([step.time_us for step in steps], period)
            if found:
                count, width, index = found
                issue("step_gap", f"The trajectory has {plural(count, 'gap')} longer than "
                                  f"{milliseconds(GAP_FACTOR * period)}. The widest is "
                                  f"{milliseconds(width)}, after step {index}.")
    if period is not None and ordered and steps:
        duration = steps[-1].time_us - steps[0].time_us + period
        if duration < MIN_DURATION_US:
            issue("short_episode", f"The episode lasts {duration / 1_000_000:.2f} s, "
                                   f"under the {MIN_DURATION_US / 1_000_000:g} s minimum.")

    stale = None
    if ordered:
        start = 0
        for index in range(1, len(steps) + 1):
            if index < len(steps) and steps[index].state == steps[start].state:
                continue
            held = steps[index - 1].time_us - steps[start].time_us
            if (held >= STALE_US and all(finite(value) for value in steps[start].state)
                    and len({step.action for step in steps[start:index]}) > 1
                    and (stale is None or held > stale[0])):
                stale = (held, start)
            start = index
        if stale:
            issue("stale_state", f"The robot state stays identical for {stale[0] / 1_000_000:.2f} s "
                                 f"from step {stale[1]} while the actions change.")
    if stale is None and len(steps) > 1 and episode.channels:
        ranges = []
        for channel in range(len(episode.channels)):
            values = [step.state[channel] for step in steps
                      if channel < len(step.state) and finite(step.state[channel])]
            if values:
                ranges.append(max(values) - min(values))
        if ranges and max(ranges) < IDLE_RANGE:
            issue("idle_episode", f"No state channel moves more than {IDLE_RANGE:g} during the episode.")

    limits = episode.speed_limits
    if limits is not None:
        if len(limits) != len(episode.channels):
            issue("speed_limit", f"The source declares {plural(len(limits), 'speed limit')} "
                                 f"for {plural(len(episode.channels), 'channel')}.")
        elif ordered:
            fast = []
            for index, (first, second) in enumerate(zip(steps, steps[1:])):
                seconds = (second.time_us - first.time_us) / 1_000_000
                for channel, limit in enumerate(limits):
                    if channel >= min(len(first.state), len(second.state)):
                        continue
                    before, after = first.state[channel], second.state[channel]
                    if finite(before) and finite(after) and abs(after - before) / seconds > limit:
                        fast.append((abs(after - before) / seconds / limit, index, channel))
            if fast:
                ratio, index, channel = max(fast)
                limit = limits[channel]
                issue("speed_limit", f"{episode.channels[channel]} exceeds its {limit:g}/s speed limit in "
                                     f"{plural(len(fast), 'interval')}, reaching {ratio * limit:.3g}/s "
                                     f"after step {index}.")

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
        elif on_rate and (found := gaps(pts, period)):
            count, width, index = found
            issue("frame_gap", f"The camera has {plural(count, 'gap')} longer than "
                               f"{milliseconds(GAP_FACTOR * period)}. The widest is "
                               f"{milliseconds(width)}, after frame {index}.")
        # Frames pair with steps by position, which only holds when every step has a frame.
        if len(pts) == len(steps):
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
