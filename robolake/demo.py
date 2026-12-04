from dataclasses import replace
from math import sin, tau
from pathlib import Path

from .catalog import Catalog
from .episode import Camera, Correction, Episode, Step

FPS = 25
STEP_COUNT = 120
FRAME_US = 1_000_000 // FPS
CHANNELS = ("left_reach", "right_reach", "left_gripper", "right_gripper")
# About twice the fastest motion in the synthetic episodes, in units per second.
SPEED_LIMITS = (1.5, 1.5, 4.0, 4.0)


def demo_pose(episode: int, index: int) -> tuple[float, ...]:
    phase = min(index, STEP_COUNT - 1) / (STEP_COUNT - 1)
    shift = episode * 0.014

    def ease(start: float, end: float) -> float:
        x = min(1.0, max(0.0, (phase - start - shift) / (end - start)))
        return x * x * (3.0 - 2.0 * x)

    left = 0.12 + 0.78 * ease(0.18, 0.56) - 0.43 * ease(0.68, 0.98)
    right = 0.18 + 0.32 * ease(0.06, 0.26) + 0.38 * ease(0.33, 0.57) - 0.65 * ease(0.68, 0.96)
    left_grip = 0.82 - 0.61 * ease(0.55, 0.64) + 0.56 * ease(0.86, 0.99)
    right_grip = 0.86 - 0.67 * ease(0.25, 0.34) + 0.59 * ease(0.60, 0.69)
    return tuple(round(value + 0.008 * sin(tau * phase + episode), 5)
                 for value in (left, right, left_grip, right_grip))


def sample_episode(catalog: Catalog, number: int) -> Episode:
    timestamps = tuple(index * FRAME_US for index in range(STEP_COUNT))
    fixtures = Path(__file__).with_name("fixtures")
    camera = Camera(
        asset=catalog.put_file(fixtures / f"cube-transfer-{number}.mp4"),
        start_us=0,
        end_us=STEP_COUNT * FRAME_US,
        frame_pts_us=timestamps,
        clock_offset_us=40_000 if number == 3 else 0,
    )
    steps = tuple(
        Step(index, timestamp, demo_pose(number, index), demo_pose(number, index + 2))
        for index, timestamp in enumerate(timestamps)
    )
    return Episode(
        dataset="demo",
        source_uri="robolake:synthetic-cube-transfer",
        revision="1",
        source_license=None,
        number=number,
        task="Cube transfer",
        robot="Simulated dual arm",
        fps=FPS,
        channels=CHANNELS,
        steps=steps,
        camera=camera,
        action_bounds=(0.0, 1.0),
        speed_limits=SPEED_LIMITS,
    )


def load_demo(catalog: Catalog) -> dict:
    for number in range(4):
        catalog.ingest(sample_episode(catalog, number))
    return catalog.publish("demo")


def repair_demo(catalog: Catalog) -> dict:
    episode = sample_episode(catalog, 3)
    original = catalog.ingest(episode)
    assert episode.camera is not None
    catalog.ingest(replace(
        episode,
        revision="2",
        camera=replace(episode.camera, clock_offset_us=0),
        correction=Correction(original["id"], "Removed the known +40 ms offset from the simulated camera clock."),
    ))
    return catalog.publish("demo")
