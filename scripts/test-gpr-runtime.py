"""Fetch pinned upstream originals for QA, or validate an installed application offline."""
import argparse
import hashlib
import json
import platform
import subprocess
import sys
import tempfile
from pathlib import Path


REV = "446c736a38fb14f51343605c0780d347dc602f89"
# 4x4 mean luminance reference from an independent SDK -> DNG -> rawpy rendering.
CASES = (
    ("Hero5/GOPR2657", "cf4bf90f2cff3ed36e2e51a632078537d1eddc1149279de4ecce1cb2c1879d5b", (4000, 3000), "5b5878533e2f467a20243744171c282b"),
    ("Hero6/GOPR0024", "82e8abdbe66db44e08f01078fe3174cd77d8a9414844f0526cd2d8177cec9778", (4000, 3000), "307bb34f2b3b65342a374716224a4414"),
    ("HERO7/GOPR9231", "0c2003137feb0ca7c9a8adf6cd832bc8fba7ff1b89cf5d77822b22558b9a20fe", (4000, 3000), "2cb38c6d15423a2f0a10343c1a21211f"),
    ("HERO9/GOPR0002", "9249208a3482d6d71d39575210fe19ab3dd737e5e446a4d0718d4bd9d3c4358b", (5568, 4176), "928a593ba78d573f5e5154422a2c3246"),
    ("Fusion/GPFR7066", "096f8eba6a39739bb6cea4b835464c9b35d8ef2c6e6a622e3c3d1760221f32b2", (3104, 3000), "2b53502325316c661c3f516f133b3b14"),
    ("Fusion/GPBK7066", "c03eccdc334dc5b35cf6385799b219f4c9a0bc18ccbe70fe433237d98f352247", (3104, 3000), "1e5f655b2a2c6d82423d3212101f2a11"),
)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


CAPTURE = {
    "GOPR2657": ("HERO5 Black", "2018:12:22 12:55:04", False),
    "GOPR0024": ("HERO6 Black", "2016:01:01 23:07:27", True),
    "GOPR9231": ("HERO7 Black", "2018:09:26 08:25:27", True),
    "GOPR0002": ("HERO9 Black", "2020:10:04 13:31:13", False),
    "GPBK7066": ("FUSION", "2017:09:21 16:40:10", False),
    "GPFR7066": ("FUSION", "2017:09:21 16:40:10", True),
}


def fetch(folder):
    for name, checksum, _, _ in CASES:
        target = folder / (name + ".GPR")
        if target.is_file() and digest(target) == checksum:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target.parent) as f:
            url = f"https://raw.githubusercontent.com/gopro/gpr/{REV}/data/samples/{name}.GPR"
            subprocess.run(["curl", "--fail", "--location", "--silent", "--show-error", "--retry", "3",
                            "--connect-timeout", "10", "--max-time", "90", "-o", f.name, url], check=True)
            if digest(Path(f.name)) != checksum:
                raise ValueError(f"Upstream checksum mismatch: {name}")
            # Keep the temporary file's cleanup semantics; expose only verified content.
            target.write_bytes(Path(f.name).read_bytes())
            target.chmod(0o644)


def verify(folder, app_root):
    sys.path.insert(0, str(app_root.resolve()))
    from app.services.gpr_preview import render_gpr
    from PIL import Image
    import rawpy

    result = {"arch": platform.machine(), "rawpy": rawpy.__version__, "samples": {}}
    with tempfile.TemporaryDirectory() as d:
        destination = Path(d) / "preview.jpg"
        for name, checksum, expected, signature in CASES:
            source = folder / (name + ".GPR")
            assert digest(source) == checksum, name
            fields = {}
            dims = render_gpr(source, destination, 1024, metadata=fields)
            assert dims == expected, (name, dims)
            model, date, has_location = CAPTURE[source.stem]
            assert (fields.get("Make"), fields.get("Model"), fields.get("DateTimeOriginal")) == ("GoPro", model, date)
            assert ("latitude" in fields) == ("longitude" in fields) == has_location
            with Image.open(destination) as im:
                assert im.format == "JPEG" and im.size == (1024, round(expected[1]*1024/expected[0]))
                assert not im.getexif(), "Camera EXIF should not be embedded in the preview"
                actual = im.convert("L").resize((4, 4), Image.Resampling.BOX).tobytes()
                delta = max(abs(a-b) for a,b in zip(actual, bytes.fromhex(signature)))
                assert delta <= 5, (name, delta)
                result["samples"][name] = {"sensor": dims, "preview": im.size, "max_luma_error": delta}
                result["samples"][name].update(camera=model, date_verified=True, gps_present=has_location)
            assert digest(source) == checksum
        before = digest(destination)
        truncated = Path(d) / "truncated.gpr"
        with source.open("rb") as f:
            truncated.write_bytes(f.read(64))
        try:
            render_gpr(truncated, destination, 640)
        except ValueError:
            pass
        else:
            raise AssertionError("Truncated GPR accepted")
        assert digest(destination) == before and not list(Path(d).glob(".gpr-*"))
        result["preserved_previous_preview"] = True
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["fetch", "verify"])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--app-root", type=Path, default=Path("/app"))
    opts = parser.parse_args()
    if opts.mode == "fetch":
        fetch(opts.folder)
    else:
        verify(opts.folder, opts.app_root)
