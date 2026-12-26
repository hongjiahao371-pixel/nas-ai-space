# NAS AI Space v1.23.0

- JPEG 素材卡片根据屏幕像素密度和裁切范围选择缩略图，优先加载首屏。放大卡片时会补取大图，已有完整缩略图会复用。无需清空缓存。
- 项目筛选后可跨页全选最多 500 项，一次改评分、负责人、状态和标签。操作前重新检查选区，避免误改已不符合条件的素材。
- 智能搜索可直接按条件浏览，无需输入关键词。智能相册可以原位改名、修改条件或另存副本。
- 审阅支持按正文、回复、作者及附件名定位意见，可导出命中的讨论。画笔可撤销和重做，切换版本时分别保留草稿，关闭当前素材后释放。
- 客户选片按素材汇总，支持按均分和票数筛选、查看明细并导出 Excel。点击下载时重新检查权限、交付版本及水印，修复预览刷新可能打断下载的问题。

## 安装与升级

先保存工作并备份，保留配置、数据卷和资料来源挂载。启用多模态检索时请同时更新媒体镜像。采集扩展仍为 0.8.8。

```sh
docker pull ghcr.io/hongjiahao371-pixel/nas-ai-space:1.23.0
docker pull ghcr.io/hongjiahao371-pixel/nas-ai-space:1.23.0-media
```

[使用说明](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.23.0/docs/GETTING-STARTED.md) · [逐项实测及限制](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.23.0/docs/ACCEPTANCE-seek-cards.md) · [备份和恢复](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.23.0/docs/RECOVERY.md)
