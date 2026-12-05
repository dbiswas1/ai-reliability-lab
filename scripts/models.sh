#!/bin/sh
# Download the two model files named in release/manifest.yaml, if they are not
# already here, and check each against the SHA-256 in the manifest.
# No account or key is needed. About 1.3 GB in total.
set -eu
cd "$(dirname "$0")/.."
mkdir -p models

fetch() {  # name-in-manifest
  file=$(awk -v s="$1:" '$1==s{f=1} f&&$1=="file:"{print $2; exit}' release/manifest.yaml)
  sha=$(awk -v s="$1:" '$1==s{f=1} f&&$1=="sha256:"{print $2; exit}' release/manifest.yaml)
  src=$(awk -v s="$1:" '$1==s{f=1} f&&$1=="source:"{print $2; exit}' release/manifest.yaml)
  rev=$(awk -v s="$1:" '$1==s{f=1} f&&$1=="revision:"{print $2; exit}' release/manifest.yaml)
  if [ ! -f "models/$file" ]; then
    echo "downloading $file"
    curl -fL --progress-bar -o "models/$file.part" "$src/resolve/$rev/$file"
    mv "models/$file.part" "models/$file"
  fi
  got=$(openssl dgst -sha256 "models/$file" | awk '{print $NF}')
  if [ "$got" != "$sha" ]; then
    echo "checksum mismatch for $file" >&2
    echo "  manifest: $sha" >&2
    echo "  file:     $got" >&2
    exit 1
  fi
  echo "ok  $file  sha256 matches the release manifest"
}

if [ "${1:-}" = "alt" ]; then
  fetch model_alt        # the less compressed file, about 2 GB more
else
  fetch model
  fetch embedding_model
fi
