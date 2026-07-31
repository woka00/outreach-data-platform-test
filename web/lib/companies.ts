import "server-only";

import { getDb } from "@/lib/db";
import {
  escapeLikePattern,
  PAGE_SIZE,
  type CompanyFilters,
} from "@/lib/search-params";

export interface CompanyListItem {
  id: string;
  name: string;
  category: string;
  city: string;
  address: string;
  rating: string | null;
  reviewsCount: number;
  website: string | null;
  phone: string | null;
}

export interface CompaniesResult {
  companies: CompanyListItem[];
  cities: string[];
  total: number;
  page: number;
  totalPages: number;
}

function sourceName(): string {
  return process.env.COMPANIES_SOURCE_NAME?.trim() || "internal-api";
}

function filterSql(filters: CompanyFilters): {
  where: string;
  values: Array<string>;
} {
  const clauses = ["source_name = $1"];
  const values = [sourceName()];

  if (filters.query) {
    values.push(escapeLikePattern(filters.query));
    clauses.push(
      `LOWER(name) LIKE '%' || LOWER($${values.length}) || '%' ESCAPE '!'`,
    );
  }

  if (filters.city) {
    values.push(filters.city);
    clauses.push(`city = $${values.length}`);
  }

  return { where: clauses.join(" AND "), values };
}

export async function getCompanies(
  filters: CompanyFilters,
): Promise<CompaniesResult> {
  const db = getDb();
  const { where, values } = filterSql(filters);
  const source = sourceName();

  const [countResult, cityResult] = await Promise.all([
    db.query<{ count: string }>(
      `SELECT COUNT(*)::text AS count FROM companies WHERE ${where}`,
      values,
    ),
    db.query<{ city: string }>(
      `SELECT DISTINCT city
       FROM companies
       WHERE source_name = $1
       ORDER BY city ASC`,
      [source],
    ),
  ]);

  const total = Number.parseInt(countResult.rows[0]?.count ?? "0", 10);
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const page = Math.min(filters.page, totalPages);
  const offset = (page - 1) * PAGE_SIZE;
  const rowValues: Array<string | number> = [...values, PAGE_SIZE, offset];

  const rows = await db.query<CompanyListItem>(
    `SELECT
       source_id AS id,
       name,
       category,
       city,
       address,
       rating::text AS rating,
       reviews_count AS "reviewsCount",
       website,
       phone
     FROM companies
     WHERE ${where}
     ORDER BY name ASC, source_id ASC
     LIMIT $${values.length + 1}
     OFFSET $${values.length + 2}`,
    rowValues,
  );

  return {
    companies: rows.rows,
    cities: cityResult.rows.map((row) => row.city),
    total,
    page,
    totalPages,
  };
}
