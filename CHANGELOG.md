# Changelog

All notable changes to RoboLake are documented here. The project uses [semantic versioning](https://semver.org/).

## [2.0.0] - 2026-12-04

Validation rules are now versioned and can be re-run on stored episodes, seven new checks catch timing and motion faults, and `robolake diff` with the viewer's **Changes** panel shows how two dataset versions differ.

### Upgrading from 1.x

- Local catalogs (`.robolake/`) created by 1.x can't be opened. Choose a new directory with `--root`, or move the old catalog aside and import again.
- A correction now replaces its parent even when the correction fails validation, and each recording can have only one correction. To fix a failed correction, correct the correction.
- Version manifests now include `rules_version`, and each entry includes `validation_sha256`.

### Changed

- Rules version 3 adds seven validation rules (listed under Added). `clock_skew` is now measured only when every step has a camera frame, so one dropped frame no longer also reports a skew.
- Episodes can declare per-channel `speed_limits`, which the manifest stores (episode schema 3, catalog format 3). Catalogs from earlier 2.0 development builds are refused with instructions, like 1.x catalogs.
- Validation reports are stored separately from episodes, one for each rules version. Changing the rules no longer makes existing episodes impossible to ingest again. Each dataset version records the rules version it used and points to every report by SHA-256, and `verify` checks those reports.
- Episode manifests store the validation inputs (`action_bounds`) and no longer embed the validation result.
- A correction now replaces its parent whether or not it passes validation. Each parent can have one correction, so a failed correction is fixed by correcting the correction.
- Catalogs record their format version. RoboLake 2.x refuses 1.x catalogs with instructions instead of mixing the two formats.

### Fixed

- `publish` no longer includes two revisions of the same source episode. Unlinked revisions now stop the publish with an error.
- A failed correction no longer leaves two quarantine entries for one episode.
- A NaN or infinite action reports `nonfinite_signal` only, not `action_bounds` as well.

### Added

- `python -m robolake diff OLD NEW` compares two versions of a dataset by source episode and reports added, removed, corrected, reverted, newly validated, newly quarantined, re-reasoned, and re-split episodes. `--json` prints the full comparison.
- The viewer has a **Changes** panel that compares the selected version with the next older one by default, or with any other version. Clicking a change opens that episode. The local server serves comparisons at `/api/diff/OLD/NEW`, and the Pages export includes both directions for the demo versions.
- Seven validation rules, each tested with a synthetic fault: `fps_mismatch`, `step_gap`, `frame_gap`, `stale_state`, `idle_episode`, `short_episode`, and `speed_limit` (when the source declares limits). The README lists every rule and its threshold.
- The synthetic sample declares speed limits of 1.5 per second for the arms and 4.0 per second for the grippers, about twice their fastest motion.
- `python -m robolake revalidate DATASET` applies the current rules to every stored recording.
- GitHub Actions CI runs the tests on Python 3.11 to 3.14 and checks that `docs/` matches a fresh `export-pages` build.
- 32 new tests covering rules versions, publish membership, corrections, catalog format, each validation rule, version comparison, the `diff` command, the local server's comparison endpoint, and the Pages export.

## [1.0.0] - 2026-12-04

First public release.

### Added

- Episode model and 10 validation rules, including camera clock skew with a 10 ms tolerance and quarantine for episodes that fail any rule.
- A content-addressed catalog (SQLite and SHA-256 objects) with idempotent ingest, immutable dataset versions, train and validation splits, correction lineage, and checksum verification.
- A bundled synthetic cube-transfer sample with an injected 40 ms timing fault and a correction (`python -m robolake demo --repair`).
- An importer for the pinned public ALOHA LeRobot v3 dataset (`pip install ".[aloha]"`).
- A local episode explorer with synchronized camera replay and state and action charts (`python -m robolake serve`).
- A reproducible GitHub Pages demo (`python -m robolake export-pages`).
- The product requirements document (`docs/PRD.md`).
