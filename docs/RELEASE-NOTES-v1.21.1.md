# NAS AI Space v1.21.1

v1.21.0 在发布镜像前因依赖检查中止。请直接使用 v1.21.1。应用镜像在 Pillow 13.0.0 上编译并安装了 [上游 ImageMath 修复](https://github.com/python-pillow/Pillow/commit/f1d7ae17507a9131ee5f7599dd045a6ef4d40e08)，对应 [CVE-2026-137940](https://github.com/python-pillow/Pillow/security/advisories/GHSA-rr9w-vmjp-9cg9)。仅扫描版本号的工具仍可能报告此条。直接在 Python 虚拟环境运行源码时，请按 [开发说明](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.21.1/CONTRIBUTING.md) 安装修复。

## 开始使用与整理素材

- 首次登录时确认安装时选定的目录，可选择部分子目录、跨页搜索和跳过首扫。部分目录导入失败时可只重试失败项。
- 首屏优先加载可见缩略图，相同请求合并处理，索引时复用图片与视频画面。无需重建已有索引。
- 素材库、搜索和项目页可单独移除筛选条件，窄屏可连续调整多项。项目内用 Shift 成段勾选。
- 管理员可选中项目文件夹，确认后从本机直传原件。需配置同一位置的可写维护挂载并支持硬链接。重名文件不会被覆盖。修复并发扫描可能误判新入库文件丢失的问题。

## 协作与交付

- 支持从索引中选择与相机原片同目录同名的 MP4 或 MOV，确认后用于审阅。配对不提供新的原生解码器。
- 可测试私有 S3 兼容存储的写入、读取和匿名访问限制，并调整分享的缓存容量。
- 新版剪辑辅助工具可离线核对 XML、FCPXML 和 EDL 的标记与时间码。网页采集扩展 0.8.7 可用本机原件批量补传明确失败的项目。

## 升级

升级前先保存工作并备份数据，保留原有配置和数据卷。启用媒体检索时一并更新媒体镜像。使用采集扩展的用户请从「网页采集」重新下载并加载 0.8.7。

```sh
docker pull ghcr.io/hongjiahao371-pixel/nas-ai-space:1.21.1
docker pull ghcr.io/hongjiahao371-pixel/nas-ai-space:1.21.1-media
```

[使用说明](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.21.1/docs/GETTING-STARTED.md) · [隔离测试与首屏测速](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.21.1/docs/ACCEPTANCE-ux-121.md) · [备份与恢复](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.21.1/docs/RECOVERY.md)
