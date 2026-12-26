# NAS AI Space v1.22.1

- 缩略图截断后自动重建。优化大幅 PNG 缩放和 MP4、MOV、M4V 小封面生成。黑场或快速取帧失败时尝试重新取帧。具体耗时取决于文件和 NAS 负载。
- 客户链接二维码生成后会在本机尝试识读，遇到难以识别的图案时自动更换编码参数。改进多页设计文档的水印和旋转页面处理。
- 管理员可从「运维与备份 → 运行记录」查看近 7 天的任务、内存、磁盘和缩略图统计，导出本地诊断数据。
- 支持识别同目录代理、Sony XDROOT 配套目录和 RED 同段审阅视频。已知帧数或时间码冲突时提示核对。兼容元数据不完整的旧库。仍需可播放的配套视频。
- 审阅导出窗口支持在浏览器内比较 Resolve 标记 EDL、Premiere XML 和 FCPXML。请分别选择原导出文件和剪辑软件重新导出的同格式文件。
- 采集扩展 0.8.8 遇到登录提示会暂停。返回原页面、完成登录后可手动重查，切换作品时清理旧选择。

本版将 pypdf 升级到 [7.2.0](https://pypi.org/project/pypdf/7.2.0/)。v1.22.0 在依赖检查阶段停止，没有发布镜像。

## 安装与升级

升级前保存工作并备份。保留原有配置、数据卷和资料来源挂载。启用多模态检索的设备请同时更新媒体镜像。已安装浏览器扩展的用户需要从项目的「网页采集」重新下载和加载新版。

```sh
docker pull ghcr.io/hongjiahao371-pixel/nas-ai-space:1.22.1
docker pull ghcr.io/hongjiahao371-pixel/nas-ai-space:1.22.1-media
```

[使用说明](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.22.1/docs/GETTING-STARTED.md) · [逐项实测与限制](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.22.1/docs/ACCEPTANCE-reliability-122.md) · [备份与恢复](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.22.1/docs/RECOVERY.md)
