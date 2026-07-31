import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  companiesUrl,
  escapeLikePattern,
  MAX_SEARCH_LENGTH,
  parseCompanyFilters,
} from "../lib/search-params";

describe("parseCompanyFilters", () => {
  it("normalizes query, city and invalid page", () => {
    assert.deepEqual(
      parseCompanyFilters({ q: "  Сфера  ", city: " Москва ", page: "-2" }),
      { query: "Сфера", city: "Москва", page: 1 },
    );
  });

  it("rejects partially numeric page values", () => {
    assert.equal(parseCompanyFilters({ page: "2abc" }).page, 1);
  });

  it("uses the first value and caps user input", () => {
    const parsed = parseCompanyFilters({
      q: ["x".repeat(200), "ignored"],
      page: ["3", "4"],
    });

    assert.equal(parsed.query.length, MAX_SEARCH_LENGTH);
    assert.equal(parsed.page, 3);
  });
});

describe("companiesUrl", () => {
  it("keeps active filters while changing a page", () => {
    assert.equal(
      companiesUrl(
        { query: "Сфера", city: "Санкт-Петербург", page: 1 },
        { page: 2 },
      ),
      "/companies?q=%D0%A1%D1%84%D0%B5%D1%80%D0%B0&city=%D0%A1%D0%B0%D0%BD%D0%BA%D1%82-%D0%9F%D0%B5%D1%82%D0%B5%D1%80%D0%B1%D1%83%D1%80%D0%B3&page=2",
    );
  });

  it("returns a clean route for default filters", () => {
    assert.equal(
      companiesUrl({ query: "", city: "", page: 1 }),
      "/companies",
    );
  });
});

describe("escapeLikePattern", () => {
  it("treats LIKE metacharacters as literal user input", () => {
    assert.equal(escapeLikePattern("50%_off!"), "50!%!_off!!");
  });
});
