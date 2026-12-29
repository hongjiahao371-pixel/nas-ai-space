"""UPK entrypoint for the single-worker gateway in the public media image.

Place beside /opt/arm_model_gateway.py. The image supplies /weights and a
single native llama.cpp archive in /offline.zip. Never fetch assets at boot.
"""
import json
from pathlib import Path
import runpy
import shutil
import zipfile


def prepare_runtime(stage, archive=Path("/offline.zip"), opt=Path("/opt")):
    prepare = runpy.run_path(str(opt / "prepare.py"))
    manifest = json.loads((opt / "manifest.json").read_bytes())
    arch, spec = prepare["select_runtime"](manifest)
    tar, target = prepare["runtime_paths"](stage, arch, spec)
    name = spec["url"].rsplit("/", 1)[-1]
    with zipfile.ZipFile(archive) as bundle:
        if bundle.namelist() != [name]:
            raise ValueError(f"Expected only {name} in the {arch} offline bundle")
        entry = bundle.getinfo(name)
        # The upstream x64 entry pins the digest but omits the byte count.
        if "size" in spec and entry.file_size != spec["size"]:
            raise ValueError("Incorrect offline runtime size")
        with bundle.open(entry) as source, tar.open("xb") as dest:
            shutil.copyfileobj(source, dest)
    try:
        if prepare["digest"](tar) != spec["sha256"]:
            raise ValueError("Incorrect offline runtime digest")
        prepare["unpack_runtime"](tar, target)
        prepare["verify_runtime"](target, arch)
    finally:
        tar.unlink()
    return target


if __name__ == "__main__":
    import arm_model_gateway

    # Reuse upstream request handling and idle unloading. Only replace the
    # ARM-only runtime loader for this UPK process.
    arm_model_gateway.prepare_runtime = prepare_runtime
    arm_model_gateway.main()
