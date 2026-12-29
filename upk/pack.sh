#!/usr/bin/env bash
# Linux only. Each invocation uses a fresh output directory outside the source tree.
set -euo pipefail
umask 022
here=$(cd "$(dirname "$0")" && pwd -P)
inputs=$(realpath "${1:?input directory}")
out=$(realpath -m "${2:?new staging directory}")
arch=${3:?arm64 or amd64}
build=${4:?positive build number}
case "$arch" in amd64|arm64) ;; *) exit 64;; esac
[[ $build =~ ^[1-9][0-9]{0,3}$ ]] || exit 64
[[ $(uname -s) == Linux && ! -e $out && ! -L $out ]] || exit 65
cli=$(command -v "${UGCLI:-ugcli}")
cli=$(realpath "$cli")
mkdir -m 700 "$out"
cp -R "$here/ugos/." "$out/"
sed -i "s/^support_arch: .*/support_arch: [$arch]/" "$out/project.yaml"
chmod -R a+rX "$out"
python3 -Bu "$here/overlay.py" "$inputs" "$out" "$arch"
cd "$out"
"$cli" check --path .
"$cli" pack --arch "$arch" --build "$build"
appversion=$(sed -n 's/^version: //p' project.yaml)
printf -v version '%s.%04d' "$appversion" "$build"
pkg="${arch}_nasync_com.jvsheng.nasaispace_${version}.upk"
python3 -B "$here/verify_package.py" "build_dir/pkgs/upk/$pkg" --arch "$arch" --version "$version" --images "rootfs_$arch/images" > "$out/verified.json"
cd build_dir/pkgs/upk
sha256sum "$pkg" | tee "$pkg.sha256"
