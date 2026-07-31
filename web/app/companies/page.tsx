import Link from "next/link";

import { getCompanies } from "@/lib/companies";
import {
  companiesUrl,
  PAGE_SIZE,
  parseCompanyFilters,
  type RawSearchParams,
} from "@/lib/search-params";

export const dynamic = "force-dynamic";

interface CompaniesPageProps {
  searchParams: Promise<RawSearchParams>;
}

function safeWebsite(value: string | null): string | null {
  if (!value) return null;

  try {
    const url = new URL(value);
    return url.protocol === "http:" || url.protocol === "https:" ? value : null;
  } catch {
    return null;
  }
}

function Rating({ value, reviews }: { value: string | null; reviews: number }) {
  if (value === null) {
    return <span className="rating-empty">Нет рейтинга</span>;
  }

  return (
    <span className="rating" aria-label={`Рейтинг ${value}, отзывов ${reviews}`}>
      <span aria-hidden="true">★</span>
      <strong>{Number.parseFloat(value).toFixed(1)}</strong>
      <small>{reviews} отзывов</small>
    </span>
  );
}

function Pagination({
  page,
  totalPages,
  query,
  city,
}: {
  page: number;
  totalPages: number;
  query: string;
  city: string;
}) {
  if (totalPages <= 1) return null;

  const filters = { page, query, city };

  return (
    <nav className="pagination" aria-label="Пагинация">
      {page > 1 ? (
        <Link className="page-button" href={companiesUrl(filters, { page: page - 1 })}>
          ← Назад
        </Link>
      ) : (
        <span className="page-button disabled">← Назад</span>
      )}
      <span className="page-status">
        Страница <strong>{page}</strong> из {totalPages}
      </span>
      {page < totalPages ? (
        <Link className="page-button" href={companiesUrl(filters, { page: page + 1 })}>
          Вперёд →
        </Link>
      ) : (
        <span className="page-button disabled">Вперёд →</span>
      )}
    </nav>
  );
}

export default async function CompaniesPage({ searchParams }: CompaniesPageProps) {
  const filters = parseCompanyFilters(await searchParams);
  const result = await getCompanies(filters);
  const hasFilters = Boolean(filters.query || filters.city);
  const firstItem = result.total === 0 ? 0 : (result.page - 1) * PAGE_SIZE + 1;
  const lastItem = Math.min(result.page * PAGE_SIZE, result.total);

  return (
    <main className="page-shell">
      <section className="hero-card">
        <div className="brand-row">
          <div className="brand-mark" aria-hidden="true">
            OD
          </div>
          <span>Outreach Data</span>
        </div>
        <div className="hero-copy">
          <p className="eyebrow">Внутренняя база</p>
          <h1>Компании</h1>
          <p>
            Серверный поиск по названию и фильтрация по городу. Данные читаются
            напрямую из PostgreSQL.
          </p>
        </div>
        <div className="hero-stat">
          <strong>{result.total.toLocaleString("ru-RU")}</strong>
          <span>{hasFilters ? "найдено" : "всего компаний"}</span>
        </div>
      </section>

      <section className="table-card">
        <form className="filters" method="get" action="/companies">
          <label className="field search-field">
            <span>Название</span>
            <span className="input-wrap">
              <svg aria-hidden="true" viewBox="0 0 24 24">
                <path d="m21 21-4.35-4.35m2.35-5.65a8 8 0 1 1-16 0 8 8 0 0 1 16 0Z" />
              </svg>
              <input
                defaultValue={filters.query}
                name="q"
                maxLength={120}
                placeholder="Например, Сфера"
                type="search"
              />
            </span>
          </label>

          <label className="field city-field">
            <span>Город</span>
            <select defaultValue={filters.city} name="city">
              <option value="">Все города</option>
              {result.cities.map((city) => (
                <option key={city} value={city}>
                  {city}
                </option>
              ))}
            </select>
          </label>

          <button className="primary-button" type="submit">
            Найти
          </button>
          {hasFilters ? (
            <Link className="reset-button" href="/companies">
              Сбросить
            </Link>
          ) : null}
        </form>

        <div className="result-bar">
          <p>
            {result.total > 0
              ? `Показаны ${firstItem}–${lastItem} из ${result.total}`
              : "Совпадений не найдено"}
          </p>
          <span className="server-pill">
            <i /> Server Component
          </span>
        </div>

        {result.companies.length > 0 ? (
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>Компания</th>
                  <th>Категория</th>
                  <th>Город и адрес</th>
                  <th>Рейтинг</th>
                  <th>Контакты</th>
                </tr>
              </thead>
              <tbody>
                {result.companies.map((company) => {
                  const website = safeWebsite(company.website);

                  return (
                    <tr key={company.id}>
                      <td>
                        <div className="company-name">{company.name}</div>
                        <code>{company.id}</code>
                      </td>
                      <td>
                        <span className="category-chip">{company.category}</span>
                      </td>
                      <td>
                        <div className="location-city">{company.city}</div>
                        <div className="muted">{company.address}</div>
                      </td>
                      <td>
                        <Rating
                          value={company.rating}
                          reviews={company.reviewsCount}
                        />
                      </td>
                      <td>
                        <div className="contacts">
                          {website ? (
                            <a
                              href={website}
                              rel="noopener noreferrer"
                              target="_blank"
                            >
                              Сайт ↗
                            </a>
                          ) : (
                            <span className="muted">Нет сайта</span>
                          )}
                          {company.phone ? <span>{company.phone}</span> : null}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="empty-state">
            <div aria-hidden="true">⌕</div>
            <h2>Ничего не найдено</h2>
            <p>Измените название или выберите другой город.</p>
            <Link className="primary-button" href="/companies">
              Показать все компании
            </Link>
          </div>
        )}

        <Pagination
          city={filters.city}
          page={result.page}
          query={filters.query}
          totalPages={result.totalPages}
        />
      </section>

      <footer>
        <span>PostgreSQL</span>
        <span aria-hidden="true">·</span>
        <span>Next.js App Router</span>
        <span aria-hidden="true">·</span>
        <span>TypeScript</span>
      </footer>
    </main>
  );
}
