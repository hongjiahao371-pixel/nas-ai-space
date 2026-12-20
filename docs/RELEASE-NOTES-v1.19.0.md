# NAS AI Space v1.19.0

## 找素材与整理项目

- 从项目进入「AI 搜画面」，按描述匹配图片、视频帧和文档页面。参考图和找相似沿用筛选条件，限定项目时只搜当前版本。需要启用素材语义模型并完成索引。
- 通过相似度筛选缩小范围。智能相册可保留项目与画面搜索条件，并按当前权限重新加载。
- 项目支持查找、排序、归档和恢复。文件夹支持按路径定位、改名、移动和安全删除。归档不撤销分享，停止客户访问请停用链接。
- 在文件详情用左右键浏览已加载的素材，保留匹配时间和页码。切换前会提醒保存草稿。

## 审阅与采集

- 客户可快速评分、清除评分、筛选并定位下一项未评素材。选片进度根据已加载内容统计。评论筛选与画笔、时间点和回复联动。
- 新建或核验链接后，复制审阅说明可带上最新权限、有效期和网络提示。访问码请另行告知。
- 网页采集扩展 0.8.6 支持多个项目、独立目录、跨类型多选和同网址提醒。切换项目后排队任务仍保留原目标。

## 升级

升级前请保存编辑并备份数据。保留原有目录、配置和数据卷。使用多模态服务的部署请同时更新对应镜像。浏览器扩展需从项目的「网页采集」中重新下载并加载。

```sh
docker pull ghcr.io/hongjiahao371-pixel/nas-ai-space:1.19.0
docker pull ghcr.io/hongjiahao371-pixel/nas-ai-space:1.19.0-media
```

[使用说明](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.19.0/docs/GETTING-STARTED.md) · [逐项验收](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.19.0/docs/ACCEPTANCE-seek-daily.md) · [备份与恢复](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.19.0/docs/RECOVERY.md)
