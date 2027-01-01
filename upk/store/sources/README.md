# 商店候选包的第三方源码核对

本目录随 1.25.0.0010 双架构候选包维护。源码单独归档到 `Sources/`，不会写入 NAS，也不会自动发布。下文命令在仓库根目录运行，使用 Python 3.11 标准库。收到独立交付目录后，可进入 `Sources/`，将下文的 `tool` 改为 `tools`、`out` 改为 `.`。

## 这份清单覆盖了什么

从两个架构的镜像层审计结果读取 dpkg、额外覆盖的 7 个 OCR 包及 Python 发行包。按镜像角色、源码包名和源码版本归并，保留两个架构的使用关系。不同角色可能使用同一源码版本。Debian 和 Ubuntu 使用 [Source 字段](https://www.debian.org/doc/debian-policy/ch-controlfields.html#s-f-source) 和版本号，保留 epoch 及发行版补丁。磁盘目录名将版本中的冒号换为下划线。

| 来源 | 组数 | 归档文件数 | 检查内容 |
| --- | ---: | ---: | --- |
| app，Debian | 369 | 1,164 | 含 OCR 额外来源及底层软件包 |
| models，Ubuntu | 85 | 265 | 该镜像内的系统软件包 |
| vectors，Debian | 57 | 184 | 该镜像内的系统软件包 |
| Python 源码发行包 | 111 | 111 | [PyPI 当前版本接口](https://docs.pypi.org/api/json/#get-a-release) 提供的 sdist 和摘要 |
| 无 sdist 的 Python 项目 | 4 | 4 | 发行标签、提交号、压缩包中的提交号及 SHA-256 |
| 上述项目的子模块 | 额外 12 | 12 | 10 个一级子模块和 ruy 下的 2 个嵌套子模块 |

- `sources.lock.jsonl` 首行保存 8 份已验签索引的来源和签名者，随后 626 行保存每组来源。622 组有发行方索引的归档文件，共 1,724 个文件、3,672,684,074 字节。
- 余下 4 组是 CTranslate2 4.8.1、faster-whisper 1.2.1、ONNX Runtime 1.27.0 和 psd-tools 1.17.4。`trees.lock.json` 和 `modules.lock.json` 记录 4 个主仓库和 12 个子模块的 [提交快照](https://docs.github.com/en/repositories/working-with-files/using-files/downloading-source-code-archives)，共 379,191,081 字节。每份已观察到根目录许可文件。未发现 Git LFS 指针。下载程序不会解包到文件系统、安装或执行上游源码。

## 商店版语音解码改动

商店版使用系统 `/usr/bin/ffmpeg` 解码。上游 [faster-whisper 1.2.1](https://github.com/SYSTRAN/faster-whisper/tree/65882eee9f5cdbeeb2d877f1131d48cf241b327d) 的 Git 归档保持原样，适配文件单独保存。

- [speech_layer.py](../speech_layer.py) 检查原始音频模块的 SHA-256，在封装镜像前从语音层移除 av 包、它的共享库与发行元数据，更新 faster-whisper 的 METADATA 和 RECORD。
- [local_audio.py](../local_audio.py) 替换 `/opt/speechlibs/faster_whisper/audio.py`，以管道向系统 FFmpeg 传入本地音频内容。
- 随附 [SYSTRAN 的 MIT 声明](../licenses/LICENSE-FASTER-WHISPER)。独立交付目录将这三份文件保存在 `integration/`。

## 离线复查

`evidence/reports` 只保留本项核对所用的字段。重新构建时应将下方 `--reports` 指向两份新生成的[完整审计结果](../notices-review.md)，不能用摘要代替。每个架构保留一个文件，文件名可用 `amd64-notices.json` 或 `notices-amd64.json`，ARM 同理。

```sh
set -e
tool=upk/store/sources
out=Sources
python3 -B -m unittest discover -s "$tool" -p 'test_*.py'
python3 -B "$tool/fetch.py" "$out/pool" --reports "$out/evidence/reports" --archives --verify-only
python3 -B "$tool/trees.py" "$out/trees" --verify-only
python3 -B "$tool/modules.py" "$out/trees" --verify-only
```

`fetch.py` 校验每个文件的长度和 SHA-256，还核对 511 个 .dsc 的包名、版本、配套文件完整性以及各文件摘要。可信来源为发行版签名的索引，未逐一验证维护者对 .dsc 的签名。`--all --plan` 同时列出 4 个 Git 来源。`--all` 不带 `--plan` 会将这 4 项报告为缺少发行包，并返回非零值。Git 来源由另外两个脚本独立校验。

要复算索引，另需 `gpgv` 以及独立取得、经核实的 [Debian 归档密钥](https://ftp-master.debian.org/keys.html)和 [Ubuntu 归档密钥](https://documentation.ubuntu.com/security/docs/software-integrity/archive-verification/)。默认使用 `/usr/share/keyrings/{debian,ubuntu}-archive-keyring.gpg`。可用 `--debian` 和 `--ubuntu` 分别指定可信密钥环。历史安全仓库还涉及 Debian 11 的安全签名密钥。遇到缺钥、签名出错或索引摘要变化时，应调查原因并重新核对。

```sh
python3 -B "$tool/collect.py" "$out/evidence/reports" "$out/evidence/indexes" --offline > rebuilt.jsonl
cmp "$tool/sources.lock.jsonl" rebuilt.jsonl
```

去掉 `--offline` 并使用全新缓存目录可重取公开索引。脚本使用 [Debian 快照](https://snapshot.debian.org/)和 [Ubuntu 快照](https://snapshot.ubuntu.com/)，核验历史 InRelease 的签名、发行套件及 Sources.xz 的长度和摘要。这些历史索引只用于复核当时的版本，不能作为系统更新源。PyPI 元数据来自 HTTPS，独立于发行版的签名机制。

## 按需取回

```sh
python3 -B "$tool/fetch.py" "$out/pool" --archives --plan
python3 -B "$tool/fetch.py" "$out/pool" app/ffmpeg app/ghostscript app/poppler --max-mib 256
python3 -B "$tool/fetch.py" "$out/pool" --archives --max-mib 3600 --workers 4
python3 -B "$tool/trees.py" "$out/trees" --max-mib 400
python3 -B "$tool/modules.py" "$out/trees" --max-mib 128
```

同一目录重跑会复验已有文件，只补取缺失项。异常文件保留供排查，脚本遇到校验失败会报错退出。若要复核上游 Git 标签和子模块指向，安装 Git 后分别给后两条命令增加 `--review`，将输出保存为新文件再与两个锁文件对比。该模式通过 Git 读取远端标签和父仓库中模式为 160000 的条目。上游重新压缩快照可能改变字节摘要，即使提交号相同也应先查明变化。

## 分发前仍需做的核对

1. 这些记录覆盖有上述元数据的组件。镜像内已有的 CAD、GPR、INDD 等 5 份源码另由 `notices_audit.py` 校验。模型权属、非包管理器安装的可执行文件、独立 Python 运行时、静态链接和 wheel 内捆绑的原生库需要按实际构建单独核对。Git 标签或 sdist 无法单独证明 wheel 使用的补丁、编译选项和所有构建输入。
2. 此清单保留 Debian FFmpeg `7:5.1.9-0+deb12u1` 的源码和发行版补丁。商店版使用系统 FFmpeg 解码语音。还需核对实际使用的编解码组件、构建配置和其他原生库的来源。参见 [FFmpeg 项目的许可说明](https://ffmpeg.org/legal.html)。
3. 由分发方按各组件适用条款复核权利、修改说明、再构建或重新链接材料及接收者取回源码的方式。对采用在线同址交付的组件，应实际开放相应下载并检验接收者访问路径。参见 [GPLv3 第 6 节](https://spdx.org/licenses/GPL-3.0-only.html)和 [AGPLv3 第 6 节](https://spdx.org/licenses/AGPL-3.0-only.html)。本地归档、校验结果及第三方链接都不能单独证明上述工作或商店审核已经完成。
