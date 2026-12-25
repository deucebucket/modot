#!/bin/bash
# Builds one part of the trimmed Godot. Usage: engine/build.sh <player|player3d|importer|template|template3d> <scons platform options>
# Leaves the program and Godot's licenses in out/. Needs a compiler, git, and `pip install scons zstandard`.
set -euo pipefail
version=4.8-stable
commit=6b1d9928daae3867beddb1110a99468b4b09cf34
here=$(cd "$(dirname "$0")" && pwd)
what=$1
shift
finished=""  # the templates run finished games, for the people who play them
case "$what" in template*) finished=yes ;; esac
windows=""
case "$(uname -s)" in MINGW* | MSYS*) windows=yes ;; esac

if [ ! -d source ]; then
  git -c core.autocrlf=false clone -q --depth 1 --branch "$version" https://github.com/godotengine/godot source
  [ "$(git -C source rev-parse HEAD)" = "$commit" ] || { echo "Godot $version is not the commit it should be"; exit 1; }
  "$here/cut.sh" source "$what"
  # Draws through Direct3D or Metal where the graphics driver has no usable OpenGL. The importer never draws.
  if [ "$what" != importer ] && [ "$(uname -s)" != Linux ]; then
    (cd source && python misc/scripts/install_angle.py)
  fi
fi
options=$(cat "$here/common.txt" "$here/$what.txt" | tr -d '\r')
# 3D draws with the game's own renderer: Forward+ and Mobile through Vulkan, and through Metal on macOS, which
# needs no Vulkan SDK there. Without a usable graphics driver, Godot falls back to OpenGL by itself.
case "$what" in *3d) if [ "$(uname -s)" = Darwin ]; then options="$options vulkan=no metal=yes"; fi ;; esac
# ANGLE needs the ASTC texture decoder that Godot builds for itself.
if [ "$what" != importer ] && [ "$(uname -s)" != Linux ]; then options="$options module_astcenc_enabled=yes"; fi
# Players of a finished game get no console window. Agents need one, to read errors.
if [ -n "$windows" ] && [ -z "$finished" ]; then options="$options windows_subsystem=console"; fi
(cd source && scons "$@" progress=no $options && ls -l bin)

rm -rf out
mkdir out
suffix=${windows:+.exe}
name=modot-$what
if [ -n "$finished" ]; then name=game; fi
built=$(find source/bin -maxdepth 1 -type f -name "godot*$suffix" ! -name "*console*" ! -name "*.lib" ! -name "*.exp" ! -name "*.pdb" | head -1)
cp "$built" "out/$name$suffix"
chmod +x "out/$name$suffix"
if [ -z "$windows" ]; then strip "out/$name"; fi
if [ "$(uname -s)" = Darwin ]; then codesign --force -s - "out/$name"; fi
cp source/LICENSE.txt out/GODOT_LICENSE.txt
cp source/COPYRIGHT.txt out/GODOT_COPYRIGHT.txt
ls -l out
