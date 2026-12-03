# 剪辑导出的原片时间码与本机目录

2026-12-04。使用 25 fps 和 30000/1001 fps 两份 4 秒 MP4，在独立项目中提交第 37 到第 66 帧的客户意见。从团队审阅页下载 XML、FCPXML 和 EDL。正式 NAS 继续保留 v1.14.5，扩展 0.8.2 可独立使用。

| 核对内容 | 实测结果 |
|---|---|
| 原片起点 | 修复前，OpenTimelineIO 的 FCP7 XML 读取器将两份 XML 的原片起点都读为 0。修复后分别为 91,475 帧（01:00:59:00）和 109,662 帧（01:00:59;00），与 FFprobe 读取的原片时间码一致。 |
| 时间线和标记 | 将输出时间线起点改为 02:00:00:00 后，原片仍保留自己的起始码和丢帧模式。两份主意见仍从第 37 帧开始，结束边界为第 66 帧，正文完整。 |
| 片尾 | 将另一条意见设到片尾，旧 XML 把 100、120 帧的片段写成 101、121 帧。修复后两份文件的素材时长、时间线时长和意见结束边界分别为 100、120。对已知时长的原片，超出片尾的 XML、EDL 请求均返回可读的错误。 |
| 指定原片目录 | Chromium 和 Firefox 从“导出当前筛选”分别下载了两种帧率的 Premiere XML 和 FCPXML。文件中的地址均指向外置 Data 盘同一份 MP4，读取的原件逐字节一致。 |
| 路径与打包 | 中文、空格、百分号、井号和 & 均按文件 URL 编码。两款浏览器也验证了 Windows 盘符的编码。素材级意见和版本意见一起导出 FCPXML ZIP 时，保留了两个文件。单独的 FCPXML 和包内文件均通过 Apple 1.10 DTD 校验。相对路径显示错误并允许修改后再导出。 |
| 可选目录 | 留空时，下载文件与接口返回内容逐字节一致。目录只在剪辑电脑的浏览器内写入文件。切换到 EDL 时隐藏目录，两份有效标记文件与修复前逐字节一致。 |
| 旧索引与不可用原片 | 缺少时码信息的两种 XML，以及缺少帧率的 EDL，会限时读取原片。一个文件被多个版本引用时，每次导出只补读一次。失败会提示原因。回归检查确认原索引未被改写。 |

复测使用公开的 OpenTimelineIO 0.18.1、FCP7 XML 适配器 1.0.0 和真实浏览器下载。本机的 Windows 路径检查只覆盖文件内容。Premiere Pro 与 Final Cut Pro 桌面导入仍待相应软件。两份新 EDL 的 Resolve 原生标记回读仍待完成；原有 Resolve 实测见[历次进度](PROGRESS.md)。[Seek 剪辑导出流程](https://help.fnnas.com/articles/v1/seek/seek-comment-import) · [Apple 交换文件结构](https://developer.apple.com/library/archive/documentation/AppleApplications/Reference/FinalCutPro_XML/Elements/Elements.html)
