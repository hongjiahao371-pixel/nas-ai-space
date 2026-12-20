# Seek 日常操作对照与实测

[v1.19.0 正式发布验收](ACCEPTANCE-v1.19.0.md)记录升级、数据核对和公开镜像实测。本文记录发布前的隔离测试。测试使用临时账号、资料库和浏览器配置，基线为 v1.18.1。

## 从项目到交付

以下对照依据公开页面和帮助文档。表中的操作和按钮名称均指 NAS AI Space，未比较两款产品在同一台设备上的性能。

| 参考范围 | 在 NAS AI Space 中怎么用 | 本轮验证 |
| --- | --- | --- |
| [项目和文件管理](https://fnnas.com/seek/features/file-management) | 在项目列表里搜名称或说明，组合项目状态和仅待审阅，按活动、名称、素材数或待审阅数排序。项目内可查找同名目录，展开路径，点击面包屑跳转。 | Chrome 验证列表、键盘、改名、归档和恢复、目录移动、390 像素窄屏取消及确认删除。归档只改变分类，保留成员、链接和同步。 |
| [项目权限](https://help.fnnas.com/articles/v1/seek/seek-project-permissions) | 只有空目录才可删除。改动前检查当前名称、父目录、同名冲突、循环及外链范围。 | 验证只读用户、跨项目、陈旧请求、子目录、Eagle 和智能文件夹引用。暂停的客户链接仍受保护。 |
| [AI 搜索](https://help.fnnas.com/articles/v1/seek/seek-ai) | 在智能搜索中选「AI 搜画面」，或从项目搜索框直接进入。按图片、视频帧、文档页面和相似度筛选。切换至综合搜索可继续查文件名和正文。 | 本机 ARM64 Linux 容器运行离线 EmbeddingGemma 2 和 Qdrant。三张无颜色名称的图片、两页 PDF 和短视频均经过实际索引。Chrome、Firefox 的桌面及 375 像素窄屏检查通过。 |
| [相似画面](https://help.fnnas.com/articles/v1/seek/seek-ai) | 网格和列表都能找相似。文字、参考图、找相似共用项目当前版本与资料来源、标签、日期、收藏等条件。按描述检索可保存为智能相册。 | 已验证项目切换、清空收藏筛选、按图检索、相册重开、撤权、换版、模型未启用及语义回退。模型不可用时专用画面搜索明确提示，不混入关键词结果。 |
| [素材预览](https://fnnas.com/seek) | 从素材库或搜索结果打开详情，可按左右键或点按钮连续浏览。保留命中时间和页码。 | Chrome 检查六份文件、四项搜索结果、快速连切、直达链接、草稿保护、播放器释放和 GLB 控件。导航测试固定命中为 1.75 秒及 PDF 第 2 页，独立验证定位。DXF 和 GLB 在文件、团队及客户预览共六组回归通过。 |
| [分享审阅](https://help.fnnas.com/articles/v1/seek/seek-share) | 开启选片后可点星、清除、查看进度、按分值过滤和定位下一项未评。评论按处理状态、时间筛选，同步画笔、回复、时间点与锚点。 | Chrome、Firefox 验证两位访客分别给出 5 星和 3 星、均分 4 星、清除与刷新、分页、智能文件夹移出、内部评论隔离、在线撤权、360 像素窄屏及草稿保留。连续 60 次个人评分后，第 61 次限流，普通评论仍可发出。 |
| [把链接交给客户](https://help.fnnas.com/articles/v1/seek/seek-share) | 新建或核验客户链接后，可单独复制链接或复制审阅说明。说明包含权限、截止时间、时区和网络要求。访问码另发。 | 双浏览器验证权限变动、真实到期、重新配置、迟到响应、复制不可用时手动选取、仅能下载水印副本时的提示。测试截获写入内容，未覆盖系统剪贴板，未对外发送。 |
| [浏览器采集](https://help.fnnas.com/articles/v1/seek/seek-browser-extension) | 0.8.6 可保存多个项目连接，按项目记住目录，跨类型勾选与复核，提示同目标下已采集的网址。 | Chromium 和 Firefox 160.0.1 各验证十类平台链接配合本机图片及 MP4 文件入库 20 条，每个浏览器另从本机网页采集图片和视频各一条，共 44 条。排队后切换项目不改变原目标，失效目录阻断上传。未登录第三方网站。 |

## 结果怎样理解

- 按中文描述搜索时，红图和蓝图分别排第一。蓝色查询下蓝图约 73%、红图约 63%，选择 70% 后仅保留蓝图。红、蓝两次搜索分别返回 PDF 第 2 页、第 1 页。视频结果包含实际采样时间。相似度是模型分数，不能视作识别正确率。合成纯色样本只检验流程与排序，不代表摄影素材的召回率。
- 画面和综合搜索只查有访问权的文件。限定项目时取当前版本，完成推理后重新核对，所属项目排除 AI 时拒绝搜索。搜索结果翻页保留排序方式，智能相册按保存的条件重新查询。仅按已加载的文件序列连续浏览，不会自动跨页取下一份文件。
- 客户选片进度和过滤只统计当前已加载项。个人身份保存在相应浏览器，换浏览器不会自动跟随。网址提醒只比较本浏览器相同项目与目录下的队列及最近 100 条回执，不是文件内容去重。
- 仍需区分开放格式转换与原生软件。复杂 INDD 的字体和外部链接仍可能不同，EIP 预览不还原 Capture One 的调整。当前环境没有重新验收 Premiere 和 Final Cut Pro 桌面导入。未测试新版本在正式 NAS 上的大库检索延迟，也未验证受登录或平台限制的在线直采。

## 回归结果

两套环境各执行 677 项单元与接口测试，未出现失败。macOS 通过 675 项，跳过 JPEG XL 和 GoPro GPR 原生预览。Linux ARM64 使用 v1.18.1 运行时加载本轮源码，通过 676 项，含上述两项，因无 Node 跳过浏览器地址分类。该项在 Mac 通过。两个环境合计覆盖 677 项。这次使用临时容器，未构建或发布新的正式镜像。

Chrome、Firefox 实测 43 张图片的动态相册分页为 40 + 3，搜索分页为 20 + 20 + 3，无重复或遗漏。相册重新打开时，带引号的标签、未列出的事件条件都能保留。首次安装、选择文件夹、部分失败、重试、刷新恢复与快速创建项目通过 Chrome 回归。

## 如何复测

除离线模型用例外，下面的脚本均会自行创建临时后端。浏览器测试使用 Playwright、Chrome、FFmpeg 和项目的 Python 依赖。带 Firefox 参数的用例还需 Playwright Firefox。网页采集使用已安装的测试版 Chromium、Firefox 及 geckodriver。

```bash
python -m unittest discover -s tests
node --check app/static/app.js
node scripts/test-workspace-links.mjs
node scripts/test-design-models.mjs
scripts/release-check.sh
python scripts/test-project-organizer.py --chromium "$CHROME"
python scripts/test-file-navigation.py --chromium "$CHROME"
python scripts/test-search-albums.py --chromium "$CHROME" --firefox
python scripts/test-guest-picks.py --chromium "$CHROME" --firefox
python scripts/test-share-note.py --chromium "$CHROME" --firefox
python scripts/test-social-file-import.py --chromium "$CHROMIUM" --firefox "$FIREFOX" --geckodriver "$GECKODRIVER" --output "$QA/clip"
```

真实模型用例需要另备本机测试用的多模态服务和 Qdrant，默认连接回环地址 19381、19383 端口，另需 Poppler。用例创建带随机后缀的临时集合，结束时清除本次集合。请勿填入生产地址。

```bash
python scripts/test-scene-search.py --chromium "$CHROME" --firefox --output "$QA/scene"
```
