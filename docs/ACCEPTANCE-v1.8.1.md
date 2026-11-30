# v1.8.1 模型启动兼容性验证

## 变更与原始故障

公共安装配置的 Ollama 和 AMD ROCm 镜像从 0.30.8 更新为稳定版 0.32.3，模型名称与权重保持。该版本包含 [上游修复 #17244](https://github.com/ollama/ollama/pull/17244)：使用 GCC 13 构建，解决旧工具链生成的 AMX 代码崩溃。保留 v1.8.0 的 [原始失败运行](https://github.com/hongjiahao371-pixel/nas-ai-space/actions/runs/46348847948)，未改动已发布的 v1.8.0 标签。

## 同机 AMX 对照

[专项运行 46361233783](https://github.com/hongjiahao371-pixel/nas-ai-space/actions/runs/46361233783) 在三个 Intel Xeon 6975P-C 运行器上分别顺序启动旧版和新版。每组使用相同模型摘要、2 CPU 配额、6 GiB 内存及全新临时模型卷。第四个运行器不支持 AMX，明确不计入覆盖。

- 三组旧版均在文字向量模型预热时发生段错误，接口返回 500；原始日志和失败结果保留。
- 三组新版均生成一个有限、非零的 1024 维向量，并对新生成的红色方块图片给出完整描述。
- 两种模型都记录到非零 AMX 模型缓冲区；没有强制普通 CPU 后端。仅有处理器 AMX 标志或回退到普通 CPU 不计为通过。
- 三组向量耗时为 1.480／1.494／1.504 秒，图片为 42.334／42.601／44.348 秒。它们只说明这组受限资源、合成样例和处理器上的实际推理，不代表其他 NAS 的速度或模型准确率。

首次候选检查已完成向量生成，但因 Ollama 将 AMX 缓冲区记入 `size_vram` 而被原 CPU 门禁拒绝。[该次失败](https://github.com/hongjiahao371-pixel/nas-ai-space/actions/runs/46360712079) 保留。现在同时核对实际模型／计算／缓存后端和报告内存：只有完整金额可由已记录的 AMX CPU 缓冲区解释时才接受；CUDA、Vulkan、ROCm 或未知后端仍拒绝。新增回归覆盖虚假零显存与不匹配金额。

## 双架构与 NAS

代码提交 `51852dba7372e6b745e33c9aba32d28377ff487b` 的 [CI 46361233793](https://github.com/hongjiahao371-pixel/nas-ai-space/actions/runs/46361233793) 全部通过：原生 Linux amd64／arm64 各 363 项测试、实际 Office／HEVC 预览、Gemma 向量与应用索引搜索、默认 Qwen CPU 向量与图片推理。运行报告保存实际 CPU、服务版本、镜像摘要和两种模型后端。

现有 Intel NAS 已升级应用和素材索引服务到 1.8.1；其独立 Intel 模型服务、原模型、14 个专用配置文件、挂载、用户、只读限制和资源保护配置保持。NAS 专用镜像 `nas-ai-space:1.8.1-intel-nas` 的摘要为 `sha256:a8f10ef0d559be5f501cba67ac922aec5ecd580c2db3107b9faaf569f02d1230`，运行代码仅变更应用版本号，79 个应用／采集文件与当前源码一致。该镜像内完整 361 项回归及随后新增门禁的 5 项定向检查通过，独立测试的资源门槛调整仅用于合成数据环境。

正式切换保留原数据库备份、源码、配置和旧镜像回退容器。17 个相关服务健康，原有其他 15 个容器保持相同身份。升级前后全部 67 张表的全部列与记录摘要一致，两个向量库的全部点、向量及属性摘要一致；完整性检查正常、外键错误 0。24 条原有查询全部完成，完整下载 252,260,984 字节，摘要 `74dd81cdac81b9f2661e3b8533ffb9f364b7005ff3213e4385c4e8830e950555` 与当前源文件及升级前一致。本次未演练数据库恢复或备份并行负载。

## 分发与边界

[v1.8.1 正式版](https://github.com/hongjiahao371-pixel/nas-ai-space/releases/tag/v1.8.1)已公开。主分支 CI `46362644793` 与发行流程 [46362819466](https://github.com/hongjiahao371-pixel/nas-ai-space/actions/runs/46362819466)全部通过，发行标签对应提交 `6ed0a0d89a09f75cbb66b22fee89aaceaa28b849`。发行流程再次对两个架构执行完整测试与真实模型／预览检查，并完整拉取已上传镜像核对其配置身份。

匿名下载的源码包全部 201 个文件与标签源码一致，SHA256 为 `e1f4c2b71241269a0a8f191d76654c7823b3862cf0eb0bd8c65f3688ce2583ae`。应用镜像 `1.8.1` 的公开索引为 `sha256:0d23faaf0ac8ed1d1e3144f7ae22c62e03dd8f55e6c2597bc6d716ab2d02ac4d`，素材镜像 `1.8.1-media` 为 `sha256:99b6bfcd52c7e96c091f1a571808a893f25ae32a781fea48c7736a19f273b4dc`，均包含 amd64 和 arm64。独立匿名检查完成清单、配置下载及全部镜像层的访问检查；四个平台镜像的配置摘要均与发行实际测试镜像一致。匿名检查没有重复下载全部镜像层正文。

NAS 专用镜像与公开通用镜像属于不同构建，不混同其验证结果。后续状态见 [最新进度](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/main/docs/PROGRESS.md)。

这次 AMX 结果限定于上述处理器和模型；其他 CPU 或 GPU 仍需对应硬件验证。AMD ROCm 版本同步不等于实际 GPU 验收。Safari 仍按用户决定跳过；Premiere 桌面导入、授权 BRAW／X-OCN／部分 RED 解码，以及其他已说明的浏览器和社媒边界继续见 [v1.8.0 验证记录](ACCEPTANCE-v1.8.0.md)。NAS 交换空间不足时仍按既定保护门槛等待，不为通过测试关闭保护。
