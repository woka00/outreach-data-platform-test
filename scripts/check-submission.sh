#!/usr/bin/env bash
set -Eeuo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

fail() {
  echo "Submission check failed: $*" >&2
  exit 1
}

[[ -s web/package-lock.json ]] || fail "web/package-lock.json is missing"
[[ -s docs/screenshots/runtime-proof.txt ]] || fail "runtime-proof.txt is missing"
[[ ! -e docs/screenshots/PREVIEW_NOTICE.txt ]] || fail "preview notice is still present"
[[ -s docs/screenshots/checksums.sha256 ]] || fail "screenshot checksums are missing"
[[ -s ANOMALIES.md ]] || fail "ANOMALIES.md is missing"
[[ -s REVIEW_REPORT.md ]] || fail "REVIEW_REPORT.md is missing"

python src/load_review.py \
  --input data/data_pack.zip \
  --baseline data/data_pack.zip \
  --dry-run \
  --report-dir artifacts/review \
  > /tmp/review-submission-check.json
grep -Eq '"rejected_rows"[[:space:]]*:[[:space:]]*30' \
  /tmp/review-submission-check.json || fail "review rejected_rows is not 30"
grep -Eq '"new_valid_rows"[[:space:]]*:[[:space:]]*171' \
  /tmp/review-submission-check.json || fail "review new_valid_rows is not 171"
[[ -s artifacts/review/review_report.json ]] || fail "review report is missing"
[[ -s artifacts/review/review_rejections.csv ]] || fail "review quarantine is missing"

for screenshot in \
  docs/screenshots/companies-default.png \
  docs/screenshots/companies-filtered.png \
  docs/screenshots/companies-empty.png; do
  [[ -s "$screenshot" ]] || fail "$screenshot is missing"
done

if grep -qi "preflight\|preview" docs/verification.md; then
  fail "docs/verification.md still describes preflight/preview evidence"
fi

node - <<'NODE' || fail "package lock or screenshot proof is incomplete/invalid"
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");

const lock = JSON.parse(fs.readFileSync("web/package-lock.json", "utf8"));
if (!Number.isInteger(lock.lockfileVersion) || lock.lockfileVersion < 2) process.exit(1);
if (!lock.packages || !lock.packages[""]) process.exit(1);

const proofDir = "docs/screenshots";
const lines = fs
  .readFileSync(path.join(proofDir, "checksums.sha256"), "utf8")
  .trim()
  .split(/\r?\n/);
if (lines.length !== 3) process.exit(1);
for (const line of lines) {
  const match = /^([0-9a-f]{64})\s+\*?(.+)$/.exec(line);
  if (!match) process.exit(1);
  const file = path.join(proofDir, match[2]);
  const bytes = fs.readFileSync(file);
  if (!bytes.subarray(0, 8).equals(Buffer.from("89504e470d0a1a0a", "hex"))) {
    process.exit(1);
  }
  const actual = crypto.createHash("sha256").update(bytes).digest("hex");
  if (actual !== match[1]) process.exit(1);
}
NODE

echo "Submission package is ready: lock, runtime proof, browser screenshots and review quarantine reports are present."
