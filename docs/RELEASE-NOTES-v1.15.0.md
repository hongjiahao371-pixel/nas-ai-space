# NAS AI Space v1.15.0

## 本版更新

- 可在原客户链接上修改下载、评论、可见字段和编辑权限。按交付版本限制旧预览及附件访问，支持带水印的 PDF 交付。
- 项目审阅支持画面区间批注、音频定位、批量关联剪辑原片和打印。项目素材支持标签管理及智能文件夹。
- 增加调色表搜索和色卡对比，改进 GoPro GPR、OBJ、源码和字幕预览。
- 内置网页采集扩展 0.8.2，支持逐项标签、提示词和上传记录。备份支持定时计划、位置选择和恢复点管理。

## 公开镜像

主应用和可选的媒体检索服务均提供 Linux AMD64 和 ARM64 镜像。Docker 会按主机架构选择对应版本。

```sh
docker pull ghcr.io/hongjiahao371-pixel/nas-ai-space:1.15.0
docker pull ghcr.io/hongjiahao371-pixel/nas-ai-space:1.15.0-media
```

## 安装与升级

新用户可使用[安装向导](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.15.0/README.md)。升级前请先备份并保留配置、数据和原有挂载目录。若在环境文件中手动固定了 `NAS_AI_APP_IMAGE` 或 `NAS_AI_MEDIA_IMAGE`，请同步更新为对应的新标签。媒体检索服务首次运行还需下载模型。

升级后从项目的「网页采集」下载扩展，在浏览器中重新加载。之前发出的客户链接继续使用原地址。已下载到对方设备的副本无法远程收回。

[验收范围及已知限制](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.15.0/docs/SEEK-ALIGNMENT.md) · [备份与恢复](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.15.0/docs/RECOVERY.md)
