# CAD 闭合拟合曲线验收

在媒体库、项目或客户链接打开 DXF，预览会依据图纸中的拟合点绘制闭合轮廓。可直接使用现有文件，保留原图及版本。Seek 的格式清单包含 DXF 和 DWG。Autodesk 的 SPLINE 定义区分闭合、周期、拟合点和控制点，其命令说明列出了弦长参数化与接缝条件。[Seek 格式清单](https://help.fnnas.com/articles/v1/seek/seek-format) · [Autodesk 实体定义](https://help.autodesk.com/cloudhelp/2018/ENU/AutoCAD-DXF/files/GUID-E1F884F8-AA90-4864-A215-3182D47A9C74.htm) · [Autodesk SPLINE 命令](https://help.autodesk.com/cloudhelp/ENU/AutoCAD-Web-Help/files/List-Commands/AutoCAD_Web_Help_List_Commands_Spline_html.html)

| 检查内容 | 实际结果 |
| --- | --- |
| 旧版复现 | 在本次改动前的候选上，三点闭合 DXF 在项目页与匿名客户页都报告无法预览。 |
| 七份可绘制的 DXF | 两款浏览器分别从三个入口打开平面闭合、三维周期、重复首点、周期指定切线、单端切线、两端不同切线及一次折线。逐项检查页面画布和解码结果。 |
| 等价 DWG | 按相同参考曲线写入完整控制点与节点，转为 R2000 DWG。用产品内置 DWG 解码器重新打开，闭合轮廓与参考坐标一致。一次将只有拟合点的 DXF 直接转成 R2000 DWG 的试验丢失了闭合标记；该文件不能用作闭合验收样本。 |
| 独立坐标核对 | 每个浏览器从七份 DXF 和一份 DWG 回读 999 个顶点，比对独立计算，最大误差小于 0.000001 图纸单位。另做 45 组不同点距、尺度及切线的数值回归。 |
| 过少的点与冲突的约束 | 两点闭合及周期起止切线反向的图纸均显示具体原因。正常可下载的团队原图逐字节相同，停用客户链接后旧媒体地址失效。 |
| 公开工程图回归 | 两款浏览器分别从三个入口打开幕墙详图和镜片样图，均能显示几何画面。此项只覆盖回归打开和渲染。 |
| 旧项目与窄窗口 | 在独立 v1.14.5 建立两个版本、评论与锁定版本的链接并备份。切换候选、重启后在 390 像素宽客户页面实际缩放、复位。回退后素材原件、版本、评论归属和锁定链接保持一致。 |

缺少控制点时，支持一次折线和按弦长插值的三次拟合。无指定切线时，三次闭合曲线在接缝处的一阶、二阶导数连续。指定切线时按给定方向拟合；周期标记要求起止切线方向一致。其他次数、原软件的专用拟合方式及所有 DWG 版本仍需分别验证。坐标参考使用 SciPy 的周期和端点导数条件。[SciPy CubicSpline](https://docs.scipy.org/doc/scipy/reference/generated/scipy.interpolate.CubicSpline.html)
