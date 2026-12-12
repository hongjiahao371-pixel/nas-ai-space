"""Verify protected delivery edits using a temporary loopback app, real FFmpeg and local S3.

Run with the application and Playwright Python dependencies installed:
    python scripts/test-share-watermark-refresh.py --rclone /path/to/rclone
"""
import argparse
import runpy
import secrets
import subprocess
import tempfile
import time
from pathlib import Path

import cv2
import httpx


def verify(work, api, base, store, endpoint):
    def request(method, url, **kwargs):
        response = api.request(method, url, **kwargs)
        assert response.is_success, f"Local API returned {response.status_code}"
        return response.json()

    auth = request("POST", "/api/auth/bootstrap", json={
        "username": "editor", "display_name": "Editor", "password": secrets.token_urlsafe(24),
    })
    api.headers["Authorization"] = "Bearer " + auth["token"]
    project = request("POST", "/api/projects", json={"name": "Screening"})["id"]
    source = work / "source.mp4"
    subprocess.run([
        "ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", "color=black:s=1280x720:r=25:d=2",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source),
    ], check=True)
    video = request("POST", "/api/uploads", content=source.read_bytes(), headers={"X-Filename": source.name})["file"]
    asset = request("POST", f"/api/projects/{project}/assets", json={"title": "Preview", "file_id": video["id"]})
    store.create_bucket(Bucket="review")

    def wait_ready(path):
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            wm = request("GET", path + "/watermarks")
            cloud = request("GET", path + "/cloud-cache?verify=true")
            if not wm["active"] and not cloud["active"]:
                assert wm["total"] == wm["ready"] == 1, "File watermark did not finish"
                assert cloud["ready"] == 1 and cloud["videos"][0]["state"] == "verified", "Cloud copy not verified"
                return
            time.sleep(.25)
        raise TimeoutError("Local watermark or cloud job timed out")

    def create(name):
        link = request("POST", f"/api/projects/{project}/shares", json={
            "name": name, "asset_id": asset["id"], "version_id": asset["cover_version_id"],
            "can_download": True, "file_watermark": True, "watermark_text": "FIRST MARK",
            "watermark_position": "tl", "watermark_scale": 38, "cloud_quality": "480p",
        })
        path = f"/api/shares/{link['id']}"
        wait_ready(path)
        return path, "/api/public/shares/" + link["token"]

    def inspect(guest, public, label, expected_side):
        response = guest.post(public, json={})
        assert response.status_code == 200
        media = response.json()["assets"][0]["versions"][0]
        assert media["watermark_status"] == "ready" and media["cloud_quality"] == "480p"
        ticket = media["qualities"]["480p"]
        redirect = guest.get(ticket)
        assert redirect.status_code == 307
        url = redirect.headers["location"]
        assert url.startswith(endpoint + "/")
        assert guest.get(url.split("?")[0]).status_code in {401, 403}
        clip = guest.get(url, headers={"Range": "bytes=0-"})
        assert clip.status_code == 206
        local = guest.get(ticket + "?local=true")
        assert local.status_code == 200 and local.content == clip.content
        cached = work / f"{label}.mp4"
        cached.write_bytes(clip.content)
        stream = cv2.VideoCapture(str(cached))
        try:
            ok, frame = stream.read()
            assert ok and frame.shape[0] == 480
            y, x = frame.shape[0] // 2, frame.shape[1] // 2
            bright = [int((part[:, :, 1] > 128).sum()) for part in (frame[:y, :x], frame[y:, x:])]
            assert bright[expected_side] > 50 and bright[1 - expected_side] == 0, bright
        finally:
            stream.release()
        print(f"{label}: private S3 206, frame {frame.shape[1]}x480, bright pixels TL/BR {bright}")
        return (ticket, media["media_url"], media["download_url"]), url.split("?")[0], clip.content

    path, first = create("First")
    _, second = create("Second")
    inventory = "/api/settings/cloud-cache/objects"
    items = request("GET", inventory)["items"]
    assert len(items) == 1 and items[0]["references"] == 2
    with httpx.Client(base_url=base, timeout=20, trust_env=False) as guest:
        tickets, old, initial = inspect(guest, first, "original", 0)
        revision = request("GET", path + "/settings")["revision"]
        change = request("PATCH", path + "/settings", json={
            "revision": revision, "watermark_text": "SECOND MARK", "watermark_position": "br",
        })
        assert change["watermark_reprocessing"] and change["cloud_reprocessing"]
        assert all(guest.get(ticket).status_code == 403 for ticket in tickets)
        wait_ready(path)
        _, new, updated = inspect(guest, first, "updated", 1)
        assert old != new and initial != updated
        _, kept, original = inspect(guest, second, "other-link", 0)
        assert kept == old and original == initial
        assert sorted(i["references"] for i in request("GET", inventory)["items"]) == [1, 1]
        request("PUT", path + "/enabled?enabled=false")
        revision = request("GET", path + "/settings")["revision"]
        request("DELETE", path, json={"revision": revision, "confirm": True})
        assert guest.post(first, json={}).status_code == 404
        assert inspect(guest, second, "after-delete", 0)[2] == initial
    result = request("POST", f"/api/asset-versions/{asset['cover_version_id']}/ticket?variant=original")
    assert api.get(result["url"]).content == source.read_bytes()
    assert len(store.list_objects_v2(Bucket="review")["Contents"]) == 1
    print("PASS: 3 old tickets denied, other share and original bytes preserved, edited cloud object removed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rclone", default="rclone")
    args = parser.parse_args()
    helper = Path(__file__)
    local_store = runpy.run_path(str(helper.with_name("test-cloud-delivery.py")))["local_store"]
    private_app = runpy.run_path(str(helper.with_name("test-audio-review-cues.py")))["private_app"]
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        with local_store(root, args.rclone) as (storage, options):
            with private_app(root, extra_env=options) as (client, origin, _):
                verify(root, client, origin, storage, options["NAS_AI_SHARE_CACHE_ENDPOINT"])
