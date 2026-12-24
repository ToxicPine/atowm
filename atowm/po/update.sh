#!/usr/bin/env bash
# Collect the messages in the source and merge them into every translation.
set -euo pipefail
cd "$(dirname "$0")/.."
template=$(mktemp)
trap 'rm -f "${template}"' EXIT
# Sorted paths and no line numbers keep unrelated edits out of the diff.
find crates -path '*/src/*' -name '*.rs' -print0 | LC_ALL=C sort -z \
  | xargs -0 xgettext --language=Rust --from-code=UTF-8 --add-location=file \
      --keyword --keyword='tr!' --keyword='trn!:1,2' \
      --package-name=atowm-shell --output="${template}"
for translation in po/*.po; do
  merged=$(msgmerge --quiet --no-fuzzy-matching "${translation}" "${template}" | msgattrib --no-obsolete)
  # The creation date changes on every run.
  grep -v '^"POT-Creation-Date' <<<"${merged}" > "${translation}"
done
