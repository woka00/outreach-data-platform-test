from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from src.load_review import analyze_review, report_payload, write_review_reports

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "data" / "data_pack.zip"


class ReviewLoaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.analysis = analyze_review(ARCHIVE, baseline_path=ARCHIVE)

    def test_supplied_review_file_is_partitioned_without_guessing(self) -> None:
        report = report_payload(self.analysis)
        self.assertEqual(report["raw_rows"], 207)
        self.assertEqual(report["valid_rows"], 177)
        self.assertEqual(report["rejected_rows"], 30)
        self.assertEqual(report["new_valid_rows"], 171)
        self.assertEqual(report["unchanged_baseline_repeats"], 6)
        self.assertEqual(report["changed_existing_rows"], 0)
        self.assertEqual(report["expected_source_rows_after_baseline_and_review"], 1165)

    def test_known_corruptions_are_quarantined_with_line_numbers(self) -> None:
        by_line = {
            item.source_row: set(item.reason_codes)
            for item in self.analysis.rejections
        }
        self.assertIn("invalid_rating", by_line[9])
        self.assertIn("source_id_outlier", by_line[25])
        self.assertIn("missing_address", by_line[37])
        self.assertIn("mojibake", by_line[113])
        self.assertIn("invalid_site", by_line[130])
        self.assertIn("rating_out_of_range", by_line[197])
        self.assertIn("blank_row", by_line[207])

    def test_exact_duplicates_are_rejected_after_first_occurrence(self) -> None:
        duplicates = {
            rejection.source_row: rejection.source_id
            for rejection in self.analysis.rejections
            if "duplicate_source_id" in rejection.reason_codes
        }
        self.assertEqual(
            duplicates,
            {204: "c_001049", 205: "c_001050", 206: "c_001075"},
        )
        self.assertEqual(self.analysis.import_batch.source_id_duplicates, 3)

    def test_baseline_repeats_preserve_original_provenance(self) -> None:
        repeated_ids = {warning.source_id for warning in self.analysis.warnings}
        self.assertEqual(len(repeated_ids), 6)
        repeated = [
            company
            for company in self.analysis.import_batch.companies
            if company.source_id in repeated_ids
        ]
        self.assertEqual(len(repeated), 6)
        self.assertTrue(
            all(company.source_file.startswith("page_") for company in repeated)
        )

    def test_reports_include_every_rejected_row(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            report_dir = Path(temp_dir)
            write_review_reports(self.analysis, report_dir)
            report = json.loads(
                (report_dir / "review_report.json").read_text(encoding="utf-8")
            )
            with (report_dir / "review_rejections.csv").open(
                encoding="utf-8", newline=""
            ) as handle:
                rejected_rows = list(csv.DictReader(handle))
        self.assertEqual(report["rejected_rows"], 30)
        self.assertEqual(len(rejected_rows), 30)
        self.assertEqual(rejected_rows[0]["source_row"], "9")


if __name__ == "__main__":
    unittest.main()
