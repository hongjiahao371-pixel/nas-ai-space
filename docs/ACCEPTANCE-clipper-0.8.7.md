# 网页采集扩展 0.8.7 · 批量补传原件

在 NAS AI Space 的网页采集设置中下载并更新扩展，沿用原浏览器配置。升级前已经丢弃的失败项没有补传信息，需要重新采集。

## 操作

1. 在「上传队列」勾选「只看失败和待核对」，找到这一批的补传按钮。一批只显示一个入口。
2. 选取自己有权使用的本机原件，可以同时选图片和 MP4。扩展预选名称和类型唯一匹配的文件。改名或重名时，在原素材旁选对应文件。可以只补一部分。
3. 核对原项目、目录、来源、作者、标签和提示词后点击「确认补传」。即使已切换采集目标，也会沿用原项目和目录。原连接失效或目录被删除、改名时，需要重新选择目标并采集。

每批最多 20 个本地文件，共 200 MB。单张图片最多 20 MB，MP4 最多 100 MB。扩展在本机保留最近 100 条已结束记录。可补传的失败项暂存上述元数据和文件名，上传文件会从待处理区移除。选择「放弃此项」可清除补传信息。

补传仅处理明确失败的条目，不重新请求受限媒体。没有收到明确回执的条目显示「待核对」，请先打开原文件夹核对。若页面没有提供可识别的素材，仍可通过本机文件导入并填写作品链接。

## 实测范围

本地临时项目，Chrome for Testing 159 和 Firefox 160。通过应用下载实际扩展包并临时加载。Chrome 测试副本预授本地回环地址访问，Firefox 使用临时扩展配置，未更改分发包权限。

- 两个浏览器分别验证十类作品链接，使用 JPEG 和 MP4 入库，逐字节回读。受控页面采集规则各通过 114 项。
- 同一页面包含三个返回 HTTP 403 的资源和一张可读取的图片。关闭采集工作页后切换目录，回到队列批量补传。验证两个按名匹配、一个手工匹配、重复选择拦截。原目录共四条，逐项回读原件、来源和标签、批次及单项提示词，未再次请求受限资源。
- NAS 拒收损坏的图片后，用有效原件更正，保留原作者及清理查询参数后的作品地址。原文件夹被删除时阻止补传，手动放弃后补传信息已移除。模拟中断后由扩展工作进程处理，待核对记录未被重发。
- 未访问登录受限的真实第三方页面，未测试 Safari、商店签名安装或正式 NAS。

## 复测

需要 Python 项目依赖、Pillow、Playwright、Selenium、FFmpeg 及下列浏览器可执行文件。

```sh
python scripts/test-social-file-import.py --chromium "$CHROME_FOR_TESTING" --firefox "$FIREFOX" --geckodriver "$GECKODRIVER" --output ./clipper-check
python scripts/test-browser-collector.py --chromium "$CHROME_FOR_TESTING" --output ./clipper-check/chrome.json
python scripts/test-browser-collector.py --firefox "$FIREFOX" --geckodriver "$GECKODRIVER" --output ./clipper-check/firefox.json
```
