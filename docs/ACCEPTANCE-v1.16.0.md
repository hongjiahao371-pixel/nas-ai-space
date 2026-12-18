# NAS AI Space v1.16.0 发布与验收

2026-12-18，候选提交 [10a94e4](https://github.com/hongjiahao371-pixel/nas-ai-space/commit/10a94e4fd9b8a956bb2f8a3517cb54e63c81159f) 已合入主线。[正式发布](https://github.com/hongjiahao371-pixel/nas-ai-space/releases/tag/v1.16.0)对应 [8069b87](https://github.com/hongjiahao371-pixel/nas-ai-space/commit/8069b875ab2ebfd8f38e29ffea48c9a4234ef54e)。新增功能的入口、权限及使用限制见[客户选片、资产水印、剪辑交付与 AI 管理](ACCEPTANCE-delivery-index-scope.md)。

## 公开交付

[主线检查](https://github.com/hongjiahao371-pixel/nas-ai-space/actions/runs/50258627159)和[发布流水线](https://github.com/hongjiahao371-pixel/nas-ai-space/actions/runs/50258627178)均通过。AMD64、ARM64 在各自的原生 Linux 环境完成测试，并核对发布的镜像与受测镜像一致。发布任务使用空 Docker 配置匿名拉取应用及媒体镜像，验证应用启动及版本。

| GHCR 标签 | 平台 | 清单摘要 |
| --- | --- | --- |
| `1.16.0`、`1.16`、`latest` | Linux AMD64、ARM64 | `sha256:bf8d827a910ff209715b714e5b9bbf11214a4634c8fb0f7798ed287ac5c18e39` |
| `1.16.0-media` | Linux AMD64、ARM64 | `sha256:5b0ae95f20d4ed24b42d08feec044a1587cc678b1697920f7a7aab8f9cce83b4` |

本机另用空凭据查询 GHCR，复核四份平台配置、清单摘要和标签。旧标签 `1.15.1`、`1.15.1-media` 及 `1.15` 仍指向原摘要。匿名下载 [源码包](https://github.com/hongjiahao371-pixel/nas-ai-space/releases/download/v1.16.0/nas-ai-space-v1.16.0.tar.gz) 和 [SHA256SUMS](https://github.com/hongjiahao371-pixel/nas-ai-space/releases/download/v1.16.0/SHA256SUMS)，核对 505 个文件与标签对应的 Git 归档一致。源码包 SHA-256 为 `58efc9c683820af56e5a2cacdac4e6527e67e016e9270498c6180ab214813be9`。

## 正式 NAS

Intel NAS 从 v1.15.1 升至 v1.16.0，沿用设备专用基础镜像、本地模型及挂载。核验发布提交中的 182 个运行文件。只切换应用和素材索引容器，另外 13 个容器保持原实例。验收时 15 个服务健康，新容器重启数均为 0。升级前后分别创建并校验数据库备份和双索引恢复包。两个旧版回退容器已核对挂载及配置，未执行实际回切。

- 停机快照和上线后快照均通过完整性与外键检查。逐表核对 72 张原表，全部文件记录、项目、素材版本、评论、账号及设置保持一致。新增选片表为空。既有保留策略清理了 3 条已完成的扫描历史，保留的 2,000 条任务内容相同。
- 对文本和素材两套索引逐条核对向量、标识和关联数据，升级前后一致。素材索引状态库只变化了工作进程心跳。
- 正式服务实测文件名搜索及三次语义检索。三次都走素材优先路径，每次均返回 5 个带向量分数的结果。核验 Chromium、Firefox 扩展下载及 ZIP 完整性，版本仍为 0.8.4。
- 局域网 Chromium 验证登录页、未登录访问限制和应用脚本哈希。管理页面通过 SSH 代取只读数据，验证品牌水印、项目索引、星级筛选、批量代理入口和剪辑档位限制。

## 隔离环境逐项实测

| 项目 | 结果 |
| --- | --- |
| 完整回归 | 本机 632 项，630 通过，跳过 JPEG XL、GPR。Intel NAS 632 项，631 通过，跳过需 Node 的地址分类。两边的跳过项均在另一端通过 |
| 迁移 | 生产库只读副本连续初始化两次，原表数据保持一致。创建临时用户和项目，验证链接访问及撤权 |
| 客户选片 | 访客五星、链接筛选、Excel 下载并读取、清除及权限变更通过 |
| 水印 | 同一分享从左上改至右下，下载文件两处各核得 8,097 个红色标记像素，旧票据失效。关闭水印后原片下载仍关闭。临时 S3 签名播放返回 206，验证其他链接不受影响 |
| 代理 | 三档 H.264 与两档 ProRes 各核对 36 帧及音轨。两档批量包与原片旁副本逐字节一致，原片哈希不变。另验两种时码、换版、撤权、同名和文件冲突 |
| AI 管理 | 独立 Qdrant 与本地模型验证 PNG 及 DOCX 推理、项目重建、共享素材排除、旧任务拦截、向量清理、恢复及两套筛选索引 |
| 手动导入 | Chromium、Firefox 验证安装向导选择、缺件和重试。NAS 另用正式导入命令校验约 842 MiB 模型与运行包。断网启动返回 768 维向量 |
| 预览回归 | 7 页 PDF 的素材库、版本审阅末页均返回 1,600 像素大图。另跑文档边界及 IDML 转换测试 |

写入、撤权、换版、模型导入使用隔离数据。本轮没有向正式项目添加测试素材或修改客户权限。公开 ARM64 镜像由原生构建节点测试，未在实体 ARM NAS 部署。公网对象存储性能和桌面剪辑软件重新关联不在本轮验收范围。
