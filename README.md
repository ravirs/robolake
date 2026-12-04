# RoboLake

RoboLake ingests robotics episodes, checks the alignment of camera frames and robot signals, and publishes reproducible dataset versions. The local build uses SQLite and content-addressed files. The browser demo uses verified snapshots of the bundled synthetic dataset. [Interactive demo](https://ravirs.github.io/robolake/) · [Product requirements](docs/PRD.md) · [Roadmap](ROADMAP.md) · [Changelog](CHANGELOG.md)

## Demo walkthrough

1. Click **Investigate timing fault**. Episode 0003 has a 40 ms clock offset against a 10 ms tolerance. Its camera and state and action data are available for review, and V1 has three validated episodes and one in quarantine.
2. Click **See corrected version**. V2 applies the known offset correction, validates all four episodes, and retains the original camera checksum. The **Changes** panel compares V2 with V1: one corrected episode, now validated, and three unchanged. Click a change to open that episode.
3. Open **Correction lineage** to trace the repaired episode to its original record. Download either version’s **Dataset manifest** to inspect the checksummed episode membership.

```mermaid
flowchart LR
    A["Synthetic fixture or LeRobot import"] --> B["Checksummed assets and SQLite catalog"]
    B --> C["Trajectory and clock validation"]
    C --> D["Immutable dataset manifest"]
    D --> E["Browser replay and quality report"]
```

## Run the bundled sample

From this directory, use Python 3.11 or later.

```sh
python -m robolake demo --serve
```

Open `http://127.0.0.1:8765`. The synthetic sample has four cube-transfer episodes. Three pass validation. One has an intentional 40 ms camera clock offset and appears in **Quarantine**. Select an episode, scrub the camera timeline, and choose a state and action channel to inspect.

The bundled sample runs with the Python standard library. The catalog and assets live in `.robolake/` by default. Stop the viewer with **Ctrl+C**. Run `python -m robolake serve --port 8766` to use a different port.

To reproduce the correction locally, run `python -m robolake demo --repair`. The command publishes the corrected dataset version and retains the original snapshot for review.

## Import the public ALOHA sample

Use a virtual environment for the Parquet reader and video decoder. Start with three episodes. The first import downloads roughly 69 MB because those episodes share a video shard. Subsequent imports reuse the download cache.

### macOS or Linux

```sh
python3 -m venv .venv
.venv/bin/python -m pip install ".[aloha]"
.venv/bin/python -m robolake import-aloha --episodes 3
.venv/bin/python -m robolake serve
```

### Windows PowerShell

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install ".[aloha]"
.\.venv\Scripts\python.exe -m robolake import-aloha --episodes 3
.\.venv\Scripts\python.exe -m robolake serve
```

Select **ALOHA cube transfer** in the viewer. Refresh the page if the viewer was open during import. The source camera is AV1. Use an AV1-capable browser such as current Chrome or Firefox for playback.

The adapter uses revision `6a43d500f101255823a9d2b9dc244eeb01a2cd31` and verifies decoded video timestamps against the episode’s Parquet steps. It preserves the raw shards and source metadata as content-addressed objects. The dataset card identifies the license as MIT and attributes the demonstrations to Tony Zhao, Vikash Kumar, Sergey Levine, and Chelsea Finn. [Dataset card and attribution](https://huggingface.co/datasets/lerobot/aloha_sim_transfer_cube_human), [LeRobotDataset v3 format](https://huggingface.co/docs/lerobot/lerobot-dataset-v3)

## Validation rules

An episode is quarantined when any rule fails. Rules version 3 applies the checks below. The thresholds are constants in `robolake/episode.py`. If you change one, bump `RULES_VERSION` and run `revalidate`.

| Rule | Quarantines an episode when |
| --- | --- |
| `empty_trajectory` | It has no steps. |
| `step_index` | Step indices don't start at 0 or aren't contiguous. |
| `timestamp_order` | Step timestamps are negative or don't strictly increase. |
| `channel_shape` | A step doesn't have one state value and one action value per channel. |
| `nonfinite_signal` | A state or action value is missing, NaN, or infinite. |
| `action_bounds` | An action is outside the bounds the source declares. Skipped when the source declares none. |
| `fps_mismatch` | The median step interval is more than 5% away from the declared frame rate, or the declared rate isn't positive. |
| `step_gap` | Two consecutive steps are more than 1.5 frame periods apart. |
| `short_episode` | It lasts less than 1 second. |
| `stale_state` | The whole state vector stays identical for at least 0.5 s while the actions change, which points to a frozen sensor or logger. |
| `idle_episode` | No state channel moves more than 0.001 during the episode. |
| `speed_limit` | A state channel moves faster than the per-second limit the source declares. Skipped when the source declares none. |
| `missing_camera` | The camera asset is missing or empty. |
| `frame_count` | The episode has a different number of camera frames than steps. |
| `camera_timeline` | A frame timestamp falls outside the episode range, or the timestamps don't strictly increase. |
| `frame_gap` | Two consecutive camera frames are more than 1.5 frame periods apart. |
| `clock_skew` | A camera frame and its step differ by more than 10 ms. Measured only when every step has a frame. |

The gap checks run only after the steps confirm the declared frame rate, so a mislabeled rate reports `fps_mismatch` alone. The synthetic sample declares speed limits of 1.5 per second for the arms and 4.0 per second for the grippers. The ALOHA import declares no action bounds or speed limits.

## Inspect or verify a version

```sh
python -m robolake catalog
python -m robolake manifest VERSION_ID
python -m robolake verify VERSION_ID
python -m robolake revalidate demo
python -m robolake diff OLD_VERSION NEW_VERSION
```

Use the full version ID printed by ingestion or listed in the catalog. The viewer also offers the manifest as a JSON download. A manifest pins eligible episodes, group-based train and validation assignments, quarantine records, and the validation rules version. Each record points to its episode manifest, validation report, trajectory, and original assets by SHA-256. Repeating an import and publish with the same inputs returns the same version ID.

`diff` compares two versions of a dataset one source episode at a time, so a corrected recording is matched with the recording it replaced. It lists each episode that was added, removed, corrected, newly validated, newly quarantined, quarantined for different reasons, or moved between splits, and it uses the validation reports each version pinned. Add `--json` for machine-readable output. The viewer's **Changes** panel shows the same comparison, by default against the next older version.

When the validation rules change, `revalidate` applies them to every stored recording, and the next `publish` creates a version under the new rules. Earlier versions keep the reports they were published with.

A version holds one recording for each source episode. A correction replaces its parent even if the correction fails validation. To fix a failed correction, ingest a correction of that correction. If two revisions of the same episode aren't linked by a correction, `publish` stops with an error instead of including both.

Catalogs created by RoboLake 1.x or by an earlier 2.0 development build use an older format and can't be opened by this version. Choose a new directory with `--root`, or move `.robolake/` aside and import again.

Use `python -m robolake --root PATH COMMAND` to choose a different catalog directory. The local viewer binds to loopback by default.

## Development

```sh
python -m unittest discover -s tests
```

Pull requests run the tests on Python 3.11 to 3.14 and check that `docs/` matches a fresh `export-pages` build.

The local milestone exercises the episode, validation, and version contracts. The next infrastructure milestone adds Kafka delivery and Spark/Delta processing around those contracts. ACT training and simulator evaluation build on the published dataset versions.

## GitHub Pages

Regenerate the browser demo from the repository root. Replace `OWNER/NAME` with the GitHub repository for the site.

```sh
rm -rf docs/data
python -m robolake export-pages --output docs --repository OWNER/NAME
python -m http.server 8000 --directory docs
```

Removing `docs/data` first clears files left over from earlier dataset versions.

Open `http://127.0.0.1:8000` to preview the generated files. In the GitHub repository, use **Settings → Pages → Deploy from a branch** and select **main** and **/docs**. The published files contain the generated synthetic case, camera clips, and dataset manifests. [GitHub Pages publishing sources](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site)
