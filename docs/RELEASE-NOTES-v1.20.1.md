# NAS AI Space v1.20.1

修复图片找相似时，同分结果在翻页后可能重复出现的问题。补丁沿用现有模型、向量和素材库，无需重建索引。

## 本系列的找相似与筛选

- 对已完成索引的图片或文档指定页，找相似可直接复用有效向量。原图不可用或来源停用时会提醒检查。无需为此升级重建现有索引。
- 支持拖入或粘贴参考图。素材库和搜索可组合方向、短边、时长、大小及格式等条件。从项目进入搜索时，可保留目录、标签和评级等筛选。
- 个人智能相册可保存库内参考图或指定页，重开时按最新权限和项目版本检索。临时上传图片不保存在相册内。

## 预览与客户选片

- 详情页用左右键跨页浏览，未保存的编辑会在切换前提醒确认。
- 开启访客评级后，每位访客都可以查看自己在整条链接中的选片进度，直接找到未评和高星素材。

## 升级

请先保存编辑并备份数据，保留现有目录、配置和数据卷。已启用素材检索时一并更新媒体镜像。网页采集扩展仍为 0.8.6。

```sh
docker pull ghcr.io/hongjiahao371-pixel/nas-ai-space:1.20.1
docker pull ghcr.io/hongjiahao371-pixel/nas-ai-space:1.20.1-media
```

[使用说明](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.20.1/docs/GETTING-STARTED.md) · [隔离测试与测速方法](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.20.1/docs/ACCEPTANCE-visual-workflows.md) · [备份与恢复](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.20.1/docs/RECOVERY.md)
