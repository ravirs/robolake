import json
import math
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from robolake import episode as rules
from robolake.catalog import Catalog, CatalogError
from robolake.demo import load_demo, sample_episode
from robolake.episode import Correction, Step, validate


class CatalogTestCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.catalog = Catalog(self.root)


class RulesVersionTests(CatalogTestCase):
    def test_new_rules_revalidate_existing_episodes_without_a_conflict(self):
        first = load_demo(self.catalog)
        self.assertEqual(first["rules_version"], rules.RULES_VERSION)
        self.assertEqual(len(first["quarantined"]), 1)

        newer = rules.RULES_VERSION + 1
        with mock.patch.object(rules, "RULES_VERSION", newer), \
                mock.patch.object(rules, "ALIGNMENT_TOLERANCE_US", 50_000):
            # Version 1.0 raised "conflicts with its existing source identity" here.
            second = load_demo(self.catalog)
            self.assertEqual(self.catalog.revalidate("demo"),
                             {"rules_version": newer, "validated": 4, "quarantined": 0})
            recording = self.catalog.recording(first["quarantined"][0]["id"])
            self.assertEqual(recording["validation"]["rules_version"], newer)
            self.assertEqual(recording["validation"]["status"], "validated")

        self.assertEqual(second["rules_version"], newer)
        self.assertEqual(len(second["episodes"]), 4)
        self.assertEqual(second["quarantined"], [])
        self.assertNotEqual(first["id"], second["id"])
        # The earlier version stays pinned to the rules it was published with.
        self.assertEqual(self.catalog.version(first["id"])["quarantined"], first["quarantined"])
        self.assertGreater(self.catalog.verify(first["id"]), 4)
        self.assertGreater(self.catalog.verify(second["id"]), 4)

    def test_episode_manifests_do_not_embed_validation_results(self):
        version = load_demo(self.catalog)
        entry = version["episodes"][0]
        manifest = json.loads(self.catalog.object_path(entry["manifest_sha256"]).read_bytes())
        self.assertNotIn("validation", manifest)
        self.assertEqual(manifest["action_bounds"], [0.0, 1.0])
        report = json.loads(self.catalog.object_path(entry["validation_sha256"]).read_bytes())
        self.assertEqual(report["episode_id"], entry["id"])
        self.assertEqual(report["episode_manifest_sha256"], entry["manifest_sha256"])
        self.assertEqual(report["status"], "validated")

    def test_verification_detects_a_changed_validation_report(self):
        version = load_demo(self.catalog)
        report = self.catalog.object_path(version["quarantined"][0]["validation_sha256"])
        report.write_bytes(report.read_bytes().replace(b"quarantined", b"validated"))
        with self.assertRaisesRegex(CatalogError, "Checksum mismatch"):
            self.catalog.verify(version["id"])

    def test_nonfinite_action_reports_one_rule(self):
        episode = sample_episode(self.catalog, 0)
        steps = list(episode.steps)
        step = steps[5]
        steps[5] = Step(step.index, step.time_us, step.state, (math.nan, *step.action[1:]))
        issues = validate(replace(episode, steps=tuple(steps)))["issues"]
        self.assertEqual([issue["code"] for issue in issues], ["nonfinite_signal"])

    def test_ingest_and_stored_validation_agree_for_nonfinite_values(self):
        episode = sample_episode(self.catalog, 0)
        steps = list(episode.steps)
        step = steps[5]
        steps[5] = Step(step.index, step.time_us, step.state, (math.inf, *step.action[1:]))
        ingested = self.catalog.ingest(replace(episode, steps=tuple(steps)))
        with mock.patch.object(rules, "RULES_VERSION", rules.RULES_VERSION + 1):
            stored = self.catalog.recording(ingested["id"])["validation"]
        self.assertEqual(stored["issues"], ingested["validation"]["issues"])


class PublishTests(CatalogTestCase):
    def test_unlinked_revisions_of_one_episode_are_not_published_together(self):
        load_demo(self.catalog)
        original = sample_episode(self.catalog, 0)
        self.catalog.ingest(replace(original, revision="2"))
        with self.assertRaisesRegex(CatalogError, r"Episode 0 has 2 recordings .*revisions 1, 2"):
            self.catalog.publish("demo")

    def test_linking_the_new_revision_publishes_one_member_per_episode(self):
        load_demo(self.catalog)
        original = sample_episode(self.catalog, 0)
        parent = self.catalog.ingest(original)
        newer = self.catalog.ingest(replace(
            original, revision="2", correction=Correction(parent["id"], "Re-exported at source revision 2."),
        ))
        version = self.catalog.publish("demo")
        entries = version["episodes"] + version["quarantined"]
        groups = [self.catalog.recording(entry["id"])["group"] for entry in entries]
        self.assertEqual(len(groups), len(set(groups)))
        self.assertIn(newer["id"], {entry["id"] for entry in version["episodes"]})
        self.assertNotIn(parent["id"], {entry["id"] for entry in entries})

    def test_a_failed_correction_replaces_its_parent_in_quarantine(self):
        load_demo(self.catalog)
        faulty = sample_episode(self.catalog, 3)
        original = self.catalog.ingest(faulty)
        partial = self.catalog.ingest(replace(
            faulty, revision="2", camera=replace(faulty.camera, clock_offset_us=30_000),
            correction=Correction(original["id"], "Removed 10 ms of the offset."),
        ))
        version = self.catalog.publish("demo")
        self.assertEqual([entry["id"] for entry in version["quarantined"]], [partial["id"]])

        with self.assertRaisesRegex(CatalogError, "already has a correction"):
            self.catalog.ingest(replace(
                faulty, revision="3", camera=replace(faulty.camera, clock_offset_us=0),
                correction=Correction(original["id"], "Removed the full offset."),
            ))
        fixed = self.catalog.ingest(replace(
            faulty, revision="3", camera=replace(faulty.camera, clock_offset_us=0),
            correction=Correction(partial["id"], "Removed the remaining 30 ms offset."),
        ))
        repaired = self.catalog.publish("demo")
        self.assertEqual(repaired["quarantined"], [])
        self.assertIn(fixed["id"], {entry["id"] for entry in repaired["episodes"]})
        self.assertGreater(self.catalog.verify(repaired["id"]), 4)


class CatalogFormatTests(unittest.TestCase):
    def test_a_version_1_catalog_is_refused_instead_of_mixed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with sqlite3.connect(root / "catalog.sqlite3") as db:
                db.execute("CREATE TABLE episodes (id TEXT PRIMARY KEY, dataset TEXT NOT NULL, "
                           "manifest_sha256 TEXT NOT NULL, manifest BLOB NOT NULL)")
                db.execute("INSERT INTO episodes VALUES ('a', 'demo', 'b', '{}')")
            db.close()
            with self.assertRaisesRegex(CatalogError, "created by an earlier version of RoboLake"):
                Catalog(root)

    def test_reopening_a_current_catalog_keeps_its_data(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            version = load_demo(Catalog(root))
            reopened = Catalog(root)
            self.assertEqual(reopened.version(version["id"])["episodes"], version["episodes"])


if __name__ == "__main__":
    unittest.main()
