# 导出审阅与修改提示词

在项目中打开“导出审阅”；只处理一份素材时，从素材审阅侧栏打开“导出当前筛选”。后者沿用当前版本、处理状态和排序，再选择全部、对外可见或团队内部意见。

“复制修改提示词”会生成可核对的文本，同时复制到剪贴板；如果浏览器不允许复制，可从下方文本框手动复制。选择“修改提示词 · 文本”可下载同样的内容。内容包括意见、同可见范围的回复、作者、时间点和范围、画面位置、画笔数据及附件名称。附件内容不会嵌入，不会自动发送给外部 AI，也不会自动修改原素材。

在编辑前，从剪辑软件重新导出同一条审阅时间线的标记。展开[核对导入后的标记](ACCEPTANCE-editor-roundtrip.md)，分别选择工作台导出的原始文件和剪辑软件重新导出的文件。支持 Resolve 时间线标记 EDL、Premiere XML 和单段 FCPXML，可在浏览器内核对标记位置、标题与备注。

剪辑导出请选择软件对应格式：

| 使用位置 | 格式与操作 |
| --- | --- |
| DaVinci Resolve | EDL；在目标时间线使用“从 EDL 导入时间线标记”，并核对帧率和起始时间码 |
| Premiere Pro | XML；导入新的审阅时间线并关联同一版本原片，桌面端仍需验证 |
| Final Cut Pro | FCPXML；导入新的事件与审阅时间线并关联同一版本原片，桌面端仍需验证 |
| 归档与沟通 | PDF、Excel、CSV 或修改提示词文本 |

两条或更多意见从同一帧开始时，Resolve EDL 会生成一个「同帧审阅」标记。双击标记，可在备注逐条查看作者、意见和各自起止时间码。该标记延伸到最晚的结束边界。起点不同的意见各自保留独立标记，长评全文可在备注阅读。[Resolve 桌面实测](ACCEPTANCE-review-collisions.md)

如果剪辑时间线从各自的原片时间码开始，在「时间线起点」选择「按各版本原片时间码」。每份 EDL、Premiere XML 或 FCPXML 都会使用对应版本的起点和丢帧设置。旧素材首次导出可能需要读取原件。视频缺少时间码或记录相互冲突时，页面会指出素材和版本。剪辑工程另定了起点时，选「手动填写」并输入该工程的设置。[文件验收](ACCEPTANCE-review-source-timecode.md#按各版本原片时间码导出)

导出单个视频版本时，可在素材侧栏点「导出当前筛选」，选择 Premiere Pro 或 Final Cut Pro，填写剪辑电脑上的原片目录，例如 `/Volumes/Data/素材` 或 `D:\素材`。将该版本的同名原片放在这里，网络共享可使用已挂载的目录或盘符。浏览器会把这个目录写入下载文件。文件交给另一台电脑时，应使用那台电脑的目录；留空后也可在剪辑软件中手动关联。

Premiere XML 分别记录原片和时间线的起始时间码与丢帧模式。时间段可以结束在片尾，片尾是结束边界。请在时间线帧率与原片一致时核对。[导出实测](ACCEPTANCE-review-source-timecode.md)

导出带声音的视频时，Premiere XML 会携带原片音轨和声道顺序，立体声保留左右配对，其他多声道按独立输出写入。时间线保留先于画面开始的声音和画面结束后的尾音。每份时间线最多支持 32 个独立声道。[音轨实测](ACCEPTANCE-review-source-audio.md)

FCPXML 使用原片帧率、起始时间码与帧对齐的位置，不会合并到已有工程。多个素材版本分别导出，打包为 ZIP；解压后逐个导入。Apple 将普通标记定义为一帧，范围结束点保留在标记备注中。非视频意见使用有时长的空白片段，不会伪造媒体。

旧索引没有完整时间码时，导出会限时读取原片元数据，不改写数据库；原片离线、帧率无法读取、时间码冲突或评论超出原片范围会报错。大量旧素材导致超时，可按单个素材导出或先重建索引。

本轮 Resolve 21.2 实测可导入两组 FCPXML 的视频与时间线，但没有导入其中的审阅标记，因此 Resolve 审阅请选择 EDL。FCPXML 通过 Apple 1.10 DTD 校验不等于已经通过 Final Cut Pro 桌面验收；当前环境没有 Final Cut Pro 或 Premiere Pro。

格式依据：[Seek 评论导出说明](https://help.fnnas.com/articles/v1/seek/seek-comment-import)、[Apple FCPXML DTD](https://developer.apple.com/documentation/professional-video-applications/document-type-definition)、[Apple 标记说明](https://developer.apple.com/documentation/professional-video-applications/associating-ratings-keywords-markers-and-metadata-with-media)。
