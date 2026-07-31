from __future__ import annotations

import os
import unittest
from pathlib import Path

from src.load import import_to_postgres, load_batch
from src.load_review import analyze_review

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "data" / "data_pack.zip"
SCHEMA = ROOT / "schema.sql"
DATABASE_URL = os.getenv("TEST_DATABASE_URL") or os.getenv("DATABASE_URL")


@unittest.skipUnless(DATABASE_URL, "TEST_DATABASE_URL or DATABASE_URL is required")
class ReviewPostgresIntegrationTests(unittest.TestCase):
    database_url: str

    @classmethod
    def setUpClass(cls) -> None:
        assert DATABASE_URL is not None
        cls.database_url = DATABASE_URL

    def setUp(self) -> None:
        import psycopg

        with psycopg.connect(self.database_url, autocommit=True) as connection:
            connection.execute("DROP TABLE IF EXISTS import_rejections CASCADE")
            connection.execute("DROP TABLE IF EXISTS companies CASCADE")
            connection.execute("DROP TABLE IF EXISTS import_runs CASCADE")

    def tearDown(self) -> None:
        self.setUp()

    def scalar(self, query: str, params: tuple[object, ...] = ()) -> object:
        import psycopg

        with psycopg.connect(self.database_url) as connection:
            row = connection.execute(query, params).fetchone()
            self.assertIsNotNone(row)
            assert row is not None
            return row[0]

    def test_review_loads_valid_rows_and_persists_quarantine(self) -> None:
        baseline = load_batch(ARCHIVE)
        first = import_to_postgres(
            baseline,
            database_url=self.database_url,
            schema_path=SCHEMA,
            source_path=ARCHIVE,
            source_name="internal-api",
            sync=True,
        )
        self.assertEqual(first["source_rows"], 994)

        analysis = analyze_review(ARCHIVE, baseline_path=ARCHIVE)
        review = import_to_postgres(
            analysis.import_batch,
            database_url=self.database_url,
            schema_path=SCHEMA,
            source_path=ARCHIVE,
            source_name="internal-api",
            sync=False,
            rejections=analysis.rejections,
        )

        self.assertEqual(review["affected_rows"], 171)
        self.assertEqual(review["deleted_stale_rows"], 0)
        self.assertEqual(review["source_rows"], 1165)
        self.assertEqual(self.scalar("SELECT count(*) FROM import_rejections"), 30)
        self.assertEqual(
            self.scalar(
                "SELECT rejected_rows FROM import_runs ORDER BY id DESC LIMIT 1"
            ),
            30,
        )
        self.assertEqual(
            self.scalar(
                "SELECT source_file FROM companies WHERE source_id = 'c_000263'"
            ),
            "page_006.json",
        )
        self.assertEqual(
            self.scalar(
                "SELECT count(*) FROM companies WHERE source_id LIKE %s",
                ("c_900%",),
            ),
            0,
        )

        repeated = import_to_postgres(
            analysis.import_batch,
            database_url=self.database_url,
            schema_path=SCHEMA,
            source_path=ARCHIVE,
            source_name="internal-api",
            sync=False,
            rejections=analysis.rejections,
        )
        self.assertEqual(repeated["affected_rows"], 0)
        self.assertEqual(repeated["source_rows"], 1165)


if __name__ == "__main__":
    unittest.main()
