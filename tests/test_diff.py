import contextlib
import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from dataclasses import replace
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from robolake import episode as rules
from robolake.catalog import Catalog, CatalogError
from robolake.cli import main
from robolake.demo import load_demo, repair_demo, sample_episode
from robolake.diff import compare
from robolake.episode import Correction
from robolake.pages import build_pages
from robolake.server import Viewer


class DiffTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.catalog = Catalog(self.root)
        self.before = load_demo(self.catalog)

    def test_repair_is_a_correction_that_validates_episode_3(self):
        after = repair_demo(self.catalog)
        diff = compare(self.catalog, self.before["id"], after["id"])
        self.assertEqual(diff["headline"], "1 corrected · 1 newly validated · 3 unchanged")
        [change] = diff["changes"]
        self.assertEqual(change["episode"], 3)
        self.assertEqual(change["kinds"], ["corrected", "validated"])
        self.assertEqual(change["description"], "Corrected recording; quarantined (clock_skew) → validated")
        self.assertEqual(change["before"]["id"], self.before["quarantined"][0]["id"])
        self.assertEqual(change["after"]["split"], "train")
        self.assertEqual((diff["from"]["validated"], diff["to"]["validated"]), (3, 4))

    def test_comparing_backwards_reports_a_revert(self):
        after = repair_demo(self.catalog)
        diff = compare(self.catalog, after["id"], self.before["id"])
        self.assertEqual(diff["headline"], "1 reverted · 1 newly quarantined · 3 unchanged")
        self.assertEqual(diff["changes"][0]["description"], "Earlier recording; validated → quarantined (clock_skew)")

    def test_a_version_compared_with_itself_has_no_changes(self):
        diff = compare(self.catalog, self.before["id"], self.before["id"])
        self.assertEqual(diff["changes"], [])
        self.assertEqual(diff["headline"], "4 unchanged")

    def test_new_rules_change_status_without_a_new_recording(self):
        with mock.patch.object(rules, "RULES_VERSION", rules.RULES_VERSION + 1), \
                mock.patch.object(rules, "ALIGNMENT_TOLERANCE_US", 50_000):
            relaxed = self.catalog.publish("demo")
        diff = compare(self.catalog, self.before["id"], relaxed["id"])
        [change] = diff["changes"]
        self.assertEqual(change["kinds"], ["validated"])
        self.assertEqual(change["before"]["id"], change["after"]["id"])
        self.assertEqual(diff["to"]["rules_version"], diff["from"]["rules_version"] + 1)

    def test_added_and_removed_episodes(self):
        self.catalog.ingest(replace(sample_episode(self.catalog, 0), number=4))
        larger = self.catalog.publish("demo")
        added = compare(self.catalog, self.before["id"], larger["id"])
        self.assertEqual(added["headline"], "1 added · 4 unchanged")
        self.assertEqual(added["changes"][0]["description"], "Added as validated")
        removed = compare(self.catalog, larger["id"], self.before["id"])
        self.assertEqual(removed["headline"], "1 removed · 4 unchanged")
        self.assertEqual(removed["changes"][0]["description"], "Removed (was validated)")

    def test_a_correction_with_a_different_fault_changes_the_reasons(self):
        faulty = sample_episode(self.catalog, 3)
        camera = replace(faulty.camera, clock_offset_us=0,
                         frame_pts_us=faulty.camera.frame_pts_us[:60] + faulty.camera.frame_pts_us[61:])
        self.catalog.ingest(replace(faulty, revision="2", camera=camera, correction=Correction(
            self.before["quarantined"][0]["id"], "Fixed the clock but lost a frame.",
        )))
        diff = compare(self.catalog, self.before["id"], self.catalog.publish("demo")["id"])
        [change] = diff["changes"]
        self.assertEqual(change["kinds"], ["corrected", "reasons_changed"])
        self.assertEqual(change["description"],
                         "Corrected recording; quarantine reasons clock_skew → frame_count, frame_gap")

    def test_versions_of_different_datasets_are_not_compared(self):
        other = self.catalog.ingest(replace(
            sample_episode(self.catalog, 0), dataset="other", source_uri="robolake:other-source",
        ))
        self.assertEqual(other["validation"]["status"], "validated")
        version = self.catalog.publish("other")
        with self.assertRaisesRegex(CatalogError, "same dataset"):
            compare(self.catalog, self.before["id"], version["id"])

    def test_cli_prints_text_and_json(self):
        after = repair_demo(self.catalog)
        arguments = ["--root", str(self.root), "diff", self.before["id"], after["id"]]
        text = io.StringIO()
        with contextlib.redirect_stdout(text):
            self.assertEqual(main(arguments), 0)
        lines = text.getvalue().splitlines()
        self.assertEqual(lines[0], f"Dataset demo: {self.before['id'][:12]} → {after['id'][:12]}")
        self.assertEqual(lines[2], "1 corrected · 1 newly validated · 3 unchanged")
        self.assertEqual(lines[3], "  Episode 0003  Corrected recording; quarantined (clock_skew) → validated")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(main(arguments + ["--json"]), 0)
        self.assertEqual(json.loads(output.getvalue())["counts"]["corrected"], 1)

    def test_local_server_serves_comparisons(self):
        after = repair_demo(self.catalog)
        server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Viewer, catalog=self.catalog))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}/api/diff/"
        with mock.patch.object(Viewer, "log_message"):
            with urllib.request.urlopen(base + f"{self.before['id']}/{after['id']}") as response:
                self.assertEqual(json.load(response)["headline"], "1 corrected · 1 newly validated · 3 unchanged")
            with self.assertRaises(urllib.error.HTTPError) as missing:
                urllib.request.urlopen(base + f"{self.before['id']}/{'0' * 64}")
            self.assertEqual(missing.exception.code, 404)
            missing.exception.close()


class PagesDiffTests(unittest.TestCase):
    def test_pages_export_includes_comparisons_both_ways(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            build_pages(output)
            case = json.loads((output / "data" / "case.json").read_text())
            old, new = case["before"]["version"], case["after"]["version"]
            forward = json.loads((output / "data" / "diffs" / f"{old}-{new}.json").read_text())
            backward = json.loads((output / "data" / "diffs" / f"{new}-{old}.json").read_text())
            self.assertEqual(forward["headline"], "1 corrected · 1 newly validated · 3 unchanged")
            self.assertEqual(backward["headline"], "1 reverted · 1 newly quarantined · 3 unchanged")


if __name__ == "__main__":
    unittest.main()
