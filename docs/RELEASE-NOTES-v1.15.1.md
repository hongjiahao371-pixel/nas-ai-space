# NAS AI Space v1.15.1

## 本版更新

- 文档画面搜索支持 PDF、CDR、IDML、INDD 和三种 Office 格式，按文件合并命中页，支持分批索引和断点续跑。素材库与项目审阅都能翻页和按页查找相似画面。
- 项目可批量生成三档在线播放代理和两档 ProRes 剪辑代理。视频支持画质切换与续播，客户播放在云缓存超时时可回到原服务。
- 改进 DXF 透视视图、三维动画预览和剪辑标记核对，增加可选尼康原片解码工具。网页采集扩展 0.8.4 支持 X 和 Pinterest 原帖链接配合本机文件入库。

PDF 上限为 1 GB，画面检索最多覆盖前 10,000 页。CDR、IDML、INDD 原件最大 256 MB，转换上限 500 页。Office 原件最大 64 MB。复杂文档仍受字体、解压与转换资源限制。首次启用或升级后，已有文档将按索引策略重新处理，建议安排在空闲时段。

## 公开镜像

主应用和可选的媒体检索服务均提供 Linux AMD64 和 ARM64 镜像。Docker 会按主机架构选择对应版本。

```sh
docker pull ghcr.io/hongjiahao371-pixel/nas-ai-space:1.15.1
docker pull ghcr.io/hongjiahao371-pixel/nas-ai-space:1.15.1-media
```

## 安装与升级

新用户可使用[安装向导](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.15.1/README.md)。升级前请先备份并保留配置、数据和原有挂载目录。若在环境文件中手动固定了 `NAS_AI_APP_IMAGE` 或 `NAS_AI_MEDIA_IMAGE`，请同步更新为对应的新标签。媒体检索服务首次运行还需下载模型。

升级后从项目的「网页采集」下载扩展，在浏览器中重新加载。之前发出的客户链接继续使用原地址。已下载到对方设备的副本无法远程收回。

[逐页预览与实测](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.15.1/docs/ACCEPTANCE-document-pages.md) · [验收范围及已知限制](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.15.1/docs/SEEK-ALIGNMENT.md) · [备份与恢复](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.15.1/docs/RECOVERY.md)
