# NAS AI Space v1.18.1

## 本次修复

- 文件详情仍在加载时，「添加到项目」会暂时禁用。加载完毕后即可点击，避免在较慢的 NAS 上点击无反应。
- 空的系统上传空间不再提示需要扫描。已添加的 NAS 目录保留扫描状态和重试入口。

本版包含 v1.18.0 的全部功能。已安装 v1.18.0 的用户可以直接升级，无需重新选择文件夹。

## 从选文件夹到第一次搜索

安装时选定资料位置。创建管理员后，直接确认整个文件夹或勾选多个子目录。后台扫描完成后，按文件名搜索即可使用。内容分析可以稍后再安排。扫描中断时可重试，临时无法读取的目录保留原有索引。

工作台聚合近期素材、项目和待处理审阅。已扫描的文件夹可一次创建项目并导入，保留目录结构，不复制原件。之后是否定期同步由管理员选择。项目版本或审阅附件仍在使用的来源无法直接移除。

## 审阅与交付

- 增加双轨音频波形和团队、客户版本对比。历史视频可分别缓存，播放异常时单侧切回 NAS。云缓存默认关闭。
- 可将相机原片与已导出的审阅视频配对。请人工核对画面和起止点。配对会改变该版本的客户预览。
- 支持剪辑代理关联，并可选择在原片旁写入 ProRes 副本。此项默认关闭。
- 网页采集扩展更新至 0.8.5。升级后从项目的「网页采集」下载并重新加载。

## 升级说明

先保存编辑并创建备份。应用启动时自动补充数据库表和扫描状态字段。退出或切换账号会刷新同一浏览器的工作台标签页。原有安装可继续使用原目录配置。

```sh
docker pull ghcr.io/hongjiahao371-pixel/nas-ai-space:1.18.1
docker pull ghcr.io/hongjiahao371-pixel/nas-ai-space:1.18.1-media
```

[首次设置](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.18.1/docs/GETTING-STARTED.md) · [审阅对比](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.18.1/docs/ACCEPTANCE-review-comparison.md) · [云缓存与相机配对](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.18.1/docs/ACCEPTANCE-cloud-camera-editors.md) · [备份与恢复](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.18.1/docs/RECOVERY.md)
