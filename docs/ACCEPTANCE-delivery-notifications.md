# 客户链接到期和评论通知

2026-12-12，在本机独立服务核对 [Seek 分享](https://help.fnnas.com/articles/v1/seek/seek-share)、[项目成员与权限](https://help.fnnas.com/articles/v1/seek/seek-project-permissions) 和[多版本审阅](https://help.fnnas.com/articles/v1/seek/seek-add-version)流程。通知点开后直接定位评论，是本项目增加的操作便利。

## 有效期与开关

- Firefox 复现旧行为。一条限时分享已无法打开，页面仍显示三条链接生效，关闭后重新启用也会报告成功。
- 修复后，限时分享自然到期时，生效数从 3 变为 2。客户再次访问返回 404，先前的原件票据返回 403。旧链接可以手动关闭，再次请求启用时返回 409。未来到期和长期链接均可关闭和恢复。取消关闭不改权限。320 和 390 像素宽度下核对了文字显示和按钮操作。
- Chromium 将浏览器时间设快 90 天，交付页仍按服务端剩余时间倒计时。到期时下载许可统计也随之更新。重新进入页面保持结果。
- 「新建链接」初始范围为单个素材，需要手动选择。Firefox 验证未选素材时无法提交，选好后新链接只展示选中项，旧链接仍失效。不会复制已过期的授权。
- 时间在服务端以 UTC 比较，空值或旧空串代表长期。无时区、异常日期和已到期时间不会当作有效授权。已过期不能再申请水印、云缓存或重试相关后台任务。新签发的播放地址按缓存、分享剩余期限及五分钟上限取短。已签发的地址在手动关闭链接后仍可能短时有效。

## 通知范围与定位

- 私有项目授权移除后，列表先按权限过滤再分页，未读数、单条和全部已读遵循同一条件。Chromium 实测四条通知在撤权后只剩一条全员项目通知，再关闭全员可见后为零。服务暂时不可用时清空旧列表。
- 新评论通知保存可空评论标识。素材当前是 V2，点击 V1 上的原评和回复，均打开 V1 并定位到 1.2 秒。旧记录没有评论标识时只打开素材。项目授权恢复后仍可查看原有可见通知。任务中心的个人通知继续独立处理。
- 测试覆盖旧库升级、归档与恢复、删除评论、删除素材、项目权限和异常关联。未在正式数据库执行升级。已读取或另存的内容无法通过撤权收回。

## 复测

准备好项目依赖、FFmpeg、Playwright 及 Chromium，执行以下命令。浏览器脚本支持 `--chromium` 指定可执行文件及 `--output` 保存截图。

```sh
python -m unittest discover -s tests -p test_share_expiry.py -v
python -m unittest discover -s tests -p test_review_notifications.py -v
python scripts/test-delivery-expiry.py
python scripts/test-review-notifications.py
```
