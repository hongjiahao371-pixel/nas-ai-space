#!/usr/bin/env python3
"""Generate the ARM Compose overlay from the machine running Docker.

Run in the Compose project directory. Regenerate after changing hardware,
mounts, NAS_AI_ARM_PROFILE, NAS_AI_RKNN or NAS_AI_RKMPP. Worker settings use
Compose interpolation, so explicit environment overrides remain effective.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import re
import stat
import tempfile


SWITCHES = ("NAS_AI_ARM_PROFILE", "NAS_AI_RKNN", "NAS_AI_RKMPP")
DMA_SYSTEM = "/dev/dma_heap/system"
RKNN_LIBRARY = "/usr/lib/librknnrt.so"


def switches(env_file: Path) -> dict[str, str]:
    """Read only selection switches, without evaluating shell expressions."""
    values = {}
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            key, sep, value = re.sub(r"^export\s+", "", line.strip()).partition("=")
            key = key.strip()
            if sep and key in SWITCHES:
                values[key] = value.split("#", 1)[0].strip().strip("'\"")
    for key in SWITCHES:
        value = os.environ.get(key, values.get(key, "")).strip().lower() or "auto"
        choices = ("auto", "light", "standard") if key == "NAS_AI_ARM_PROFILE" else (
            "auto", "off", "on", "0", "1", "false", "true", "no", "yes",
        )
        if value not in choices:
            raise ValueError(f"{key} 需要选择 {', '.join(choices)}")
        values[key] = value
    return values


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="ascii", errors="ignore")
    except OSError:
        return ""


def memory_kib(root: Path) -> tuple[int, int]:
    info = dict(re.findall(r"(?m)^(MemTotal|SwapTotal):\s*(\d+)\s+kB", read_text(root / "proc/meminfo")))
    return int(info.get("MemTotal", 0)), int(info.get("SwapTotal", 0))


def tuning(profile: str, swap_kib: int) -> dict[str, str]:
    light = profile == "light"
    n = 1 if light else 2
    defaults = {
        "TASK_WORKERS": n,
        "INDEX_WORKERS": n,
        "FACE_WORKERS": 1,
        "CAPTION_UPGRADE_WORKERS": 1,
        "VISION_CONCURRENCY": 1,
        "INDEX_BATCH_SIZE": 40 if light else 80,
        "AUTO_INDEX_BATCH_SIZE": 25 if light else 40,
        "MIN_AVAILABLE_MEMORY_MB": 1536 if light else 2048,
        "BACKGROUND_MEMORY_FLOOR_MB": 1024 if light else 1280,
        # A fixed 512 MiB gate can block all jobs on a small zram device.
        "MIN_FREE_SWAP_MB": min(256 if light else 512, swap_kib // 4096),
        "MULTIMODAL_MEMORY_FLOOR_MB": 2048 if light else 2560,
    }
    env = {"NAS_AI_ARM_PROFILE": profile}
    for name, value in defaults.items():
        key = "NAS_AI_" + name
        env[key] = f"${{{key}:-{value}}}"
    return env


def rockchip_nodes(root: Path) -> tuple[bool, list[str]]:
    """Require a real RKNPU card/render pair on a single RK3588 platform device."""
    compatible = read_text(root / "proc/device-tree/compatible").lower().split("\0")
    rk3588 = any(item.strip() in ("rockchip,rk3588", "rockchip,rk3588c") for item in compatible)
    nodes: dict[Path, dict[str, str]] = {}
    for entry in sorted((root / "sys/class/drm").glob("*")):
        match = re.fullmatch(r"(card|renderD)[0-9]+", entry.name)
        if not match:
            continue
        device = entry / "device"
        if match[1] == "renderD":
            uevent = read_text(device / "uevent").lower()
            if re.search(r"rockchip,rk3588c?-rknpu(?![a-z0-9_-])", uevent):
                rk3588 = True
        try:
            # A Mali display/GPU can use the same node numbers on another NAS.
            if Path(os.readlink(device / "driver")).name.lower() != "rknpu":
                continue
            key = device.resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        nodes.setdefault(key, {})[match[1]] = "/dev/dri/" + entry.name
    pairs = [pair for pair in nodes.values() if "card" in pair and "renderD" in pair]
    if not rk3588 or len(pairs) != 1:
        return rk3588, []
    return True, [pairs[0]["card"], pairs[0]["renderD"]]


def device_groups(root: Path, paths: list[str]) -> dict[str, int]:
    groups = {}
    for path in paths:
        try:
            info = (root / path.lstrip("/")).lstat()
        except OSError:
            return {}
        if not stat.S_ISCHR(info.st_mode):
            return {}
        groups[path] = info.st_gid
    return groups


def asset(path: Path, executable: bool = False) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and info.st_size > 0 and (not executable or os.access(path, os.X_OK))


def enable_hardware(app: dict, runtime: Path, root: Path, options: dict[str, str]) -> None:
    rk3588, drm = rockchip_nodes(root)
    if not rk3588:
        return
    devices: dict[str, int] = {}
    volumes = []
    rknn, rkmpp = runtime / "rknn", runtime / "rkmpp"
    enabled = {"auto", "1", "true", "on", "yes"}
    if (options["NAS_AI_RKNN"] in enabled and drm and not rknn.is_symlink()
            and asset(rknn / "mobilenet_v1.rknn") and asset(rknn / "labels.txt")
            and (root / RKNN_LIBRARY.lstrip("/")).is_file()):
        npu = device_groups(root, [*drm, DMA_SYSTEM])
        if npu:
            app["environment"]["NAS_AI_RKNN"] = "auto"
            volumes.extend([f"{RKNN_LIBRARY}:/opt/lib/librknnrt.so:ro", "./runtime/rknn:/opt/rknn:ro"])
            devices.update(npu)
    if (options["NAS_AI_RKMPP"] in enabled and not rkmpp.is_symlink()
            and asset(rkmpp / "ld.so", executable=True) and asset(rkmpp / "ffmpeg", executable=True)
            and (rkmpp / "lib").is_dir() and not (rkmpp / "lib").is_symlink()):
        mpp = device_groups(root, ["/dev/mpp_service", DMA_SYSTEM, "/dev/dma_heap/cma"])
        if mpp:
            app["environment"]["NAS_AI_RKMPP"] = "auto"
            volumes.append("./runtime/rkmpp:/opt/rkmpp:ro")
            devices.update(mpp)
    if devices:
        app["devices"] = [f"{path}:{path}:rw" for path in sorted(devices)]
        app["group_add"] = [str(gid) for gid in sorted(set(devices.values()))]
        app["volumes"] = volumes


def overlay(runtime: Path, options: dict[str, str], root: Path = Path("/")) -> dict:
    host = platform.uname()
    mem, swap = memory_kib(root)
    profile = options["NAS_AI_ARM_PROFILE"]
    if profile == "auto":
        profile = "light" if mem <= 8 * 1024**2 else "standard"
    common = tuning(profile, swap)
    services = {key: {"environment": dict(common, NAS_AI_RKNN="off", NAS_AI_RKMPP="off")}
                for key in ("app", "indexer")}
    if host.system == "Linux" and host.machine.lower() in {"aarch64", "arm64"}:
        enable_hardware(services["app"], runtime, root, options)
    return {"services": services}


def write_overlay(output: Path, data: dict) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    # A failed run must leave the last valid deployment file intact.
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".arm-profile-") as temp:
        path = Path(temp) / "overlay.json"
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        path.replace(output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, default=Path("runtime"),
                        help="Host copy to probe, mounted as ./runtime relative to the base Compose file")
    parser.add_argument("--output", type=Path, default=Path("runtime/arm-profile.json"))
    parser.add_argument("--env-file", type=Path, help="Compose environment file (default .env in current directory)")
    args = parser.parse_args()
    if args.env_file is not None and not args.env_file.is_file():
        parser.error("--env-file 不存在")
    try:
        data = overlay(args.runtime, switches(args.env_file or Path(".env")))
        write_overlay(args.output, data)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"无法生成 ARM 配置：{exc}\n")
    env = data["services"]["app"]["environment"]
    print(json.dumps({"profile": env["NAS_AI_ARM_PROFILE"], "rknn": env["NAS_AI_RKNN"],
                      "rkmpp": env["NAS_AI_RKMPP"], "output": str(args.output)}))


if __name__ == "__main__":
    main()
