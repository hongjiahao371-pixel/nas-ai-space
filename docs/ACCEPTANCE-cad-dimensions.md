# CAD 尺寸标注预览验收

2026-12-04。在独立服务中，使用 16 份 DXF 和两份公开二进制 DWG 检查网页预览。候选读取图纸中保存的标注绘图块，保留制图者设置的文字、单位、位置、尺寸线及箭头。Seek 的格式清单列有 DXF、DWG。标注绘图块的用途参考 Autodesk 的 DIMENSION 定义。[Seek 格式清单](https://help.fnnas.com/articles/v1/seek/seek-format) · [Autodesk DIMENSION](https://help.autodesk.com/cloudhelp/2023/ENU/AutoCAD-DXF/files/GUID-EDD54EAC-A339-4EBA-AEA6-EC8066505E2B.htm)

| 核验内容 | 实测结果 |
|---|---|
| 三个浏览入口 | 修复前 Chromium 打开 18 份图纸，11 份预览失败，6 份能打开但提示标注未绘制。修复后在 Chromium 与 Firefox 的媒体库、项目素材和匿名客户链接共打开 108 次。102 次显示图纸，6 次为同一份刻意移除标注绘图块的文件，三个入口均显示具体原因。另一个缺块样本仍可查看其余几何。 |
| 原图读数与排版 | 几何长度为 40 的样本显示原图标注 4000，倾斜的“轴长 28.28”随图纸旋转。直径 Ø40 保留上下公差 +0.10、-0.05 及第二行“检验 A”。核对了填充箭头、带宽斜刻度的面积和指定蓝色。 |
| 坐标核对 | 在 Chromium 回读成图中的 34 个文字对象和 94 条直线，逐个对应图纸保存的值、位置、文字方向和线段两端。最大线端误差小于 0.00032 个图纸单位。样本含嵌套块、旋转、倾斜平面和复制标注的偏移。 |
| 两代真实 DWG | 2018 文件的 9 个标注均可读，包括 108° 及保留小数逗号的数值。R2.6 文件的五个标注关联了不同的块，其中四个有文字，一个按原图留空。用本机 LibreDWG 另读原始对象后，核对了半径、直径、角度、文字和 16 条尺寸辅助线。 |
| 工程详图的图层 | 原文件的两个尺寸图层均关闭，293 处标注全部隐藏。用副本开启第一个尺寸图层后回读 156 个文字对象，开启两个后回读 293 个。含重复项的文字逐项计数都与 ezdxf 回读相符，三个入口均可浏览。 |
| 旧版项目与客户交付 | 用独立 v1.14.5 建立两版图纸、版本评论、指定旧版的客户链接及备份。候选启动和再次重启后，两版原件逐字节一致，评论和客户链接均指向原版本。390 像素宽的客户页面可缩放和复位。强制文件水印的 CAD 分享不提供原件或预览地址，撤销普通链接后旧地址返回 403。 |

可用 Node.js 执行 `node scripts/test-design-models.mjs`，复测带变换的标注位置、箭头顶点、缺块处理、公差解析和早期 DWG 的块名关联。公开参考图包括 [LibreDWG R2.6](https://github.com/LibreDWG/libredwg/blob/f5b9df0a71bbc3b8b9c3fbef86090923a8e09813/test/test-data/r2.6/dim.dwg)、[LibreDWG 2018](https://github.com/LibreDWG/libredwg/blob/f5b9df0a71bbc3b8b9c3fbef86090923a8e09813/test/test-data/example_2018.dwg) 及 [ezdxf 嵌套标注图](https://github.com/mozman/ezdxf/blob/05e31ac97b297ed9295625bf67dea70e40b7e68f/examples_dxf/dimension_in_nested_blocks.dxf)。

此项完成候选版本隔离验收。图纸缺少内嵌标注几何时，网页会提示缺失。文字使用浏览器字体。图签和块属性另有[后续验收记录](ACCEPTANCE-cad-titleblocks.md)。渐变填充和任意 CAD 字体的还原仍有覆盖限制。

后续候选已增加九种预设渐变。[渐变填充验收](ACCEPTANCE-cad-gradients.md)
