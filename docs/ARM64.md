# ARM64 离线部署

v1.25.0 提供支持 amd64、arm64 的公共应用和媒体镜像。这里的轻量配置使用独立 Compose 项目、数据库和管理命令，适合 8 GB ARM NAS。请与通用安装分开目录及端口。启用该配置后，健康接口另外返回 `edition=arm-1`。仅更新通用版镜像不会更改驱动映射和模型服务。

## 硬件与资源

- 需要 64 位 Linux、Docker Engine、Compose v2 或更高版本、Python 3.10 或更高版本。建议至少预留 15 GB 安装空间，另留缩略图、备份及素材空间。
- 启动脚本读取主机内存。8 GiB 及以下默认用轻量档，任务、文件索引、人脸、描述升级、视觉推理各 1 路。高于 8 GiB 默认用标准档。保留 `.env` 中显式指定的工作线程数。更小内存设备未做完整验证。
- 轻量档（`NAS_AI_ARM_PROFILE=light`）使用单路索引时，照片遇到模型内存保护会保存进度，资源恢复后补做剩余步骤。没有 NPU 也能续跑。等待期间可先按已生成的标签或文字搜索，完整描述和向量就绪之前仍显示待处理。持续内存不足会延长等待时间。
- 本地模型网关一次加载一个模型，覆盖问答及图片描述、文本向量、重排和图文向量；同一模型复用，切换前先停止旧进程。语音服务单独管理。默认闲置 60 秒释放，健康探测不会加载模型。多种任务同时提交时可能排队。纯文字长资料会按可用上下文缩短旧对话及每份证据，保留编号，可能遗漏中间内容。
- 图片分类仅用 RK3588 系列 NPU，可信的候选标签同时写入元数据、全文和语义索引。人工描述优先。详细视觉描述、语音、问答与图文向量仍由 CPU 完成。旧照片需要重新索引才会添加分类。
- RKMPP 适用于兼容的 H.264 视频代理。运行失败时重用原始素材走软件编码。硬编采用不同的码率策略，文件大小与画质会有差异。系统更新后如需更新 FFmpeg，请先停服务并把旧的 `runtime/rkmpp` 移至备份目录。

## 准备

从仓库根目录执行。下载和构建可在兼容的 ARM64 联网主机完成，用 `docker save` 和 `docker load` 转移对应镜像。保留模型原始许可证。不要把宿主机驱动库、模型、配置密钥或用户数据放入对外发布包。

1. 在 `runtime/offline.zip` 放入现有 ARM64 图文离线包。文件清单和摘要见 [媒体模型清单](../deploy/embeddinggemma2-manifest.json)。把四份 Qwen GGUF 放入 `runtime/weights`，精确文件名和 SHA-256 见 [准备脚本](../scripts/prepare-arm-models.py)。脚本校验并从离线包补齐两份图文权重。
2. 将 [Whisper tiny](https://huggingface.co/Systran/faster-whisper-tiny) 的 model.bin、config.json、tokenizer.json 和词表实际文件放入 `runtime/whisper`。请从可信来源取得并自行验证语音权重，准备脚本只记录这些文件的摘要。运行用户需要能读取这些资源。
3. 使用 Docker 拉取应用、媒体和向量库镜像。另按下方命令构建语音服务，或用 `NAS_AI_ARM_SPEECH_IMAGE` 指向已核验、提供 faster-whisper、Flask 和 Waitress 的本机镜像。公开媒体镜像已包含按需模型网关。

```bash
docker pull ghcr.io/hongjiahao371-pixel/nas-ai-space:1.25.0
docker build -f Dockerfile.arm-speech -t nas-ai-space:arm-speech .
docker pull ghcr.io/hongjiahao371-pixel/nas-ai-space:1.25.0-media
docker pull qdrant/qdrant:v1.18.2-unprivileged
```

4. RK3588 或 RK3588C 可在联网时执行 `python3 scripts/prepare-rknn.py --download`，也可离线复制校验过的两个文件到 `runtime/rknn`。脚本使用[瑞芯微官方 MobileNet V1 样例](https://github.com/airockchip/rknn-toolkit2/tree/2c723177a94fac65cbc036d722907ddbc91980cf/rknpu2/examples/rknn_api_demo)，固定版本并核对摘要。要保留 CPU 路径可不准备这两个文件。系统需要已安装 RKNN 驱动与 `librknnrt.so`。RKMPP 自动尝试准备宿主机的 FFmpeg 及其依赖。硬件准备过程不修改宿主机设备权限。识别设备失败则不映射该设备。

## 从 ARM 预览版升级

在旧目录中先备份部署文件、.env、数据卷、模型和挂载关系。停止旧版后将同版源码解压至原目录，保留本机配置与运行数据。在 `.env` 中检查 `NAS_AI_ARM_APP_IMAGE` 和 `NAS_AI_ARM_MEDIA_IMAGE`，如指向旧镜像，请更新为上面的版本或去掉这两项覆盖。保留可用的语音镜像设置和已验证权重。

联网时可用 `sudo bash scripts/nas-ai-arm pull` 准备应用、索引、媒体和向量服务镜像。离线时先导入相同版本的镜像。启动命令只使用本机镜像。回退时一起还原旧版部署文件、配置和对应的镜像，重新启动前检查数据一致性。

## 首次启动与维护

```bash
sudo bash scripts/nas-ai-arm prepare
sudo bash scripts/nas-ai-arm up
sudo bash scripts/nas-ai-arm status
```

首次生成的 `.env` 只允许本机访问，端口为 8766。可用 SSH 隧道访问，完成首次管理员设置后再将 `NAS_AI_BIND` 改为 NAS 的局域网地址并重新运行 up。不要在尚未建立管理员时直接向他人开放，不建议把 HTTP 端口暴露到互联网。默认 `library` 作为只读来源；如需指定已有资料，请在 `.env` 设置 `NAS_LIBRARY_PATH` 为已授权的独立目录。上传、回收站、数据库与向量分别保存在 `uploads`、`recycle`、`data` 和 `vectors`。

可在 `.env` 中设置 `NAS_AI_ARM_PROFILE=auto|light|standard`，`NAS_AI_RKNN=off` 或 `NAS_AI_RKMPP=off`，以及 `ARM_MODEL_IDLE_SECONDS` 与 `ARM_MODEL_THREADS`。运行 up 时会重新检测主机、校验资源并生成 `runtime/arm-profile.json`。执行 `sudo bash scripts/nas-ai-arm stop` 可停止服务并保留文件。更换版本前，停服并在独立位置备份部署目录、权限及挂载关系，回退时按原配置恢复。

```bash
docker compose -f compose.arm.yml -f runtime/arm-profile.json exec -T app python -m app.services.rockchip
docker compose -f compose.arm.yml -f runtime/arm-profile.json exec -T models python3 -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8080/status').read().decode())"
```

应用日志的 `proxy_encode` 记录实际编码器，`npu_classify` 记录成功或降级。认证后的 `/api/system` 返回设备、内存档位和本次进程的分类计数。配置启用本身不能证明推理成功，需要在索引图片后检查计数与结果。
