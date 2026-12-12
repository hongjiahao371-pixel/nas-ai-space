#!/bin/sh
set -eu

target=$1
vendor_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
workdir=$(mktemp -d)
trap 'rm -rf "$workdir"' EXIT
(cd "$vendor_dir" && sha256sum -c SHA256SUMS)
tar -xzf "$vendor_dir/source.tar.gz" -C "$workdir"
cmake -S "$workdir/gpr" -B "$workdir/build" -DCMAKE_BUILD_TYPE=Release \
    "-DCMAKE_CXX_FLAGS=-include \"$vendor_dir/compiler-endian.h\"" \
    -DCMAKE_CXX_STANDARD=14 -DCMAKE_POLICY_VERSION_MINIMUM=3.5 -DCMAKE_EXE_LINKER_FLAGS=-static
cmake --build "$workdir/build" --target gpr_tools --parallel 2
install -m 755 "$workdir/build/source/app/gpr_tools/gpr_tools" "$target"
strip "$target"
