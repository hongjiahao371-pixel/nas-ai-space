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
