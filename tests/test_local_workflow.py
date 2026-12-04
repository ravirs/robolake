import tempfile
import unittest
from pathlib import Path

from robolake.catalog import Catalog, CatalogError
from robolake.demo import load_demo, repair_demo
from robolake.server import parse_range


class LocalWorkflowTests(unittest.TestCase):
    def test_repair_publishes_a_new_snapshot_with_original_lineage(self):
        with tempfile.TemporaryDirectory() as directory:
            catalog = Catalog(Path(directory))
            before = load_demo(catalog)
            after = repair_demo(catalog)
            self.assertNotEqual(before["id"], after["id"])
            self.assertEqual(len(after["episodes"]), 4)
            self.assertEqual(after["quarantined"], [])
            original_entry = before["quarantined"][0]
            prior_ids = {member["id"] for member in before["episodes"]}
            corrected_id = next(member["id"] for member in after["episodes"] if member["id"] not in prior_ids)
            original = catalog.recording(original_entry["id"])
            corrected = catalog.recording(corrected_id)
            self.assertEqual(corrected["correction"]["parent_id"], original_entry["id"])
            self.assertEqual(corrected["correction"]["parent_manifest_sha256"], original_entry["manifest_sha256"])
            self.assertEqual(corrected["camera"]["asset"], original["camera"]["asset"])
            self.assertEqual(corrected["trajectory"], original["trajectory"])
            self.assertEqual(corrected["validation"]["max_skew_us"], 0)
            self.assertEqual(catalog.version(before["id"])["quarantined"], [original_entry])
            self.assertEqual(repair_demo(catalog), after)
            self.assertGreater(catalog.verify(after["id"]), 4)

    def test_replay_preserves_the_version_and_quarantine(self):
        with tempfile.TemporaryDirectory() as directory:
            catalog = Catalog(Path(directory))
            first = load_demo(catalog)
            self.assertEqual(len(first["episodes"]), 3)
            self.assertEqual(len(first["quarantined"]), 1)
            bad = catalog.recording(first["quarantined"][0]["id"])
            self.assertEqual(bad["validation"]["max_skew_us"], 40_000)
            self.assertEqual([rule["code"] for rule in bad["validation"]["issues"]], ["clock_skew"])
            self.assertNotIn(bad["id"], {entry["id"] for entry in first["episodes"]})
            self.assertEqual(load_demo(catalog), first)
            self.assertEqual(len(catalog.index()[0]["versions"]), 1)
            self.assertGreater(catalog.verify(first["id"]), 4)

    def test_version_verification_detects_changed_media(self):
        with tempfile.TemporaryDirectory() as directory:
            catalog = Catalog(Path(directory))
            version = load_demo(catalog)
            episode = catalog.recording(version["episodes"][0]["id"])
            media = catalog.object_path(episode["camera"]["asset"]["sha256"])
            with media.open("r+b") as content:
                content.write(b"invalid video")
            with self.assertRaisesRegex(CatalogError, "Checksum mismatch"):
                catalog.verify(version["id"])

    def test_video_ranges_are_half_open_and_bounded(self):
        self.assertEqual(parse_range("bytes=5-8", 10), (5, 9))
        self.assertEqual(parse_range("bytes=5-", 10), (5, 10))
        self.assertEqual(parse_range("bytes=-3", 10), (7, 10))
        self.assertEqual(parse_range("bytes=5-100", 10), (5, 10))
        with self.assertRaises(ValueError):
            parse_range("bytes=10-", 10)


if __name__ == "__main__":
    unittest.main()
