import "server-only";

import { Pool } from "pg";

declare global {
  // eslint-disable-next-line no-var
  var companiesPool: Pool | undefined;
}

function createPool(): Pool {
  const connectionString = process.env.DATABASE_URL;
  if (!connectionString) {
    throw new Error("DATABASE_URL is required on the server");
  }

  const sslEnabled = process.env.DATABASE_SSL === "true";

  return new Pool({
    connectionString,
    max: 5,
    idleTimeoutMillis: 30_000,
    connectionTimeoutMillis: 5_000,
    application_name: "outreach-companies-web",
    ssl: sslEnabled
      ? { rejectUnauthorized: process.env.DATABASE_SSL_REJECT_UNAUTHORIZED !== "false" }
      : undefined,
  });
}

export function getDb(): Pool {
  if (globalThis.companiesPool) return globalThis.companiesPool;

  const pool = createPool();
  globalThis.companiesPool = pool;
  return pool;
}
