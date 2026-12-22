"""Build, install and verify Pillow's upstream ImageMath fix until 13.1.0 ships."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig
import tempfile

VERSION = "13.0.0"
ADVISORY = "CVE-2026-137940"
UPSTREAM = "f1d7ae17507a9131ee5f7599dd045a6ef4d40e08"
SOURCE_DIGEST = "676e9b3ed92013102d7bb58760a61315ddf5ecab07f64f71626c0a0ef62d5555"
MODULE = "_imagingmath" + sysconfig.get_config_var("EXT_SUFFIX")


def check(condition, message):
    if not condition:
        raise SystemExit(message)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build(source, output):
    files = [p for p in sorted(source.rglob("*")) if p.is_file()]
    fingerprint = "".join(digest(p) + "  " + p.relative_to(source).as_posix() + "\n" for p in files)
    check(hashlib.sha256(fingerprint.encode()).hexdigest() == SOURCE_DIGEST, "Pillow source integrity check failed")
    output.mkdir(parents=True, exist_ok=True)
    flags = ["-bundle", "-undefined", "dynamic_lookup"] if sys.platform == "darwin" else ["-shared"]
    subprocess.run(["cc", *flags, "-fPIC", "-O2", "-fwrapv", "-I" + sysconfig.get_path("include"),
                    "-I" + str(source), str(source / "_imagingmath.c"), "-lm", "-o", str(output / MODULE)], check=True)


def installed():
    import PIL

    check(PIL.__version__ == VERSION, "Reassess the ImageMath backport before changing Pillow")
    return Path(PIL.__file__).parent / MODULE


def install(directory):
    target = installed()
    check(target.is_file() and not target.is_symlink(), "Unexpected Pillow extension path")
    with tempfile.TemporaryDirectory(dir=target.parent) as work:
        stage = Path(work) / MODULE
        shutil.copyfile(directory / MODULE, stage)
        stage.chmod(0o755)
        os.replace(stage, target)
    verify(directory)


def verify(directory):
    from PIL import Image, ImageMath, _imagingmath

    target = installed()
    check(Path(_imagingmath.__file__).samefile(target), "Unexpected ImageMath module")
    check(digest(target) == digest(directory / MODULE), "Running ImageMath is not the patched binary")
    x, y = Image.new("I", (1, 1), 19), Image.new("I", (1, 1), 4)
    result = [ImageMath.lambda_eval(op, x=x, y=y) for op in (lambda a: a["x"] / a["y"], lambda a: a["x"] % a["y"])]
    check([im.getpixel((0, 0)) for im in result] == [4, 3], "ImageMath smoke test failed")
    print(f"Pillow {VERSION} with upstream {UPSTREAM} verified: {digest(target)}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("build", "install", "ci", "audit"))
    parser.add_argument("--source", type=Path, default=Path("third_party/pillow-imagemath/src"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.action in ("build", "install"):
        check(args.output is not None, "Provide --output with the build directory")
        if args.action == "build":
            build(args.source, args.output)
        else:
            install(args.output)
        return
    check("pillow==" + VERSION in Path("requirements.lock.txt").read_text().splitlines(), "Unexpected Pillow lock")
    check(os.environ.get("GITHUB_ACTIONS") == "true" or sys.prefix != sys.base_prefix,
          "Use an isolated Python environment")
    with tempfile.TemporaryDirectory() as tmp:
        build(args.source, Path(tmp))
        install(Path(tmp))
        if args.action == "audit":
            # pip-audit sees the upstream wheel version only. This one advisory
            # is accounted for by the pinned backport just built and verified.
            subprocess.run([sys.executable, "-m", "pip_audit", "-r", "requirements.lock.txt",
                            "--progress-spinner", "off", "--ignore-vuln", ADVISORY], check=True)


if __name__ == "__main__":
    main()
