import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from robolake.catalog import Catalog
from robolake.demo import sample_episode
from robolake.episode import Step, validate


class ValidationRuleTests(unittest.TestCase):
    """Each fixture plants one fault in a clean synthetic episode (25 fps, 120 steps)."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.catalog = Catalog(Path(directory.name))
        self.episode = sample_episode(self.catalog, 0)

    def report(self, episode):
        return validate(episode)["issues"]

    def codes(self, episode):
        return [issue["code"] for issue in self.report(episode)]

    def with_signals(self, states=None, actions=None, **changes):
        steps = tuple(
            Step(step.index, step.time_us,
                 step.state if states is None else tuple(states[step.index]),
                 step.action if actions is None else tuple(actions[step.index]))
            for step in self.episode.steps
        )
        return replace(self.episode, steps=steps, **changes)

    def paused(self, after: int, pause_us: int, camera: bool = True):
        """Delay every step (and optionally every frame) after `after` by `pause_us`."""
        steps = tuple(
            replace(step, time_us=step.time_us + (pause_us if step.index > after else 0))
            for step in self.episode.steps
        )
        episode = replace(self.episode, steps=steps)
        if camera:
            source = self.episode.camera
            episode = replace(episode, camera=replace(
                source,
                end_us=source.end_us + pause_us,
                frame_pts_us=tuple(stamp + (pause_us if index > after else 0)
                                   for index, stamp in enumerate(source.frame_pts_us)),
            ))
        return episode

    def test_bundled_episodes_pass_every_rule(self):
        for number in range(3):
            self.assertEqual(self.report(sample_episode(self.catalog, number)), [])
        self.assertEqual(self.codes(sample_episode(self.catalog, 3)), ["clock_skew"])

    def test_mislabeled_frame_rate(self):
        issues = self.report(replace(self.episode, fps=50))
        self.assertEqual([issue["code"] for issue in issues], ["fps_mismatch"])
        self.assertEqual(issues[0]["message"], "Steps are 40 ms apart, but 50 fps implies 20 ms.")
        self.assertEqual(self.codes(replace(self.episode, fps=0)), ["fps_mismatch"])

    def test_recording_pause_in_both_streams(self):
        issues = self.report(self.paused(after=59, pause_us=40_000))
        self.assertEqual([issue["code"] for issue in issues], ["step_gap", "frame_gap"])
        self.assertEqual(issues[0]["message"],
                         "The trajectory has 1 gap longer than 60 ms. The widest is 80 ms, after step 59.")

    def test_dropped_camera_frame(self):
        camera = self.episode.camera
        pts = camera.frame_pts_us[:60] + camera.frame_pts_us[61:]
        issues = self.report(replace(self.episode, camera=replace(camera, frame_pts_us=pts)))
        # Frames no longer pair with steps by position, so no skew is measured.
        self.assertEqual([issue["code"] for issue in issues], ["frame_count", "frame_gap"])
        self.assertIn("after frame 59", issues[1]["message"])

    def test_gap_in_the_trajectory_only(self):
        # The camera keeps its timing, so the paused steps also drift from their frames.
        self.assertEqual(self.codes(self.paused(after=59, pause_us=40_000, camera=False)),
                         ["step_gap", "clock_skew"])

    def test_frozen_state_while_actions_change(self):
        states = [step.state for step in self.episode.steps]
        states[30:50] = [states[30]] * 20
        issues = self.report(self.with_signals(states, speed_limits=None))
        self.assertEqual([issue["code"] for issue in issues], ["stale_state"])
        self.assertEqual(issues[0]["message"],
                         "The robot state stays identical for 0.76 s from step 30 while the actions change.")

    def test_short_hold_is_not_stale(self):
        states = [step.state for step in self.episode.steps]
        states[30:40] = [states[30]] * 10  # 0.36 s
        self.assertEqual(self.codes(self.with_signals(states, speed_limits=None)), [])

    def test_frozen_state_for_the_whole_episode_is_stale_not_idle(self):
        still = [self.episode.steps[0].state] * len(self.episode.steps)
        self.assertEqual(self.codes(self.with_signals(still)), ["stale_state"])

    def test_idle_episode_with_sensor_noise(self):
        count = len(self.episode.steps)
        noisy = [tuple(0.5 + 1e-5 * ((index + channel) % 3) for channel in range(4)) for index in range(count)]
        self.assertEqual(self.codes(self.with_signals(noisy, noisy)), ["idle_episode"])

    def test_short_episode(self):
        camera = self.episode.camera
        short = replace(
            self.episode,
            steps=self.episode.steps[:20],
            camera=replace(camera, end_us=20 * 40_000, frame_pts_us=camera.frame_pts_us[:20]),
        )
        issues = self.report(short)
        self.assertEqual([issue["code"] for issue in issues], ["short_episode"])
        self.assertEqual(issues[0]["message"], "The episode lasts 0.80 s, under the 1 s minimum.")

    def test_joint_speed_spike(self):
        states = [list(step.state) for step in self.episode.steps]
        states[60][0] += 0.2
        issues = self.report(self.with_signals(states))
        self.assertEqual([issue["code"] for issue in issues], ["speed_limit"])
        self.assertRegex(issues[0]["message"],
                         r"^left_reach exceeds its 1\.5/s speed limit in 2 intervals, reaching 5\.\d+/s after step \d+\.$")

    def test_speed_is_only_checked_against_declared_limits(self):
        states = [list(step.state) for step in self.episode.steps]
        states[60][0] += 0.2
        self.assertEqual(self.codes(self.with_signals(states, speed_limits=None)), [])
        self.assertEqual(self.report(replace(self.episode, speed_limits=(1.0, 1.0)))[0]["message"],
                         "The source declares 2 speed limits for 4 channels.")


if __name__ == "__main__":
    unittest.main()
