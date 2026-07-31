import { expect, test } from "@playwright/test";
import path from "node:path";

const screenshotDir = process.env.PROOF_DIR
  ? path.resolve(process.env.PROOF_DIR)
  : path.resolve(process.cwd(), "../docs/screenshots");

test("server-rendered companies search and city filter", async ({ page }) => {
  await page.goto("/companies");
  await expect(page.getByRole("heading", { name: "Компании" })).toBeVisible();
  await expect(page.locator(".hero-stat strong")).toHaveText("994");
  await expect(page.locator("tbody tr")).toHaveCount(25);
  await page.screenshot({
    fullPage: true,
    path: path.join(screenshotDir, "companies-default.png"),
  });

  await page.getByRole("searchbox", { name: "Название" }).fill("Сфера");
  await page.getByLabel("Город").selectOption("Санкт-Петербург");
  await page.getByRole("button", { name: "Найти" }).click();

  await expect(page).toHaveURL(/q=.*city=/);
  await expect(page.locator(".hero-stat strong")).toHaveText("4");
  await expect(page.locator("tbody tr")).toHaveCount(4);
  await expect(page.getByText("ООО «Сфера Групп»", { exact: true })).toBeVisible();
  await page.screenshot({
    fullPage: true,
    path: path.join(screenshotDir, "companies-filtered.png"),
  });

  await page.getByRole("searchbox", { name: "Название" }).fill(
    "строка-которой-точно-нет",
  );
  await page.getByRole("button", { name: "Найти" }).click();
  await expect(page.getByRole("heading", { name: "Ничего не найдено" })).toBeVisible();
  await page.screenshot({
    fullPage: true,
    path: path.join(screenshotDir, "companies-empty.png"),
  });
});

test("pagination is present and preserves both filters", async ({ page }) => {
  await page.goto("/companies?q=ООО&city=Москва");

  await expect(page.locator(".hero-stat strong")).toHaveText("52");
  await expect(page.locator("tbody tr")).toHaveCount(25);

  const next = page.getByRole("link", { name: "Вперёд →" });
  await expect(next).toBeVisible();
  await next.click();

  await expect(page).toHaveURL(/page=2/);
  const url = new URL(page.url());
  expect(url.searchParams.get("q")).toBe("ООО");
  expect(url.searchParams.get("city")).toBe("Москва");
  expect(url.searchParams.get("page")).toBe("2");
  await expect(page.locator("tbody tr")).toHaveCount(25);
  await expect(page.getByText("Страница 2 из 3")).toBeVisible();
});
