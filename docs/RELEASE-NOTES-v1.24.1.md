# NAS AI Space v1.24.1

本次修复部分 Intel 核显在缩放后无法生成代理的问题。Quick Sync 优先使用低功耗 H.264 码率模式，并保留传统 QSV 与软件回退。

应用和媒体镜像均覆盖 Linux x86-64 和 ARM64。Docker 会选择对应架构。

- 8 GB ARM NAS 可使用独立轻量配置，限制并行任务数。模型按需加载，默认空闲 60 秒释放。首次请求及切换模型需要等候。
- 兼容的 RK3588 系列可以用 RKMPP 生成 H.264 代理，编码失败时自动尝试软件编码。
- RKNN 图片分类结果可按中英文搜索，保留人工描述。已有素材需要重新索引。详细描述、问答、向量和语音在 ARM 轻量配置下仍由 CPU 处理。
- x86-64 应用镜像增加 Intel 媒体驱动，硬件加速仍取决于设备类型、驱动和容器权限。

## 安装与升级

```sh
docker pull ghcr.io/hongjiahao371-pixel/nas-ai-space:1.24.1
docker pull ghcr.io/hongjiahao371-pixel/nas-ai-space:1.24.1-media
```

请先备份并保留原有目录和配置。通用版沿用原升级方式。独立 ARM 版需同时更新 Compose 和媒体镜像，另行准备权重、语音服务与硬件运行库。原型版的本地镜像覆盖设置请同步更新。网页采集扩展仍为 0.8.8。

[ARM 部署与升级](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.24.1/docs/ARM64.md) · [通用版使用说明](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.24.1/docs/GETTING-STARTED.md) · [备份恢复](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.24.1/docs/RECOVERY.md)
