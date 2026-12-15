#!/bin/sh
# Build a private TICO RAW decoder. Never replace an existing runtime.
set -eu
umask 077
out=${1:?Specify a new runtime directory}
test ! -e "$out" || { echo "Output already exists" >&2; exit 1; }
src=$(cd "$(dirname "$0")" && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
fetch() {
    if [ -n "${NIKON_SOURCE_CACHE:-}" ]; then
        cp "$NIKON_SOURCE_CACHE/$1" "$tmp/$1"
    else
        curl --proto '=https' --proto-redir '=https' --max-time 300 -fLsS "$2" -o "$tmp/$1"
    fi
    python3 -c 'import hashlib, pathlib, sys
if hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes()).hexdigest() != sys.argv[2]:
    raise SystemExit("Unexpected source checksum")' "$tmp/$1" "$3"
}
fetch ffmpeg-9.0.2.tar.xz https://ffmpeg.org/releases/ffmpeg-9.0.2.tar.xz \
    8c3850283eb25fa026482078a04051e0be17347b09ef81a0849bec15a96e002e
fetch tico.patch https://raw.githubusercontent.com/alperkaganavci/nikon-raw-playback/eb72650172d5b70c4a888c68ad8eeb655222d2cd/build/patches/ffmpeg-9.0.2-tico_raw.patch \
    72230926ceba969f5ba6e1702f35c4ffe6d443c9785f8e076bc4a2cf1d6e12b7
(
    cd "$tmp"
    tar -xf ffmpeg-9.0.2.tar.xz
    cd ffmpeg-9.0.2
    patch -p1 < ../tico.patch
    ./configure --disable-everything --disable-doc --disable-debug --disable-network \
        --disable-autodetect --disable-ffplay --disable-ffprobe --disable-avdevice --disable-x86asm --enable-ffmpeg \
        --enable-decoder=tico_raw --enable-demuxer=mov --enable-protocol=file,pipe \
        --enable-encoder=rawvideo --enable-muxer=rawvideo,null --enable-filter=scale,format
    make -j"${JOBS:-2}" ffmpeg
    ./ffmpeg -hide_banner -decoders | grep -q 'tico_raw'
)
mkdir "$out"
cp "$src/decode" "$out/decode"
cp "$tmp/ffmpeg-9.0.2/ffmpeg" "$out/nikon-ffmpeg"
cp "$tmp/ffmpeg-9.0.2/COPYING.LGPLv2.1" "$out/"
chmod 644 "$out/COPYING.LGPLv2.1"
chmod 755 "$out" "$out/decode" "$out/nikon-ffmpeg"
