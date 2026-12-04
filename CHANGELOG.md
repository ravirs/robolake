# Changelog

All notable changes to RoboLake are documented here. The project uses [semantic versioning](https://semver.org/).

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
