# Reviewer checklist

Одна команда выполняет весь проверочный сценарий:

```bash
cp .env.example .env
make verify
```

Она должна завершиться строкой `Verification passed.` После этого:

1. `http://localhost:3000/companies` показывает 994 компании и 25 строк на первой странице;
2. `Сфера` + `Санкт-Петербург` возвращает 4 строки;
3. несуществующий запрос показывает empty state;
4. `ООО` + `Москва` показывает 52 результата, а страница 2 сохраняет оба фильтра;
5. `/health` возвращает `{"status":"ok"}`;
6. повторный импорт сообщает `affected_rows = 0`;
7. реальные PNG, checksums и runtime metadata находятся в `docs/screenshots/`.

Автоматический браузерный эквивалент находится в `web/e2e/companies.spec.ts`; GitHub Actions публикует те же материалы как artifact `companies-proof-<commit>`.
