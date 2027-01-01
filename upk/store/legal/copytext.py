"""English and Simplified Chinese copy shared between the five offline pages."""

VERSION = "2027-01-01.1"
DATE = "2027-01-01"
PROJECT = "https://github.com/hongjiahao371-pixel/nas-ai-space"

# Each pair holds Chinese and English. Each entry covers one data flow or action.
# Lists are independent pages, also included in the policy for offline reading.
PAGES = {
    "privacy": ("隐私政策", "Privacy policy"),
    "terms": ("用户协议", "Terms of use"),
    "collected": ("已收集个人信息清单", "Personal information collected"),
    "shared": ("个人信息共享清单", "Personal information shared"),
    "sdks": ("第三方 SDK 清单", "Third-party SDKs and components"),
}
INTRO = {
    "privacy": (
        "这份政策适用于绿联应用中心的 NAS AI Space。素材库位于你连接的 NAS 上。目录由设备管理员指定，你可以仅用本地功能。请在上传、审阅或分享前了解哪些人能看到资料。",
        "This policy covers NAS AI Space for the UGREEN App Center. Your library lives on the NAS you connect to. Its administrator selects the folder. You can use local features alone. Check who can access your material before uploading, reviewing or sharing it.",
    ),
    "terms": (
        "本协议适用于 NAS AI Space 工作台、项目成员和受邀审阅者。请同时阅读独立的隐私政策，了解信息使用范围及如何改变选择。",
        "These terms cover the NAS AI Space workspace, project members and invited reviewers. The separate privacy policy explains how data is used and how to change your choices.",
    ),
    "collected": (
        "以下清单说明不同功能可能处理的信息、来源和用途。实际涉及哪些项目取决于你使用的功能和管理员配置。可选信息无需提前提供。",
        "These entries describe the information each feature can process, its source and purpose. Actual use depends on your actions and the NAS configuration. You need not supply optional data in advance.",
    ),
    "shared": (
        "请先核对接收方、权限、地域和链接有效期。只在必要范围内分享。仅本地模式仍允许你向授权成员与审阅者提供资料。",
        "Check the recipient, permissions, location and link expiry. Share only what is needed. Local mode still lets you make material available to authorized members and reviewers.",
    ),
    "sdks": (
        "本清单按功能说明涉及资料处理的工具、处理地点和去向。标准配置未接入广告、第三方行为统计或推送 SDK。离线组件在 NAS 或浏览器处理资料，使用它们无需把资料交给组件作者。",
        "This list groups components by the data they handle, purpose and destination. The standard configuration has no advertising, third-party analytics or push SDKs. Offline components process content on the NAS or in the browser without sending it to their authors.",
    ),
}

CHOICE = (
    ("选择与撤回", "Choice and withdrawal"),
    [
        ("首次访问时，选「仅使用本地功能」即可登录、搜索、调用本地模型、管理项目和审阅。也可关闭页面暂不使用。选「同意并启用联网采集」后，可主动发起网页采集。开启此项不会自动提交素材给外部模型。",
         "On first visit, choose 仅使用本地功能 (local features only) to sign in, search, use local models, manage projects and review material. You can also close the page. 同意并启用联网采集 (enable online capture) lets you initiate web capture. Choosing it does not automatically send files to an external model."),
        ("本浏览器的选择有效期为 30 天。可随时在「隐私设置」切回仅本地，或点「撤回选择」退出本浏览器的登录并重新选择。两项操作都会撤销本浏览器签发的采集密钥。其他浏览器的选择、成员账号、已入库内容、已有分享和此前交给他人的副本不随之删除。需要停止授权时，请同时撤销相关链接、密钥和扩展权限。",
         "Your choice lasts 30 days in this browser. Open 隐私设置 (privacy settings) to switch to local mode or use 撤回选择 (withdraw choice) to sign out and reset this browser’s choice. Either action revokes capture keys issued by this browser. This does not erase other browsers’ choices, member accounts, imported data, existing shares or copies already sent. Revoke related links, keys and extension permissions separately."),
    ],
)
RETENTION = (
    ("存放与保留", "Storage and retention"),
    [
        ("原件保留在你选定的文件夹。上传副本、数据库、检索索引、缩略图、缓存、回收站和备份保存在 NAS 应用存储中。账号、项目记录和审计信息可持续保留至管理员按用途清理或删除相应存储。停止扫描、卸载时选择保留数据、撤回浏览器选择，都可能留下这些记录。",
         "Originals stay in the chosen folder. Uploads, databases, indexes, thumbnails, caches, recycle items and backups use NAS app storage. Accounts, project history and audit records can remain until the administrator clears them or removes the relevant storage. Stopping scans, keeping data at uninstall or withdrawing a browser choice can leave records in place."),
        ("默认登录会话最长 30 天，可提前退出。后台清理结束的任务时默认保留最近 30 天内最多 2,000 条。自动备份默认每 24 小时运行，按类别轮换，默认保留 7 个恢复点。实际保留受运行和设置影响。导出副本和设备快照另行管理。",
         "Login sessions normally last up to 30 days and can end earlier on sign-out. By default, cleanup keeps at most 2,000 finished tasks from the last 30 days. Automatic backup runs every 24 hours by default, rotating up to seven restore points per category. Settings and runtime affect retention. Exports and device snapshots are separate."),
        ("退出后可在浏览器中清除本站数据。浏览器偏好、访客标识和本机草稿可能保留至清除时。清除后可能无法继续以同一访客身份修改选片。接收方可能已另存下载的文件。",
         "After signing out, you can clear site data in your browser. Preferences, reviewer identifiers and local drafts may persist until cleared. Clearing may prevent edits to previous selections as the same guest. Recipients may have saved downloads separately."),
    ],
)
SECURITY = (
    ("安全与异地传输", "Security and transfers"),
    [
        ("工作台通过账号、角色、资料库及项目授权限制访问，保存操作记录。请使用独立密码，勿转发凭据。保护 NAS 卷、备份、日志和管理权限。仅在可信网络使用工作台，远程访问请配置 HTTPS 和受限网络，勿把应用端口直接暴露到公网。",
         "Accounts, roles, library permissions and project permissions restrict access. The workspace records operations. Use a distinct password and keep credentials private. Protect NAS volumes, backups, logs and administrator access. Use a trusted network. For remote access, use HTTPS and a restricted network. Do not expose the app port directly to the internet."),
        ("本地模型在 NAS 上运行。工具未预设必须向境外传输素材的处理环节。若主动访问境外网站或向其他地区提供资料，请先确认实际接收地与对方规则，取得必要授权并完成适用的跨境手续。无法确认时请勿发送。",
         "Local inference runs on the NAS. The standard workflow does not require overseas transfers of files. Visiting an overseas site or giving people elsewhere access can involve transfers. Check the destination and recipient’s terms, obtain required permissions and complete applicable transfer procedures first. If unsure, do not send."),
    ],
)
RIGHTS = (
    ("查询、更正、删除与投诉", "Access, correction, deletion and complaints"),
    [
        ("请向提供账号或分享链接的管理员申请查询、复制、更正、限制处理、删除资料或注销账号。私下说明涉及的工作台、项目、时间与诉求，提供足以核实身份和权限的最少信息。管理员可修改显示名、停用普通账号、收回项目权限或关闭分享。停用后仍需另行处理记录和备份。",
         "Ask the administrator who supplied your account or link for access, a copy, correction, restriction, deletion or account closure. Privately identify the workspace, project, time and request. Share only what is needed to verify identity and authority. Administrators can change display names, disable member accounts, remove project access or close shares. Records and backups need separate attention."),
        ("可删除自己的对话，按权限处理评论或项目。管理员移除资料来源前应先解除目录绑定并处理项目素材和审阅附件引用。移除后仍要检查缓存、残留索引、回收站和备份。需要删除原件时，请由文件所有者在 NAS 中操作。",
         "You can delete your conversations and manage comments or projects as permitted. Before removing a source, administrators should clear folder bindings and resolve project and attachment references. Check caches, residual indexes, recycle items and backups afterward. Ask the file owner to delete originals on the NAS if needed."),
        ("遇到越权分享、侵权或涉及未成年人安全的情况，请立刻联系分享者或管理员，说明位置与时间，请其优先限制访问、核实并处理。也可在绿联应用中心的应用详情页举报。请勿在公开渠道发送私密图片、未成年人身份、含密钥的链接、密码或日志。",
         "For unauthorized sharing, rights violations or child safety concerns, contact the sender or administrator immediately. Indicate where and when it happened and ask them to restrict access promptly, investigate and act. You can also report the app on its App Center detail page. Never post private images, children’s identities, secret links, passwords or logs publicly."),
    ],
)
CHANGES = (
    ("未成年人和政策变更", "Minors and policy changes"),
    [
        ("本工具供管理素材的成年人及受邀协作者使用。未成年人应先征得监护人同意并在指导下使用。处理未成年人影像、声音、位置等信息前，请确保有权处理并取得必要的监护人同意。请勿公开儿童身份和活动地点。监护人可按上方途径申请限制或删除。",
         "The tool is for adult library administrators and invited collaborators. Minors should use it with a guardian’s consent and supervision. Obtain appropriate authority and any necessary guardian consent before handling minors’ images, voices or location. Do not publish children’s identities or whereabouts. Guardians may request restrictions or deletion as described above."),
        ("本版说明本地模式、联网采集选择、第三方组件和投诉方式。今后如有影响权益的实质变化，将更新版本并在应用内重新征求选择。请核对页面顶部的政策版本。",
         "This version explains local mode, online capture choices, third-party components and reporting. Material changes affecting your rights will be versioned and presented in the app for a new choice. Check the policy revision at the top."),
    ],
)

LISTS = {
    "collected": [
        (("账号与访问 · 使用工作台时", "Account and access · workspace use"), [
            ("管理员建立账号时设置用户名、显示名、角色、资料库权限和密码。安装用的初始密码由 NAS 管理，账号数据库保存密码校验值、账号状态、登录时间和会话记录，供登录和鉴权。访问密钥按授权范围和有效期使用。",
             "Account setup uses a username, display name, role, library access and password. The NAS manages the initial setup password. The account database holds password verifiers, status, sign-in times and session records to authenticate users. Access keys have defined permissions and lifetimes."),
        ]),
        (("设备与运行 · 连接和排障时", "Device and operations · connection and support"), [
            ("请求会带来源 IP、访问路径和浏览器请求头，用于响应请求、防滥用和限流。NAS 上可产生访问与错误日志。工作台为诊断和权限追溯处理设备架构、内存与磁盘用量、任务记录、操作者、时间、目标和操作结果。",
             "Requests include the source IP address, path and browser headers for delivery, abuse prevention and rate limiting. Access and error logs may be created on the NAS. Diagnostics and auditing use architecture, memory and disk usage, tasks, the actor, time, target and outcome."),
        ]),
        (("浏览器 · 使用界面时", "Browser · using the interface"), [
            ("浏览器保存登录和防伪造 Cookie、隐私选择、主题、布局、引导状态、附件草稿引用与会话标记。手动使用令牌时本地存储可保存令牌。浏览器平台信息用于显示快捷键。点击复制时才向剪贴板写入相应文字或链接。",
             "Browser storage may hold session and anti-forgery cookies, your privacy choice, theme, layout, setup state, draft attachment references, session markers and any manually entered token. Platform information selects shortcut labels. Copy actions write the chosen text or link to the clipboard."),
        ]),
        (("文件与位置 · 添加来源或上传时", "Files and location · adding sources or uploads"), [
            ("为列出和查找素材，工作台读取授权目录下的文件名、路径、大小、类型、修改时间和文件内容，记录指纹，并可监视已添加来源的变化。相册或录像可能含人像、声音、拍摄时间和精确 GPS 坐标。拍摄位置来自文件元数据，可用于地点或事件分组。应用不需要浏览器实时定位、摄像头或麦克风权限。",
             "For discovery and search, the workspace reads names, paths, sizes, types, modification times and contents in authorized folders, records fingerprints and can watch added sources for changes. Photos and recordings may include faces, voices, time and precise GPS coordinates. Place or event groups use file metadata. Live browser location, camera and microphone access are unnecessary."),
            ("请只选必要的文件夹。涉及他人、儿童或敏感位置时，先确认授权，必要时先移除元数据再导入。安装所选原件目录为只读。上传、新增评论附件或导入时会另存副本。",
             "Limit access to the necessary folder. Check permission for other people, children or sensitive places and strip metadata first if appropriate. The source folder is mounted read-only. Uploads, comment attachments and imports can create separate copies."),
        ]),
        (("本地分析 · 预览、建索引或提问时", "Local processing · previews, indexing and queries"), [
            ("可处理视频帧、音轨、文档与图片文字、搜索词、参考图、问题和引用片段，生成缩略图、转码副本、转写、图像描述、相似度向量、对话及输出文件。对话和个人收藏可被保存。标准配置关闭人脸识别，普通图片仍可能包含可辨认的人像。",
             "Frames, audio tracks, document text, text in images, search terms, reference pictures, questions and excerpts can produce thumbnails, transcodes, transcripts, descriptions, similarity vectors, conversations and exports. Conversations and favorites can be saved. Face recognition is off in the standard configuration. Ordinary images can still identify people."),
        ]),
        (("协作与审阅 · 参与项目或外链时", "Collaboration and review · projects and links"), [
            ("为区分版本、控制访问和汇总反馈，按操作处理项目与成员关系、状态、标签、版本、链接和访问校验、下载或审阅权限、昵称、批注、附件、选片及评分。访客浏览器可为每条链接保存随机标识及填写的名字，用于找回本机选择。",
             "Versioning, access control and feedback can use project membership, status, tags, versions, link credentials, download or review permissions, nicknames, annotations, attachments, picks and ratings. For each link the browser can store a random reviewer identifier and the entered name to recover local selections."),
        ]),
        (("联网采集 · 可选", "Online capture · optional"), [
            ("主动采集时可能处理来源网址、页面标题、所选文本、图片、视频或截图与目标项目。网址参数、截图与页面可能包含个人信息。请先移除无关内容和私密参数，避免采集登录状态或他人的会话。",
             "Capture may use the source URL, page title, selected text, images, videos or screenshots and the destination project. URLs, screens and pages may contain personal data. Remove unrelated material and private parameters. Avoid capturing login details or anyone else’s session."),
        ]),
    ],
    "shared": [
        (("工作台管理员与项目成员", "Workspace administrators and project members"), [
            ("为管理账号、排障和协作，管理员可按权限查看账号、操作记录及资料。获授权成员可访问相应素材、版本、评论、附件、评分和项目记录。管理员可在成员和资料权限中调整范围。请勿把个人文件夹加入不适合团队访问的资料库。",
             "For account management, diagnostics and collaboration, administrators have access to account data, operations and content within their permissions. Authorized members can access relevant files, versions, comments, attachments, ratings and project history. Review member and library access before adding personal folders."),
        ]),
        (("分享对象、审阅者与下载者", "Link recipients, reviewers and downloaders"), [
            ("发起分享后，持有有效链接及所需口令的人可按权限查看指定资料、评论或下载，分享者可收到访客提交的名字、选片和反馈。分享整个文件夹可能让以后加入的文件也可见。请选择最小范围并设置有效期。可在项目中关闭或删除链接，已另存的副本无法从接收方设备收回。",
             "With a valid link and any required passcode, recipients can view specified content, comment or download according to permissions. The sender can receive names, selections and feedback. A shared folder may expose files added later. Limit scope and expiry. Close or delete links in the project. Saved downloads remain with recipients."),
        ]),
        (("授权的客户端与扩展", "Authorized clients and extensions"), [
            ("启用联网采集后才可为扩展创建采集密钥，默认有效期 7 天。如另行配置接口或浏览器扩展，客户端可依密钥范围请求数据，或把选中的页面资料送到指定 NAS。扩展的站点访问、下载和外部服务设置由浏览器另行管理。确认目标地址与处理方。可以在工作台撤销密钥，在浏览器取消扩展权限。工作台的浏览器选择不会替你更改独立扩展设置。",
             "Extension capture keys require online capture consent and expire after seven days by default. If separately configured, clients may request data within a key’s scope or send selected page material to a chosen NAS. Browser extension site permissions, downloads and external services have separate settings. Check the endpoint and recipient. Revoke capture keys, integration keys and extension permissions as needed. Workspace privacy choices do not change separate extension settings."),
            ("如在扩展中手动选择自定义模型并点击生成提示词，扩展会把选中图片、文字偏好、模型名及你为该服务提供的 API 密钥发送到指定模型地址。外部服务按其规则处理资料。可只选本机模型，不要把 NAS 采集密钥当作外部 API 密钥。",
             "If you select a custom model in the extension and generate a prompt, the extension sends the selected image, text preferences, model name and any API key you supply for that service to the chosen endpoint. Its own terms apply. You can choose the local model instead. Keep NAS capture keys separate from external API credentials."),
        ]),
        (("用户选定的网站与服务", "Sites and services you select"), [
            ("主动采集、打开原网页或访问反馈网站时，相应站点及其内容服务商可能收到访问端的 IP、所请求的网址、时间和请求头。具体接收方由你打开或采集的地址决定。请检查域名并仅使用可信的加密连接。不使用采集、扩展或站外链接即可避免相应请求。此版本默认未配置外部模型、视频云缓存及 Webhook 通知。",
             "When you initiate capture, open a source page or visit support, the chosen site and its content providers can receive the requesting IP, URL, time and headers. The address you select determines the recipient. Check the domain and use trusted encrypted connections. Avoid the corresponding capture, extension or external link action to prevent those requests. External models, cloud video cache and Webhook notifications are not configured by default."),
        ]),
        (("主动提交的反馈", "Feedback you submit"), [
            ("如通过 GitHub Issues 提交问题，GitHub 和项目维护者能看到你提交的内容，公开帖子也可被其他人看到。使用绿联应用中心的举报入口时，绿联接收你提交的材料。请选择合适渠道，公开报告只写脱敏后的问题概要。",
             "GitHub and the project maintainers can see issues you submit there. Other people can read public posts. UGREEN receives material sent through App Center reporting. Choose an appropriate channel and keep public reports to a redacted summary."),
        ]),
    ],
    "sdks": [
        (("FastAPI、Uvicorn、Pydantic、SQLite", "FastAPI, Uvicorn, Pydantic and SQLite"), [
            ("NAS 本机接收并校验浏览器请求，处理账号、会话、权限、文件索引、项目、任务和审计记录。SQLite 在 NAS 上保存结构化数据。",
             "On the NAS these components handle and validate browser requests, accounts, sessions, access, file indexes, projects, tasks and audit records. SQLite persists structured data on the NAS."),
        ]),
        (("Qwen3、EmbeddingGemma、llama.cpp、Qdrant", "Qwen3, EmbeddingGemma, llama.cpp and Qdrant"), [
            ("本机模型服务处理图片、文本、查询和引用片段，用于描述、问答及检索。Qdrant 在同一 NAS 上保存和检索向量及相关标识。",
             "Local models process images, text, queries and excerpts for descriptions, answers and search. Qdrant stores and retrieves vectors and related identifiers on the same NAS."),
        ]),
        (("FFmpeg、PyAV、Whisper、faster-whisper、CTranslate2、Silero VAD、ONNX Runtime", "FFmpeg, PyAV, Whisper, faster-whisper, CTranslate2, Silero VAD and ONNX Runtime"), [
            ("NAS 上的音视频服务解码帧和音轨，生成预览、代理视频与语音转写。帧、音频片段和结果供本机处理和获授权用户访问。",
             "NAS media services decode frames and tracks for previews, video proxies and transcription. Frames, audio excerpts and output are processed locally and available to authorized users."),
        ]),
        (("Pillow、OpenCV、NumPy、rawpy、Tesseract、OpenColorIO", "Pillow, OpenCV, NumPy, rawpy, Tesseract and OpenColorIO"), [
            ("为缩略图、画面特征、色彩预览和文字识别，在 NAS 上读取图片、文件元数据、视频帧及文字区域，生成本地预览与搜索内容。",
             "Local image, colour and text tools read pictures, metadata, frames and text regions on the NAS to create thumbnails, previews and searchable material."),
        ]),
        (("文档与设计文件组件", "Document and design tools"), [
            ("pypdf、python-docx、python-pptx、psd-tools、resvg、fontTools、ReportLab、XlsxWriter 等在 NAS 上处理文档文本、图层、字体和项目数据，用于预览、抽取和导出。可用格式取决于本机运行库。",
             "pypdf, python-docx, python-pptx, psd-tools, resvg, fontTools, ReportLab and XlsxWriter process text, layers, fonts and project data on the NAS for previews, extraction and exports. Format support depends on the installed runtime."),
        ]),
        (("浏览器预览组件", "In-browser preview tools"), [
            ("Three.js、Draco、fflate、web-ifc、rhino3dm、occt-import-js、dxf-parser、LibreDWG 及 Blender、USD 读取工具在浏览器内解析已获准预览的模型、材质、图纸和几何数据，用于交互显示。",
             "Three.js, Draco, fflate, web-ifc, rhino3dm, occt-import-js, dxf-parser, LibreDWG and Blender and USD readers parse approved models, textures, drawings and geometry in the browser for interactive display."),
        ]),
        (("HTTPX、Botocore", "HTTPX and Botocore"), [
            ("HTTPX 按工作台配置与本机服务通信，可处理请求参数、文本和模型输入。Botocore 是对象存储客户端，标准配置未连接对象存储。单独配置视频云缓存会向所选存储端发送视频代理和对象信息，不属于本版本的默认流程。",
             "HTTPX sends requests, text and model inputs to configured services on the NAS. Botocore is an object storage client with no storage connected in the standard configuration. A separately configured cloud video cache would send video proxies and object metadata to the selected storage provider."),
        ]),
    ],
}

TERMS = [
    (("使用范围与账号", "Access and accounts"), [
        ("NAS AI Space 是独立开发的素材管理工具，由本机管理员安装和配置。它提供目录检索、本地分析、项目协作与授权审阅。绿联应用中心提供分发渠道。设备、网络、存储及第三方服务适用各自的规则。",
         "NAS AI Space is an independently developed library tool installed and configured by the administrator. It supports search, local analysis, collaboration and authorized review. The UGREEN App Center is a distribution channel. Devices, networks, storage and third-party services have their own terms."),
        ("请仅使用自己的账号或有效邀请，在授权范围内操作。管理员负责设置最小访问范围，检查成员权限并撤销闲置链接和密钥。请使用独立密码，发现凭据泄露时及时通知管理员并停止使用受影响的凭据。",
         "Use your own account or a valid invitation within its permitted scope. Administrators should limit access, check membership and revoke unused links and keys. Use a distinct password. If credentials leak, stop using them and alert the administrator."),
    ]),
    (("素材权利与协作", "Rights and collaboration"), [
        ("你保留自己依法享有的素材权利。上传、采集、索引、生成或分享前，请确认有权复制、分析和提供相关内容，尤其是含人像、声音、位置、客户资料或保密信息的文件。受邀查看、下载或评论不当然获得再发布或训练模型的许可。",
         "You retain your rights in your work. Before capturing, uploading, indexing, generating or sharing, confirm permission to copy, analyze and provide the content, especially faces, voices, location, client material and confidential information. Permission to review, download or comment does not by itself grant republication or model training rights."),
        ("请核对所选版本、接收对象、文件夹范围、下载与评论权限及有效期。关闭分享后接收方仍可能保有副本。浏览器扩展、网站和第三方客户端需要单独核对其权限、条款及数据流向。",
         "Check versions, recipients, folders, download and comment rights and expiry. Recipients may keep copies after closure. Review browser extensions, sites and third-party clients separately for permissions, terms and data flows."),
    ]),
    (("安全使用与内容处理", "Safe use and moderation"), [
        ("请勿传播违法、侵权、骚扰、欺诈、恶意或伤害未成年人的内容。不得冒用身份、规避他人访问限制、传播私密链接或干扰他人设备和数据。管理员应检查对外分享，对投诉及时核实，必要时先停用链接、限制成员权限、处理相关评论或移除违规内容，并允许当事人说明情况。",
         "Do not distribute unlawful, infringing, harassing, deceptive, malicious or child-harming material. Do not impersonate others, evade their access controls, leak private links or disrupt devices or data. Administrators should review outgoing shares, investigate reports promptly and, as appropriate, suspend links, restrict access, moderate comments or remove offending content. Give affected people a chance to respond."),
        ("未成年人使用时需监护人同意和指导。分享人应选择适龄内容，保护儿童身份，避免向不明对象开放互动。监护人可联系提供工作台或链接的管理员，要求限制访问或移除相关内容。",
         "Minors need a guardian’s consent and guidance. Share age-appropriate material, protect children’s identities and avoid interactions with unknown recipients. Guardians can ask the workspace or link administrator to restrict access or remove material."),
    ]),
    (("本地模型与运行条件", "Local models and operation"), [
        ("描述、问答、识别、转写和相似度结果可能出错。请比对原件并人工复核，尤其在交付、公开发布或涉及他人权益时。请勿把生成结果冒充经核实的事实或他人的原创作品。",
         "Descriptions, answers, recognition, transcripts and similarity results can be wrong. Check originals and review outputs before delivery, publication or decisions affecting others. Do not misrepresent generated output as verified fact or someone else’s original work."),
        ("模型、转码和索引会占用处理器、内存和存储。请预留空间，维护独立备份，升级或卸载前确认任务已完成并核对数据保留选项。只读访问原件无法防止设备故障、授权用户误删或已导出文件外泄。",
         "Models, transcoding and indexing consume processing time, memory and storage. Keep free space and independent backups. Before upgrading or uninstalling, finish jobs and check retention settings. Read-only access to sources cannot prevent device failure, deletion elsewhere or exposure of exports."),
    ]),
    (("软件许可与停止使用", "Licensing and ending use"), [
        ("项目自有开源代码按 Apache License 2.0 提供。第三方组件、模型、字体与素材保留各自的许可。此使用协议不限制开源许可授予的权利，也不改变第三方条款。再分发前请核对相关声明与许可范围。",
         "The project’s own open-source code is under Apache License 2.0. Third-party components, models, fonts and content retain their respective terms. These terms do not narrow open-source rights or change third-party licenses. Check notices and permission scope before redistribution."),
        ("你可以退出登录、撤销权限、请求停用账号或停止使用。管理员应处理遗留资料、有效链接与备份。适用法律赋予且不可排除的权利和救济保持有效。如有争议，请通过下列渠道反馈并保留必要的脱敏记录。",
         "You may sign out, revoke permissions, request account deactivation or stop using the app. Administrators should handle remaining data, active links and backups. Non-waivable rights and remedies under applicable law remain available. For disputes, use the channels below and retain only necessary redacted records."),
    ]),
]
