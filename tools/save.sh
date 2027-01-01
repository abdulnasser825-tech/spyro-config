#!/bin/sh
# يحفظ ملفات البيانات بعد كل خطوة كي لا يضيع العمل إن فشلت خطوة لاحقة أو انتهت المهلة.
set -e
git config user.name "github-actions"
git config user.email "github-actions@users.noreply.github.com"
for f in ratings.json ratings_full.json status_cache.json age_cache.json collection_cache.json series_groups_cache.json scan_cache.json unmatched.txt; do
  if [ -f "$f" ]; then git add "$f"; fi
done
git diff --cached --quiet && exit 0
git commit -m "$1"
git pull --rebase --autostash
git push
