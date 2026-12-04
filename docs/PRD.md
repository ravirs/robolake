# RoboLake — Distributed Data Platform for Robot Foundation Models

*Product requirements document · Draft v0.1*

## Product goal

RoboLake gives robotics teams a reproducible path from multimodal demonstrations to policy evaluation. Camera video, robot state, and actions need to stay aligned as episodes move through ingestion, validation, and training. A dataset version should tell an engineer exactly which episodes a policy learned from, how those episodes were processed, and where to inspect the original recordings. The roadmap extends the same contracts to more sources and robot embodiments for foundation-model training.

**First release outcome.** An engineer can import a public robotics dataset, inspect a synchronized episode, publish a validated dataset version, train an Action Chunking with Transformers (ACT) policy from that version, and trace a simulation rollout back to the source data. The workflow uses public data and simulation and requires no physical robot.

## Users

- **Data engineers** onboard datasets and simulator feeds, replay ingestion safely, and diagnose rejected episodes.
- **Robotics ML engineers** train against a pinned dataset version, reproduce a run, and compare policy checkpoints using the same evaluation scenarios.
- **Dataset reviewers** scrub camera footage alongside robot state and actions to identify timing and trajectory problems.

## First release scope

Use LeRobot’s **ALOHA cube-transfer** dataset and the matching `AlohaTransferCube-v0` simulator. The proposed source revision is `6a43d500f101255823a9d2b9dc244eeb01a2cd31`. It contains 50 demonstrations with one RGB camera and 50 Hz robot state and action data. The documented ACT training recipe for that task provides a reference for checking the simulator and data contract. [Pinned dataset metadata](https://huggingface.co/datasets/lerobot/aloha_sim_transfer_cube_human/blob/6a43d500f101255823a9d2b9dc244eeb01a2cd31/meta/info.json), [LeRobot ACT model card](https://huggingface.co/lerobot/act_aloha_sim_transfer_cube_human)

Start with Apache Kafka for ingestion events, S3-compatible object storage for raw and derived assets, and Apache Spark with Delta Lake for processing and the dataset registry. Provide a local CPU workflow for inspecting the data path and a single-GPU workflow for ACT training. Azure Event Hubs and Apache Iceberg remain options if the deployment environment favors either one.

## Requirements and acceptance criteria

The counts and tolerances below are proposed acceptance targets for the first release.

| Capability | Acceptance criteria |
| --- | --- |
| **Ingest public and simulated episodes** | Import the pinned LeRobot dataset and capture at least one scripted simulator episode using the same manifest contract. Persist raw assets and a checksummed manifest before sending an episode-ready Kafka event. A duplicate event and a restart after partial ingestion yield one logical episode with a traceable status. |
| **Process and synchronize trajectories** | Spark maps state and actions to the episode schema and resolves episode ranges within shared video files. Validate required media, schema, timestamp ordering, and documented action limits. At 50 Hz, verify video timing against the declared frame-to-step mapping with a proposed 10 ms tolerance. Quarantine fixtures with missing media, shifted frame timing, reversed timestamps, or invalid actions and report the rule that fired. [LeRobotDataset v3 format](https://huggingface.co/docs/lerobot/lerobot-dataset-v3) |
| **Version and serve datasets** | Account for all 50 source episodes as validated or quarantined. An immutable dataset version pins training-eligible episode IDs and splits, Delta table versions, transformation and validation versions, and asset checksums. A retried publish returns the same version. A CLI retrieves the manifest and LeRobot export by version after a newer version is published. Retain the assets and Delta history those versions reference. [Delta Lake time travel](https://docs.delta.io/delta-batch/) |
| **Inspect episodes** | The dashboard opens episodes from published versions or quarantine and filters by task, source, and validation status. Scrubbing moves the video and the state and action plots on one episode timeline. A reviewer can inspect a known synchronized frame and see the measured skew and rejection reason on a misaligned fixture. Derived playback video preserves its mapping to source timestamps. |
| **Train and reproduce an ACT run** | Train on the published export using training-only normalization statistics. Record the dataset version, split, code and environment versions, configuration, training seed, hardware, and checkpoint digest. The simulator can load the checkpoint and an engineer can resolve it back to its input manifest. |
| **Deploy and evaluate in simulation** | Run the checkpoint closed-loop over 50 independently seeded scenarios reserved before collection and tuning. Report task success with the trial count and a 95% confidence interval. Record timeouts, infrastructure errors, rollout duration, and failure labels, and link replays to the checkpoint and dataset version. Reuse the same initial states and success definition for version comparisons. |

## Data flow and contracts

```mermaid
flowchart TD
  Source["LeRobot importer or simulator producer"] --> Raw["Object storage and episode manifest"]
  Raw --> Kafka["Kafka episode-ready event"]
  Raw -->|Assets| Spark["Spark normalization and validation"]
  Kafka -->|Manifest reference| Spark
  Spark -->|Invalid episodes| Quarantine["Quarantine and validation report"]
  Spark -->|Validated episodes| Registry["Delta Lake dataset registry"]
  Registry --> Viewer["Synchronized episode viewer"]
  Quarantine --> Viewer
  Registry --> Export["Version-pinned LeRobot export"]
  Export --> Train["ACT training"]
  Train --> Eval["Simulation rollouts and evaluation"]
```

- **Episode manifest.** Each episode has a stable ID, source and revision, task, robot embodiment, and source license and attribution. Describe each stream’s timebase, channel names and units, and action representation. Record asset locations, checksums, and ranges within shared files. Keep original timestamps and record any alignment transforms.
- **Ingestion event.** Kafka carries the episode ID, manifest reference and digest, schema version, and event time. Consumers handle at-least-once delivery using stable episode identity and report conflicting payloads for the same identity. Reconciliation re-emits events for durable manifests that were uploaded before an interrupted publish.
- **Dataset version.** Commit a registry entry after its manifest, table snapshots, and export are readable. Curate training versions from validated demonstrations and group related episodes and synthetic derivatives in the same split. Preserve rollout outcomes and source policy IDs for evaluation and failure discovery.
- **Operational metrics.** Record ingestion lag, processing time, and episode counts by stage and validation rule. Use episode, dataset version, and job IDs to connect metrics and diagnostics across the pipeline.

## Delivery plan

| Phases | Milestone | Exit evidence |
| --- | --- | --- |
| **1** | Verify the dataset and simulator pairing | Decode reference episodes, check observation and action layout and cadence, and record a successful rollout from a known ACT checkpoint in the pinned simulator. |
| **2–4** | Add simulator capture, object storage, and Kafka | Import and simulator capture produce compatible manifests. A replay and interrupted run recover with consistent episode and asset counts. |
| **5–7** | Process, validate, catalog, and inspect episodes | Publish a first dataset version from Spark and view synchronized signals and a quarantined episode in the dashboard. |
| **8–9** | Train and evaluate the baseline | Train ACT from the first version and publish a run manifest, checkpoint, seeded evaluation report, and representative replay. |

The first release is ready when a fresh setup can run the data workflow from pinned inputs and a GPU run can produce a checkpoint and evaluation report that link to the exact published dataset and raw episodes.

## Follow-on deliverables

- **Distributed processing and training.** Benchmark 1,000 short episodes on one and two Spark executors and report throughput, 95th-percentile validation latency, and storage volume. Exercise a separate GPU media worker on a compatible decode or transcode job. Run the same ACT pipeline on two GPUs, record throughput and GPU-hours, and resume from a durable checkpoint. [LeRobot multi-GPU training](https://huggingface.co/docs/lerobot/multi_gpu_training)
- **Isaac Lab synthetic generation.** Use Isaac Lab Mimic with seed demonstrations for one supported manipulation task, such as Franka cube stacking. Generate at least 20 successful episodes that pass RoboLake validation. Track generator and environment versions, seeds, randomization settings, and parent demo IDs. Publish them under their own dataset version and verify task, camera, and action compatibility before combining them with another source. [Isaac Lab Mimic documentation](https://isaac-sim.github.io/IsaacLab/main/source/features/imitation-learning/teleop_imitation.html)
- **Failure-driven collection and retraining (phase 10).** Use exploratory simulator rollouts to identify a recurring failure, such as a dropped cube during handoff. Collect successful corrective demonstrations with an expert or scripted controller, validate them, and publish a successor dataset version. Retrain with the same ACT recipe and compare both checkpoints on the reserved evaluation scenarios. Link the failure, collection batch, dataset version, and measured change in success rate. [ACT scripted policy reference](https://github.com/tonyzhaozh/act/blob/main/scripted_policy.py)

## Open decisions

- **Compute budget.** Set the budget for the first ACT run and identify a compatible host for two-GPU training and Isaac Lab.
- **Policy performance.** Measure the first baseline, then define the improvement and regression criteria before evaluating retrained candidates.
- **Dataset expansion.** Select an Open X-Embodiment subset or a second LeRobot dataset after the first task is reproducible. Verify its modality coverage, action semantics, and redistribution terms before onboarding. [Open X-Embodiment project](https://github.com/google-deepmind/open_x_embodiment)
- **Policy comparison.** Use the first ACT run to establish a reference. Diffusion Policy is a candidate for a later comparison on the same task, dataset, and evaluation scenarios.

## Publication

The GitHub release can pair this PRD with setup instructions, an architecture diagram, a dashboard replay, and a measured evaluation report. Record source licenses and attribution and include fetch scripts for upstream assets. A LinkedIn article can follow one episode from raw recording to policy evaluation and show what changed when a simulation failure informed the next dataset version.
