#!/usr/bin/env bash
#
# Публикация витрин из репозиториев организации и деплой сайта.
#
#   bash scripts/publish.sh
#
# 1. Скачивает свежие исходники витрин из GitHub (scripts/works.json).
# 2. Пересобирает их статику в frontend/public/works/<slug>.
# 3. Коммитит результат — деплой переносит коммит на сервер.
# 4. Пересобирает frontend в Docker и чистит диск (scripts/deploy.sh).

set -euo pipefail
cd "$(dirname "$0")/.."

echo "==> Собираю витрины из репозиториев"
node scripts/build-works.mjs

changed_paths=(frontend/public/works frontend/public/works-covers frontend/works-routes.json)
if [[ -n "$(git status --porcelain -- "${changed_paths[@]}")" ]]; then
  git add "${changed_paths[@]}"
  git commit -q -m "Пересобрал витрины из репозиториев организации"
  echo "==> Собранная статика закоммичена"
else
  echo "==> Витрины не изменились"
fi

echo "==> Деплой"
bash scripts/deploy.sh
