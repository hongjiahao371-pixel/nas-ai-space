# Changelog

All notable user-facing changes are recorded here. This project follows
Semantic Versioning.

## [1.25.0] - 2026-12-29

- Reduce model memory use on small ARM systems and resume interrupted photo indexing from saved captions in the light ARM profile.
- Coalesce simultaneous embedding requests and speed up repeated searches and searches for hyphenated identifiers.
- Route images by content, read Chinese and English with local OCR, and recheck ambiguous fields before using the full visual model.
- Group related indexing work and reuse local model processes within measured memory limits.
- Add optional Intel GPU and Rockchip NPU classification for supported UGOS devices.
- Check visual search candidates against identifiers, exclusions, indexed text and fingerprints.

## [1.24.1] - 2026-12-26

- Give FFmpeg host-side NV12 frames for Intel Quick Sync filters. Use the low-power H.264 bitrate mode supported by the Intel media driver, with classic QSV and software fallback.

## [1.24.0] - 2026-12-26

- Publish a shared amd64 and arm64 application with Intel media drivers on amd64 and an optional low-memory ARM deployment.
- Load local ARM models on demand, reuse the active worker, limit long prompts and release idle workers.
- Use Rockchip MPP for compatible H.264 proxies with software fallback. Add searchable RK3588 NPU image classifications while preserving manual captions.
- Include the ARM model gateway in the media image. Keep weights, device-specific drivers and private configuration outside the release.

## [1.23.0] - 2026-12-26

- Size JPEG thumbnails for the current card and display density, reuse full cache entries and prioritize visible cards.
- Select matching assets across pages, edit ratings and assignments in batches and check the selection again before applying changes.
- Browse by filters without a query, then save, edit or duplicate a personal smart album.
- Find discussions and export matching threads. Keep separate drafts for each version during review.
- Summarize client votes by asset and recheck downloads when a preview or its permissions change.

## [1.22.1] - 2026-12-26

- Attach design PDF pages to the writer before watermarking and retry hard-to-read QR codes with a different layout.
- Ship the 1.22 features with pypdf 7.2.0. Version 1.22.0 stopped at the dependency check before image publication.

## [1.22.0] - 2026-12-26

- Recover truncated preview caches, reduce large PNGs and use a short video cover probe with a seek fallback.
- Add seven days of local, admin-only runtime samples and a diagnostic export.
- Identify camera companions by take and segment, check known frame counts and timecodes and tolerate incomplete legacy metadata.
- Compare Resolve EDL, Premiere XML and Final Cut XML markers in the browser.
- Pause browser capture on sign-in prompts and recheck the selected post before import in clipper 0.8.8.

## [1.21.1] - 2026-12-22

- Ship the 1.21 features with Pillow's ImageMath fix for CVE-2026-137940 backported to 13.0.0.
- Version 1.21.0 was tagged but stopped at the dependency check before image publication.

## [1.21.0] - 2026-12-22

- Confirm the first scan scope, search mounted directories and resume partially completed setup.
- Prioritize visible thumbnails and reuse existing image and video previews across indexing and browsing.
- Add removable filter summaries, range selection and mobile filter drawers.
- Upload originals directly to an authorized project folder without overwriting files or losing new imports during a scan.
- Pair indexed review videos, test private S3 storage, adjust video cache limits and check editing timelines offline.
- Let the 0.8.7 browser extension retry failed batch items using local originals.

## [1.20.1] - 2026-12-21

- Keep equal-score visual search results in a consistent order when moving between pages.

## [1.20.0] - 2026-12-21

- Reuse verified image and document page embeddings for similarity search.
- Carry project and media filters into search and save library references in personal smart albums.
- Accept pasted and dropped image references and continue previewing across pages without losing edits.
- Count personal ratings across the entire share and jump to unloaded picks.

## [1.19.0] - 2026-12-20

- Search visual content by description, filter by project and similarity, and page through saved albums.
- Organize projects and folders, protect referenced directories, and browse consecutive previews with draft protection.
- Filter customer picks and comments, and copy a verified review invitation without including the access code.
- Update the browser clipper to 0.8.6 with per-project folders, stable queue destinations and duplicate URL hints.

## [1.18.1] - 2026-12-20

- Disable Add to Project while file details load and retain the selected file when creating a project.
- Show an empty upload area without prompting users to scan it.
- Test slow file requests and synchronize browser checks with mobile navigation and session expiry.

## [1.18.0] - 2026-12-19

- Confirm the installation folder or choose subfolders, recover failed scans and keep existing records when a directory becomes inaccessible.
- Streamline daily navigation and import scanned folders into a new project without copying originals or enabling future sync.
- Clear previous workspace state on account changes and restore project deep links after refresh.
- Compare audio waveforms and historical assets in team and guest views. Recover individual cloud video previews on failure.
- Pair camera originals with review exports, link editing proxies and optionally write ProRes copies next to originals.
- Update the browser clipper to 0.8.5.

## [1.17.0] - 2026-12-19

- Stream a temporary preview while a video proxy is being prepared.
- Schedule project folder intake and generate playback and ProRes proxies on arrival.
- Collect individual reviewer votes and export scores to Excel.
- Recommend a setup profile and import a single architecture-specific media model ZIP.
- Check delivery readiness and confirm reachability from a visitor device.

## [1.16.0] - 2026-12-18

- 客户选片按链接保留最新评级，支持分页、筛选、导出 Excel。项目支持星级区间、排序和智能文件夹。
- 资产水印支持独立 PNG、文字、位置和宽度设置，可将模板应用到新旧分享。关闭文件水印会同时关闭下载权限。
- 剪辑代理支持分版本打包下载，管理员可确认写入可写原片目录，遇到冲突保留已有文件。
- 管理员可跨页管理项目的 AI 索引范围、重建单个项目的素材索引。安装向导新增从 NAS 文件夹校验并导入素材检索模型。

## [1.15.1] - 2026-12-18

- 文档画面搜索支持 PDF、CDR、IDML、INDD 和三种 Office 格式，按文件合并命中页，支持分批索引和断点续跑。素材库与项目审阅都能翻页和按页查找相似画面。
- 项目可批量生成三档在线播放代理和两档 ProRes 剪辑代理。视频支持画质切换与续播，客户播放在云缓存超时时可回到原服务。
- 改进 DXF 透视视图、三维动画预览和剪辑标记核对，增加可选尼康原片解码工具。网页采集扩展 0.8.4 支持 X 和 Pinterest 原帖链接配合本机文件入库。

## [1.15.0] - 2026-12-12

- 可在原客户链接上修改下载、评论、可见字段和编辑权限。按交付版本限制旧预览及附件访问，支持带水印的 PDF 交付。
- 项目审阅支持画面区间批注、音频定位、批量关联剪辑原片和打印。项目素材支持标签管理及智能文件夹。
- 增加调色表搜索和色卡对比，改进 GoPro GPR、OBJ、源码和字幕预览。
- 内置网页采集扩展 0.8.2，支持逐项标签、提示词和上传记录。备份支持定时计划、位置选择和恢复点管理。

## [1.14.6] - 2026-12-02

- 网页采集扩展 0.6.2 识别抖音作品详情的新播放器。请重新下载并加载扩展。

## [1.14.5] - 2026-12-02

- 媒体库可自动生成浏览器可播放的视频和音频预览。VCD 的 MPEG 或 RIFF/CDXA 格式 DAT 文件按视频入库，普通 DAT 数据文件仍归为其他文件。
- 尼康 NEV 和佳能 CRM 可识别为视频，原片解码效果待实机素材验证。

## [1.14.4] - 2026-12-02

- 项目素材右键菜单支持添加版本；可直接上传文件或选择资料库文件。版本拖拽排序与原有上下移按钮均检查当前版本顺序。

## [1.14.3] - 2026-12-02

- 项目文件夹提供 Eagle 素材包导入入口。已上传的素材包可通过卡片按钮或右键在所在目录解析。

## [1.14.2] - 2026-12-02

- 新建项目默认仅授权成员可见。管理员可在创建时勾选全员可见，也可在项目成员页更改范围。
- 可见范围独立保存，已有的目录关联、AI 设置和单独成员授权继续生效。

## [1.14.1] - 2026-12-01

- 项目所有者和经理使用项目范围内的成员管理接口，修复普通账号打开成员弹窗被系统用户接口拒绝的问题。
- 固定展示系统管理员的实际项目权限；候选账号支持搜索和分页，只返回添加成员所需信息。停用账号、系统权限及全员可见的剩余权限均明确提示。

## [1.14.0] - 2026-12-01

- 管理员可在用户列表查看每位用户的项目权限，支持项目名称搜索和分页，显示具体角色与授权来源。
- 停用账号保留授权配置并明确标示无法访问；权限总览为只读，继续使用项目成员管理修改授权。

## [1.13.2] - 2026-12-01

- 采集扩展 0.6.1 按 X 正文帖子的时间链接确认作品归属，排除推荐、引用与页面级无归属媒体，支持图片／视频子页；正文未加载时提示重试。
- 重新扫描失败会清空旧候选和选择，避免误收上次页面的内容。没有扩大扩展权限，也不绕过站点访问限制。

## [1.13.1] - 2026-12-01

- 修复 EIP 被识别为图片却无法预览的问题：在有界隔离进程中读取包内唯一 RAW，原件和 Capture One 调整文件保持不变。
- 媒体库、审阅及客户页注明原片预览未应用 Capture One 调整；损坏、多原片、加密及超过限制的包明确失败。

## [1.13.0] - 2026-12-01

- 可按版本、可见范围、处理状态和排序复制或下载修改提示词，保留回复、画面位置、画笔与附件引用。
- FCPXML 采用独立原片时间线和有理数帧时长，读取原片起始时间码；冲突时间码、越界评论和无法核对的旧索引明确报错。
- 多个版本打包下载；FCPXML 面向 Final Cut Pro，Resolve 审阅标记继续使用 EDL。桌面实测与未验证边界见对应验收记录。

## [1.12.1] - 2026-12-01

- 客户地址增加本机／私有网络／HTTP 提示与匿名访问检查页；显示当前连接、品牌和版本，支持重试。
- 品牌设置和分享入口提供直接检查；补充 HTTPS／VPN／反向代理上手指南，严格验证地址格式。

## [1.12.0] - 2026-12-01

- 采集扩展 0.6.0 可独立保存原图、直接视频和 SVG 到电脑，附带可选的来源、标签和提示词说明文件。
- 新增缩略图工作台、类型筛选、尺寸调整、Shift 连选、有界自动滚动和整页截图；完成或取消后恢复页面，失败项保留供重试。
- 支持选择项目内文件夹和填写标签；项目采集密钥、撤销及跨项目限制保持，静态 SVG 原件保留并验证。
- 新增显式图片生成提示词、NAS／自选模型服务、图生文偏好和逐图保存；关闭采集页面后不保留外部模型密钥。
- 实测与未完成边界持续记录在 `docs/ACCEPTANCE-v1.12.0.md`；Safari 继续跳过。

## [1.11.1] - 2026-12-01

- 修复缩略图接口缺少格式定义导入导致所有图片／视频封面返回 415；增加真实图片、视频、缓存复用和原件不变的接口回归。
- 包含 1.11.0 的设计文件、模型与采集快捷键验收；1.11.0 在正式封面检查发现问题后中止发布，最终交付使用 1.11.1。

## [1.11.0] - 2026-12-01

- 新增 DWG 常见图元、Blender 基础网格与二进制 USDC／USDZ 静态场景预览，覆盖媒体库、项目审阅与客户链接。
- 新增 CDR 页面、IDML 及 INDD 兼容排版预览；自动转换为独立 PDF，同一源文件跨入口复用。保留原件，阻止外部文件和远程图片读取。
- 修复二进制 USD 内联 double3 位移、IDML 非居中页面偏移和缺失字体导致的后台等待；增加解码大小、进程期限、取消及损坏文档检查。
- 新增解码器许可、固定版本源码与公开镜像中的源码分发。保留严格页面安全策略，浏览器无需外部解码 CDN。
- 具体格式边界与验证状态见 `docs/SEEK-ALIGNMENT.md` 和 `docs/ACCEPTANCE-v1.11.0.md`。Safari 仍跳过，专有相机格式和复杂排版没有宣称完全等同原软件。

## [1.10.0] - 2026-11-30

- 新增 720p／1080p ProRes Proxy 剪辑代理，逐帧核对恒定帧率、时间码与音频结构；支持任务取消、ZIP 下载、授权可写目录的原片旁导出和缓存清理。
- 新增 STEP／STP、IGES／IGS、BREP／BRP、IFC、3DM、DXF 浏览器预览；模型预览扩展到媒体库与客户链接。
- 增加 JPEG XL 图片识别与兼容预览。CAD 解码器同源托管，维持严格页面安全策略，随包提供许可及相应源码。
- 修复同一素材预览请求重叠时出现重复播放器或旧响应覆盖新内容，新增可重复的浏览器回归检查。
- 验收范围与尚未对齐项见 `docs/ACCEPTANCE-v1.10.0.md` 和 `docs/SEEK-ALIGNMENT.md`。Safari 仍跳过。

## [1.9.0] - 2026-11-30

- Add permission-preserving workspace links for folders, files, versions and comments.
- Synchronize video comparisons and let reviewers select both versions.
- Add customer brush comments and fix drawing coordinates and time visibility.
- Extend local point-cloud/model previews; unify font and special-image previews.
- Automatically prepare incompatible audio and normalize missing channel layouts for AAC previews.
- Fix Firefox review viewport sizing. See the Seek alignment and acceptance records for limits.

## [1.8.1] - 2026-11-30

- 默认 Ollama 及 AMD ROCm 镜像从 0.30.8 更新至包含上游 AMX 构建修复的 0.32.3，模型名称与权重保持。
- 原生运行检查直接读取安装配置，记录 CPU、镜像摘要、服务版本和两种模型实际使用的后端。
- 增加同一 AMX 主机上的旧版失败与新版推理对照检查；非 AMX 主机、空缓冲区和普通 CPU 回退不计为 AMX 验收。

## [1.8.0] - 2026-11-30

- 升级 pypdf 至 6.21.4，修复已披露的 PDF 解析与对象复制漏洞；专用镜像也从同一锁定版本安装。
- 项目素材页新增分页、组合筛选、框选和跨页选择、批量标签与状态、移动归档、版本管理及共享智能文件夹。
- 审阅支持评论回复、解决状态、画面锚点、项目自定义状态与筛选导出；交付链接可锁定版本，设置品牌、水印、二维码及客户可编辑字段。
- 视频按需自动生成浏览器代理和 480p／720p 副本；Office 使用本地 LibreOffice 生成保留排版的 PDF，支持客户预览和逐页水印。同一源文件跨入口复用转换任务。
- 新增专业图像与三维素材预览、LUT、Eaglepack 导入、Premiere XML 与 Resolve EDL 交换，以及可选私有 S3 视频缓存管理。
- 项目可绑定 NAS 目录并保留层级，支持成员只读访问和项目范围 AI 排除。
- 网页采集扩展 0.5.1 支持原图、链接、区域截图、批量采集和快捷命令；首次连接后继续操作原网页。
- Safari 浏览器内采集、Premiere 桌面导入及厂商授权 RAW 解码的验收边界见版本说明。

## [1.7.3] - 2026-10-28

- 发布应用和素材服务的 amd64 / arm64 双架构镜像，ARM64 Linux 默认使用 CPU。
- 素材运行程序按架构选择同一固定版本并校验 SHA256，缓存按架构隔离，保留共用模型权重。
- 安装、维护、程序回退检查架构，避免 ARM64 下载旧的 x86 镜像；明确拒绝 32 位 ARM 和未适配的加速方案。
- 增加原生 x86-64 与 ARM64 容器测试，包括应用接口、合成素材和真实模型推理；不把这些结果作为所有 ARM NAS 的性能保证。

## [1.7.2] - 2026-10-28

- 增加经恢复包和全量向量摘要校验的可选内存检索配置，保持原数据卷及模型不变，不调整备份优先级。
- 配套 Jarvis 后端区分探测超时与授权失败，保留短期已验证能力，避免一次探测失败拦截后续查询。
- 配套 Jarvis 素材任务与回答记录合并为原子提交，减少重复磁盘同步，持久化强度不变。
- 短词素材检索增加类型和修改时间复合索引，减少排序前的整类扫描，保留候选排序与权限过滤。
- 配套 Jarvis 任务轮询读取按设备隔离的有界提交快照，旧记录回退只读连接；仅返回 FULL 提交成功的结果。
- 可选只读程序页驻留保护实际运行的检索程序映射，容量、权限与身份校验不足时显示未就绪；应用保持原内存额度并禁用交换空间。
- 配套 Jarvis 短只读查询有界合并接收和结果提交，慢查询沿用同一次请求；失败回滚、取消和授权检查保持。

## [1.7.1] - 2026-10-25

- 文字查询使用独立常驻模型进程，复用相同权重；视频、音轨继续使用原多模态进程。
- 为类型、媒体库与文件编号建立筛选索引，保留原始向量、内容和权限范围。

- 备份校验流式核验向量快照，避免把恢复包解压到较小的内存临时盘；同盘打包复用不可变快照，减少一次整文件复制。数据库完整性与逐文件摘要校验仍执行。
- 交互查询以跨进程共享锁通知素材索引器让行，移除每次新查询的两次 SQLite 持久写入；进程退出自动释放，不改变资料或向量。
- 素材优先检索重叠执行独立的文字与素材向量读取；限制后台请求数，繁忙时保留串行路径，候选合并、排序和权限检查保持一致。
- 将查询向量缓存锁与模型请求锁分离，已有缓存不再等待无关模型请求；接口附带分段耗时用于诊断。

## [1.7.0] - 2026-10-23

- 修正 Intel Corporation 被 ATI 子串误判为 AMD 的硬件识别；补充下载网络设置与明确的重试提示。

- 浏览器安装与维护向导、完整素材检索自动准备、应用内点选资料目录。
- 经校验的正式版升级与程序回退，统一 Git / 压缩包安装；双索引完整恢复保留旧数据。
- 新用户从空环境安装与生命周期验收结果单独记录。

## [1.6.5] - 2026-10-11

- 可选 `media_first=true` 优先使用直接素材向量，有有效候选时跳过串行Qwen；无候选、陈旧或服务失败时仍走原文本回退。默认完整融合保留。
- 常规搜索权限使用现有原生媒体库过滤，不再把相同授权展开成全量文件编号重复查询。日期、人物、事件等附加条件保留SQL下推与原权限检查。
- 新增媒体优先、回退、空授权和API过滤的回归；速度须区分首次模型输入、客户端缓存与语音合成，不将热缓存当新问题速度。

## [1.6.4] - 2026-10-11

- 新增按媒体库授权的应用只读密钥：仅检索、问答、看图与预览，服务端默认拒绝管理及修改接口；支持撤销和到期，数据库只存摘要。
- 用户与权限页面支持创建、复制一次性密钥和撤销。前端资源 v56。
- 视频可保存已观看的人工确认时间点，同一描述优先返回该画面；明确保留原模型首位，素材版本变化后失效。
- 镜像补齐 Ghostscript，浏览器内置本地 Draco WASM 解码器，无需外部 CDN。
- 修正 Jarvis 工具注册状态的验收表述；生产接入与视频细节核对将在部署后记录实际结果。

## [1.6.3] - 2026-10-11

### Fixed
- Distinguish processable work from terminal failures; a drained queue no longer advertises an ETA for files that require manual recovery.
- Scope terminal-failure counts to visible libraries and current source revisions.
- Add an authenticated administrator-only single-file media retry, preserving other failed files.
- Audio segment end timestamps use the actual decoded PCM length rather than the requested window.

## [1.6.2] - 2026-10-10

### Improved
- Optional file-scoped refinement reuses up to six indexed candidates and reads at most two additional actual boundary frames, ranks them by media similarity and exposes playback alternatives without changing either index.
- Newly processed videos include bounded opening/closing samples. Existing indexed files remain valid; no automatic library rebuild.
- Validate PCM samples before embedding; optional audio failure preserves successful visual points and records permission-scoped partial-coverage warnings.
- Snapshot creation uses a bounded longer timeout; interrupted downloads are never published or used to expire verified backups.
- Same-generation retries remove obsolete extra media points after successful publication.
- Truncated images remain failed with actionable backup-recovery guidance; no missing bytes are fabricated.

### Limits
- Refinement is an optional sampled visual search, not verified counting, OCR or full-video action recognition. Independent audio quality and whole-library retrieval quality remain unverified.

## [1.6.1] - 2026-10-08

### Added
- File-scoped video moment search, chronological sampled-frame browsing and authenticated actual-frame previews with direct playback seeking.
- Bounded in-memory previews, permission/revision validation and stale dialog-response protection.
- Authenticated integration capability discovery and bounded, non-persistent image questions; async Jarvis backend client with source-aware search, evidence questions and candidate video moments.

### Notes
- Candidate frames support visual verification; fine counts and UI states still require review. No extra visual-model inference is added to ordinary search, and neither index needs rebuilding.

## [1.6.0] - 2026-10-08

### Added
- Direct image query uploads with normalized region cropping and permission/revision checks.
- Independent media index controls (pause/resume, processing window/order, bounded retries and recent throughput/ETA), shared interactive leases and two-service ops monitoring.
- Coordinated metadata and dual-vector recovery sets, integrity verification and restoration into a fresh isolated environment.
- Bounded scene-aware video samples and audio-track vectors, non-destructive video clip export/download.
- Native DOCX, PDF and PPTX artifact downloads and an optional durable webhook outbox.

### Fixed
- Visual retrieval scores no longer depend on generated-caption keyword coverage.
- HEIC/HEIF/AVIF caption upgrades always convert to JPEG; terminal failures can be retried explicitly.
- Coverage separates completed and inapplicable stages, vector backups expire after 48 hours, galleries collapse unused inspectors and unchanged scans can be hidden.

## [1.5.0] - 2026-10-08

### Added

- Optional local EmbeddingGemma 2 direct image, sampled video-frame and sampled
  audio-segment retrieval, stored in a separate 768-dimensional collection.
- A restartable background media indexer with source-change detection, memory
  headroom protection, retry backoff and permission-scoped coverage status.
- Media provenance and matching video/audio timestamps in search results.

### Fixed

- Continue semantic retrieval even when the first lexical search returns no
  candidates, so caption omissions cannot prevent direct-media discovery.
- Preserve direct-media matches when a text-only reranker has insufficient
  caption evidence; retain text search when the optional model is unavailable.
- Update pypdf to 6.19.0 to resolve the eight advisories reported by the release
  dependency audit, including the NAS appliance patch image.

## [1.4.1] - 2026-08-27

### Added

- Preflight checks for Docker-storage headroom, GHCR, Docker Hub, the Ollama
  registry and the exact prebuilt application manifest.
- `scripts/nas-ai restore` for verified SQLite rollback with an automatic
  pre-restore backup and post-restore Qdrant consistency repair.
- A recoverable `scripts/nas-ai uninstall` command that removes containers and
  the Compose network while preserving configuration, files, databases and
  model/vector volumes.
- A versioned release archive and `SHA256SUMS` file attached to every GitHub
  Release.

### Changed

- The quick start now distinguishes five-minute configuration from the longer
  first image/model download, and puts the x86-64 support boundary before the
  install commands.
- Setup rejects media, upload and recycle roots that are equal or nested, which
  prevents an accidental writable overlap with the source library.

### Fixed

- New-user diagnostics now surface low disk space and blocked registries before
  a long first-start attempt.
- SQLite backups no longer fail on NAS bind mounts whose ACL permits file
  creation but rejects changing the backup directory mode; each backup and its
  verification marker remain restricted to mode `0600`.

## [1.4.0] - 2026-08-27

### Added

- Apache-2.0 project license, third-party notices, security policy and
  contribution guide.
- `scripts/nas-ai` guided setup, hardware profile selection, preflight doctor,
  lifecycle commands, application backup and safe update workflow.
- Beginner quick start, hardware decision table, public-release checklist and
  continuous-integration checks.
- Tagged releases publish a prebuilt x86-64 application image; installation
  falls back to a local build if the registry image is unavailable.
- First-use checklist that guides a new administrator from media-library setup
  through scan, indexing and first search.

### Changed

- Public documentation no longer contains private repository names, production
  backup filenames or appliance-specific absolute paths.
- Release and dependency configuration is validated automatically before a
  public build is accepted.
- First-start guidance now includes container-image disk requirements and
  resumable restart instructions.

### Fixed

- `NAS_AI_BUILD_LOCAL=true` is honored when stored in `.env`, while an exported
  shell value still takes precedence.
- Mobile home-page search examples wrap instead of clipping the final example
  beyond a narrow viewport.
- Clean installations run the application with the setup user's UID and GID,
  so private host data directories remain writable without restoring container
  root capabilities.

## [1.3.2] - 2026-08-25

### Fixed

- Full reindex processes the complete requested scope and rejects conflicting
  index tasks.
- Index task deduplication is scoped by library, kind or exact file set.
- Background workers recover from transient SQLite startup and cleanup errors.
- Public project reviews paginate beyond 200 assets.
- Video review uses the real frame rate.
- Concurrent uploads cannot overwrite files with the same name.
