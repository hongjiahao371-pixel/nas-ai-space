"""Read back real NAS AI Space review exports using only the downloaded Python helper."""
import argparse
import runpy
import subprocess
import sys
import tempfile
from pathlib import Path


def verify(client, library, output):
    seed = runpy.run_path(str(Path(__file__).with_name("test-review-media-match.py")))["seed"]
    _, project, ids, _ = seed(client, library)
    helper = client.get("/assets/editor_link.py")
    helper.raise_for_status()
    tool = output / "editor_link.py"
    assert helper.content == (Path(__file__).resolve().parents[1] / "app/static/editor_link.py").read_bytes()
    tool.write_bytes(helper.content)
    for index, (asset, version) in enumerate(ids, 1):
        label, rate = ("F25", "25") if index == 1 else ("F2997DF", "29.97")
        # Cross the minute boundary and merge two comments on one frame in Resolve.
        for begin, end in ((.2, 1.6), (.2, .5)):
            client.post(f"/api/assets/{asset}/comments", json={
                "version_id": version, "body": "范围", "visibility": "external",
                "time_start": begin, "time_end": end,
            }).raise_for_status()
        for origin in ("source", "manual"):
            files = []
            for fmt, ext in (("premiere", ".xml"), ("fcpxml", ".fcpxml"), ("edl", ".edl")):
                response = client.get(f"/api/projects/{project}/review-export", params={
                    "format": fmt, "version_id": version, "asset_id": asset, "timeline_origin": origin,
                    "timeline_start": "01:00:59:00" if index == 1 else "01:00:59;00", "drop_frame": index == 2,
                })
                response.raise_for_status()
                path = output / (label + "-" + origin + ext)
                path.write_bytes(response.content)
                files.append(path)
            before = [path.read_bytes() for path in files]
            for params in (files, ["--fps", rate, files[-1]]):
                actual = subprocess.check_output([sys.executable, "-I", "-S", tool, "--check", *params], text=True)
                assert "2 个标记" in actual and (" NDF " if index == 1 else " DF ") in actual
                if params == files:
                    assert actual.count("3 个标记") == 2
            assert before == [path.read_bytes() for path in files]
            print(label, origin, "PASS XML / FCPXML / EDL + standalone EDL, grouped markers, no changes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    private_app = runpy.run_path(str(Path(__file__).with_name("test-audio-review-cues.py")))["private_app"]
    with tempfile.TemporaryDirectory() as tmp, private_app(Path(tmp)) as (client, _, library):
        output = args.output or Path(tmp) / "preflight"
        output.mkdir(parents=True, exist_ok=False)
        verify(client, library, output)
