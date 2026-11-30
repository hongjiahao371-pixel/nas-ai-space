# v1.9.0 验收记录

## 本地独立环境

所有新增写入与合成样本放在独立数据库／素材目录；没有往用户正式项目添加测试内容。Safari 按用户要求跳过。

- Chromium：团队文件夹、媒体库文件、素材旧版本、已解决评论与回复的直达链接；未登录后恢复、刷新、返回、无权账户、失效版本错误。
- 视频：真实 H.264/AAC 样本含 25 fps 与 29.97 fps，实测双路播放、暂停、定位、倍速、逐帧、选择版本，以及短版本结束；图片滑块对比。
- 画笔：真实指针拖动、绘制中显示、保存后的媒体归一化坐标、窗口缩放和视频时间显隐；匿名客户新增外部笔迹并重新载入；非法坐标／颜色拒绝。
- 三维：17 组可重复生成的 PLY／PCD／XYZ／VTK／VTP／AMF／DAE／MTL／USDA／USD／USDZ 样本。检查实际画面和旋转变化；点云大小可调。无效坐标和 USDC 有明确失败提示。
- 图片／字体：TTF、TTC、TIFF、JP2、ICO、ICNS、JPE、APNG 显示；字体／TIFF 在媒体库、项目、客户外链复用 JPEG 预览，已撤销外链拒绝访问。
- 音频：实际 FFmpeg 生成 AIFF、AIF、AC3、DTS、MKA、WavPack、TTA，自动生成 AAC；OGA 保留直接播放。客户页面媒体范围请求返回 206，未授权下载按钮不显示。

保留初次失败：测试脚本等待条件和登录按钮定位错误；小型 VTK 文件读取越界、无声明 VTP 检测、DAE 缺失法线；TTA 声道布局；Firefox 窗口高度。修复后重新执行对应实测，不覆盖失败日志。

- Python 单元／接口测试 366 项通过；团队链接和模型边界的 Node 检查通过；发布元数据门禁通过。
- Firefox 160.0.1：旧版本回复直达、同步视频、7 组代表模型、8 种客户音频实际播放通过。Chromium 另检查 390 像素手机视口，无页面横向溢出。

可重复执行的浏览器检查（生成独立样本和数据库，不连接正式服务）：

```sh
python -m pip install playwright
python -m playwright install chromium
python scripts/test-seek-alignment.py --evidence /tmp/nas-ai-seek-acceptance
node scripts/test-workspace-links.mjs
```

`--evidence` 必须是新的空目录；使用已有测试浏览器时可加 `--chromium` 指向其可执行文件。仅独立测试服务关闭后台资源门槛，正式环境不关闭。

## 待完成的发布检查

本记录当前先保存实现与本地验证范围；NAS 原生测试、升级数据对照、生产浏览器回归、GitHub CI 与公开镜像发布将在完成后补记。

## 边界

本轮没有重新验收所有既有功能，也没有测试 Safari、Premiere 桌面、授权 BRAW／X-OCN、全部 CAD／设计格式、所有社媒真实下载或数据库恢复。浏览器点云与模型为合成样本，不是大型生产工程兼容保证。双视频按相同时间播放，不承诺专业双路帧锁定。
