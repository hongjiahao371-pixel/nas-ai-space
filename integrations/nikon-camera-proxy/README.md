# 尼康 NEV 原片预览与相机代理

可以从 NEV 直接生成审阅视频，也可以登记同次录制的相机 MP4。已经登记的相机代理优先。没有登记且本目录存在可执行的 `nikon-ffmpeg` 时，适配器会从原片生成 MOV。下载原件时仍返回 NEV。

## 从原片生成预览

在本目录构建一个新的私有工具目录。Linux 容器用户应构建与应用相同架构的 Linux 工具。请把工具和登记文件放在素材库、上传目录及源代码之外。

```sh
docker build --output type=local,dest=../nikon-runtime -f Dockerfile.tools .
```

也可在有 Python 3、curl、xz、patch、make、C 编译器的 macOS 或 Linux 主机上直接构建。转换时另需 ffprobe 和支持 libx264 的常规 FFmpeg。以下为独立运行的示例。

```sh
sh build-native.sh ../nikon-runtime
../nikon-runtime/decode "/path/to/source.NEV" "/path/to/new-review.mov"
```

构建脚本固定 [FFmpeg 源码](https://ffmpeg.org/releases/ffmpeg-9.0.2.tar.xz)与[解码补丁](https://github.com/alperkaganavci/nikon-raw-playback/blob/eb72650172d5b70c4a888c68ad8eeb655222d2cd/build/patches/ffmpeg-9.0.2-tico_raw.patch)，下载后核对摘要。离线构建可将两份文件保存为 `ffmpeg-9.0.2.tar.xz` 与 `tico.patch` 并设置 `NIKON_SOURCE_CACHE` 指向该目录。工具只在本机构建，不替换系统 FFmpeg。请保留上游的源代码和许可证。

使用 Compose 时，将 `NAS_AI_PRO_VIDEO_RUNTIME_DIR` 设为新目录绝对路径，按原部署方式附加 `-f compose.pro-video.yml`。若已有多相机分派入口，把新工具放在分派目录下的 `nikon/`，保留现有已登记文件。不要覆盖其他格式的解码器。

已实测一份尼康 Z 8 8K SDR 59.94p 原片。默认使用适合该样片的 -3 EV 审阅曝光。可在运行适配器的进程环境中设置 `NAS_AI_NIKON_EXPOSURE` 为 -8 到 8。预览用于核对画面，调色和交付母版仍请使用原件。其他机型与 HDR 需要对应样片另验。[逐项验收](../../docs/ACCEPTANCE-seek-nikon-delivery.md)

## 使用配套 MP4

把一份 NEV 原片与同次录制的相机 MP4 配对后，NAS AI Space v1.14.5 可以在素材库、项目审阅和客户链接中显示代理画面。原件下载仍然返回 NEV。已实测尼康 Z 8 的一组 8K 59.94p SDR 样片，预览分辨率为 1920 × 1080。此工具依赖相机生成的 MP4，只有 NEV 时无法生成画面。

## 登记一对文件

1. 将本目录的 `decode` 放进一个独立的私有目录。登记机器需要 Python 3、FFmpeg 和 ffprobe。保留编解码器可执行权限。若下载后丢失执行位，可在该目录运行 `chmod +x decode`。
2. 核对两份文件来自同一台相机、同一次录制，然后运行以下命令。两份文件可以不同名。

   ```sh
   ./decode --register "/path/to/clip.NEV" "/path/to/camera-proxy.MP4"
   ```

3. 看到输出路径即登记成功。工具读取整份原片计算 SHA-256，在旁边的 `registered/` 保存配对的 MOV。视频沿用相机 1080p H.264 画面，有原片音轨时从 NEV 复制。登记会检查尼康格式标记、拍摄时间、起始时间码、帧率、帧数、时长，并完整解码代理。重复登记相同文件可以安全重试，已有不同内容会保留并报错。

原片很大时首次读取需要时间。登记目录和工作盘都需留出代理所占空间。复制到另一台机器时请一起复制 `decode` 和 `registered/`，保留执行位，以及仅对运行应用的用户或所属组开放的读取和目录访问权限。登记目录含素材画面，应放在私有位置。

## 在独立实例启用

先检查实例是否已有专业视频适配器。v1.14.5 的配置只接受一个入口，已有 RED 或 Sony 等解码器的实例应另选测试实例使用此工具。

- 使用 Compose 时，将 `NAS_AI_PRO_VIDEO_RUNTIME_DIR` 设为包含上述两项的目录绝对路径。保留实例原有 Compose 文件和参数，附加仓库提供的 `-f compose.pro-video.yml`，在该实例的维护窗口应用配置。容器会以只读方式访问登记目录。
- 直接运行服务时，将环境变量 `NAS_AI_PRO_VIDEO_DECODER` 设为 `decode` 的绝对路径。运行服务的环境需能执行 Python 3 和应用自带的媒体工具。
- 在素材库打开 NEV 或把它添加到项目，等待预览任务完成。客户链接会使用项目版本的播放代理。首次生成会再次读取整份 NEV，之后可以使用该实例已生成的预览。
- 如果这个原件之前预览失败，请在任务中心找到对应的媒体库播放代理和项目视频代理任务，分别点击「重试」，成功后重新打开页面。登记新素材后通常无需重启已配置该目录的实例。

确认同名文件关系是操作者的责任。多机同时录制可能使用相同时间码和拍摄时间。已登记的原片改名后仍可匹配，内容变更则需要重新登记。其他机型、N-Log／HDR 色彩和带音轨实拍文件仍需用对应素材核对。配对模式提供 NEV 配对预览，BRAW 和 CRM 走各自的处理流程。

[尼康 Z 8 样片](https://nij.nikon.com/cms/sp/movie/z8/feature03/) · [尼康 Z 8 视频文件类型](https://onlinemanual.nikonimglib.com/z8/en/video_file_types_40.html)
