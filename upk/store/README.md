# NAS AI Space 绿联应用中心候选版

**2027-01-01 复核 · 1.25.0.0010 · 尚未送审。** 面向绿联 NAS 的 `nasync` 产品线，AMD64、ARM64 分包。当前运行在测试设备应用中心的版本仍为 [0009 开发包](../README.md)。两个构建都使用 `com.jvsheng.nasaispace` 和端口 18766，服务组成和权限不同。勿在生产设备上直接互相覆盖。

## 逐项对照

| 检查项 | 这轮处理和实测结果 | 仍需核实 |
| --- | --- | --- |
| [应用声明与依赖](https://developer.ugnas.com/cn/doc/tools/project-yaml) | 设置 UGOS 和 Docker 最低版本 1.20.0.0000、安装风险说明、目录用途、初始密码范围 8 至 512、源代码及支持页。核对实际生成的配置和两种架构的镜像标签 | 开发者中心的应用 ID 归属、名称和版本可用性，目标机型列表和文件大小限制 |
| [Docker 应用规范](https://developer.ugnas.com/cn/doc/backend/quick-start/develop-docker-app) | 去掉 0009 的 `cap_add`。无 privileged、宿主 PID/IPC 或宿主网络。额外去掉 Docker 控制套接字、硬件节点、本机代理与设备分类模型。只开放工作台端口，原件只读 | 资源调节、容器重启和硬件分类仅在开发版提供。候选版 CPU 推理速度可能较低 |
| [UGOS CLI](https://developer.ugnas.com/cn/doc/tools/ugcli) | 官方 CLI 1.1.0.31 双架构检查通过。Qdrant 以 0:0 初始化目录有一条警告。主服务和 Qdrant 仅在启动时处理自己的数据目录，随后降权。两机各 5 个服务首次启动和重建后均健康，实际主进程 UID 1000、有效能力为零、禁止提权 | 保留初始化说明，提交时核对平台对该警告的意见 |
| [隐私和可选功能](https://developer.ugnas.com/cn/doc/review/app-review/audit-key-points) | 增加[隐私政策](https://hongjiahao371-pixel.github.io/nas-ai-space/privacy.html)、[协议](https://hongjiahao371-pixel.github.io/nas-ai-space/terms.html)、[已收集信息](https://hongjiahao371-pixel.github.io/nas-ai-space/collected.html)、[共享清单](https://hongjiahao371-pixel.github.io/nas-ai-space/shared.html)、[SDK 清单](https://hongjiahao371-pixel.github.io/nas-ai-space/sdks.html)。5 个 HTTPS 页面无登录或跳转，实测返回内容与本地一致 | 页面按候选状态公开，真实运营主体和可私密受理举报的渠道仍未核实。需在目标地区复查网络可达性 |
| 权限与撤回 | 首次访问、分享页先展示选择。未选择时不加载工作台数据。仅本地模式可检索和审阅。联网网页采集需单独开启，撤回会失效相关密钥并退出会话。商店版不启用人脸识别和云端模型 | 选择按浏览器记录。撤回不删除已入库资料。应在访问者常用设备演练投诉、删除与备份流程 |
| [生成合成内容标识](https://www.cac.gov.cn/2025-03/14/c_1743654684782215.htm) | AI 成果页加提示。Markdown、Word、PDF、PowerPoint 导出实测均有可见提示和 AIGC 元数据，覆盖版本标识与缓存区分 | 运营者未确认时使用产品名。须按最终提供者复核字段、使用场景和其他输出。测试不等于合规认证 |
| [组件分发](notices-review.md) | 两种镜像均内置第三方声明和许可入口。每个架构的 29 个目标文件逐一校验，更新层的 150 个程序、界面、政策和扩展文件也与源码逐个比对。去掉硬件分类运行库及相关权重。与 Qwen 官方文件比较投影器的嵌入许可和 316 个张量。另备源码清单 | 核实最终许可、权属链、构建材料和随包或配套源码交付方式。不能只交依赖链接 |
| [图标、商店文案、审核步骤](listing/README.md) | 256 × 256 透明 PNG 图标，中英文介绍，5 张 1600 × 1000 真实界面截图。测试用 20 幅原创演示图，覆盖团队评论隔离、访客选片、撤销分享 | 后台选择适龄级别、展示机型、上架范围及实际所需截图。由运营者核实内容处置和未成年人保护 |
| [应用中心测试与发布](https://developer.ugnas.com/cn/flow) | DXP6800 Pro、DH4300 Plus 分别使用隔离目录、回环端口和实际候选镜像。每台首次 65 项，强制重建后 18 项，另测 JPEG XL 和 GoPro HERO6 原片预览。两套正式服务均未替换 | 0010 未经应用中心安装。正式送审前在可清空的授权设备分别做安装、启停、升级、保留数据重装和卸载。核查安装器实际权限、原目录、旧代理与回退。不要根据 0009 验收推定通过 |

### 语音依赖

在打包前对固定摘要的应用基础层替换语音解码适配器，移除 PyAV 及其附带的 FFmpeg 动态库和发行记录。检查所有层，防止旧文件仍留在下层。faster-whisper 使用系统 FFmpeg 读入工作台提供的音频流，保留上游 MIT 声明和本地修改说明。解码输入上限 512 MiB，单次输出最多 256 MiB 浮点 PCM，相当于 16 kHz 单声道约 70 分钟。超限报错，不按成功处理。更长录音请先分段。

## 正式申报前

按[开发者认证与披露规则](https://developer.ugnas.com/cn/doc/review/developer-identity/authentication-disclosure)及[审核要点](https://developer.ugnas.com/cn/doc/review/app-review/audit-key-points)准备，结合[禁止上架清单](https://developer.ugnas.com/cn/doc/review/app-review/prohibited)复核业务边界。应用没有面向公众的内容广场，用户可以生成访客链接。应如实申报外链、网页采集、语音转写、AI 生成和资料处理功能。

- 确认主体认证、真实运营者、专用非公开受理渠道、适龄标识和依法应披露的处置记录。勿在 Git 仓库、Issues 或公开页面放身份证、资质扫描件、私人账号、NAS 访问凭据。
- 中国大陆通用资料包括软件权属、ICP 许可或备案、应用备案、公安联网备案。生成式 AI 相关还涉及算法备案和安全评估。自托管、本地推理的适用范围由平台确认。可使用[咨询草稿](questions.md)，未获答复的项目保留待确认。
- 按[政策生成说明](legal/README.md)填写确认后的公开资料，更新政策版本、网站、包内页和内容生成者。重新生成并实测新的送审包，签名完成后不要修改包内文件。在开发者中心按产品线与架构分别上传，通过审核后再配置上架。

## 构建和复验

在仓库根目录使用 Python 3.11、锁定依赖、Playwright、Chrome 和 FFmpeg。构建使用 Linux 和开发者授权的 UGOS CLI，输入目录沿用[开发包基线和哈希](../README.md)。为避免误用，本次构建号 10 专用于商店候选版。

```sh
python -m unittest discover -s upk
python -m unittest discover -s upk/entry
python -m unittest discover -s upk/gateway
python -m unittest discover -s upk/store/sources
python upk/store/test_privacy.py --chromium "$CHROME"
python upk/store/legal/check_browser.py --chromium "$CHROME"
python upk/store/legal/render.py --verify-base https://hongjiahao371-pixel.github.io/nas-ai-space/
bash upk/pack.sh "$INPUT" "$OUT/amd64" amd64 10 --store
bash upk/pack.sh "$INPUT" "$OUT/arm64" arm64 10 --store
```

候选网页核对不会将缺少的主体资料视为已确认。对拟正式提交版本应额外执行以下命令，检查主体声明并比对部署页面。

```sh
python upk/store/legal/render.py --release --verify-base https://hongjiahao371-pixel.github.io/nas-ai-space/
```

双机验收记录保存在本次本地交付目录的 `Evidence/amd64` 和 `Evidence/arm64`。可用 `python upk/store/confirm_bundle.py "$DELIVERY"` 比对 UPK 整包摘要、三份镜像标识、运行服务、重建记录和逐项结果。记录核对不能替代应用中心签名检查。公开展示材料和内部测试记录分开保存。
