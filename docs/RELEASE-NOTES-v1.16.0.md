# NAS AI Space v1.16.0

## 本版更新

- 客户选片按链接保留最新评级，支持分页、筛选、导出 Excel。项目支持星级区间、排序和智能文件夹。
- 资产水印支持独立 PNG、文字、位置和宽度设置，可将模板应用到新旧分享。关闭文件水印会同时关闭下载权限。
- 剪辑代理支持分版本打包下载，管理员可确认写入可写原片目录，遇到冲突保留已有文件。
- 管理员可跨页管理项目的 AI 索引范围、重建单个项目的素材索引。安装向导新增从 NAS 文件夹校验并导入素材检索模型。

原有客户链接保持原地址。此前未记录来源的评级无法按链接回填。多个访客共用一条链接时，每个素材保留最后一次提交的结果。批量下载只包含已就绪的当前版本。

## 公开镜像

主应用和可选的媒体检索服务均提供 Linux AMD64 和 ARM64 镜像。Docker 会按主机架构选择对应版本。

```sh
docker pull ghcr.io/hongjiahao371-pixel/nas-ai-space:1.16.0
docker pull ghcr.io/hongjiahao371-pixel/nas-ai-space:1.16.0-media
```

## 安装与升级

新用户可使用[安装向导](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.16.0/README.md)。升级前请先备份并保留配置、数据和原有挂载目录。若在环境文件中手动固定了 `NAS_AI_APP_IMAGE` 或 `NAS_AI_MEDIA_IMAGE`，请同步更新为对应的新标签。完整素材检索可自动下载模型，或在向导中导入本版本指定的两个 GGUF 和 Linux 运行包。容器镜像、其他模型仍需单独准备。

[新功能操作与实测](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.16.0/docs/ACCEPTANCE-delivery-index-scope.md) · [验收范围及已知限制](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.16.0/docs/SEEK-ALIGNMENT.md) · [备份与恢复](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.16.0/docs/RECOVERY.md)
