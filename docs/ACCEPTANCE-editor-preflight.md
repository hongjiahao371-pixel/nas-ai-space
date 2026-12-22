# 导入前检查审阅时间线

从「剪辑代理 → 如何在剪辑软件中关联」下载 `editor_link.py`。在剪辑电脑上使用 Python 3.10 或更新版本，仅依赖标准库。检查模式只读取输入，不改写素材和时间线，不访问 NAS。

## 操作

将同一视频版本、相同审阅筛选条件、相同起始时间码的导出文件放在一起。若导出的是项目 ZIP，请先解压。每次传入一条时间线，每种格式最多一个文件，单文件上限 16 MB。

```sh
python3 editor_link.py --check review.xml review.fcpxml review.edl
python3 editor_link.py --check --fps 25 review.edl
python3 editor_link.py --check --fps 29.97 review.edl
python3 editor_link.py --check review.xml --media "/Volumes/Data/素材/样片.mov"
```

EDL 单独检查时需要指定实际帧率。与 XML 一起检查时自动采用 XML 帧率。若需要确认剪辑电脑上的原片存在，导出时先指定本机路径，再用 `--media` 指定原片文件。默认只检查引用结构，不尝试访问文件内指向的位置。系统中的同名同路径文件仍需人工确认版本。

## 可检查的内容

- Premiere XML 检查原片路径、音画片段关联、帧率、时间码、片段及标记范围。
- FCPXML 检查资源、序列、原片和代理引用，以及片段、标记的帧边界。支持无原片的空隙片段。
- Resolve EDL 检查事件编号、源和记录时间码、丢帧跳号、标记时长，支持跨午夜。
- 同时提供多种格式时核对标记位置。两种 XML 还比对原片引用、时间线起点、素材起点、长度和标记数量。Resolve 合并同帧意见，按最长范围与 Premiere XML 比对。FCPXML 的范围结束点保存在文字备注里，检查只比对起始帧。无时间点的意见只会进入 FCPXML，跨格式比对前请留意这类差异。

本工具面向 NAS AI Space 生成的原始审阅文件。不会校验每条评论的文字、读取媒体编码、启动剪辑软件或执行 JSX。检查通过后仍需在对应软件中核对播放、链接和标记。

## 本地验证

在隔离服务中通过 FFmpeg 创建 25 fps 与 30000/1001 fps 丢帧的真实音视频素材。分别使用原片起点和自定义跨分钟起点，通过审阅接口导出 12 份文件。下载服务提供的检查工具，关闭第三方包加载后逐组验证三种格式及单独 EDL。每组三条意见在 XML 中保留三个标记，在 EDL 中合并为两个。验证输入文件内容不变。

另有七项单元测试覆盖同帧、跨午夜、转义路径、原片消失、错误帧率和丢帧编号、引用损坏、标记范围和跨格式错位等情况。未启动 Premiere、Final Cut Pro 或 Resolve 验收桌面导入。

```sh
python -m unittest discover -s tests -p test_editor_preflight.py
python scripts/test-editor-preflight.py --output ./new-review-check
```

第二条命令需要应用的测试环境和 FFmpeg。请给出尚不存在的目录保存样本，或省略输出参数使用临时目录。
