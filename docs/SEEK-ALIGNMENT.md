# Seek 功能对照

**v1.23.0** 已部署并公开发布。支持项目跨页全选和改派负责人、纯条件智能相册、审阅意见定位和画笔、客户选片汇总及下载复核。普通卡片按需生成缩略图，高分屏保留较大尺寸。[正式发布及 NAS 空缓存对照](ACCEPTANCE-v1.23.0.md) · [开发阶段实测及剩余差异](ACCEPTANCE-seek-cards.md)

**v1.22.1** 已部署并公开发布。[正式验收](ACCEPTANCE-v1.22.1.md)记录新用户设置、两种缓存条件下的首屏耗时、数据核对和镜像摘要。[功能与样片说明](ACCEPTANCE-reliability-122.md)涵盖相机审阅、剪辑标记核对、采集重试、缩略图恢复和运行记录。

**v1.21.1** 改进了安装后的目录确认和日常筛选。新增向绑定目录上传、同名审阅视频配对、云缓存检查、网页失败项批量补传与剪辑标记预检。[正式部署、初次使用和缩略图实测](ACCEPTANCE-v1.21.1.md) · [开发阶段逐项记录](ACCEPTANCE-ux-121.md)

**v1.20.1** 已上线并公开发布。[NAS 测速和逐项验收](ACCEPTANCE-v1.20.1.md)包含同分跨页修复、默认检索、格式筛选和首屏缩略图耗时。

**v1.20.0** 已完成[库内图片和 PDF 指定页找相似、媒体与项目筛选、参考图智能相册、搜索框粘贴和拖放、跨页预览与客户选片](ACCEPTANCE-visual-workflows.md)。下方记录保留各版本当时的验证范围。

**v1.19.0** [项目整理、按描述搜画面、连续预览、选片、审阅说明和采集扩展 0.8.6](ACCEPTANCE-seek-daily.md)已合入主线、部署并公开发布。详见[验收结果和使用限制](ACCEPTANCE-v1.19.0.md)。

上个版本 [v1.18.1](ACCEPTANCE-v1.18.1.md)，镜像内置的网页采集扩展已更新至 0.8.5。表中保留各版本的测试环境和覆盖范围。

**v1.18.1** [首次设置、工作台与文件夹建项目](ACCEPTANCE-first-use.md)、[历史版本云缓存、相机审阅配对、剪辑代理关联、采集扩展 0.8.5 与离线推理](ACCEPTANCE-cloud-camera-editors.md)已发布。

**v1.18.1** [波形、团队与访客对比、自动导出](ACCEPTANCE-review-comparison.md)已发布，自动在原片旁写入代理默认关闭。

**v1.17.0** [六项工作流与实测](ACCEPTANCE-seek-workflows.md)覆盖即时视频预览、目录定时同步、自动代理、多人选片、检索模型 ZIP 与交付检查。外部客户仍通过受控预览访问。扫码回执只表示发起检查的设备可访问该入口。

**v1.16.0** 新增[客户选片结果、资产水印模板、剪辑代理打包和原片旁写入、项目索引管理及手动模型导入](ACCEPTANCE-delivery-index-scope.md)。以下记录保留各版本的验证条件。

来源：[Seek 概览](https://fnnas.com/seek)、[文件管理](https://fnnas.com/seek/features/file-management)、[审阅](https://fnnas.com/seek/features/review)、[交付](https://fnnas.com/seek/features/delivery)、[格式清单](https://help.fnnas.com/articles/v1/seek/seek-format)、[代理与剪辑工具](https://help.fnnas.com/articles/v1/seek/seek-proxy)。

| 功能 | NAS AI Space 当前情况 | 本轮结果或边界 |
|---|---|---|
| 文档画面搜索与逐页审阅 | 支持局部参考图、限定项目、按文件分组、断点续跑。素材库和项目可跳页、切回完整排版、按页搜索 | PDF 1 GB、前 10,000 页，设计源文件 256 MB、500 页，三种 Office 格式 64 MB。[验收与使用](ACCEPTANCE-document-pages.md) |
| 项目批量生成代理 | 可多选当前视频版本，准备三档播放代理或两档 ProRes 剪辑代理 | NAS 隔离环境五档通过，另验 25 fps 与 29.97 丢帧下载。[逐项验收](ACCEPTANCE-design-search-batch.md) |
| [多分辨率代理预览](https://help.fnnas.com/articles/v1/seek/seek-proxy) | 素材库可预生成播放代理，项目和素材库可切换画质。同源自动任务复用已有副本 | [12 月 17 日候选验收](ACCEPTANCE-playback-quality.md)，两个浏览器实测，已随 v1.15.1 部署 |
| 2026-12-15 第二批候选 | 尼康 Z 8 NEV 原片解码、云缓存超时切回直连、扩展 0.8.4 文件入库和剪辑标记核对 | [12 月 15 日补测](ACCEPTANCE-seek-nikon-delivery.md)，v1.15.1 已部署，NEV 解码器需另装 |
| 2026-12-15 候选功能 | DXF 透视图纸、三维动画、专业视频代理登记、裁剪图查找、截断 PNG 部分索引、云缓存内容比对、扩展 0.8.3 | [逐项实测与边界](ACCEPTANCE-seek-preview-retrieval.md)，已随 v1.15.1 部署 |
| [访客字段权限](https://help.fnnas.com/articles/v1/seek/seek-share) | 原链接可修改评论、下载和五个字段的权限。描述、评级、状态可授权编辑 | 两个浏览器实测收回权限、重新开放和旧表单拦截。关闭下载仍可播放。[记录](ACCEPTANCE-visitor-permissions.md) |
| 项目审阅原片关联 | 导出 Premiere XML 或 FCPXML 时可在本机匹配不同子目录中的同名原片 | Chromium、Firefox 逐条回读通过。桌面剪辑软件导入仍待验证。[使用与验收](ACCEPTANCE-editor-relink.md) |
| [版本与交付](https://help.fnnas.com/articles/v1/seek/seek-add-version) | 仅当前版的链接换版后重查旧预览、下载和附件。到期响应不重新显示内容，永久删除回收本地水印副本 | 已覆盖指定版与历史授权、跨版本意见、迟到的请求及在途任务。[记录](ACCEPTANCE-project-workflow.md#换版和延迟响应复测) |
| [DNxHD 预览](https://fnnas.com/seek/features/file-management) | MOV、MXF 和裸码流自动转成 H.264 预览，逐帧往返用帧号定位 | FFmpeg 合成三组样片，实测浏览器播放、评论和原件一致性。[记录](ACCEPTANCE-project-workflow.md#换版和延迟响应复测) |
| [项目目录](https://help.fnnas.com/articles/v1/seek/seek-authorization) | 管理员建项目时直接选已授权目录，支持虚拟项目，项目文件夹显示完整层级 | 102 个目录翻页、选中后断开、同步与同名客户目录隔离均已测。[记录](ACCEPTANCE-project-workflow.md) |
| [分享链接与二维码](https://help.fnnas.com/articles/v1/seek/seek-share) | 可核对范围与权限、改名、调整布局和排序、访客预览、关闭后删除 | 重做二维码须提供原链接。预览使用当前站点，异地连通性须另验。[记录](ACCEPTANCE-project-workflow.md) |
| [资产水印](https://help.fnnas.com/articles/v1/seek/seek-asset-watermark) | 已启用文件水印的有效分享可调整文字和位置，自动重做副本与云缓存 | 已核对真实画面、凭证失效和另一条复用链接。不能收回已下载文件。[记录](ACCEPTANCE-project-workflow.md) |
| [审阅](https://fnnas.com/seek)和[意见打印](https://help.fnnas.com/articles/v1/seek/seek-comment-import) | 访客逐帧核对、按时间定位外部意见。团队按筛选预览和打印 | 25 和 29.97 fps 视频、9 份打印 PDF 已测。帧率未知时提示估算。[记录](ACCEPTANCE-project-workflow.md) |
| [客户链接到期](https://help.fnnas.com/articles/v1/seek/seek-share) | 服务器核对有效时间，页面自动更新，已过期不能重新启用 | 已测关闭与恢复、时钟偏差、旧凭证和窄屏。[记录](ACCEPTANCE-delivery-notifications.md) |
| [项目权限](https://help.fnnas.com/articles/v1/seek/seek-project-permissions)和评论通知 | 列表、翻页、标已读和未读数都按当前授权过滤。新通知点击回到原评论版本和时间点 | 已测私有撤权、全员可见、管理员及新旧通知。旧通知无评论标识，仍按素材打开。[记录](ACCEPTANCE-delivery-notifications.md) |
| 云端视频管理 | 列出当前私有存储下的缓存和引用，按视频核对、重传，清理无引用对象 | 本地私有 S3 服务和双浏览器验收。常规核对存在性与字节数，候选分支另支持[按视频比对内容](ACCEPTANCE-seek-preview-retrieval.md)。[记录](ACCEPTANCE-cache-and-projects.md) |
| 项目标签管理与成员权限 | 搜索、合并、改名和删除未使用标签。收回访问权时清除无权限的负责人 | 已验证智能文件夹规则、客户链接范围和两条项目可见性入口。[记录](ACCEPTANCE-cache-and-projects.md) |
| [审阅导出](https://help.fnnas.com/articles/v1/seek/seek-comment-import) | 按当前版本、范围和状态同步画面标注、列表与导出 | 浏览器核对 CSV、提示词，以及 Chromium 的 EDL 文件。[记录](ACCEPTANCE-cache-and-projects.md) |
| [云端缓存](https://help.fnnas.com/articles/v1/seek/seek-cloud-cache) | 保存分享后自动准备所选视频代理，支持 480p、720p、查看进度、重试，带印副本缺档时从带印视频补齐 | 自备私有 S3 兼容存储。两款浏览器已测签名播放、原链接换档和关闭分享。公网性能待验。[验收](ACCEPTANCE-cloud-auto-proxy.md) |
| 文件水印交付 | 创建时预生成，按版本显示进度、失败原因和重试入口 | 首次访问前、权限、批量生成、视频、文档与云端播放已在独立服务验证。[验收](ACCEPTANCE-delivery-preparation.md) |
| 品牌预览 | 保存前预览登录页、新链接和工作台。GIF 标识按首帧保存 | Chromium 已测取消、保存、旧链接与权限。[验收](ACCEPTANCE-delivery-preparation.md) |
| 媒体库选片与版本 | 项目和修订选择器支持分页，回车只执行搜索 | 两款浏览器各遍历 1,013 个文件并切换新旧版本。[验收](ACCEPTANCE-delivery-preparation.md) |
| LUT 应用与预览 | 候选版可按文件名、目录和媒体库搜索授权范围内的调色表 | Chromium 和 Firefox 已验证 55 份调色表分页、图片与视频套用、切换后保留播放位置。[逐项验收](ACCEPTANCE-lut-picker.md) |
| 单素材分享与指定版本 | 创建客户链接时可在整个项目搜索或翻页，保留选定素材与交付版本 | 两种浏览器实测 217 项项目、同名文件和旧版交付；独立 v1.14.5 项目升级与回退后两条外链均指向原指定版。[逐项记录](ACCEPTANCE-share-asset-picker.md) |
| 多文件夹组合分享 | 同一条客户链接可包含多个目录、子目录和单独选择的素材，可只交付目录 | Chromium 和 Firefox 在独立服务实测移入、移出、原件下载和链接关闭。交付列表会显示选择的范围。[逐项记录](ACCEPTANCE-folder-shares.md) |
| 定时与增量备份 | 候选支持按执行日、时区、当天首次时间、间隔和结束时间备份，可沿用旧部署设置或单独关闭自动备份 | Chromium 和 Firefox 已按实际时钟连续备份并在时段结束后停止。同分钟重启无重复，索引离线恢复后可补齐当次双索引包。[计划设置](RECOVERY.md#设置每周备份计划) · [增量保存](RECOVERY.md#启用增量备份) |
| 备份位置与容量 | 维护向导可在选择目标前查看当前盘与候选盘的可用和总容量，支持浏览、手填、换盘及切回 | 两个浏览器均在内置盘与外置盘实测，外置目录断开时提示不可读。[选盘操作](RECOVERY.md#将备份放到另一块盘) |
| 选择备份恢复 | 候选可在低保留数量下恢复所选的旧数据库或完整索引包，维护向导支持查看全部保留点 | 原始素材仍需独立保护。[恢复说明](RECOVERY.md#从向导选择恢复点) |
| 原生 PDF 客户交付 | 候选支持逐页品牌水印和文字水印，可选完整带印下载或仅逐页看图 | Chromium、Firefox、裁切旋转混排样稿和 71 页长稿已在隔离项目实测。[逐项验收](ACCEPTANCE-pdf-watermark.md) |
| 水印视频交付分辨率 | 工作台可设默认值，单条客户链接可选 480p、720p 或 1080p，播放、下载和云缓存沿用画质上限 | 两款浏览器、横竖屏和旋转视频、私有对象存储与旧项目回退已在隔离环境实测。[逐项验收](ACCEPTANCE-watermark-resolution.md) |
| 按原片起点导出剪辑意见 | 按版本自动沿用视频时间码和丢帧设置，支持单个下载与项目 ZIP | 两款浏览器、四种帧率与丢帧组合、旧索引和缺失时间码已在独立环境测试。[验收](ACCEPTANCE-review-source-timecode.md#按各版本原片时间码导出) |
| 评论视频附件播放 | 两款浏览器可以直接观看和定位 ProRes MOV 附件，转码保留原件，团队和客户复用同一份预览 | 已在独立服务实测原片、声音、分享撤销、删除与旧版回退。[逐项记录](ACCEPTANCE-comment-video.md) |
| 审阅意见附件补传 | 网络中断后在原评论继续传图和视频，自动核对已收到的附件，同一标签页刷新可重新选文件 | Chromium、Firefox、窄屏和旧项目回退通过隔离验收。[逐项记录](ACCEPTANCE-review-attachments.md) |
| CAD 多页图纸 | 可在同一文件内切换模型空间和各张图纸，查看图签、缩放后的局部视图及按页冻结的图层 | 两款浏览器、三个入口、四页真实工程图与旧项目重启通过隔离验收。平行投影视口支持前后裁剪面，候选分支已测试透视布局。[透视验收](ACCEPTANCE-seek-preview-retrieval.md) [布局验收](ACCEPTANCE-cad-layouts.md) · [深度裁剪验收](ACCEPTANCE-cad-depth.md) |
| CAD 图签和块属性 | 读取每份图签的图号、固定值、多行说明及其位置，遵循图层和字段的显示设置 | 两款浏览器、三个入口及旧项目重启通过隔离实测。[逐项验收](ACCEPTANCE-cad-titleblocks.md) |
| CAD 尺寸标注 | 显示图纸保存的数字、单位、公差、尺寸线和箭头，支持嵌套块及早期 DWG | 候选通过两款浏览器、三个入口及旧版项目重启实测。缺失标注绘图块时提示原因。[逐项验收](ACCEPTANCE-cad-dimensions.md) |
| CAD 填充 | 预览常见填充区域、孔洞、曲边与内嵌线纹，支持 DXF 和 DWG | 实心与线纹在三个入口实测。九种预设渐变支持颜色、方向和偏移，另以带原始缩略图的 DWG 核对。[实心与线纹](ACCEPTANCE-cad-hatches.md) · [渐变验收](ACCEPTANCE-cad-gradients.md) |
| CAD 图纸曲线 | 候选可绘制带权重圆弧、控制点样条，以及由拟合点定义的开放或闭合曲线，支持按图纸切线连接首尾 | 两款浏览器验证媒体库、项目和客户入口。闭合拟合测试覆盖一次及按弦长插值的三次曲线。[开放曲线验收](ACCEPTANCE-cad-splines.md) · [闭合曲线验收](ACCEPTANCE-cad-closed-fit.md) |
| 卡片评分与状态 | 在网格和列表直接评分、改状态、清除状态，可筛选无状态素材 | 双浏览器、两个成员协作和客户分享通过独立实测。[验收记录](ACCEPTANCE-card-workflow.md) |
| 素材详情项目标签 | 直接查看、搜索、连续选择、新建及移除，沿用本项目词库和成员权限 | 双浏览器、旧库升级、重启复用及客户可见范围通过隔离验收。[逐项记录](ACCEPTANCE-review-tags.md) |
| 项目画面颜色 | 按当前图片或视频首帧的十二种色系筛选，可组合其他条件及分享智能文件夹 | 红蓝图片、透明图、绿色短视频、换版和客户范围通过隔离验收。[记录](ACCEPTANCE-project-colors.md) |
| 项目专业筛选 | 候选新增格式、大小、创建人、创建及修改日期、描述和评论七类条件，可保存为智能文件夹、按账号固定并排列常用条件 | 两款浏览器通过跨页批量操作、日期边界、团队与客户不同可见范围验收。[逐项实测](ACCEPTANCE-project-file-filters.md) |
| Premiere 审阅时间线原声 | 候选支持保留多个音轨、独立声道、立体声配对和音画起止位置 | 两款浏览器各验收九份 MOV，按导出文件回读 17 个声道。Premiere Pro 桌面导入待验证。[逐项实测](ACCEPTANCE-review-source-audio.md) |
| 剪辑时间码与原片关联 | 候选支持保留原片起点和片尾帧数，并可填写剪辑电脑的原片目录 | 两种帧率和两款浏览器已验收，Premiere 和 Final Cut 桌面仍待验证。[逐项实测](ACCEPTANCE-review-source-timecode.md) |
| 同后缀视频与源码、客户文本预览 | 集成候选支持区分 TS 传输流与 TypeScript，客户可直接阅读源码和字幕 | 七份样本通过两款浏览器的三个页面。已随主线部署。[逐项验收](ACCEPTANCE-source-preview.md) |
| GoPro GPR 原片照片 | 候选服务从传感器解码 HERO5/6/7/9 和 Fusion 前后镜样片，按拍摄时间及原片定位归类 | 六张照片通过 x86-64 / ARM64 默认镜像解码、Chromium / Firefox 三入口及本机隔离相册测试。已随主线部署。[逐项验收](ACCEPTANCE-gopro-gpr.md) |
| 调色表文件本身的预览 | 独立候选服务支持 Cube、3DL、Look 与 LUT 的原始／套用色卡对比 | 11 份文件实际打开，Chromium／Firefox 的三个入口及水印撤销均验收。已随主线部署。[记录](ACCEPTANCE-lut-cards.md) |
| 文件／文件夹／评论直达 | 新增团队链接，固定素材版本、评论与时间点；登录后恢复位置 | 复制链接、旧版本、已解决评论、回复、刷新与返回、无权限账户均实测。链接不授予权限，不携带登录令牌 |
| 画面时间段审阅 | 客户可合并画笔、位置与毫秒起止时间，团队可直接定位 | 候选在 Chromium、Firefox 与模拟触屏验收。已随主线部署。[逐项结果](ACCEPTANCE-video-review-cues.md) |
| 双版本对比 | 图片擦除对比；视频同步播放、暂停、定位、倍速、逐帧；左右版本可选 | Chromium 与 Firefox 实测；较短版本到结尾后两侧停止；右侧发声。不同帧率按相同秒数对照，不承诺两路解码帧锁定 |
| 画笔审阅 | 团队和客户页面均可绘制、发布、重新显示 | 实测绘制过程即时显示、媒体坐标、黑边／窗口尺寸、时间点显隐；保留旧笔迹的舞台坐标解释。旧笔迹不会被自动重写 |
| 项目引用 NAS 原件 | 候选版在扫描发现同名替换后，同时更新所有关联版本的播放预览 | WMA 与 AVI 从三个入口实际播放，核对时长、视频画面及原件。[逐项验收](ACCEPTANCE-linked-source-preview.md) |
| OBJ 交互预览 | 候选支持点线面混合、顶点颜色、凹多边形、鼠标平移与双指缩放 | 11 个上游文件和自制样本在两款浏览器的三个入口验收。已随主线部署。[逐项结果](ACCEPTANCE-obj-review.md) |
| 专业模型与点云 | 新增 PCD、XYZ、VTK/VTP、AMF、DAE、MTL、USDA／文本 USD／USDA 内核 USDZ；扩充二进制及无三角面的 PLY | 17 组可重复生成样本实测，另测无效坐标和 USDC 错误提示。v1.10.0 已扩展至媒体库和客户交互预览；客户页同时打开一个模型 |
| 特殊图片与字体 | 补齐字体、TIFF、JPEG 2000、图标等统一预览入口 | TTF、TTC、TIFF、JP2、ICO、ICNS、JPE、APNG 实测；TTC 显示首个字体。字体／TIFF 客户链接与撤销实测 |
| 专业音频 | 自动准备浏览器兼容的立体声 AAC 预览，原件保持不变 | AIFF、AIF、AC3、DTS、MKA、WavPack、TTA 转码；OGA 直接播放。项目、客户外链、范围请求实测。其他已识别音频扩展名不等同于全部变体已验收 |
| 音频播放与评论定位 | v1.14.5 隔离实例中，APE、AMR-NB、AIFC 和 WMA v2 在三个入口均可播放；候选版补上音频链接和客户评论定位 | 两种浏览器覆盖 24 个页面用例，另核对 8 条外链撤销及原件。[逐项验收](ACCEPTANCE-audio-review-cues.md) |
| 批量管理与目录 | 分页、多条件筛选、框选、跨页选择、批量标签／状态／移动、智能文件夹、NAS 同步 | 已有，沿用 v1.8.0 的验收；本轮没有重复声称全流程重测 |
| 项目协作与交付 | 自定义状态、版本管理、回复和解决、指定交付版本、二维码、品牌、水印、权限与链接失效 | 已有；新链接仍与客户分享分开，不扩大外部权限 |
| 本地 AI 与搜索 | 文本／相似图片／视频画面搜索、语音、索引、排除目录 | 已有；准确率不能直接与 Seek 等同。本轮生产 24 次搜索／视频定位和完整文件下载已通过 |
| 视频代理与云缓存 | 原有浏览器代理／云缓存外，新增 720p／1080p ProRes Proxy、ZIP、可写媒体库原片旁副本及缓存清理 | Resolve 实测 25 fps、29.97 丢帧与三种旋转角度，原片离线后从代理读取画面。只读媒体库可下载 ZIP 后通过 SMB 解压，Premiere 和 Final Cut Pro 桌面待测。[方向与旧项目验收](ACCEPTANCE-editing-proxy-orientation.md) |
| CAD／新增设计软件格式 | 新增 STEP／STP、IGES／IGS、BREP／BRP、3DM、IFC、DXF，JPEG XL 接入兼容预览 | CAD 两种浏览器实测；JPEG XL 在 NAS 原生运行时实际转换、项目／客户预览及链接撤销均通过。v1.11.1 已上线 DWG、CDR、IDML、INDD、BLEND 与二进制 USD；具体样本覆盖与限制见下文 |
| 媒体库音视频预览及 VCD | 按文件内容区分 MPEG／RIFF-CDXA 视频和普通 DAT。媒体库详情自动准备浏览器播放预览 | 两类 VCD 和 AIFF 在媒体库、项目和客户链接中实测播放定位，见 [v1.14.5 验收](ACCEPTANCE-v1.14.5.md) |
| 相机原生视频 | 尼康 Z 8 相机代理已在三个网页入口实测，Resolve 已直接渲染该 NEV；佳能 C70 的 CRM 已通过 LibRaw 逐帧生成网页代理 | Linux ARM64 已解码这份 Z 8 原件。其他 CRM 变体、BRAW、X-OCN 和部分 RED 仍待验收。[尼康实测](ACCEPTANCE-nikon-camera-proxy.md) · [佳能实测](ACCEPTANCE-canon-raw-preview.md) |
| 剪辑软件交换 | EDL、Premiere 标记等已有 | Resolve 25 fps／29.97 DF 的既有验收保留；Premiere 桌面环境仍缺少。本轮另完成两组 ProRes Proxy 的 Resolve 桌面关联／播放，不能据此推定 Premiere 或 Final Cut Pro 通过 |
| 抖音作品播放器 | 扩展 0.6.2 在独立浏览器中识别当前作品，过滤页头和推荐区域 | 两种浏览器实站识别成功，原件入库用自制 MP4 验证。[验收](ACCEPTANCE-v1.14.6.md) |
| 采集时逐项标签与提示词 | 整批通用标签可与每项追加标签合并，支持查看、编辑及复制提示词，回执可打开所在文件夹 | Chromium 和 Firefox 实测本地说明文件及 v1.14.5 项目原件。[验收](ACCEPTANCE-clipper-0.8.0.md) |
| 移动版微博采集 | 识别正文及已打开的对应大图，来源拒绝读取时可选择已下载文件入库 | 两种浏览器完成公开画作识别及本机文件入库，2,862,866 字节逐字节核对。该作品扩展直传返回 403。[验收](ACCEPTANCE-clipper-0.8.2.md) |
| Pinterest 采集归属 | 按作品编号及可见正文选取素材，识别登录层，滚动过程中作品失效会清空旧选择 | 两个真实页面在 Chromium 与 Firefox 均没有误收，隔离样例完成原件入库。登录后实站原件尚待验证。[验收](ACCEPTANCE-clipper-0.8.1.md) |
| 采集上传队列 | 每项显示目标服务、项目、文件夹和入库状态，支持取消待传项和按回执打开素材 | 两种浏览器完成原件验收，Chromium 另测断开回执后重启及防重复入库。[验收](ACCEPTANCE-clipper-0.7.0.md) |
| Edge 独立扩展安装 | 从扩展管理页加载发行目录，连接 v1.14.5 项目 | macOS Edge 158 实测双素材入库、原件回读、重启后打开目标文件夹及再次入库。[验收](ACCEPTANCE-clipper-0.8.2.md#microsoft-edge-独立安装与重启) |
| 网页采集 | Chromium／Firefox 图片、视频、SVG、本地保存、批量、区域／整页截图、滚动、标签与文件夹、图片生成提示词已有 | Chromium／Firefox 三组实体快捷键及批量原图、框选截图入库已实测；所有社媒真实下载和正式签名分发仍有边界；Safari 按用户要求跳过 |
| 平台远程访问 | 支持自行配置 HTTPS／反代／VPN；v1.12.1 增加地址提示及独立检查页 | 飞牛账号与 FN Connect 属于平台服务；没有实现等价的托管远程网络服务 |

## 新格式的具体范围

- 通用三维文件限制 80 MB，CAD／3DM／DWG／BLEND 限制 40 MB；解压内容限制 160 MB，场景限制 200 万顶点。异常文件会显示原因。
- PLY 支持 ASCII／二进制网格和点；PCD 支持 ASCII／二进制／压缩二进制；XYZ 支持坐标及颜色。
- VTK/VTP 采用 Three.js 的 POLYDATA 读取器，不能据此宣称支持所有科学数据集和所有 VTP 存储方式。
- AMF 支持网格、颜色与 ZIP；DAE 显示静态场景；MTL 用球体展示材质，最多 64 个。外部贴图不自动联网加载，含纹理的交付优先使用嵌入纹理的 GLB。
- USDA／USDZ 当前限静态网格，v1.11.1 增加 USDC 和打包层；完整动画、物理材质网络等没有验收。原文件下载不会被转换副本替换。
- 图形测试包含实际浏览器渲染、旋转后的画面变化；小型合成样本不代表任意大型工程文件。

## v1.10.0 新增范围

- CAD／3DM 单文件上限 40 MB，200 万顶点；CAD 使用可终止 worker，单次解析 60 秒上限。客户页只维持一个交互模型。
- STEP／IGES／BREP 展示静态三角网格；IFC 实测 IFC4 与 IFC4x3 几何及颜色，不等于完整 BIM 属性工作台。
- DXF 候选预览覆盖常见线、弧、圆、椭圆、多段线、文字、块、面、带权重样条，以及实心与内嵌线纹填充。曲线和填充的具体验收范围见本页表格。
- 3DM 使用本地 Rhino WASM 加载器；外部纹理网络请求继续禁止。CAD 许可、对应源码和可替换构建说明随应用分发。
- v1.10.0 剪辑代理接受恒定帧率、逐行、无旋转元数据、单视频轨素材。后续候选版补充了带旋转信息的素材。原片旁写入拒绝符号链接及不同内容的已有文件；扫描忽略 `.nasAIProxy` 与 `.seekProxy`，避免代理重复入库。
- 交互模型需要传送模型字节到浏览器；隐藏原件下载按钮不提供防复制保证。模型不能生成要求的文件水印时仍禁止直接展示原件。
- 本轮详细验证与发布状态见 [v1.10.0 验收](ACCEPTANCE-v1.10.0.md)。

## v1.11.1 新增范围

| 新增项 | 已验证范围 | 仍有边界 |
|---|---|---|
| DWG | 2000、2004、2013 三个真实绘图样本，在 Chromium 和 Firefox 渲染及旋转 | 经 LibreDWG 转成 DXF；复杂实体、其他年份及大型工程不自动视为通过 |
| BLEND | Blender 3.6、4.3、5.01 的四组真实基础网格，两种浏览器渲染及旋转 | 只展示基础网格和静态对象变换；材质、修改器、动画和脚本不等于原生 Blender |
| USDC / USDZ | OpenUSD 26.11 生成的彩色网格、位移 Cube 及二进制打包场景，两种浏览器实测 | 外部网络资源禁止；复杂组合、动画及全部 USD 特性未验收 |
| CDR | 真实 libcdr 测试文档转换为页面 PDF 并检查颜色与图形 | 格式变体和复杂效果依赖 libcdr，缺字体可能替换 |
| IDML | 页面坐标归一、字体替换、去除外链；修复偏移和后台字体对话框 | 兼容排版；不是 Adobe 排版引擎，最终版式需核对导出的 PDF |
| INDD | 固定开源转换器读取真实 INDD，再经安全 IDML 生成有文字和矢量图形的 PDF | 已知样本与原软件输出有文字间距、外部图片差异；仅部分对齐，不称原生完整排版 |

新文档转换有期限、大小和页数限制，原件保持不变；异常文件明确失败，不展示空白成功页。模型解析在可终止 worker 中执行。客户链接保持原有访问控制和撤销规则。三种设计文档已在实际 NAS 完成转换、水印与撤销测试；桌面／手机三个入口共 18 项页面检查通过。正式服务图片／视频封面接口的既有 415 错误也已修复并复测。详细逐项证据与最终上线版本见 [v1.11.1 验收](ACCEPTANCE-v1.11.1.md)，原始格式样本和失败过程保留在 [v1.11.0 记录](ACCEPTANCE-v1.11.0.md)。

## v1.12.0 新增范围

- 采集扩展 0.6.0 的本地保存无需 NAS。Chrome／Firefox 实际原件下载、Shift 连选、滚动和整页截图通过；NASA 公开图片采集通过，不能推广为所有社媒站点覆盖。
- 连接项目后可选择文件夹和标签，SVG 静态自包含验证、原件、权限和撤销实测通过。图片生成提示词使用 NAS 或自选兼容服务，结果逐图编辑保存；真实 NAS 模型已验证，外部云模型服务尚未验证。
- 正式 NAS 部署、数据保留与具体失败轮次见 [v1.12.0 验收](ACCEPTANCE-v1.12.0.md)。Safari、平台正式签名、专有相机原片、未安装的剪辑软件和托管远程服务仍保留边界。

## v1.12.1 新增范围

客户地址区分本机／私有网络／HTTP，提供无需登录的检查页和配置说明。HTTPS 隔离环境、原生容器和正式入口分别实测；没有变更正式网络或默认地址，不提供托管中继。具体结果见 [v1.12.1 验收](ACCEPTANCE-v1.12.1.md)。

## v1.13.0 新增范围

增加按筛选复制／下载修改提示词，并修复 FCPXML 的真实原片时间线与时间码。本地、原生及正式 NAS 验收已完成。Resolve 的 FCPXML 媒体导入通过但评论标记未导入；Resolve 标记请使用 EDL，Final Cut Pro 桌面验收仍未完成。详见 [导出说明](REVIEW-EXPORT.md) 与 [v1.13.0 验收](ACCEPTANCE-v1.13.0.md)。

## v1.13.1 新增范围

EIP 新增包内原始 RAW 的有界预览，原下载不变。实际 NEF 构造的受控包在 Chromium／Firefox 的三个入口通过，并验证水印及撤销；不还原 Capture One 调整，不称全部真实 EIP 变体通过。NAS 原生 410 项及独立功能 8 项通过，正式部署和 24 次查询／11 项页面验收完成。见 [EIP 说明](EIP-PREVIEW.md) 和 [验收记录](ACCEPTANCE-v1.13.1.md)。BRAW 按用户最新要求保留待办，继续其他对齐；Safari 跳过。

## v1.13.2 新增范围

X 作品采集按正文自身时间链接匹配，排除引用／推荐媒体，缺少正文时明确提示；失败重新扫描清空旧候选。两种浏览器各 20 组受控 DOM、工作台 4 项及 NAS 包与入库检查通过。正式 0.6.1 扩展包已更新，需重新下载加载。X 具体作品本次仍访问失败，不计实站通过，见 [验收](ACCEPTANCE-v1.13.2.md)。

复核官方帮助时确认两项剩余差异：管理员尚缺少按用户集中查看可访问项目的页面；微信小程序分享属于 FN Connect 配套平台流程，当前提供网页二维码，没有独立已发布的小程序。前者继续补齐，后者需要独立小程序账号、域名及审核环境，不冒充已实现。

- v1.13.2 公开发布验证完成：CI／发行成功，匿名源码与 313 个标签文件一致，双架构实际运行证据与公开镜像身份一致。具体数据见 `ACCEPTANCE-v1.13.2.md`。

## v1.14.0 用户项目权限

新增管理员按用户集中查看可访问项目，区分系统权限、所有者、单独成员和全员可见，支持搜索、分页与停用账号提示。已完成本地、NAS 原生及正式部署验收，公开发行待核验；细节见 [验收记录](ACCEPTANCE-v1.14.0.md)。项目成员页固定展示系统管理员仍为后续队列，不将此总览视为该条目完成。

## v1.14.1 成员管理

补齐系统管理员在成员页的固定权限展示，修复普通账号担任项目所有者／经理时无法读取协作者的 403。成员读取只开放给当前项目的管理角色，候选仅包含添加成员所需字段，系统用户管理接口仍为管理员专用。已完成本地、浏览器及正式 NAS 验收，见 [验收](ACCEPTANCE-v1.14.1.md)。

- 2026-12-02，v1.14.1 已完成 NAS 原生及生产验收，成员管理现已在正式实例使用。v1.14.0 公开源码和双架构镜像核验完成。详见 [成员管理验收](ACCEPTANCE-v1.14.1.md) 与 [按用户查看权限验收](ACCEPTANCE-v1.14.0.md)。

### 创建和管理项目的可见范围

按[官方权限说明](https://help.fnnas.com/articles/v1/seek/seek-project-permissions)，两个入口均可选择项目可见范围。实测范围见 [v1.14.2 验收](ACCEPTANCE-v1.14.2.md)。

### 项目内解析 Eagle 素材包

v1.14.3 提供直接导入和项目内解析。两个 Eagle 社区实包揭示了文件夹显示为内部编号的问题。候选版修复了目录名，保留空子目录，并在同名冲突时支持换目标重试。[原有入口](ACCEPTANCE-v1.14.3.md) · [真实素材包验收](ACCEPTANCE-eagle-migration.md)

### 素材版本快捷操作

项目卡片右键支持添加版本，详情页支持本机上传或选已有文件。候选版还支持把本机修订文件直接拖到目标卡片，确认前可取消，提交回执丢失后可重试。[桌面浏览器验收](ACCEPTANCE-local-version-drop.md) 版本管理支持鼠标、触摸拖动及上下移按钮。[官方版本说明](https://help.fnnas.com/articles/v1/seek/seek-add-version) · [逐项验收](ACCEPTANCE-v1.14.4.md)
