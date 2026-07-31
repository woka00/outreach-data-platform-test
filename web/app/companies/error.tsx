"use client";

export default function CompaniesError({ reset }: { reset: () => void }) {
  return (
    <main className="page-shell">
      <section className="error-card">
        <span className="error-code">503</span>
        <h1>Не удалось получить компании</h1>
        <p>Проверьте подключение к PostgreSQL и значение DATABASE_URL.</p>
        <button className="primary-button" onClick={() => reset()} type="button">
          Повторить
        </button>
      </section>
    </main>
  );
}
