# 佳能 Cinema RAW Light 预览

这个可选工具直接从 CRM 读取画面，供 NAS AI Space v1.14.5 生成网页播放代理。已用 EOS C70 的一段 4096 × 2160、25 fps 实拍文件验证。输入只需原片。工具使用 LibRaw 的相机白平衡生成审阅画面，保留原片时间码和音轨；调色与母版交付请使用原件。

## 在另一台电脑先试一段

运行环境需要 Python 3、FFmpeg、ffprobe，以及支持多帧 CRM 的 LibRaw 工具 `raw-identify` 和 `dcraw_emu`。Debian 13 的 `ffmpeg`、`libraw-bin` 软件包已实测。解压下载包，在工具目录运行以下命令。请选择新的输出文件名。

```sh
./decode "/path/to/clip.CRM" "/path/to/review.mov"
```

此 MOV 可作为项目的「添加版本」文件，交付时选中这个指定版本。原片保留在原来的版本。只有这一步需要转换时，正式服务可以维持原有配置。

## 让独立的 v1.14.5 实例自动预览

1. 在与目标 Linux 实例架构相同、可使用 Docker Buildx 的机器上，解压工具包并进入目录。运行下面两行，在 `bin/` 创建两个可执行文件。构建使用固定的 LibRaw 源码提交。运行时使用本地文件。

   ```sh
   mkdir -p bin
   docker buildx build -f Dockerfile.tools --output type=local,dest=./bin .
   ```

2. 将 `decode` 和 `bin/` 一起放进私有工具目录。使用 Compose 时，将 `NAS_AI_PRO_VIDEO_RUNTIME_DIR` 设为该目录的绝对路径，保留该实例已有的 Compose 参数，附加 `-f compose.pro-video.yml` 后应用。应用以只读方式挂载工具。直接运行服务时，可以设置 `NAS_AI_PRO_VIDEO_DECODER` 为 `decode` 的绝对路径。服务需要 Python 3、FFmpeg 和 ffprobe。
3. 从素材库打开 CRM 或把它添加到项目，等待生成预览。客户链接可直接选择原片所对应的版本。已经失败的任务，请在任务中心分别重试媒体库播放代理和项目视频代理，再打开原链接。

### 同一实例使用多种适配器

如需同时处理佳能和尼康，在新的私有工具目录里，把本包的 `dispatch` 复制为顶层的 `decode`。佳能工具放在 `canon/decode`，它的 Linux 辅助程序放在 `canon/bin/`。将尼康独立工具和已登记代理分别放在 `nikon/decode`、`nikon/registered/`。顶层工具会按原件后缀选择对应程序。已有其他专业解码器时，可以在确认原有运行库和路径依赖后，把它的入口放在 `other/decode`。保留所有程序的执行位。用新目录测试通过后，再为所需实例选择该目录。

## 画面、音轨和资源

工具先核对媒体容器和 LibRaw 各自识别的帧数，然后逐帧读取传感器画面。半分辨率解码后按容器声明的画幅居中裁取，并保持比例缩放至最高 1920 像素宽。同一时间只处理少量帧。耗时与帧数、NAS 处理器和存储速度有关，长素材可以在工作站提前转换。

MOV 复制原片可封装的音轨。完成时会检查帧数、帧率、时长、时间码、音轨格式，再交给工作台。C70 样片的四条单声道 PCM 已逐条核对内容。网页播放代理的音频由工作台转换为 AAC。各机型、不同固件、竖拍旋转和 Canon Log 调色效果仍需单独核对。

[LibRaw 官方](https://www.libraw.org/download) · [本工具使用的 LibRaw 源码](https://github.com/LibRaw/LibRaw/tree/b860248a89d9082b8e0a1e202e516f46af9adb29)
