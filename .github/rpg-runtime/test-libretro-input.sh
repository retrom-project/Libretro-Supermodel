#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
mkdir -p "$root/.retrom-build"
work=$(mktemp -d "$root/.retrom-build/input-test.XXXXXX")
trap 'rm -rf "$work"' EXIT
"${CXX:-c++}" -std=c++17 -O1 -ffunction-sections -fdata-sections \
  -I"$root/Src" -I"$root/Src/OSD/libretro" \
  -I"$root/Src/OSD/libretro/libretro-common/include" \
  "$root/.github/rpg-runtime/test-libretro-input.cpp" \
  "$root/Src/OSD/libretro/CLibretroInputSystem.cpp" \
  "$root/Src/Inputs/InputSystem.cpp" "$root/Src/Inputs/InputSource.cpp" \
  "$root/Src/Inputs/MultiInputSource.cpp" "$root/Src/Util/NewConfig.cpp" \
  "$root/Src/OSD/Logger.cpp" -Wl,--gc-sections -o "$work/test-input"
"$work/test-input"
