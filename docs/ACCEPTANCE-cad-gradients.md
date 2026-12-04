# CAD 渐变填充验收

候选版在媒体库、项目素材预览和客户分享页显示 DXF、DWG 内保存的预设渐变。覆盖线性、柱形、球形、半球形、曲面及后四类的反向样式。使用图纸中的两端颜色、旋转角度和偏移值，颜色可来自真彩色记录或 CAD 索引色。单色着色和明暗过渡使用制图软件保存的两个端点。格式字段与预设名称见 [Autodesk DXF 规范](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-DXF/files/GUID-C6C71CED-CE0F-4184-82A5-07AD6241F15B.htm) 和 [ObjectARX 说明](https://help.autodesk.com/cloudhelp/2019/ENU/OARX-RefGuide/files/OREF-AcDbHatch__setGradient_AcDbHatch__GradientPatternType_ACHAR_.html)。

| 验证项目 | 观察结果 |
| --- | --- |
| 旧版本复现 | 上一候选打开带渐变的工程 DWG 时只绘制边线并提示渐变暂未支持。只有渐变的 DXF 在三个入口均无可显示的几何。 |
| 真实工程 DWG | 读取公开 R2004 图中的两块渐变，与 DWG 自带缩略图核对左至右的颜色顺序、反向柱形的深色中心和倾斜方向。[原始样图](https://github.com/LibreDWG/libredwg/blob/d3a92b2a0c73ed0caade0741ae1368d7f886e6b0/test/test-data/2004/HatchG.dwg) |
| 九种预设 | 两款浏览器、三个入口实测居中、全偏移、中间偏移和旋转。一份包含九种预设的二进制 DWG 使用索引色，在相应位置的颜色与真彩色 DXF 取样一致。另与制图软件公开色板比较明暗位置和色带分布。[BricsCAD 色板](https://developer.bricsys.com/bricscad/help/en_US/V16/CmdRef/source/G/Gradient.htm) · [GstarCAD 使用指南，第 131 印刷页](https://cdn-sg-gw.gstarcad.net/gstarsoft_pdf/GstarCAD-2024-for-Linux-User-Guide.pdf#page=141) |
| 填充边界 | 带孔图中央保留背景，旋转 90 度后两端颜色上下分布，镜像块左右对调。同一个填充的两个分离区域共享同一色带。布局裁切后画面取到原渐变中对应的那一段。 |
| 未知样式 | 仅含未知预设的文件显示具体原因，带其他线条的文件保留其余可绘制内容。 |
| 数据与分享 | 在独立 v1.14.5 创建两版图纸、评论和指定版本外链，切至候选并重启，核对原件及分享版本。切回 v1.14.5，两份原件逐字节一致，仍可新增评论。两个浏览器均验证撤销后的媒体请求被拒绝。 |

本轮去重后使用 12 份图纸。九种预设形状使用数学曲线近似绘制；厂商之间的色带宽度和插值也有差异。两类渐变与原始 DWG 自带画面直接比对，其余类型以独立文件及制图软件色板验证。生产 NAS 按用户选择保留现行版本。
