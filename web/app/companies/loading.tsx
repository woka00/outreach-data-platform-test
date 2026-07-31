export default function LoadingCompanies() {
  return (
    <main className="page-shell" aria-busy="true">
      <section className="hero-card skeleton-card">
        <div className="skeleton skeleton-eyebrow" />
        <div className="skeleton skeleton-title" />
        <div className="skeleton skeleton-copy" />
      </section>
      <section className="table-card">
        <div className="skeleton skeleton-toolbar" />
        {Array.from({ length: 8 }, (_, index) => (
          <div className="skeleton skeleton-row" key={index} />
        ))}
      </section>
    </main>
  );
}
