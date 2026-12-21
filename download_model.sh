#!/usr/bin/env bash
# Fetch the exact checkpoint paired with this checkout. Authentication stays in gh.
set -euo pipefail
cd "$(dirname "$0")/runtime/model"
repo=wangqwer44/go2_real
tag=model-f-d3-sig-v1
file=model.safetensors
sha256=139194cae0a3b708b5151760e2447e4d648782071c76012909a758db2c5d8483

verify() {
    printf '%s  %s\n' "$sha256" "$1" | sha256sum --check -
}

if [[ -e "$file" || -L "$file" ]]; then
    verify "$file" || { echo 'Unexpected file. Move it aside before retrying.' >&2; exit 1; }
    exit 0
fi
if ! command -v gh >/dev/null; then
    echo "Install GitHub CLI and run gh auth login, or download $file from https://github.com/$repo/releases/tag/$tag into runtime/model/" >&2
    exit 1
fi

tmp="$(mktemp -d .download-XXXXXXXX)"
trap 'rm -rf -- "$tmp"' EXIT
gh release download "$tag" --repo "$repo" --pattern "$file" --dir "$tmp"
verify "$tmp/$file"
chmod 600 "$tmp/$file"
mv -n -- "$tmp/$file" "$file"
if [[ -f "$tmp/$file" ]]; then verify "$file"; fi
echo "Ready: runtime/model/$file"
