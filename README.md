# Outreach companies: JSON → PostgreSQL → Next.js

Production-oriented решение трёх связанных задач: импорт полного JSON snapshot в PostgreSQL, серверная страница `/companies` на Next.js App Router и безопасная обработка проблемного `review.csv`. Snapshot-загрузчик использует staging + `COPY`, review-загрузчик разделяет строки на валидные и карантинные, а веб-слой читает ту же таблицу серверно с поиском, фильтром и пагинацией.

## Один проверочный запуск

Требуется Docker с Compose v2.

```bash
cp .env.example .env
make verify
```

`make verify` выполняет полный сценарий без ручных шагов:

1. очищает прежние контейнеры и volume PostgreSQL;
2. собирает loader, production Next.js и Playwright images;
3. запускает unit- и PostgreSQL integration-тесты;
4. импортирует 994 уникальные компании и поднимает настоящий Next.js;
5. проверяет `/health`, HTML страницы и неизменённый повторный импорт;
6. запускает Playwright против реального приложения;
7. перезаписывает три PNG в `docs/screenshots/`, создаёт checksums и выполняет обязательные SQL-запросы.

После успешного завершения:

```text
http://localhost:3000/companies
```

Docker Compose настроен так, что обычная команда ниже также сначала дожидается успешного loader, и только затем запускает web:

```bash
docker compose up -d --build --wait web
```

## Задача 3 — `review.csv` с карантином

`review.csv` оказался не чистым snapshot: в нём смешаны новые, старые, дублированные и повреждённые строки. Скрипт [`src/load_review.py`](src/load_review.py) не угадывает исправления и не запускает `sync`; валидные записи upsert-ятся в тот же `source_name`, а отклонённые сохраняются в PostgreSQL и построчном CSV-отчёте.

```bash
# Анализ и отчёты без PostgreSQL
make review-dry-run

# Сначала baseline, затем безопасный incremental review-upsert
make review-load
```

Фактический результат: **207** строк, **177** валидных, **30** отклонённых, **171** новая компания, **6** неизменённых повторов baseline и **0** изменений старых компаний. После загрузки ожидается **1165** компаний.

- короткий итог: [`REVIEW_REPORT.md`](REVIEW_REPORT.md);
- все странности и способы обнаружения: [`ANOMALIES.md`](ANOMALIES.md);
- машинный отчёт: `artifacts/review/review_report.json`;
- построчный карантин: `artifacts/review/review_rejections.csv`;
- DB-карантин: таблица `import_rejections`, связанная с `import_runs`.

Главная мера безопасности: CSV загружается только как incremental delta. Если ошибочно применить snapshot-sync, исчезнут 988 корректных baseline-компаний, которых в CSV нет.

## Задача 2 — `/companies`

Маршрут реализован как асинхронный Server Component. `DATABASE_URL` используется только на сервере; секретов в репозитории нет — только `.env.example`.

Функциональность:

- поиск по подстроке в названии;
- точный фильтр по городу;
- совместная работа поиска и фильтра;
- серверная пагинация по 25 строк;
- сохранение `q`, `city` и `page` в URL;
- loading, error и empty states;
- `/health`, который реально выполняет запрос к PostgreSQL;
- параметризованный SQL и экранирование `%`, `_`, `!` для `LIKE`;
- безопасный вывод только `http`/`https` ссылок;
- индекс `pg_trgm` по `LOWER(name)` и индекс по источнику/городу.

### Доказательство работы

`make verify` создаёт доказательство именно из запущенных PostgreSQL + production Next.js, а не из отдельного mock/preview:

- `docs/screenshots/companies-default.png` — 994 компании, 25 строк на первой странице;
- `docs/screenshots/companies-filtered.png` — «Сфера» + Санкт-Петербург, 4 результата;
- `docs/screenshots/companies-empty.png` — empty state;
- `docs/screenshots/runtime-proof.txt` — UTC-время, health response и проверенные значения;
- `docs/screenshots/checksums.sha256` — контрольные суммы PNG.

Preflight-изображения, если они присутствуют в чистой копии, имеют заметный watermark и автоматически удаляются перед проверкой. Репозиторий считается готовым к отправке только при наличии файлов, созданных успешным `make verify` или успешным GitHub Actions run.

### Как проверял

После успешного запуска `make verify` файл [`docs/verification.md`](docs/verification.md) автоматически заменяется готовым текстом из четырёх предложений: какие действия выполнены, какие результаты получены и какой баг был найден в процессе. До реального запуска файл честно помечен как preflight, чтобы preview нельзя было выдать за доказательство работающего приложения.

## Зависимости Node.js

Все прямые зависимости закреплены точными версиями, а `.npmrc` включает `save-exact` и `package-lock`. В среде, где доступен npm registry, перед финальной отправкой рекомендуется создать и закоммитить lock-файл:

```bash
make prepare-submission
# эквивалентно: make lock && make verify && make submission-check
```

Команда `make prepare-submission` создаёт или обновляет `web/package-lock.json`, после чего Dockerfile, Makefile и CI используют `npm ci`. Для обычного preflight без lock-файла допускается `npm install` с точными прямыми версиями, но финальный `scripts/check-submission.sh` не позволит считать репозиторий готовым, пока lock, runtime-proof и три реальные PNG не существуют и не проходят проверку контрольных сумм.

## GitHub Actions

`.github/workflows/ci.yml` поднимает настоящий PostgreSQL и выполняет:

- Ruff, MyPy и Python unit/integration tests;
- dry-run, reports и реальный импорт fixture;
- проверку `affected_rows = 0` при повторном импорте;
- TypeScript tests, typecheck и production build Next.js;
- запуск production server и health/smoke checks;
- Playwright-проверки поиска, фильтра, empty state и обязательной пагинации;
- публикацию PNG, runtime proof, checksums, Playwright report и server log в artifact `companies-proof-<commit>`.

Тест пагинации не содержит условного пропуска: для `q=ООО&city=Москва` ожидаются 52 результата, видимая ссылка «Вперёд», переход на страницу 2 и сохранение обоих фильтров.

## Задача 1 — импорт данных

### Что обнаружено в выгрузке

| Метрика | Значение |
|---|---:|
| JSON-страниц | 20 |
| Строк по metadata | 1000 |
| Фактически прочитано | 1000 |
| Точных повторов `source_id` | 6 |
| Компаний после дедупликации | **994** |
| Natural-key collisions | 0 |
| Категорий | 22 |
| Городов | 20 |
| Без рейтинга, до дедупликации | 79 |
| Без сайта, до дедупликации | 239 |
| Без телефона, до дедупликации | 110 |

`review.csv` исключён из JSON snapshot-импортера и обрабатывается отдельным карантинным скриптом задачи 3.

Отчёты:

- `artifacts/data_quality_report.json`;
- `artifacts/duplicate_report.csv`;
- `artifacts/query_results.txt`;
- `artifacts/checksums.txt`.

### Архитектура

```mermaid
flowchart LR
    A[page_*.json] --> B[Snapshot validation and deduplication]
    R[review.csv] --> Q[Row validation and anomaly detection]
    Q --> X[(import_rejections)]
    Q --> E[Temporary staging table]
    B --> D[Data-quality reports]
    B --> E
    E -->|PostgreSQL COPY| F[Transactional upsert]
    F --> G[(companies)]
    F --> H[(import_runs)]
    G --> I[Next.js Server Component]
    I --> J[/companies HTML]
    J --> K[Playwright proof]
```

### Основные решения

**Идентичность.** Главный идентификатор — `source_id`; уникальность задаётся парой `(source_name, source_id)`, чтобы разные интеграции не конфликтовали.

**Natural key.** SHA-256 от нормализованных `name + city + address` защищает от одной компании с разными API-ID. Collision разных ID останавливает импорт вместо молчаливого удаления записи.

**Дубликаты.** Полностью одинаковые записи с одним `source_id` схлопываются. Один `source_id` с разным содержимым считается нарушением контракта.

**Производительность.** После Python-валидации строки отправляются во временную таблицу через PostgreSQL `COPY`, затем переносятся одним `INSERT … ON CONFLICT`.

**Идемпотентность.** Неизменённый повторный snapshot не обновляет timestamps: `DO UPDATE` выполняется только при реальном изменении полей.

**Snapshot sync.** `--sync` удаляет отсутствующие строки только внутри текущего `source_name`.

**Конкурентность.** Advisory lock сериализует параллельные импорты одного источника.

**Аудит ошибок.** `import_runs` создаётся отдельной autocommit-транзакцией, поэтому failed run остаётся после rollback.

**Raw payload.** Исходный объект сохраняется в `JSONB` для расследования изменений API и повторной нормализации.

## Требуемые SQL-запросы

Все три находятся в `queries.sql`:

1. топ-5 категорий по числу компаний;
2. средний рейтинг по городам среди компаний с 10+ отзывами;
3. доля компаний с сайтом по категориям.

Пример первых результатов:

| Категория | Компаний |
|---|---:|
| IT-интегратор | 94 |
| Оптовая торговля | 79 |
| Рекламное агентство | 76 |
| Строительная компания | 71 |
| Юридические услуги | 63 |

Полный вывод сохранён в `artifacts/query_results.txt`.

## Отдельные команды

```bash
# Только PostgreSQL
make up

# Импорт и SQL
make load
make query

# Валидация baseline без БД
make dry-run
make reports

# Анализ и безопасная загрузка review.csv
make review-dry-run
make review-load

# Веб-приложение; loader запускается автоматически до web
make app

# Полная проверка и реальные скриншоты
make verify

# Остановить / удалить состояние
make down
make clean
```

Локально без Docker:

```bash
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
export DATABASE_URL='postgresql://user:password@localhost:5432/outreach'
python src/load.py --input data/data_pack.zip --schema schema.sql --source-name internal-api --sync

cd web
cp .env.example .env.local
npm install
npm run dev
```

## Структура

```text
.
├── .github/workflows/ci.yml
├── ANOMALIES.md
├── REVIEW_REPORT.md
├── artifacts/
│   └── review/
│       ├── review_report.json
│       └── review_rejections.csv
├── data/data_pack.zip
├── docs/
│   ├── screenshots/
│   ├── reviewer-checklist.md
│   ├── submission-checklist.md
│   └── verification.md
├── scripts/
│   ├── check-submission.sh
│   └── verify.sh
├── src/load.py
├── src/load_review.py
├── tests/
├── web/
│   ├── app/companies/page.tsx
│   ├── app/health/route.ts
│   ├── e2e/companies.spec.ts
│   ├── lib/companies.ts
│   ├── Dockerfile
│   └── package.json
├── compose.yaml
├── Dockerfile
├── Makefile
├── schema.sql
├── queries.sql
└── README.md
```

## Ограничения production-среды

- `page_*.json` трактуется как полный snapshot; `review.csv` — как неполный delta без удаления отсутствующих строк. Для production feed всё равно потребуются version/timestamp и формальный контракт источника.
- Natural-key collision требует ручного решения.
- Телефон и сайт сохраняются как исходные строки; нормализацию можно вынести в enrichment-слой.
- Для production веб-слою потребуются authentication/authorization и ограничение доступа к внутренним контактам.
