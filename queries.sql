-- 1. Top 5 categories by number of companies.
SELECT
    category,
    COUNT(*) AS company_count
FROM companies
GROUP BY category
ORDER BY company_count DESC, category
LIMIT 5;

-- 2. Average rating by city among companies with at least 10 reviews.
SELECT
    city,
    ROUND(AVG(rating), 2) AS average_rating,
    COUNT(*) AS rated_company_count
FROM companies
WHERE reviews_count >= 10
  AND rating IS NOT NULL
GROUP BY city
ORDER BY average_rating DESC, city;

-- 3. Share of companies with a website, by category.
SELECT
    category,
    COUNT(*) AS company_count,
    COUNT(*) FILTER (WHERE website IS NOT NULL) AS companies_with_website,
    ROUND(
        100.0 * COUNT(*) FILTER (WHERE website IS NOT NULL)
        / NULLIF(COUNT(*), 0),
        2
    ) AS website_share_pct
FROM companies
GROUP BY category
ORDER BY website_share_pct DESC, category;
