# EIP 原片预览

EIP 是 Capture One 打包的原始 RAW 与调整文件。NAS AI Space 只读取其中的一张 RAW，在本地生成 JPEG 预览，支持媒体库、项目、客户分享和水印副本。下载原件仍然获得原始 EIP；包内文件不会被修改或解包到媒体库。

预览没有应用 Capture One 的调色、裁剪、图层、ICC / LCC 调整。需要核对最终成片时，请在 Capture One 中导出 JPEG / TIFF。索引与 AI 描述看到的同样是原片预览。

在线限制：包最大 256 MB，包内总计 512 MB、256 项，唯一 RAW 最大 256 MB、1.2 亿像素；解码进程限时 65 秒，Linux 额外限制地址空间 2 GB。超过限制、加密、多原片、异常路径、链接或损坏的包会拒绝预览，仍可下载原件。

每个应用进程同时只解码一份 EIP；排队超过 3 秒会提示稍后重试。媒体库和项目的图片转换在后台线程等待，其他请求可以继续响应。

此支持以 RAW 解码器支持的相机为前提，不代表全部相机或 Capture One 所有效果均已验收。当前样本边界见验收记录。

依据：[Seek 格式清单](https://help.fnnas.com/articles/v1/seek/seek-format)、[Capture One EIP 打包说明](https://support.captureone.com/hc/en-us/articles/360002478817-Pack-and-Unpack-EIP-files)。
