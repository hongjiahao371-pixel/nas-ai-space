# CAD 多页图纸预览验收

2026-12-04。在独立服务中验收了 DXF 和 DWG 的纸空间布局。Seek 的公开格式清单列出这两种文件。布局归属、视口中心、角度、冻结图层和裁剪标记按 Autodesk 的文件格式解释。[Seek 格式清单](https://help.fnnas.com/articles/v1/seek/seek-format) · [Autodesk LAYOUT](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-DXF/files/GUID-433D25BF-655D-4697-834E-C666EDFD956D.htm) · [Autodesk VIEWPORT](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-DXF/files/GUID-2602B0FB-02E4-4B9A-B03C-B1D904753D34.htm)

| 操作 | 实测结果 |
|---|---|
| 在同一份幕墙工程图中翻页 | 从保存的 Sheet 1 开始，可依次选择四张图纸和模型空间。每张图签的页码分别为 1 of 4 到 4 of 4。第三页放大后，复位得到原画面。切回初始页时像素一致，切页未再次请求文件。[原始工程图](https://github.com/gdsestimating/dxf-parser/blob/4a164a1dcdbc7dbaae714fae9c2997157c1b5c13/samples/data/api-cw750-details.dxf) |
| 核对局部视图位置 | 用 ezdxf 从工程图单独绘制可见模型线条，再投影、裁剪到八个局部视口。五处有可见线条，三处按原图设置为空。浏览器逐一匹配，有内容的五处在纸面四个方向上的边界差均小于 0.00002 图纸单位。另用两份图的九个正视视口核对了 27 个坐标点。 |
| 核对旋转、冻结图层和裁剪 | 使用有非零目标和 30° 旋转的图纸，以及包含 U 形、圆形和等轴测视口的测试图。U 形缺口中的线和点正确裁去，两臂保留，单独冻结的蓝线仍能在相邻视口看到。圆形边界与解析计算相比误差小于 0.002 图纸单位。找不到裁剪边界的视口提示原因，仍可查看纸面并切换其他页。 |
| 打开不同格式与入口 | 四份 DXF 和三份 DWG 在 Chromium 与 Firefox 各从媒体库、项目素材、匿名客户链接打开，共 42 次。两份 DWG 是由测试图转换的 R2000 二进制文件，分别核对四页图签与中文布局名。第三份为公开的原始 2018 DWG。另验证了早期 DXF 用纸空间标记单独归页。[原始 DWG](https://github.com/LibreDWG/libredwg/blob/f5b9df0a71bbc3b8b9c3fbef86090923a8e09813/test/test-data/example_2018.dwg) |
| 在旧项目查看指定交付版 | 用独立 v1.14.5 项目建立两版图纸、版本评论和固定第一版的匿名链接。候选启动及再次重启后，两份原件字节一致，客户在 390 像素宽的页面能换页、缩放和复位。强制文件水印时隐藏 CAD 媒体和下载地址。撤销普通分享后原媒体地址返回 403。 |

透视视口、前后深度裁剪和无法读取的裁剪轮廓会显示提示。网页提供几何预览。出图的笔宽、字体替换、消隐与打印效果仍需在制图软件中核对。正式 NAS 按用户安排保留 v1.14.5。

可运行 `node scripts/test-design-models.mjs` 检查旧文件归页、异常记录、视口图层、等轴测坐标和凹多边形内的线、点、纹理坐标及面积。

后续候选已增加平行投影视口的前后深度裁剪。[深度裁剪验收](ACCEPTANCE-cad-depth.md)
