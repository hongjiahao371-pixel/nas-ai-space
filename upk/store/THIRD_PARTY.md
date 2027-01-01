# NAS AI Space · 绿联应用中心候选包第三方声明

本说明适用于去掉硬件分类组件的离线候选包。NAS AI Space 使用 Apache-2.0。各组件保留自己的版权及许可。文中名称用于识别上游项目。请同时查阅本目录的 `manifest.json`（架构、来源版本和 SHA-256）、`THIRD_PARTY_NOTICES.md`（应用通用组件及本地修改）及各份许可证。

## 语音解码组件变更

此包使用修改过的 faster-whisper 1.2.1。上游 MIT 许可与版权说明保留在 LICENSE-FASTER-WHISPER。NAS AI Space 于 2027-01-01 将 audio.py 改为调用系统 FFmpeg 的独立实现，移除 PyAV 依赖并更新安装记录。修改代码见 [local_audio.py](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/main/upk/store/local_audio.py)。系统 FFmpeg 的许可和对应源码需单独遵守。

## 本机推理和检索

| 组件 | 用途及文件来源 | 许可文件或核验情况 |
| --- | --- | --- |
| Qwen3-VL-2B-Instruct | [Unsloth 的 Q4_K_M 量化权重](https://huggingface.co/unsloth/Qwen3-VL-2B-Instruct-GGUF/tree/8dcb98e52a1d1d02dce9249e5ab15bae8121c666) 用于图像描述 | Apache-2.0，见 LICENSE |
| 视觉投影器 | [ggml-org 的 Q8_0 投影器](https://huggingface.co/ggml-org/Qwen3-VL-2B-Instruct-GGUF/tree/ea6a11058182570be6436b9a2e4ee7f7b49f908d) | [基础模型](https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct) 标注 Apache-2.0。转换仓库未单列授权，仍需核对转换文件的再分发依据。 |
| Qwen3-Embedding-0.6B、Qwen3-0.6B | [文本嵌入](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF)、[文本生成](https://huggingface.co/Qwen/Qwen3-0.6B-GGUF)，Qwen 发布的 Q8_0 格式 | Apache-2.0，见 LICENSE |
| EmbeddingGemma 2 | [ggml-org 的两份 Q8_0 文件](https://huggingface.co/ggml-org/embeddinggemma-2-GGUF/tree/bfcd298762cc34d0357ece5ebdd31791a3a374d8) 用于图文检索 | [Google 模型卡](https://huggingface.co/google/embeddinggemma-2) 和转换仓库均标注 Apache-2.0，见 LICENSE |
| llama.cpp | [ggml b11480](https://github.com/ggml-org/llama.cpp/releases/tag/b11480) 的本机推理程序 | MIT，见 LICENSE-LLAMA |
| Whisper tiny、faster-whisper | [SYSTRAN 的 CTranslate2 转换版](https://huggingface.co/Systran/faster-whisper-tiny/tree/d90ca5fe260221311c53c58e660288d3deb8d356)，包含语音权重、配置、分词器与词表 | MIT，见 LICENSE-WHISPER 和 LICENSE-FASTER-WHISPER |
| Silero VAD、ONNX Runtime | 语音活动检测与模型运行库。ONNX Runtime 自带三个演示模型 | MIT，见 LICENSE-SILERO 和 LICENSE-ONNXRUNTIME |
| YuNet、SFace | OpenCV Zoo 的 [检测](https://huggingface.co/opencv/face_detection_yunet) 和 [识别](https://huggingface.co/opencv/face_recognition_sface) 权重 | 分别为 MIT、Apache-2.0，见 LICENSE-YUNET 和 LICENSE-SFACE。模型许可与处理人物资料所需的授权是两件事。 |
| Qdrant | [Qdrant v1.18.2](https://github.com/qdrant/qdrant/tree/v1.18.2) 向量检索 | Apache-2.0，见 LICENSE-QDRANT |

上游提供的模型文件按其原有字节打包。应用层通过自有网关调度推理。候选包不含额外的 MobileNet 分类模型、ImageNet 标签和 OpenVINO Python 包，不从主机挂载 RKNN 运行库。通用声明中的可选下载项只适用于相应部署方式。

## 文档、媒体和其他组件

- 随应用发布的浏览器查看器、适配代码、许可与源码归档在工作台镜像的 `/app/app/static/vendor/`，包括 `cad/` 下的 OCCT、web-ifc 和 LibreDWG。GPR、INDD 等组件的源码与构建说明在 `/usr/local/share/nas-ai-space/`。通用声明和[仓库](https://github.com/hongjiahao371-pixel/nas-ai-space)列出了来源与修改说明。
- 工作台使用 Tesseract 和英、简中、方向识别数据。Debian 和 Ubuntu 软件包的版权说明通常位于各镜像的 `/usr/share/doc/<包名>/copyright`。单独解包的 OCR 依赖见 `manifest.json` 的 `overlay_packages`。语音 Python 库的元数据和许可文件位于 `/opt/speechlibs/*.dist-info/`，工作台依赖见 `/app/requirements.lock.txt` 及已安装包的元数据。
- FFmpeg、Ghostscript、Scribus、Poppler、LibreOffice 等工具保留各自及其依赖的条款。核查上游源码可使用 [Debian 源码库](https://sources.debian.org/)及 [Ubuntu 源码库](https://launchpad.net/ubuntu)。对外分发前应核对实际二进制对应的源码、补丁、构建说明及接收者取得源码的有效途径。仅列出上游主页不足以完成这项核对。

## Offline distribution notes

This candidate includes the third-party models and runtimes listed above. Their original licenses apply. The adjacent manifest identifies the files, upstream references and architecture. The visual projector needs separate provenance review. Confirm source delivery for the shipped operating system and media components before distribution. The bundled acknowledgments and license texts are available offline in the application image under `/usr/local/share/nas-ai-space/notices/`.
