.PHONY: up load query dry-run reports review-dry-run review-reports review-load test test-unit test-integration test-docker lint web-install web-build web-test app app-up app-logs verify demo prepare-submission submission-check down clean lock

up:
	docker compose up -d --wait postgres

load: up
	docker compose run --rm loader

query: up
	docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U $${POSTGRES_USER:-outreach} -d $${POSTGRES_DB:-outreach} < queries.sql

dry-run:
	python src/load.py --input data/data_pack.zip --dry-run

reports:
	python src/load.py --input data/data_pack.zip --dry-run --report-dir artifacts

review-dry-run:
	python src/load_review.py --input data/data_pack.zip --baseline data/data_pack.zip --dry-run --report-dir artifacts/review

review-reports: review-dry-run

review-load: load
	docker compose run --rm --entrypoint python loader src/load_review.py --input /app/data/data_pack.zip --baseline /app/data/data_pack.zip --schema /app/schema.sql --source-name internal-api --report-dir /app/artifacts/review

test: test-unit test-integration web-test

test-unit:
	python -m unittest tests.test_loader tests.test_review_loader -v

test-integration:
	python -m unittest tests.test_integration tests.test_review_integration -v

test-docker: up
	docker compose run --rm --entrypoint python loader -m unittest discover -s tests -v

lint:
	ruff check .
	mypy src

web-install:
	cd web && if [ -f package-lock.json ]; then npm ci; else npm install; fi

web-build: web-install
	cd web && npm run typecheck && npm run build

web-test: web-install
	cd web && npm test

lock:
	docker run --rm \
		--user "$$(id -u):$$(id -g)" \
		-e HOME=/tmp \
		-v "$$(pwd)/web:/app" \
		-w /app \
		node:22.16.0-bookworm-slim \
		npm install --package-lock-only

app-up:
	docker compose up -d --build --wait web

app: app-up
	@echo "Companies page: http://localhost:$${WEB_PORT:-3000}/companies"

app-logs:
	docker compose logs -f web

verify:
	./scripts/verify.sh

submission-check:
	./scripts/check-submission.sh

prepare-submission:
	$(MAKE) lock
	$(MAKE) verify
	$(MAKE) submission-check

demo: verify

down:
	docker compose down

clean:
	docker compose down -v --remove-orphans
