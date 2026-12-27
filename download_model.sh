#!/usr/bin/env bash
# Fetch only the assets needed for the selected policy, preserving existing files.
set -euo pipefail
cd "$(dirname "$0")"
repo=wangqwer44/go2_real
policy=${1-f_d3_sig}
if (( $# > 1 )) || [[ "$policy" != f_d3_sig && "$policy" != m2_mix ]]; then
    echo "Usage: bash download_model.sh [f_d3_sig|m2_mix]" >&2
    exit 2
fi

verify() {
    printf '%s  %s\n' "$1" "$2" | sha256sum --check -
}

fetch_asset() (
    local tag=$1 dest=$2 sha=$3
    local file=${dest##*/} tmp
    if [[ -e "$dest" || -L "$dest" ]]; then
        verify "$sha" "$dest" || { echo "Unexpected $dest. Move it aside before retrying." >&2; exit 1; }
        exit 0
    fi

    tmp="$(mktemp -d "${dest%/*}/.download-XXXXXXXX")"
    trap 'rm -rf -- "$tmp"' EXIT
    if command -v gh >/dev/null && gh auth status --hostname github.com >/dev/null 2>&1; then
        gh release download "$tag" --repo "$repo" --pattern "$file" --dir "$tmp"
    else
        curl --fail --location --proto '=https' --retry 2 --output "$tmp/$file" \
            "https://github.com/$repo/releases/download/$tag/$file"
    fi
    verify "$sha" "$tmp/$file"
    chmod 600 "$tmp/$file"
    mv -nT -- "$tmp/$file" "$dest"
    if [[ -f "$tmp/$file" ]]; then verify "$sha" "$dest"; fi
    echo "Ready: $dest"
)

fetch_asset model-f-d3-sig-v1 runtime/model/model.safetensors \
    139194cae0a3b708b5151760e2447e4d648782071c76012909a758db2c5d8483

if [[ "$policy" == m2_mix ]]; then
    sha="$(awk '$2 == "m2_mix/memory.safetensors" {print $1}' m2_mix/sha256sums.txt)"
    [[ "$sha" =~ ^[0-9a-f]{64}$ ]] || { echo "Missing M2_mix checksum." >&2; exit 1; }
    fetch_asset model-m2-mix-v1 m2_mix/memory.safetensors "$sha"
fi
