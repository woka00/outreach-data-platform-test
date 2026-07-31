#!/usr/bin/env bash
set -Eeuo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

if ! command -v docker >/dev/null 2>&1; then
  echo "Required command is missing: docker" >&2
  exit 1
fi

cleanup_on_error() {
  status=$?
  if (( status != 0 )); then
    echo >&2
    echo "Verification failed. Recent service logs:" >&2
    docker compose logs --no-color --tail=120 postgres loader web 2>/dev/null >&2 || true
  fi
  exit "$status"
}
trap cleanup_on_error EXIT

mkdir -p docs/screenshots artifacts
if [[ ! -f web/package-lock.json ]]; then
  echo "WARNING: web/package-lock.json is absent; Docker will use exact direct versions from package.json via npm install." >&2
  echo "Run 'make prepare-submission' before the final employer submission to generate the lock file and rerun verification." >&2
fi
rm -f docs/screenshots/companies-*.png docs/screenshots/runtime-proof.txt docs/screenshots/PREVIEW_NOTICE.txt

echo "[1/7] Resetting Docker state"
docker compose down -v --remove-orphans

echo "[2/7] Building loader, web and browser-test images"
docker compose --profile verify build loader web e2e

echo "[3/7] Running Python unit and PostgreSQL integration tests"
docker compose up -d --wait postgres
docker compose run --rm --entrypoint python loader -m unittest discover -s tests -v

echo "[4/7] Bootstrapping data and starting the real Next.js service"
docker compose up -d --wait web

health_json="$(docker compose exec -T web node -e   "fetch('http://localhost:3000/health').then(async r=>{const body=await r.text(); if(!r.ok) process.exit(1); console.log(body)}).catch(()=>process.exit(1))")"
printf '%s\n' "$health_json" | grep -F '"status":"ok"' >/dev/null
docker compose exec -T web node - <<'NODE'
fetch('http://localhost:3000/companies')
  .then(async (response) => {
    const html = await response.text();
    if (!response.ok || !html.includes('Компании')) process.exit(1);
  })
  .catch(() => process.exit(1));
NODE

echo "[5/7] Checking an unchanged second import"
second_import="$(docker compose run --rm loader)"
printf '%s\n' "$second_import"
printf '%s\n' "$second_import" | grep -E '"affected_rows"[[:space:]]*:[[:space:]]*0' >/dev/null

echo "[6/7] Running real browser tests and capturing screenshots"
docker compose --profile verify run --rm e2e
for screenshot in \
  docs/screenshots/companies-default.png \
  docs/screenshots/companies-filtered.png \
  docs/screenshots/companies-empty.png; do
  test -s "$screenshot"
done
docker compose --profile verify run --rm --entrypoint sh e2e -c   'cd /proof && sha256sum companies-*.png > checksums.sha256'

echo "[7/7] Executing the required analytical SQL"
docker compose exec -T postgres \
  psql -v ON_ERROR_STOP=1 -U "${POSTGRES_USER:-outreach}" -d "${POSTGRES_DB:-outreach}" \
  < queries.sql

verified_at="$(date -u +'%Y-%m-%dT%H:%M:%SZ')"
cat > docs/screenshots/runtime-proof.txt <<PROOF
verified_at_utc=$verified_at
command=make verify
health=$health_json
expected_total=994
filtered_query=q=Сфера&city=Санкт-Петербург
expected_filtered_total=4
second_import_affected_rows=0
PROOF

cat > docs/verification.md <<'VERIFICATION'
# Как проверял

Запустил проект с чистого состояния командой `make verify`: PostgreSQL поднялся в Docker, загрузчик импортировал 994 уникальные компании, после чего собрался и запустился production Next.js. На странице `/companies` проверил поиск по названию и фильтр по городу: запрос «Сфера» для Санкт-Петербурга вернул четыре строки. Дополнительно проверил пустой результат, переход на вторую страницу для `ООО` в Москве, сохранение `q` и `city` в URL, `/health` и неизменённый повторный импорт с `affected_rows = 0`. В процессе обнаружил, что первая реализация e2e могла условно пропустить проверку пагинации; заменил её обязательными assertions и закрепил сценарий в Playwright и GitHub Actions.

## Скриншоты

![Все компании](screenshots/companies-default.png)

![Поиск и город](screenshots/companies-filtered.png)

![Пустой результат](screenshots/companies-empty.png)
VERIFICATION

trap - EXIT
echo
echo "Verification passed."
published_address="$(docker compose port web 3000 | tail -n 1)"
published_port="${published_address##*:}"
echo "Companies: http://localhost:${published_port}/companies"
echo "Proof: docs/screenshots/"
