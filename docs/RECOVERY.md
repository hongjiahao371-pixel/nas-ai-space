# Coordinated recovery sets

The Backups page now creates an integrity-checked recovery archive alongside the SQLite backup when direct-media indexing is enabled. Automatic maintenance creates one at the configured backup interval. Archives include the application database, media-index state and snapshots for both vector collections. The writer is locked and application background tasks are quiesced during capture.

Download/verify requires an administrator. Each archive contains a manifest with SHA-256, exact file sizes, vector configuration and point counts. Verification checks SQLite quick_check and foreign keys; unsafe archive paths and non-regular entries are rejected.

## Restore into a fresh environment

Keep production services stopped when switching restored data. First verify into an independent empty data directory and fresh Qdrant instance. The restore tool refuses live/existing databases and collections, clears old worker leases, and verifies vector counts after snapshot uploads. Example inside the application image, with the source backup directory mounted read-only:

```bash
python scripts/restore-recovery.py recovery-NAME.tar \
  --confirm recovery-NAME.tar --target /restore-data \
  --qdrant-url http://restore-qdrant:6333
```

A `--prefix restore_` option is available for isolated collection names. Use a fresh Qdrant instance for an actual appliance restoration, then point the stopped application at restored volumes and restore the original mounted media/uploads paths before startup. Do not replace databases underneath running services. Preserve the previous deployment and volumes until login, search, projects and index consistency have been checked.

Recovery sets exclude original media, uploads, review attachments stored in the application data directory under `comment-attachments/`, recycle contents, generated clip files, models, executable runtime and `.env`. Preserve those with NAS volume snapshots or a backup suite. An archive alone is not complete appliance disaster recovery.

## Optional external notifications

Configure `NAS_AI_NOTIFICATION_WEBHOOK_URL` in the private deployment environment with a trusted JSON webhook receiver. With no receiver configured, nothing is sent. Deliveries use `event`, `title`, `body`, `created_at`, `source` and an `Idempotency-Key` header. Task completion/failure, full-index completion and backups have durable retries with bounded attempts. Repeated unchanged scan completions are excluded. The generic JSON contract requires an adapter for services with proprietary message formats. The destination is never included in API status/error output.


## 从向导选择恢复点

打开安装与维护向导的「从备份恢复」，选择备份，输入“恢复”，然后点「恢复所选备份」。向导显示当前检索方案可还原的所有恢复点。列表刷新时会记住选择；所选文件已被轮换清理时，会提示重新选择并清除确认文字。

候选版在保存当前状态之前，先为所选备份建立独立引用，即使保留数量设为一份也能恢复较早状态。支持硬链接的文件系统共用原文件，不支持时会复制一份，需要相应可用空间。恢复失败且原备份已被清理时，会将所选文件放回备份目录；如果原名已被另一份备份占用，则以带 `-retry-` 的名称供重试。普通备份保留规则在后续轮换时继续生效。

轻量数据库和完整索引恢复包均支持这一流程。完整模式即使暂时清空模型服务地址，也会备份已有的素材索引数据库和两个向量集合。原件和上传目录仍需单独做 NAS 备份。[Seek 备份范围](https://help.fnnas.com/articles/v1/seek/seek-backup)

## 将备份放到另一块盘

通用安装用户打开维护向导的「备份位置」，点「可用存储位置」，浏览到目标盘或文件夹，再点「使用这个位置」。命令行也可运行 `scripts/nas-ai backup-location "/mnt/项目备份"`。在可用位置列表中可以比较各盘的可用容量和总容量。浏览到文件夹或手填路径后，会显示该目标所在文件系统的容量；当前位置的容量会随向导刷新。磁盘断开或容量不可读时会提示。选中的目录需已挂载，部署账号和应用均需有写入权限。向导在下面建立本安装专用的私有子目录。

切换前会检查写入权限。运行中的应用在复制期间短暂停止。现有数据库备份、完整索引恢复包及配套校验记录会复制到新位置，并逐文件核对 SHA-256。遇到同名不同内容、权限或空间问题会报错，保留原位置与恢复点。完成后，手动和定时备份会在所选位置轮换。在旧盘上的副本可继续保留，仍需按实际容量管理。

选择「换回默认位置」或运行 `scripts/nas-ai backup-location --default` 可将恢复点带回当前应用数据目录。切回仅支持默认备份目录的程序版本前，也请先这样操作。此功能转移数据库和索引恢复点，原片、上传、审阅附件和模型的保护范围见上文。

## 启用增量备份

管理员在「运维与备份」的「恢复包」中点击「启用增量备份」。首次备份会保存恢复所需的全部数据，以后的手动和定时备份共用已有的数据块。各恢复点均可单独选择。轮换清理某个时间点时，其他时间点用到的数据会保留。默认以完整文件保存，切换方式只影响后续备份，两种方式共用原有的保留数量。

在「数据库恢复点」中选择时间点，点击「导出所选数据库」即可得到普通 SQLite 文件；带两套索引的恢复包可从列表校验并下载为 TAR。维护向导可以直接恢复所选时间点。旧版软件需要使用已导出的完整文件。选盘与迁移请使用维护向导；如需手工复制整个备份目录，请先停止备份服务并完整复制目录，包括 `incremental.sqlite3`。

页面显示的「新增」与「复用」按压缩前的内容计算。实际磁盘占用取决于数据、压缩和备份库开销。生成备份仍需在应用数据盘暂存当前数据库及索引快照，导出、校验和恢复也需要留出完整文件的临时空间。原始素材、上传、审阅附件和模型请随 NAS 数据卷备份。

## 设置每周备份计划

管理员打开「运维与备份」→「恢复包」→「定时备份」。新安装或升级后默认沿用部署设置，继续使用原有开关和固定间隔。选择「定时自动备份」，勾选执行日、填写当天首次备份时间，再选择每天一次或按分钟间隔重复。重复备份在所选日期内执行，落在结束时间的那一次也会执行。计划时区默认来自部署环境，可按需要调整。保存后可看到下次执行时间。

例如，每周一至周五 09:00 开始，每 120 分钟备份，到 17:00 结束，当天会在 09:00、11:00、13:00、15:00 和 17:00 触发。时钟按所选时区处理夏令时，跳过不存在的本地时间，回拨时同一时刻只触发一次。服务离线错过的时刻会跳过；服务重启时，已经生成的当分钟恢复点会保留并防止重复创建。

「不自动备份」会停用后续定时任务，仍可用「立即备份」。完整文件和增量存储均遵循同一计划，轻量模式保存数据库，素材语义检索模式还会保存两套索引。正在生成的恢复点会写完。[Seek 备份计划说明](https://help.fnnas.com/articles/v1/seek/seek-backup)
