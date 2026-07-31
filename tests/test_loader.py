from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from src.load import (
    BusinessKeyCollisionError,
    load_batch,
    make_business_key,
    quality_report,
    write_reports,
)


class ImporterTests(unittest.TestCase):
    def test_supplied_archive_counts_and_deduplicates(self) -> None:
        archive = Path(__file__).parents[1] / "data" / "data_pack.zip"
        batch = load_batch(archive)
        self.assertEqual(batch.files_count, 20)
        self.assertEqual(batch.raw_rows, 1000)
        self.assertEqual(batch.source_id_duplicates, 6)
        self.assertEqual(len(batch.companies), 994)
        self.assertEqual(batch.raw_missing_rating, 79)
        self.assertEqual(batch.raw_missing_website, 239)
        self.assertEqual(batch.raw_missing_phone, 110)

    def test_business_key_normalizes_quotes_case_and_spacing(self) -> None:
        left = make_business_key("ООО «Тест»", "Москва", "ул. Ленина, д. 1")
        right = make_business_key("ооо тест", "  МОСКВА ", "ул Ленина д 1")
        self.assertEqual(left, right)

    def test_conflicting_duplicate_source_id_is_rejected(self) -> None:
        first = self._record(source_id="c_1")
        second = {**first, "name": "Другая компания"}
        with self.assertRaisesRegex(ValueError, "Conflicting rows"):
            self._load_records([first, second])

    def test_different_ids_with_same_natural_key_are_rejected(self) -> None:
        first = self._record(source_id="c_1")
        second = {**first, "id": "c_2"}
        with self.assertRaises(BusinessKeyCollisionError):
            self._load_records([first, second])

    def test_reports_are_written_with_duplicate_origins(self) -> None:
        record = self._record(source_id="c_1")
        batch = self._load_records([record, record])
        with tempfile.TemporaryDirectory() as temp_dir:
            report_dir = Path(temp_dir)
            write_reports(batch, report_dir)
            report = json.loads(
                (report_dir / "data_quality_report.json").read_text(encoding="utf-8")
            )
            duplicate_csv = (report_dir / "duplicate_report.csv").read_text(
                encoding="utf-8"
            )
        self.assertEqual(report["unique_rows"], 1)
        self.assertEqual(report["exact_source_id_duplicates"], 1)
        self.assertIn("page_001.json:1", duplicate_csv)
        self.assertIn("page_001.json:2", duplicate_csv)
        self.assertEqual(quality_report(batch)["natural_key_collisions"], 0)

    @staticmethod
    def _record(*, source_id: str) -> dict[str, object]:
        return {
            "id": source_id,
            "name": "Компания",
            "category": "IT",
            "city": "Москва",
            "address": "Адрес 1",
            "rating": 4.5,
            "reviews_count": 10,
            "site": None,
            "phone": None,
        }

    @staticmethod
    def _load_records(records: list[dict[str, object]]):
        payload = {
            "page": 1,
            "per_page": len(records),
            "total": len(records),
            "items": records,
        }
        temp_dir = tempfile.TemporaryDirectory()
        path = Path(temp_dir.name) / "page_001.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        try:
            return load_batch(Path(temp_dir.name))
        finally:
            temp_dir.cleanup()


if __name__ == "__main__":
    unittest.main()
