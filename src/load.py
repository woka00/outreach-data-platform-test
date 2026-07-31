#!/usr/bin/env python3
"""Validate and load paginated company exports into PostgreSQL.

The importer accepts either a ZIP archive or a directory with page_*.json
files. It validates pagination, reports data quality, deduplicates exact API
repeats, stages data through PostgreSQL COPY, and performs a source-scoped,
idempotent upsert.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sys
import unicodedata
import zipfile
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

PAGE_FILE_RE = re.compile(r"(?:^|/)page_(\d+)\.json$")
SPACE_RE = re.compile(r"\s+")
NON_WORD_RE = re.compile(r"[^\w]+", flags=re.UNICODE)
REQUIRED_FIELDS = {
    "id",
    "name",
    "category",
    "city",
    "address",
    "rating",
    "reviews_count",
    "site",
    "phone",
}


@dataclass(frozen=True)
class Company:
    source_id: str
    name: str
    category: str
    city: str
    address: str
    rating: Decimal | None
    reviews_count: int
    website: str | None
    phone: str | None
    business_key: str
    source_file: str
    source_page: int
    source_row: int
    raw_payload: dict[str, Any]

    @property
    def origin(self) -> str:
        return f"{self.source_file}:{self.source_row}"


@dataclass(frozen=True)
class DuplicateOccurrence:
    duplicate_type: str
    key: str
    kept_source_id: str
    duplicate_source_id: str
    kept_origin: str
    duplicate_origin: str


@dataclass(frozen=True)
class RejectedRecord:
    source_file: str
    source_row: int
    source_id: str | None
    reason_codes: tuple[str, ...]
    details: tuple[str, ...]
    raw_payload: dict[str, Any]


@dataclass(frozen=True)
class ImportBatch:
    companies: list[Company]
    files_count: int
    raw_rows: int
    source_id_duplicates: int
    declared_total: int
    duplicate_occurrences: list[DuplicateOccurrence]
    raw_missing_rating: int
    raw_missing_website: int
    raw_missing_phone: int

    @property
    def duplicate_rows(self) -> int:
        return self.source_id_duplicates

    @property
    def unique_missing_rating(self) -> int:
        return sum(company.rating is None for company in self.companies)

    @property
    def unique_missing_website(self) -> int:
        return sum(company.website is None for company in self.companies)

    @property
    def unique_missing_phone(self) -> int:
        return sum(company.phone is None for company in self.companies)


class BusinessKeyCollisionError(ValueError):
    """Raised when different API ids resolve to the same natural identity."""


def normalize_text(value: str) -> str:
    """Return a conservative normalization used only for collision detection."""
    value = unicodedata.normalize("NFKC", value).casefold().replace("ё", "е")
    value = NON_WORD_RE.sub(" ", value)
    return SPACE_RE.sub(" ", value).strip()


def make_business_key(name: str, city: str, address: str) -> str:
    normalized = "\x1f".join(
        (normalize_text(name), normalize_text(city), normalize_text(address))
    )
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _required_string(record: dict[str, Any], field: str, origin: str) -> str:
    value = record.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{origin}: field {field!r} must be a non-empty string")
    return value.strip()


def _optional_string(record: dict[str, Any], field: str, origin: str) -> str | None:
    value = record.get(field)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{origin}: field {field!r} must be a string or null")
    value = value.strip()
    return value or None


def parse_company(
    record: dict[str, Any], *, source_file: str, source_page: int, source_row: int
) -> Company:
    origin = f"{source_file}: item {source_row}"
    missing = REQUIRED_FIELDS - record.keys()
    if missing:
        raise ValueError(f"{origin}: missing fields: {', '.join(sorted(missing))}")

    source_id = _required_string(record, "id", origin)
    name = _required_string(record, "name", origin)
    category = _required_string(record, "category", origin)
    city = _required_string(record, "city", origin)
    address = _required_string(record, "address", origin)
    website = _optional_string(record, "site", origin)
    phone = _optional_string(record, "phone", origin)

    raw_rating = record.get("rating")
    if raw_rating is None:
        rating = None
    else:
        if isinstance(raw_rating, bool):
            raise ValueError(f"{origin}: rating must be numeric or null")
        try:
            rating = Decimal(str(raw_rating))
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(f"{origin}: invalid rating {raw_rating!r}") from exc
        if not Decimal("0") <= rating <= Decimal("5"):
            raise ValueError(f"{origin}: rating must be between 0 and 5")

    reviews_count = record.get("reviews_count")
    if isinstance(reviews_count, bool) or not isinstance(reviews_count, int):
        raise ValueError(f"{origin}: reviews_count must be an integer")
    if reviews_count < 0:
        raise ValueError(f"{origin}: reviews_count cannot be negative")

    return Company(
        source_id=source_id,
        name=name,
        category=category,
        city=city,
        address=address,
        rating=rating,
        reviews_count=reviews_count,
        website=website,
        phone=phone,
        business_key=make_business_key(name, city, address),
        source_file=source_file,
        source_page=source_page,
        source_row=source_row,
        raw_payload=record,
    )


def _iter_pages_from_directory(path: Path) -> Iterator[tuple[str, Any]]:
    page_files = sorted(path.glob("page_*.json"))
    if not page_files:
        raise ValueError(f"No page_*.json files found in {path}")
    for page_file in page_files:
        with page_file.open("r", encoding="utf-8") as handle:
            yield page_file.name, json.load(handle)


def _iter_pages_from_zip(path: Path) -> Iterator[tuple[str, Any]]:
    with zipfile.ZipFile(path) as archive:
        names = sorted(
            name for name in archive.namelist() if PAGE_FILE_RE.search(name)
        )
        if not names:
            raise ValueError(f"No page_*.json files found in {path}")
        for name in names:
            with archive.open(name) as handle:
                yield Path(name).name, json.load(handle)


def iter_pages(path: Path) -> Iterator[tuple[str, Any]]:
    if path.is_dir():
        yield from _iter_pages_from_directory(path)
    elif path.is_file() and zipfile.is_zipfile(path):
        yield from _iter_pages_from_zip(path)
    else:
        raise ValueError(f"Input must be a directory or ZIP archive: {path}")


def load_batch(path: Path) -> ImportBatch:
    pages: list[tuple[str, Any]] = list(iter_pages(path))
    parsed: list[Company] = []
    declared_totals: set[int] = set()
    page_numbers: list[int] = []

    for filename, payload in pages:
        if not isinstance(payload, dict):
            raise ValueError(f"{filename}: top-level JSON must be an object")
        for field in ("page", "per_page", "total", "items"):
            if field not in payload:
                raise ValueError(f"{filename}: missing top-level field {field!r}")

        page = payload["page"]
        per_page = payload["per_page"]
        total = payload["total"]
        items = payload["items"]
        pagination_values = (page, per_page, total)
        if not all(
            isinstance(value, int) and not isinstance(value, bool)
            for value in pagination_values
        ):
            raise ValueError(f"{filename}: page, per_page and total must be integers")
        if page <= 0 or per_page <= 0 or total < 0:
            raise ValueError(f"{filename}: invalid pagination values")
        if not isinstance(items, list):
            raise ValueError(f"{filename}: items must be an array")
        if len(items) > per_page:
            raise ValueError(f"{filename}: contains more items than per_page")

        match = PAGE_FILE_RE.search(filename)
        if match and int(match.group(1)) != page:
            raise ValueError(
                f"{filename}: filename page does not match payload page={page}"
            )

        declared_totals.add(total)
        page_numbers.append(page)
        for index, record in enumerate(items, start=1):
            if not isinstance(record, dict):
                raise ValueError(f"{filename}: item {index} must be an object")
            parsed.append(
                parse_company(
                    record,
                    source_file=filename,
                    source_page=page,
                    source_row=index,
                )
            )

    if len(declared_totals) != 1:
        raise ValueError(f"Pages disagree on total: {sorted(declared_totals)}")
    declared_total = next(iter(declared_totals))
    if len(parsed) != declared_total:
        raise ValueError(
            f"Read {len(parsed)} rows, but pagination metadata declares "
            f"{declared_total}"
        )
    expected_pages = list(range(1, len(pages) + 1))
    if sorted(page_numbers) != expected_pages:
        raise ValueError(
            f"Expected consecutive pages {expected_pages}, got {sorted(page_numbers)}"
        )

    by_source_id: dict[str, Company] = {}
    duplicate_occurrences: list[DuplicateOccurrence] = []
    for company in parsed:
        previous = by_source_id.get(company.source_id)
        if previous is None:
            by_source_id[company.source_id] = company
            continue
        if previous.raw_payload != company.raw_payload:
            raise ValueError(
                f"Conflicting rows for source id {company.source_id}: "
                f"{previous.origin} and {company.origin}"
            )
        duplicate_occurrences.append(
            DuplicateOccurrence(
                duplicate_type="exact_source_id_duplicate",
                key=company.source_id,
                kept_source_id=previous.source_id,
                duplicate_source_id=company.source_id,
                kept_origin=previous.origin,
                duplicate_origin=company.origin,
            )
        )

    by_business_key: dict[str, Company] = {}
    collisions: list[tuple[Company, Company]] = []
    for company in by_source_id.values():
        previous = by_business_key.get(company.business_key)
        if previous is None:
            by_business_key[company.business_key] = company
        elif previous.source_id != company.source_id:
            collisions.append((previous, company))

    if collisions:
        examples = "; ".join(
            f"{left.source_id} ({left.origin}) vs {right.source_id} ({right.origin})"
            for left, right in collisions[:5]
        )
        raise BusinessKeyCollisionError(
            f"Found {len(collisions)} natural-key collision(s). "
            "Different source ids share normalized name + city + address; "
            f"manual resolution is required. Examples: {examples}"
        )

    companies = sorted(by_source_id.values(), key=lambda item: item.source_id)
    return ImportBatch(
        companies=companies,
        files_count=len(pages),
        raw_rows=len(parsed),
        source_id_duplicates=len(duplicate_occurrences),
        declared_total=declared_total,
        duplicate_occurrences=duplicate_occurrences,
        raw_missing_rating=sum(company.rating is None for company in parsed),
        raw_missing_website=sum(company.website is None for company in parsed),
        raw_missing_phone=sum(company.phone is None for company in parsed),
    )


def quality_report(batch: ImportBatch) -> dict[str, Any]:
    return {
        "files": batch.files_count,
        "declared_rows": batch.declared_total,
        "raw_rows": batch.raw_rows,
        "unique_rows": len(batch.companies),
        "exact_source_id_duplicates": batch.source_id_duplicates,
        "natural_key_collisions": 0,
        "raw_missing": {
            "rating": batch.raw_missing_rating,
            "website": batch.raw_missing_website,
            "phone": batch.raw_missing_phone,
        },
        "deduplicated_missing": {
            "rating": batch.unique_missing_rating,
            "website": batch.unique_missing_website,
            "phone": batch.unique_missing_phone,
        },
        "distinct_categories": len({company.category for company in batch.companies}),
        "distinct_cities": len({company.city for company in batch.companies}),
    }


def write_reports(batch: ImportBatch, report_dir: Path) -> None:
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / "data_quality_report.json").write_text(
        json.dumps(quality_report(batch), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    with (report_dir / "duplicate_report.csv").open(
        "w", encoding="utf-8", newline=""
    ) as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "duplicate_type",
                "key",
                "kept_source_id",
                "duplicate_source_id",
                "kept_origin",
                "duplicate_origin",
            ],
        )
        writer.writeheader()
        for duplicate in batch.duplicate_occurrences:
            writer.writerow(
                {
                    "duplicate_type": duplicate.duplicate_type,
                    "key": duplicate.key,
                    "kept_source_id": duplicate.kept_source_id,
                    "duplicate_source_id": duplicate.duplicate_source_id,
                    "kept_origin": duplicate.kept_origin,
                    "duplicate_origin": duplicate.duplicate_origin,
                }
            )


def _copy_rows(companies: Sequence[Company]) -> Iterable[tuple[Any, ...]]:
    for company in companies:
        yield (
            company.source_id,
            company.name,
            company.category,
            company.city,
            company.address,
            company.rating,
            company.reviews_count,
            company.website,
            company.phone,
            company.business_key,
            company.source_file,
            company.source_page,
            company.source_row,
            json.dumps(company.raw_payload, ensure_ascii=False, separators=(",", ":")),
        )


def import_to_postgres(
    batch: ImportBatch,
    *,
    database_url: str,
    schema_path: Path,
    source_path: Path,
    source_name: str,
    sync: bool,
    rejections: Sequence[RejectedRecord] = (),
) -> dict[str, int]:
    try:
        import psycopg
    except ImportError as exc:  # pragma: no cover - environment-specific
        raise RuntimeError(
            "psycopg is not installed; run `pip install -r requirements.txt`"
        ) from exc

    source_name = source_name.strip()
    if not source_name:
        raise ValueError("source_name must be a non-empty string")

    schema_sql = schema_path.read_text(encoding="utf-8")
    with psycopg.connect(database_url, autocommit=True) as audit_connection:
        audit_connection.execute(schema_sql, prepare=False)
        run_row = audit_connection.execute(
            """
            INSERT INTO import_runs (
                source_name, source_path, sync_mode, files_count,
                declared_rows, raw_rows, deduplicated_rows,
                duplicate_rows, rejected_rows, status
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'running')
            RETURNING id
            """,
            (
                source_name,
                str(source_path),
                sync,
                batch.files_count,
                batch.declared_total,
                batch.raw_rows,
                len(batch.companies),
                batch.duplicate_rows,
                len(rejections),
            ),
        ).fetchone()
        if run_row is None:  # pragma: no cover - defensive guard
            raise RuntimeError("Could not create import audit row")
        run_id = int(run_row[0])

        try:
            if rejections:
                with audit_connection.cursor() as cursor:
                    cursor.executemany(
                        """
                        INSERT INTO import_rejections (
                            import_run_id, source_name, source_file, source_row,
                            source_id, reason_codes, details, raw_payload
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb)
                        """,
                        [
                            (
                                run_id,
                                source_name,
                                rejection.source_file,
                                rejection.source_row,
                                rejection.source_id,
                                list(rejection.reason_codes),
                                list(rejection.details),
                                json.dumps(
                                    rejection.raw_payload,
                                    ensure_ascii=False,
                                    separators=(",", ":"),
                                ),
                            )
                            for rejection in rejections
                        ],
                    )

            with psycopg.connect(database_url) as connection:
                with connection.transaction():
                    # Serialize imports for the same logical source while allowing
                    # unrelated sources to load concurrently.
                    connection.execute(
                        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                        (source_name,),
                    )
                    connection.execute(
                        """
                        CREATE TEMP TABLE staging_companies (
                            source_id TEXT NOT NULL,
                            name TEXT NOT NULL,
                            category TEXT NOT NULL,
                            city TEXT NOT NULL,
                            address TEXT NOT NULL,
                            rating NUMERIC(3,2),
                            reviews_count INTEGER NOT NULL,
                            website TEXT,
                            phone TEXT,
                            business_key CHAR(64) NOT NULL,
                            source_file TEXT NOT NULL,
                            source_page SMALLINT NOT NULL,
                            source_row SMALLINT NOT NULL,
                            raw_payload_text TEXT NOT NULL
                        ) ON COMMIT DROP
                        """
                    )

                    copy_sql = """
                        COPY staging_companies (
                            source_id, name, category, city, address, rating,
                            reviews_count, website, phone, business_key,
                            source_file, source_page, source_row, raw_payload_text
                        ) FROM STDIN
                    """
                    with connection.cursor() as cursor:
                        with cursor.copy(copy_sql) as copy:
                            for row in _copy_rows(batch.companies):
                                copy.write_row(row)

                    merge_result = connection.execute(
                        """
                        INSERT INTO companies (
                            source_name, source_id, name, category, city,
                            address, rating, reviews_count, website, phone,
                            business_key, source_file, source_page, source_row,
                            raw_payload, last_import_run_id
                        )
                        SELECT
                            %s, source_id, name, category, city, address,
                            rating, reviews_count, website, phone, business_key,
                            source_file, source_page, source_row,
                            raw_payload_text::jsonb, %s
                        FROM staging_companies
                        ON CONFLICT (source_name, source_id) DO UPDATE SET
                            name = EXCLUDED.name,
                            category = EXCLUDED.category,
                            city = EXCLUDED.city,
                            address = EXCLUDED.address,
                            rating = EXCLUDED.rating,
                            reviews_count = EXCLUDED.reviews_count,
                            website = EXCLUDED.website,
                            phone = EXCLUDED.phone,
                            business_key = EXCLUDED.business_key,
                            source_file = EXCLUDED.source_file,
                            source_page = EXCLUDED.source_page,
                            source_row = EXCLUDED.source_row,
                            raw_payload = EXCLUDED.raw_payload,
                            last_import_run_id = EXCLUDED.last_import_run_id,
                            updated_at = now()
                        WHERE (
                            companies.name,
                            companies.category,
                            companies.city,
                            companies.address,
                            companies.rating,
                            companies.reviews_count,
                            companies.website,
                            companies.phone,
                            companies.business_key,
                            companies.source_file,
                            companies.source_page,
                            companies.source_row,
                            companies.raw_payload
                        ) IS DISTINCT FROM (
                            EXCLUDED.name,
                            EXCLUDED.category,
                            EXCLUDED.city,
                            EXCLUDED.address,
                            EXCLUDED.rating,
                            EXCLUDED.reviews_count,
                            EXCLUDED.website,
                            EXCLUDED.phone,
                            EXCLUDED.business_key,
                            EXCLUDED.source_file,
                            EXCLUDED.source_page,
                            EXCLUDED.source_row,
                            EXCLUDED.raw_payload
                        )
                        """,
                        (source_name, run_id),
                    )

                    deleted_stale = 0
                    if sync:
                        deleted_stale = connection.execute(
                            """
                            DELETE FROM companies AS company
                            WHERE company.source_name = %s
                              AND NOT EXISTS (
                                  SELECT 1
                                  FROM staging_companies AS incoming
                                  WHERE incoming.source_id = company.source_id
                              )
                            """,
                            (source_name,),
                        ).rowcount

                    source_rows_row = connection.execute(
                        "SELECT count(*) FROM companies WHERE source_name = %s",
                        (source_name,),
                    ).fetchone()
                    total_rows_row = connection.execute(
                        "SELECT count(*) FROM companies"
                    ).fetchone()
                    if source_rows_row is None or total_rows_row is None:
                        raise RuntimeError("Could not count imported rows")
                    source_rows = int(source_rows_row[0])
                    total_rows = int(total_rows_row[0])

            audit_connection.execute(
                """
                UPDATE import_runs
                SET status = 'succeeded', finished_at = now(),
                    affected_rows = %s, deleted_stale_rows = %s
                WHERE id = %s
                """,
                (merge_result.rowcount, deleted_stale, run_id),
            )
        except Exception as exc:
            # This runs outside the rolled-back data transaction, so failed
            # imports remain observable instead of disappearing with rollback.
            try:
                audit_connection.execute(
                    """
                    UPDATE import_runs
                    SET status = 'failed', finished_at = now(), error_message = %s
                    WHERE id = %s
                    """,
                    (str(exc)[:4000], run_id),
                )
            except Exception as audit_exc:
                print(
                    f"Could not persist failed import status: {audit_exc}",
                    file=sys.stderr,
                )
            raise

    return {
        "run_id": run_id,
        "affected_rows": merge_result.rowcount,
        "deleted_stale_rows": deleted_stale,
        "source_rows": source_rows,
        "table_rows": total_rows,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input",
        type=Path,
        default=Path("data/data_pack.zip"),
        help="Directory with page_*.json or ZIP archive (default: data/data_pack.zip)",
    )
    parser.add_argument(
        "--schema",
        type=Path,
        default=Path("schema.sql"),
        help="Path to schema.sql (default: schema.sql)",
    )
    parser.add_argument(
        "--database-url",
        default=os.getenv("DATABASE_URL"),
        help="PostgreSQL connection string; defaults to DATABASE_URL",
    )
    parser.add_argument(
        "--source-name",
        default=os.getenv("SOURCE_NAME", "internal-api"),
        help="Logical source used to scope uniqueness and --sync",
    )
    parser.add_argument(
        "--sync",
        action="store_true",
        help="Delete rows absent from this source's current full snapshot",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate and deduplicate input without connecting to PostgreSQL",
    )
    parser.add_argument(
        "--report-dir",
        type=Path,
        help="Write data_quality_report.json and duplicate_report.csv",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        batch = load_batch(args.input)
        if args.report_dir:
            write_reports(batch, args.report_dir)
        summary: dict[str, Any] = {
            "input": str(args.input),
            "source_name": args.source_name,
            **quality_report(batch),
            "rows_after_deduplication": len(batch.companies),
        }
        if not args.dry_run:
            if not args.database_url:
                raise ValueError("DATABASE_URL or --database-url is required")
            summary.update(
                import_to_postgres(
                    batch,
                    database_url=args.database_url,
                    schema_path=args.schema,
                    source_path=args.input,
                    source_name=args.source_name,
                    sync=args.sync,
                )
            )
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(f"Import failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
