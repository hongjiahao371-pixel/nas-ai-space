# NAS AI Space v1.17.0

## 从素材入库到客户交付

- 视频完整代理尚未生成时，团队可从头边转边播，最高 960 × 540。客户链接仍遵守水印与预览权限。
- 项目绑定 NAS 目录后可立即同步，每五分钟复查。符合唯一匹配条件的改名或移动保留素材编号。
- 新视频可自动生成播放和 ProRes 剪辑代理。已有项目默认不开启自动转码。
- 多名访客可分别选片，按链接和浏览器区分，支持清除个人评分、查看均分及导出 Excel。署名不验证身份。
- 安装向导根据硬件推荐方案，支持按 CPU 架构打包和导入单个素材检索 ZIP。
- 分享前可检查原件、受保护预览和链接状态。访客扫码回执只确认该设备当时可达，不能保证其他网络可达。

## 公开镜像

主应用和可选的媒体检索服务均提供 Linux AMD64 和 ARM64 镜像。Docker 会按主机架构选择对应版本。

```sh
docker pull ghcr.io/hongjiahao371-pixel/nas-ai-space:1.17.0
docker pull ghcr.io/hongjiahao371-pixel/nas-ai-space:1.17.0-media
```

## 安装与升级

新用户可使用[安装向导](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.17.0/README.md)。升级前请先备份并保留配置、数据和原有挂载目录。若在环境文件中手动固定了 `NAS_AI_APP_IMAGE` 或 `NAS_AI_MEDIA_IMAGE`，请同步更新为对应的新标签。完整素材检索可自动下载模型，或在向导中导入包含两个 GGUF 和 Linux 运行包的 ZIP。容器镜像、其他模型仍需单独准备。

[新功能操作与实测](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.17.0/docs/ACCEPTANCE-seek-workflows.md) · [验收范围及已知限制](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.17.0/docs/SEEK-ALIGNMENT.md) · [备份与恢复](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/v1.17.0/docs/RECOVERY.md)
