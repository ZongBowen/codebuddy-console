#!/usr/bin/env bash
# 在 Linux 上从锁文件复现本地检查。可传入旧版 OpenAPI 的绝对路径。企业联调另行验证。
set -euo pipefail
cd "$(dirname "$0")/.."

uv sync --directory apps/server --locked
pnpm --dir tools/openapi install --frozen-lockfile --strict-peer-dependencies
pnpm --dir apps/web install --frozen-lockfile --strict-peer-dependencies

(
  cd apps/server
  uv run --locked python -m scripts.check_docs
  uv run --locked python -m scripts.contracts --check "$@"
  uv run --locked ruff format --check .
  uv run --locked ruff check .
  uv run --locked pyright
  uv run --locked python -m compileall -q app migrations

  data_dir="$(mktemp -d)"
  trap 'rm -rf -- "$data_dir"' EXIT
  export CODEBUDDY_DATA_DIR="$data_dir"
  uv run --locked alembic upgrade head
  uv run --locked alembic current --check-heads
  uv run --locked alembic check
  uv run --locked python -m scripts.check_release
  uv run --locked pytest -q
)

cd apps/web
pnpm exec tsc --version
pnpm exec tsc6 --version
pnpm format:check
pnpm lint
pnpm typecheck
pnpm test
pnpm build
pnpm test:e2e
