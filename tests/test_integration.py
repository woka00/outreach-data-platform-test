from __future__ import annotations

import os
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

from src.load import ImportBatch, import_to_postgres, load_batch

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "data" / "data_pack.zip"
SCHEMA = ROOT / "schema.sql"
DATABASE_URL = os.getenv("TEST_DATABASE_URL") or os.getenv("DATABASE_URL")


@unittest.skipUnless(DATABASE_URL, "TEST_DATABASE_URL or DATABASE_URL is required")
class PostgresIntegrationTests(unittest.TestCase):
    """Exercise the real COPY/upsert/audit/sync path against PostgreSQL."""

    database_url: str
    batch: ImportBatch

    @classmethod
    def setUpClass(cls) -> None:
        assert DATABASE_URL is not None
        cls.database_url = DATABASE_URL
        cls.batch = load_batch(ARCHIVE)

    def _reset_database(self) -> None:
        import psycopg

        with psycopg.connect(self.database_url, autocommit=True) as connection:
            connection.execute("DROP TABLE IF EXISTS import_rejections CASCADE")
            connection.execute("DROP TABLE IF EXISTS companies CASCADE")
            connection.execute("DROP TABLE IF EXISTS import_runs CASCADE")

    def setUp(self) -> None:
        self._reset_database()

    def tearDown(self) -> None:
        self._reset_database()

    def import_batch(
        self,
        batch: ImportBatch | None = None,
        *,
        source_name: str = "internal-api",
        sync: bool = True,
    ) -> dict[str, int]:
        return import_to_postgres(
            batch or self.batch,
            database_url=self.database_url,
            schema_path=SCHEMA,
            source_path=ARCHIVE,
            source_name=source_name,
            sync=sync,
        )

    def scalar(self, query: str, params: tuple[object, ...] = ()) -> object:
        import psycopg

        with psycopg.connect(self.database_url) as connection:
            row = connection.execute(query, params).fetchone()
            self.assertIsNotNone(row)
            assert row is not None
            return row[0]

    def test_initial_and_repeated_import_and_required_queries(self) -> None:
        import psycopg

        first = self.import_batch()
        self.assertEqual(first["affected_rows"], 994)
        self.assertEqual(first["source_rows"], 994)

        second = self.import_batch()
        self.assertEqual(second["affected_rows"], 0)
        self.assertEqual(second["deleted_stale_rows"], 0)
        self.assertEqual(self.scalar("SELECT count(*) FROM companies"), 994)

        with psycopg.connect(self.database_url) as connection:
            top_categories = connection.execute(
                """
                SELECT category, count(*)
                FROM companies
                GROUP BY category
                ORDER BY count(*) DESC, category
                LIMIT 5
                """
            ).fetchall()
            self.assertEqual(
                top_categories,
                [
                    ("IT-интегратор", 94),
                    ("Оптовая торговля", 79),
                    ("Рекламное агентство", 76),
                    ("Строительная компания", 71),
                    ("Юридические услуги", 63),
                ],
            )

            city_rating_rows = connection.execute(
                """
                SELECT city, round(avg(rating), 2), count(*)
                FROM companies
                WHERE reviews_count >= 10 AND rating IS NOT NULL
                GROUP BY city
                ORDER BY round(avg(rating), 2) DESC, city
                """
            ).fetchall()
            self.assertGreater(len(city_rating_rows), 0)
            self.assertEqual(city_rating_rows[0][0], "Сочи")
            self.assertEqual(city_rating_rows[0][1], Decimal("4.46"))

            website_share_rows = connection.execute(
                """
                SELECT category,
                       round(
                           100.0 * count(*) FILTER (WHERE website IS NOT NULL)
                           / nullif(count(*), 0),
                           2
                       )
                FROM companies
                GROUP BY category
                ORDER BY category
                """
            ).fetchall()
            self.assertEqual(len(website_share_rows), 22)

    def test_changed_record_updates_once(self) -> None:
        self.import_batch()
        company = self.batch.companies[0]
        changed_payload = dict(company.raw_payload)
        changed_payload["phone"] = "+7 (999) 000-00-01"
        changed_company = replace(
            company,
            phone=changed_payload["phone"],
            raw_payload=changed_payload,
        )
        changed_batch = replace(
            self.batch,
            companies=[changed_company, *self.batch.companies[1:]],
        )

        result = self.import_batch(changed_batch)
        self.assertEqual(result["affected_rows"], 1)
        self.assertEqual(
            self.scalar(
                "SELECT phone FROM companies WHERE source_name = %s AND source_id = %s",
                ("internal-api", company.source_id),
            ),
            changed_payload["phone"],
        )

    def test_sync_is_scoped_to_one_source(self) -> None:
        self.import_batch(source_name="internal-api")
        self.import_batch(source_name="secondary-api")

        shortened = replace(self.batch, companies=self.batch.companies[:-1])
        result = self.import_batch(shortened, source_name="internal-api", sync=True)

        self.assertEqual(result["deleted_stale_rows"], 1)
        self.assertEqual(
            self.scalar(
                "SELECT count(*) FROM companies WHERE source_name = %s",
                ("internal-api",),
            ),
            993,
        )
        self.assertEqual(
            self.scalar(
                "SELECT count(*) FROM companies WHERE source_name = %s",
                ("secondary-api",),
            ),
            994,
        )

    def test_failed_import_rolls_back_data_but_keeps_audit_row(self) -> None:
        import psycopg

        company = self.batch.companies[0]
        invalid_payload = dict(company.raw_payload)
        invalid_payload["rating"] = 6
        invalid_company = replace(
            company,
            rating=Decimal("6"),
            raw_payload=invalid_payload,
        )
        invalid_batch = replace(
            self.batch,
            companies=[invalid_company, *self.batch.companies[1:]],
        )

        with self.assertRaises(psycopg.errors.CheckViolation):
            self.import_batch(invalid_batch)

        self.assertEqual(self.scalar("SELECT count(*) FROM companies"), 0)
        self.assertEqual(
            self.scalar(
                """
                SELECT status
                FROM import_runs
                WHERE source_name = %s
                ORDER BY id DESC
                LIMIT 1
                """,
                ("internal-api",),
            ),
            "failed",
        )
        error_message = self.scalar(
            """
            SELECT error_message
            FROM import_runs
            WHERE source_name = %s
            ORDER BY id DESC
            LIMIT 1
            """,
            ("internal-api",),
        )
        self.assertIsInstance(error_message, str)
        self.assertTrue(error_message)


if __name__ == "__main__":
    unittest.main()
