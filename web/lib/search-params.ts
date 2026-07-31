export const PAGE_SIZE = 25;
export const MAX_SEARCH_LENGTH = 120;

export type RawSearchParams = Record<string, string | string[] | undefined>;

export interface CompanyFilters {
  query: string;
  city: string;
  page: number;
}

function first(value: string | string[] | undefined): string {
  return Array.isArray(value) ? value[0] ?? "" : value ?? "";
}

export function parseCompanyFilters(params: RawSearchParams): CompanyFilters {
  const pageText = first(params.page).trim();
  const rawPage = /^\d+$/.test(pageText) ? Number.parseInt(pageText, 10) : 1;

  return {
    query: first(params.q).trim().slice(0, MAX_SEARCH_LENGTH),
    city: first(params.city).trim().slice(0, MAX_SEARCH_LENGTH),
    page: Number.isSafeInteger(rawPage) && rawPage > 0 ? rawPage : 1,
  };
}

export function escapeLikePattern(value: string): string {
  return value.replace(/[!%_]/g, (character) => `!${character}`);
}

export function companiesUrl(
  filters: CompanyFilters,
  overrides: Partial<CompanyFilters> = {},
): string {
  const next = { ...filters, ...overrides };
  const params = new URLSearchParams();

  if (next.query) params.set("q", next.query);
  if (next.city) params.set("city", next.city);
  if (next.page > 1) params.set("page", String(next.page));

  const queryString = params.toString();
  return queryString ? `/companies?${queryString}` : "/companies";
}
