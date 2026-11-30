#!/usr/bin/env python3
"""Exercise real Office/FFmpeg previews with synthetic data in an isolated runtime."""
from __future__ import annotations

import argparse
import io
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import zipfile


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--work-root", type=Path, help="Writable test-data volume, separate from a constrained /tmp")
    args = parser.parse_args()
    args.evidence.mkdir(parents=True, exist_ok=True)

    def save_evidence(name: str, data: bytes) -> None:
        # The application sets a private umask. These synthetic fixtures must
        # remain readable by the host's CI artifact uploader after Docker exits.
        path = args.evidence / name
        path.write_bytes(data)
        path.chmod(0o644)

    sys.path.insert(0, str(args.app_root.resolve()))
    with tempfile.TemporaryDirectory(prefix="nas-ai-preview-runtime-", dir=args.work_root) as directory:
        root = Path(directory)
        library = root / "library"
        library.mkdir()
        os.environ.update({
            "NAS_AI_DATA_DIR": str(root / "data"), "NAS_AI_SCAN_ROOT": str(library),
            "NAS_AI_API_TOKEN": "", "NAS_AI_QDRANT_URL": "http://127.0.0.1:1",
            "NAS_AI_LOCAL_AI_URL": "", "NAS_AI_EMBEDDING_MODEL": "",
            "NAS_AI_VISION_MODEL": "", "NAS_AI_CHAT_MODEL": "",
            "NAS_AI_MULTIMODAL_ENABLED": "false", "NAS_AI_MULTIMODAL_URL": "",
            "NAS_AI_AUTO_INDEX_ENABLED": "false", "NAS_AI_WATCH_ENABLED": "false",
            "NAS_AI_AUTOMATIC_BACKUP_ENABLED": "false", "NAS_AI_TASK_WORKERS": "1",
            "NAS_AI_BACKGROUND_MEMORY_FLOOR_MB": "0", "NAS_AI_MIN_FREE_SWAP_MB": "0",
        })
        from docx import Document
        from pptx import Presentation
        import xlsxwriter
        from pypdf import PdfReader
        from fastapi.testclient import TestClient
        from app.main import app, state
        from app.services.scanner import scan_library

        logging.disable(logging.CRITICAL)
        document = Document()
        document.add_heading("Office runtime acceptance", 0)
        table = document.add_table(rows=2, cols=2)
        table.cell(0, 0).text = "Layout table"
        table.cell(1, 1).text = "Preserved value 42"
        document.add_page_break()
        document.add_paragraph("Second page acceptance")
        document.save(library / "layout.docx")
        presentation = Presentation()
        slide = presentation.slides.add_slide(presentation.slide_layouts[1])
        slide.shapes.title.text = "Slide runtime acceptance"
        slide.placeholders[1].text = "Original layout"
        presentation.save(library / "slides.pptx")
        with xlsxwriter.Workbook(library / "chart.xlsx") as book:
            sheet = book.add_worksheet("Data")
            sheet.set_column("A:A", 36)
            sheet.write_row(0, 0, ["Chart runtime acceptance", "Value"])
            sheet.write_column(1, 0, ["One", "Two", "Three"])
            sheet.write_column(1, 1, [4, 9, 6])
            chart = book.add_chart({"type": "column"})
            chart.add_series({"categories": "=Data!$A$2:$A$4", "values": "=Data!$B$2:$B$4"})
            sheet.insert_chart("D2", chart)
            sheet.fit_to_pages(1, 1)
        subprocess.run([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=25",
            "-t", "1", "-c:v", "libx265", "-x265-params", "pools=1:frame-threads=1:log-level=error",
            "-pix_fmt", "yuv420p", str(library / "hevc.mp4"),
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=30)
        checks = []

        with TestClient(app) as client:
            def request(method: str, path: str, **kwargs):
                response = client.request(method, path, **kwargs)
                assert response.is_success, (path, response.status_code, response.text[:200])
                return response.json()

            row = state.database.create_library("Runtime fixtures", str(library))
            scan_library(state.database, row, lambda *_: None, lambda: False)
            project = request("POST", "/api/projects", json={"name": "Runtime acceptance"})
            assets = {}
            for file in state.database.fetchall("SELECT * FROM files WHERE library_id=?", (row["id"],)):
                assets[file["name"]] = request("POST", f"/api/projects/{project['id']}/assets",
                                             json={"file_id": file["id"], "title": file["name"]})

            def share(asset, protected=False):
                return request("POST", f"/api/projects/{project['id']}/shares", json={
                    "name": "Preview acceptance", "asset_id": asset["id"],
                    "file_watermark": protected, "watermark_text": "REVIEW COPY" if protected else "",
                    "can_download": False,
                })

            def ready(link):
                deadline = time.monotonic() + 180
                while time.monotonic() < deadline:
                    result = request("POST", f"/api/public/shares/{link['token']}", json={})
                    version = result["assets"][0]["versions"][0]
                    if version.get("preview_status") == "error" or version.get("watermark_status") == "error":
                        failures = state.database.fetchall("SELECT type, error FROM tasks WHERE status='failed'")
                        raise AssertionError({"version": version, "failed_tasks": failures})
                    if version.get("media_url") and not version.get("preview_status"):
                        return version
                    time.sleep(.15)
                raise AssertionError("Preview did not finish before its deadline")

            for name, expected, pages in [
                ("layout.docx", "Second page acceptance", 2),
                ("slides.pptx", "Slide runtime acceptance", 1),
                ("chart.xlsx", "Chart runtime acceptance", 1),
            ]:
                asset = assets[name]
                link = share(asset)
                # A customer opens the file first; the authenticated views must
                # join that conversion rather than queueing a second one.
                request("POST", f"/api/public/shares/{link['token']}", json={})
                version_id = asset["cover_version_id"]
                file_id = asset["versions"][0]["file_id"]
                request("POST", f"/api/asset-versions/{version_id}/ticket?auto_prepare=true")
                request("POST", f"/api/files/{file_id}/ticket?include_document_preview=true")
                version = ready(link)
                response = client.get(version["media_url"])
                assert response.status_code == 200
                save_evidence(name + ".pdf", response.content)
                pdf = PdfReader(io.BytesIO(response.content))
                assert len(pdf.pages) == pages
                text = "\n".join(page.extract_text() for page in pdf.pages)
                assert expected in text, (name, text)
                assert not version.get("download_url")
                tasks = state.database.fetchall(
                    "SELECT * FROM tasks WHERE type='office_preview' AND json_extract(payload_json,'$.file_id')=?",
                    (file_id,),
                )
                assert len(tasks) == 1, tasks
                checks.append({"file": name, "pages": pages, "conversion_tasks": len(tasks)})
                print(json.dumps(checks[-1]), flush=True)
                if name == "layout.docx":
                    protected = share(asset, True)
                    watermarked = ready(protected)
                    marked = client.get(watermarked["media_url"]).content
                    marked_pdf = PdfReader(io.BytesIO(marked))
                    assert len(marked_pdf.pages) == 2 and marked != response.content
                    assert all(len(page.images) >= 1 for page in marked_pdf.pages)
                    save_evidence("watermarked.pdf", marked)
                    request("PUT", f"/api/shares/{protected['id']}/enabled?enabled=false")
                    assert client.get(watermarked["media_url"]).status_code == 403
                    checks.append({"watermark_pages": 2, "revoked_media_status": 403})

            video = ready(share(assets["hevc.mp4"]))
            data = client.get(video["media_url"], headers={"Range": "bytes=0-1023"})
            assert data.status_code == 206 and len(data.content) == 1024
            version = state.workspaces.version(assets["hevc.mp4"]["cover_version_id"])
            probe = json.loads(subprocess.check_output([
                "ffprobe", "-v", "error", "-show_entries", "stream=codec_name", "-of", "json", version["proxy_path"],
            ]))
            assert probe["streams"][0]["codec_name"] == "h264"
            assert set(video["qualities"]) == {"480p", "720p"}
            checks.append({"hevc_proxy": "h264", "range_status": 206, "qualities": ["480p", "720p"]})

            for browser in ("chromium", "firefox", "safari"):
                response = client.get("/api/capture/extension", params={"browser": browser})
                assert response.status_code == 200
                with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                    prefix = "nas-ai-space-clipper/" if browser == "chromium" else ""
                    manifest = json.loads(archive.read(prefix + "manifest.json"))
                    assert len(manifest["commands"]) == 3
                    assert archive.read(prefix + "page-tools.js")
                checks.append({"extension_package": browser, "version": manifest["version"]})
        result = {"ok": True, "checks": checks, "scope": "synthetic isolated runtime; no production or browser acceptance"}
        save_evidence("result.json", (json.dumps(result, indent=2) + "\n").encode())
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
