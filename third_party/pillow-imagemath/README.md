# Pillow 13.0.0 ImageMath extension

This directory contains the source and five local headers needed to rebuild
`PIL._imagingmath` for the Pillow 13.0.0 wheel. The other Pillow modules
continue to come from that wheel.

## Provenance

- [Pillow 13.0.0 source distribution on PyPI](https://pypi.org/project/pillow/13.0.0/#files)
  · `pillow-13.0.0.tar.gz` SHA-256
  `cdcd1ba258178f7356d74170c9a81ba4eab6a5d55748bc402a5a2a6fe6be3510`
- `src/_imagingmath.c` in that archive has SHA-256
  `ec159e5f604c49120db05879aecb50bf18e69a9ec71e1d765fb2315cfe5712a9`.
  We applied only the change to that file from
  [Pillow commit f1d7ae17507a9131ee5f7599dd045a6ef4d40e08](https://github.com/python-pillow/Pillow/commit/f1d7ae17507a9131ee5f7599dd045a6ef4d40e08)
  to fix integer division and remainder overflow. The patch applies without
  offsets or fuzz. The resulting file has SHA-256
  `d697d3af7939a965bd9d1d8778b4e5a65d9393cbaa9b74f8146e1f6a3de7d1dc`.
- All files in `src/libImaging` and the Pillow license are byte-for-byte
  copies from the source distribution. The upstream commit also contains
  other changes since 13.0.0 in its full source tree, so use the single
  file diff to reproduce this backport.

## Build

Run from this directory on Linux with a C compiler and the headers for
the same Python interpreter used by the wheel. Build for the target CPU.

```sh
include=$(python -c 'import sysconfig; print(sysconfig.get_path("include"))')
cc -shared -fPIC -O2 -I"$include" -Isrc src/_imagingmath.c -o _imagingmath.so -lm
```

When installing, replace the existing extension at its exact wheel path,
including its Python ABI suffix. Retire this backport when the pinned wheel
includes the upstream change.

## Licenses

- Pillow uses the [MIT-CMU license](LICENSE).
- `src/libImaging/Arrow.h` includes Apache Arrow C Data Interface definitions.
  The header retains the Apache Software Foundation notice and Pillow's
  description of its modifications. See [Apache License 2.0](LICENSE-APACHE).
