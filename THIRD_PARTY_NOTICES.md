# Third-party notices

NAS AI Space is licensed under Apache-2.0. The following components are
distributed with, downloaded by, or referenced by the project under their own
licenses. Those licenses continue to apply to the corresponding components.

## Files distributed in this repository

| Component | Location | License | Source |
|---|---|---|---|
| Three.js r180 | `app/static/vendor/three/` | MIT | https://github.com/mrdoob/three.js |
| fflate 0.8.2 | `app/static/vendor/three/fflate.module.js` | MIT | https://github.com/101arrowz/fflate |
| Botocore | Optional S3 cache client | Apache-2.0 | https://github.com/boto/botocore |
| OpenCV Zoo YuNet model | `models/face_detection_yunet_2023mar.onnx` | MIT | https://huggingface.co/opencv/face_detection_yunet |
| OpenCV Zoo SFace model | `models/face_recognition_sface_2021dec.onnx` | Apache-2.0 | https://huggingface.co/opencv/face_recognition_sface |

The model license texts are preserved in `models/LICENSE-YUNET` and
`models/LICENSE-SFACE`. Three.js source files retain their upstream license
headers; the upstream MIT license applies to the vendored files.

## Runtime components and models

The GoPro photo preview build uses [`gopro/gpr`](https://github.com/gopro/gpr) revision `446c736a38fb14f51343605c0780d347dc602f89`. The matching buildable source, build instructions, GoPro license, and Adobe DNG/XMP license notices are under [`third_party/gopro-gpr`](third_party/gopro-gpr/) and `/usr/local/share/nas-ai-space/gopro-gpr` in candidate images. The project does not redistribute the camera samples used for validation.

Standalone LUT reference previews use [OpenColorIO](https://github.com/AcademySoftwareFoundation/OpenColorIO) 2.6.0 (BSD-3-Clause). The Python distribution includes its license. The [upstream QA files](https://github.com/AcademySoftwareFoundation/OpenColorIO/tree/22dd9c4faa0d1b7cfb3d64d1a6e9cb454acc6cfd/tests/data/files) used for compatibility checks are not bundled with NAS AI Space.

The default Compose stack downloads or runs external components such as
Ollama, Qdrant and Speaches. It also downloads the models selected in `.env`
(by default Qwen3 Embedding, Qwen3-VL and faster-whisper). These artifacts are
not relicensed by NAS AI Space. Before redistribution or commercial use,
review the license and usage terms published by the exact image or model
version you select.

Changing a model name, image tag or hardware-specific runtime may change the
applicable third-party terms. Keep this notice and the corresponding upstream
license files when redistributing a combined image or appliance.

## Native export runtime dependencies

Native exports install python-docx 1.2.0 (MIT), python-pptx 1.0.2 (MIT), ReportLab 5.0.1 (BSD), lxml 6.1.3 (BSD) and XlsxWriter 3.2.9 (BSD). Package license notices remain in the installed distributions. Chinese PDF rendering uses the system WenQuanYi Zen Hei font when available; its font license remains in the OS package. These components retain their upstream licenses.

Office layout previews invoke the distribution's LibreOffice Writer, Calc and
Impress executables. LibreOffice is primarily MPL-2.0 with separately licensed
components. Its package-specific copyright, source and license notices remain
in `/usr/share/doc/libreoffice-*/copyright` in the application image.

## Compressed 3D and EPS previews

SVG previews use [resvg-py](https://github.com/baseplate-admin/resvg-py) (MIT).

The vendored Three.js r180 DRACOLoader (MIT) uses the Google Draco WASM decoder (Apache-2.0), served locally. Its license and upstream decoder notes are retained under `app/static/vendor/three/draco/`. No external decoder CDN is contacted. The OS Ghostscript package (AGPL-3.0-or-later) is used as a separate executable for EPS previews; its package copyright/source notices remain available in the installed Debian distribution.

### SQLite 3.51.3

应用镜像包含 SQLite 3.51.3（公有领域）。源码来自 [SQLite 官方固定版本](https://sqlite.org/2026/sqlite-amalgamation-3510300.zip)，构建脚本同时验证下载归档 SHA256 与官方公布的 sqlite3.c SHA3-256；校验失败即停止构建。该版本包含 [WAL-reset 修复](https://sqlite.org/releaselog/3_51_3.html)。构建工具不进入最终镜像。

## Additional Three.js r180 readers

PLYLoader, PCDLoader, XYZLoader, VTKLoader, AMFLoader, ColladaLoader,
MTLLoader, TGALoader, USDLoader and the USD parsers are vendored from the
[r180 source](https://github.com/mrdoob/three.js/tree/r180/examples/jsm/loaders)
under the existing MIT notice. Imports are redirected to local modules. Local
adaptations bound short VTK header reads, recognize VTP without an XML
declaration, explicitly reject the upstream USDC stub and track embedded
USDZ image URLs for disposal. No external decoder CDN is used.

## CAD / BIM previews

- occt-import-js 0.0.23 and its OCCT dependency retain LGPL-2.1 and the upstream OCCT exception. Original notices and complete corresponding wrapper / OCCT source with build scripts are distributed under `app/static/vendor/cad/`, including `occt-corresponding-source.tar.gz`. The JavaScript Embind invoker modifications are provided as `occt-csp-invoker.js` under LGPL-2.1-or-later. WASM is unmodified. Compatible replacement builds can be installed in the same directory; reverse engineering for debugging those modifications is permitted.
- web-ifc 0.0.81 is MPL-2.0. Unmodified JS / WASM, its license, and corresponding source archive `web-ifc-corresponding-source.tar.gz` are distributed in the same directory. Only the separate upstream test-fixture data corpus is omitted from that archive.
- rhino3dm 8.4.0 and dxf-parser 1.1.2 are MIT licensed. Their original licenses are retained. Rhino JavaScript dynamic-function bindings are adapted to closures / Reflect.construct; the readable adapter is included as `rhino-csp-invoker.js`. Rhino WASM is unmodified. In the dxf-parser SPLINE entity reader, the local case for DXF group 41 retains the ordered control-point weights as an array. Additional changes retain DIMENSION extrusion and text style names and provide an optional callback before storing each parsed block. The local parser also passes the header to entity handlers and allows a callback to read attributes directly following their INSERT. An optional OBJECTS section reader and layer handles support layout ownership and per-viewport layer visibility.
- Three.js r180 3DMLoader and EXRLoader retain the existing MIT license. Imports use local modules; 3DMLoader uses the application's loading manager for textures and rejects worker errors through its pending promises.

Exact upstream revisions, package integrity, source links, modifications and rebuild / replacement instructions are recorded in [`app/static/vendor/cad/README.md`](app/static/vendor/cad/README.md), `packages.json` and `source-pins.json`. All decoders are served from the application origin, without a CDN. These component licenses apply to their respective files and do not replace the application's Apache-2.0 license.

## DWG, Blender, USD and design document previews (v1.11)

- `@mlightcad/libredwg-web` 0.9.6 and LibreDWG are GPL-3.0-or-later. The decoder, license, complete corresponding source archive, build instructions and closure-only CSP adapter are distributed together in `app/static/vendor/cad/libredwg/`. The DWG conversion executes inside a disposable worker. WASM is unchanged; exact upstream revision and hashes are in `provenance.json`. Keep the GPL notices and corresponding source when distributing this component.
- `jsblender` 0.0.4 and `fzstd` 0.1.1 are MIT licensed. Their license texts and source revisions are retained in `app/static/vendor/blend/`. Local changes add bounded parsing and local imports. The application provides a separate legacy Blender mesh adapter. Embedded Python scripts, drivers, modifiers and external files are not executed.
- The Three.js 0.187.0 USD parsers and composer are MIT licensed and located in `app/static/vendor/usd/`. Imports use the local Three.js core. Changes fix packed inline double-vector values and bound file-controlled allocation sizes; provenance records the original source hashes. The older r180 USD reader remains part of the upstream vendor tree but is no longer the application entry point.
- `storytold/indd-utils` revision `368a72e486749bf9689857d6fdc85292ebe017aa` is MIT OR Apache-2.0. Original source, both license texts and the stable-Rust compatibility patch are distributed in `third_party/indd-utils/` and `/usr/local/share/nas-ai-space/indd-utils` in the image. It is compiled offline without Cargo dependencies and runs as a separate process.
- Scribus and libcdr-tools are distribution packages used as separate executables. Their GPL notices and component-specific copyright files remain under `/usr/share/doc/scribus*/copyright` and `/usr/share/doc/libcdr*/copyright`; their corresponding Debian source packages are available through the Debian source archive for the installed package versions. LibreOffice Draw is also installed under the existing LibreOffice component terms.

Design previews are compatibility renderings, not proprietary vendor runtimes. Originals are preserved; external linked content is removed before IDML layout rendering. These components retain their own licenses.

The CAD fill reader and geometry helpers in app/static/vendor/cad/dxf-hatch come from [dxf-viewer](https://github.com/vagran/dxf-viewer/tree/8faf151086e2e1d116edee3f08d300c1c29d3160) under MPL-2.0. Its license and modified source are distributed in that directory.

## Pillow ImageMath

The application builds the ImageMath extension from Pillow 13.0.0 with the [upstream fix](https://github.com/python-pillow/Pillow/commit/f1d7ae17507a9131ee5f7599dd045a6ef4d40e08). See the [included source and license](third_party/pillow-imagemath/).

## Optional Rockchip components

The ARM profile can use the device's existing Rockchip MPP, FFmpeg and RKNN runtime. Host libraries are prepared locally and are not included in the project image. The optional classifier and label list come from [Rockchip's RKNN Toolkit2 repository](https://github.com/airockchip/rknn-toolkit2/tree/2c723177a94fac65cbc036d722907ddbc91980cf) and are retrieved only on request. See [ARM64 deployment](docs/ARM64.md) for the exact sources and local mounting procedure. Review the original model, dataset and runtime terms before redistribution.
