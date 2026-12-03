# 音频预览与审阅时间点验收

2026-12-04。在外置测试盘分别运行 v1.14.5（`c65e212`）与候选源码。两次使用的素材、项目和客户链接均为隔离测试数据。此次交付方式为独立浏览器扩展，正式服务继续使用 v1.14.5。

## 四种音频在 v1.14.5 上的表现

Seek 的预览清单收录了以下四种后缀。每种样片均从素材库、项目审阅、客户外链三个页面打开。在 Chromium 和 Firefox 分别播放、暂停、拖至约 65% 后继续播放，共通过 24 个页面用例。[Seek 格式清单](https://help.fnnas.com/articles/v1/seek/seek-format)

| 样片 | 来源 | 输入时长 | AAC 预览时长 |
|---|---|---:|---:|
| APE | [FFmpeg 音乐样片](https://samples.ffmpeg.org/A-codecs/lossless/luckynight.ape) | 60.480 秒 | 60.480 秒 |
| AMR-NB | [FFmpeg 语音样片](https://samples.ffmpeg.org/A-codecs/amr/sample2.amr) | 4.360 秒 | 4.360 秒 |
| AIFC，QuickTime IMA ADPCM | 测试音调 | 3.001 秒 | 3.001 秒 |
| WMA v2 | 测试音调 | 2.972 秒 | 3.008 秒 |

24 组预览均返回了正确的分段字节。通过素材库和项目下载的原件与输入逐字节一致。8 条客户链接均关闭原件下载，撤销后再请求原先的播放地址返回 403，打开客户分享接口返回 404。

## 音频定位

在 v1.14.5 上，带时间点的素材库链接及客户评论按钮都把 APE 的 17.25 秒和 AMR-NB 的 2 秒留在开头。候选版在 Chromium 与 Firefox 中分别点开这两种入口，播放器读数均与目标值一致。客户可直接选用播放器上的当前时间，音频页面隐藏画面画笔和位置标记。

另用全新 WMA 和新项目覆盖首次生成预览。素材库验证 0 秒、2.25 秒与超出时长后定位至结尾。项目审阅验证准备预览后打开 1.75 秒。客户页在 2.25 秒发布意见，刷新后点击时间按钮，播放器回到 2.25 秒。回复已有意见时禁用取时，取消回复后恢复可用。

## 复测

在安装了项目依赖、FFmpeg 和支持 AAC 的 Chrome 的测试机运行以下命令。脚本会在临时目录中创建新的素材、项目和客户链接，并在退出时关闭本机测试服务。

```sh
python -m pip install playwright
python scripts/test-audio-review-cues.py --chromium "$(command -v google-chrome)"
```
