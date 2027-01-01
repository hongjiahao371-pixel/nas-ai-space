# 候选包组件核对

本页用于提交前检查。应用内展示的声明在 [THIRD_PARTY.md](THIRD_PARTY.md)。[绿联上架审核要点](https://developer.ugnas.com/cn/doc/review/app-review/audit-key-points)将软件权属、开源许可、第三方组件披露分别列入审核。组件清单只处理其中的文件与来源核对。

## 构建和实包检查

1. 在仓库根目录运行 `python3 -B -m unittest upk.test_store_notices`。打包流程在应用镜像内放入九份许可证、两份说明和一份架构清单。许可原文位于 [licenses](licenses/)、[应用根目录](../../LICENSE) 和 [OpenCV 模型目录](../../models/)。
2. 两个架构分别运行常规 UPK 完整性检查，再运行下方命令。把 `$UPK` 换为对应包的绝对路径。若在打包机检查镜像，可传入含 `app.tar`、`models.tar` 和 `vectors.tar` 的目录，并另行核对包内镜像摘要与打包输入的一致性。

```sh
python3 -B upk/store/notices_audit.py "$UPK" --arch amd64 > notices-amd64.json
python3 -B upk/store/notices_audit.py "$UPK_ARM" --arch arm64 > notices-arm64.json
```

3. 归档检查不启动容器、不解包到磁盘、不访问网络。每个架构核对 16 份模型与配套文件、1 份对应架构的原生运行时、12 份说明及许可材料，以及 5 份已知源码归档。扫描实际层中仍然分发的旧文件，检查分类器、标签、OpenVINO、额外模型和缺失的声明。传入 `--summary` 可精简输出。发现不符时命令以非零状态结束。
4. 保留完整结果。系统软件包来自镜像各自的 dpkg 状态，单独解包的 OCR 组件以 `manifest.overlay_packages` 为准。Python 组件按镜像内的 dist-info 记录。清单不能覆盖没有元数据的全部静态链接依赖。遇到依赖升级时，先核对原作者声明、许可证、来源版本及本地改动，再更新摘要。不得仅根据同名文件或版本宣称已有许可。

## 仍需在公开分发前完成的核对

- 视觉投影器的摘要与 [ggml-org 转换仓库](https://huggingface.co/ggml-org/Qwen3-VL-2B-Instruct-GGUF/tree/ea6a11058182570be6436b9a2e4ee7f7b49f908d) 相符。其模型卡指向 [Qwen 原始模型](https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct)。基础模型标注 Apache-2.0，转换仓库没有独立的许可标注。记录转制品适用许可及依据，或改用条款清晰的版本并重建底层镜像、复测视觉识别。不能直接沿用[另一份量化包](https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct-GGUF/tree/52d6c8ffea26cc873ac5ad116f8631268d7eb503)的文件证明。
- 按各镜像的实包清单逐项核对需提供源码的二进制和依赖。尤其关注 Ghostscript、Scribus、FFmpeg、Poppler、LibreOffice 等组件。清单中的 lookup 是检索入口，须确认对应版本实际可得，并保留所需的补丁、构建材料和适用的交付记录。请按具体版本和分发方式核对适用条款，例如 [GPLv3 第 6 节](https://spdx.org/licenses/GPL-3.0-only.html)、[AGPLv3 第 6 节](https://spdx.org/licenses/AGPL-3.0-only.html)和 [Apache 2.0 第 4 节](https://www.apache.org/licenses/LICENSE-2.0)。查到上游仓库不代表已完成对接收者的源码交付。
- 清单中的 `pending_reviews` 记录上述未决事项。归档比对通过不代表权属、专利、销售地区或商店审核结果。分别归档软件著作权、运营者授权、第三方组件许可和代码交付材料。

## 视觉投影器复验

两套构建使用同一份 [ggml-org 转换文件](https://huggingface.co/ggml-org/Qwen3-VL-2B-Instruct-GGUF/tree/ea6a11058182570be6436b9a2e4ee7f7b49f908d)。与 [Qwen 官方 GGUF](https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct-GGUF/tree/52d6c8ffea26cc873ac5ad116f8631268d7eb503) 同规格文件逐项比对，两个 GGUF 文件的内嵌许可均为 Apache-2.0，316 个张量、布局及数据段的 SHA-256 一致。头部存在差异，完整文件摘要不同。保留了[两份实测结果](projector-evidence.json)，对各原文件执行 `python3.11 upk/store/projector_evidence.py "$FILE"` 可复核。模型页缺少独立声明的提示仍保留，提交方需要核实权属和具体使用方式。

## 语音组件与源码

候选包移除了重复的 PyAV 编解码运行库。使用新的系统 FFmpeg 音频适配器，检查打包前的原始音频层、faster-whisper 依赖声明和 RECORD，再核对所有归档层。详见[对应源码清单与局限](sources/README.md)。系统 FFmpeg 仍包含独立许可组件，需要保留分发说明与对应源码。
