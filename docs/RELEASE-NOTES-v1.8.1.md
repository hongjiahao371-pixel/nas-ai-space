# v1.8.1 模型启动兼容性修复

默认 Ollama 与 AMD ROCm 镜像由 0.30.8 升至 0.32.3。该稳定版本包含 [Ollama 官方 AMX 构建修复](https://github.com/ollama/ollama/pull/17244)，针对部分 Intel 服务器处理器在模型预热时崩溃的问题。文字向量与图片模型保持不变。

运行检查现在记录处理器、镜像摘要、服务版本及每种模型真正使用的后端；专门的 AMX 对照检查要求在同一主机上保留旧版崩溃，并完成新版文字向量及图片推理。无 AMX 的机器和普通 CPU 回退不计为该项通过。三台同型号 Xeon 运行器均完成旧版崩溃／新版成功的同机对照，双架构回归通过；详细结果见 [v1.8.1 验证记录](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/main/docs/ACCEPTANCE-v1.8.1.md)。

使用公共安装配置的用户通过正常升级更新其中的 Ollama 模型服务。AMD ROCm 的镜像版本已同步，实际 GPU 推理仍须在匹配驱动的设备上验证。使用独立 Intel 模型服务的现有 NAS 不切换模型后端，保留原模型、数据、挂载、权限和资源保护设置。

此补丁不改变素材管理与审阅功能；Safari、Premiere 和厂商授权解码器等验收边界沿用 [v1.8.0 说明](https://github.com/hongjiahao371-pixel/nas-ai-space/blob/main/docs/RELEASE-NOTES-v1.8.0.md)。
