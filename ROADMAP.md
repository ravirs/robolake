# RoboLake roadmap

## v1.0.0: what ships today

RoboLake v1 is a dependency-free Python 3.11+ package with a static browser viewer.

| Area | What v1 does | Where |
| --- | --- | --- |
| Episode model | Frozen dataclasses for episodes, steps, camera timelines, assets, and corrections | `robolake/episode.py` |
| Validation | 10 rules (empty trajectory, step index, timestamp order, channel shape, non-finite signal, action bounds, missing camera, frame count, camera timeline, clock skew with a 10 ms tolerance). Any failure quarantines the episode. | `robolake/episode.py` |
| Catalog | SQLite index plus a content-addressed object store (SHA-256). Episode identity is `(source, revision, episode number)`. Ingest is idempotent, and conflicting payloads for one identity are rejected. | `robolake/catalog.py` |
| Versions | Immutable, content-addressed dataset manifests. Validation membership is split about 80/20 train/validation by episode group hash. Quarantined episodes are listed in each version. | `Catalog.publish` |
| Corrections | A corrected recording links to its parent manifest, supersedes it in later versions, and keeps earlier versions unchanged. | `Catalog.ingest`, `demo.repair_demo` |
| Verification | Walks a version's object graph (including correction parents) and re-hashes every object | `Catalog.verify` |
| Sources | Synthetic 4-episode cube-transfer fixture with an injected 40 ms clock fault, plus the pinned public ALOHA LeRobot v3 dataset (optional `av` and `pyarrow` dependencies) | `demo.py`, `aloha.py` |
| Viewer | Local HTTP server with byte-range video and a JSON API. The vanilla JS explorer has synchronized video, state and action charts, filters, lineage, and manifest download. | `server.py`, `web/` |
| GitHub Pages | `export-pages` produces a reproducible static demo in `docs/` (the output is byte-identical on every run) | `pages.py` |
| CLI | `demo`, `import-aloha`, `serve`, `catalog`, `publish`, `manifest`, `verify`, `export-pages` | `cli.py` |

## Review findings to fix in v2

The first four findings were reproduced with scripts against v1.0.0.

| # | Severity | Finding | Fix |
| --- | --- | --- | --- |
| 1 | High | **Done in v2.** **Changing `RULES_VERSION` breaks re-ingest.** The validation report is stored inside the episode manifest. When a rule is added and the same episode is ingested again, ingest raises "conflicts with its existing source identity." Every new validation rule depends on this fix. | Store validation reports separately, keyed by `(episode_id, rules_version)`. A version pins the rules version it used. Add a `revalidate` command. |
| 2 | High | **Done in v2.** **One source episode can appear twice in a published version.** If two revisions of the same episode are ingested without a correction link, both are published as training members in the same group. | `publish` keeps one member per group. It either requires an explicit supersession or uses the newest revision and records why. |
| 3 | Low | **Done in v2.** **A failed correction leaves two quarantine entries** for one physical episode (the original and the failed fix). | Mark a failed correction as superseding its parent in quarantine, or group quarantine entries by episode group. |
| 4 | Low | **Done in v2.** **A NaN action fires two rules** (`nonfinite_signal` and `action_bounds`). | Skip non-finite values in the bounds check. |
| 5 | Medium | **ALOHA downloads are pinned by revision, not by checksum.** A changed or corrupted CDN response with the right length would be accepted. | Pin the expected SHA-256 of each fetched file and check it after download. |
| 6 | Low | **Orphaned objects.** A failed or conflicting ingest still writes its manifest and trajectory objects. Nothing removes unreferenced objects. | Add a `gc` command that keeps everything reachable from the episode, version, and supersession tables. |
| 7 | Low | `demo --serve` always binds to `127.0.0.1` and doesn't accept `--host`, unlike `serve`. | Add `--host`. |
| 8 | Low | The chart uses `Math.min(...values)`, which overflows the call stack on very long episodes (more than about 100k samples). | Use a loop or `reduce`. |
| 9 | Medium | **Test coverage is thin.** The 4 tests cover the clock-skew rule only. The other 9 rules, the HTTP server, the CLI, and Pages export are untested. | Add one fixture per rule, plus server, CLI, and export-determinism tests. |
| 10 | Medium | **Done in v2.** **`docs/` is a committed build output** copied from `robolake/web/`. It can drift from the source without anyone noticing. | Add a CI job that runs `export-pages` and fails if `docs/` differs. |
| 11 | Medium | **The project has no license.** The README attributes ALOHA (MIT), but RoboLake's own code is unlicensed. | Choose and add a `LICENSE`. |

## Housekeeping

- **Done in v2.** Add GitHub Actions to run the tests on Python 3.11 to 3.14 and check that `docs/` is up to date.
- Add `robolake --version` and `robolake.__version__`, both read from package metadata.
- Add Pages metadata: a description, Open Graph and social card tags, and a favicon.
- Add `CONTRIBUTING.md` with the regeneration steps for `docs/`.

## v2 feature candidates

### v2.0.0: Trustworthy versions (released 2026-12-04)

- Rule versioning and `revalidate` (finding #1)
- Seven validation rules in rules version 3: `fps_mismatch`, `step_gap`, `frame_gap`, `stale_state`, `idle_episode`, `short_episode`, and `speed_limit`
- Version diff: `robolake diff` and the viewer's **Changes** panel
- One recording per episode in a version (finding #2), corrections that always replace their parent (finding #3), one report for a NaN action (finding #4), and CI that also checks `docs/` (finding #10)

### v2.1: Next

1. **Check the rules against real data.** Import the ALOHA episodes and confirm the rules version 3 checks don't quarantine good episodes. Tune the thresholds if they do. So far the new rules are tested on synthetic faults only.
2. **Quarantine triage.** Show counts by rule, sort episodes by severity, and attach reviewer notes (for example "accept" or "needs re-record") to an episode.
3. **Version-pinned LeRobot export.** `robolake export VERSION --format lerobot` meets the PRD's "retrieve export by version" requirement.
4. **Viewer usability:**
   - Deep links (`#version=…&episode=…&step=…`)
   - Keyboard controls (Space to play, arrow keys to step frames)
   - Playback speed
   - Per-frame skew chart
   - Multiple channels overlaid on one chart
5. **More validation rules:**
   - Pixel-level duplicate frames. This needs decoded video; `stale_state` covers frozen robot signals.
   - Gripper saturation. This needs each channel's role (arm joint or gripper) in the episode schema.
   - A maximum episode length. This needs a per-task limit from the source.
6. **Remaining review findings:** checksum-pinned ALOHA downloads (#5), a `gc` command for orphaned objects (#6), `--host` for `demo --serve` (#7), the chart's stack overflow on very long episodes (#8), the rest of the test coverage (#9), and a license (#11).

### v2.x: Scale and more sources

- **Generic LeRobot v3 importer.** Import any repo ID and revision, not only the pinned ALOHA sample, with multi-camera support and a camera picker.
- **Training-split statistics.** Compute per-channel mean, standard deviation, minimum, and maximum from the train split only, and pin them in the version, as ACT normalization requires.
- **Storage backends.** Put the object store behind an interface (local or S3/MinIO) so the PRD's object-storage milestone doesn't change the contracts.

### v3: Platform milestones from the PRD

- Kafka episode-ready events with at-least-once delivery and reconciliation
- Spark and Delta Lake processing and the dataset registry
- ACT training run manifests (dataset version, seed, configuration, checkpoint digest)
- Seeded simulation evaluation with 95% confidence intervals and replays linked back to versions

## Branching and releases

- `main` holds the latest release. GitHub Pages serves `main:/docs`, so the live demo always matches a release.
- `v2` is the integration branch for 2.x work. Feature branches (`feat/...`) open pull requests into `v2`. A release merges `v2` into `main` through a pull request and tags `main`, for example `v2.1.0`.
- Patch fixes can ship as `v2.0.x` tags from `main`.
