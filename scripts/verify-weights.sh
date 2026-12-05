#!/bin/sh
# Runs as an init container before the model server starts (see
# overlays/weights/verify.yaml). It refuses to let the pod start unless the
# file it is about to load is listed in the release manifest with the same
# checksum, and the name the server will report is the name of that file.
#
#   MODEL_FILE    the path the server will load, for example /models/x.gguf
#   CLAIMED_NAME  what the server will call itself on every stamped answer
file=$(basename "$MODEL_FILE")
want=$(awk -v f="$file" '$1=="file:" && $2==f {hit=1} hit && $1=="sha256:" {print $2; exit}' /release/manifest.yaml)
got=$(sha256sum "$MODEL_FILE" | cut -d" " -f1)

echo "file to load:   $file"
echo "name it claims: $CLAIMED_NAME"
echo "manifest says:  ${want:-this file is not in the release manifest}"
echo "on disk:        $got"

if [ -z "$want" ] || [ "$want" != "$got" ]; then
  echo "REFUSED: the checksum does not match the release manifest"
  exit 1
fi
if [ "$CLAIMED_NAME" != "${file%.gguf}" ]; then
  echo "REFUSED: the server would call itself $CLAIMED_NAME, and this file is ${file%.gguf}"
  exit 1
fi
echo "ok: these are the weights the release names"
