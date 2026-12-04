# RoboLake

RoboLake ingests robotics episodes, checks the alignment of camera frames and robot signals, and publishes reproducible dataset versions. The local build uses SQLite and content-addressed files. The browser demo uses verified snapshots of the bundled synthetic dataset. [Interactive demo](https://ravirs.github.io/robolake/) · [Product requirements](docs/PRD.md) · [Roadmap](ROADMAP.md) · [Changelog](CHANGELOG.md)

## Demo walkthrough

1. Click **Investigate timing fault**. Episode 0003 has a 40 ms clock offset against a 10 ms tolerance. Its camera and state and action data are available for review, and V1 has three validated episodes and one in quarantine.
2. Click **See corrected version**. V2 applies the known offset correction, validates all four episodes, and retains the original camera checksum.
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

## Inspect or verify a version

```sh
python -m robolake catalog
python -m robolake manifest VERSION_ID
python -m robolake verify VERSION_ID
python -m robolake revalidate demo
```

Use the full version ID printed by ingestion or listed in the catalog. The viewer also offers the manifest as a JSON download. A manifest pins eligible episodes, group-based train and validation assignments, quarantine records, and the validation rules version. Each record points to its episode manifest, validation report, trajectory, and original assets by SHA-256. Repeating an import and publish with the same inputs returns the same version ID.

When the validation rules change, `revalidate` applies them to every stored recording, and the next `publish` creates a version under the new rules. Earlier versions keep the reports they were published with.

A version holds one recording for each source episode. A correction replaces its parent even if the correction fails validation. To fix a failed correction, ingest a correction of that correction. If two revisions of the same episode aren't linked by a correction, `publish` stops with an error instead of including both.

Catalogs created by RoboLake 1.x use an older format and can't be opened by 2.x. Choose a new directory with `--root`, or move `.robolake/` aside and import again.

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
