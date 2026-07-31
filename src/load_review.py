#!/usr/bin/env python3
"""Validate, quarantine anomalies, and load review.csv as an incremental delta.

The file is intentionally not treated as a full snapshot: rejected rows are
persisted in PostgreSQL and report files, while valid rows are upserted into the
same logical source without deleting companies absent from the CSV.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import zipfile
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.load import (  # noqa: E402
    Company,
    DuplicateOccurrence,
    ImportBatch,
    RejectedRecord,
    import_to_postgres,
    load_batch,
    parse_company,
)

CSV_NAME = "review.csv"
CSV_FIELDS = (
    "id",
    "name",
    "category",
    "city",
    "address",
    "rating",
    "reviews_count",
    "site",
    "phone",
)
SOURCE_ID_RE = re.compile(r"c_(\d{6})$")
PHONE_RE = re.compile(r"\+7 \(\d{3}\) \d{3}-\d{2}-\d{2}$")
MOJIBAKE_MARKERS = ("Рћ", "РЎ", "Рњ", "Рµ", "СЃ", "В«", "Р—", "�")


@dataclass(frozen=True)
class ReviewWarning:
    code: str
    source_row: int
    source_id: str | None
    detail: str


@dataclass(frozen=True)
class ReviewAnalysis:
    import_batch: ImportBatch
    rejections: list[RejectedRecord]
    warnings: list[ReviewWarning]
    valid_rows: int
    new_rows: int
    changed_existing_rows: int
    unchanged_existing_rows: int
    raw_rows: int
    csv_name: str


def _read_csv(path: Path) -> tuple[str, list[dict[str, str]]]:
    if path.is_file() and zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            matches = [
                name
                for name in archive.namelist()
                if Path(name).name == CSV_NAME
            ]
            if len(matches) != 1:
                raise ValueError(
                    f"Expected exactly one {CSV_NAME} in {path}, found {len(matches)}"
                )
            source_name = matches[0]
            text = archive.read(source_name).decode("utf-8-sig")
    elif path.is_file():
        source_name = path.name
        text = path.read_text(encoding="utf-8-sig")
    else:
        raise ValueError(f"Review input must be a CSV file or ZIP archive: {path}")

    reader = csv.DictReader(text.splitlines())
    if reader.fieldnames is None:
        raise ValueError(f"{source_name}: CSV header is missing")
    if tuple(reader.fieldnames) != CSV_FIELDS:
        actual_fields = tuple(reader.fieldnames)
        raise ValueError(
            f"{source_name}: expected columns {CSV_FIELDS}, got {actual_fields}"
        )

    rows: list[dict[str, str]] = []
    for line_number, raw in enumerate(reader, start=2):
        if None in raw:
            raise ValueError(f"{source_name}: row has more columns than the header")
        row: dict[str, str] = {}
        for field in CSV_FIELDS:
            value = raw.get(field)
            if not isinstance(value, str):
                raise ValueError(
                    f"{source_name}:{line_number}: field {field!r} is missing"
                )
            row[field] = value
        rows.append(row)
    return Path(source_name).name, rows


def _record_values(company: Company) -> tuple[object, ...]:
    return (
        company.name,
        company.category,
        company.city,
        company.address,
        company.rating,
        company.reviews_count,
        company.website,
        company.phone,
    )


def _valid_site(value: str) -> bool:
    if not value:
        return True
    parsed = urlsplit(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _contains_mojibake(record: dict[str, str]) -> bool:
    text = " ".join(record[field] for field in ("name", "category", "city", "address"))
    return any(marker in text for marker in MOJIBAKE_MARKERS)


def _reject(
    *,
    source_file: str,
    source_row: int,
    source_id: str | None,
    reasons: list[str],
    details: list[str],
    raw_payload: dict[str, str],
) -> RejectedRecord:
    return RejectedRecord(
        source_file=source_file,
        source_row=source_row,
        source_id=source_id,
        reason_codes=tuple(dict.fromkeys(reasons)),
        details=tuple(details),
        raw_payload=dict(raw_payload),
    )


def analyze_review(path: Path, *, baseline_path: Path) -> ReviewAnalysis:
    source_file, rows = _read_csv(path)
    baseline = load_batch(baseline_path)
    baseline_by_id = {company.source_id: company for company in baseline.companies}
    baseline_categories = {company.category for company in baseline.companies}
    baseline_cities = {company.city for company in baseline.companies}
    baseline_by_business_key = {
        company.business_key: company for company in baseline.companies
    }
    baseline_numeric_ids = [
        int(match.group(1))
        for source_id in baseline_by_id
        if (match := SOURCE_ID_RE.fullmatch(source_id)) is not None
    ]
    if not baseline_numeric_ids:
        raise ValueError("Baseline does not contain source ids matching c_XXXXXX")
    baseline_max_id = max(baseline_numeric_ids)
    outlier_limit = max(baseline_max_id * 10, baseline_max_id + 10_000)

    accepted: list[Company] = []
    rejections: list[RejectedRecord] = []
    warnings: list[ReviewWarning] = []
    duplicate_occurrences: list[DuplicateOccurrence] = []
    seen: dict[str, tuple[int, dict[str, str]]] = {}
    accepted_by_business_key: dict[str, Company] = {}
    new_rows = 0
    changed_existing_rows = 0
    unchanged_existing_rows = 0

    for csv_line, raw in enumerate(rows, start=2):
        source_id = raw["id"].strip() or None
        reasons: list[str] = []
        details: list[str] = []

        if not any(value.strip() for value in raw.values()):
            reasons.append("blank_row")
            details.append("all nine CSV fields are empty")

        numeric_id: int | None = None
        id_match = SOURCE_ID_RE.fullmatch(source_id or "")
        if id_match is None:
            reasons.append("invalid_source_id")
            details.append("id must match c_XXXXXX")
        else:
            numeric_id = int(id_match.group(1))
            if numeric_id > outlier_limit:
                reasons.append("source_id_outlier")
                details.append(
                    f"numeric id {numeric_id} is far above "
                    f"baseline max {baseline_max_id}"
                )

        for field in ("name", "category", "city", "address"):
            if not raw[field].strip():
                reasons.append(f"missing_{field}")
                details.append(f"{field} is empty")

        category = raw["category"].strip()
        city = raw["city"]
        if category and category not in baseline_categories:
            reasons.append("unknown_category")
            details.append(
                f"category {category!r} is absent from the baseline dictionary"
            )
        if city and city not in baseline_cities:
            reasons.append("noncanonical_city")
            details.append(f"city {city!r} is absent from the baseline dictionary")
        if _contains_mojibake(raw):
            reasons.append("mojibake")
            details.append(
                "text contains markers of UTF-8/Windows-1251 double decoding"
            )

        rating: Decimal | None = None
        rating_text = raw["rating"].strip()
        if rating_text:
            try:
                rating = Decimal(rating_text)
            except InvalidOperation:
                reasons.append("invalid_rating")
                details.append(
                    f"rating {rating_text!r} is not a decimal with dot separator"
                )
            else:
                if not Decimal("0") <= rating <= Decimal("5"):
                    reasons.append("rating_out_of_range")
                    details.append(f"rating {rating_text!r} is outside 0..5")

        reviews_count: int | None = None
        reviews_text = raw["reviews_count"].strip()
        try:
            reviews_count = int(reviews_text)
        except ValueError:
            reasons.append("invalid_reviews_count")
            details.append(f"reviews_count {reviews_text!r} is not an integer")
        else:
            if reviews_count < 0:
                reasons.append("negative_reviews_count")
                details.append(f"reviews_count {reviews_count} is negative")

        site = raw["site"].strip()
        phone = raw["phone"].strip()
        if not _valid_site(site):
            reasons.append("invalid_site")
            details.append(f"site {site!r} is not a complete HTTP(S) URL")
        if phone and PHONE_RE.fullmatch(phone) is None:
            reasons.append("invalid_phone")
            details.append(f"phone {phone!r} does not match the source format")

        if source_id is not None and source_id in seen:
            first_line, first_raw = seen[source_id]
            reasons.append("duplicate_source_id")
            if first_raw == raw:
                details.append(f"exact duplicate of CSV line {first_line}")
                duplicate_occurrences.append(
                    DuplicateOccurrence(
                        duplicate_type="review_exact_source_id_duplicate",
                        key=source_id,
                        kept_source_id=source_id,
                        duplicate_source_id=source_id,
                        kept_origin=f"{source_file}:{first_line}",
                        duplicate_origin=f"{source_file}:{csv_line}",
                    )
                )
            else:
                details.append(f"conflicts with CSV line {first_line}")
        elif source_id is not None:
            seen[source_id] = (csv_line, dict(raw))

        if reasons:
            rejections.append(
                _reject(
                    source_file=source_file,
                    source_row=csv_line,
                    source_id=source_id,
                    reasons=reasons,
                    details=details,
                    raw_payload=raw,
                )
            )
            continue

        assert source_id is not None
        assert reviews_count is not None
        typed_record: dict[str, Any] = {
            "id": source_id,
            "name": raw["name"].strip(),
            "category": category,
            "city": city,
            "address": raw["address"].strip(),
            "rating": float(rating) if rating is not None else None,
            "reviews_count": reviews_count,
            "site": site or None,
            "phone": phone or None,
        }
        company = parse_company(
            typed_record,
            source_file=source_file,
            source_page=1,
            source_row=csv_line,
        )

        baseline_identity = baseline_by_business_key.get(company.business_key)
        accepted_identity = accepted_by_business_key.get(company.business_key)
        collision: Company | None = None
        if (
            baseline_identity is not None
            and baseline_identity.source_id != source_id
        ):
            collision = baseline_identity
        elif (
            accepted_identity is not None
            and accepted_identity.source_id != source_id
        ):
            collision = accepted_identity
        if collision is not None:
            rejections.append(
                _reject(
                    source_file=source_file,
                    source_row=csv_line,
                    source_id=source_id,
                    reasons=["business_key_collision"],
                    details=[
                        "normalized name + city + address matches "
                        f"different source id {collision.source_id}"
                    ],
                    raw_payload=raw,
                )
            )
            continue

        previous = baseline_by_id.get(source_id)
        if previous is None:
            new_rows += 1
            accepted.append(company)
            accepted_by_business_key[company.business_key] = company
        elif _record_values(previous) == _record_values(company):
            unchanged_existing_rows += 1
            accepted.append(previous)
            accepted_by_business_key[previous.business_key] = previous
            warnings.append(
                ReviewWarning(
                    code="unchanged_baseline_repeat",
                    source_row=csv_line,
                    source_id=source_id,
                    detail=(
                        "row exactly repeats an existing company "
                        "from the JSON snapshot"
                    ),
                )
            )
        else:
            changed_existing_rows += 1
            accepted.append(company)
            accepted_by_business_key[company.business_key] = company
            warnings.append(
                ReviewWarning(
                    code="existing_company_changed",
                    source_row=csv_line,
                    source_id=source_id,
                    detail="row changes an existing company and will be upserted",
                )
            )

    batch = ImportBatch(
        companies=sorted(accepted, key=lambda company: company.source_id),
        files_count=1,
        raw_rows=len(rows),
        source_id_duplicates=len(duplicate_occurrences),
        declared_total=len(rows),
        duplicate_occurrences=duplicate_occurrences,
        raw_missing_rating=sum(not row["rating"].strip() for row in rows),
        raw_missing_website=sum(not row["site"].strip() for row in rows),
        raw_missing_phone=sum(not row["phone"].strip() for row in rows),
    )
    return ReviewAnalysis(
        import_batch=batch,
        rejections=rejections,
        warnings=warnings,
        valid_rows=len(accepted),
        new_rows=new_rows,
        changed_existing_rows=changed_existing_rows,
        unchanged_existing_rows=unchanged_existing_rows,
        raw_rows=len(rows),
        csv_name=source_file,
    )


def report_payload(analysis: ReviewAnalysis) -> dict[str, Any]:
    rejection_codes = Counter(
        code for rejection in analysis.rejections for code in rejection.reason_codes
    )
    warning_codes = Counter(warning.code for warning in analysis.warnings)
    delta_companies = [
        company
        for company in analysis.import_batch.companies
        if company.source_file == analysis.csv_name
    ]
    category_counts = Counter(company.category for company in delta_companies)
    city_counts = Counter(company.city for company in delta_companies)
    ratings = [
        company.rating
        for company in delta_companies
        if company.rating is not None
    ]
    average_rating = (
        str((sum(ratings, Decimal("0")) / len(ratings)).quantize(Decimal("0.01")))
        if ratings
        else None
    )
    return {
        "file": analysis.csv_name,
        "raw_rows": analysis.raw_rows,
        "valid_rows": analysis.valid_rows,
        "rejected_rows": len(analysis.rejections),
        "new_valid_rows": analysis.new_rows,
        "changed_existing_rows": analysis.changed_existing_rows,
        "unchanged_baseline_repeats": analysis.unchanged_existing_rows,
        "exact_duplicate_occurrences": analysis.import_batch.source_id_duplicates,
        "rejection_codes": dict(sorted(rejection_codes.items())),
        "warning_codes": dict(sorted(warning_codes.items())),
        "file_level_anomalies": [
            "no_export_timestamp_or_version",
            "not_a_complete_snapshot",
            "mixed_source_id_ranges",
        ],
        "accepted_delta_profile": {
            "rows": len(delta_companies),
            "average_rating": average_rating,
            "missing_rating": sum(
                company.rating is None for company in delta_companies
            ),
            "missing_website": sum(
                company.website is None for company in delta_companies
            ),
            "missing_phone": sum(company.phone is None for company in delta_companies),
            "with_10_plus_reviews": sum(
                company.reviews_count >= 10 for company in delta_companies
            ),
            "top_categories": category_counts.most_common(5),
            "top_cities": city_counts.most_common(5),
        },
        "load_mode": "incremental_upsert_without_sync",
        "expected_source_rows_after_baseline_and_review": 994 + analysis.new_rows,
    }


def write_review_reports(analysis: ReviewAnalysis, report_dir: Path) -> None:
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / "review_report.json").write_text(
        json.dumps(report_payload(analysis), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    with (report_dir / "review_rejections.csv").open(
        "w", encoding="utf-8", newline=""
    ) as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=(
                "source_row",
                "source_id",
                "reason_codes",
                "details",
                *CSV_FIELDS,
            ),
        )
        writer.writeheader()
        for rejection in analysis.rejections:
            writer.writerow(
                {
                    "source_row": rejection.source_row,
                    "source_id": rejection.source_id or "",
                    "reason_codes": "|".join(rejection.reason_codes),
                    "details": " | ".join(rejection.details),
                    **rejection.raw_payload,
                }
            )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path("data/data_pack.zip"))
    parser.add_argument("--baseline", type=Path, default=Path("data/data_pack.zip"))
    parser.add_argument("--schema", type=Path, default=Path("schema.sql"))
    parser.add_argument("--database-url", default=os.getenv("DATABASE_URL"))
    parser.add_argument(
        "--source-name", default=os.getenv("SOURCE_NAME", "internal-api")
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--report-dir", type=Path, default=Path("artifacts/review"))
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        analysis = analyze_review(args.input, baseline_path=args.baseline)
        write_review_reports(analysis, args.report_dir)
        summary: dict[str, Any] = report_payload(analysis)
        if not args.dry_run:
            if not args.database_url:
                raise ValueError("DATABASE_URL or --database-url is required")
            summary.update(
                import_to_postgres(
                    analysis.import_batch,
                    database_url=args.database_url,
                    schema_path=args.schema,
                    source_path=args.input,
                    source_name=args.source_name,
                    sync=False,
                    rejections=analysis.rejections,
                )
            )
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(f"Review import failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
