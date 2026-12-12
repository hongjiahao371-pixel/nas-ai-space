# CAD 图纸曲线与视图验收

后续候选已补上仅含拟合点的闭合曲线，具体适用范围见[闭合曲线验收](ACCEPTANCE-cad-closed-fit.md)。


2026-12-04。Seek 的格式清单列有 DXF 和 DWG。本次复测 NAS AI Space 的曲线绘制，使用两份 dxf-parser 公开样图、两份 LibreDWG 公开样图，以及专门构造的可测量图纸。正式 NAS 保留 v1.14.5，结果来自隔离候选应用。[Seek 格式清单](https://help.fnnas.com/articles/v1/seek/seek-format) · [Autodesk SPLINE 组码](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-DXF/files/GUID-E1F884F8-AA90-4864-A215-3182D47A9C74.htm)

| 项目 | 操作与结果 |
|---|---|
| 修复前 | 含两个圆和一段圆弧的公开 DXF 在项目与客户页均显示没有可预览的点或网格。包含圆弧块和直线的装配图可以打开，但只有直线可见。 |
| 有理样条与普通样条 | 保留 DXF 组码 41 的权重，逐段计算有效节点区间。两款浏览器显示了完整圆弧、含旋转缩放块的装配、三维周期曲线与互不连接的两段曲线。周期曲线的首尾重合，分离的两段保留间隙。 |
| 开放拟合点曲线 | 测试一份自然端点和一份指定两端切线的三维图纸。分别在四段上取 12 个位置，与 ezdxf 的 CAD 曲线计算结果核对。 |
| DWG | 真实打开 LibreDWG 的 2000 和 2018 版样图。另从已知定义生成二进制 R2000 圆弧，从独立原生工具回读到三个权重，再核对浏览器中绘制的曲线。 |
| 图纸比例与复位 | 平面图从正面打开。两款浏览器在三个入口测量四分之一圆弧，宽高相同或相差至多 2 像素。「复位视图」会停止自动旋转，并回到初始画面。平面图的取景为顶部工具栏和底部操作提示留出空间。三维样条保留立体视角。 |
| 部分可画与失败提示 | 权重不齐的曲线与直线混合时，仍显示直线并提示曲线有误。只有损坏曲线的文件显示具体原因。仅有拟合点的闭合曲线保留为待支持。 |
| 原件与客户分享 | 每份样图的原件均逐字节回读。关闭下载的分享仍可正常预览；撤销后原预览地址返回 403。要求文件水印的 CAD 分享显示预览不可用，且没有下载地址。 |

另用隔离 v1.14.5 创建双版本素材、版本评论和固定旧版的客户分享，完成备份后使用同一临时数据启动候选服务。在 390 像素宽的浏览器里打开客户链接、缩放并复位，重启后复测。客户两次均能打开指定的旧 DWG，两个版本原件及评论均保留。

十四份图纸在 Chromium 和 Firefox 中分别从媒体库、项目、匿名客户链接打开。十二份能绘制几何，另外两份用于验证失败提示。独立坐标核对覆盖八份图纸上的 111 个位置。本次覆盖正权重的控制点样条和开放拟合点曲线，未验收所有 CAD 实体、工程规模或 DWG 版本。[公开圆弧 DXF](https://github.com/gdsestimating/dxf-parser/blob/0df7a37a4207a1f925b8d0bfffc270ff121446b4/test/data/arcs-as-splines.dxf) · [公开普通样条 DXF](https://github.com/gdsestimating/dxf-parser/blob/0df7a37a4207a1f925b8d0bfffc270ff121446b4/test/data/splines.dxf) · [2000 版 DWG](https://github.com/LibreDWG/libredwg/blob/f5b9df0a71bbc3b8b9c3fbef86090923a8e09813/test/test-data/2000/Spline.dwg) · [2018 版 DWG](https://github.com/LibreDWG/libredwg/blob/f5b9df0a71bbc3b8b9c3fbef86090923a8e09813/test/test-data/2018/Spline.dwg)
