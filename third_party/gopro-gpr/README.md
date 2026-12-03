# GoPro GPR preview decoder

This directory packages the buildable source for `gpr_tools` from
[`gopro/gpr` at `446c736a38fb14f51343605c0780d347dc602f89`](https://github.com/gopro/gpr/tree/446c736a38fb14f51343605c0780d347dc602f89).
No camera samples, compiled binaries or Git history are included. Reproduce `source.tar.gz` from that checkout:

```sh
git archive --format=tar.gz --prefix=gpr/ 446c736a38fb14f51343605c0780d347dc602f89 \
  CMakeLists.txt source LICENSE.txt LICENSE-APACHE LICENSE-MIT AUTHORS.md > source.tar.gz
sha256sum -c SHA256SUMS
```

`build.sh /path/to/gpr_tools` verifies the archive before compiling a static binary with CMake, a C/C++ compiler and Make on Linux. `compiler-endian.h` provides the DNG SDK with the compiler-reported byte order (needed with GCC on AArch64). Upstream source files are unchanged. GoPro's license text and the Adobe DNG/XMP notices are included beside the archive; additional notices are retained in the source files.

The app renders from the sensor image via a private intermediate DNG; it does not extract the camera's embedded JPEG. See the [scope and real-sample acceptance checks](../../docs/ACCEPTANCE-gopro-gpr.md).
