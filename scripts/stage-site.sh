#!/usr/bin/env bash
# 公開するファイルだけを _site/ に集める（scripts/, tools/, .github/, README などは含めない）
set -euo pipefail
cd "$(dirname "$0")/.."
rm -rf _site
mkdir -p _site
for f in index.html app.js config.js ads.json privacy.html channels.json games.json; do
  cp "$f" _site/
done
mkdir -p _site/data
cp data/live.json _site/data/
# data/uploads_map.json は取得処理用の内部キャッシュなので公開しない
echo "staged:" && find _site -type f | sort
