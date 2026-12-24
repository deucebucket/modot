#!/bin/sh
# Cuts Godot's source down before building. Usage: engine/cut.sh <godot source> <player|importer|template>
set -e
patch=$(cd "$(dirname "$0")" && pwd)/no-editor.patch
cd "$1"
git apply "$patch"
if [ "$2" = importer ]; then
  # The editor carries its interface and all of its help in dozens of languages. Nobody will read them here.
  find editor/translations doc/translations -name '*.po' -delete
  rm -f doc/classes/*.xml
fi
