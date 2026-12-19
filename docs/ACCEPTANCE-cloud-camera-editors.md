# 交付、相机审阅、网页采集和剪辑代理

2026-12-19 · 基于 v1.17.0 和[上一轮审阅改动](ACCEPTANCE-review-comparison.md)的源码候选。按[飞牛 Seek 公开功能](https://fnnas.com/seek)核对了以下操作。测试使用独立项目和数据库。正式 NAS 和公开镜像未更新。

## 客户对比两个云缓存版本

分享时同时开启历史版本与视频云缓存，在交付页查看各版本进度。客户可在对比视图查看两侧播放来源。某侧请求失败或超时，播放器只把该侧切回相同版本、相同画质的 NAS 地址。指定交付版本和不开放历史版本的链接继续限制其他版本。单次上限为 20 项素材和 20 个视频版本，每个缓存文件最多 512 MB，单分享最多 4 GB。

- 用本地私有 rclone S3 端点和 Chrome 运行 `scripts/test-cloud-delivery.py`。两个历史版本均已上传并通过对象检查，单版本字节核对一致，单独修复后两版均可用。正常播放收到两路 206。
- 分别注入单侧 403 和超时，均只切换受影响的一侧。跳转和继续播放通过。撤销后原应用票据返回 403。已经签发的存储端短期地址可能持续有效到期。
- `tests/test_cloud_progress.py` 覆盖指定版本、归档、无关素材、版本上限及权限。本轮未用公网云厂商测跨网性能。

## 相机原片与审阅导出

在没有可用代理的 R3D、X-OCN、MXF、NEV 或 CRM 版本打开「配对审阅视频」。项目所有者或管理员选择完整 MOV/MP4，核对原片帧率和总帧数。上限 512 MB、4096×2160 像素总量、240 fps、4 小时。支持 24000/1001 等精确分数。入库前检查帧数、帧率、转码后逐帧时间戳、原件状态、权限和版本，再生成网页代理、480p、720p 及海报。

同帧数的不同镜头需要人工核对内容和起止点。配对会改变该版本的现有客户预览，原片及下载权限保持不变。点「已配对」可解除，误配时也应核查已有分享，按需撤销、清理或刷新云缓存。

| 实测原片 | 审阅输入 | 浏览器 |
|---|---|---|
| RED ColorDots R3D | 自动解码 10 帧，24000/1001，转码时禁用手动配对，成功后隐藏入口 | Chrome、Firefox |
| RED F099 R3D | Resolve 渲染的单帧样本，24000/1001 | Chrome、Firefox |
| Nikon Z 8 NEV | 相机同名 MP4，279 帧，60000/1001 | Chrome |
| Canon C70 CRM | MOV，852 帧，25 fps | Chrome |

`scripts/test-camera-pair.py` 对手动配对组检查错误帧数、损坏输入、团队解码、原件下载 SHA-256、拒绝重复覆盖、客户普通及文件水印播放、撤销票据、解除配对、过期页面和重复解除。自动解码组还检查尝试用同名 MP4 覆盖已有代理时返回 409。原片哈希一致。另有单测在渲染过程中撤销权限并验证不会发布。X-OCN 仅用索引夹具测试权限，未测试实际 Sony 原片。本功能依赖匹配的审阅视频，不提供厂商 RAW 解码。

## 剪辑软件关联

在「剪辑代理 → 如何在剪辑软件中关联」下载 `editor_link.py`。在剪辑电脑上将新版 ProRes 包解压到原片旁，或使用已授权的自动写入。保留隐藏目录 .nasAIProxy。进入原片目录运行，参数中的文件名换成本机实际路径。1080p 代理加 `--profile 1080p`。

```sh
python3 editor_link.py --fcpxml review.fcpxml -o linked.fcpxml clip.mov
python3 editor_link.py --premiere -o attach.jsx clip.mov another.mov
```

- Final Cut 的输入需先定位到本机原片。工具在原有 [media-rep](https://developer.apple.com/documentation/professional-video-applications/media-rep) 旁加入代理引用。Premiere 生成可检查的 JSX，需在支持 JSX 的环境中确认后运行，按完整原片路径调用 [attachProxy](https://ppro-scripting.docsforadobe.dev/item/projectitem/#projectitemattachproxy)。现有代理跳过，不会自动保存工程。生成的文件含本机路径，勿公开分享。
- 清单检查原件和代理字节数、首中尾各 64 KiB 的抽样摘要、文件名、版本目录、帧率、帧数、时间码和声道。抽样用于防止常见误配，无法发现所有字节变化。多版本目录、符号链接、旧清单或不匹配的媒体会停止关联。旧包可继续手动关联或重新生成。输出文件不覆盖。
- `scripts/test-auto-editing-export.py` 在浏览器下载工具，使用自动导出的 25 fps、50 帧带音轨 ProRes MOV。核对 FCPXML 原片、代理路径和标记，模拟 Premiere 接口验证取消确认、目录同名和已有代理跳过、正确关联。未在 Final Cut 或 Premiere 桌面软件内导入。

## 网页采集 0.8.5

- 新增哔哩哔哩播放器和京东、淘宝、天猫商品图库识别。小红书、微博和 Instagram 限制在当前作品。淘宝、天猫只保留唯一有效的商品编号，删除其他查询参数。登录页和已识别的频控页停止采集。
- `scripts/test-browser-collector.py` 在 Chromium 159 和 Firefox 160 各通过 114 个受控页面用例。公开网页复测中，[飞牛在 B 站发布的介绍](https://www.bilibili.com/video/BV18fKh6REGG/)识别到对应封面，未提取受限视频流。京东实际访问触发频控，停止采集逻辑由本地用例验证。
- `scripts/test-social-file-import.py` 使用应用打包的两套扩展，分别在临时浏览器配置中选择本机测试 JPG、MP4。X、Pinterest、小红书、抖音、微博、Instagram、哔哩哔哩、京东、淘宝、天猫共 10 种来源，每个浏览器 20 个文件，已核对项目、来源、标签、原件字节。此测试未登录各个平台。Firefox XPI 为临时测试包，未经商店签名。

## ARM64 离线检索

在本机原生 ARM64 Linux 容器中用已发布的 1.17.0-media 镜像断网运行 `scripts/test-offline-inference.py`。从离线包校验并导入模型、视觉投影和运行程序，启动图片和文本两种推理。两张纯色图片和两个文本查询均得到 768 维向量，红、蓝正确配对相似度为 0.73436、0.72077，均高于交叉配对。验证了离线推理路径，未评估真实素材检索精度或实体 ARM NAS 性能。

## 回归记录

Mac 的 Python 3.11 全套测试 646 项，644 项通过，跳过依赖打包解码器的 GPR 与 JPEG XL。Intel NAS 使用在用镜像另起容器，断网且只挂载临时内存盘，646 项中 645 项通过，GPR、JPEG XL 均通过，仅跳过需要 Node 的浏览器地址分类测试，该项已在 Mac 通过。两端互补覆盖 646 项。最后调整的转码期间按钮状态由双浏览器实测。前端脚本语法、静态资源版本 v145、扩展包校验和发布检查通过。
