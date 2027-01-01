from __future__ import annotations

import json
import asyncio
import io
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from importlib.util import find_spec, module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import numpy as np

TEST_ROOT = Path(tempfile.mkdtemp(prefix="nas-ai-space-tests-"))
SCAN_ROOT = TEST_ROOT / "library"
DATA_ROOT = TEST_ROOT / "data"
SCAN_ROOT.mkdir()
DATA_ROOT.mkdir()
os.environ["NAS_AI_SCAN_ROOT"] = str(SCAN_ROOT)
os.environ["NAS_AI_DATA_DIR"] = str(DATA_ROOT)
os.environ["NAS_AI_LOCAL_AI_URL"] = ""
os.environ["NAS_AI_EMBEDDING_MODEL"] = ""
os.environ["NAS_AI_VISION_MODEL"] = ""
os.environ["NAS_AI_CHAT_MODEL"] = ""
# Tests must never discover the production Qdrant/model services through Docker DNS.
os.environ["NAS_AI_QDRANT_URL"] = "http://127.0.0.1:1"
os.environ["NAS_AI_MULTIMODAL_ENABLED"] = "false"
os.environ["NAS_AI_MULTIMODAL_URL"] = ""

from fastapi.testclient import TestClient
from PIL import Image, UnidentifiedImageError

from app.config import settings
from app.database import Database
from app.main import (
    LOGIN_FAILURES,
    PUBLIC_ACCESS_FAILURES,
    _controller_status,
    _focus_answer_evidence,
    _natural_date_filter,
    _publish_upload,
    _production_readiness,
    _select_answer_sources,
    app,
    state,
)
from app.services.albums import analyze_events, analyze_places
from app.services.extractors import (
    _convert_image,
    _extract_video_frames,
    create_thumbnail,
    index_file,
    prepare_caption_upgrade_image,
    split_chunks,
)
from app.services.hardware import GPU, _make_plan
from app.services.local_ai import (
    LocalAIClient,
    _PriorityGate,
    _fallback_common_arrangements,
    _parse_json_object,
    _parse_rerank_values,
    _render_common_answer,
    _sanitize_answer_citations,
)
from app.services.organizer import _similar_components, analyze_duplicates, analyze_similar
from app.services.proxy import generate_look_preview, generate_proxy
from app.services.productivity import ProductivityService
from app.services.recycle import RecycleBin
from app.services.scanner import scan_library
from app.services.search import SearchService, _partial_coverage_cap, _query_groups
from app.services.tasks import TaskManager
from app.services.watcher import LibraryWatcher
from app.services.workspaces import WorkspaceService

# ops 边车是纯 stdlib 脚本（docker/ 不是包），按文件路径加载以单测其校验与持久化逻辑
_OPS_AGENT_SPEC = spec_from_file_location(
    "ops_agent", Path(__file__).resolve().parent.parent / "docker" / "ops_agent.py"
)
ops_agent = module_from_spec(_OPS_AGENT_SPEC)
_OPS_AGENT_SPEC.loader.exec_module(ops_agent)


class NullVectors:
    def search(self, vector, limit, kind="", library_ids=None, file_ids=None):
        return []

    def delete_files(self, file_ids):
        return None


class SemanticVectors:
    def __init__(self, file_id: int):
        self.file_id = file_id

    def search(self, vector, limit, kind="", library_ids=None, file_ids=None):
        return [{
            "score": 0.92,
            "payload": {"file_id": self.file_id, "content": "时间轴里的关键词", "start_time": 12.5},
        }]


class RankedVectors:
    def __init__(self, hits):
        self.hits = hits

    def search(self, vector, limit, kind="", library_ids=None, file_ids=None):
        return self.hits[:limit]


class SimilarVectors(RankedVectors):
    def representative_vector(self, file_id):
        return [0.1, 0.2]


class ReleasePackagingTests(unittest.TestCase):
    def test_guided_setup_generates_private_minimal_config(self) -> None:
        repository = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory(prefix="nas-ai-release-setup-") as directory:
            root = Path(directory) / "repo"
            scripts = root / "scripts"
            library = Path(directory) / "media library"
            scripts.mkdir(parents=True)
            library.mkdir()
            shutil.copy2(repository / "scripts" / "nas-ai", scripts / "nas-ai")
            result = subprocess.run(
                [
                    "bash", str(scripts / "nas-ai"), "setup", "--non-interactive",
                    "--profile", "cpu", "--preset", "lite", "--library", str(library),
                    "--port", "18766",
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            config = (root / ".env").read_text(encoding="utf-8")
            self.assertIn('NAS_LIBRARY_PATH="', config)
            self.assertIn('NAS_AI_LIBRARY_LABEL="media library"', config)
            self.assertIn("NAS_AI_INDEX_WORKERS=1", config)
            self.assertIn(f"NAS_UID={os.getuid()}", config)
            self.assertIn(f"NAS_GID={os.getgid()}", config)
            self.assertNotIn("replace-with-a-long-random-token", config)
            token = next(line.partition("=")[2] for line in config.splitlines() if line.startswith("NAS_AI_API_TOKEN="))
            self.assertGreaterEqual(len(token), 64)
            self.assertNotIn(token, result.stdout)
            self.assertEqual((root / ".nas-ai-profile").read_text(encoding="utf-8").strip(), "cpu")
            self.assertEqual((root / ".env").stat().st_mode & 0o777, 0o600)

    def test_setup_rejects_overlapping_storage_roots(self) -> None:
        repository = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory(prefix="nas-ai-release-overlap-") as directory:
            root = Path(directory) / "repo"
            scripts = root / "scripts"
            library = Path(directory) / "media"
            scripts.mkdir(parents=True)
            library.mkdir()
            shutil.copy2(repository / "scripts" / "nas-ai", scripts / "nas-ai")
            result = subprocess.run(
                [
                    "bash", str(scripts / "nas-ai"), "setup", "--non-interactive",
                    "--profile", "cpu", "--library", str(library),
                    "--uploads", str(library / "uploads"),
                    "--recycle", str(Path(directory) / "recycle"),
                ],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("不能互相包含", result.stderr)

    def test_public_compose_runs_app_as_the_setup_user(self) -> None:
        repository = Path(__file__).resolve().parent.parent
        compose = (repository / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn('user: "${NAS_UID:-1000}:${NAS_GID:-1000}"', compose)

    def test_start_reads_local_build_flag_from_dotenv(self) -> None:
        repository = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory(prefix="nas-ai-release-start-") as directory:
            root = Path(directory) / "repo"
            scripts = root / "scripts"
            fake_bin = Path(directory) / "bin"
            library = Path(directory) / "library"
            scripts.mkdir(parents=True)
            fake_bin.mkdir()
            library.mkdir()
            shutil.copy2(repository / "scripts" / "nas-ai", scripts / "nas-ai")
            (root / ".nas-ai-profile").write_text("cpu\n", encoding="utf-8")
            docker_log = Path(directory) / "docker.log"
            (root / ".env").write_text(
                "\n".join([
                    "NAS_AI_BUILD_LOCAL=true",
                    "NAS_AI_PORT=18767",
                    f'NAS_LIBRARY_PATH="{library}"',
                    f'NAS_UPLOAD_PATH="{library}"',
                    f'NAS_RECYCLE_PATH="{library}"',
                    "NAS_AI_API_TOKEN=" + "a" * 64,
                    "",
                ]),
                encoding="utf-8",
            )
            docker = fake_bin / "docker"
            docker.write_text(
                "#!/usr/bin/env bash\n"
                f"printf '%s\\n' \"$*\" >> {docker_log}\n"
                "case \"$*\" in *\"config --services\"*) printf 'app\\nmodel-init\\n' ;; esac\n"
                "exit 0\n",
                encoding="utf-8",
            )
            docker.chmod(0o755)
            curl = fake_bin / "curl"
            curl.write_text(
                "#!/usr/bin/env bash\n"
                "printf '{\"ok\":true,\"version\":\"1.4.1\"}\\n'\n",
                encoding="utf-8",
            )
            curl.chmod(0o755)
            df = fake_bin / "df"
            df.write_text(
                "#!/usr/bin/env bash\n"
                "printf 'Filesystem 1024-blocks Used Available Capacity Mounted on\\n'\n"
                "printf 'fake 50000000 1000000 49000000 2%% /\\n'\n",
                encoding="utf-8",
            )
            df.chmod(0o755)
            result = subprocess.run(
                ["bash", str(scripts / "nas-ai"), "start"],
                cwd=root,
                env={**os.environ, "PATH": f"{fake_bin}:{os.environ['PATH']}"},
                capture_output=True,
                text=True,
                errors="replace",
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            calls = docker_log.read_text(encoding="utf-8")
            self.assertNotIn("pull app", calls)
            self.assertIn("up -d --build", calls)
            self.assertIn("已要求本地构建", result.stderr)
            self.assertIn("模型初始化开始后会在这里显示下载进度", result.stdout)

    def test_restore_and_uninstall_are_recoverable_by_default(self) -> None:
        repository = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory(prefix="nas-ai-release-lifecycle-") as directory:
            root = Path(directory) / "repo"
            scripts = root / "scripts"
            data = root / "data"
            backups = data / "backups"
            fake_bin = Path(directory) / "bin"
            scripts.mkdir(parents=True)
            backups.mkdir(parents=True)
            fake_bin.mkdir()
            shutil.copy2(repository / "scripts" / "nas-ai", scripts / "nas-ai")
            shutil.copy2(repository / "scripts/restore-input.py", scripts / "restore-input.py")
            (root / ".nas-ai-profile").write_text("cpu\n", encoding="utf-8")
            (root / ".env").write_text(
                "NAS_AI_PORT=18767\nNAS_AI_API_TOKEN=" + "a" * 64 + "\n",
                encoding="utf-8",
            )

            backup_name = "nas-ai-space-20260827-120000.db"
            for path, value in ((data / "nas-ai-space.db", "current"), (backups / backup_name, "selected")):
                with sqlite3.connect(path) as conn:
                    conn.execute("CREATE TABLE fixture(value TEXT)")
                    conn.execute("INSERT INTO fixture VALUES (?)", (value,))
            docker_log = Path(directory) / "docker.log"
            docker = fake_bin / "docker"
            docker.write_text(
                f"#!{sys.executable}\n"
                "import os, sys\nfrom pathlib import Path\n"
                f"with open({str(docker_log)!r}, 'a') as log: print(' '.join(sys.argv[1:]), file=log)\n"
                "if '--entrypoint' in sys.argv and 'python' in sys.argv:\n"
                "    args=sys.argv[sys.argv.index('python')+2:]\n"
                f"    args=[v.replace('/app/data', {str(data)!r}) for v in args]\n"
                f"    sys.path.insert(0, {str(repository)!r})\n"
                "    if args[0]=='-c': source=args[1]; sys.argv=['-c',*args[2:]]\n"
                f"    else: source=sys.stdin.read().replace('/app/data', {str(data)!r}); sys.argv=args\n"
                "    exec(source, {'__name__':'__main__'})\n",
                encoding="utf-8",
            )
            docker.chmod(0o755)
            curl = fake_bin / "curl"
            curl.write_text("#!/usr/bin/env bash\nprintf '{}\\n'\n", encoding="utf-8")
            curl.chmod(0o755)
            environment = {**os.environ, "PATH": f"{fake_bin}:{os.environ['PATH']}"}

            subprocess.run(
                ["bash", str(scripts / "nas-ai"), "restore", backup_name, "--yes"],
                cwd=root,
                env=environment,
                check=True,
                capture_output=True,
                text=True,
            )
            with sqlite3.connect(data / "nas-ai-space.db") as conn:
                self.assertEqual(conn.execute("SELECT value FROM fixture").fetchone()[0], "selected")
            self.assertFalse(list(backups.glob(".restore-input-*")))
            subprocess.run(
                ["bash", str(scripts / "nas-ai"), "uninstall"],
                cwd=root,
                env=environment,
                check=True,
                capture_output=True,
                text=True,
            )
            calls = docker_log.read_text(encoding="utf-8")
            self.assertIn("stop app", calls)
            self.assertIn("up -d --no-deps app", calls)
            self.assertIn("down --remove-orphans", calls)
            self.assertNotIn("down -v", calls)

    def test_mobile_quick_prompts_wrap_without_horizontal_scrolling(self) -> None:
        repository = Path(__file__).resolve().parent.parent
        styles = (repository / "app" / "static" / "styles.css").read_text(encoding="utf-8")
        self.assertIn(
            ".quick-prompts { flex-wrap: wrap; overflow-x: visible; padding-bottom: 2px; }",
            styles,
        )
        self.assertNotIn(
            ".quick-prompts { flex-wrap: nowrap; overflow-x: auto;",
            styles,
        )

    def test_public_release_metadata_is_consistent(self) -> None:
        repository = Path(__file__).resolve().parent.parent
        result = subprocess.run(
            ["bash", str(repository / "scripts" / "release-check.sh")],
            cwd=repository,
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertIn("Public release checks passed", result.stdout)
        manager = (repository / "scripts" / "nas-ai").read_text(encoding="utf-8")
        self.assertIn("Docker 存储可用空间", manager)
        self.assertIn("https://registry.ollama.ai/v2/library/qwen3-vl/manifests/2b", manager)
        self.assertIn('manifest inspect "$image"', manager)


class SemanticAI:
    def __init__(self, local_settings):
        self.settings = replace(local_settings, embedding_base_url="http://local", embedding_model="test")

    def embeddings(self, values, interactive=False):
        return [[0.1, 0.2] for _ in values]

    @staticmethod
    def embedding_query(query):
        return f"Instruct: test\nQuery: {query}"


class ArtifactAI:
    @staticmethod
    def generate_artifact(instruction, artifact_type, title, sources):
        return f"# {title}\n\n{instruction}\n\n资料结论：{sources[0]['evidence']} [1]"


def _make_test_font(path: Path) -> None:
    # 用 fontTools 现场生成一个最小可用 TTF，避免测试依赖系统字体
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    builder = FontBuilder(1000)
    builder.setupGlyphOrder([".notdef", "A"])
    builder.setupCharacterMap({ord("A"): "A"})
    pen = TTGlyphPen(None)
    pen.moveTo((50, 0))
    pen.lineTo((250, 700))
    pen.lineTo((450, 0))
    pen.closePath()
    builder.setupGlyf({".notdef": TTGlyphPen(None).glyph(), "A": pen.glyph()})
    builder.setupHorizontalMetrics({".notdef": (500, 0), "A": (500, 0)})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": "TestFont", "styleName": "Regular", "fullName": "TestFont Regular"})
    builder.setupOS2()
    builder.setupPost()
    builder.save(path)


class CoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="nas-ai-core-")
        root = Path(self.temp.name)
        self.library_path = root / "library"
        self.library_path.mkdir()
        self.database = Database(root / "index.db")
        self.database.initialize()
        self.library = self.database.create_library("测试资料", str(self.library_path))
        self.local_settings = replace(
            settings,
            data_dir=root / "data",
            cache_dir=root / "cache",
            database_path=root / "index.db",
            scan_root=self.library_path,
            scan_roots=(self.library_path,),
            local_ai_base_url="",
            embedding_model="",
            vision_model="",
            chat_model="",
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_document_preview_bounds_reads_and_keeps_office_values(self) -> None:
        from docx import Document
        from xlsxwriter import Workbook
        from app.services.document_preview import MAX_TEXT_BYTES, document_preview

        word = self.library_path / "preview.docx"
        doc = Document()
        doc.add_paragraph("第一段")
        doc.add_paragraph("第二段")
        doc.save(word)
        self.assertEqual(document_preview(word)["sections"][0]["text"], "第一段\n第二段")

        workbook = self.library_path / "preview.xlsx"
        with Workbook(workbook) as file:
            sheet = file.add_worksheet("交付清单")
            sheet.write_row(0, 0, ["原始文件", "", 42])
            sheet.write_formula(1, 2, "=40+2", None, 42)
            sheet.write_string(60, 20, "预览宽度以外")
            hidden = file.add_worksheet("隐藏")
            hidden.write(0, 0, "不可见的工作表")
            hidden.hide()
        preview = document_preview(workbook)
        self.assertTrue(preview["truncated"])
        self.assertEqual(preview["sections"], [{
            "label": "交付清单",
            "rows": [{"number": "1", "cells": ["原始文件", "", "42"]}, {"number": "2", "cells": ["", "", "42"]}],
        }])

        text = self.library_path / "notes.html"
        text.write_bytes(b"<script>test</script>" + b"x" * MAX_TEXT_BYTES)
        preview = document_preview(text)
        self.assertTrue(preview["truncated"])
        self.assertEqual(len(preview["sections"][0]["text"]), MAX_TEXT_BYTES)
        self.assertTrue(preview["sections"][0]["text"].startswith("<script>"))

        invalid = self.library_path / "broken.pptx"
        invalid.write_bytes(b"not an Office document")
        self.assertEqual(document_preview(invalid), {"state": "unavailable"})

    def test_project_nas_rebind_keeps_review_after_parent_scan(self) -> None:
        workspace = WorkspaceService(self.database)
        project_id = workspace.create_project("目录联动", "", "#7c8cff", None)["id"]
        root = self.library_path.resolve()
        self.database.execute("UPDATE libraries SET path=? WHERE id=?", (str(root), self.library["id"]))
        source = root / "旧目录"
        target = root / "新目录"
        source.mkdir()
        document = source / "备忘.txt"
        document.write_text("保留已有审阅", encoding="utf-8")
        workspace.update_nas_settings(project_id, source, False, False)
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        workspace.import_nas_files(project_id, workspace.nas_settings(project_id), lambda: False)
        asset = workspace.list_assets(project_id)["items"][0]
        version_id = asset["cover_version_id"]
        self.database.execute(
            """INSERT INTO review_comments(asset_id,version_id,body,created_at,updated_at)
               VALUES(?,?,?,'2026-11-21','2026-11-21')""", (asset["id"], version_id, "保留旧批注"),
        )
        source.rename(target)
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        self.assertEqual(workspace.update_nas_settings(project_id, target, False, True), 1)
        self.assertEqual(workspace.version(version_id)["file_id"], asset["file_id"])
        self.assertEqual(self.database.get_file(asset["file_id"])["path"], str(target / document.name))
        self.assertEqual(self.database.fetchone("SELECT body FROM review_comments WHERE version_id=?", (version_id,))["body"], "保留旧批注")
        self.assertTrue(self.database.ai_excluded(asset["file_id"]))

    def test_incremental_scan_and_search_chinese(self) -> None:
        document = self.library_path / "装修记录.txt"
        document.write_text("厨房装修总费用一万二千元，包含橱柜和灯具。", encoding="utf-8")
        first = scan_library(self.database, self.library, lambda *_: None, lambda: False)
        self.assertEqual(first["changed"], 1)

        file_id = self.database.pending_file_ids()[0]
        file = self.database.get_file(file_id)
        result, chunks = index_file(file, self.local_settings, LocalAIClient(self.local_settings))
        self.database.finish_file_index(file_id, result, chunks)

        search = SearchService(self.database, LocalAIClient(self.local_settings), NullVectors())
        response = search.search("厨房装修")
        self.assertEqual(response["results"][0]["name"], "装修记录.txt")

        second = scan_library(self.database, self.library, lambda *_: None, lambda: False)
        self.assertEqual(second["changed"], 0)
        self.assertEqual(second["unchanged"], 1)

    def test_deleted_file_is_removed_from_index(self) -> None:
        document = self.library_path / "remove-me.txt"
        document.write_text("temporary", encoding="utf-8")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        document.unlink()
        result = scan_library(self.database, self.library, lambda *_: None, lambda: False)
        self.assertEqual(result["removed"], 1)
        self.assertEqual(self.database.dashboard()["files"]["total"], 0)

    def test_empty_dashboard_counts_are_zero(self) -> None:
        files = self.database.dashboard()["files"]
        self.assertEqual(
            {key: files[key] for key in ("total", "bytes", "ready", "pending", "errors")},
            {"total": 0, "bytes": 0, "ready": 0, "pending": 0, "errors": 0},
        )
        self.assertEqual(self.database.probe(), "ok")

    def test_image_metadata_and_thumbnail(self) -> None:
        image_path = self.library_path / "green.png"
        Image.new("RGB", (1200, 800), "#45d6a7").save(image_path)
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        file = self.database.get_file(self.database.pending_file_ids()[0])
        result, _ = index_file(file, self.local_settings, LocalAIClient(self.local_settings))
        self.assertEqual((result["width"], result["height"]), (1200, 800))
        thumbnail = Path(self.temp.name) / "thumb.jpg"
        create_thumbnail(image_path, thumbnail, "image", 320)
        with Image.open(thumbnail) as output:
            self.assertEqual(output.size, (320, 213))

    def test_image_capture_time_is_extracted(self) -> None:
        image_path = self.library_path / "capture.jpg"
        exif = Image.Exif()
        exif[36867] = "2024:06:18 09:30:45"
        Image.new("RGB", (320, 240), "#5577cc").save(image_path, exif=exif)
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        file = self.database.get_file(self.database.pending_file_ids()[0])
        result, _ = index_file(file, self.local_settings, LocalAIClient(self.local_settings))
        self.assertEqual(result["captured_at"], "2024-06-18T09:30:45")

    def test_raw_image_uses_libraw_decoder(self) -> None:
        raw_path = self.library_path / "photo.dng"
        raw_path.write_bytes(b"fake-raw")
        destination = Path(self.temp.name) / "converted.jpg"

        class FakeRaw:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return None

            @staticmethod
            def postprocess(**_):
                return np.zeros((240, 320, 3), dtype=np.uint8)

        with patch("app.services.extractors.rawpy.imread", return_value=FakeRaw()):
            decoder = _convert_image(raw_path, destination, 160)
        self.assertEqual(decoder, "libraw")
        with Image.open(destination) as output:
            self.assertEqual(output.size, (160, 120))

    def test_design_files_are_scanned_as_images(self) -> None:
        for name in ("poster.psd", "big.psb", "vector.ai", "logo.eps", "brand.ttf", "type.otf", "pack.ttc"):
            (self.library_path / name).write_bytes(b"fake")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        rows = self.database.fetchall("SELECT name, kind FROM files")
        self.assertEqual(len(rows), 7)
        self.assertTrue(all(row["kind"] == "image" for row in rows))

    def test_psd_preview_uses_psd_tools(self) -> None:
        psd_path = self.library_path / "poster.psd"
        psd_path.write_bytes(b"fake-psd")
        thumbnail = Path(self.temp.name) / "psd.jpg"

        class FakePsd:
            @staticmethod
            def composite():
                return Image.new("RGB", (800, 400), "#336699")

        with patch("psd_tools.PSDImage.open", return_value=FakePsd()):
            create_thumbnail(psd_path, thumbnail, "image", 320)
        with Image.open(thumbnail) as output:
            self.assertEqual(output.size, (320, 160))

    def test_psd_oversize_is_skipped(self) -> None:
        psd_path = self.library_path / "huge.psd"
        psd_path.write_bytes(b"fake-psd")
        with patch("app.services.extractors.settings", replace(settings, max_psd_bytes=1)):
            with self.assertRaises(ValueError):
                create_thumbnail(psd_path, Path(self.temp.name) / "huge.jpg", "image", 320)

    def test_psd_index_falls_back_to_psd_tools(self) -> None:
        psd_path = self.library_path / "art.psd"
        psd_path.write_bytes(b"fake-psd")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        file = self.database.get_file(self.database.pending_file_ids()[0])
        self.local_settings.cache_dir.mkdir(parents=True, exist_ok=True)

        class FakePsd:
            @staticmethod
            def composite():
                return Image.new("RGB", (1024, 512), "#7a3bd0")

        with patch("psd_tools.PSDImage.open", return_value=FakePsd()):
            result, _ = index_file(file, self.local_settings, LocalAIClient(self.local_settings))
        self.assertEqual((result["width"], result["height"]), (1024, 512))
        self.assertEqual(result["metadata"]["decoder"], "psd-tools")

    def test_ai_preview_uses_poppler_pdf_path(self) -> None:
        ai_path = self.library_path / "vector.ai"
        ai_path.write_bytes(b"%PDF-1.5 fake")
        thumbnail = Path(self.temp.name) / "ai.jpg"

        def fake_render(path, page, destination):
            Image.new("RGB", (640, 480), "#cccccc").save(destination)
            return True

        with patch("app.services.extractors._render_pdf_page", side_effect=fake_render):
            create_thumbnail(ai_path, thumbnail, "image", 320)
        with Image.open(thumbnail) as output:
            self.assertEqual(output.size, (640, 480))

    def test_ai_without_pdf_page_is_rejected(self) -> None:
        ai_path = self.library_path / "legacy.ai"
        ai_path.write_bytes(b"fake-ai")
        with patch("app.services.extractors._render_pdf_page", return_value=False):
            with self.assertRaises(ValueError):
                create_thumbnail(ai_path, Path(self.temp.name) / "legacy.jpg", "image", 320)

    def test_eps_without_ghostscript_is_marked_unsupported(self) -> None:
        eps_path = self.library_path / "logo.eps"
        eps_path.write_bytes(b"%!PS-Adobe-3.0 EPSF-3.0")
        with patch("app.services.extractors.shutil.which", return_value=None):
            with self.assertRaisesRegex(ValueError, "Ghostscript"):
                create_thumbnail(eps_path, Path(self.temp.name) / "eps.jpg", "image", 320)

    def test_font_preview_renders_sample_sheet(self) -> None:
        font_path = self.library_path / "brand.ttf"
        _make_test_font(font_path)
        thumbnail = Path(self.temp.name) / "font.jpg"
        create_thumbnail(font_path, thumbnail, "image", 320)
        with Image.open(thumbnail) as output:
            self.assertEqual(output.size, (320, 240))

    def test_broken_font_degrades_with_error(self) -> None:
        font_path = self.library_path / "broken.ttf"
        font_path.write_bytes(b"not-a-font")
        with self.assertRaises(ValueError):
            create_thumbnail(font_path, Path(self.temp.name) / "broken.jpg", "image", 320)

    def test_video_frame_extraction_falls_back_to_first_frame(self) -> None:
        video_path = self.library_path / "truncated.mkv"
        video_path.write_bytes(b"fake-video")
        frame_dir = Path(self.temp.name) / "frames"
        frame_dir.mkdir()

        def fake_run(command, **_):
            timestamp = float(command[command.index("-ss") + 1])
            if timestamp == 0:
                Path(command[-1]).write_bytes(b"frame")
                return subprocess.CompletedProcess(command, 0)
            return subprocess.CompletedProcess(command, 1)

        with (
            patch("app.services.extractors.shutil.which", return_value="/usr/bin/ffmpeg"),
            patch("app.services.extractors.ffmpeg_input_args", return_value=[]),
            patch("app.services.extractors.subprocess.run", side_effect=fake_run),
        ):
            frames = _extract_video_frames(video_path, frame_dir, 10_000)
        self.assertEqual([timestamp for timestamp, _ in frames], [0.0])

    def test_empty_transcript_is_not_counted_as_ready(self) -> None:
        video_path = self.library_path / "silent.mp4"
        video_path.write_bytes(b"fake-video")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        file = self.database.get_file(self.database.pending_file_ids()[0])
        speech_settings = replace(
            self.local_settings,
            transcription_base_url="http://speech",
            transcription_model="test",
        )
        speech_settings.cache_dir.mkdir(parents=True, exist_ok=True)

        class EmptySpeechAI:
            @staticmethod
            def transcribe(_: Path) -> dict:
                return {"text": "", "segments": []}

        with (
            patch(
                "app.services.extractors._probe_media",
                return_value={"duration": 5.0, "metadata": {"audio_codec": "aac"}},
            ),
            patch("app.services.extractors._extract_audio"),
        ):
            result, _ = index_file(file, speech_settings, EmptySpeechAI())
        self.assertEqual(result["stages"]["transcription"]["status"], "not_applicable")
        self.assertTrue(result["metadata"]["transcription_empty"])

    def test_duplicate_analysis_verifies_entire_file(self) -> None:
        prefix = b"a" * (1024 * 1024)
        suffix = b"z" * (1024 * 1024)
        original = prefix + b"b" * (1024 * 1024) + suffix
        different_middle = prefix + b"c" * (1024 * 1024) + suffix
        (self.library_path / "one.bin").write_bytes(original)
        (self.library_path / "two.bin").write_bytes(original)
        (self.library_path / "three.bin").write_bytes(different_middle)
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        result = analyze_duplicates(self.database, self.local_settings, lambda *_: None, lambda: False)
        groups = self.database.duplicate_groups()
        self.assertEqual(result["groups"], 1)
        self.assertEqual(groups["groups"][0]["member_count"], 2)
        self.assertEqual({item["name"] for item in groups["groups"][0]["items"]}, {"one.bin", "two.bin"})

    def test_similar_photo_analysis_and_complete_banding(self) -> None:
        first = self.library_path / "first.jpg"
        second = self.library_path / "second.jpg"
        third = self.library_path / "third.jpg"
        Image.new("RGB", (320, 240), "#4968ba").save(first)
        shutil.copyfile(first, second)
        Image.new("RGB", (320, 240), "#e45b42").save(third)
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        result = analyze_similar(self.database, self.local_settings, lambda *_: None, lambda: False)
        self.assertEqual(result["groups"], 1)
        group = self.database.similarity_groups()["groups"][0]
        self.assertEqual({item["name"] for item in group["items"]}, {"first.jpg", "second.jpg"})

        changed_bands = sum(1 << offset for offset in range(0, 56, 7))
        components = _similar_components([
            {"id": 1, "perceptual_hash": "0000000000000000"},
            {"id": 2, "perceptual_hash": f"{changed_bands:016x}"},
        ], 8)
        self.assertEqual(len(components), 1)

    def test_place_and_event_album_analysis(self) -> None:
        files = []
        for index in range(7):
            path = self.library_path / f"album-{index}.jpg"
            Image.new("RGB", (320 + index, 240), "#4968ba").save(path)
            files.append(path)
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        rows = self.database.fetchall("SELECT id, name FROM files ORDER BY name")
        values = [
            ("2024-05-01T11:00:00+08:00", 31.2304, 121.4737),
            ("2024-05-01T04:00:00+00:00", 31.2310, 121.4740),
            ("2024-05-01T13:00:00+08:00", 31.2320, 121.4750),
            ("2024-06-15T09:00:00", 39.9042, 116.4074),
            ("2024-06-15T10:00:00", 39.9050, 116.4080),
            ("2024-06-15T11:00:00", 39.9060, 116.4090),
            ("2024-07-01T09:00:00", 0.0, 0.0),
        ]
        for row, value in zip(rows, values):
            self.database.execute(
                "UPDATE files SET captured_at = ?, latitude = ?, longitude = ?, width = 320, height = 240 WHERE id = ?",
                (*value, row["id"]),
            )
        place_result = analyze_places(self.database, lambda *_: None, lambda: False)
        event_result = analyze_events(self.database, lambda *_: None, lambda: False)
        self.assertEqual(place_result["places"], 2)
        self.assertEqual(event_result["events"], 2)
        self.assertEqual(self.database.fetchone("SELECT COUNT(*) AS count FROM place_files")["count"], 6)
        self.assertEqual(self.database.fetchone("SELECT COUNT(*) AS count FROM event_files")["count"], 6)
        place_names = {row["name"] for row in self.database.fetchall("SELECT name FROM places")}
        self.assertEqual(place_names, {"上海市", "北京市"})
        events = self.database.fetchall("SELECT start_at, end_at FROM events")
        self.assertTrue(all(event["start_at"] <= event["end_at"] for event in events))

    def test_natural_date_filters(self) -> None:
        now = datetime(2026, 8, 12, 12, tzinfo=timezone.utc)
        self.assertEqual(
            _natural_date_filter("去年在北京的照片", now),
            ("2025-01-01", "2025-12-31", "在北京的照片"),
        )
        self.assertEqual(
            _natural_date_filter("2024年5月 生日聚会", now),
            ("2024-05-01", "2024-05-31", "生日聚会"),
        )
        self.assertEqual(
            _natural_date_filter("最近7天的合同", now),
            ("2026-08-06", "2026-08-12", "合同"),
        )

    def test_manual_transcript_replaces_automatic_text(self) -> None:
        self.local_settings.cache_dir.mkdir(parents=True, exist_ok=True)
        media = self.library_path / "interview.mp3"
        media.write_bytes(b"audio fixture")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        file_id = self.database.pending_file_ids()[0]
        self.database.set_manual_transcript(file_id, "这是人工修正后的采访转写。")
        file = self.database.get_file(file_id)
        result, chunks = index_file(file, self.local_settings, LocalAIClient(self.local_settings))
        self.assertEqual(result["text"], "这是人工修正后的采访转写。")
        self.assertEqual(result["metadata"]["transcription_source"], "manual")
        self.assertEqual(chunks[0]["source_label"], "人工转写")

    def test_video_visual_chunks_keep_seekable_timestamps(self) -> None:
        video = self.library_path / "timeline.mp4"
        video.write_bytes(b"video fixture")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        file = self.database.get_file(self.database.pending_file_ids()[0])
        local_settings = replace(
            self.local_settings,
            vision_base_url="http://vision",
            vision_model="test",
            video_frame_count=6,
        )
        local_settings.cache_dir.mkdir(parents=True, exist_ok=True)

        class VisualAI:
            @staticmethod
            def caption_image(path):
                return f"画面 {path.stem}"

            @staticmethod
            def embeddings(values):
                return [[0.1, 0.2] for _ in values]

        with (
            patch("app.services.extractors._probe_media", return_value={
                "duration": 900.0,
                "metadata": {"video_codec": "h264", "audio_codec": ""},
            }),
            patch("app.services.extractors._extract_video_frames", return_value=[
                (120.0, Path("frame-one.jpg")),
                (480.0, Path("frame-two.jpg")),
            ]) as extract_frames,
        ):
            result, chunks = index_file(file, local_settings, VisualAI())
        extract_frames.assert_called_once_with(Path(file["path"]), unittest.mock.ANY, 900.0, 5)
        self.assertEqual(result["metadata"]["visual_frame_count"], 2)
        self.assertEqual([chunk["start_time"] for chunk in chunks], [120.0, 480.0])
        self.assertEqual(chunks[0]["source_label"], "120.0 秒画面")

    def test_caption_upgrade_failure_preserves_existing_index(self) -> None:
        image = self.library_path / "safe-upgrade.jpg"
        Image.new("RGB", (64, 64), "#336699").save(image)
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        file_id = self.database.pending_file_ids()[0]
        old_result = {
            "caption": "旧版但可用的描述",
            "text": "",
            "quick_hash": "old",
            "metadata": {"caption_version": 3},
            "stages": {
                "metadata": {"status": "ready", "error": ""},
                "vision": {"status": "ready", "error": ""},
                "transcription": {"status": "not_applicable", "error": ""},
                "embedding": {"status": "ready", "error": ""},
            },
        }
        self.database.finish_file_index(
            file_id,
            old_result,
            [{"content": "旧版但可用的描述", "source_label": "画面描述", "embedding": [0.1, 0.2]}],
        )

        class FailingAI:
            @staticmethod
            def caption_image(_path):
                raise RuntimeError("503 Service Unavailable")

        class MemoryVectors:
            @staticmethod
            def file_points(_file_id):
                return [{"id": file_id * 1_000_000, "vector": [0.1, 0.2], "payload": {"file_id": file_id}}]

        manager = TaskManager(self.database, self.local_settings, FailingAI(), MemoryVectors())
        task_id = self.database.create_task("upgrade_captions", {"limit": 1})
        with patch("app.services.tasks.time.sleep", return_value=None):
            message = asyncio.run(manager._upgrade_captions(task_id, [file_id]))
        current = self.database.get_file(file_id)
        chunk = self.database.fetchone("SELECT content FROM content_chunks WHERE file_id = ?", (file_id,))
        self.assertEqual(current["ai_caption"], "旧版但可用的描述")
        self.assertEqual(json.loads(current["metadata_json"])["caption_version"], 3)
        self.assertEqual(chunk["content"], "旧版但可用的描述")
        self.assertIn("保留旧版", message)
        self.assertEqual(self.database.caption_upgrade_failure_summary()["retryable"], 1)

    def test_caption_upgrade_prepares_bounded_image(self) -> None:
        image = self.library_path / "Screenshot-large.jpg"
        Image.new("RGB", (2400, 1600), "#446688").save(image, quality=95)
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        file = self.database.get_file(self.database.pending_file_ids()[0])
        local_settings = replace(
            self.local_settings,
            cache_dir=Path(self.temp.name) / "caption-cache",
            vision_prepare_max_edge=1024,
        )
        local_settings.cache_dir.mkdir(parents=True)
        with prepare_caption_upgrade_image(file, local_settings) as prepared:
            self.assertNotEqual(prepared, image)
            self.assertTrue(prepared.name.startswith("Screenshot-large"))
            with Image.open(prepared) as output:
                self.assertEqual(output.size, (1024, 683))
            prepared_path = prepared
        self.assertFalse(prepared_path.exists())

    def test_caption_upgrade_pipeline_uses_bounded_workers(self) -> None:
        file_ids = []
        for index in range(4):
            image = self.library_path / f"pipeline-{index}.jpg"
            Image.new("RGB", (64, 64), f"#{index + 2}46688").save(image)
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        for file_id in self.database.pending_file_ids():
            self.database.finish_file_index(
                file_id,
                {
                    "caption": "旧版描述",
                    "text": "",
                    "quick_hash": "old",
                    "metadata": {"caption_version": 3},
                    "stages": {
                        "metadata": {"status": "ready", "error": ""},
                        "vision": {"status": "ready", "error": ""},
                        "transcription": {"status": "not_applicable", "error": ""},
                        "embedding": {"status": "ready", "error": ""},
                    },
                },
                [{"content": "旧版描述", "source_label": "画面描述", "embedding": [0.1, 0.2]}],
            )
            file_ids.append(file_id)

        class ParallelAI:
            active = 0
            maximum = 0
            lock = threading.Lock()

            @classmethod
            def caption_image(cls, path):
                with cls.lock:
                    cls.active += 1
                    cls.maximum = max(cls.maximum, cls.active)
                time.sleep(0.04)
                with cls.lock:
                    cls.active -= 1
                return f"新版描述 {path.stem}"

            @staticmethod
            def embeddings(values):
                time.sleep(0.02)
                return [[0.1, 0.2] for _ in values]

        class UpgradeVectors:
            @staticmethod
            def file_points(file_id):
                return [{"id": file_id * 1_000_000, "vector": [0.1, 0.2], "payload": {"file_id": file_id}}]

            @staticmethod
            def stage_file(file, _chunks):
                return [int(file["id"]) * 1_000_000]

            @staticmethod
            def delete_points(_point_ids):
                return None

            @staticmethod
            def restore_points(_points):
                return None

        local_settings = replace(self.local_settings, caption_upgrade_workers=2)
        manager = TaskManager(self.database, local_settings, ParallelAI(), UpgradeVectors())
        task_id = self.database.create_task("upgrade_captions", {"limit": 4})
        message = asyncio.run(manager._upgrade_captions(task_id, file_ids))
        self.assertEqual(ParallelAI.maximum, 2)
        self.assertEqual(self.database.caption_upgrade_count(), 0)
        self.assertIn("吞吐", message)
        runtime = self.database.get_setting("caption_upgrade_runtime", {})
        self.assertEqual(runtime["workers"], 2)

    def test_project_tag_catalog_upgrade_reuse_and_literal_search(self) -> None:
        workspaces = WorkspaceService(self.database)
        project = workspaces.create_project("摄影组", "", "#447755", None)["id"]
        second = workspaces.create_project("设计组", "", "#447755", None)["id"]
        source = self.library_path / "brief.txt"
        source.write_text("测试", encoding="utf-8")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        file = self.database.fetchone("SELECT * FROM files WHERE path=?", (str(source.resolve()),))
        # Start with assignments that predate the project dictionary.
        with self.database.transaction() as connection:
            connection.execute("DROP TRIGGER remember_project_asset_tag")
            connection.execute("DROP TABLE project_tags")
            connection.execute("DELETE FROM app_settings WHERE key='project_tag_catalog_v1'")
        a, = workspaces.import_asset(project, file, None, "早期素材", tags=["Straße", "50%_gray", "B", "A"])
        b, = workspaces.import_asset(second, file, None, "独立素材", tags=["另一组私有标签"])
        self.database.initialize()
        def options(query="", after="", limit=100):
            return workspaces.asset_tag_options(project, a, query, after, limit)
        first = options(limit=2)
        rest = options(after=first["next_cursor"], limit=2)
        self.assertEqual([r["name"] for r in first["items"] + rest["items"]], ["50%_gray", "A", "B", "Straße"])
        self.assertIsNone(rest["next_cursor"])
        self.assertIsNone(options(" STRASSE ")["new_name"])
        self.assertEqual([r["name"] for r in options("%_")["items"]], ["50%_gray"])
        self.assertEqual(options("%X")["items"], [])
        self.assertEqual(options("  New   Label  ")["new_name"], "New Label")
        self.assertIsNone(options("A，B")["new_name"])
        workspaces.batch_update_assets(project, [a], None, [], remove_tags=["STRASSE"])
        self.database.initialize()
        result = options("strasse")
        self.assertEqual(result["items"], [{"tag_key": "strasse", "name": "Straße"}])
        self.assertNotIn("strasse", [r["tag_key"] for r in result["assigned"]])
        workspaces.batch_update_assets(project, [a], None, ["Straße"])
        self.assertIn("strasse", [r["tag_key"] for r in options()["assigned"]])
        self.assertEqual([r["name"] for r in workspaces.asset_tag_options(second, b, "", "", 10)["items"]], ["另一组私有标签"])

    def test_project_palette_tracks_revision_and_preserves_imported_swatches(self) -> None:
        from PIL import Image
        from app.services import project_colors
        from app.services.project_file_filters import ProjectFileFilters

        workspaces = WorkspaceService(self.database)
        project = workspaces.create_project("色板测试", "", "#445566", None)["id"]
        source = self.library_path / "cover.bmp"
        Image.new("RGB", (100, 10), "red").save(source)
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        file = self.database.fetchone("SELECT * FROM files WHERE path = ?", (str(source.resolve()),))
        asset, = workspaces.import_asset(project, file, None, "封面", colors=["#010203"])
        self.database.execute("INSERT INTO project_color_tracking VALUES (?)", (project,))
        def matches(name):
            return workspaces.list_assets(project, file_filters=ProjectFileFilters(color_family=name))["total"]
        def measure():
            return project_colors.prepare(self.database, self.local_settings, {"project_id": project},
                                          lambda *_: None, lambda: False)
        self.assertIsNone(project_colors.scheduled_project(self.database, None, "video"))
        self.assertEqual(project_colors.scheduled_project(self.database, self.library["id"], "image"), {"project_id": project})
        measure()
        self.assertEqual(matches("red"), 1)
        self.assertEqual(workspaces.asset_detail(asset)["colors"], ["#010203"])
        self.assertEqual(workspaces.asset_detail(asset)["cover_colors"], ["#ff0000"])
        self.assertIsNone(project_colors.scheduled_project(self.database, None, ""))
        # Same path and same byte size, new revision as detected by the NAS scanner.
        Image.new("RGB", (100, 10), "blue").save(source)
        os.utime(source, ns=(file["mtime_ns"] + 2_000_000_000,) * 2)
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        self.assertEqual(matches("red"), 0)
        self.assertEqual(project_colors.coverage(self.database, project)["pending"], 1)
        with self.assertRaises(InterruptedError):
            project_colors.prepare(self.database, self.local_settings, {"project_id": project},
                                   lambda *_: None, lambda: True)
        measure()
        self.assertEqual(matches("blue"), 1)
        self.assertEqual(workspaces.asset_detail(asset)["imported_colors"], ["#010203"])
        self.assertEqual(workspaces.asset_detail(asset)["cover_colors"], ["#0000ff"])

    def test_project_color_worker_skips_failed_revisions_until_manual_retry(self) -> None:
        from PIL import Image
        from app.services import project_colors

        workspace = WorkspaceService(self.database)
        project = workspace.create_project("颜色补提", "", "#445566", None)["id"]
        self.local_settings.cache_dir.mkdir()
        source = self.library_path / "sample.png"
        Image.new("RGB", (50, 50), "green").save(source)
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        file = self.database.fetchone("SELECT * FROM files WHERE path=?", (str(source.resolve()),))
        workspace.create_asset(project, file, None, "样片", None)
        self.assertIsNone(project_colors.scheduled_project(self.database, None, ""))
        self.database.execute("INSERT INTO project_color_tracking VALUES (?)", (project,))
        manager = TaskManager(self.database, self.local_settings, Mock(), Mock())
        manager.set_index_policy({"enabled": True, "start_hour": 0, "end_hour": 7, "batch_size": 1,
                                  "kind": "image", "library_id": self.library["id"]})
        with (
            patch.object(manager, "_background_resource_state", return_value={"mode": "ready"}),
            patch.object(self.database, "pending_summary", return_value={"total": 0}),
            patch.object(self.database, "caption_upgrade_count", return_value=0),
            patch.object(self.database, "repair_count", return_value=0),
        ):
            noon = asyncio.run(manager._auto_index_once(datetime(2026, 12, 4, 12)))
            self.assertEqual(noon["state"], "scheduled")
            one = asyncio.run(manager._auto_index_once(datetime(2026, 12, 4, 1)))
        task = self.database.get_task(one["last_task_id"])
        self.assertEqual(task["payload"], {"project_id": project, "kind": "image", "library_id": self.library["id"], "limit": 1})
        with patch.object(project_colors, "extract", side_effect=OSError("暂时无法解码")):
            project_colors.prepare(self.database, self.local_settings, task["payload"], lambda *_: None, lambda: False)
        self.assertEqual(project_colors.coverage(self.database, project)["failed"], 1)
        self.assertIsNone(project_colors.scheduled_project(self.database, None, ""))
        project_colors.prepare(self.database, self.local_settings, {"project_id": project, "retry": True},
                               lambda *_: None, lambda: False)
        self.assertEqual(project_colors.coverage(self.database, project)["ready"], 1)

    def test_project_color_sampling_weights_visible_pixels_and_distinguishes_families(self) -> None:
        from PIL import Image
        from app.services.project_colors import family, palette

        for name, rgb in {"black": (0, 0, 0), "gray": (128, 128, 128), "white": (245, 245, 245),
                          "orange": (255, 128, 0), "yellow": (240, 240, 0), "green": (0, 255, 0),
                          "cyan": (0, 255, 255), "blue": (0, 0, 255), "purple": (150, 0, 240),
                          "pink": (255, 80, 180), "brown": (133, 72, 32), "red": (255, 0, 0)}.items():
            with self.subTest(name=name):
                self.assertEqual(family(rgb), name)
        self.assertEqual(family((255, 192, 203)), "pink")
        self.assertEqual(family((170, 4, 24)), "red")
        im = Image.new("RGBA", (100, 10), (0, 0, 0, 0))
        im.paste((255, 0, 0, 255), (0, 0, 40, 10))
        im.paste((0, 0, 255, 255), (40, 0, 54, 10))
        im.paste((255, 255, 255, 10), (54, 0, 70, 10))
        self.assertEqual(palette(im), {"red": "#ff0000", "blue": "#0000ff"})

    def test_caption_scheduler_allows_constrained_probe_batch(self) -> None:
        local_settings = replace(
            self.local_settings,
            min_available_memory_bytes=1536 * 1024**2,
            background_memory_floor_bytes=1024 * 1024**2,
        )
        manager = TaskManager(self.database, local_settings, Mock(), Mock())
        manager.set_index_policy({
            "enabled": True,
            "start_hour": 0,
            "end_hour": 7,
            "batch_size": 50,
            "library_id": None,
            "kind": "",
            "order": "balanced",
        })
        manager.submit_unique = AsyncMock(return_value=(42, False))
        with (
            patch("app.services.tasks.memory_runtime", return_value={
                "available_bytes": 1200 * 1024**2,
                "swap_total_bytes": 8 * 1024**3,
                "swap_used_bytes": 3 * 1024**3,
            }),
            patch.object(manager.productivity, "create_due_schedule_runs", return_value=[]),
            patch.object(self.database, "repair_count", return_value=0),
            patch.object(self.database, "pending_summary", return_value={"total": 0}),
            patch.object(self.database, "caption_upgrade_count", return_value=100),
            patch.object(self.database, "active_task_count", return_value=0),
        ):
            status = asyncio.run(manager._auto_index_once(datetime(2026, 8, 22, 1, 0, 0)))
        self.assertEqual(status["state"], "submitted")
        self.assertEqual(status["resource_mode"], "constrained")
        payload = manager.submit_unique.await_args.args[1]
        self.assertEqual(payload["limit"], 25)

    def test_index_task_deduplication_respects_library_scope(self) -> None:
        second_library = self.database.create_library("第二媒体库", str(self.library_path / "second"))
        manager = TaskManager(self.database, self.local_settings, Mock(), Mock())
        first_id = self.database.create_task(
            "index_pending",
            {"library_id": int(self.library["id"]), "kind": "image", "limit": 5},
            5,
        )
        second_id, existed = asyncio.run(manager.submit_unique(
            "index_pending",
            {"library_id": int(second_library["id"]), "kind": "image", "limit": 5},
            5,
        ))
        self.assertFalse(existed)
        self.assertNotEqual(second_id, first_id)
        reused_id, existed = asyncio.run(manager.submit_unique(
            "index_pending",
            {"library_id": int(second_library["id"]), "kind": "image", "limit": 50},
            5,
        ))
        self.assertTrue(existed)
        self.assertEqual(reused_id, second_id)

    def test_full_reindex_selection_is_not_limited_to_default_batch(self) -> None:
        values = []
        for index in range(self.local_settings.index_batch_size + 5):
            path = self.library_path / f"reindex-{index:03}.txt"
            values.append({
                "library_id": int(self.library["id"]),
                "path": str(path),
                "relative_path": path.name,
                "name": path.name,
                "extension": ".txt",
                "kind": "document",
                "mime_type": "text/plain",
                "size": index + 1,
                "mtime_ns": index + 1,
                "inode": index + 1,
                "scan_token": "reindex-test",
            })
        self.database.upsert_files(values)
        manager = TaskManager(self.database, self.local_settings, Mock(), Mock())
        manager._index_file_ids = AsyncMock(return_value="完成")
        asyncio.run(manager._index_pending(1, None, order="balanced"))
        selected = manager._index_file_ids.await_args.args[1]
        self.assertEqual(len(selected), self.local_settings.index_batch_size + 5)

    def test_worker_retries_after_transient_task_lookup_failure(self) -> None:
        manager = TaskManager(self.database, self.local_settings, Mock(), Mock())
        manager.completed_since_prune = 99
        task_id = self.database.create_task("analyze_places", {})
        calls = 0

        def flaky_get_task(_task_id):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("temporary sqlite failure")
            return None

        async def exercise() -> None:
            with (
                patch.object(self.database, "get_task", side_effect=flaky_get_task),
                patch.object(self.database, "prune_tasks", side_effect=RuntimeError("temporary prune failure")),
                patch("app.services.tasks.logger.exception"),
            ):
                await manager.queue.put((-1, task_id))
                worker = asyncio.create_task(manager._worker(0, manager.queue))
                for _ in range(100):
                    if calls >= 2:
                        break
                    await asyncio.sleep(0.01)
                self.assertGreaterEqual(calls, 2)
                self.assertFalse(worker.done())
                worker.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await worker

        asyncio.run(exercise())

    def test_concurrent_upload_publish_never_overwrites(self) -> None:
        destination = Path(self.temp.name) / "published"
        destination.mkdir()
        first = destination / ".first.part"
        second = destination / ".second.part"
        first.write_bytes(b"first")
        second.write_bytes(b"second")
        barrier = threading.Barrier(3)
        published: list[Path] = []

        def publish(path: Path) -> None:
            barrier.wait()
            published.append(_publish_upload(path, destination, "same-name.bin"))

        threads = [threading.Thread(target=publish, args=(path,)) for path in (first, second)]
        for thread in threads:
            thread.start()
        barrier.wait()
        for thread in threads:
            thread.join(2)
        self.assertEqual(len(published), 2)
        self.assertEqual(len({path.name for path in published}), 2)
        self.assertEqual({path.read_bytes() for path in published}, {b"first", b"second"})

    def test_duplicate_recycle_and_restore(self) -> None:
        first = self.library_path / "keep.bin"
        second = self.library_path / "remove.bin"
        first.write_bytes(b"same-content")
        second.write_bytes(b"same-content")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        recycle_root = Path(self.temp.name) / "recycle"
        recycle_root.mkdir()
        local_settings = replace(self.local_settings, recycle_root=recycle_root)
        analyze_duplicates(self.database, local_settings, lambda *_: None, lambda: False)
        remove = self.database.fetchone("SELECT * FROM files WHERE name = 'remove.bin'")
        result = RecycleBin(self.database, local_settings, NullVectors()).move_duplicates([remove["id"]], "tester")
        self.assertEqual(result["moved"], 1)
        self.assertFalse(second.exists())
        self.assertEqual(self.database.fetchone("SELECT COUNT(*) AS count FROM files")["count"], 1)
        restored = RecycleBin(self.database, local_settings, NullVectors()).restore(result["items"][0])
        self.assertTrue(second.exists())
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        self.assertIsNotNone(self.database.fetchone("SELECT id FROM files WHERE path = ?", (restored["path"],)))
        self.assertEqual(self.database.get_trash_item(result["items"][0])["status"], "restored")

    def test_recycle_refuses_last_copy(self) -> None:
        only = self.library_path / "only.bin"
        only.write_bytes(b"unique")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        row = self.database.fetchone("SELECT * FROM files WHERE name = 'only.bin'")
        self.database.execute("UPDATE files SET content_hash = 'verified' WHERE id = ?", (row["id"],))
        recycle_root = Path(self.temp.name) / "recycle"
        recycle_root.mkdir()
        with self.assertRaises(ValueError):
            RecycleBin(
                self.database,
                replace(self.local_settings, recycle_root=recycle_root),
                NullVectors(),
            ).move_duplicates([row["id"]], "tester")

    def test_semantic_video_result_contains_match_time(self) -> None:
        video = self.library_path / "meeting.mp4"
        video.write_bytes(b"not-a-real-video")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        file_id = self.database.pending_file_ids()[0]
        search = SearchService(self.database, SemanticAI(self.local_settings), SemanticVectors(file_id))
        response = search.search("关键词")
        self.assertEqual(response["results"][0]["match_time"], 12.5)

    def test_fast_search_can_skip_semantic_model(self) -> None:
        document = self.library_path / "快速搜索.txt"
        document.write_text("猫咪坐在花盆旁边", encoding="utf-8")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        file_id = self.database.pending_file_ids()[0]
        file = self.database.get_file(file_id)
        result, chunks = index_file(file, self.local_settings, LocalAIClient(self.local_settings))
        self.database.finish_file_index(file_id, result, chunks)
        response = SearchService(self.database, SemanticAI(self.local_settings), NullVectors()).search(
            "猫咪 花盆", semantic=False
        )
        self.assertFalse(response["semantic"])
        self.assertEqual(response["results"][0]["name"], "快速搜索.txt")

    def test_similar_search_excludes_source_and_deduplicates_files(self) -> None:
        for name in ("source.jpg", "near.jpg", "other.jpg"):
            Image.new("RGB", (80, 80), "#777777").save(self.library_path / name)
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        source = self.database.fetchone("SELECT * FROM files WHERE name = 'source.jpg'")
        near = self.database.fetchone("SELECT * FROM files WHERE name = 'near.jpg'")
        other = self.database.fetchone("SELECT * FROM files WHERE name = 'other.jpg'")
        vectors = SimilarVectors([
            {"score": 1.0, "payload": {"file_id": source["id"], "content": "原图"}},
            {"score": 0.91, "payload": {"file_id": near["id"], "content": "相似场景"}},
            {"score": 0.88, "payload": {"file_id": near["id"], "content": "重复分块"}},
            {"score": 0.72, "payload": {"file_id": other["id"], "content": "相关场景"}},
        ])
        response = SearchService(self.database, LocalAIClient(self.local_settings), vectors).similar(source["id"])
        self.assertEqual([item["name"] for item in response["results"]], ["near.jpg", "other.jpg"])
        self.assertEqual(response["results"][0]["sources"], ["相似内容"])

    def test_multi_condition_search_boosts_full_coverage(self) -> None:
        for name in ("cat.jpg", "cat-and-pot.jpg"):
            Image.new("RGB", (80, 80), "#777777").save(self.library_path / name)
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        cat = self.database.fetchone("SELECT * FROM files WHERE name = 'cat.jpg'")
        combined = self.database.fetchone("SELECT * FROM files WHERE name = 'cat-and-pot.jpg'")
        self.database.finish_file_index(cat["id"], {
            "caption": "一只灰色猫咪趴在床上",
            "text": "",
            "quick_hash": "a",
            "metadata": {},
        }, [{"content": "一只灰色猫咪趴在床上"}])
        self.database.finish_file_index(combined["id"], {
            "caption": "一只灰色猫咪坐在黑色花盆旁边",
            "text": "",
            "quick_hash": "b",
            "metadata": {},
        }, [{"content": "一只灰色猫咪坐在黑色花盆旁边"}])
        vectors = RankedVectors([
            {"score": 0.82, "payload": {"file_id": cat["id"], "content": "一只灰色猫咪趴在床上"}},
            {"score": 0.76, "payload": {"file_id": combined["id"], "content": "一只灰色猫咪坐在黑色花盆旁边"}},
        ])
        response = SearchService(self.database, SemanticAI(self.local_settings), vectors).search("灰色猫咪 花盆")
        self.assertEqual(response["results"][0]["name"], "cat-and-pot.jpg")
        self.assertEqual(response["terms"], ["灰色", "猫咪", "花盆"])

    def test_object_search_prefers_photo_over_screenshot_avatar(self) -> None:
        for name in ("cat.jpg", "Screenshot_cat.jpg"):
            Image.new("RGB", (80, 80), "#777777").save(self.library_path / name)
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        photo = self.database.fetchone("SELECT * FROM files WHERE name = 'cat.jpg'")
        screenshot = self.database.fetchone("SELECT * FROM files WHERE name = 'Screenshot_cat.jpg'")
        self.database.finish_file_index(photo["id"], {
            "caption": "一只灰色猫咪趴在床上",
            "text": "",
            "quick_hash": "a",
            "metadata": {},
        }, [{"content": "一只灰色猫咪趴在床上"}])
        self.database.finish_file_index(screenshot["id"], {
            "caption": "微信聊天界面，右侧头像是一只灰色猫咪",
            "text": "",
            "quick_hash": "b",
            "metadata": {},
        }, [{"content": "微信聊天界面，右侧头像是一只灰色猫咪"}])
        response = SearchService(self.database, LocalAIClient(self.local_settings), NullVectors()).search("灰色猫咪")
        self.assertEqual(response["results"][0]["name"], "cat.jpg")

    def test_rerank_parser_accepts_python_style_json(self) -> None:
        values = _parse_rerank_values("[{'id': 1, 'score': 88, 'reason': '直接相关'}]")
        self.assertEqual(values[0]["score"], 88)

    def test_rerank_parser_keeps_complete_items_from_truncated_array(self) -> None:
        values = _parse_rerank_values(
            '[{"id":1,"score":88,"reason":"相关"},{"id":2,"score":42,"reason":"部分相关"},'
        )
        self.assertEqual([item["id"] for item in values], [1, 2])

    def test_common_answer_is_structured_and_source_checked(self) -> None:
        payload = _parse_json_object(
            '```json\n{"common":['
            '{"text":"蛋糕","sources":[1,2,3]},'
            '{"text":"男子身穿西装","sources":[1,2]},'
            '{"text":"香槟","sources":[1]},'
            '{"text":"无效来源","sources":[1,99]}]}\n```'
        )
        answer = _render_common_answer(
            payload,
            [
                {"evidence": "桌上摆放生日蛋糕，旁边有一名男子身穿西装"},
                {"evidence": "房间中央是一只生日蛋糕，一名男子身穿西装"},
                {"evidence": "画面内可见蛋糕"},
            ],
            "有哪些共同的布置元素？",
        )
        self.assertIn("蛋糕 [1][2][3]", answer)
        self.assertNotIn("西装", answer)
        self.assertNotIn("香槟", answer)
        self.assertNotIn("无效来源", answer)

    def test_common_answer_filters_unsupported_citations_and_clothing(self) -> None:
        payload = {"common": [
            {"text": "蓝色气球", "sources": [1, 2, 3]},
            {"text": "蓝色衬衫", "sources": [1, 2]},
        ]}
        answer = _render_common_answer(
            payload,
            [
                {"evidence": "墙上挂着一组蓝色气球，人物穿蓝色衬衫"},
                {"evidence": "背景有蓝色气球和生日彩带"},
                {"evidence": "桌面只有蛋糕，没有气球"},
            ],
            "有哪些共同的布置元素？",
        )
        self.assertIn("蓝色气球 [1][2]", answer)
        self.assertNotIn("[3]", answer)
        self.assertNotIn("衬衫", answer)
        negative = _render_common_answer(
            {"common": [{"text": "蛋糕", "sources": [1, 2]}]},
            [{"evidence": "桌上摆着蛋糕"}, {"evidence": "桌上没有蛋糕"}],
            "共同点是什么？",
        )
        self.assertTrue(negative.startswith("现有证据不足"))
        attribute_mismatch = _render_common_answer(
            {"common": [{"text": "白色桌布", "sources": [1, 2]}]},
            [{"evidence": "桌上铺着白色桌布"}, {"evidence": "男子坐在白色桌旁"}],
            "共同布置是什么？",
        )
        self.assertTrue(attribute_mismatch.startswith("现有证据不足"))

    def test_common_answer_rejects_schema_placeholders(self) -> None:
        answer = _render_common_answer(
            {"common": [{"text": "共同事实", "sources": [1, 2]}]}, [{}, {}], "共同点是什么？"
        )
        self.assertTrue(answer.startswith("现有证据不足"))

    def test_common_arrangement_fallback_requires_two_sources(self) -> None:
        answer = _fallback_common_arrangements([
            {"evidence": "背景装饰有HAPPY BIRTHDAY气球和金色边框镜子，桌上摆着蛋糕"},
            {"evidence": "身后有金色边框镜子和HAPPY BIRTHDAY气球，左侧桌上有蛋糕"},
            {"evidence": "房间里只有一束鲜花"},
        ])
        self.assertIn("镜子 [1][2]", answer)
        self.assertIn("蛋糕 [1][2]", answer)
        self.assertNotIn("鲜花", answer)

    def test_answer_citations_drop_unsupported_lines_and_invalid_references(self) -> None:
        answer = _sanitize_answer_citations(
            "第一项由资料支持 [1]\n第二项错误引用 [3]\n结论同时引用 [2][4]",
            2,
        )
        self.assertIn("第一项由资料支持 [1]", answer)
        self.assertNotIn("第二项错误引用", answer)
        self.assertIn("结论同时引用 [2]", answer)
        self.assertNotIn("[3]", answer)
        self.assertNotIn("[4]", answer)

    def test_partial_query_coverage_caps_confidence(self) -> None:
        self.assertEqual(_partial_coverage_cap(0.5), 0.58)
        self.assertEqual(_partial_coverage_cap(2 / 3), 0.68)
        self.assertEqual(_partial_coverage_cap(0), 0.3)

    def test_comparison_words_do_not_become_search_constraints(self) -> None:
        groups = _query_groups("生日聚会照片中有哪些共同的布置元素？")
        self.assertEqual([group[0] for group in groups], ["生日", "聚会"])
        groups = _query_groups("这些生日聚会照片里共同出现了哪些布置和物品？")
        self.assertEqual([group[0] for group in groups], ["生日", "聚会"])
        groups = _query_groups("这些生日聚会有哪些共同布置？")
        self.assertEqual([group[0] for group in groups], ["生日", "聚会"])
        groups = _query_groups("有哪些照片同时拍到了灰色猫咪和花盆？")
        self.assertEqual([group[0] for group in groups], ["灰色", "猫咪", "花盆"])
        groups = _query_groups("猫在花盆里")
        self.assertEqual([group[0] for group in groups], ["猫", "花盆"])
        groups = _query_groups("中国旅行")
        self.assertEqual([group[0] for group in groups], ["中国", "旅行"])
        groups = _query_groups("桌面上的生日蛋糕")
        self.assertEqual([group[0] for group in groups], ["桌面", "生日", "蛋糕"])
        self.assertIn("桌上", groups[0])
        cat_groups = _query_groups("猫咪 花盆")
        self.assertNotIn("喵", cat_groups[0])
        meow_groups = _query_groups("喵 花盆")
        self.assertIn("猫咪", meow_groups[0])
        payment_groups = _query_groups("南方电网充电订单的实付金额和退款金额分别是多少？")
        self.assertEqual(
            [group[0] for group in payment_groups],
            ["南方", "电网", "充电", "订单", "实付", "金额", "退款"],
        )
        panda_groups = _query_groups("木质平台上的大熊猫正在做什么？")
        self.assertEqual([group[0] for group in panda_groups], ["木质", "平台", "大熊猫"])
        fish_groups = _query_groups("鱼缸里的鱼主要有哪些颜色？")
        self.assertEqual([group[0] for group in fish_groups], ["鱼缸", "鱼", "颜色"])

    def test_answer_sources_exclude_low_coverage_distractors(self) -> None:
        sources = _select_answer_sources([
            {"name": "party.jpg", "confidence": 0.45, "coverage": 1.0, "sources": ["精准重排"]},
            {"name": "party-two.jpg", "confidence": 0.4, "coverage": 2 / 3, "rerank_reason": "直接相关"},
            {"name": "desk.jpg", "confidence": 0.8, "coverage": 1 / 3},
        ])
        self.assertEqual([source["name"] for source in sources], ["party.jpg", "party-two.jpg"])

    def test_answer_sources_recover_when_reranker_returns_one_item(self) -> None:
        sources = _select_answer_sources([
            {"name": "party.jpg", "confidence": 0.8, "coverage": 1.0, "sources": ["精准重排"]},
            {"name": "party-two.jpg", "confidence": 0.7, "coverage": 1.0},
            {"name": "desk.jpg", "confidence": 0.9, "coverage": 0.25},
        ])
        self.assertEqual([source["name"] for source in sources], ["party.jpg", "party-two.jpg"])

    def test_answer_sources_drop_low_confidence_reranked_distractors(self) -> None:
        sources = _select_answer_sources([
            {"name": "party.jpg", "confidence": 0.8, "coverage": 0.5, "rerank_reason": "直接相关"},
            {"name": "party-two.jpg", "confidence": 0.7, "coverage": 0.5, "rerank_reason": "直接相关"},
            {"name": "id-card.jpg", "confidence": 0.9, "coverage": 0.5, "rerank_reason": "非生日聚会场景"},
        ])
        self.assertEqual([source["name"] for source in sources], ["party.jpg", "party-two.jpg"])

    def test_answer_sources_support_exact_fields_and_common_minimum(self) -> None:
        candidates = [
            {"name": "exact.jpg", "confidence": 0.9, "coverage": 1.0},
            {"name": "partial.jpg", "confidence": 0.8, "coverage": 0.7},
            {"name": "weak.jpg", "confidence": 0.4, "coverage": 0.4},
        ]
        exact = _select_answer_sources(candidates, prefer_single=True)
        self.assertEqual([source["name"] for source in exact], ["exact.jpg"])
        common = _select_answer_sources(candidates, minimum_sources=2)
        self.assertEqual([source["name"] for source in common], ["exact.jpg", "partial.jpg"])

        sparse = [
            {"name": "best.jpg", "confidence": 0.95, "coverage": 1.0},
            {"name": "second.jpg", "confidence": 0.2, "coverage": 0.4},
        ]
        common = _select_answer_sources(sparse, minimum_sources=2)
        self.assertEqual([source["name"] for source in common], ["best.jpg", "second.jpg"])

    def test_answer_evidence_keeps_only_matched_sentences(self) -> None:
        source = _focus_answer_evidence({
            "matched_terms": ["birthday", "桌前"],
            "evidence": (
                "男子坐在桌前，桌上有泰迪熊和蛋糕。"
                "身后有HAPPY BIRTHDAY气球。"
                "房间另一侧有酒瓶和玻璃杯。"
            ),
        })
        self.assertIn("泰迪熊和蛋糕", source["evidence"])
        self.assertIn("HAPPY BIRTHDAY", source["evidence"])
        self.assertNotIn("酒瓶和玻璃杯", source["evidence"])

    def test_answer_evidence_keeps_following_context_for_single_match(self) -> None:
        source = _focus_answer_evidence({
            "matched_terms": ["birthday"],
            "evidence": (
                "男女站在室内拍照。"
                "身后有HAPPY BIRTHDAY气球。"
                "桌上摆放着蛋糕和香槟。"
            ),
        })
        self.assertIn("HAPPY BIRTHDAY", source["evidence"])
        self.assertIn("蛋糕和香槟", source["evidence"])

    def test_schema_migrates_existing_database(self) -> None:
        legacy_path = Path(self.temp.name) / "legacy.db"
        with sqlite3.connect(legacy_path) as connection:
            connection.execute(
                """CREATE TABLE files (
                   id INTEGER PRIMARY KEY, library_id INTEGER, path TEXT, kind TEXT, status TEXT,
                   size INTEGER, mtime_ns INTEGER, quick_hash TEXT, scan_token TEXT)"""
            )
            connection.execute("INSERT INTO files(id,path) VALUES(1,'/archive/grading/old.CUBE')")
        migrated = Database(legacy_path)
        migrated.initialize()
        migrated.initialize()
        with migrated.connect() as connection:
            row = connection.execute("SELECT name, extension, relative_path FROM files WHERE id=1").fetchone()
            self.assertEqual(tuple(row), ("old.CUBE", ".cube", "old.CUBE"))
            self.assertIn("idx_files_extension_library", {r[1] for r in connection.execute("PRAGMA index_list(files)")})
            columns = {row[1] for row in connection.execute("PRAGMA table_info(files)")}
            task_columns = {row[1] for row in connection.execute("PRAGMA table_info(tasks)")}
        self.assertTrue({
            "captured_at", "latitude", "longitude", "perceptual_hash", "content_hash",
            "manual_caption", "manual_transcript", "metadata_status", "vision_status", "transcription_status", "embedding_status",
            "retry_count", "last_attempt_at", "next_retry_at", "terminal_error", "last_error_fingerprint",
        }.issubset(columns))
        self.assertTrue({"work_total", "work_done", "heartbeat_at"}.issubset(task_columns))

    def test_partial_index_stages_are_repairable(self) -> None:
        document = self.library_path / "partial.txt"
        document.write_text("需要修复的测试资料", encoding="utf-8")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        file_id = self.database.pending_file_ids()[0]
        result = {
            "caption": "",
            "text": "需要修复的测试资料",
            "quick_hash": "partial",
            "metadata": {"ai_errors": ["embedding: temporary"]},
            "stages": {
                "metadata": {"status": "ready", "error": ""},
                "vision": {"status": "not_applicable", "error": ""},
                "transcription": {"status": "not_applicable", "error": ""},
                "embedding": {"status": "error", "error": "embedding: temporary"},
            },
        }
        chunks = [{"content": "需要修复的测试资料", "source_label": "全文"}]
        status = self.database.finish_file_index(
            file_id, result, chunks, retry_max_attempts=3, retry_base_seconds=30
        )
        self.assertEqual(status, "partial")
        row = self.database.get_file(file_id)
        self.assertEqual(row["retry_count"], 1)
        self.assertIsNotNone(row["next_retry_at"])
        self.assertEqual(row["terminal_error"], 0)
        pending = self.library_path / "not-started.jpg"
        Image.new("RGB", (80, 80), "#333333").save(pending)
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        pending_row = self.database.fetchone("SELECT * FROM files WHERE name = ?", (pending.name,))
        self.assertEqual(pending_row["status"], "pending")
        self.assertNotIn(pending_row["id"], self.database.repair_file_ids())
        self.assertEqual(self.database.repair_file_ids(), [])
        self.assertEqual(self.database.retry_waiting_count(), 1)
        self.database.execute(
            "UPDATE files SET next_retry_at = ? WHERE id = ?",
            ((datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(timespec="seconds"), file_id),
        )
        self.assertEqual(self.database.repair_file_ids(), [file_id])
        stages = self.database.index_stage_summary()
        self.assertEqual(stages["repairable"], 1)
        self.assertEqual(stages["embedding"]["error"], 1)
        chunk = self.database.fetchone("SELECT source_label FROM content_chunks WHERE file_id = ?", (file_id,))
        self.assertEqual(chunk["source_label"], "全文")

        for expected_attempt in (2, 3):
            self.database.finish_file_index(
                file_id, result, chunks, retry_max_attempts=3, retry_base_seconds=30
            )
            row = self.database.get_file(file_id)
            self.assertEqual(row["retry_count"], expected_attempt)
            if expected_attempt < 3:
                self.database.execute(
                    "UPDATE files SET next_retry_at = ? WHERE id = ?",
                    ((datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(timespec="seconds"), file_id),
                )
        self.assertEqual(row["terminal_error"], 1)
        self.assertIsNone(row["next_retry_at"])
        self.assertEqual(self.database.terminal_failure_count(), 1)
        self.assertEqual(self.database.repair_file_ids(), [])
        self.database.reset_file_retry(file_id, pending=True)
        reset = self.database.get_file(file_id)
        self.assertEqual((reset["status"], reset["retry_count"], reset["terminal_error"]), ("pending", 0, 0))

    def test_retry_limit_applies_even_when_error_text_changes(self) -> None:
        document = self.library_path / "unstable.txt"
        document.write_text("unstable", encoding="utf-8")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        file_id = self.database.pending_file_ids()[0]
        for attempt in range(1, 4):
            self.database.fail_file_index(
                file_id,
                f"temporary error {attempt}",
                retry_max_attempts=3,
                retry_base_seconds=30,
            )
            row = self.database.get_file(file_id)
            self.assertEqual(row["retry_count"], attempt)
        self.assertEqual(row["terminal_error"], 1)
        self.assertEqual(self.database.terminal_failure_count(), 1)

    def test_task_telemetry_runtime_and_retention(self) -> None:
        document = self.library_path / "remaining.txt"
        document.write_text("pending", encoding="utf-8")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        task_id = self.database.create_task("index_pending", {"limit": 10})
        self.database.start_task(task_id)
        self.database.update_task(task_id, 1, "完成", 10, 10)
        self.database.finish_task(task_id)
        self.database.execute(
            "UPDATE tasks SET started_at = ?, finished_at = ? WHERE id = ?",
            ("2026-01-01T00:00:00+00:00", "2026-01-01T00:00:10+00:00", task_id),
        )
        runtime = self.database.index_runtime_summary()
        self.assertEqual(runtime["sample_items"], 10)
        self.assertEqual(runtime["items_per_minute"], 60.0)
        self.assertEqual(runtime["remaining_items"], 1)
        self.assertEqual(runtime["eta_seconds"], 1)

        for _ in range(101):
            terminal_task = self.database.create_task("analyze_events", {})
            self.database.finish_task(terminal_task)
        self.assertEqual(self.database.prune_tasks(retain_count=100, retain_days=30), 2)
        terminal_count = self.database.fetchone(
            "SELECT COUNT(*) AS count FROM tasks WHERE status NOT IN ('pending', 'running')"
        )
        self.assertEqual(terminal_count["count"], 100)

    def test_manual_caption_tags_favorites_smart_albums_and_conversations(self) -> None:
        image_path = self.library_path / "manual.jpg"
        Image.new("RGB", (160, 120), "#5577cc").save(image_path)
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        file_id = self.database.pending_file_ids()[0]
        self.database.set_manual_caption(file_id, "蓝色背景上的测试物体")
        file = self.database.get_file(file_id)
        result, chunks = index_file(file, self.local_settings, LocalAIClient(self.local_settings))
        self.database.finish_file_index(file_id, result, chunks)
        indexed = self.database.get_file(file_id)
        self.assertEqual(indexed["ai_caption"], "蓝色背景上的测试物体")
        self.assertEqual(indexed["metadata_status"], "ready")

        user = self.database.create_user("tester", "测试用户", "hash", "member", [self.library["id"]])
        user_id = int(user["id"])
        self.database.set_favorite(user_id, file_id, True)
        self.assertTrue(self.database.is_favorite(user_id, file_id))
        self.assertEqual(self.database.set_file_tags(user_id, file_id, ["重要", "测试", "重要"]), ["重要", "测试"])
        self.assertEqual(self.database.file_tag_names(user_id, file_id), ["测试", "重要"])
        album = self.database.create_smart_album(user_id, "蓝色物体", "蓝色物体", "image", {"favorite": True})
        self.assertEqual(self.database.get_smart_album(album["id"], user_id)["filters"]["favorite"], True)
        conversation = self.database.create_conversation(user_id, "测试问答")
        self.database.add_conversation_message(conversation["id"], "user", "这是什么？")
        self.database.add_conversation_message(
            conversation["id"], "assistant", "这是测试物体。", [{"id": file_id, "source_label": "画面描述"}]
        )
        saved = self.database.conversation(conversation["id"], user_id)
        self.assertEqual(saved["messages"][1]["sources"][0]["source_label"], "画面描述")

    def test_feedback_changes_exact_query_order(self) -> None:
        for name in ("first.txt", "second.txt"):
            (self.library_path / name).write_text("灰色猫咪和花盆", encoding="utf-8")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        for row in self.database.fetchall("SELECT * FROM files ORDER BY id"):
            result, chunks = index_file(row, self.local_settings, LocalAIClient(self.local_settings))
            self.database.finish_file_index(row["id"], result, chunks)
        rows = {
            row["name"]: row for row in self.database.fetchall("SELECT id, name FROM files")
        }
        # os.scandir() 不保证跨文件系统的遍历顺序，不能用数据库 id 推断文件名。
        self.database.save_feedback(None, rows["first.txt"]["id"], "灰色猫咪 花盆", "irrelevant")
        self.database.save_feedback(None, rows["second.txt"]["id"], "灰色猫咪 花盆", "relevant")
        response = SearchService(self.database, LocalAIClient(self.local_settings), NullVectors()).search("灰色猫咪 花盆")
        self.assertEqual(response["results"][0]["name"], "second.txt")
        scores = {row["name"]: row["score"] for row in response["results"]}
        self.assertGreater(scores["second.txt"], scores["first.txt"])

    def test_office_document_chunks_keep_source_labels(self) -> None:
        document = self.library_path / "slides.pptx"
        with zipfile.ZipFile(document, "w") as archive:
            archive.writestr(
                "ppt/slides/slide1.xml",
                '<p:sld xmlns:p="p" xmlns:a="a"><a:t>第一页项目总结</a:t></p:sld>',
            )
            archive.writestr(
                "ppt/slides/slide2.xml",
                '<p:sld xmlns:p="p" xmlns:a="a"><a:t>第二页待办事项</a:t></p:sld>',
            )
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        file = self.database.get_file(self.database.pending_file_ids()[0])
        _, chunks = index_file(file, self.local_settings, LocalAIClient(self.local_settings))
        self.assertEqual([chunk["source_label"] for chunk in chunks], ["第 1 页", "第 2 页"])

    @unittest.skipUnless(shutil.which("pdftoppm") and find_spec("pypdf"), "PDF OCR dependencies are unavailable")
    def test_scanned_pdf_uses_page_ocr_and_source_labels(self) -> None:
        document = self.library_path / "scanned.pdf"
        Image.new("RGB", (900, 1200), "white").save(document, "PDF", resolution=150)
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        file = self.database.get_file(self.database.pending_file_ids()[0])
        ocr_settings = replace(
            self.local_settings,
            vision_base_url="http://local",
            vision_model="test",
            pdf_ocr_pages=2,
        )

        class OCRAI:
            @staticmethod
            def ocr_document_page(path: Path, page_number: int) -> str:
                return f"扫描页测试发票金额一百元，第 {page_number} 页。"

        result, chunks = index_file(file, ocr_settings, OCRAI())
        self.assertEqual(result["metadata"]["ocr_pages"], 1, (result, chunks))
        self.assertEqual(chunks[0]["source_label"], "第 1 页")
        self.assertIn("发票金额一百元", chunks[0]["content"])

    @unittest.skipUnless(shutil.which("pdftoppm"), "Poppler is required")
    def test_pdf_compatible_design_renders_to_staged_thumbnail(self) -> None:
        design = self.library_path / "cover.ai"
        Image.new("RGB", (160, 120), "#287660").save(design, "PDF")
        thumbnail = Path(self.temp.name) / "cover.preview.jpg"
        create_thumbnail(design, thumbnail, "image", 1600)
        with Image.open(thumbnail) as rendered:
            self.assertEqual(rendered.format, "JPEG")
            self.assertGreater(rendered.getpixel((10, 10))[1], 90)

    def test_failed_task_can_be_reset(self) -> None:
        task_id = self.database.create_task("analyze_duplicates", {})
        self.database.fail_task(task_id, "temporary")
        self.database.cancel_task(task_id)
        self.database.reset_task(task_id)
        task = self.database.get_task(task_id)
        self.assertEqual(task["status"], "pending")
        self.assertEqual(task["error"], "")
        self.assertEqual(task["cancel_requested"], 0)

    def test_cancelled_task_is_finalized_during_recovery(self) -> None:
        task_id = self.database.create_task("analyze_duplicates", {})
        self.database.cancel_task(task_id)
        recovered = self.database.recover_tasks()
        self.assertNotIn(task_id, recovered)
        self.assertEqual(self.database.get_task(task_id)["status"], "cancelled")

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is required")
    def test_thumbnail_uses_ffmpeg_for_unsupported_image(self) -> None:
        image_path = self.library_path / "fallback.png"
        Image.new("RGB", (640, 480), "#5d6fe8").save(image_path)
        thumbnail = Path(self.temp.name) / "fallback.jpg"
        with patch("app.services.extractors.Image.open", side_effect=UnidentifiedImageError("unsupported")):
            create_thumbnail(image_path, thumbnail, "image", 160)
        with Image.open(thumbnail) as output:
            self.assertEqual(output.size, (160, 120))

    def test_chunking_has_overlap_without_looping(self) -> None:
        text = "第一段。" * 1000
        chunks = split_chunks(text, max_chars=300, overlap=30)
        self.assertGreater(len(chunks), 5)
        self.assertEqual(chunks[0]["start_offset"], 0)
        self.assertEqual(chunks[-1]["end_offset"], len(text))

    def test_interactive_inference_has_queue_priority(self) -> None:
        gate = _PriorityGate(1)
        holder_ready = threading.Event()
        release_holder = threading.Event()
        order: list[str] = []

        def holder() -> None:
            with gate.slot():
                holder_ready.set()
                release_holder.wait(2)

        def waiter(name: str, interactive: bool) -> None:
            with gate.slot(interactive):
                order.append(name)

        holder_thread = threading.Thread(target=holder)
        background_thread = threading.Thread(target=waiter, args=("background", False))
        interactive_thread = threading.Thread(target=waiter, args=("interactive", True))
        holder_thread.start()
        self.assertTrue(holder_ready.wait(1))
        background_thread.start()
        interactive_thread.start()
        deadline = time.time() + 1
        while gate.interactive_waiters < 1 and time.time() < deadline:
            time.sleep(0.005)
        release_holder.set()
        for thread in (holder_thread, background_thread, interactive_thread):
            thread.join(2)
        self.assertEqual(order, ["interactive", "background"])

    def test_shared_model_endpoint_uses_strictest_concurrency_limit(self) -> None:
        local_settings = replace(
            self.local_settings,
            vision_base_url="http://model:8080/v1",
            chat_base_url="http://model:8080/v1",
        )
        ai = LocalAIClient(local_settings)
        ai.set_max_concurrency(4, 1)
        self.assertIs(ai._vision_gate, ai._chat_gate)
        self.assertEqual(ai._vision_gate.limit, 1)

    def test_hardware_plans(self) -> None:
        nvidia = _make_plan(
            [GPU("nvidia", "RTX", "discrete", 24 * 1024**3)], 16, 32 * 1024**3,
            ["CUDAExecutionProvider"], {"hwaccels": ["cuda"], "encoders": [], "decoders": []}, [], False,
        )
        self.assertEqual((nvidia.inference_backend, nvidia.media_backend), ("cuda", "cuda"))
        intel = _make_plan(
            [GPU("intel", "UHD", "integrated")], 8, 16 * 1024**3,
            ["OpenVINOExecutionProvider"], {"hwaccels": ["qsv", "vaapi"], "encoders": [], "decoders": []}, ["/dev/dri/renderD128"], False,
        )
        self.assertEqual((intel.inference_backend, intel.media_backend), ("openvino", "qsv"))
        amd = _make_plan(
            [GPU("amd", "Radeon", "integrated")], 8, 16 * 1024**3,
            ["ROCMExecutionProvider"], {"hwaccels": ["vaapi"], "encoders": [], "decoders": []}, ["/dev/dri/renderD128"], True,
        )
        self.assertEqual((amd.inference_backend, amd.media_backend), ("rocm", "vaapi"))

    def test_project_asset_versions_comments_and_share_storage(self) -> None:
        image_path = self.library_path / "workspace.jpg"
        Image.new("RGB", (640, 480), "#4865a8").save(image_path)
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        file = self.database.fetchone("SELECT * FROM files WHERE name = 'workspace.jpg'")
        self.database.execute(
            "UPDATE files SET metadata_json = ? WHERE id = ?",
            (json.dumps({"frame_rate": 60}), file["id"]),
        )
        file = self.database.get_file(file["id"])
        user = self.database.create_user("workspace-owner", "项目所有者", "hash", "owner", [])
        reviewer = self.database.create_user("workspace-reviewer", "项目审阅者", "hash", "member", [])
        workspace = WorkspaceService(self.database)
        project = workspace.create_project("宣传片", "测试项目", "#7c8cff", user["id"])
        workspace.set_member(project["id"], reviewer["id"], "reviewer")
        folder = workspace.create_folder(project["id"], "成片", None)
        asset = workspace.create_asset(project["id"], file, folder["id"], "主视觉", user["id"])
        version = workspace.add_version(asset["id"], file, "修改版", "调整颜色", user["id"])
        comment = workspace.add_comment(
            asset["id"], version["id"], "第 3 秒调整字幕", "point", 3.0, None,
            0.5, 0.5, [{"points": [{"x": 0.4, "y": 0.4}, {"x": 0.6, "y": 0.6}]}],
            "external", user["id"],
        )
        workspace.resolve_comment(comment["id"], user["id"], True)
        share, token = workspace.create_share(
            project["id"], asset["id"], "客户审阅", "", None,
            False, True, True, "仅供审阅", "测试品牌", user["id"],
        )
        detail = workspace.asset_detail(asset["id"])
        self.assertEqual(len(detail["versions"]), 2)
        self.assertEqual(detail["versions"][0]["frame_rate"], 60)
        self.assertEqual(workspace.version(version["id"])["frame_rate"], 60)
        self.assertTrue(detail["comments"][0]["resolved"])
        self.assertEqual(workspace.share_by_token(token)["id"], share["id"])
        workspace.add_comment(
            asset["id"], version["id"], "外部客户的新意见", "text", None, None,
            None, None, [], "external", None, "客户代表",
        )
        guest_notifications = self.database.fetchall(
            "SELECT * FROM notifications WHERE title LIKE '客户代表%' ORDER BY user_id"
        )
        self.assertEqual(
            {item["user_id"] for item in guest_notifications},
            {user["id"], reviewer["id"]},
        )
        self.assertEqual(self.database.quick_check(), "ok")

    def test_productivity_spaces_artifacts_and_reversible_agent(self) -> None:
        first_path = self.library_path / "meeting-notes.txt"
        second_path = self.library_path / "budget.csv"
        first_path.write_text("会议确定下周完成产品方案。", encoding="utf-8")
        second_path.write_text("item,amount\nprototype,1200", encoding="utf-8")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        files = self.database.fetchall("SELECT * FROM files ORDER BY id")
        for file in files:
            self.database.execute(
                """INSERT INTO content_chunks(file_id, chunk_index, content, source_label)
                   VALUES (?, 0, ?, '正文')""",
                (file["id"], Path(file["path"]).read_text(encoding="utf-8")),
            )
        user = self.database.create_user("productivity-owner", "生产力用户", "hash", "owner", [])
        configured = replace(
            self.local_settings,
            upload_root=Path(self.temp.name) / "uploads",
            ingest_root=Path(self.temp.name) / "uploads" / "inbox",
        )
        service = ProductivityService(self.database, configured, ArtifactAI())
        space = service.create_space("产品发布", "项目资料", user["id"])
        self.assertEqual(service.add_space_files(space["id"], [files[0]["id"]], user["id"]), 1)
        self.assertEqual(len(service.space_files(space["id"])), 1)

        artifact = service.create_artifact("发布简报", "brief", user["id"], space_id=space["id"])
        version = service.generate_artifact_version(
            artifact["id"], "整理决策和待办", [files[0]["id"]], user["id"]
        )
        self.assertEqual(version["version_number"], 1)
        self.assertTrue(Path(version["file_path"]).is_file())
        self.assertIn("[1]", Path(version["file_path"]).read_text(encoding="utf-8"))

        run = service.create_agent_run(
            user["id"],
            "整理会议材料",
            [
                {"type": "tag", "tags": ["待办"]},
                {"type": "copy_to_output", "target_folder": "发布包"},
            ],
            [files[0]["id"]],
        )
        with self.assertRaisesRegex(ValueError, "确认文本不匹配"):
            service.approve_agent_run(run["id"], user["id"], "执行")
        service.approve_agent_run(run["id"], user["id"], run["confirmation"])
        completed = service.execute_agent_run(run["id"])
        copied_path = Path(completed["actions"][1]["result"]["copied"][0]["path"])
        self.assertEqual(completed["status"], "completed")
        self.assertTrue(copied_path.is_file())
        self.assertEqual(self.database.file_tag_names(user["id"], files[0]["id"]), ["待办"])
        undone = service.undo_agent_run(run["id"], user["id"])
        self.assertEqual(undone["status"], "undone")
        self.assertFalse(copied_path.exists())
        self.assertEqual(self.database.file_tag_names(user["id"], files[0]["id"]), [])
        with self.assertRaisesRegex(ValueError, "不支持的 Agent 动作"):
            service.create_agent_run(
                user["id"], "运行命令", [{"type": "shell", "command": "rm -rf /"}], [],
            )

    def test_productivity_file_arrival_automation(self) -> None:
        document = self.library_path / "incoming.md"
        document.write_text("自动化测试资料", encoding="utf-8")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        file = self.database.fetchone("SELECT * FROM files WHERE name = ?", (document.name,))
        user = self.database.create_user(
            "automation-owner", "自动化用户", "hash", "owner", [self.library["id"]]
        )
        configured = replace(
            self.local_settings,
            upload_root=Path(self.temp.name) / "uploads",
            ingest_root=Path(self.temp.name) / "uploads" / "inbox",
        )
        service = ProductivityService(self.database, configured, ArtifactAI())
        space = service.create_space("自动入库", "", user["id"])
        workflow = service.create_workflow(
            user["id"], "文档自动归档", "", "file_arrived", {},
            [{"field": "kind", "value": "document"}],
            [{"type": "add_to_space", "space_id": space["id"]}], True,
        )
        run_ids = service.create_file_arrival_runs([file["id"]])
        self.assertEqual(len(run_ids), 1)
        result = service.execute_automation_run(run_ids[0])
        self.assertEqual(result["status"], "completed")
        self.assertEqual([item["id"] for item in service.space_files(space["id"])], [file["id"]])
        self.assertTrue(service.workflow(workflow["id"], user["id"])["last_run_at"])

        resumed_run_id = service.create_automation_run(workflow["id"], [file["id"]], "manual")
        resumed_agent = service.create_agent_run(
            user["id"], "恢复中的自动化",
            [{"type": "add_to_space", "space_id": space["id"]}], [file["id"]],
        )
        self.database.execute(
            "UPDATE agent_runs SET status = 'approved', approved_at = ? WHERE id = ?",
            (datetime.now(timezone.utc).isoformat(timespec="seconds"), resumed_agent["id"]),
        )
        self.database.execute(
            "UPDATE automation_runs SET status = 'running', result_json = ? WHERE id = ?",
            (json.dumps({"agent_run_id": resumed_agent["id"]}), resumed_run_id),
        )
        resumed = service.execute_automation_run(resumed_run_id)
        self.assertEqual(resumed["agent_run_id"], resumed_agent["id"])
        self.assertEqual(resumed["status"], "completed")

    def test_productivity_agent_undo_guards_and_artifact_cleanup(self) -> None:
        document = self.library_path / "source.txt"
        document.write_text("需要生成总结的本地资料", encoding="utf-8")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        file = self.database.fetchone("SELECT * FROM files WHERE name = ?", (document.name,))
        self.database.execute(
            "INSERT INTO content_chunks(file_id, chunk_index, content, source_label) VALUES (?, 0, ?, '正文')",
            (file["id"], "需要生成总结的本地资料"),
        )
        user = self.database.create_user("undo-owner", "撤销测试", "hash", "owner", [])
        configured = replace(
            self.local_settings,
            upload_root=Path(self.temp.name) / "uploads",
            ingest_root=Path(self.temp.name) / "uploads" / "inbox",
        )
        service = ProductivityService(self.database, configured, ArtifactAI())

        copy_run = service.create_agent_run(
            user["id"], "复制资料", [{"type": "copy_to_output", "target_folder": "交付"}], [file["id"]]
        )
        service.approve_agent_run(copy_run["id"], user["id"], copy_run["confirmation"])
        copied = service.execute_agent_run(copy_run["id"])
        copied_path = Path(copied["actions"][0]["result"]["copied"][0]["path"])
        copied_path.write_text("用户已经修改成果", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "成果文件已变化"):
            service.undo_agent_run(copy_run["id"], user["id"])
        self.assertTrue(copied_path.is_file())

        tag_run = service.create_agent_run(
            user["id"], "添加标签", [{"type": "tag", "tags": ["AI整理"]}], [file["id"]]
        )
        service.approve_agent_run(tag_run["id"], user["id"], tag_run["confirmation"])
        service.execute_agent_run(tag_run["id"])
        self.database.set_file_tags(user["id"], file["id"], ["AI整理", "人工补充"])
        with self.assertRaisesRegex(ValueError, "标签已变化"):
            service.undo_agent_run(tag_run["id"], user["id"])
        self.assertEqual(
            self.database.file_tag_names(user["id"], file["id"]), ["AI整理", "人工补充"]
        )

        artifact_run = service.create_agent_run(
            user["id"],
            "生成总结",
            [{
                "type": "generate_artifact",
                "title": "资料总结",
                "artifact_type": "summary",
                "prompt": "提炼重点",
            }],
            [file["id"]],
        )
        service.approve_agent_run(artifact_run["id"], user["id"], artifact_run["confirmation"])
        generated = service.execute_agent_run(artifact_run["id"])
        artifact_id = generated["actions"][0]["result"]["artifact_id"]
        version_path = Path(
            self.database.fetchone(
                "SELECT file_path FROM artifact_versions WHERE artifact_id = ?", (artifact_id,)
            )["file_path"]
        )
        self.assertTrue(version_path.is_file())
        original_content = version_path.read_text(encoding="utf-8")
        version_path.write_text("用户修改后的成果", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "成果文件已变化"):
            service.undo_agent_run(artifact_run["id"], user["id"])
        version_path.write_text(original_content, encoding="utf-8")
        service.undo_agent_run(artifact_run["id"], user["id"])
        self.assertFalse(version_path.exists())
        self.assertIsNone(self.database.fetchone("SELECT id FROM artifacts WHERE id = ?", (artifact_id,)))

        failing_ai = Mock()
        failing_ai.generate_artifact.side_effect = RuntimeError("模型暂时不可用")
        failing_service = ProductivityService(self.database, configured, failing_ai)
        failed_run = failing_service.create_agent_run(
            user["id"],
            "失败成果不留孤儿记录",
            [{"type": "generate_artifact", "title": "失败成果", "artifact_type": "summary"}],
            [file["id"]],
        )
        failing_service.approve_agent_run(
            failed_run["id"], user["id"], failed_run["confirmation"]
        )
        with self.assertRaisesRegex(RuntimeError, "模型暂时不可用"):
            failing_service.execute_agent_run(failed_run["id"])
        self.assertIsNone(self.database.fetchone("SELECT id FROM artifacts WHERE title = '失败成果'"))
        failed_action = self.database.fetchone(
            "SELECT status, error FROM agent_actions WHERE run_id = ?", (failed_run["id"],)
        )
        self.assertEqual(failed_action["status"], "failed")
        self.assertIn("模型暂时不可用", failed_action["error"])

    def test_productivity_automation_safety_and_schedule_deduplication(self) -> None:
        configured = replace(
            self.local_settings,
            upload_root=Path(self.temp.name) / "uploads",
            ingest_root=Path(self.temp.name) / "uploads" / "inbox",
        )
        user = self.database.create_user("schedule-owner", "计划任务", "hash", "owner", [])
        service = ProductivityService(self.database, configured, ArtifactAI())
        output_document = service.output_root / "generated.md"
        output_document.write_text("这是工作成果，不应再次触发自动化", encoding="utf-8")
        output_library = self.database.create_library("成果目录", str(service.output_root))
        scan_library(self.database, output_library, lambda *_: None, lambda: False)
        output_file = self.database.fetchone("SELECT * FROM files WHERE path = ?", (str(output_document),))
        service.create_workflow(
            user["id"], "新文件标记", "", "file_arrived", {}, [],
            [{"type": "tag", "tags": ["新文件"]}], True,
        )
        self.assertEqual(service.create_file_arrival_runs([output_file["id"]]), [])

        with self.assertRaisesRegex(ValueError, "必须指定项目或知识空间"):
            service.create_workflow(
                user["id"], "无范围定时任务", "", "schedule", {"hour": 8, "minute": 0}, [],
                [{"type": "tag", "tags": ["每日"]}], True,
            )
        space = service.create_space("每日范围", "", user["id"])
        workflow = service.create_workflow(
            user["id"], "每日任务", "", "schedule", {"hour": 8, "minute": 30}, [],
            [{"type": "tag", "tags": ["每日"]}], True, space_id=space["id"],
        )
        due = datetime(2026, 8, 12, 8, 30).astimezone()
        self.assertEqual(len(service.create_due_schedule_runs(due)), 1)
        self.assertEqual(service.create_due_schedule_runs(due), [])
        agent = service.create_agent_run(
            user["id"], "停用后不得执行", [{"type": "tag", "tags": ["禁止"]}], [output_file["id"]]
        )
        service.approve_agent_run(agent["id"], user["id"], agent["confirmation"])
        self.database.execute("UPDATE users SET enabled = 0 WHERE id = ?", (user["id"],))
        with self.assertRaisesRegex(PermissionError, "用户已停用"):
            service.execute_agent_run(agent["id"])
        self.assertEqual(service.agent_run(agent["id"], user["id"])["status"], "failed")
        next_day = datetime(2026, 8, 13, 8, 30).astimezone()
        self.assertEqual(service.create_due_schedule_runs(next_day), [])
        self.assertEqual(service.workflow(workflow["id"], user["id"])["last_trigger_key"], due.strftime("%Y-%m-%dT%H:%M"))

    def test_project_owner_role_invariant_and_migration_repair(self) -> None:
        owner = self.database.create_user("role-owner", "项目所有者", "hash", "owner", [])
        reviewer = self.database.create_user("role-reviewer", "项目成员", "hash", "member", [])
        workspace = WorkspaceService(self.database)
        project = workspace.create_project("权限项目", "", "#7c8cff", owner["id"])
        workspace.set_member(project["id"], reviewer["id"], "reviewer")

        with self.assertRaisesRegex(ValueError, "不能修改项目所有者"):
            workspace.set_member(project["id"], owner["id"], "manager")
        with self.assertRaisesRegex(ValueError, "不能通过成员角色转移"):
            workspace.set_member(project["id"], reviewer["id"], "owner")

        self.database.execute(
            "UPDATE project_members SET role = 'manager' WHERE project_id = ? AND user_id = ?",
            (project["id"], owner["id"]),
        )
        self.database.execute(
            "UPDATE project_members SET role = 'owner' WHERE project_id = ? AND user_id = ?",
            (project["id"], reviewer["id"]),
        )
        self.database.initialize()
        roles = {
            item["id"]: item["role"]
            for item in workspace.list_members(project["id"])
        }
        self.assertEqual(roles[owner["id"]], "owner")
        self.assertEqual(roles[reviewer["id"]], "manager")
        self.assertEqual(workspace.access_role(project["id"], owner["id"]), "owner")

    def test_backup_is_verified_and_owner_only(self) -> None:
        destination = Path(self.temp.name) / "backups" / "verified.db"
        self.database.backup(destination)
        marker = destination.with_suffix(".db.verified")
        self.assertEqual(destination.stat().st_mode & 0o077, 0)
        self.assertEqual(destination.parent.stat().st_mode & 0o077, 0)
        self.assertEqual(marker.stat().st_mode & 0o077, 0)
        self.assertEqual(Database.verify_backup(destination), "ok")
        self.assertIn('"quick_check": "ok"', marker.read_text(encoding="utf-8"))

        corrupt = destination.with_name("corrupt.db")
        corrupt.write_bytes(b"not a sqlite database")
        with self.assertRaises(Exception):
            Database.verify_backup(corrupt)

    def test_backup_survives_nas_acl_rejecting_directory_chmod(self) -> None:
        destination = Path(self.temp.name) / "acl-backups" / "verified.db"
        real_chmod = os.chmod

        def chmod_with_nas_acl(path: os.PathLike[str] | str, mode: int) -> None:
            if Path(path) == destination.parent:
                raise PermissionError("NAS ACL rejects directory chmod")
            real_chmod(path, mode)

        with patch("app.database.os.chmod", side_effect=chmod_with_nas_acl):
            self.database.backup(destination)

        self.assertEqual(Database.verify_backup(destination), "ok")
        self.assertEqual(destination.stat().st_mode & 0o077, 0)

    def test_lut_preview_is_tracked_without_modifying_source(self) -> None:
        image_path = self.library_path / "look-source.jpg"
        lut_path = self.library_path / "cinema.cube"
        Image.new("RGB", (640, 360), "#557799").save(image_path)
        lut_path.write_text(
            'TITLE "Identity"\nLUT_3D_SIZE 2\n0 0 0\n0 0 1\n0 1 0\n0 1 1\n1 0 0\n1 0 1\n1 1 0\n1 1 1\n',
            encoding="utf-8",
        )
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        image = self.database.fetchone("SELECT * FROM files WHERE name = ?", (image_path.name,))
        lut = self.database.fetchone("SELECT * FROM files WHERE name = ?", (lut_path.name,))
        user = self.database.create_user("look-owner", "调色用户", "hash", "owner", [])
        workspace = WorkspaceService(self.database)
        project = workspace.create_project("调色项目", "", "#7c8cff", user["id"])
        asset = workspace.create_asset(project["id"], image, None, "调色素材", user["id"])
        version_id = asset["versions"][0]["id"]

        def fake_run(command, timeout=7200):
            Path(command[-1]).write_bytes(b"preview")

        with (
            patch("app.services.proxy.shutil.which", return_value="/usr/bin/ffmpeg"),
            patch("app.services.proxy._run", side_effect=fake_run),
        ):
            result = generate_look_preview(
                self.database,
                self.local_settings,
                version_id,
                lut["id"],
                lambda *_: None,
                lambda: False,
            )
        version = workspace.version(version_id)
        self.assertEqual(version["look_status"], "ready")
        self.assertEqual(version["look_name"], lut_path.name)
        self.assertTrue(Path(result["look_path"]).is_file())
        self.assertTrue(image_path.is_file())

    def test_replaced_audio_invalidates_linked_versions_and_obsolete_workers(self) -> None:
        source = self.library_path / "reference.wma"
        source.write_bytes(b"first")
        def scan():
            scan_library(self.database, self.library, lambda *_: None, lambda: False)

        scan()
        file = self.database.fetchone("SELECT * FROM files WHERE name=?", (source.name,))
        owner = self.database.create_user("audio-owner", "QA", "hash", "owner", [])
        workspace = WorkspaceService(self.database)
        project = workspace.create_project("Audio", "", "#7c8cff", owner["id"])
        versions = [
            workspace.create_asset(project["id"], file, None, title, owner["id"])["versions"][0]["id"]
            for title in ("A", "B")
        ]
        for version_id in versions:
            self.database.execute(
                "UPDATE asset_versions SET proxy_status='ready', proxy_path='old.m4a', waveform_path='old.png' WHERE id=?",
                (version_id,),
            )
        scan()
        self.assertTrue(all(workspace.version(v)["proxy_status"] == "ready" for v in versions))
        old_revision = f"{file['size']}:{file['mtime_ns']}"

        def replace_during_render(original, output):
            source.write_bytes(b"other")
            new_ns = file["mtime_ns"] + 2_000_000_000
            os.utime(source, ns=(new_ns, new_ns))
            scan()
            output.write_bytes(b"stale")

        with (
            patch("app.services.proxy.shutil.which", return_value="ffmpeg"),
            patch("app.services.proxy._render_audio_proxy", side_effect=replace_during_render),
            patch("app.services.proxy._run"),
            self.assertRaises(ValueError),
        ):
            generate_proxy(self.database, self.local_settings, versions[0], lambda *_: None, lambda: False, old_revision)
        for version_id in versions:
            row = workspace.version(version_id)
            self.assertEqual((row["proxy_status"], row["proxy_path"], row["waveform_path"]), ("not_requested", "", ""))
        with self.assertRaisesRegex(ValueError, "原文件已更新"):
            generate_proxy(self.database, self.local_settings, versions[0], lambda *_: None, lambda: False, old_revision)
        self.assertFalse(list(self.local_settings.cache_dir.rglob("proxy.m4a")))

    def test_short_video_proxy_generates_horizontal_filmstrip(self) -> None:
        video_path = self.library_path / "short-review.mp4"
        video_path.write_bytes(b"video fixture")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        file = self.database.fetchone("SELECT * FROM files WHERE name = ?", (video_path.name,))
        self.database.execute(
            "UPDATE files SET duration = ?, mime_type = ? WHERE id = ?",
            (4.35, "video/mp4", file["id"]),
        )
        file = self.database.get_file(file["id"])
        user = self.database.create_user("proxy-owner", "代理用户", "hash", "owner", [])
        workspace = WorkspaceService(self.database)
        project = workspace.create_project("代理项目", "", "#7c8cff", user["id"])
        asset = workspace.create_asset(project["id"], file, None, "短视频", user["id"])
        version_id = asset["versions"][0]["id"]
        commands = []

        def fake_run(command, timeout=7200):
            commands.append(command)
            Path(command[-1]).write_bytes(b"preview")

        with (
            patch("app.services.proxy.shutil.which", return_value="/usr/bin/ffmpeg"),
            patch("app.services.proxy._run", side_effect=fake_run),
        ):
            result = generate_proxy(
                self.database,
                self.local_settings,
                version_id,
                lambda *_: None,
                lambda: False,
            )
        self.assertTrue(Path(result["filmstrip_path"]).is_file())
        filmstrip_command = next(command for command in commands if command[-1].endswith("filmstrip.jpg"))
        self.assertIn("tile=5x1", next(value for value in filmstrip_command if "tile=" in value))


class APITests(unittest.TestCase):
    def test_slow_image_preview_keeps_other_async_requests_responsive(self) -> None:
        from app import main as backend
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "sample.eip"
            source.write_bytes(b"fixture")
            row = {"id": 1, "path": str(source), "name": source.name, "kind": "image"}

            async def scenario():
                for endpoint in ("file", "version"):
                    released = threading.Event()

                    def slow_preview(*args, **kwargs):
                        # A second coroutine must run before decoding completes.
                        self.assertTrue(released.wait(2), "Preview blocked the event loop")
                        return Path(directory) / "preview.jpg"

                    async def concurrent_request():
                        await asyncio.sleep(.02)
                        released.set()

                    with patch.object(backend, "_visible_file", return_value=row), \
                            patch.object(backend, "_version_context", return_value=({"file_id": 1, "kind": "image"}, {}, {})), \
                            patch.object(backend.state.database, "get_file", return_value=row), \
                            patch.object(backend, "_workspace_ticket", return_value="/test-preview"), \
                            patch.object(backend, "_cached_thumbnail", side_effect=slow_preview):
                        call = backend.media_ticket(1, {}) if endpoint == "file" else backend.asset_version_ticket(1, {}, variant="best")
                        result, _ = await asyncio.gather(call, concurrent_request())
                        self.assertEqual(result.get("preview_url", result.get("url")), "/test-preview")

            asyncio.run(scenario())

    @classmethod
    def setUpClass(cls) -> None:
        cls.client_context = TestClient(app)
        cls.client = cls.client_context.__enter__()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client_context.__exit__(None, None, None)

    def tearDown(self) -> None:
        # 匿名 owner 兜底只在 users 表为空时生效，每个用例结束后清掉测试账号避免相互影响
        state.database.execute("DELETE FROM users")

    def test_access_check_is_anonymous_and_preserves_security_headers(self) -> None:
        with patch('app.main.settings', replace(settings, api_token='private-test-token')):
            response = self.client.get('/access-check')
            self.assertEqual(response.status_code, 200)
            self.assertIn('检查客户访问地址', response.text)
            self.assertNotIn('private-test-token', response.text)
            self.assertEqual(response.headers['Cache-Control'], 'no-store')
            self.assertEqual(response.headers['Referrer-Policy'], 'no-referrer')
            self.assertIn("connect-src 'self'", response.headers['Content-Security-Policy'])
            self.assertEqual(self.client.get('/api/branding/workspace').status_code, 401)
            self.assertEqual(self.client.get('/api/health').status_code, 200)
            self.assertEqual(self.client.get('/assets/access-check.js').status_code, 200)

    def test_customer_brush_coordinates_and_permission_boundaries(self) -> None:
        folder = SCAN_ROOT / f"drawing-contract-{time.time_ns()}"
        folder.mkdir()
        Image.new("RGB", (32, 24), "blue").save(folder / "image.png")
        library = state.database.create_library("画笔坐标", str(folder))
        scan_library(state.database, library, lambda *_: None, lambda: False)
        file = state.database.fetchone("SELECT * FROM files WHERE library_id=?", (library["id"],))
        project = state.workspaces.create_project("画笔协作", "", "#7c8cff", None)
        asset = state.workspaces.create_asset(project["id"], file, None, file["name"], None)
        share, token = state.workspaces.create_share(project["id"], asset["id"], "客户", "", None, False, True, False, "", "", None)
        stroke = {"space": "media", "color": "#ffcc57", "points": [{"x": .2, "y": .3}, {"x": .5, "y": .6}]}
        payload = {"asset_id": asset["id"], "version_id": asset["cover_version_id"], "guest_name": "客户", "body": "画笔意见", "drawing": [stroke]}
        route = f"/api/public/shares/{token}/comments"
        result = self.client.post(route, json=payload)
        self.assertEqual(result.status_code, 201)
        self.assertEqual(result.json()["drawing"], [stroke])
        self.assertEqual(result.json()["comment_type"], "drawing")
        self.assertEqual(result.json()["visibility"], "external")
        for bad in [stroke | {"color": "url(https://example.test/paint)"}, stroke | {"points": [{"x": 2, "y": 0}, {"x": 0, "y": 0}]}, stroke | {"points": stroke["points"] * 251}]:
            self.assertEqual(self.client.post(route, json=payload | {"drawing": [bad]}).status_code, 422)
        self.client.put(f"/api/shares/{share['id']}/enabled?enabled=false")
        self.assertEqual(self.client.post(route, json=payload).status_code, 404)
        state.workspaces.delete_project(project["id"])

    def test_font_and_tiff_previews_work_in_library_project_and_revocable_share(self) -> None:
        from fontTools.fontBuilder import FontBuilder
        from fontTools.pens.ttGlyphPen import TTGlyphPen
        folder = SCAN_ROOT / f"preview-formats-{time.time_ns()}"
        folder.mkdir()
        builder = FontBuilder(1000, isTTF=True)
        builder.setupGlyphOrder([".notdef", "A"])
        builder.setupCharacterMap({65: "A"})
        glyphs = {}
        for name in [".notdef", "A"]:
            pen = TTGlyphPen(None)
            pen.moveTo((0, 0)); pen.lineTo((250, 700)); pen.lineTo((500, 0)); pen.closePath()
            glyphs[name] = pen.glyph()
        builder.setupGlyf(glyphs)
        builder.setupHorizontalMetrics({name: (600, 0) for name in glyphs})
        builder.setupHorizontalHeader(ascent=800, descent=-200)
        builder.setupNameTable({"familyName": "QA", "styleName": "Regular", "fullName": "QA", "psName": "QA"})
        builder.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200)
        builder.setupPost(); builder.save(folder / "font.ttf")
        Image.new("RGB", (32, 24), "red").save(folder / "image.tif")
        library = state.database.create_library("图片与字体入口", str(folder))
        scan_library(state.database, library, lambda *_: None, lambda: False)
        project = state.workspaces.create_project("格式预览", "", "#7c8cff", None)
        for file in state.database.fetchall("SELECT * FROM files WHERE library_id=?", (library["id"],)):
            asset = state.workspaces.create_asset(project["id"], file, None, file["name"], None)
            library_ticket = self.client.post(f"/api/files/{file['id']}/ticket").json()
            version_ticket = self.client.post(f"/api/asset-versions/{asset['cover_version_id']}/ticket").json()
            self.assertEqual(version_ticket["variant"], "design")
            for url in [library_ticket["preview_url"], version_ticket["url"]]:
                response = self.client.get(url)
                self.assertEqual(response.headers["content-type"], "image/jpeg")
                self.assertGreater(Image.open(io.BytesIO(response.content)).width, 0)
            share, token = state.workspaces.create_share(
                project["id"], asset["id"], "预览", "", None, False, False, False, "", "", None,
            )
            public = self.client.post(f"/api/public/shares/{token}", json={}).json()
            version = public["assets"][0]["versions"][0]
            self.assertFalse(version.get("download_url"))
            response = self.client.get(version["media_url"])
            self.assertEqual(response.headers["content-type"], "image/jpeg")
            self.client.put(f"/api/shares/{share['id']}/enabled?enabled=false")
            self.assertEqual(self.client.get(version["media_url"]).status_code, 403)
        state.workspaces.delete_project(project["id"])

    def test_ts_rescan_preserves_version_and_separates_text_from_video(self) -> None:
        folder = SCAN_ROOT / f"dual-ts-{time.time_ns()}"
        folder.mkdir()
        source = folder / "review.ts"
        transport = (b"\x47\x40\x00\x10" + b"\xff" * 184) * 6
        source.write_bytes(transport)
        library = state.database.create_library("TS", str(folder))

        def scan():
            scan_library(state.database, library, lambda *_: None, lambda: False)
            return state.database.fetchone("SELECT * FROM files WHERE path=?", (str(source.resolve()),))

        file = scan()
        project = state.workspaces.create_project("TS review", "", "#000000", None)
        self.addCleanup(state.workspaces.delete_project, project["id"])
        asset = state.workspaces.create_asset(project["id"], file, None, "TS", None)
        version_id = asset["cover_version_id"]
        self.assertEqual(state.workspaces.version(version_id)["kind"], "video")
        state.database.execute("UPDATE files SET mime_type='application/legacy' WHERE id=?", (file["id"],))
        state.database.execute(
            "UPDATE asset_versions SET mime_type='application/legacy', proxy_status='ready', proxy_path='/old' WHERE id=?",
            (version_id,),
        )
        self.assertEqual(scan()["mime_type"], "video/mp2t")
        unchanged = state.workspaces.version(version_id)
        self.assertEqual((unchanged["mime_type"], unchanged["proxy_status"], unchanged["proxy_path"]),
                         ("video/mp2t", "ready", "/old"))
        source.write_text("export const title = '开场字幕';", encoding="utf-8")
        self.assertEqual(scan()["id"], file["id"])
        self.assertEqual(state.workspaces.version(version_id)["kind"], "document")
        share, token = state.workspaces.create_share(
            project["id"], asset["id"], "审阅", "", None, False, False, False, "", "", None,
        )
        media = self.client.post(f"/api/public/shares/{token}", json={}).json()["assets"][0]["versions"][0]
        self.assertEqual(media["preview_format"], "text")
        self.assertFalse(media["download_url"])
        preview = self.client.get(media["media_url"])
        self.assertTrue(preview.headers["content-type"].startswith("text/plain"))
        self.assertEqual(preview.text, source.read_text(encoding="utf-8"))
        source.write_bytes(transport)
        self.assertEqual(self.client.get(media["media_url"]).status_code, 409)
        self.assertEqual(scan()["id"], file["id"])
        self.assertEqual(state.workspaces.version(version_id)["kind"], "video")
        self.client.put(f"/api/shares/{share['id']}/enabled?enabled=false")
        self.assertEqual(self.client.get(media["media_url"]).status_code, 403)

    def test_uploaded_utf16_source_original_and_watermarked_share(self) -> None:
        text = "export const title = '现场字幕';"
        original = text.encode("utf-16")
        upload = self.client.post("/api/uploads", content=original, headers={"X-Filename": "camera-notes.ts"})
        self.assertEqual(upload.status_code, 201)
        file = state.database.get_file(upload.json()["file"]["id"])
        self.assertEqual((file["kind"], file["mime_type"]), ("document", "text/plain"))
        project = state.workspaces.create_project("文本交付", "", "#000000", None)
        self.addCleanup(state.workspaces.delete_project, project["id"])
        asset = state.workspaces.create_asset(project["id"], file, None, "拍摄说明", None)
        for protected in (False, True):
            with self.subTest(file_watermark=protected):
                share = self.client.post(f"/api/projects/{project['id']}/shares", json={
                    "name": "审阅", "asset_id": asset["id"], "can_download": True,
                    "file_watermark": protected, "watermark_text": "REVIEW",
                })
                self.assertEqual(share.status_code, 201)
                payload = self.client.post(f"/api/public/shares/{share.json()['token']}", json={}).json()
                version = payload["assets"][0]["versions"][0]
                if protected:
                    self.assertEqual((version["watermark_status"], version["media_url"], version["download_url"]),
                                     ("unavailable", "", ""))
                else:
                    self.assertEqual(version["preview_format"], "text")
                    self.assertEqual(self.client.get(version["media_url"]).text, text)
                    downloaded = self.client.get(version["download_url"])
                    self.assertEqual(downloaded.content, original)
                    self.assertIn("attachment", downloaded.headers["content-disposition"])

    def test_vcd_rescan_preserves_asset_and_invalidates_changed_video(self) -> None:
        folder = SCAN_ROOT / f"vcd-{time.time_ns()}"
        folder.mkdir()
        source = folder / "track.DAT"
        source.write_bytes(b"generic data")
        library = state.database.create_library("VCD", str(folder))
        def scan():
            scan_library(state.database, library, lambda *_: None, lambda: False)
            return state.database.fetchone("SELECT * FROM files WHERE path=?", (str(source.resolve()),))
        file = scan()
        self.assertEqual(file["kind"], "other")
        project = state.workspaces.create_project("VCD", "", "#7c8cff", None)
        asset = state.workspaces.create_asset(project["id"], file, None, "留存标题", None)
        version_id = asset["cover_version_id"]
        source.write_bytes(bytes.fromhex("000001ba") + bytes(24) + bytes.fromhex("000001b316012013"))
        found = scan()
        self.assertEqual((found["id"], found["kind"], found["mime_type"]), (file["id"], "video", "video/mpeg"))
        self.assertEqual(state.workspaces.version(version_id)["kind"], "video")
        state.database.execute("UPDATE asset_versions SET proxy_path='/old', notes='原有备注' WHERE id=?", (version_id,))
        source.write_bytes(b"RIFF" + bytes(4) + b"CDXA" + bytes(32))
        self.assertEqual(scan()["kind"], "other")
        version = state.workspaces.version(version_id)
        self.assertEqual((version["kind"], version["proxy_path"], version["notes"]), ("other", "", "原有备注"))
        state.workspaces.delete_project(project["id"])

    def test_playback_scopes_tasks_checks_visibility_and_rejects_stale_tickets(self):
        from app.services.proxy import library_proxy_path, low_bitrate_path
        folder = SCAN_ROOT / f"quality-{time.time_ns()}"
        folder.mkdir()
        source = folder / "sample.mp4"
        source.write_bytes(b"quality fixture")
        library = state.database.create_library("播放测试", str(folder))
        scan_library(state.database, library, lambda *_: None, lambda: False)
        file = state.database.fetchone("SELECT * FROM files WHERE library_id=?", (library["id"],))
        project = state.workspaces.create_project("测试画质", "", "#7c8cff", None)
        asset = state.workspaces.create_asset(project["id"], file, None, file["name"], None)
        origin = f"/api/files/{file['id']}"
        version = f"/api/asset-versions/{asset['cover_version_id']}"
        revision = self.client.post(version + "/ticket").json()["playback_revision"]
        query = f"?revision={revision}"
        url = origin + "/playback/480p" + query
        alt = version + "/playback/480p" + query
        with patch.object(state.tasks, "_enqueue", new=AsyncMock()) as enqueue:
            self.assertEqual(self.client.post(url).json()["status"], "error")
            self.assertEqual(self.client.post(url.replace("480p", "8k")).status_code, 400)
            self.assertEqual(enqueue.await_count, 0)
            for route in (url, alt, url.replace("480p", "720p"), url.replace("480p", "1080p")):
                self.assertEqual(self.client.post(route + "&prepare=true").json()["status"], "processing")
            self.assertEqual(enqueue.await_count, 3)
            for call in enqueue.await_args_list:
                state.database.execute("UPDATE tasks SET status='failed' WHERE id=?", (call.args[2],))
            self.assertEqual(self.client.post(alt).json()["status"], "error")
            self.assertEqual(enqueue.await_count, 3)
            self.client.post(url + "&prepare=true")
            self.assertEqual(enqueue.await_count, 4)
            state.database.execute("UPDATE tasks SET status='cancelled' WHERE id=?", (enqueue.await_args.args[2],))
        base = library_proxy_path(settings, file, f"{file['size']}:{file['mtime_ns']}")
        base.parent.mkdir(parents=True, exist_ok=True)
        low_bitrate_path(base, "480p").write_bytes(b"proxy")
        for route in (url, alt):
            ticket = self.client.post(route).json()
            self.assertEqual(self.client.get(ticket["url"]).content, b"proxy")
        with patch("app.main._allowed_library", return_value=False):
            self.assertEqual(self.client.post(url).status_code, 404)
            self.assertEqual(self.client.post(alt).json()["status"], "ready")
        source.write_bytes(b"replacement")
        self.assertEqual(self.client.post(alt).status_code, 409)
        scan_library(state.database, library, lambda *_: None, lambda: False)
        self.assertEqual(self.client.post(url).status_code, 409)
        state.workspaces.delete_project(project["id"])

    def test_library_media_preview_reuses_revision_and_preserves_original(self) -> None:
        from app.services.proxy import library_proxy_path
        folder = SCAN_ROOT / f"library-preview-{time.time_ns()}"
        folder.mkdir()
        source = folder / "clip.aiff"
        source.write_bytes(b"audio queue fixture")
        library = state.database.create_library("资料库音视频", str(folder))
        scan_library(state.database, library, lambda *_: None, lambda: False)
        file = state.database.fetchone("SELECT * FROM files WHERE path=?", (str(source.resolve()),))
        url = f"/api/files/{file['id']}/ticket"
        preview = url + "?prepare_media_preview=true"
        with patch.object(state.tasks, "_enqueue", new=AsyncMock()) as enqueue:
            self.assertNotIn("preview_status", self.client.post(url).json())
            for _ in range(2):
                self.assertEqual(self.client.post(preview).json()["preview_status"], "processing")
            self.assertEqual(enqueue.await_count, 1)
            state.database.execute("UPDATE tasks SET status='failed' WHERE id=?", (enqueue.await_args.args[2],))
            self.assertEqual(self.client.post(preview).json()["preview_status"], "error")
            path = library_proxy_path(settings, file, f"{file['size']}:{file['mtime_ns']}")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"cached listening copy")
            ticket = self.client.post(preview).json()
            self.assertEqual(self.client.get(ticket["preview_url"]).content, path.read_bytes())
            self.assertEqual(self.client.get(ticket["url"]).content, source.read_bytes())
            source.write_bytes(b"updated audio source")
            self.assertNotIn("preview_url", self.client.post(preview).json())
            scan_library(state.database, library, lambda *_: None, lambda: False)
            self.assertEqual(self.client.post(preview).json()["preview_status"], "processing")
            self.assertEqual(enqueue.await_count, 2)
            state.database.execute("UPDATE tasks SET status='cancelled' WHERE id=?", (enqueue.await_args.args[2],))

    def test_unsupported_audio_automatically_queues_one_shared_proxy(self) -> None:
        folder = SCAN_ROOT / f"audio-preview-{time.time_ns()}"
        folder.mkdir()
        (folder / "sound.aiff").write_bytes(b"synthetic audio for queue test")
        library = state.database.create_library("音频代理", str(folder))
        scan_library(state.database, library, lambda *_: None, lambda: False)
        file = state.database.fetchone("SELECT * FROM files WHERE library_id=?", (library["id"],))
        self.assertEqual(file["kind"], "audio")
        project = state.workspaces.create_project("音频入口", "", "#7c8cff", None)
        asset = state.workspaces.create_asset(project["id"], file, None, file["name"], None)
        _, token = state.workspaces.create_share(project["id"], asset["id"], "音频", "", None, False, False, False, "", "", None)
        with patch.object(state.tasks, "_enqueue", new=AsyncMock()) as enqueue:
            first = self.client.post(f"/api/asset-versions/{asset['cover_version_id']}/ticket?auto_prepare=true")
            self.assertEqual(first.json()["preview_status"], "processing")
            public = self.client.post(f"/api/public/shares/{token}", json={}).json()
            self.assertEqual(public["assets"][0]["versions"][0]["preview_status"], "processing")
            self.assertEqual(enqueue.await_count, 1)
            state.database.execute("UPDATE tasks SET status='cancelled' WHERE id=?", (enqueue.await_args.args[2],))
        state.workspaces.delete_project(project["id"])

    def test_design_layouts_share_one_queue_and_revocable_pdf_across_all_entries(self) -> None:
        from app.services.office_preview import office_pdf_path
        from reportlab.pdfgen.canvas import Canvas
        folder = SCAN_ROOT / f"design-layouts-{time.time_ns()}"
        folder.mkdir()
        for ext in ['cdr', 'idml', 'indd']:
            (folder / ('design.'+ext)).write_bytes(b'synthetic queue-only fixture')
        library = state.database.create_library("设计排版入口", str(folder))
        scan_library(state.database, library, lambda *_: None, lambda: False)
        project = state.workspaces.create_project("设计排版", "", "#7c8cff", None)
        for file in state.database.fetchall("SELECT * FROM files WHERE library_id=?", (library['id'],)):
            asset = state.workspaces.create_asset(project['id'], file, None, file['name'], None)
            share, token = state.workspaces.create_share(project['id'], asset['id'], '预览', '', None, False, False, False, '', '', None)
            library_url = f"/api/files/{file['id']}/ticket?include_document_preview=true"
            project_url = f"/api/asset-versions/{asset['cover_version_id']}/ticket?auto_prepare=true"
            public_url = f"/api/public/shares/{token}"
            with patch.object(state.tasks, '_enqueue', new=AsyncMock()) as enqueue:
                self.assertEqual(self.client.post(library_url).json()['preview_status'], 'processing')
                self.assertEqual(self.client.post(project_url).json()['preview_status'], 'processing')
                self.assertEqual(self.client.post(public_url,json={}).json()['assets'][0]['versions'][0]['preview_status'],'processing')
                self.assertEqual(enqueue.await_count,1)
                state.database.execute("UPDATE tasks SET status='cancelled' WHERE id=?", (enqueue.await_args.args[2],))
            target = office_pdf_path(settings, Path(file['path'])); target.parent.mkdir(parents=True,exist_ok=True)
            pdf = Canvas(str(target)); pdf.drawString(20,20,'API test fixture'); pdf.save()
            lib = self.client.post(library_url).json(); team = self.client.post(project_url).json()
            customer = self.client.post(public_url,json={}).json()['assets'][0]['versions'][0]
            self.assertFalse(customer.get('download_url'))
            for url in [lib['preview_url'],team['url'],customer['media_url']]:
                response = self.client.get(url)
                self.assertEqual(response.status_code,200)
                self.assertTrue(response.content.startswith(b'%PDF-'))
            self.client.put(f"/api/shares/{share['id']}/enabled?enabled=false")
            self.assertEqual(self.client.get(customer['media_url']).status_code,403)
        state.workspaces.delete_project(project['id'])

    def test_office_preview_is_shared_across_library_project_and_customer(self) -> None:
        folder = SCAN_ROOT / f"shared-office-{time.time_ns()}"
        folder.mkdir()
        source = folder / "draft.docx"
        source.write_bytes(b"broken Office fixture")
        library = state.database.create_library("Office 入口复用", str(folder))
        scan_library(state.database, library, lambda *_: None, lambda: False)
        file = state.database.fetchone("SELECT * FROM files WHERE path=?", (str(source.resolve()),))
        project = state.workspaces.create_project("预览复用", "", "#7c8cff", None)
        asset = state.workspaces.create_asset(project["id"], file, None, source.name, None)
        _, token = state.workspaces.create_share(
            project["id"], None, "客户预览", "", None, False, False, False, "", "", None,
        )
        library_url = f"/api/files/{file['id']}/ticket?include_document_preview=true"
        project_url = f"/api/asset-versions/{asset['cover_version_id']}/ticket?auto_prepare=true"
        public_url = f"/api/public/shares/{token}"
        with patch.object(state.tasks, "_enqueue", new=AsyncMock()) as enqueue:
            self.assertEqual(self.client.post(library_url).json()["preview_status"], "processing")
            self.assertEqual(self.client.post(project_url).json()["preview_status"], "processing")
            public = self.client.post(public_url, json={"access_code": ""}).json()
            self.assertEqual(public["assets"][0]["versions"][0]["preview_status"], "processing")
            self.assertEqual(enqueue.await_count, 1)
            task_id = enqueue.await_args.args[2]
            state.database.execute("UPDATE tasks SET status='failed' WHERE id=?", (task_id,))
            self.assertEqual(self.client.post(library_url).json()["preview_status"], "error")
            self.assertEqual(self.client.post(project_url).json()["preview_status"], "error")
            public = self.client.post(public_url, json={"access_code": ""}).json()
            self.assertEqual(public["assets"][0]["versions"][0]["preview_status"], "error")
            self.assertEqual(enqueue.await_count, 1)
            self.assertEqual(self.client.post(f"/api/tasks/{task_id}/retry").status_code, 202)
            self.assertEqual(self.client.post(project_url).json()["preview_status"], "processing")
            self.assertEqual(enqueue.await_count, 2)
            state.database.execute("UPDATE tasks SET status='failed' WHERE id=?", (task_id,))
            source.write_bytes(b"replacement Office fixture with changed size")
            self.assertEqual(self.client.post(project_url).json()["preview_status"], "processing")
            self.assertEqual(self.client.post(library_url).json()["preview_status"], "processing")
            self.assertEqual(enqueue.await_count, 3)
        state.workspaces.delete_project(project["id"])

    def test_automatic_office_preview_reuses_task_and_stops_retrying_errors(self) -> None:
        from app.services.office_preview import office_pdf_path
        folder = SCAN_ROOT / f"automatic-office-{time.time_ns()}"
        folder.mkdir()
        source = folder / "draft.docx"
        source.write_bytes(b"broken Office fixture")
        library = state.database.create_library("Office 自动预览", str(folder))
        scan_library(state.database, library, lambda *_: None, lambda: False)
        file = state.database.fetchone("SELECT * FROM files WHERE path=?", (str(source.resolve()),))
        project = state.workspaces.create_project("预览任务", "", "#7c8cff", None)
        asset = state.workspaces.create_asset(project["id"], file, None, source.name, None)
        url = f"/api/asset-versions/{asset['cover_version_id']}/ticket?auto_prepare=true"
        with patch.object(state.tasks, "_enqueue", new=AsyncMock()):
            first = self.client.post(url)
            self.assertEqual(first.status_code, 200)
            self.assertEqual(first.json()["preview_status"], "processing")
            second = self.client.post(url)
            self.assertEqual(second.json()["preview_status"], "processing")
            tasks = state.database.fetchall(
                "SELECT id FROM tasks WHERE type='office_preview' AND json_extract(payload_json,'$.version_id')=?",
                (asset["cover_version_id"],),
            )
            self.assertEqual(len(tasks), 1)
            state.database.execute("UPDATE tasks SET status='failed' WHERE id=?", (tasks[0]["id"],))
            failed = self.client.post(url)
            self.assertEqual(failed.json()["preview_status"], "error")
            self.assertEqual(state.database.fetchone(
                "SELECT count(*) c FROM tasks WHERE type='office_preview' AND json_extract(payload_json,'$.version_id')=?",
                (asset["cover_version_id"],),
            )["c"], 1)
        self.assertFalse(office_pdf_path(settings, source).exists())
        state.workspaces.delete_project(project["id"])

    def test_cloud_cache_controls_update_existing_share_and_retention(self) -> None:
        created = self.client.post("/api/projects", json={"name": "云缓存控制"})
        self.assertEqual(created.status_code, 201)
        project_id = created.json()["id"]
        share, _ = state.workspaces.create_share(
            project_id, None, "已分享", "", None, False, False, False, "", "", None,
            {"cloud_quality": "480p", "cloud_revision": "previous"},
        )
        cache = state.tasks.share_cloud_cache
        previous = cache.retention_days()
        try:
            with patch.object(cache, "purge", return_value=0):
                settings_response = self.client.put("/api/settings/cloud-cache", json={"idle_days": 7})
                self.assertEqual(settings_response.status_code, 200)
                self.assertEqual(settings_response.json()["idle_days"], 7)
                disabled = self.client.put(f"/api/shares/{share['id']}/cloud-cache", json={"quality": ""})
                self.assertEqual(disabled.status_code, 200)
            options = state.workspaces.share_options(share["id"])
            self.assertEqual(options["cloud_quality"], "")
            self.assertNotEqual(options["cloud_revision"], "previous")
            self.assertEqual(self.client.post(f"/api/shares/{share['id']}/cloud-cache").status_code, 409)
        finally:
            state.database.set_setting("share_cache_idle_days", previous)
            state.workspaces.delete_project(project_id)

    def test_health_and_static_frontend(self) -> None:
        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertTrue(health.json()["ok"])
        homepage = self.client.get("/")
        self.assertEqual(homepage.status_code, 200)
        self.assertIn("NAS AI Space", homepage.text)
        script = self.client.get("/assets/app.js")
        self.assertEqual(script.status_code, 200)
        self.assertNotIn("?token=", script.text)
        self.assertIn("authenticatedBlobUrl", script.text)
        self.assertIn("openFileViewer", script.text)
        self.assertIn("/ticket", script.text)
        self.assertIn("data-organizer-mode", homepage.text)
        self.assertIn("view-timeline", homepage.text)
        self.assertIn("indexBatchForm", homepage.text)
        self.assertIn("indexPolicyForm", homepage.text)
        self.assertIn("view-places", homepage.text)
        self.assertIn("view-events", homepage.text)
        self.assertIn("view-recycle", homepage.text)
        self.assertIn("createVectorSnapshot", homepage.text)
        self.assertIn("view-library", homepage.text)
        self.assertIn("view-albums", homepage.text)
        self.assertIn("saveSmartAlbum", homepage.text)
        self.assertIn("repairIndex", homepage.text)
        self.assertIn("bootstrapForm", homepage.text)
        self.assertIn('name="password_confirm"', homepage.text)
        self.assertIn("创建管理员", homepage.text)
        self.assertIn("onboardingPanel", homepage.text)
        self.assertIn("createSourceSetup()", script.text)
        self.assertNotIn("productivity-launcher", homepage.text)
        self.assertNotIn("onboarding-steps", homepage.text)
        for file in ("source-setup.css", "source-setup.js"):
            self.assertIn("/assets/" + file + "?v=", homepage.text)
            self.assertEqual(self.client.get("/assets/" + file).status_code, 200)
        self.assertIn("response.cookie_session", script.text)
        self.assertNotIn("if (!response.token)", script.text)
        self.assertNotIn("new URLSearchParams(location.search).get('token')", script.text)
        self.assertIn("searchParams.delete('token')", script.text)
        self.assertIn("auth_type === 'api_token'", script.text)
        self.assertIn("authReady", script.text)
        self.assertIn("publicMode", script.text)
        self.assertIn('value="owner" hidden', homepage.text)
        self.assertIn("thumbnailObserver", script.text)
        self.assertIn("conversation_id", script.text)
        self.assertIn("indexHealthMeta", homepage.text)
        self.assertIn("productionChecks", homepage.text)
        self.assertIn("checkIndexConsistency", homepage.text)
        self.assertIn("compactDatabase", homepage.text)
        self.assertIn("projectInboxButton", homepage.text)
        self.assertIn("lookModal", homepage.text)
        self.assertIn("view-knowledge", homepage.text)
        self.assertIn("view-agents", homepage.text)
        self.assertIn("view-automations", homepage.text)
        self.assertIn("view-artifacts", homepage.text)
        self.assertIn("本地 AI 生产力平台", homepage.text)
        self.assertIn("loadProductivityDashboard", script.text)
        model_viewer = self.client.get("/assets/model-viewer.js")
        self.assertEqual(model_viewer.status_code, 200)
        self.assertIn("mountModelViewer", model_viewer.text)
        self.assertIn("loadDashboard(true)", script.text)
        self.assertEqual(health.headers["x-content-type-options"], "nosniff")
        self.assertEqual(health.headers["x-frame-options"], "SAMEORIGIN")
        self.assertIn("default-src 'self'", health.headers["content-security-policy"])
        self.assertTrue(health.headers["x-request-id"])
        self.assertNotIn("uvicorn", health.headers.get("server", "").lower())
        self.assertNotIn("swagger-ui", self.client.get("/docs").text.lower())
        self.assertEqual(self.client.get("/openapi.json").headers["content-type"].split(";")[0], "text/html")

    def test_productivity_api_scope_plan_and_automation(self) -> None:
        with tempfile.TemporaryDirectory(prefix="nas-ai-productivity-api-") as directory:
            root = Path(directory)
            library_path = root / "library"
            library_path.mkdir()
            document = library_path / "brief.md"
            document.write_text("产品发布的关键结论", encoding="utf-8")
            database = Database(root / "index.db")
            database.initialize()
            library = database.create_library("生产力资料", str(library_path))
            scan_library(database, library, lambda *_: None, lambda: False)
            configured = replace(
                settings,
                data_dir=root / "data",
                database_path=root / "index.db",
                scan_root=library_path,
                scan_roots=(library_path,),
                upload_root=root / "uploads",
                ingest_root=root / "uploads" / "inbox",
            )
            productivity = ProductivityService(database, configured, ArtifactAI())
            with (
                patch.object(state, "database", database),
                patch.object(state, "productivity", productivity),
                patch.object(state.tasks, "submit", new=AsyncMock(return_value=991)),
            ):
                owner = self.client.post("/api/auth/bootstrap", json={
                    "username": "productivity-api-owner",
                    "display_name": "生产力 API",
                    "password": "productivity-password",
                })
                self.assertEqual(owner.status_code, 201)
                headers = {"Authorization": f"Bearer {owner.json()['token']}"}
                file_id = database.fetchone("SELECT id FROM files WHERE name = ?", (document.name,))["id"]
                space = self.client.post(
                    "/api/knowledge-spaces", headers=headers,
                    json={"name": "发布知识库", "description": "", "project_id": None},
                )
                self.assertEqual(space.status_code, 201)
                space_id = space.json()["id"]
                added = self.client.post(
                    f"/api/knowledge-spaces/{space_id}/files", headers=headers,
                    json={"file_ids": [file_id]},
                )
                self.assertEqual(added.json()["added"], 1)
                plan = self.client.post(
                    "/api/agent-runs", headers=headers,
                    json={
                        "prompt": "标记发布资料",
                        "file_ids": [file_id],
                        "actions": [{"type": "tag", "tags": ["发布"]}],
                        "space_id": space_id,
                    },
                )
                self.assertEqual(plan.status_code, 201)
                self.assertEqual(plan.json()["status"], "draft")
                rejected = self.client.post(
                    f"/api/agent-runs/{plan.json()['id']}/execute", headers=headers,
                    json={"confirmation": "错误确认"},
                )
                self.assertEqual(rejected.status_code, 409)
                workflow = self.client.post(
                    "/api/automations", headers=headers,
                    json={
                        "name": "文档自动归档",
                        "trigger_type": "file_arrived",
                        "conditions": [{"field": "kind", "value": "document"}],
                        "actions": [{"type": "add_to_space", "space_id": space_id}],
                        "enabled": True,
                    },
                )
                self.assertEqual(workflow.status_code, 201)
                self.assertTrue(workflow.json()["enabled"])
                invalid_schedule = self.client.post(
                    "/api/automations", headers=headers,
                    json={
                        "name": "缺少范围的定时任务",
                        "trigger_type": "schedule",
                        "trigger": {"hour": 8, "minute": 0},
                        "actions": [{"type": "tag", "tags": ["每日"]}],
                        "enabled": True,
                    },
                )
                self.assertEqual(invalid_schedule.status_code, 400)
                artifact = self.client.post(
                    "/api/artifacts", headers=headers,
                    json={
                        "title": "发布简报",
                        "artifact_type": "brief",
                        "prompt": "整理关键结论",
                        "file_ids": [file_id],
                        "space_id": space_id,
                    },
                )
                self.assertEqual(artifact.status_code, 202)
                self.assertEqual(artifact.json()["task_id"], 991)
                self.assertEqual(self.client.get("/api/productivity/dashboard", headers=headers).status_code, 200)

    def test_discover_and_batched_index_api(self) -> None:
        folder = SCAN_ROOT / f"batch-{time.time_ns()}"
        folder.mkdir()
        for index in range(3):
            (folder / f"note-{index}.txt").write_text(f"批量索引资料 {index}", encoding="utf-8")
        created = self.client.post("/api/libraries", json={"name": folder.name, "path": str(folder)})
        library_id = created.json()["id"]
        task_id = self.client.post(f"/api/libraries/{library_id}/discover").json()["task_id"]
        for _ in range(100):
            current = state.database.get_task(task_id)
            if current["status"] in {"completed", "failed", "cancelled"}:
                break
            time.sleep(0.03)
        counts = state.database.fetchone(
            """SELECT SUM(status = 'ready') AS ready, SUM(status = 'pending') AS pending
               FROM files WHERE library_id = ?""",
            (library_id,),
        )
        self.assertEqual((counts["ready"], counts["pending"]), (0, 3))

        response = self.client.post("/api/index", json={
            "library_id": library_id,
            "limit": 2,
            "kind": "document",
            "order": "smallest",
        })
        self.assertEqual(response.status_code, 202)
        task_id = response.json()["task_id"]
        for _ in range(100):
            current = state.database.get_task(task_id)
            if current["status"] in {"completed", "failed", "cancelled"}:
                break
            time.sleep(0.03)
        counts = state.database.fetchone(
            """SELECT SUM(status = 'ready') AS ready, SUM(status = 'pending') AS pending
               FROM files WHERE library_id = ?""",
            (library_id,),
        )
        self.assertEqual((counts["ready"], counts["pending"]), (2, 1))

    def test_index_policy_and_runtime_metrics_api(self) -> None:
        status = self.client.get("/api/index/status")
        self.assertEqual(status.status_code, 200)
        self.assertIn("pending", status.json())
        self.assertIn("overview", status.json())
        self.assertIn("active_tasks", status.json())
        self.assertIn("caption_upgrades", status.json())
        self.assertIn("pending", status.json()["caption_upgrades"])
        self.assertIn("semantic_percent", status.json()["overview"])
        self.assertIn("eta_seconds", status.json()["overview"]["runtime"])
        updated = self.client.put("/api/index/policy", json={
            "enabled": True,
            "start_hour": 1,
            "end_hour": 6,
            "batch_size": 123,
            "library_id": None,
            "kind": "image",
            "order": "newest",
        })
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()["batch_size"], 123)
        metrics = self.client.get("/api/system/metrics")
        self.assertEqual(metrics.status_code, 200)
        self.assertIn("memory", metrics.json())
        self.client.put("/api/index/policy", json={
            "enabled": False,
            "start_hour": 0,
            "end_hour": 7,
            "batch_size": 200,
            "library_id": None,
            "kind": "",
            "order": "balanced",
        })

    def test_production_readiness_api(self) -> None:
        from types import SimpleNamespace

        # Vary both storage limits explicitly, independently of the runner's free space.
        gib = 1024**3
        production_settings = replace(settings, api_token="production-test-token-at-least-32-bytes")
        with (
            patch("app.main.settings", production_settings),
            patch("app.main.shutil.disk_usage") as disk,
            patch.object(state.database, "user_count", return_value=1),
            patch.object(state.database, "bootstrap_required", return_value=False),
            patch.object(state.database, "probe", return_value="ok"),
            patch.object(state.vectors, "health", return_value={"reachable": True}),
            patch.object(state.ai, "health", return_value={"reachable": True}),
        ):
            for total, free in ((50, 1), (500, 4)):
                with self.subTest(total=total, free=free):
                    disk.return_value = SimpleNamespace(total=total * gib, free=free * gib)
                    status = self.client.get("/api/ready")
                    self.assertEqual(status.status_code, 503)
                    self.assertFalse(status.json()["ready"])
                    self.assertNotIn("checks", status.json())
                    storage = next(c for c in _production_readiness()["checks"] if c["name"] == "storage")
                    self.assertEqual(storage["level"], "error")
            disk.return_value = SimpleNamespace(total=100 * gib, free=2 * gib)
            report = _production_readiness()
            response = self.client.get("/api/ready")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["ready"])
        self.assertNotIn("checks", payload)
        checks = {item["name"]: item for item in report["checks"]}
        self.assertEqual(checks["database"]["level"], "ok")
        self.assertEqual(checks["authentication"]["level"], "ok")
        self.assertEqual(checks["local_ai"]["level"], "ok")
        self.assertEqual(checks["vector_store"]["level"], "ok")

    def test_internal_scheduler_satisfies_controller_status(self) -> None:
        with patch.object(state.tasks, "index_policy", return_value={
            "enabled": True,
            "start_hour": 0,
            "end_hour": 7,
        }):
            status = _controller_status()
        self.assertEqual(status["state"], "scheduled")
        self.assertFalse(status["stale"])
        self.assertIn("00:00–07:00", status["message"])

    def test_login_failures_are_rate_limited(self) -> None:
        username = f"rate-limit-{time.time_ns()}"
        state.database.create_user(
            username,
            "限流测试",
            "scrypt$16384$8$1$invalid$invalid",
            "member",
            [],
        )
        LOGIN_FAILURES.clear()
        try:
            for _ in range(5):
                response = self.client.post(
                    "/api/auth/login",
                    json={"username": username, "password": "wrong-password"},
                )
                self.assertEqual(response.status_code, 401)
            blocked = self.client.post(
                "/api/auth/login",
                json={"username": username, "password": "wrong-password"},
            )
            self.assertEqual(blocked.status_code, 429)
            self.assertGreaterEqual(int(blocked.headers["retry-after"]), 1)
        finally:
            LOGIN_FAILURES.clear()

    def test_login_rate_limit_cannot_be_bypassed_by_rotating_usernames(self) -> None:
        LOGIN_FAILURES.clear()
        try:
            for index in range(20):
                response = self.client.post(
                    "/api/auth/login",
                    json={"username": f"missing-{index}", "password": "wrong-password"},
                )
                self.assertEqual(response.status_code, 401)
            blocked = self.client.post(
                "/api/auth/login",
                json={"username": "another-missing-user", "password": "wrong-password"},
            )
            self.assertEqual(blocked.status_code, 429)
        finally:
            LOGIN_FAILURES.clear()

    def test_first_start_creates_owner_and_logs_in(self) -> None:
        with tempfile.TemporaryDirectory(prefix="nas-ai-bootstrap-") as directory:
            database = Database(Path(directory) / "index.db")
            database.initialize()
            with patch.object(state, "database", database):
                status = self.client.get("/api/auth/bootstrap")
                self.assertEqual(status.json(), {"required": True})
                created = self.client.post("/api/auth/bootstrap", json={
                    "username": "first-owner",
                    "display_name": "首位管理员",
                    "password": "owner-password",
                })
                self.assertEqual(created.status_code, 201)
                payload = created.json()
                self.assertTrue(payload["token"])
                self.assertEqual(payload["user"]["username"], "first-owner")
                self.assertEqual(payload["user"]["role"], "owner")
                self.assertNotIn("password_hash", payload)
                authenticated = self.client.get(
                    "/api/auth/me",
                    headers={"Authorization": f"Bearer {payload['token']}"},
                )
                self.assertEqual(authenticated.status_code, 200)
                self.assertEqual(authenticated.json()["username"], "first-owner")
                duplicate = self.client.post("/api/auth/bootstrap", json={
                    "username": "another-owner",
                    "display_name": "另一个管理员",
                    "password": "another-password",
                })
                self.assertEqual(duplicate.status_code, 409)

    def test_first_start_can_claim_an_operator_armed_owner(self) -> None:
        with tempfile.TemporaryDirectory(prefix="nas-ai-owner-claim-") as directory:
            database = Database(Path(directory) / "index.db")
            database.initialize()
            existing = database.create_user(
                "placeholder-admin",
                "待设置管理员",
                "scrypt$16384$8$1$invalid$invalid",
                "owner",
                [],
            )
            database.execute(
                "UPDATE users SET password_setup_required = 1 WHERE id = ?",
                (existing["id"],),
            )
            with patch.object(state, "database", database):
                self.assertEqual(
                    self.client.get("/api/auth/bootstrap").json(),
                    {"required": True},
                )
                blocked = self.client.post("/api/auth/login", json={
                    "username": "placeholder-admin",
                    "password": "placeholder-password",
                })
                self.assertEqual(blocked.status_code, 401)
                claimed = self.client.post("/api/auth/bootstrap", json={
                    "username": "chosen-owner",
                    "display_name": "自定义管理员",
                    "password": "chosen-password",
                })
                self.assertEqual(claimed.status_code, 201)
                self.assertEqual(claimed.json()["user"]["id"], existing["id"])
                self.assertEqual(database.user_count(), 1)
                self.assertFalse(database.bootstrap_required())

    def test_owner_can_update_profile_without_losing_role(self) -> None:
        with tempfile.TemporaryDirectory(prefix="nas-ai-owner-update-") as directory:
            database = Database(Path(directory) / "index.db")
            database.initialize()
            secured = replace(settings, api_token="owner-update-system-token")
            with patch.object(state, "database", database), patch("app.main.settings", secured):
                created = self.client.post("/api/auth/bootstrap", json={
                    "username": "profile-owner",
                    "display_name": "原显示名称",
                    "password": "profile-password",
                })
                self.assertEqual(created.status_code, 201)
                token = created.json()["token"]
                user_id = created.json()["user"]["id"]
                updated = self.client.put(
                    f"/api/users/{user_id}",
                    headers={"Authorization": f"Bearer {token}"},
                    json={
                        "display_name": "新显示名称",
                        "password": "",
                        "role": "owner",
                        "enabled": True,
                        "library_ids": [],
                    },
                )
                self.assertEqual(updated.status_code, 200)
                self.assertEqual(updated.json()["role"], "owner")
                self.assertEqual(updated.json()["display_name"], "新显示名称")
                disabled = self.client.put(
                    f"/api/users/{user_id}",
                    headers={"Authorization": f"Bearer {token}"},
                    json={
                        "display_name": "新显示名称",
                        "password": "",
                        "role": "owner",
                        "enabled": False,
                        "library_ids": [],
                    },
                )
                self.assertEqual(disabled.status_code, 409)

    def test_api_token_cannot_create_ownerless_project_or_assign_owner_role(self) -> None:
        secured = replace(settings, api_token="project-system-token")
        headers = {"Authorization": "Bearer project-system-token"}
        with patch("app.main.settings", secured):
            project = self.client.post(
                "/api/projects",
                headers=headers,
                json={"name": "无所有者项目", "description": "", "color": "#7c8cff"},
            )
            self.assertEqual(project.status_code, 409)
            role = self.client.put(
                "/api/projects/1/members",
                headers=headers,
                json={"user_id": 1, "role": "owner"},
            )
            self.assertEqual(role.status_code, 422)

    def test_library_scan_api(self) -> None:
        folder = SCAN_ROOT / f"api-{time.time_ns()}"
        folder.mkdir()
        (folder / "note.txt").write_text("极空间测试资料", encoding="utf-8")
        created = self.client.post("/api/libraries", json={"name": folder.name, "path": str(folder)})
        self.assertEqual(created.status_code, 201)
        task = self.client.post(f"/api/libraries/{created.json()['id']}/scan")
        self.assertEqual(task.status_code, 202)
        task_id = task.json()["task_id"]
        status = "pending"
        for _ in range(80):
            tasks = self.client.get("/api/tasks").json()
            current = next(item for item in tasks if item["id"] == task_id)
            status = current["status"]
            if status in {"completed", "failed", "cancelled"}:
                break
            time.sleep(0.05)
        self.assertEqual(status, "completed")
        search = self.client.get("/api/search", params={"q": "极空间"})
        self.assertEqual(search.status_code, 200)
        self.assertEqual(search.json()["results"][0]["name"], "note.txt")

    def test_concurrent_scans_keep_all_library_files(self) -> None:
        folder = SCAN_ROOT / f"concurrent-{time.time_ns()}"
        folder.mkdir()
        for index in range(40):
            (folder / f"file-{index}.txt").write_text(str(index), encoding="utf-8")
        created = self.client.post("/api/libraries", json={"name": folder.name, "path": str(folder)})
        library_id = created.json()["id"]
        task_ids = [
            self.client.post(f"/api/libraries/{library_id}/discover").json()["task_id"]
            for _ in range(2)
        ]
        for _ in range(150):
            statuses = [state.database.get_task(task_id)["status"] for task_id in task_ids]
            if all(status in {"completed", "failed", "cancelled"} for status in statuses):
                break
            time.sleep(0.03)
        self.assertEqual(statuses, ["completed", "completed"])
        count = state.database.fetchone(
            "SELECT COUNT(*) AS count FROM files WHERE library_id = ?", (library_id,)
        )
        self.assertEqual(count["count"], 40)

    def test_timeline_filters_and_ticketed_range_media(self) -> None:
        folder = SCAN_ROOT / f"timeline-{time.time_ns()}"
        folder.mkdir()
        media = folder / "sample.mp4"
        media.write_bytes(b"0123456789abcdef")
        created = self.client.post("/api/libraries", json={"name": folder.name, "path": str(folder)})
        task_id = self.client.post(f"/api/libraries/{created.json()['id']}/scan").json()["task_id"]
        for _ in range(100):
            current = next(item for item in self.client.get("/api/tasks").json() if item["id"] == task_id)
            if current["status"] in {"completed", "failed", "cancelled"}:
                break
            time.sleep(0.03)
        file_row = state.database.fetchone(
            "SELECT * FROM files WHERE library_id = ? AND name = ?", (created.json()["id"], media.name),
        )
        state.database.execute("UPDATE files SET captured_at = ? WHERE id = ?", ("2023-08-09T10:11:12", file_row["id"]))

        timeline = self.client.get("/api/timeline", params={"year": 2023, "month": 8, "kind": "video"})
        self.assertEqual(timeline.status_code, 200)
        self.assertTrue(any(item["id"] == file_row["id"] for item in timeline.json()["items"]))

        ticket = self.client.post(f"/api/files/{file_row['id']}/ticket")
        self.assertEqual(ticket.status_code, 200)
        self.assertNotIn("token=", ticket.json()["url"])
        ranged = self.client.get(ticket.json()["url"], headers={"Range": "bytes=2-5"})
        self.assertEqual(ranged.status_code, 206)
        self.assertEqual(ranged.content, b"2345")
        self.assertEqual(ranged.headers["content-range"], "bytes 2-5/16")

    def test_retry_endpoint_runs_cancelled_task(self) -> None:
        task_id = state.database.create_task("analyze_duplicates", {})
        state.database.mark_task_cancelled(task_id)
        response = self.client.post(f"/api/tasks/{task_id}/retry")
        self.assertEqual(response.status_code, 202)
        status = "pending"
        for _ in range(100):
            current = state.database.get_task(task_id)
            status = current["status"]
            if status in {"completed", "failed", "cancelled"}:
                break
            time.sleep(0.03)
        self.assertEqual(status, "completed")

    def test_thumbnail_endpoint_returns_real_image_and_video_covers(self) -> None:
        folder = SCAN_ROOT / f"thumbnail-api-{time.time_ns()}"
        folder.mkdir()
        Image.new("RGB", (320, 180), (34, 153, 119)).save(folder / "image.png")
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
                        "color=c=0x229977:s=320x180:r=25", "-t", "2", "-c:v", "libx264",
                        "-threads", "1", "-pix_fmt", "yuv420p", str(folder / "video.mp4")],
                       check=True, capture_output=True, timeout=30)
        library = state.database.create_library("封面接口回归", str(folder))
        scan_library(state.database, library, lambda *_: None, lambda: False)
        for file in state.database.fetchall("SELECT * FROM files WHERE library_id=?", (library["id"],)):
            with self.subTest(kind=file["kind"]):
                original = Path(file["path"]).read_bytes()
                response = self.client.get(f"/api/files/{file['id']}/thumbnail")
                self.assertEqual(response.status_code, 200, response.text if response.status_code != 200 else "")
                self.assertEqual(response.headers["content-type"], "image/jpeg")
                with Image.open(io.BytesIO(response.content)) as cover:
                    self.assertEqual(cover.size, (320, 180))
                    pixel = cover.convert("RGB").getpixel((160, 90))
                    self.assertLess(max(abs(a-b) for a,b in zip(pixel, (34,153,119))), 10)
                self.assertEqual(self.client.get(f"/api/files/{file['id']}/thumbnail").content, response.content)
                self.assertEqual(Path(file["path"]).read_bytes(), original)

    def test_upload_is_streamed_into_separate_library(self) -> None:
        response = self.client.post(
            "/api/uploads",
            content=b"local upload content",
            headers={"X-Filename": "upload-note.txt"},
        )
        self.assertEqual(response.status_code, 201)
        uploaded = response.json()["file"]
        row = state.database.get_file(uploaded["id"])
        self.assertTrue(Path(row["path"]).is_relative_to(settings.upload_root))
        self.assertEqual(Path(row["path"]).read_bytes(), b"local upload content")

    def test_reindex_endpoint_queues_dedicated_unlimited_task(self) -> None:
        with (
            patch.object(state.database, "active_task", return_value=None),
            patch.object(state.database, "active_index_task", return_value=None),
            patch.object(
                state.tasks,
                "submit_unique",
                new=AsyncMock(return_value=(9876, False)),
            ) as submit,
        ):
            response = self.client.post("/api/reindex")
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json(), {"task_id": 9876})
        submit.assert_awaited_once_with(
            "reindex_all",
            {"order": "balanced"},
            priority=5,
            user_id=None,
        )

    def test_reindex_endpoint_rejects_conflicting_index_task(self) -> None:
        with (
            patch.object(state.database, "active_task", return_value=None),
            patch.object(state.database, "active_index_task", return_value={"id": 42}),
        ):
            response = self.client.post("/api/reindex")
        self.assertEqual(response.status_code, 409)
        self.assertIn("已有索引任务", response.json()["detail"])

    def test_project_assets_combine_filters_and_batch_update_atomically(self) -> None:
        project_id = state.workspaces.create_project("组合筛选", "", "#7c8cff", None)["id"]
        foreign_project_id = state.workspaces.create_project("其他项目", "", "#7c8cff", None)["id"]
        folder_id = state.workspaces.create_folder(project_id, "已筛选", None)["id"]
        library_id = state.database.create_library("筛选元数据", str(TEST_ROOT / "project-filter-fixture"))["id"]
        video_id = state.database.execute(
            """INSERT INTO files(library_id, path, relative_path, name, kind, width, height, duration, created_at, updated_at)
               VALUES (?, ?, 'shot.mp4', 'shot.mp4', 'video', 1080, 1920, 12, '', '')""",
            (library_id, str(TEST_ROOT / "project-filter-fixture" / "shot.mp4")),
        )
        video = state.database.get_file(video_id)
        one = state.workspaces.create_asset(project_id, video, folder_id, "镜头 A", None)["id"]
        two = state.workspaces.create_asset(project_id, video, folder_id, "镜头 B", None)["id"]
        outsider = state.workspaces.create_asset(foreign_project_id, video, None, "镜头 C", None)["id"]
        state.database.execute("UPDATE assets SET rating = 4, description = '保留描述' WHERE id = ?", (one,))
        path = f"/api/projects/{project_id}/assets"

        first = self.client.get(path, params={"limit": 1, "sort": "name"}).json()
        second = self.client.get(path, params={"limit": 1, "offset": 1, "sort": "name"}).json()
        self.assertEqual((first["total"], first["items"][0]["id"], second["items"][0]["id"]), (2, one, two))
        for asset_ids, status in (([one, outsider], "review"), ([one], "unknown")):
            with self.subTest(asset_ids=asset_ids, status=status):
                rejected = self.client.patch(path + "/batch", json={
                    "asset_ids": asset_ids, "status": status, "add_tags": ["不可写入"],
                })
                self.assertEqual(rejected.status_code, 409)
        self.assertEqual(state.workspaces.asset_detail(one)["status"], "draft")
        self.assertEqual(self.client.get(path, params={"tag": "不可写入"}).json()["total"], 0)

        changed = self.client.patch(path + "/batch", json={
            "asset_ids": [one, two, one], "status": "review", "add_tags": ["夜景", "B Roll", "b roll"],
        })
        self.assertEqual(changed.json(), {"selected": 2, "updated": 2})
        appended = self.client.patch(path + "/batch", json={"asset_ids": [one], "add_tags": ["候选"]})
        self.assertEqual(appended.json(), {"selected": 1, "updated": 1})
        retried = self.client.patch(path + "/batch", json={"asset_ids": [one], "status": "review", "add_tags": ["b roll"]})
        self.assertEqual(retried.json(), {"selected": 1, "updated": 0})
        matching = self.client.get(path, params={
            "folder_id": folder_id, "status": "review", "q": "镜头", "kind": "video", "min_rating": 4,
            "min_short_edge": 1080, "min_duration": 10, "max_duration": 15, "tag": ["夜景", "b roll"],
        })
        self.assertEqual(matching.status_code, 200)
        self.assertEqual(matching.json()["total"], 1)
        item = matching.json()["items"][0]
        self.assertEqual((item["id"], item["tags"], item["description"]), (one, ["B Roll", "候选", "夜景"], "保留描述"))
        self.assertEqual(self.client.get(path, params={"min_duration": 15, "max_duration": 10}).status_code, 400)
        self.assertEqual(self.client.get(f"/api/projects/{project_id}").json()["asset_status_counts"], {"review": 2})

    def test_card_rating_and_cleared_status_survive_workflow_changes(self) -> None:
        project = state.workspaces.create_project("Project workflow", "", "#458976", None)["id"]
        upload = self.client.post("/api/uploads", content=b"card review", headers={"X-Filename": "rating.txt"})
        file = state.database.get_file(upload.json()["file"]["id"])
        asset = state.workspaces.create_asset(project, file, None, "Original", None)["id"]
        route = f"/api/projects/{project}/assets/batch"

        def change(**fields):
            return self.client.patch(route, json={"asset_ids": [asset], **fields})

        self.assertEqual(change(status="review", rating=5).json()["updated"], 1)
        patched = self.client.patch(f"/api/assets/{asset}", json={"description": "Only the notes"})
        self.assertEqual((patched.json()["status"], patched.json()["rating"]), ("review", 5))
        self.assertEqual(self.client.patch(f"/api/assets/{asset}", json={"title": None}).status_code, 409)
        self.assertEqual(self.client.patch(f"/api/assets/{asset}", json={"rating": None}).status_code, 422)
        self.assertEqual(change(status="").json()["updated"], 1)
        self.assertEqual(change(status="", rating=5).json()["updated"], 0)
        for rating in (-1, 6):
            self.assertEqual(change(rating=rating).status_code, 422)
        self.assertEqual(change(status="missing", rating=0).status_code, 409)
        self.assertEqual(state.workspaces.asset_detail(asset)["rating"], 5)
        statuses = [{"key": "ready", "name": "Ready", "color": "#228844"}]
        state.workspaces.set_statuses(project, statuses)
        state.workspaces.set_statuses(project, statuses, replacement="ready")
        self.assertEqual(state.workspaces.asset_status_counts(project), {"": 1})
        # Saving another field or replacing the project's workflow keeps an explicitly empty status.
        saved = self.client.put(f"/api/assets/{asset}", json={
            "title": "Original", "description": "Keep this", "rating": 5, "status": "",
        })
        self.assertEqual(saved.json()["status"], "")
        self.assertEqual(change(rating=0).json()["updated"], 1)
        self.assertEqual(change(rating=0).json()["updated"], 0)
        detail = state.workspaces.asset_detail(asset)
        self.assertEqual((detail["status"], detail["rating"], detail["description"]), ("", 0, "Keep this"))
        self.assertEqual(state.workspaces.create_asset(project, file, None, "Next", None)["status"], "ready")

    def test_project_asset_batch_respects_project_member_role(self) -> None:
        from app.security import hash_password, token_digest

        project = state.workspaces.create_project("批量权限", "", "#7c8cff", None)
        upload = self.client.post("/api/uploads", content=b"fixture", headers={"X-Filename": "batch-permission.txt"})
        asset = state.workspaces.create_asset(project["id"], upload.json()["file"], None, "参考素材", None)
        member = state.database.create_user("batch-member", "素材成员", hash_password("test-password-only"), "member", [])
        state.workspaces.set_member(project["id"], member["id"], "viewer")
        bearer = "batch-permission-test-session"
        state.database.create_session(member["id"], token_digest(bearer), (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat())
        headers = {"Authorization": f"Bearer {bearer}"}
        path = f"/api/projects/{project['id']}/assets"
        payload = {"asset_ids": [asset["id"]], "add_tags": ["项目共享"]}
        self.assertEqual(self.client.patch(path + "/batch", headers=headers, json=payload).status_code, 403)
        state.workspaces.set_member(project["id"], member["id"], "editor")
        self.assertEqual(self.client.patch(path + "/batch", headers=headers, json=payload).json()["updated"], 1)
        state.workspaces.set_member(project["id"], member["id"], "viewer")
        self.assertEqual(self.client.get(path, headers=headers).json()["items"][0]["tags"], ["项目共享"])

    def test_project_share_supports_pagination_beyond_first_page(self) -> None:
        upload = self.client.post(
            "/api/uploads",
            content=b"share pagination",
            headers={"X-Filename": f"share-page-{time.time_ns()}.txt"},
        )
        self.assertEqual(upload.status_code, 201)
        project = self.client.post("/api/projects", json={
            "name": f"分页项目-{time.time_ns()}",
            "description": "分页测试",
            "color": "#7c8cff",
        })
        project_id = int(project.json()["id"])
        file_id = int(upload.json()["file"]["id"])
        for title in ("第一页素材", "第二页素材"):
            created = self.client.post(f"/api/projects/{project_id}/assets", json={
                "file_id": file_id,
                "title": title,
            })
            self.assertEqual(created.status_code, 201)
        share = self.client.post(f"/api/projects/{project_id}/shares", json={
            "name": "完整项目分享",
            "can_comment": False,
        })
        self.assertEqual(share.status_code, 201)
        token = share.json()["token"]
        first = self.client.post(
            f"/api/public/shares/{token}",
            json={"limit": 1, "offset": 0},
        )
        second = self.client.post(
            f"/api/public/shares/{token}",
            json={"limit": 1, "offset": 1},
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.json()["pagination"]["total"], 2)
        self.assertTrue(first.json()["pagination"]["has_more"])
        self.assertFalse(second.json()["pagination"]["has_more"])
        self.assertEqual(
            {first.json()["assets"][0]["title"], second.json()["assets"][0]["title"]},
            {"第一页素材", "第二页素材"},
        )

    def test_project_file_filters_use_current_version_and_live_visible_feedback(self) -> None:
        project = state.workspaces.create_project("按文件筛选", "", "#4679ae", None)["id"]
        url = f"/api/projects/{project}/assets"
        first = self.client.post("/api/uploads", content=b"draft", headers={"X-Filename": "Layout.TXT"}).json()["file"]
        revision = self.client.post("/api/uploads", content=b"notes", headers={"X-Filename": "Layout.md"}).json()["file"]
        rows = [state.workspaces.create_asset(project, first, None, title, None) for title in ("对外稿", "内部稿", "改版稿")]
        for item, scope in zip(rows, ("external", "team", "external")):
            state.workspaces.update_asset(item["id"], {"title": item["title"], "description": "客户 50%_proof"})
            state.workspaces.add_comment(item["id"], item["cover_version_id"], "意见 50%_proof", "text",
                                         None, None, None, None, [], scope, None)
        state.workspaces.add_version(rows[2]["id"], revision, "第二版", "", None)
        state.database.execute("UPDATE assets SET created_at = ?, updated_at = ? WHERE project_id = ?",
                               ("2026-11-01T04:00:00Z", "2026-11-02T04:59:59Z", project))
        conditions = {"file_extensions": ".TXT，txt", "creator_id": 0,
                      "min_size_mib": 5 / 1048576, "max_size_mib": 5 / 1048576,
                      "created_from": "2026-11-01", "created_to": "2026-11-01",
                      "updated_from": "2026-11-01", "updated_to": "2026-11-01", "date_timezone": "America/New_York",
                      "description_contains": "50%_proof", "comment_contains": "50%_proof"}
        direct = self.client.get(url, params=conditions).json()
        self.assertEqual({row["id"] for row in direct["items"]}, {row["id"] for row in rows[:2]})
        self.assertEqual(self.client.get(url, params={"comment_contains": "50X_proof"}).json()["total"], 0)
        self.assertEqual(self.client.get(url, params={"file_extensions": ".md"}).json()["items"][0]["id"], rows[2]["id"])
        folders_url = f"/api/projects/{project}/smart-folders"
        saved = self.client.post(folders_url, json={"name": "交付清单", "filters": conditions})
        self.assertEqual(saved.status_code, 201, saved.text)
        self.assertEqual(saved.json()["filters"]["file_extensions"], "txt")
        fid = saved.json()["id"]
        self.assertEqual(self.client.get(url, params={"smart_folder_id": fid, "limit": 1}).json()["total"], 2)
        link = self.client.post(f"/api/projects/{project}/shares",
                                json={"name": "客户", "smart_folder_id": fid, "can_download": True}).json()
        public_url = f"/api/public/shares/{link['token']}"
        result = self.client.post(public_url, json={}).json()["assets"]
        self.assertEqual([r["id"] for r in result], [rows[0]["id"]])
        ticket_url = result[0]["versions"][0]["download_url"]
        self.assertEqual(self.client.get(ticket_url).content, b"draft")
        state.database.execute("UPDATE assets SET updated_at = ? WHERE id = ?", ("2026-11-02T05:00:00Z", rows[0]["id"]))
        self.assertEqual(self.client.post(public_url, json={}).json()["assets"], [])
        self.assertEqual(self.client.get(ticket_url).status_code, 403)
        for invalid in ({"file_extensions": "*.txt"}, {"min_size_mib": 4, "max_size_mib": 1},
                        {"updated_from": "2026-11-03", "updated_to": "2026-11-01"},
                        {"date_timezone": "Unknown/Zone", "created_from": "2026-11-01"}):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.client.get(url, params=invalid).status_code, 400)
                self.assertEqual(self.client.post(folders_url, json={"name": "无效", "filters": invalid}).status_code, 400)

    def test_project_media_picker_pages_match_authorized_files_only(self) -> None:
        from app.security import hash_password, token_digest

        root = SCAN_ROOT / f"picker-{time.time_ns()}"
        root.mkdir()
        library = state.database.create_library("素材挑选", str(root))
        for i in range(4):
            (root / f"Résumé 100%_{i}.txt").write_text("brief")
        scan_library(state.database, library, lambda *_: None, lambda: False)
        rows = state.database.fetchall("SELECT id FROM files WHERE library_id=? ORDER BY id DESC", (library["id"],))
        state.database.execute("UPDATE files SET mtime_ns=10 WHERE library_id=?", (library["id"],))
        state.database.execute("UPDATE files SET status='missing' WHERE id=?", (rows[0]["id"],))
        member = state.database.create_user("picker-user", "剪辑", hash_password("fixture-only"), "member", [])
        bearer = "media-picker-membership-test"
        state.database.create_session(member["id"], token_digest(bearer),
                                      (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat())
        headers = {"Authorization": f"Bearer {bearer}"}

        def search(**params):
            response = self.client.get("/api/project-media", headers=headers, params=params)
            self.assertEqual(response.status_code, 200)
            return response.json()

        self.assertEqual(search(file_id=rows[1]["id"]), {"items": [], "total": 0})
        state.database.set_user(member["id"], "剪辑", "member", True, [library["id"]])
        self.assertEqual(search(file_id=rows[0]["id"])["total"], 0)
        self.assertEqual(search(q="素材挑选")["total"], 3)
        self.assertEqual(search(q='"%_ OR *')["total"], 0)
        first = search(q="re\u0301sume\u0301 100%_", limit=2)
        second = search(q="re\u0301sume\u0301 100%_", offset=2, limit=2)
        self.assertEqual([v["id"] for v in first["items"] + second["items"]], [row["id"] for row in rows[1:]])
        self.assertEqual(search(offset=1200), {"items": [], "total": 3})
        self.assertNotIn("path", first["items"][0])

    def test_lut_picker_filters_formats_before_paging_and_respects_library_access(self) -> None:
        from app.security import hash_password, token_digest

        for name in ("range-a.cube", "range-b.3dl", "range-c.look", "range-d.lut", "range-noise.txt"):
            response = self.client.post("/api/uploads", content=b"fixture", headers={"X-Filename": name})
            self.assertEqual(response.status_code, 201)
            item = response.json()["file"]
            state.database.execute(
                "UPDATE files SET name=?, relative_path=? WHERE id=?",
                (name, "Été%_/" + name, item["id"]),
            )
        member = state.database.create_user("look-browser", "调色", hash_password("test-password-only"), "member", [])
        bearer = "look-picker-membership-test"
        until = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        state.database.create_session(member["id"], token_digest(bearer), until)
        headers = {"Authorization": f"Bearer {bearer}"}
        params = {"q": "e\u0301te\u0301%_", "limit": 2}
        self.assertEqual(self.client.get("/api/look-files", headers=headers, params=params).json(), {"items": [], "total": 0})
        state.database.set_user(member["id"], "调色", "member", True, [item["library_id"]])
        first = self.client.get("/api/look-files", headers=headers, params=params).json()
        second = self.client.get("/api/look-files", headers=headers, params=params | {"offset": 2}).json()
        self.assertEqual((first["total"], second["total"]), (4, 4))
        self.assertEqual([v["name"] for v in first["items"] + second["items"]],
                         ["range-a.cube", "range-b.3dl", "range-c.look", "range-d.lut"])
        self.assertEqual(set(first["items"][0]), {"id", "name", "relative_path", "size", "library_name"})

    def _look_fixture(self):
        folder = SCAN_ROOT / f"looks-{time.time_ns()}"
        folder.mkdir()
        library = state.database.create_library(folder.name, str(folder))
        Image.new("RGB", (32, 32), "#557799").save(folder / "source.png")
        (folder / "first.cube").write_text("LUT_1D_SIZE 2\n0 0 0\n1 1 1\n")
        (folder / "broken.lut").write_text("not a LUT")
        scan_library(state.database, library, lambda *_: None, lambda: False)
        files = {row["name"]: row for row in state.database.fetchall(
            "SELECT * FROM files WHERE library_id=?", (library["id"],)
        )}
        project = state.workspaces.create_project("调色验收", "", "#123456", None)
        asset = state.workspaces.create_asset(project["id"], files["source.png"], None, "画面", None)
        version = asset["cover_version_id"]
        return version, files, f"/api/asset-versions/{version}/look-preview", f"/api/assets/{asset['id']}"

    def test_lut_pending_cancel_releases_review_and_orphan_can_retry(self) -> None:
        version, files, submit, detail = self._look_fixture()
        payload = {"lut_file_id": files["first.cube"]["id"]}
        def current():
            return self.client.get(detail).json()["versions"][0]

        # An older server could leave processing behind after a failed or cancelled task.
        state.database.execute("UPDATE asset_versions SET look_status='processing' WHERE id=?", (version,))
        self.assertEqual(current()["look_status"], "not_requested")
        with patch.object(state.tasks, "_enqueue", new_callable=AsyncMock):
            task = self.client.post(submit, json=payload).json()["task_id"]
            self.assertEqual(current()["look_status"], "processing")
            self.assertEqual(self.client.post(submit, json=payload).json(), {"task_id": task, "existing": True})
            other = {"lut_file_id": files["broken.lut"]["id"]}
            self.assertEqual(self.client.post(submit, json=other).status_code, 409)
            self.assertEqual(self.client.post(f"/api/tasks/{task}/cancel").status_code, 200)
            self.assertEqual(current()["look_status"], "not_requested")
            second = self.client.post(submit, json=payload).json()["task_id"]
            self.assertNotEqual(second, task)
            self.assertEqual(self.client.post(f"/api/tasks/{task}/retry").status_code, 409)
            self.client.post(f"/api/tasks/{second}/cancel")
            state.database.execute("UPDATE files SET status='missing' WHERE id=?", (payload["lut_file_id"],))
            query = {"q": Path(files["first.cube"]["path"]).parent.name}
            self.assertEqual(self.client.get("/api/look-files", params=query).json()["total"], 1)
            self.assertEqual(self.client.post(submit, json=payload).status_code, 409)

    def test_lut_render_failure_preserves_previous_preview_and_recovers(self) -> None:
        version, files, submit, detail = self._look_fixture()
        def render(filename, outcome):
            response = self.client.post(submit, json={"lut_file_id": files[filename]["id"]})
            self.assertEqual(response.status_code, 202)
            for _ in range(150):
                task = state.database.get_task(response.json()["task_id"])
                if task["status"] not in {"running", "pending"}:
                    break
                time.sleep(.02)
            self.assertEqual(task["status"], outcome, task.get("error"))
            return self.client.get(detail).json()["versions"][0]

        with patch("app.services.proxy.shutil.which", return_value="ffmpeg"), patch(
            "app.services.proxy._run", side_effect=lambda cmd: Path(cmd[-1]).write_bytes(b"graded")
        ):
            first = render("first.cube", "completed")
            self.assertEqual(first["look_status"], "ready")
            for deleted in (False, True):
                if deleted:
                    Path(files["broken.lut"]["path"]).unlink()
                failed = render("broken.lut", "failed")
                self.assertEqual(failed["look_status"], "error")
                self.assertTrue(failed["look_error"])
                self.assertEqual((failed["look_name"], failed["look_path"]), ("first.cube", first["look_path"]))
                self.assertEqual(Path(failed["look_path"]).read_bytes(), b"graded")
            retried = render("first.cube", "completed")
            self.assertEqual((retried["look_status"], retried["look_error"]), ("ready", ""))

    def test_lut_queued_revisions_cannot_replace_newer_media(self) -> None:
        version, files, submit, _ = self._look_fixture()
        with patch.object(state.tasks, "_enqueue", new_callable=AsyncMock):
            task = self.client.post(submit, json={"lut_file_id": files["first.cube"]["id"]}).json()["task_id"]
        payload = state.database.get_task(task)["payload"]
        state.database.cancel_task(task)
        def run():
            return generate_look_preview(state.database, settings, version, payload["lut_file_id"],
                                         lambda *_: None, lambda: False,
                                         payload["source_revision"], payload["lut_revision"])

        state.database.execute("UPDATE files SET mtime_ns=mtime_ns+1 WHERE id=?", (files["first.cube"]["id"],))
        with self.assertRaisesRegex(ValueError, "LUT 文件已更新"):
            run()
        self.assertEqual(state.workspaces.version(version)["look_status"], "error")
        state.database.execute("UPDATE files SET mtime_ns=mtime_ns+1 WHERE id=?", (files["source.png"]["id"],))
        state.database.execute("UPDATE asset_versions SET look_name='new.cube', look_status='ready' WHERE id=?", (version,))
        with self.assertRaisesRegex(ValueError, "原文件已更新"):
            run()
        current = state.workspaces.version(version)
        self.assertEqual((current["look_status"], current["look_name"]), ("ready", "new.cube"))

    def test_project_curated_shares_enforce_live_scope_and_field_visibility(self) -> None:
        project_id = state.workspaces.create_project("精选分享", "内部项目说明", "#7c8cff", None)["id"]
        folder = state.workspaces.create_folder(project_id, "交付素材", None)["id"]
        child = state.workspaces.create_folder(project_id, "第二轮", folder)["id"]
        uploaded = self.client.post("/api/uploads", content=b"review", headers={"X-Filename": "curated-share.txt"})
        file = uploaded.json()["file"]
        saved = self.client.post(f"/api/projects/{project_id}/smart-folders", json={
            "name": "已通过", "filters": {"status": "approved", "folder_id": child, "tags": ["待交付"]},
        })
        self.assertEqual(saved.status_code, 201)
        kept = state.workspaces.create_asset(project_id, file, None, "要交付", None)["id"]
        excluded = state.workspaces.create_asset(project_id, file, None, "拒绝交付", None)["id"]
        workspace_url = f"/api/projects/{project_id}"
        assets_url = workspace_url + "/assets"
        self.assertEqual(self.client.get(assets_url, params={"smart_folder_id": saved.json()["id"]}).json()["total"], 0)
        changed = self.client.patch(assets_url + "/batch", json={
            "asset_ids": [kept], "folder_id": child, "add_tags": ["待交付", "保留"], "status": "approved",
        })
        self.assertEqual(changed.json()["updated"], 1)
        state.database.execute("UPDATE assets SET description = '内部说明' WHERE id = ?", (kept,))
        for scope in ({"asset_ids": [kept]}, {"folder_id": folder}, {"smart_folder_id": saved.json()["id"]}):
            create = self.client.post(workspace_url + "/shares", json={
                "name": "客户选片", "visible_fields": ["tags"], "can_download": True, **scope,
            })
            self.assertEqual(create.status_code, 201)
            public_url = f"/api/public/shares/{create.json()['token']}"
            data = self.client.post(public_url, json={}).json()
            self.assertEqual([item["id"] for item in data["assets"]], [kept])
            self.assertEqual(data["share"]["project_description"], "")
            item = data["assets"][0]
            self.assertEqual(set(item), {"id", "title", "tags", "versions", "comments"})
            self.assertNotIn("notes", item["versions"][0])
            self.assertNotIn(file["name"], item["versions"][0]["file_name"])
            self.assertEqual(self.client.post(public_url, json={"asset_id": excluded}).status_code, 404)
            self.assertEqual(self.client.post(public_url + "/comments", json={
                "asset_id": excluded, "guest_name": "客户", "body": "范围之外",
            }).status_code, 404)
        download = item["versions"][0]["download_url"]
        cleared = self.client.patch(assets_url + "/batch", json={
            "asset_ids": [kept], "remove_tags": ["待交付"], "folder_id": None,
        })
        self.assertEqual(cleared.json()["updated"], 1)
        self.assertEqual(self.client.post(public_url, json={}).json()["assets"], [])
        self.assertEqual(self.client.get(download).status_code, 403)
        page = self.client.get(assets_url).json()
        updated = next(row for row in page["items"] if row["id"] == kept)
        self.assertIsNone(updated["folder_id"])
        self.assertEqual(updated["tags"], ["保留"])

    def test_mixed_folder_share_tracks_subtrees_and_explicit_assets(self) -> None:
        ws = state.workspaces
        project = ws.create_project("组合交付", "", "#7c8cff", None)["id"]
        exterior = ws.create_project("另一个项目", "", "#7c8cff", None)["id"]
        first = ws.create_folder(project, "海报", None)["id"]
        nested = ws.create_folder(project, "校样", first)["id"]
        second = ws.create_folder(project, "成片", None)["id"]
        outside = ws.create_folder(exterior, "其他", None)["id"]
        file = self.client.post("/api/uploads", content=b"proof", headers={"X-Filename": "proof.txt"}).json()["file"]
        def add(title, folder=None):
            return ws.create_asset(project, file, folder, title, None)["id"]
        child = add("A", nested)
        direct = add("B", second)
        extra = add("C")
        unshared = add("D")
        endpoint = f"/api/projects/{project}/shares/folders"
        options = {"name": "两组校样", "folder_ids": [first, nested, second, first],
                   "asset_ids": [extra, direct], "sort": "name", "can_download": True}
        for patch, expected in (({"folder_ids": []}, 422), ({"folder_ids": [first, outside]}, 404),
                                ({"smart_folder_id": 123}, 400)):
            self.assertEqual(self.client.post(endpoint, json=options | patch).status_code, expected)
        share = self.client.post(endpoint, json=options)
        self.assertEqual(share.status_code, 201)
        url = f"/api/public/shares/{share.json()['token']}"
        def page(**query):
            return self.client.post(url, json=query).json()
        before = page()
        self.assertEqual([a["id"] for a in before["assets"]], [child, direct, extra])
        self.assertEqual([a["id"] for a in page(offset=1, limit=1)["assets"]], [direct])
        original = before["assets"][0]["versions"][0]["download_url"]
        batch = f"/api/projects/{project}/assets/batch"
        for ids, folder_id in (([child, direct], None), ([unshared], nested)):
            self.assertEqual(self.client.patch(batch, json={"asset_ids": ids, "folder_id": folder_id}).status_code, 200)
        self.assertEqual([a["id"] for a in page()["assets"]], [direct, extra, unshared])
        self.assertEqual(self.client.post(url, json={"asset_id": child}).status_code, 404)
        self.assertEqual(self.client.get(original).status_code, 403)
        self.assertEqual([a["id"] for a in page(asset_id=extra)["assets"]], [extra])

    def test_version_submission_can_be_retried_without_replacing_a_later_cover(self) -> None:
        from concurrent.futures import ThreadPoolExecutor

        project = state.workspaces.create_project("版本回执", "", "#123456", None)
        file = self.client.post("/api/uploads", content=b"cut", headers={"X-Filename": "cut.txt"}).json()["file"]
        asset = state.workspaces.create_asset(project["id"], file, None, "原件", None)
        url = f"/api/assets/{asset['id']}/versions"
        payload = {"file_id": file["id"], "label": "复核", "notes": "调色", "request_key": "f" * 32}
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: self.client.post(url, json=payload), range(2)))
        self.assertEqual([r.status_code for r in responses], [201, 201])
        saved, other = (r.json() for r in responses)
        self.assertEqual(saved["id"], other["id"])
        self.assertEqual(sum(bool(v.get("replayed")) for v in (saved, other)), 1)
        latest = self.client.post(url, json={"file_id": file["id"]}).json()
        self.assertEqual(latest["version_number"], 3)
        self.assertEqual(self.client.post(url, json=payload).json()["id"], saved["id"])
        self.assertEqual(self.client.post(url, json=payload | {"notes": "不同意见"}).status_code, 409)
        self.assertEqual(self.client.post(url, json=payload | {"request_key": "bad"}).status_code, 422)
        detail = state.workspaces.asset_detail(asset["id"])
        self.assertEqual(detail["cover_version_id"], latest["id"])
        self.assertEqual(len(detail["versions"]), 3)

    def test_reordering_versions_rejects_a_stale_order_without_changing_cover(self) -> None:
        project = state.workspaces.create_project("版本排序", "", "#123456", None)
        uploaded = self.client.post("/api/uploads", content=b"sample", headers={"X-Filename": "order.txt"})
        file = uploaded.json()["file"]
        asset = state.workspaces.create_asset(project["id"], file, None, "原件", None)
        first = asset["cover_version_id"]
        second = state.workspaces.add_version(asset["id"], file, "修改稿", "", None)["id"]
        url = f"/api/assets/{asset['id']}/version-order"
        previous = [second, first]
        desired = [first, second]
        self.assertEqual(self.client.put(url, json={"version_ids": desired, "expected_order": previous}).status_code, 200)
        self.assertEqual(self.client.put(url, json={"version_ids": previous, "expected_order": previous}).status_code, 409)
        current = state.workspaces.asset_detail(asset["id"])
        self.assertEqual([version["id"] for version in current["versions"]], desired)
        self.assertEqual(current["cover_version_id"], second)
        self.assertEqual(self.client.put(url, json={"version_ids": previous}).status_code, 200)

    def test_brand_preview_static_gif_limits_and_share_snapshots(self) -> None:
        import base64

        url = "/api/branding/workspace"
        preview = "/api/branding/preview"
        original = state.database.get_setting("workspace_branding", {})
        self.addCleanup(state.database.set_setting, "workspace_branding", original)
        before = self.client.get(url).json()
        project = state.workspaces.create_project("工作台标识", "", "#7c8cff", None)
        links = f"/api/projects/{project['id']}/shares"
        animation = io.BytesIO()
        Image.new("RGB", (40, 32), "red").save(
            animation, format="GIF", save_all=True,
            append_images=[Image.new("RGB", (40, 32), "blue")], duration=50, loop=0,
        )
        gif = animation.getvalue().ljust(1024 * 1024, b"\0")
        logo = base64.b64encode(gif).decode()
        expected = self.client.post(preview, json={"logo": logo}).json()["logo"]
        self.assertTrue(expected.startswith("data:image/png;base64,"))
        with Image.open(io.BytesIO(base64.b64decode(expected.split(",")[1]))) as normalized:
            self.assertEqual(normalized.n_frames, 1)
            self.assertEqual(normalized.getpixel((3, 3)), (255, 0, 0, 255))
        self.assertEqual(self.client.get(url).json(), before)
        for fmt in ("JPEG", "WEBP", "PNG"):
            sample = io.BytesIO()
            Image.new("RGB", (28, 36), "green").save(sample, format=fmt)
            encoded = base64.b64encode(sample.getvalue().ljust(1024 * 1024, b"\0")).decode()
            normalized = self.client.post(preview, json={"logo": encoded}).json()["logo"]
            self.assertTrue(normalized.startswith("data:image/png;base64,"))
        oversized = io.BytesIO()
        Image.new("RGB", (2000, 2001), "green").save(oversized, format="PNG")
        for key, raw in (("logo", gif + b"0"), ("poster", animation.getvalue()), ("logo", b"not an image"),
                         ("logo", oversized.getvalue()), ("poster", sample.getvalue().ljust(512 * 1024 + 1, b"\0"))):
            payload = {key: base64.b64encode(raw).decode()}
            self.assertEqual(self.client.post(preview, json=payload).status_code, 400)
            self.assertEqual(self.client.put(url, json=payload).status_code, 400)
        self.assertEqual(self.client.get(url).json(), before)
        saved = self.client.put(url, json={"name": "新品牌", "logo": logo}).json()
        self.assertEqual(saved["logo"], expected)
        inherited = self.client.post(links, json={"name": "沿用工作台"}).json()
        self.assertEqual(self.client.put(url, json={"logo": ""}).json()["logo"], "")
        custom = self.client.post(links, json={"name": "单独设置", "brand_logo": logo}).json()
        for link in (inherited, custom):
            public = self.client.post(f"/api/public/shares/{link['token']}", json={}).json()
            self.assertEqual(public["share"]["brand_logo"], expected)
        too_large = base64.b64encode(gif + b"0").decode()
        self.assertEqual(self.client.post(links, json={"name": "超限", "brand_logo": too_large}).status_code, 400)

    def test_share_can_pin_a_version_and_set_customer_branding(self) -> None:
        import base64

        project = state.workspaces.create_project("指定交付版本", "", "#7c8cff", None)
        uploaded = self.client.post("/api/uploads", content=b"release", headers={"X-Filename": "pinned-release.txt"})
        file = uploaded.json()["file"]
        asset = state.workspaces.create_asset(project["id"], file, None, "客户版", None)
        foreign = state.workspaces.create_asset(project["id"], file, None, "另一素材", None)
        path = f"/api/projects/{project['id']}/shares"
        logo = io.BytesIO()
        Image.new("RGB", (80, 40), "#345678").save(logo, format="PNG")
        data = {
            "name": "交付",
            "asset_id": asset["id"],
            "version_id": asset["cover_version_id"],
            "access_code": "delivery-code",
            "share_origin": "https://review.example.com",
            "brand_name": "品牌",
            "brand_color": "#345678",
            "brand_logo": base64.b64encode(logo.getvalue()).decode(),
        }
        for invalid, status in (
            ({"version_id": foreign["cover_version_id"]}, 409),
            ({"can_view_versions": True}, 400),
            ({"share_origin": "https://review.example.com/invalid"}, 400),
            ({"brand_logo": base64.b64encode(b"<svg/>").decode()}, 400),
        ):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.client.post(path, json=data | invalid).status_code, status)
        share = self.client.post(path, json=data)
        self.assertEqual(share.status_code, 201, share.text)
        share = share.json()
        self.assertEqual(share["public_url"], "https://review.example.com" + share["url"])
        self.assertTrue(share["qr_image"].startswith("data:image/png;base64,"))

        next_version = state.workspaces.add_version(asset["id"], file, "内部修订", "", None)
        public_url = f"/api/public/shares/{share['token']}"
        self.assertEqual(self.client.post(public_url, json={}).status_code, 401)
        public = self.client.post(public_url, json={"access_code": "delivery-code"}).json()
        self.assertEqual([item["id"] for item in public["assets"][0]["versions"]], [asset["cover_version_id"]])
        self.assertNotIn("current_version_id", public["assets"][0])
        all_share = self.client.post(path, json={"asset_id": asset["id"], "name": "全部版本", "can_view_versions": True}).json()
        state.workspaces.update_version(asset["cover_version_id"], {"make_current": True})
        all_asset = self.client.post(f"/api/public/shares/{all_share['token']}", json={}).json()["assets"][0]
        self.assertEqual([item["id"] for item in all_asset["versions"]], [next_version["id"], asset["cover_version_id"]])
        self.assertEqual(all_asset["current_version_id"], asset["cover_version_id"])
        self.assertEqual(public["share"]["brand_name"], "品牌")
        self.assertEqual(public["share"]["brand_color"], "#345678")
        self.assertTrue(public["share"]["brand_logo"].startswith("data:image/png;base64,"))
        comment = {"asset_id": asset["id"], "access_code": "delivery-code", "body": "确认", "guest_name": "客户"}
        self.assertEqual(self.client.post(public_url + "/comments", json=comment | {"version_id": next_version["id"]}).status_code, 404)
        posted = self.client.post(public_url + "/comments", json=comment)
        self.assertEqual(posted.json()["version_id"], asset["cover_version_id"])

    def test_project_timed_review_exports_use_version_fps_and_start(self) -> None:
        from xml.etree import ElementTree
        project_id = state.workspaces.create_project("剪辑导出", "", "#7c8cff", None)["id"]
        # This synthetic file receives explicit timing metadata below. Do not
        # let its asynchronous indexer overwrite that fixture while exporting.
        with patch.object(state.tasks, "_enqueue", new=AsyncMock()):
            upload = self.client.post("/api/uploads", content=b"marker fixture", headers={"X-Filename": "version-A.mp4"})
        file = upload.json()["file"]
        state.database.execute(
            """UPDATE files SET duration = 10, metadata_json = '{"frame_rate":29.97}' WHERE id = ?""",
            (file["id"],),
        )
        asset = state.workspaces.create_asset(project_id, state.database.get_file(file["id"]), None, "客户 & 样片", None)
        state.workspaces.add_comment(asset["id"], asset["cover_version_id"], "在 2 秒处 & 保留转场", "range",
                                     2, 3, None, None, [], "team", None, "客户")
        path = f"/api/projects/{project_id}/review-export"
        options = {"timeline_start": "01:00:00:00", "drop_frame": "true"}
        probed = {"duration": 10, "width": 640, "height": 360, "metadata": {
            "frame_rate": 29.97, "timecode": "01:00:00;00", "timecode_conflict": False}}
        with patch("app.services.extractors._probe_media", return_value=probed) as probe:
            xml = self.client.get(path, params=options | {"format": "premiere"})
            probe.assert_called_once()
        self.assertEqual(xml.status_code, 200)
        sequence = ElementTree.fromstring(xml.content).find("sequence")
        self.assertEqual(sequence.findtext("rate/timebase"), "30")
        self.assertEqual(sequence.findtext("rate/ntsc"), "TRUE")
        self.assertEqual(sequence.findtext("timecode/string"), "01:00:00;00")
        self.assertEqual(sequence.findtext(".//file/timecode/frame"), "107892")
        self.assertEqual(sequence.findtext("marker/in"), "60")
        self.assertEqual(sequence.findtext("marker/out"), "90")
        edl = self.client.get(path, params=options | {"format": "edl"})
        self.assertEqual(edl.status_code, 200)
        self.assertIn("01:00:02;00 01:00:03;00", edl.text)
        self.assertIn("|D:30", edl.text)
        with patch("app.services.extractors._probe_media", return_value=probed) as probe:
            fcpxml = self.client.get(path, params=options | {"format": "fcpxml"})
            probe.assert_called_once()
        self.assertEqual(fcpxml.status_code, 200, fcpxml.text)
        fcp = ElementTree.fromstring(fcpxml.content)
        self.assertEqual(fcp.find(".//sequence").get("tcFormat"), "DF")
        self.assertEqual(fcp.find(".//marker").get("duration"), "1001/30000s")
        self.assertIn("在 2 秒处", fcp.find(".//marker").get("note"))
        self.assertNotEqual(fcp.find(".//asset-clip").get("start"), "0s")
        with patch("app.services.extractors._probe_media", return_value={}):
            rejected = self.client.get(path, params={"format": "fcpxml"})
            self.assertEqual(rejected.status_code, 400)
            self.assertIn("原片帧率", rejected.text)
        self.assertNotIn("timecode", state.database.get_file(file["id"])["metadata_json"])
        second = state.workspaces.add_version(asset["id"], state.database.get_file(file["id"]), "重剪", "", None)
        state.workspaces.add_comment(asset["id"], second["id"], "新版", "point", 5, None, None, None, [], "team", None)
        package = self.client.get(path, params={"format": "edl"})
        self.assertEqual(package.headers["Content-Type"], "application/zip")
        with zipfile.ZipFile(io.BytesIO(package.content)) as archive:
            self.assertEqual(len(archive.namelist()), 2)

        state.database.execute("UPDATE files SET metadata_json = '{}' WHERE id = ?", (file["id"],))
        with patch("app.services.extractors._probe_media", return_value=probed) as probe:
            legacy_edl = self.client.get(path, params=options | {"format": "edl"})
            self.assertEqual(legacy_edl.status_code, 200)
            probe.assert_called_once()
            with zipfile.ZipFile(io.BytesIO(legacy_edl.content)) as archive:
                self.assertTrue(all(b"FCM: DROP FRAME" in archive.read(name) for name in archive.namelist()))
        with patch("app.services.extractors._probe_media", return_value={}):
            for export_format in ("edl", "premiere"):
                rejected = self.client.get(path, params={"format": export_format})
                self.assertEqual(rejected.status_code, 400)
        self.assertEqual(state.database.get_file(file["id"])["metadata_json"], "{}")

        stored = probed["metadata"] | {"audio_codec": "pcm_s16le"}
        complete = stored | {"audio_streams": [{"channels": 2, "layout": "stereo", "sample_rate": 48000}]}
        for metadata, channels, probes in [(stored, 2, 1), (complete, 2, 0), (stored | {"audio_codec": None}, 0, 0)]:
            with self.subTest(metadata=metadata):
                snapshot = json.dumps(metadata)
                state.database.execute("UPDATE files SET metadata_json = ? WHERE id = ?", (snapshot, file["id"]))
                with patch("app.services.extractors._probe_media", return_value=probed | {"metadata": complete}) as probe:
                    response = self.client.get(path, params=options | {"format": "premiere"})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(probe.call_count, probes)
                with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                    self.assertEqual(len(archive.namelist()), 2)
                    for name in archive.namelist():
                        xml = ElementTree.fromstring(archive.read(name))
                        self.assertEqual(len(xml.findall("./sequence/media/audio/track/clipitem")), channels)
                self.assertEqual(state.database.get_file(file["id"])["metadata_json"], snapshot)

    def test_review_selection_is_bounded_by_access_version_and_filters(self) -> None:
        project_id = state.workspaces.create_project("按意见导出", "", "#7c8cff", None)["id"]
        uploaded = self.client.post("/api/uploads", content=b"sample", headers={"X-Filename": "selection.txt"})
        file = uploaded.json()["file"]
        asset = state.workspaces.create_asset(project_id, file, None, "审阅素材", None)
        version = asset["cover_version_id"]
        older = state.workspaces.add_version(asset["id"], file, "其他版本", "", None)["id"]
        endpoint = f"/api/assets/{asset['id']}/comments"

        def post(text, **values):
            response = self.client.post(endpoint, json={"body": text, "visibility": "external", **values})
            self.assertEqual(response.status_code, 201, response.text)
            return response.json()["id"]

        first = post("第一处", version_id=version)
        second = post("第二处", version_id=version)
        reply = post("客户补充", version_id=version, parent_id=first)
        shared = post("通用意见")
        internal = post("团队沟通", version_id=version, visibility="team")
        other = post("另一版", version_id=older)
        path = f"/api/projects/{project_id}/review-export/selection"
        options = {"format": "print", "scope": "external", "sort": "newest",
                   "asset_id": asset["id"], "version_id": version}

        def selected(ids, **changes):
            return self.client.post(path, params=options | changes, json=ids)

        result = selected([first, shared])
        self.assertEqual(result.status_code, 200, result.text)
        bodies = [row["body"] for row in result.json()["items"]]
        self.assertEqual(len(bodies), 2)
        self.assertEqual(bodies[0], "通用意见")
        self.assertIn("第一处", bodies[1])
        self.assertIn("客户补充", bodies[1])
        for ids in ([first, other], [internal], [reply], [first, first], [999999]):
            self.assertEqual(selected(ids).status_code, 409)
        for ids in ([], [0], ["1"], [True], [first] * 10001):
            self.assertEqual(selected(ids).status_code, 422)
        self.assertEqual(selected([shared], version_id=999999).status_code, 409)
        self.assertEqual(selected([second], status="resolved").status_code, 409)
        self.assertEqual(self.client.post(path, json=[first]).status_code, 400)
        with patch("app.main.settings", replace(settings, api_token="private-review-token")):
            self.assertEqual(self.client.post(path, params=options, json=[first],
                                             headers={"Authorization": "Bearer invalid"}).status_code, 401)

    def test_review_reply_visibility_and_filtered_exports(self) -> None:
        project_id = state.workspaces.create_project("评论回复验收", "", "#7c8cff", None)["id"]
        uploaded = self.client.post("/api/uploads", content=b"sample", headers={"X-Filename": "review-thread.txt"})
        asset = state.workspaces.create_asset(project_id, uploaded.json()["file"], None, "审阅素材", None)
        asset_id, version_id = asset["id"], asset["cover_version_id"]
        endpoint = f"/api/assets/{asset_id}/comments"
        root = {"version_id": version_id, "x": 0.4, "y": 0.6}
        internal = self.client.post(endpoint, json=root | {"body": "仅内部的意见"}).json()
        external = self.client.post(endpoint, json=root | {"body": "对外的主意见", "visibility": "external"}).json()
        share = self.client.post(f"/api/projects/{project_id}/shares", json={
            "name": "客户链接", "asset_id": asset_id, "can_comment": True,
        }).json()
        public = f"/api/public/shares/{share['token']}"
        reply = {"asset_id": asset_id, "version_id": version_id, "guest_name": "客户", "body": "客户已补充"}
        self.assertEqual(self.client.post(public + "/comments", json=reply | {"parent_id": internal["id"]}).status_code, 409)
        posted = self.client.post(public + "/comments", json=reply | {"parent_id": external["id"]})
        self.assertEqual(posted.status_code, 201, posted.text)
        self.assertIsNone(posted.json()["x"])
        self.assertEqual(posted.json()["parent_id"], external["id"])
        self.assertEqual(self.client.put(f"/api/comments/{external['id']}/resolve", json={"resolved": True}).status_code, 200)
        self.assertEqual(self.client.delete(f"/api/comments/{external['id']}").status_code, 409)
        comments = self.client.post(public, json={}).json()["assets"][0]["comments"]
        self.assertEqual([item["id"] for item in comments], [external["id"], posted.json()["id"]])
        exported = self.client.get(f"/api/projects/{project_id}/review-export", params={
            "asset_id": asset_id, "version_id": version_id, "status": "resolved",
        })
        self.assertEqual(exported.status_code, 200, exported.text)
        self.assertIn("对外的主意见", exported.text)
        self.assertIn("客户已补充", exported.text)
        self.assertNotIn("仅内部的意见", exported.text)
        state.database.execute(
            "INSERT INTO comment_attachments(comment_id,name,original_name,mime,size_bytes,created_at) VALUES(?,?,?,?,?,?)",
            (posted.json()["id"], "private-storage-name", "客户参考.png", "image/png", 123, "2026-12-01"),
        )
        prompt = self.client.get(f"/api/projects/{project_id}/review-export", params={
            "format": "prompt", "asset_id": asset_id, "version_id": version_id,
            "status": "resolved", "scope": "external",
        })
        self.assertEqual(prompt.status_code, 200, prompt.text)
        self.assertEqual(prompt.headers["cache-control"], "no-store")
        self.assertIn("客户已补充", prompt.text)
        self.assertIn("客户参考.png", prompt.text)
        self.assertIn('"x": 0.4', prompt.text)
        self.assertNotIn("private-storage-name", prompt.text)
        self.assertNotIn("仅内部的意见", prompt.text)
        self.assertNotIn(share["token"], prompt.text)
        with patch("app.main.settings", replace(settings, api_token="private-review-token")):
            self.assertEqual(self.client.get(f"/api/projects/{project_id}/review-export?format=prompt",
                                            headers={"Authorization": "Bearer invalid"}).status_code, 401)

    def test_project_status_removal_requires_explicit_migration(self) -> None:
        project_id = state.workspaces.create_project("状态配置验收", "", "#7c8cff", None)["id"]
        uploaded = self.client.post("/api/uploads", content=b"sample", headers={"X-Filename": "status-migration.txt"})
        file = uploaded.json()["file"]
        asset = state.workspaces.create_asset(project_id, file, None, "已有素材", None)
        endpoint = f"/api/projects/{project_id}/statuses"
        payload = {"items": [{"key": "checking", "name": "校对", "color": "#174d77"}]}
        self.assertEqual(self.client.put(endpoint, json=payload).status_code, 400)
        self.assertEqual(state.workspaces.asset_detail(asset["id"])["status"], "draft")
        response = self.client.put(endpoint, json=payload | {"replacement_status": "checking"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(state.workspaces.asset_detail(asset["id"])["status"], "checking")
        self.assertEqual(state.workspaces.create_asset(project_id, file, None, "新素材", None)["status"], "checking")

    def test_project_capture_key_only_uploads_to_issuing_project_and_can_be_revoked(self) -> None:
        from app.security import hash_password, token_digest
        user = state.database.create_user("clipper-test", "采集账号", hash_password("test-password-only"), "member", [])
        project = state.workspaces.create_project("关键素材", "", "#7c8cff", user["id"])
        other = state.workspaces.create_project("独立素材", "", "#7c8cff", None)
        session = "clipper-test-session"
        state.database.create_session(user["id"], token_digest(session), (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat())
        auth = {"Authorization": f"Bearer {session}"}
        path = f"/api/projects/{project['id']}/capture-keys"
        created = self.client.post(path, headers=auth, json={})
        self.assertEqual(created.status_code, 201)
        key = created.json()
        capture = {"Authorization": f"Bearer {key['token']}", "X-Filename": "clipper-test.png"}
        self.assertEqual(self.client.get(path, headers=capture).status_code, 401)
        png = io.BytesIO()
        Image.new("RGB", (32, 32)).save(png, "PNG")
        result = self.client.post("/api/capture/images", headers=capture, content=png.getvalue())
        self.assertEqual(result.status_code, 201)
        self.assertEqual(result.json()["project_id"], project["id"])
        self.assertEqual(state.workspaces.list_assets(other["id"])["total"], 0)
        self.assertEqual(self.client.delete(f"{path}/{key['id']}", headers=auth).status_code, 200)
        self.assertEqual(self.client.post("/api/capture/images", headers=capture, content=png.getvalue()).status_code, 401)

    def test_capture_context_folder_tags_svg_and_revocation(self) -> None:
        from app.security import hash_password, token_digest
        from urllib.parse import quote
        user = state.database.create_user("clipper-rich", "采集账号", hash_password("test-password-only"), "member", [])
        project = state.workspaces.create_project("采集项目", "", "#7c8cff", user["id"])
        other = state.workspaces.create_project("其他项目", "", "#7c8cff", None)
        folder = state.workspaces.create_folder(project["id"], "参考", None)
        foreign = state.workspaces.create_folder(other["id"], "保密", None)
        session = "clipper-rich-session"
        state.database.create_session(user["id"], token_digest(session), (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat())
        auth = {"Authorization": f"Bearer {session}"}
        key_path = f"/api/projects/{project['id']}/capture-keys"
        key = self.client.post(key_path, headers=auth, json={}).json()
        capture = {"Authorization": f"Bearer {key['token']}"}
        context = self.client.get("/api/capture/context", headers=capture)
        self.assertEqual(context.status_code, 200, context.text)
        self.assertEqual(context.json()["project"]["id"], project["id"])
        self.assertEqual([row["id"] for row in context.json()["folders"]], [folder["id"]])
        svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="64" height="32"><rect width="64" height="32" fill="red"/></svg>'
        headers = capture | {"X-Filename":"reference.svg", "X-Capture-Folder":str(folder["id"]),
                             "X-Capture-Tags":quote(json.dumps(["产品摄影", "Warm", "warm"]))}
        result = self.client.post("/api/capture/images", headers=headers, content=svg)
        self.assertEqual(result.status_code, 201, result.text)
        row = state.database.fetchone("SELECT folder_id FROM assets WHERE id=?", (result.json()["asset_id"],))
        self.assertEqual(row["folder_id"], folder["id"])
        tags = state.database.fetchall("SELECT name FROM project_asset_tags WHERE asset_id=?", (result.json()["asset_id"],))
        self.assertEqual({row["name"] for row in tags}, {"产品摄影", "Warm", "网页采集"})
        stored = state.database.fetchone("SELECT f.path FROM files f JOIN asset_versions av ON av.file_id=f.id WHERE av.asset_id=?", (result.json()["asset_id"],))
        self.assertEqual(Path(stored["path"]).read_bytes(), svg)
        for changes, content in [({"X-Capture-Folder":str(foreign["id"])},svg),
                                 ({"X-Capture-Tags":"[42]"},svg),
                                 ({}, b'<svg xmlns="http://www.w3.org/2000/svg"><script>1</script></svg>')]:
            response = self.client.post("/api/capture/images", headers=headers | changes, content=content)
            self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(state.workspaces.list_assets(project["id"])["total"], 1)
        self.assertEqual(state.workspaces.list_assets(other["id"])["total"], 0)
        self.assertEqual(self.client.delete(f"{key_path}/{key['id']}", headers=auth).status_code, 200)
        self.assertEqual(self.client.get("/api/capture/context", headers=capture).status_code, 401)

    def test_capture_prompt_is_scoped_bounded_and_does_not_store_material(self) -> None:
        from app.main import CAPTURE_PROMPT_ATTEMPTS, _integration_vision_slot
        from app.security import hash_password, token_digest
        user = state.database.create_user("prompt-capture", "提示词", hash_password("test-password-only"), "member", [])
        project = state.workspaces.create_project("提示词测试", "", "#7c8cff", user["id"])
        state.database.create_session(user["id"], token_digest("prompt-session"), (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat())
        auth = {"Authorization": "Bearer prompt-session"}
        path = f"/api/projects/{project['id']}/capture-keys"
        key = self.client.post(path, headers=auth, json={}).json()
        capture = {"Authorization": f"Bearer {key['token']}"}
        png = io.BytesIO();Image.new("RGB", (32, 24), "blue").save(png, "PNG")
        try:
            with patch.object(state.ai, "analyze_image", return_value="蓝色背景，简洁构图。") as model:
                self.assertEqual(self.client.post("/api/capture/prompt", content=png.getvalue()).status_code, 401)
                self.assertEqual(self.client.post("/api/capture/prompt", headers=capture, params={"preference":"x" * 601}, content=png.getvalue()).status_code, 422)
                self.assertEqual(self.client.post("/api/capture/prompt", headers=capture, content=b"x" * (8*1024*1024+1)).status_code, 413)
                model.assert_not_called()
                result = self.client.post("/api/capture/prompt", headers=capture, params={"preference":"重点描述配色"}, content=png.getvalue())
                self.assertEqual(result.status_code, 200, result.text)
                self.assertEqual(result.json()["prompt"], "蓝色背景，简洁构图。")
                self.assertFalse(result.json()["stored"])
                self.assertIn("重点描述配色", model.call_args.args[1])
                self.assertEqual(state.workspaces.list_assets(project["id"])["total"], 0)
                _integration_vision_slot.acquire()
                try:self.assertEqual(self.client.post("/api/capture/prompt", headers=capture, content=png.getvalue()).status_code, 503)
                finally:_integration_vision_slot.release()
                while len(CAPTURE_PROMPT_ATTEMPTS.get(str(user["id"]), [])) < 10:
                    self.assertEqual(self.client.post("/api/capture/prompt", headers=capture, content=png.getvalue()).status_code, 200)
                self.assertEqual(self.client.post("/api/capture/prompt", headers=capture, content=png.getvalue()).status_code, 429)
                self.client.delete(f"{path}/{key['id']}", headers=auth)
                self.assertEqual(self.client.post("/api/capture/prompt", headers=capture, content=png.getvalue()).status_code, 401)
        finally:CAPTURE_PROMPT_ATTEMPTS.pop(str(user["id"]), None)

    def test_watermark_resolution_per_share_and_older_clients(self) -> None:
        from app.security import token_digest

        project = state.workspaces.create_project("水印清晰度", "", "#7c8cff", None)
        url = f"/api/projects/{project['id']}/shares"
        brand_url = "/api/branding/workspace"
        original = state.database.get_setting("workspace_branding", {})
        self.addCleanup(state.database.set_setting, "workspace_branding", original)

        def share_options(**kwargs):
            data = {"name": "样片", "file_watermark": True, "watermark_text": "QA", **kwargs}
            response = self.client.post(url, json=data)
            self.assertEqual(response.status_code, 201, response.text)
            link = response.json()
            options = state.workspaces.share_options(link["id"])
            self.assertEqual(state.workspaces.share_by_token(link["token"])["id"], link["id"])
            legacy_lookup = state.database.fetchone("SELECT id FROM share_links WHERE token_hash=?",
                                                    (token_digest(link["token"]),))
            self.assertEqual(legacy_lookup is None, "watermark_resolution" in options)
            return options

        self.assertEqual(self.client.put(brand_url, json={"watermark_resolution": "480p"}).status_code, 200)
        self.client.put(brand_url, json={"name": "旧版设置页"})
        self.assertEqual(self.client.get(brand_url).json()["watermark_resolution"], "480p")
        saved = share_options()
        self.assertEqual(saved["watermark_resolution"], "480p")
        self.assertEqual(share_options(watermark_resolution="1080p")["watermark_resolution"], "1080p")
        self.assertNotIn("watermark_resolution", share_options(watermark_resolution="auto"))
        self.assertNotIn("watermark_resolution", share_options(file_watermark=False))
        self.assertEqual(self.client.post(url, json={"name": "样片", "watermark_resolution": "8k"}).status_code, 422)
        conflict = self.client.post(url, json={"name": "样片", "file_watermark": True, "watermark_text": "QA",
                                               "cloud_quality": "720p"})
        self.assertEqual(conflict.status_code, 400)
        self.assertIn("480p", conflict.json()["detail"])

    def test_watermark_video_dimensions(self) -> None:
        from app.services.share_watermarks import _video_frame_size
        for width, height, aspect, rotation, profile, expected in [
            (1920, 1080, "1:1", 0, "480p", (854, 480)),
            (1920, 1080, "1:1", -90, "480p", (480, 854)),
            (1080, 1920, "1:1", 0, "720p", (720, 1280)),
            (720, 576, "16:15", 0, "480p", (640, 480)),
            (1080, 1080, "1:1", 0, "720p", (720, 720)),
            (320, 240, "N/A", 0, "1080p", (320, 240)),
        ]:
            with self.subTest(width=width, height=height, profile=profile, rotation=rotation):
                self.assertEqual(_video_frame_size({"width": width, "height": height, "sample_aspect_ratio": aspect,
                                                   "side_data_list": [{"rotation": rotation}]}, profile), expected)

    def test_project_watermarked_share_exposes_only_derived_file(self) -> None:
        project = state.workspaces.create_project("样片水印", "", "#7c8cff", None)
        png = io.BytesIO()
        Image.new("RGB", (320, 160), "white").save(png, "PNG")
        data = png.getvalue()
        upload = self.client.post("/api/uploads", content=data, headers={"X-Filename": "share-watermark-fixture.png"})
        file_id = upload.json()["file"]["id"]
        asset = state.workspaces.create_asset(project["id"], state.database.get_file(file_id), None, "水印测试", None)
        share = self.client.post(f"/api/projects/{project['id']}/shares", json={
            "name": "带水印", "asset_ids": [asset["id"]], "file_watermark": True,
            "watermark_text": "REVIEW", "can_download": True, "visible_fields": [],
        })
        self.assertEqual(share.status_code, 201)
        path = f"/api/public/shares/{share.json()['token']}"
        for _ in range(80):
            result = self.client.post(path, json={"asset_id": asset["id"]})
            self.assertEqual(result.status_code, 200)
            version = result.json()["assets"][0]["versions"][0]
            if version["watermark_status"] == "ready":
                break
            self.assertEqual(version["watermark_status"], "pending")
            self.assertEqual((version["media_url"], version["download_url"]), ("", ""))
            time.sleep(.05)
        self.assertEqual(version["watermark_status"], "ready")
        download = self.client.get(version["download_url"])
        self.assertEqual(download.headers["Content-Type"], "image/jpeg")
        self.assertIn("watermarked", download.headers["Content-Disposition"])
        with Image.open(io.BytesIO(download.content)) as derived:
            self.assertEqual(derived.size, (320, 160))
            region = derived.convert("L").crop((170, 128, 308, 150))
            self.assertGreater(sum(region.histogram()[:155]), 500)
        self.assertEqual(Path(state.database.get_file(file_id)["path"]).read_bytes(), data)

    @patch.dict("app.main.BOOTSTRAP_ATTEMPTS", clear=True)
    def test_new_account_respects_disabled_state_on_first_save(self) -> None:
        owner = self.client.post("/api/auth/bootstrap", json={
            "username": "access-manager", "display_name": "管理员", "password": "fixture-password",
        })
        self.assertEqual(owner.status_code, 201)
        headers = {"Authorization": f"Bearer {owner.json()['token']}"}
        credentials = {"username": f"inactive-{time.time_ns()}", "password": "strong-password"}
        profile = {"display_name": "待启用成员", "role": "member", "library_ids": []}
        created = self.client.post("/api/users", headers=headers, json={**credentials, **profile, "enabled": False})
        self.assertEqual(created.status_code, 201)
        self.assertFalse(created.json()["enabled"])
        self.assertEqual(self.client.post("/api/auth/login", json=credentials).status_code, 401)
        enabled = self.client.put(
            f"/api/users/{created.json()['id']}", headers=headers, json={**profile, "enabled": True},
        )
        self.assertEqual(enabled.status_code, 200)
        self.assertTrue(enabled.json()["enabled"])
        self.assertEqual(self.client.post("/api/auth/login", json=credentials).status_code, 200)

    def test_local_user_login_and_library_permissions(self) -> None:
        username = f"member-{time.time_ns()}"
        libraries = self.client.get("/api/libraries").json()
        visible_library = libraries[0]["id"]
        created = self.client.post("/api/users", json={
            "username": username,
            "display_name": "测试成员",
            "password": "strong-password",
            "role": "member",
            "library_ids": [visible_library],
        })
        self.assertEqual(created.status_code, 201)
        login = self.client.post("/api/auth/login", json={"username": username, "password": "strong-password"})
        self.assertEqual(login.status_code, 200)
        headers = {"Authorization": f"Bearer {login.json()['token']}"}
        visible = self.client.get("/api/libraries", headers=headers)
        self.assertEqual([item["id"] for item in visible.json()], [visible_library])
        self.assertEqual(self.client.get("/api/users", headers=headers).status_code, 403)

    def test_operations_backup_and_people_endpoints(self) -> None:
        status = self.client.get("/api/operations/status")
        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.json()["database"]["quick_check"], "ok")
        backup = self.client.post("/api/operations/backups")
        self.assertEqual(backup.status_code, 201)
        backup_path = settings.data_dir / "backups" / backup.json()["name"]
        self.assertTrue(backup_path.is_file())
        self.assertTrue(backup_path.with_suffix(".db.verified").is_file())
        self.assertEqual(backup_path.stat().st_mode & 0o077, 0)
        people = self.client.get("/api/people")
        self.assertEqual(people.status_code, 200)
        self.assertIn("items", people.json())
        watcher = self.client.get("/api/system/watcher")
        self.assertEqual(watcher.status_code, 200)
        snapshots = self.client.get("/api/operations/vector-snapshots")
        self.assertEqual(snapshots.status_code, 200)
        self.assertIn("collection", snapshots.json())

    def test_index_consistency_unavailable_is_clean_503(self) -> None:
        with (
            patch.object(state.vectors, "file_point_counts", side_effect=RuntimeError("qdrant offline")),
            self.assertLogs("app.main", level="WARNING") as captured,
        ):
            response = self.client.get("/api/operations/index-consistency")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "向量数据库不可用，暂时无法核对索引一致性")
        self.assertTrue(any("Index consistency check unavailable" in line for line in captured.output))

    def test_personal_library_search_album_and_conversation_endpoints(self) -> None:
        file_row = state.database.fetchone("SELECT * FROM files ORDER BY id LIMIT 1")
        self.assertIsNotNone(file_row)
        username = f"personal-{time.time_ns()}"
        created = self.client.post("/api/users", json={
            "username": username,
            "display_name": "个人功能测试",
            "password": "strong-password",
            "role": "member",
            "library_ids": [file_row["library_id"]],
        })
        self.assertEqual(created.status_code, 201)
        login = self.client.post("/api/auth/login", json={"username": username, "password": "strong-password"})
        headers = {"Authorization": f"Bearer {login.json()['token']}"}

        favorite = self.client.put(f"/api/files/{file_row['id']}/favorite", params={"enabled": True}, headers=headers)
        self.assertEqual(favorite.status_code, 200)
        tags = self.client.put(
            f"/api/files/{file_row['id']}/tags",
            json={"tags": ["重要", "测试"]},
            headers=headers,
        )
        self.assertEqual(tags.json()["tags"], ["重要", "测试"])
        filtered = self.client.get("/api/files", params={"favorite": True, "tag": "重要"}, headers=headers)
        self.assertTrue(any(item["id"] == file_row["id"] for item in filtered.json()["items"]))

        album = self.client.post("/api/smart-albums", json={
            "name": "重要资料",
            "query": file_row["name"],
            "kind": file_row["kind"],
            "filters": {"favorite": True, "tag": "重要"},
        }, headers=headers)
        self.assertEqual(album.status_code, 201)
        album_items = self.client.get(f"/api/smart-albums/{album.json()['id']}/items", headers=headers)
        self.assertEqual(album_items.status_code, 200)
        self.assertEqual(album_items.json()["album"]["name"], "重要资料")

        with patch.object(state.ai, "answer", return_value="这是本地资料中的测试答案。"):
            answer = self.client.post("/api/ask", json={"question": file_row["name"]}, headers=headers)
        self.assertEqual(answer.status_code, 200)
        conversation_id = answer.json()["conversation_id"]
        self.assertIsNotNone(conversation_id)
        conversation = self.client.get(f"/api/conversations/{conversation_id}", headers=headers)
        self.assertEqual(conversation.status_code, 200)
        self.assertEqual(len(conversation.json()["messages"]), 2)

    def test_project_review_share_and_export_endpoints(self) -> None:
        upload = self.client.post(
            "/api/uploads",
            content=b"workspace media",
            headers={"X-Filename": "workspace-media.txt"},
        )
        self.assertEqual(upload.status_code, 201)
        file_id = upload.json()["file"]["id"]
        project = self.client.post("/api/projects", json={
            "name": "端到端项目",
            "description": "项目审阅测试",
            "color": "#7c8cff",
        })
        self.assertEqual(project.status_code, 201)
        project_id = project.json()["id"]
        folder = self.client.post(f"/api/projects/{project_id}/folders", json={
            "name": "交付",
            "parent_id": None,
        })
        self.assertEqual(folder.status_code, 201)
        asset = self.client.post(f"/api/projects/{project_id}/assets", json={
            "file_id": file_id,
            "folder_id": folder.json()["id"],
            "title": "测试素材",
        })
        self.assertEqual(asset.status_code, 201)
        asset_id = asset.json()["id"]
        version_id = asset.json()["versions"][0]["id"]
        comment = self.client.post(f"/api/assets/{asset_id}/comments", json={
            "version_id": version_id,
            "body": "请修改这里",
            "comment_type": "point",
            "time_start": 1.5,
            "drawing": [{"points": [{"x": 0.1, "y": 0.2}, {"x": 0.3, "y": 0.4}]}],
            "visibility": "external",
        })
        self.assertEqual(comment.status_code, 201)
        tasks = self.client.get(f"/api/projects/{project_id}/review-tasks")
        self.assertEqual(tasks.json()["total"], 1)
        qc = self.client.get(f"/api/assets/{asset_id}/qc")
        self.assertEqual(qc.status_code, 200)
        share = self.client.post(f"/api/projects/{project_id}/shares", json={
            "asset_id": asset_id,
            "name": "客户审阅",
            "can_comment": True,
            "can_view_versions": True,
            "watermark_text": "仅供审阅",
            "brand_name": "测试品牌",
        })
        self.assertEqual(share.status_code, 201)
        token = share.json()["token"]
        public = self.client.post(f"/api/public/shares/{token}", json={"access_code": ""})
        self.assertEqual(public.status_code, 200)
        self.assertEqual(public.json()["assets"][0]["title"], "测试素材")
        guest = self.client.post(f"/api/public/shares/{token}/comments", json={
            "asset_id": asset_id,
            "version_id": version_id,
            "guest_name": "客户",
            "body": "可以交付",
            "access_code": "",
        })
        self.assertEqual(guest.status_code, 201)
        csv_export = self.client.get(f"/api/projects/{project_id}/review-export?format=csv")
        self.assertEqual(csv_export.status_code, 200)
        self.assertIn("请修改这里", csv_export.text)
        xml_export = self.client.get(f"/api/projects/{project_id}/review-export?format=fcpxml")
        self.assertEqual(xml_export.status_code, 200)
        self.assertIn("<fcpxml", xml_export.text)

        protected_share = self.client.post(f"/api/projects/{project_id}/shares", json={
            "asset_id": asset_id,
            "name": "口令审阅",
            "access_code": "correct-access-code",
            "can_comment": True,
        })
        protected_token = protected_share.json()["token"]
        PUBLIC_ACCESS_FAILURES.clear()
        try:
            for _ in range(10):
                rejected = self.client.post(
                    f"/api/public/shares/{protected_token}",
                    json={"access_code": "wrong-access-code"},
                )
                self.assertEqual(rejected.status_code, 401)
            blocked = self.client.post(
                f"/api/public/shares/{protected_token}",
                json={"access_code": "wrong-access-code"},
            )
            self.assertEqual(blocked.status_code, 429)
            self.assertIn("retry-after", blocked.headers)
        finally:
            PUBLIC_ACCESS_FAILURES.clear()

    def test_comment_attachments_visibility_scope_and_notifications(self) -> None:
        upload = self.client.post(
            "/api/uploads",
            content=b"attachment media",
            headers={"X-Filename": "attachment-media.txt"},
        )
        self.assertEqual(upload.status_code, 201)
        file_id = upload.json()["file"]["id"]
        project = self.client.post("/api/projects", json={
            "name": "附件项目",
            "description": "评论附件测试",
            "color": "#7c8cff",
        })
        self.assertEqual(project.status_code, 201)
        project_id = project.json()["id"]
        asset = self.client.post(f"/api/projects/{project_id}/assets", json={
            "file_id": file_id,
            "title": "附件素材",
        })
        self.assertEqual(asset.status_code, 201)
        asset_id = asset.json()["id"]
        internal = self.client.post(f"/api/assets/{asset_id}/comments", json={
            "body": "团队内部意见",
            "visibility": "team",
        })
        self.assertEqual(internal.status_code, 201)
        internal_id = internal.json()["id"]
        external = self.client.post(f"/api/assets/{asset_id}/comments", json={
            "body": "外部可见意见",
            "visibility": "external",
        })
        self.assertEqual(external.status_code, 201)
        external_id = external.json()["id"]

        png = b"\x89PNG\r\n\x1a\n" + b"0" * 32
        attachment = self.client.post(
            f"/api/comments/{external_id}/attachments",
            content=png,
            headers={"X-Filename": "%E6%88%AA%E5%9B%BE.png"},
        )
        self.assertEqual(attachment.status_code, 201)
        self.assertEqual(attachment.json()["original_name"], "截图.png")
        stored = settings.data_dir / "comment-attachments" / attachment.json()["name"]
        self.assertTrue(stored.is_file())
        self.assertEqual(stored.read_bytes(), png)
        self.assertNotIn("/", attachment.json()["name"])
        bad_type = self.client.post(
            f"/api/comments/{external_id}/attachments",
            content=b"payload",
            headers={"X-Filename": "evil.exe"},
        )
        self.assertEqual(bad_type.status_code, 400)
        traversal = self.client.post(
            f"/api/comments/{external_id}/attachments",
            content=png,
            headers={"X-Filename": "../escape.png"},
        )
        self.assertEqual(traversal.status_code, 201)
        self.assertTrue((settings.data_dir / "comment-attachments" / traversal.json()["name"]).is_file())

        detail = self.client.get(f"/api/assets/{asset_id}")
        comments = {item["id"]: item for item in detail.json()["comments"]}
        self.assertEqual(len(comments[external_id]["attachments"]), 2)
        ticket_url = comments[external_id]["attachments"][0]["url"]
        downloaded = self.client.get(ticket_url)
        self.assertEqual(downloaded.status_code, 200)
        self.assertEqual(downloaded.content, png)

        share = self.client.post(f"/api/projects/{project_id}/shares", json={
            "asset_id": asset_id,
            "name": "附件审阅",
            "can_comment": True,
        })
        self.assertEqual(share.status_code, 201)
        token = share.json()["token"]
        public = self.client.post(f"/api/public/shares/{token}", json={"access_code": ""})
        self.assertEqual(public.status_code, 200)
        public_comments = public.json()["assets"][0]["comments"]
        self.assertEqual({item["body"] for item in public_comments}, {"外部可见意见"})
        public_attachment = public_comments[0]["attachments"][0]
        served = self.client.get(public_attachment["url"])
        self.assertEqual(served.status_code, 200)
        self.assertEqual(served.content, png)

        guest = self.client.post(f"/api/public/shares/{token}/comments", json={
            "asset_id": asset_id,
            "guest_name": "客户",
            "body": "外部附件意见",
            "access_code": "",
        })
        self.assertEqual(guest.status_code, 201)
        guest_attachment = self.client.post(
            f"/api/public/shares/{token}/comments/{guest.json()['id']}/attachments?access_code=",
            content=png,
            headers={"X-Filename": "guest.png"},
        )
        self.assertEqual(guest_attachment.status_code, 201)
        guest_stored = settings.data_dir / "comment-attachments" / guest_attachment.json()["name"]
        member_comment_attach = self.client.post(
            f"/api/public/shares/{token}/comments/{external_id}/attachments?access_code=",
            content=png,
            headers={"X-Filename": "guest.png"},
        )
        self.assertEqual(member_comment_attach.status_code, 404)
        internal_comment_attach = self.client.post(
            f"/api/public/shares/{token}/comments/{internal_id}/attachments?access_code=",
            content=png,
            headers={"X-Filename": "guest.png"},
        )
        self.assertEqual(internal_comment_attach.status_code, 404)

        csv_all = self.client.get(f"/api/projects/{project_id}/review-export?format=csv")
        self.assertIn("可见范围", csv_all.text)
        self.assertIn("团队内部意见", csv_all.text)
        csv_external = self.client.get(f"/api/projects/{project_id}/review-export?format=csv&scope=external")
        self.assertIn("外部可见意见", csv_external.text)
        self.assertNotIn("团队内部意见", csv_external.text)
        xml_team = self.client.get(f"/api/projects/{project_id}/review-export?format=fcpxml&scope=team")
        self.assertIn("【团队内部】", xml_team.text)
        self.assertNotIn("外部可见意见", xml_team.text)

        username = f"notify-{time.time_ns()}"
        created = self.client.post("/api/users", json={
            "username": username,
            "display_name": "通知用户",
            "password": "notify-password-1",
            "role": "admin",
        })
        self.assertEqual(created.status_code, 201)
        user_id = created.json()["id"]
        # users 表已有账号后匿名 owner 兜底失效，后续管理操作一律携带该管理员的会话
        login = self.client.post("/api/auth/login", json={
            "username": username,
            "password": "notify-password-1",
        })
        self.assertEqual(login.status_code, 200)
        headers = {"Authorization": f"Bearer {login.json()['token']}"}
        membership = self.client.put(f"/api/projects/{project_id}/members", json={
            "user_id": user_id,
            "role": "reviewer",
        }, headers=headers)
        self.assertEqual(membership.status_code, 200)
        guest_two = self.client.post(f"/api/public/shares/{token}/comments", json={
            "asset_id": asset_id,
            "guest_name": "客户",
            "body": "第二条外部意见",
            "access_code": "",
        })
        self.assertEqual(guest_two.status_code, 201)
        notifications = self.client.get("/api/notifications", headers=headers)
        self.assertEqual(notifications.status_code, 200)
        self.assertGreaterEqual(notifications.json()["unread"], 1)
        unread_id = next(
            item["id"] for item in notifications.json()["items"] if not item["read_at"]
        )
        read_one = self.client.post(
            f"/api/notifications/read?notification_id={unread_id}",
            headers=headers,
        )
        self.assertEqual(read_one.status_code, 200)
        read_all = self.client.post("/api/notifications/read", headers=headers)
        self.assertEqual(read_all.status_code, 200)
        self.assertEqual(
            self.client.get("/api/notifications", headers=headers).json()["unread"],
            0,
        )

        task_id = state.database.create_task("analyze_duplicates", {}, user_id=user_id)
        state.database.fail_task(task_id, "测试失败")
        retry = self.client.post(f"/api/tasks/{task_id}/retry", headers=headers)
        self.assertEqual(retry.status_code, 202)
        status = "pending"
        for _ in range(100):
            status = state.database.get_task(task_id)["status"]
            if status in {"completed", "failed", "cancelled"}:
                break
            time.sleep(0.03)
        self.assertEqual(status, "completed")
        task_notifications = state.database.fetchall(
            "SELECT * FROM notifications WHERE user_id = ? AND type = 'task.finished' AND target_id = ?",
            (user_id, str(task_id)),
        )
        self.assertEqual(len(task_notifications), 1)
        self.assertIn("完成", task_notifications[0]["title"])

        failed_task_id = state.database.create_task("unknown_for_notification_test", {}, user_id=user_id)
        state.database.fail_task(failed_task_id, "等待重试")
        failed_retry = self.client.post(f"/api/tasks/{failed_task_id}/retry", headers=headers)
        self.assertEqual(failed_retry.status_code, 202)
        failed_status = "pending"
        for _ in range(100):
            failed_status = state.database.get_task(failed_task_id)["status"]
            if failed_status in {"completed", "failed", "cancelled"}:
                break
            time.sleep(0.03)
        self.assertEqual(failed_status, "failed")
        failure_notifications = state.database.fetchall(
            "SELECT * FROM notifications WHERE user_id = ? AND type = 'task.finished' AND target_id = ?",
            (user_id, str(failed_task_id)),
        )
        self.assertEqual(len(failure_notifications), 1)
        self.assertIn("失败", failure_notifications[0]["title"])

        deleted = self.client.delete(f"/api/comments/{external_id}", headers=headers)
        self.assertEqual(deleted.status_code, 200)
        self.assertFalse(stored.exists())
        self.assertFalse((settings.data_dir / "comment-attachments" / traversal.json()["name"]).exists())
        removed = self.client.delete(f"/api/projects/{project_id}", headers=headers)
        self.assertEqual(removed.status_code, 200)
        self.assertFalse(guest_stored.exists())

    def test_project_inbox_collects_and_indexes_dropped_files(self) -> None:
        project = self.client.post("/api/projects", json={
            "name": f"入库项目-{time.time_ns()}",
            "description": "FTP 与 SMB 入库测试",
            "color": "#55d6a7",
        })
        self.assertEqual(project.status_code, 201)
        project_id = project.json()["id"]
        inbox = settings.ingest_root / f"project-{project_id}"
        inbox.mkdir(parents=True, exist_ok=True)
        dropped = inbox / "camera-drop.txt"
        dropped.write_text("从 NAS 入库箱投递的制作资料", encoding="utf-8")
        package = inbox / "eagle-library.eaglepack"
        with zipfile.ZipFile(package, "w") as archive:
            archive.writestr("nested/eagle-note.txt", "从 Eagle 素材包导入的资料")
        try:
            status = self.client.get(f"/api/projects/{project_id}/inbox")
            self.assertEqual(status.status_code, 200)
            self.assertEqual(status.json()["relative_path"], f"inbox/project-{project_id}")
            submitted = self.client.post(f"/api/projects/{project_id}/inbox/collect")
            self.assertEqual(submitted.status_code, 202)
            task_id = submitted.json()["task_id"]
            task_status = "pending"
            for _ in range(200):
                task = state.database.get_task(task_id)
                task_status = task["status"]
                if task_status in {"completed", "failed", "cancelled"}:
                    break
                time.sleep(0.03)
            self.assertEqual(task_status, "completed")
            assets = self.client.get(f"/api/projects/{project_id}/assets").json()["items"]
            self.assertTrue(any(item["file_name"] == dropped.name for item in assets))
            self.assertTrue(any(item["file_name"] == "eagle-note.txt" for item in assets))
            self.assertFalse(any(item["file_name"] == package.name for item in assets))
            indexed = state.database.fetchone("SELECT status FROM files WHERE path = ?", (str(dropped),))
            self.assertEqual(indexed["status"], "ready")
        finally:
            dropped.unlink(missing_ok=True)
            package.unlink(missing_ok=True)
            shutil.rmtree(inbox, ignore_errors=True)
            self.client.delete(f"/api/projects/{project_id}")


class SecurityHardeningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client_context = TestClient(app)
        cls.client = cls.client_context.__enter__()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client_context.__exit__(None, None, None)

    def tearDown(self) -> None:
        # 匿名 owner 兜底只在 users 表为空时生效，每个用例结束后清掉测试账号避免相互影响
        state.database.execute("DELETE FROM users")

    def _shared_asset(self, name: str) -> tuple[int, int]:
        upload = self.client.post(
            "/api/uploads",
            content=f"{name} media".encode(),
            headers={"X-Filename": f"security-{name}.txt"},
        )
        self.assertEqual(upload.status_code, 201)
        file_id = upload.json()["file"]["id"]
        project = self.client.post("/api/projects", json={
            "name": f"{name}-{time.time_ns()}",
            "color": "#7c8cff",
        })
        self.assertEqual(project.status_code, 201)
        project_id = project.json()["id"]
        asset = self.client.post(f"/api/projects/{project_id}/assets", json={
            "file_id": file_id,
            "title": f"{name}素材",
        })
        self.assertEqual(asset.status_code, 201)
        return project_id, asset.json()["id"]

    def test_public_comment_wrong_access_code_counts_toward_rate_limit(self) -> None:
        from app.main import PUBLIC_ATTACHMENT_ATTEMPTS, PUBLIC_COMMENT_ATTEMPTS

        project_id, asset_id = self._shared_asset("rate-limit")
        share = self.client.post(f"/api/projects/{project_id}/shares", json={
            "asset_id": asset_id,
            "name": "口令限流分享",
            "access_code": "correct-code",
            "can_comment": True,
        })
        self.assertEqual(share.status_code, 201)
        token = share.json()["token"]
        PUBLIC_ACCESS_FAILURES.clear()
        PUBLIC_COMMENT_ATTEMPTS.clear()
        try:
            missing = self.client.post("/api/public/shares/not-a-real-token/comments", json={
                "asset_id": asset_id,
                "guest_name": "访客",
                "body": "不存在的分享",
                "access_code": "whatever",
            })
            self.assertEqual(missing.status_code, 404)
            self.assertEqual(PUBLIC_ACCESS_FAILURES, {})
            for _ in range(10):
                rejected = self.client.post(f"/api/public/shares/{token}/comments", json={
                    "asset_id": asset_id,
                    "guest_name": "访客",
                    "body": "爆破尝试",
                    "access_code": "wrong-code",
                })
                self.assertEqual(rejected.status_code, 401)
            blocked = self.client.post(f"/api/public/shares/{token}", json={"access_code": "correct-code"})
            self.assertEqual(blocked.status_code, 429)
            self.assertIn("retry-after", blocked.headers)
        finally:
            PUBLIC_ACCESS_FAILURES.clear()
            PUBLIC_COMMENT_ATTEMPTS.clear()
            PUBLIC_ATTACHMENT_ATTEMPTS.clear()

    def test_share_access_code_min_length(self) -> None:
        project_id, _ = self._shared_asset("access-code")
        short = self.client.post(f"/api/projects/{project_id}/shares", json={
            "name": "短码分享",
            "access_code": "12345",
        })
        self.assertEqual(short.status_code, 400)
        empty = self.client.post(f"/api/projects/{project_id}/shares", json={
            "name": "无码分享",
            "access_code": "",
        })
        self.assertEqual(empty.status_code, 201)
        valid = self.client.post(f"/api/projects/{project_id}/shares", json={
            "name": "正常分享",
            "access_code": "123456",
        })
        self.assertEqual(valid.status_code, 201)

    def test_password_change_invalidates_sessions(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="nas-ai-session-")
        self.addCleanup(temp.cleanup)
        database = Database(Path(temp.name) / "index.db")
        database.initialize()
        user = database.create_user("会话用户", "会话用户", "old-hash", "member", [])
        user_id = int(user["id"])
        token_hash = "session-token-hash"
        expires_at = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(timespec="seconds")
        database.create_session(user_id, token_hash, expires_at)
        self.assertIsNotNone(database.resolve_session(token_hash))
        database.set_user(user_id, "会话用户", "member", True, [])
        self.assertIsNotNone(database.resolve_session(token_hash))
        database.set_user(user_id, "会话用户", "member", True, [], "new-hash")
        self.assertIsNone(database.resolve_session(token_hash))

    def test_browser_cookie_session_requires_csrf_for_mutations(self) -> None:
        self.client.cookies.clear()
        username = f"cookie-user-{time.time_ns()}"
        created = self.client.post("/api/users", json={
            "username": username,
            "display_name": "Cookie 用户",
            "password": "strong-password",
            "role": "member",
            "library_ids": [],
        })
        self.assertEqual(created.status_code, 201)
        try:
            login = self.client.post(
                "/api/auth/login",
                headers={"X-Session-Cookie": "1"},
                json={"username": username, "password": "strong-password"},
            )
            self.assertEqual(login.status_code, 200)
            self.assertNotIn("token", login.json())
            self.assertTrue(login.json()["cookie_session"])
            self.assertTrue(self.client.cookies.get("nas_ai_session"))
            csrf = self.client.cookies.get("nas_ai_csrf")
            self.assertTrue(csrf)
            me = self.client.get("/api/auth/me")
            self.assertEqual(me.status_code, 200)
            self.assertEqual(me.json()["auth_type"], "session")
            rejected = self.client.post("/api/auth/logout")
            self.assertEqual(rejected.status_code, 403)
            accepted = self.client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf})
            self.assertEqual(accepted.status_code, 200)
            self.assertFalse(self.client.cookies.get("nas_ai_session"))
        finally:
            self.client.cookies.clear()

    def test_workspace_tickets_thread_safety(self) -> None:
        from app.main import WORKSPACE_TICKETS_LOCK, _workspace_ticket

        temp = tempfile.TemporaryDirectory(prefix="nas-ai-tickets-")
        self.addCleanup(temp.cleanup)
        source = Path(temp.name) / "ticket-media.txt"
        source.write_text("ticket media", encoding="utf-8")
        now = time.monotonic()
        state.workspace_tickets = {
            f"seed-{index}": (str(source), "text/plain", "seed.txt", now + 3600, False)
            for index in range(4096)
        }
        errors: list[BaseException] = []

        def worker() -> None:
            try:
                for _ in range(50):
                    url = _workspace_ticket(str(source), "text/plain", "ticket-media.txt")
                    ticket = url.rsplit("/", 1)[-1]
                    with WORKSPACE_TICKETS_LOCK:
                        state.workspace_tickets.pop(ticket, None)
            except BaseException as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        try:
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual(errors, [])
            self.assertLessEqual(len(state.workspace_tickets), 4096)
        finally:
            state.workspace_tickets = {}


class _RecordingVectors:
    def __init__(self):
        self.filters = []

    def search(self, vector, limit, kind="", library_ids=None, file_ids=None):
        self.filters.append(None if file_ids is None else list(file_ids))
        return []


class _RecordingConnection:
    def __init__(self, connection, statements):
        self._connection = connection
        self._statements = statements

    def execute(self, sql, parameters=()):
        self._statements.append(sql)
        return self._connection.execute(sql, parameters)

    def executemany(self, sql, seq_of_parameters):
        batch = list(seq_of_parameters)
        self._statements.append(f"{sql} [x{len(batch)}]")
        return self._connection.executemany(sql, batch)

    def __getattr__(self, name):
        return getattr(self._connection, name)


class _WatcherDatabase:
    def __init__(self, path):
        self.path = path

    def list_libraries(self):
        return [{"id": 1, "path": str(self.path), "enabled": 1}]


class PerformanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="nas-ai-perf-")
        root = Path(self.temp.name)
        self.library_path = root / "library"
        self.library_path.mkdir()
        self.database = Database(root / "index.db")
        self.database.initialize()
        self.library = self.database.create_library("性能资料", str(self.library_path))
        self.local_settings = replace(
            settings,
            data_dir=root / "data",
            cache_dir=root / "cache",
            database_path=root / "index.db",
            scan_root=self.library_path,
            local_ai_base_url="",
            embedding_model="",
            vision_model="",
            chat_model="",
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _record_statements(self):
        statements = []
        original_transaction = self.database.transaction

        @contextmanager
        def recording_transaction():
            with original_transaction() as connection:
                yield _RecordingConnection(connection, statements)

        return statements, patch.object(self.database, "transaction", recording_transaction)

    def test_like_fallback_runs_once_and_scans_only_path_columns(self) -> None:
        (self.library_path / "无关文件.txt").write_text("没有任何匹配词", encoding="utf-8")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        statements = []
        original_fetchall = self.database.fetchall

        def recording_fetchall(query, params=()):
            statements.append(query)
            return original_fetchall(query, params)

        search = SearchService(self.database, LocalAIClient(self.local_settings), NullVectors())
        with patch.object(self.database, "fetchall", recording_fetchall):
            # 词长 >= 3：单次 LIKE 兜底只扫 name/relative_path 两个短列
            search.search("report summary")
            like_queries = [sql for sql in statements if " LIKE " in sql]
            self.assertEqual(len(like_queries), 1)
            self.assertIn("f.name LIKE ? OR f.relative_path LIKE ?", like_queries[0])
            self.assertNotIn("extracted_text LIKE", like_queries[0])
            self.assertNotIn("ai_caption LIKE", like_queries[0])
            # 词长 < 3（双字中文）超出 trigram 最小匹配长度，单次兜底必须覆盖大文本列，
            # 但仍然整个搜索只执行一次，不再每组一次
            statements.clear()
            search.search("猫咪 花盆")
            like_queries = [sql for sql in statements if " LIKE " in sql]
            self.assertEqual(len(like_queries), 1)
            self.assertIn("extracted_text LIKE", like_queries[0])

    def test_fts_syntax_error_retries_with_cleaned_query(self) -> None:
        document = self.library_path / "weekly-report.txt"
        document.write_text("quarterly report summary", encoding="utf-8")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        file_id = self.database.pending_file_ids()[0]
        file = self.database.get_file(file_id)
        result, chunks = index_file(file, self.local_settings, LocalAIClient(self.local_settings))
        self.database.finish_file_index(file_id, result, chunks)

        statements = []
        original_fetchall = self.database.fetchall

        def recording_fetchall(query, params=()):
            statements.append(query)
            return original_fetchall(query, params)

        search = SearchService(self.database, LocalAIClient(self.local_settings), NullVectors())
        with patch.object(self.database, "fetchall", recording_fetchall):
            response = search.search('report "')
        # 未闭合引号触发 FTS OperationalError 后，先用清理后的表达式重试命中，不再退 LIKE
        like_queries = [sql for sql in statements if " LIKE " in sql]
        self.assertEqual(like_queries, [])
        self.assertEqual(response["results"][0]["name"], "weekly-report.txt")

    def test_upsert_files_preloads_and_batches_unchanged_updates(self) -> None:
        for index in range(3):
            (self.library_path / f"file-{index}.txt").write_text(f"内容 {index}", encoding="utf-8")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        token_before = self.database.fetchone("SELECT scan_token FROM files LIMIT 1")["scan_token"]

        statements, patcher = self._record_statements()
        with patcher:
            result = scan_library(self.database, self.library, lambda *_: None, lambda: False)
        self.assertEqual(result["unchanged"], 3)
        # 预载按本批 path 一次查询（files.path 全局 UNIQUE，不限 library_id，重叠库命中已有行走 UPDATE），
        # 既不是每文件一条 SELECT 点查，也不是不带 path 限定的全库 SELECT
        preload_selects = [sql for sql in statements if sql.startswith("SELECT id, path, size, mtime_ns")]
        self.assertTrue(preload_selects)
        self.assertTrue(all("FROM files WHERE path IN" in sql for sql in preload_selects))
        # 未变文件只刷 scan_token，合并成一次 executemany，没有逐行 UPDATE
        token_updates = [
            sql for sql in statements
            if sql.startswith("UPDATE files SET library_id = ?, relative_path = ?, scan_token")
        ]
        self.assertEqual(token_updates, ["UPDATE files SET library_id = ?, relative_path = ?, scan_token = ? WHERE id = ? [x3]"])
        # similarity_groups 全量重算只在扫描结束时执行一次
        self.assertEqual(sum(1 for sql in statements if "UPDATE similarity_groups" in sql), 1)
        tokens = {row["scan_token"] for row in self.database.fetchall("SELECT scan_token FROM files")}
        self.assertEqual(len(tokens), 1)
        self.assertNotEqual(tokens.pop(), token_before)

    def test_upsert_files_finalize_controls_group_recompute(self) -> None:
        (self.library_path / "a.txt").write_text("内容", encoding="utf-8")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        row = self.database.fetchone("SELECT * FROM files LIMIT 1")
        values = dict(row)
        values["scan_token"] = "new-token"

        statements, patcher = self._record_statements()
        with patcher:
            result = self.database.upsert_files([values], finalize=False)
            self.assertEqual(result, [(int(row["id"]), False)])
            self.assertFalse(any("similarity_groups" in sql for sql in statements))
            statements.clear()
            self.assertEqual(self.database.upsert_files([], finalize=True), [])
            self.assertTrue(any("UPDATE similarity_groups" in sql for sql in statements))
        self.assertEqual(
            self.database.fetchone("SELECT scan_token FROM files WHERE id = ?", (row["id"],))["scan_token"],
            "new-token",
        )

    def test_filter_sql_pushdown_matches_legacy_file_id_results(self) -> None:
        (self.library_path / "周报甲.txt").write_text("季度报告：甲图书馆的统计数据", encoding="utf-8")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        other_path = Path(self.temp.name) / "other"
        other_path.mkdir()
        other_library = self.database.create_library("其他库", str(other_path))
        (other_path / "周报乙.txt").write_text("季度报告：乙图书馆的统计数据", encoding="utf-8")
        scan_library(self.database, other_library, lambda *_: None, lambda: False)
        for file_id in self.database.pending_file_ids():
            file = self.database.get_file(file_id)
            result, chunks = index_file(file, self.local_settings, LocalAIClient(self.local_settings))
            self.database.finish_file_index(file_id, result, chunks)

        search = SearchService(self.database, LocalAIClient(self.local_settings), NullVectors())
        unfiltered = search.search("季度报告")
        self.assertEqual(len(unfiltered["results"]), 2)
        id_other = int(self.database.fetchone("SELECT id FROM files WHERE name = ?", ("周报乙.txt",))["id"])
        legacy = search.search("季度报告", file_ids=[id_other])
        pushed = search.search("季度报告", filter_sql=("f.library_id = ?", [int(other_library["id"])]))
        self.assertEqual([item["id"] for item in legacy["results"]], [id_other])
        self.assertEqual([item["id"] for item in pushed["results"]], [id_other])

    def test_vector_filter_batches_large_id_sets(self) -> None:
        vectors = _RecordingVectors()
        search = SearchService(self.database, SemanticAI(self.local_settings), vectors)
        search.search("测试", file_ids=list(range(1, 4501)))
        self.assertEqual([len(chunk) for chunk in vectors.filters], [2000, 2000, 500])

        # filter_sql 路径同样把过滤后的 id 分批传给向量检索，不再静默放弃过滤
        (self.library_path / "v.txt").write_text("内容", encoding="utf-8")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        file_id = int(self.database.fetchone("SELECT id FROM files LIMIT 1")["id"])
        vectors_sql = _RecordingVectors()
        search_sql = SearchService(self.database, SemanticAI(self.local_settings), vectors_sql)
        search_sql.search("测试", filter_sql=("f.library_id = ?", [int(self.library["id"])]))
        self.assertEqual(vectors_sql.filters, [[file_id]])

    def test_watcher_shallow_probe_skips_unchanged_deep_walk(self) -> None:
        nested = self.library_path / "dir1"
        nested.mkdir()
        (nested / "file1.txt").write_text("一", encoding="utf-8")
        (self.library_path / "file2.txt").write_text("二", encoding="utf-8")
        watcher = LibraryWatcher(_WatcherDatabase(self.library_path), self.local_settings, None)
        watcher.mode = "hybrid"
        deep_calls = 0
        original_deep = watcher._deep_signature

        def counting_deep(path):
            nonlocal deep_calls
            deep_calls += 1
            return original_deep(path)

        watcher._deep_signature = counting_deep
        stamp = time.time_ns() + 5_000_000_000

        first = watcher._signatures()
        self.assertEqual(deep_calls, 1)
        second = watcher._signatures()
        self.assertEqual(deep_calls, 1)
        self.assertEqual(first, second)

        # 顶层文件直接修改：文件自身 mtime 进入浅层探测 → 深入递归
        (self.library_path / "file2.txt").write_text("二改", encoding="utf-8")
        stamp += 5_000_000_000
        os.utime(self.library_path / "file2.txt", ns=(stamp, stamp))
        third = watcher._signatures()
        self.assertEqual(deep_calls, 2)
        self.assertNotEqual(first, third)

        # 顶层目录内新增文件：目录 mtime 刷新 → 深入递归
        (nested / "file3.txt").write_text("三", encoding="utf-8")
        stamp += 5_000_000_000
        os.utime(nested, ns=(stamp, stamp))
        watcher._signatures()
        self.assertEqual(deep_calls, 3)

        # 取舍：更深层已有文件的纯内容修改不刷新顶层 mtime，浅层探测会跳过，
        # hybrid 模式靠 inotify 实时事件覆盖这类变化（见 watcher._signatures 注释）
        (nested / "file1.txt").write_text("一改", encoding="utf-8")
        stamp += 5_000_000_000
        os.utime(nested / "file1.txt", ns=(stamp, stamp))
        watcher._signatures()
        self.assertEqual(deep_calls, 3)

        # polling 模式没有 inotify 兜底，每次都必须全量递归
        watcher.mode = "polling"
        watcher._signatures()
        self.assertEqual(deep_calls, 4)

    def test_watcher_signature_interval_follows_mode(self) -> None:
        watcher = LibraryWatcher(_WatcherDatabase(self.library_path), self.local_settings, None)
        watcher.mode = "hybrid"
        self.assertEqual(watcher._signature_interval(), self.local_settings.watch_signature_seconds)
        watcher.mode = "polling"
        self.assertEqual(watcher._signature_interval(), self.local_settings.watch_poll_seconds)
        self.assertEqual(settings.watch_signature_seconds, 1800)


if __name__ == "__main__":
    unittest.main()


class PreviewSecurityTests(unittest.TestCase):
    """安全修复与预览管线的回归测试（附件/上传/内容服务/分享区域）。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.client_context = TestClient(app)
        cls.client = cls.client_context.__enter__()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client_context.__exit__(None, None, None)

    def tearDown(self) -> None:
        # 匿名 owner 兜底只在 users 表为空时生效，每个用例结束后清掉测试账号避免相互影响
        state.database.execute("DELETE FROM users")

    def _temp_db(self, prefix: str):
        temp = tempfile.TemporaryDirectory(prefix=prefix)
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        library_path = root / "library"
        library_path.mkdir()
        database = Database(root / "index.db")
        database.initialize()
        library = database.create_library("测试库", str(library_path))
        return root, library_path, database, library

    def _shared_asset(self, name: str) -> tuple[int, int]:
        upload = self.client.post(
            "/api/uploads",
            content=f"{name} media".encode(),
            headers={"X-Filename": f"preview-{name}.txt"},
        )
        self.assertEqual(upload.status_code, 201)
        file_id = upload.json()["file"]["id"]
        project = self.client.post("/api/projects", json={
            "name": f"{name}-{time.time_ns()}",
            "color": "#7c8cff",
        })
        self.assertEqual(project.status_code, 201)
        project_id = project.json()["id"]
        asset = self.client.post(f"/api/projects/{project_id}/assets", json={
            "file_id": file_id,
            "title": f"{name}素材",
        })
        self.assertEqual(asset.status_code, 201)
        return project_id, asset.json()["id"]

    def _session_header(self, username: str) -> tuple[dict[str, str], int]:
        from app.security import token_digest

        user = state.database.create_user(username, username, "scrypt$16384$8$1$invalid$invalid", "member", [])
        raw_token = f"token-{username}-{time.time_ns()}"
        expires_at = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(timespec="seconds")
        state.database.create_session(int(user["id"]), token_digest(raw_token), expires_at)
        return {"Authorization": f"Bearer {raw_token}"}, int(user["id"])

    def test_active_content_forced_to_attachment(self) -> None:
        upload = self.client.post(
            "/api/uploads",
            content=b"<html><script>alert(1)</script></html>",
            headers={"X-Filename": f"xss-{time.time_ns()}.html"},
        )
        self.assertEqual(upload.status_code, 201)
        file_id = upload.json()["file"]["id"]
        content = self.client.get(f"/api/files/{file_id}/content")
        self.assertEqual(content.status_code, 200)
        self.assertTrue(content.headers["content-disposition"].startswith("attachment"))
        ticket = self.client.post(f"/api/files/{file_id}/ticket").json()["url"]
        media = self.client.get(ticket)
        self.assertEqual(media.status_code, 200)
        self.assertTrue(media.headers["content-disposition"].startswith("attachment"))

        image = self.client.post(
            "/api/uploads",
            content=b"\x89PNG\r\n\x1a\nfake-png",
            headers={"X-Filename": f"safe-{time.time_ns()}.png"},
        )
        self.assertEqual(image.status_code, 201)
        safe = self.client.get(f"/api/files/{image.json()['file']['id']}/content")
        self.assertEqual(safe.status_code, 200)
        self.assertTrue(safe.headers["content-disposition"].startswith("inline"))

    def test_attachment_retry_reuses_receipt_and_keeps_one_file(self) -> None:
        from concurrent.futures import ThreadPoolExecutor

        _, asset_id = self._shared_asset("attachment-retry")
        comment = self.client.post(f"/api/assets/{asset_id}/comments", json={"body": "补传原图"}).json()
        path = f"/api/comments/{comment['id']}/attachments"
        directory = settings.data_dir / "comment-attachments"
        before = set(directory.glob("*"))
        headers = {"X-Filename": "review.png", "X-Attachment-Key": "a" * 32}
        content = b"review image"

        def upload():
            response = self.client.post(path, headers=headers, content=content)
            self.assertEqual(response.status_code, 201, response.text)
            return response.json()

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = [future.result() for future in [pool.submit(upload), pool.submit(upload)]]
        self.assertEqual(first, second)
        mismatch = self.client.post(path, headers=headers, content=b"other pixels")
        self.assertEqual(mismatch.status_code, 409)
        self.assertEqual(set(directory.glob("*")) - before, {directory / first["name"]})
        self.assertEqual((directory / first["name"]).read_bytes(), content)
        detail = self.client.get(f"/api/assets/{asset_id}").json()
        self.assertEqual(len(detail["comments"]), 1)
        self.assertEqual(len(detail["comments"][0]["attachments"]), 1)

    def test_comment_video_preview_follows_comment_lifetime_and_share(self) -> None:
        from app.services.proxy import comment_video_cache, comment_video_revision

        project, aid = self._shared_asset("comment-preview")
        comment = self.client.post(f"/api/assets/{aid}/comments",
                                   json={"body": "clip", "visibility": "external"}).json()
        cid = comment["id"]
        original = b"stored review attachment"
        saved = self.client.post(f"/api/comments/{cid}/attachments", headers={"X-Filename": "review.mov"},
                                 content=original).json()
        source = settings.data_dir / "comment-attachments" / saved["name"]
        cache = comment_video_cache(settings, source)
        cache.mkdir(parents=True)
        (cache / (comment_video_revision(source) + ".mp4")).write_bytes(b"cached review")
        member = self.client.get(f"/api/assets/{aid}").json()["comments"][0]["attachments"][0]
        self.assertEqual(self.client.get(member["url"]).content, original)
        self.assertEqual(self.client.post(member["url"] + "/comment-preview").json()["url"], member["preview_url"])

        share = self.client.post(f"/api/projects/{project}/shares",
                                 json={"name": "Review clip", "asset_id": aid, "can_download": False}).json()
        guest = self.client.post(f"/api/public/shares/{share['token']}", json={}).json()
        clip = guest["assets"][0]["comments"][0]["attachments"][0]
        self.assertEqual(self.client.get(clip["preview_url"]).content, b"cached review")
        self.client.put(f"/api/shares/{share['id']}/enabled?enabled=false").raise_for_status()
        self.assertEqual(self.client.get(clip["preview_url"]).status_code, 403)
        self.assertEqual(self.client.post(clip["url"] + "/comment-preview").status_code, 403)
        self.assertEqual(self.client.get(member["preview_url"]).status_code, 200)
        self.client.delete(f"/api/comments/{cid}").raise_for_status()
        self.assertFalse(cache.exists())
        self.assertFalse(source.exists())
        self.assertEqual(self.client.get(member["preview_url"]).status_code, 404)

    def test_comment_attachment_per_comment_limit(self) -> None:
        _, asset_id = self._shared_asset("attach-limit")
        comment = self.client.post(f"/api/assets/{asset_id}/comments", json={"body": "附件上限"})
        self.assertEqual(comment.status_code, 201)
        comment_id = comment.json()["id"]
        for index in range(settings.comment_attachment_max_per_comment):
            response = self.client.post(
                f"/api/comments/{comment_id}/attachments",
                content=b"\x89PNG\r\n\x1a\nfake-png",
                headers={"X-Filename": f"proof-{index}.png", "X-Attachment-Key": f"{index:032x}"},
            )
            self.assertEqual(response.status_code, 201)
        retry = self.client.post(
            f"/api/comments/{comment_id}/attachments",
            content=b"\x89PNG\r\n\x1a\nfake-png",
            headers={"X-Filename": "proof-0.png", "X-Attachment-Key": "0" * 32},
        )
        self.assertEqual(retry.status_code, 201)
        overflow = self.client.post(
            f"/api/comments/{comment_id}/attachments",
            content=b"\x89PNG\r\n\x1a\nfake-png",
            headers={"X-Filename": "proof-overflow.png"},
        )
        self.assertEqual(overflow.status_code, 409)

    def test_comment_attachment_disk_guard(self) -> None:
        _, asset_id = self._shared_asset("attach-disk")
        comment = self.client.post(f"/api/assets/{asset_id}/comments", json={"body": "磁盘余量"})
        comment_id = comment.json()["id"]
        usage = type("Usage", (), {"total": 0, "used": 0, "free": 0})
        with patch("app.main.shutil.disk_usage", lambda *_: usage()):
            response = self.client.post(
                f"/api/comments/{comment_id}/attachments",
                content=b"\x89PNG\r\n\x1a\nfake-png",
                headers={"X-Filename": "disk-full.png"},
            )
        self.assertEqual(response.status_code, 507)

    def test_comment_attachment_ownership_boundary(self) -> None:
        project_id, asset_id = self._shared_asset("attach-owner")
        author_headers, author_id = self._session_header(f"author-{time.time_ns()}")
        peer_headers, peer_id = self._session_header(f"peer-{time.time_ns()}")
        state.workspaces.set_member(project_id, author_id, "reviewer")
        state.workspaces.set_member(project_id, peer_id, "reviewer")
        comment = self.client.post(
            f"/api/assets/{asset_id}/comments",
            json={"body": "归属边界"},
            headers=author_headers,
        )
        self.assertEqual(comment.status_code, 201)
        comment_id = comment.json()["id"]
        forbidden = self.client.post(
            f"/api/comments/{comment_id}/attachments",
            content=b"\x89PNG\r\n\x1a\nfake-png",
            headers={**peer_headers, "X-Filename": "peer.png"},
        )
        self.assertEqual(forbidden.status_code, 403)
        allowed = self.client.post(
            f"/api/comments/{comment_id}/attachments",
            content=b"\x89PNG\r\n\x1a\nfake-png",
            headers={**author_headers, "X-Filename": "author.png"},
        )
        self.assertEqual(allowed.status_code, 201)
        state.workspaces.set_member(project_id, peer_id, "manager")
        manager = self.client.post(
            f"/api/comments/{comment_id}/attachments",
            content=b"\x89PNG\r\n\x1a\nfake-png",
            headers={**peer_headers, "X-Filename": "manager.png"},
        )
        self.assertEqual(manager.status_code, 201)

    def test_share_ticket_rejected_after_share_disabled(self) -> None:
        project_id, asset_id = self._shared_asset("ticket-revoke")
        share = self.client.post(f"/api/projects/{project_id}/shares", json={
            "asset_id": asset_id,
            "name": "可撤销分享",
            "can_download": True,
        })
        self.assertEqual(share.status_code, 201)
        payload = self.client.post(f"/api/public/shares/{share.json()['token']}", json={})
        self.assertEqual(payload.status_code, 200)
        media_url = payload.json()["assets"][0]["versions"][0]["media_url"]
        self.assertTrue(media_url)
        self.assertEqual(self.client.get(media_url).status_code, 200)
        disabled = self.client.put(f"/api/shares/{share.json()['id']}/enabled", params={"enabled": "false"})
        self.assertEqual(disabled.status_code, 200)
        revoked = self.client.get(media_url)
        self.assertEqual(revoked.status_code, 403)

    def test_bootstrap_is_rate_limited(self) -> None:
        from app.main import BOOTSTRAP_ATTEMPTS

        BOOTSTRAP_ATTEMPTS.clear()
        try:
            for index in range(5):
                response = self.client.post("/api/auth/bootstrap", json={
                    "username": f"bootstrap-{index}",
                    "display_name": "初始化",
                    "password": "bootstrap-password",
                })
                self.assertNotEqual(response.status_code, 429)
            blocked = self.client.post("/api/auth/bootstrap", json={
                "username": "bootstrap-blocked",
                "display_name": "初始化",
                "password": "bootstrap-password",
            })
            self.assertEqual(blocked.status_code, 429)
            self.assertIn("retry-after", blocked.headers)
        finally:
            BOOTSTRAP_ATTEMPTS.clear()

    def test_delete_library_vector_failure_is_logged(self) -> None:
        folder = SCAN_ROOT / f"vector-fail-{time.time_ns()}"
        folder.mkdir()
        created = self.client.post("/api/libraries", json={"name": folder.name, "path": str(folder)})
        self.assertEqual(created.status_code, 201)
        library_id = created.json()["id"]
        with patch.object(state.vectors, "delete_library", side_effect=RuntimeError("qdrant down")):
            with self.assertLogs("app.main", level="WARNING") as captured:
                response = self.client.delete(f"/api/libraries/{library_id}")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(any("向量数据失败" in line for line in captured.output))

    def test_recycle_vector_cleanup_failure_is_logged(self) -> None:
        _, library_path, database, library = self._temp_db("nas-ai-recycle-log-")
        (library_path / "first.txt").write_text("identical-content", encoding="utf-8")
        (library_path / "second.txt").write_text("identical-content", encoding="utf-8")
        scan_library(database, library, lambda *_: None, lambda: False)
        database.execute("UPDATE files SET content_hash = 'hash-x'")
        file_ids = database.pending_file_ids()
        self.assertEqual(len(file_ids), 2)

        class FailingVectors:
            @staticmethod
            def delete_files(file_ids):
                raise RuntimeError("qdrant down")

        recycle = RecycleBin(database, settings, FailingVectors())
        with self.assertLogs("app.services.recycle", level="WARNING") as captured:
            result = recycle.move_duplicates([file_ids[0]], "tester")
        self.assertEqual(result["moved"], 1)
        self.assertTrue(any("向量清理失败" in line and "1 个文件" in line for line in captured.output))

    def test_scan_vector_cleanup_failure_is_logged(self) -> None:
        import asyncio

        from app.services.tasks import TaskManager

        _, _, database, library = self._temp_db("nas-ai-scan-log-")
        task_id = database.create_task("scan_library", {"library_id": int(library["id"])})

        class FailingVectors:
            @staticmethod
            def delete_files(file_ids):
                raise RuntimeError("qdrant down")

        manager = TaskManager(database, settings, LocalAIClient(settings), FailingVectors())
        with self.assertLogs("app.services.tasks", level="WARNING") as captured:
            asyncio.run(manager._scan(task_id, int(library["id"])))
        self.assertTrue(any("向量清理失败" in line for line in captured.output))

    def test_psd_pixel_limit_rejects_bomb(self) -> None:
        _, library_path, _, _ = self._temp_db("nas-ai-psd-pixels-")
        psd_path = library_path / "bomb.psd"
        psd_path.write_bytes(b"fake-psd")

        class FakePsd:
            width = 20000
            height = 20000

            @staticmethod
            def composite():
                raise AssertionError("像素超限时不应触发合成")

        with patch("psd_tools.PSDImage.open", return_value=FakePsd()):
            with self.assertRaises(ValueError) as context:
                create_thumbnail(psd_path, library_path / "bomb.jpg", "image", 320)
        self.assertIn("像素", str(context.exception))

    def test_font_size_limit(self) -> None:
        _, library_path, _, _ = self._temp_db("nas-ai-font-limit-")
        font_path = library_path / "big.ttf"
        font_path.write_bytes(b"fake-font-bytes")
        with patch("app.services.extractors.settings", replace(settings, max_font_bytes=1)):
            with self.assertRaises(ValueError) as context:
                create_thumbnail(font_path, library_path / "big.jpg", "image", 320)
        self.assertIn("字体文件超过", str(context.exception))

    def test_eps_failure_cleans_tmp_and_truncates_error(self) -> None:
        _, library_path, _, _ = self._temp_db("nas-ai-eps-clean-")
        eps_path = library_path / "figure.eps"
        eps_path.write_bytes(b"%!PS-Adobe-3.0 fake")
        destination = library_path / "figure.tmp.jpg"
        destination.write_bytes(b"partial-output")
        failure = subprocess.CalledProcessError(3, ["gs"], stderr=b"noise\n" + b"x" * 1000)
        with (
            patch("app.services.extractors.shutil.which", return_value="/usr/bin/gs"),
            patch("app.services.extractors.subprocess.run", side_effect=failure),
        ):
            from app.services.extractors import _render_eps_preview

            with self.assertRaises(ValueError) as context:
                _render_eps_preview(eps_path, destination, 320)
        message = str(context.exception)
        self.assertIn("退出码 3", message)
        self.assertLessEqual(len(message), 300)
        self.assertFalse(destination.exists())

    def test_psd_index_prefills_thumbnail_cache(self) -> None:

        _, library_path, database, library = self._temp_db("nas-ai-psd-cache-")
        psd_path = library_path / "art.psd"
        psd_path.write_bytes(b"fake-psd")
        scan_library(database, library, lambda *_: None, lambda: False)
        file = database.get_file(database.pending_file_ids()[0])

        class FakePsd:
            width = 1024
            height = 512

            @staticmethod
            def composite():
                return Image.new("RGB", (1024, 512), "#7a3bd0")

        from app.services.thumbnails import cached
        local_settings = replace(settings, cache_dir=library_path.parent / "local-cache")
        local_settings.cache_dir.mkdir(exist_ok=True)
        with patch("psd_tools.PSDImage.open", return_value=FakePsd()):
            result, _ = index_file(file, local_settings, LocalAIClient(local_settings))
        self.assertEqual(result["metadata"]["decoder"], "psd-tools")
        cache_file = cached(local_settings, file, local_settings.thumbnail_size, "image",
                            lambda *_: self.fail("cached PSD should not be rendered twice"))
        self.assertTrue(cache_file.is_file())
        with Image.open(cache_file) as cached:
            self.assertLessEqual(max(cached.size), settings.thumbnail_size)


class BackendRegressionPerfTests(unittest.TestCase):
    """本轮回归与性能修复的配套测试（见各项修复说明）。"""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="nas-ai-backend-perf-")
        root = Path(self.temp.name)
        self.library_path = root / "library"
        self.library_path.mkdir()
        self.database = Database(root / "index.db")
        self.database.initialize()
        self.library = self.database.create_library("回归资料", str(self.library_path))
        self.local_settings = replace(
            settings,
            data_dir=root / "data",
            cache_dir=root / "cache",
            database_path=root / "index.db",
            scan_root=self.library_path,
            local_ai_base_url="",
            embedding_model="",
            vision_model="",
            chat_model="",
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _file_values(self, library_id: int, path: str, size: int = 100, mtime_ns: int = 1) -> dict:
        return {
            "library_id": library_id,
            "path": path,
            "relative_path": Path(path).name,
            "name": Path(path).name,
            "extension": Path(path).suffix,
            "kind": "image",
            "mime_type": "image/jpeg",
            "size": size,
            "mtime_ns": mtime_ns,
            "inode": 1,
            "scan_token": "token-1",
        }

    def test_upsert_files_overlapping_libraries_hit_update_branch(self) -> None:
        # files.path 全局 UNIQUE：两个库根目录重叠（/photos 与 /photos/2024）时，
        # 同 path 出现在另一库的批次里应命中已有行走 UPDATE，而不是 INSERT 冲突整批回滚
        nested_path = self.library_path / "2024"
        nested_path.mkdir()
        nested_library = self.database.create_library("嵌套库", str(nested_path))
        shared = str(nested_path / "photo.jpg")

        first = self.database.upsert_files([self._file_values(int(self.library["id"]), shared)])
        file_id = first[0][0]
        second = self.database.upsert_files([self._file_values(int(nested_library["id"]), shared, size=200, mtime_ns=2)])
        self.assertEqual(second, [(file_id, True)])
        row = self.database.get_file(file_id)
        self.assertEqual(int(row["library_id"]), int(nested_library["id"]))
        self.assertEqual(int(self.database.fetchone("SELECT COUNT(*) AS c FROM files")["c"]), 1)
        # 内容未变再走一次：命中 unchanged 分支（仅刷 token），同样不报错
        third = self.database.upsert_files([self._file_values(int(nested_library["id"]), shared, size=200, mtime_ns=2)])
        self.assertEqual(third, [(file_id, False)])
        self.assertEqual(int(self.database.fetchone("SELECT COUNT(*) AS c FROM files")["c"]), 1)

    def test_index_stage_summary_single_scan_matches_group_by(self) -> None:
        for index in range(3):
            (self.library_path / f"f{index}.txt").write_text(f"内容 {index}", encoding="utf-8")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        ids = self.database.pending_file_ids()
        self.database.execute(
            """UPDATE files SET status = 'ready', vision_status = 'ready',
               transcription_status = 'not_applicable', embedding_status = 'ready',
               extracted_text = '正文' WHERE id = ?""",
            (ids[0],),
        )
        self.database.execute(
            "UPDATE files SET status = 'error', vision_status = 'error', terminal_error = 1 WHERE id = ?",
            (ids[1],),
        )
        calls: list[str] = []
        original_fetchone = self.database.fetchone

        def recording_fetchone(query, params=()):
            calls.append(query)
            return original_fetchone(query, params)

        with patch.object(self.database, "fetchone", recording_fetchone):
            summary = self.database.index_stage_summary()
        # 三个状态列 + 三个修复计数合并为一次条件聚合单扫
        self.assertEqual(len(calls), 1)
        self.assertEqual(summary["terminal_failures"], 1)
        self.assertEqual(summary["repairable"], 0)
        self.assertEqual(summary["retry_waiting"], 0)
        # 数值口径与旧 GROUP BY 实现完全一致（含“不出现的键即 0”）
        for column, name in (
            ("vision_status", "vision"),
            ("transcription_status", "transcription"),
            ("embedding_status", "embedding"),
        ):
            rows = self.database.fetchall(f"SELECT {column} AS s, COUNT(*) AS c FROM files GROUP BY {column}")
            self.assertEqual(summary[name], {str(row["s"]): int(row["c"]) for row in rows})

    def test_embedding_json_not_written_and_dashboard_coverage_from_stages(self) -> None:
        (self.library_path / "doc.txt").write_text("一些正文内容", encoding="utf-8")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        file_id = self.database.pending_file_ids()[0]
        self.database.finish_file_index(
            file_id,
            {"caption": "", "text": "一些正文内容", "quick_hash": "q", "metadata": {}},
            [{"content": "一些正文内容", "embedding": [0.1, 0.2]}],
        )
        chunk = self.database.fetchone("SELECT embedding_json FROM content_chunks WHERE file_id = ?", (file_id,))
        # embedding_json 已弃用：索引完成后为 NULL，向量只在 Qdrant
        self.assertIsNone(chunk["embedding_json"])
        files = self.database.dashboard()["files"]
        # 覆盖率统计切换到 files 表口径后仍然正确
        self.assertEqual(files["semantic_ready"], 1)
        self.assertEqual(files["content_ready"], 1)

    def test_semantic_hits_are_batch_fetched_without_get_file(self) -> None:
        video = self.library_path / "meeting.mp4"
        video.write_bytes(b"not-a-real-video")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        file_id = self.database.pending_file_ids()[0]
        search = SearchService(self.database, SemanticAI(self.local_settings), SemanticVectors(file_id))
        with patch.object(Database, "get_file", side_effect=AssertionError("语义候选不应逐条 get_file")):
            response = search.search("关键词")
        self.assertEqual(response["results"][0]["match_time"], 12.5)

    def test_similar_candidates_are_batch_fetched_without_get_file(self) -> None:
        for name in ("source.jpg", "near.jpg"):
            Image.new("RGB", (80, 80), "#777777").save(self.library_path / name)
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        source = self.database.fetchone("SELECT * FROM files WHERE name = 'source.jpg'")
        near = self.database.fetchone("SELECT * FROM files WHERE name = 'near.jpg'")
        vectors = SimilarVectors([
            {"score": 0.91, "payload": {"file_id": near["id"], "content": "相似场景"}},
        ])
        search = SearchService(self.database, LocalAIClient(self.local_settings), vectors)
        with patch.object(Database, "get_file", side_effect=AssertionError("相似候选不应逐条 get_file")):
            response = search.similar(int(source["id"]))
        self.assertEqual([item["name"] for item in response["results"]], ["near.jpg"])

    def test_lexical_queries_select_narrow_columns_but_profile_uses_full_text(self) -> None:
        document = self.library_path / "笔记.txt"
        document.write_text("猫咪坐在花盆旁边", encoding="utf-8")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        file_id = self.database.pending_file_ids()[0]
        file = self.database.get_file(file_id)
        result, chunks = index_file(file, self.local_settings, LocalAIClient(self.local_settings))
        self.database.finish_file_index(file_id, result, chunks)

        statements: list[str] = []
        original_fetchall = self.database.fetchall

        def recording_fetchall(query, params=()):
            statements.append(query)
            return original_fetchall(query, params)

        search = SearchService(self.database, LocalAIClient(self.local_settings), NullVectors())
        with patch.object(self.database, "fetchall", recording_fetchall):
            response = search.search("猫咪 花盆", semantic=False)
        candidate_queries = [sql for sql in statements if "FROM files_fts" in sql or " LIKE " in sql]
        self.assertTrue(candidate_queries)
        # 候选查询不再 SELECT f.* 物化整篇 extracted_text
        self.assertFalse(any("f.*" in sql for sql in candidate_queries))
        top = response["results"][0]
        self.assertEqual(top["name"], "笔记.txt")
        # profile 仍基于回填的完整文本计算，匹配词与 snippet 行为不变
        self.assertEqual(top["matched_terms"], ["猫咪", "花盆"])
        self.assertEqual(top["coverage"], 1.0)
        self.assertIn("猫咪", top["snippet"])

    def test_vector_store_reuses_client_and_writes_wait_false(self) -> None:
        from app.services.vectors import VectorStore

        store = VectorStore(self.local_settings)
        self.assertIs(store._http(), store._http())
        urls: list[str] = []

        class FakeResponse:
            status_code = 200

            def raise_for_status(self) -> None:
                return None

        class FakeClient:
            def post(self, url, **_kwargs):
                urls.append(url)
                return FakeResponse()

            def put(self, url, **_kwargs):
                urls.append(url)
                return FakeResponse()

        store._dimension = 3  # 跳过 _ensure_collection
        store._client = FakeClient()
        store.replace_file(
            {"id": 7, "library_id": 1, "kind": "document", "relative_path": "a.txt"},
            [{"content": "正文", "embedding": [0.1, 0.2, 0.3]}],
        )
        self.assertEqual(len(urls), 2)
        # 批量索引路径 delete+upsert 均为 wait=false，不再双 wait=true 同步刷盘
        self.assertTrue(all("wait=false" in url for url in urls))
        store.delete_files([7])
        self.assertIn("wait=false", urls[-1])

    def test_local_ai_reuses_http_client(self) -> None:
        client = LocalAIClient(self.local_settings)
        self.assertIsNone(client._client)
        self.assertIs(client._http(), client._http())

    def test_vector_scroll_paginates_and_counts_files(self) -> None:
        from app.services.vectors import VectorStore

        class FakeResponse:
            status_code = 200

            def __init__(self, payload):
                self.payload = payload

            def json(self):
                return self.payload

            def raise_for_status(self):
                return None

        class FakeClient:
            def __init__(self, responses):
                self.responses = list(responses)
                self.requests = []

            def post(self, _url, **kwargs):
                self.requests.append(kwargs["json"])
                return FakeResponse(self.responses.pop(0))

        points_client = FakeClient([
            {"result": {"points": [{"id": 1, "vector": [0.1], "payload": {"file_id": 7}}], "next_page_offset": 1}},
            {"result": {"points": [{"id": 2, "vector": [0.2], "payload": {"file_id": 7}}], "next_page_offset": None}},
        ])
        store = VectorStore(self.local_settings)
        store._client = points_client
        self.assertEqual([point["id"] for point in store.file_points(7)], [1, 2])
        self.assertEqual(points_client.requests[1]["offset"], 1)

        counts_client = FakeClient([
            {"result": {"points": [{"id": 1, "payload": {"file_id": 7}}, {"id": 2, "payload": {"file_id": 8}}], "next_page_offset": 2}},
            {"result": {"points": [{"id": 3, "payload": {"file_id": 7}}], "next_page_offset": None}},
        ])
        store._client = counts_client
        self.assertEqual(store.file_point_counts(), {7: 2, 8: 1})
        self.assertEqual(counts_client.requests[0]["with_payload"], ["file_id"])

    def test_index_db_failure_restores_old_vectors_and_removes_new_extras(self) -> None:
        document = self.library_path / "rollback.txt"
        document.write_text("旧索引正文", encoding="utf-8")
        scan_library(self.database, self.library, lambda *_: None, lambda: False)
        file_id = self.database.pending_file_ids()[0]
        old_result = {
            "caption": "",
            "text": "旧索引正文",
            "quick_hash": "old",
            "metadata": {},
            "stages": {
                "metadata": {"status": "ready", "error": ""},
                "vision": {"status": "not_applicable", "error": ""},
                "transcription": {"status": "not_applicable", "error": ""},
                "embedding": {"status": "ready", "error": ""},
            },
        }
        self.database.finish_file_index(
            file_id,
            old_result,
            [{"content": "旧索引正文", "source_label": "正文", "embedding": [0.1]}],
        )
        base_id = file_id * 1_000_000

        class RecordingVectors:
            restored = []
            deleted = []

            @staticmethod
            def file_points(_file_id):
                return [{"id": base_id, "vector": [0.1], "payload": {"file_id": file_id}}]

            @staticmethod
            def stage_file(_file, _chunks):
                return [base_id, base_id + 1]

            @classmethod
            def restore_points(cls, points):
                cls.restored.append(points)

            @classmethod
            def delete_points(cls, point_ids):
                cls.deleted.append(point_ids)

        new_result = {
            **old_result,
            "text": "新版正文",
            "quick_hash": "new",
        }
        new_chunks = [
            {"content": "新版正文一", "source_label": "正文", "embedding": [0.2]},
            {"content": "新版正文二", "source_label": "正文", "embedding": [0.3]},
        ]
        manager = TaskManager(self.database, self.local_settings, LocalAIClient(self.local_settings), RecordingVectors())
        task_id = self.database.create_task("index_files", {"file_ids": [file_id]})
        with (
            patch("app.services.tasks.index_file", return_value=(new_result, new_chunks)),
            patch.object(self.database, "finish_file_index", side_effect=sqlite3.OperationalError("disk full")),
        ):
            asyncio.run(manager._index_file_ids(task_id, [file_id]))
        self.assertEqual(len(RecordingVectors.restored), 1)
        self.assertIn([base_id + 1], RecordingVectors.deleted)
        chunk = self.database.fetchone("SELECT content FROM content_chunks WHERE file_id = ?", (file_id,))
        self.assertEqual(chunk["content"], "旧索引正文")

    def test_scan_only_uses_dedicated_light_queue(self) -> None:
        manager = TaskManager(self.database, self.local_settings, LocalAIClient(self.local_settings), NullVectors())

        async def scenario() -> None:
            await manager._enqueue("scan_only", 2, 10)
            await manager._enqueue("index_pending", 1, 11)
            self.assertEqual(await manager.light_queue.get(), (-2, 10))
            self.assertEqual(await manager.queue.get(), (-1, 11))

        asyncio.run(scenario())

    def test_album_refresh_is_throttled_until_queue_drains(self) -> None:
        import asyncio
        from unittest.mock import AsyncMock

        from app.services.tasks import TaskManager

        manager = TaskManager(
            self.database, self.local_settings, LocalAIClient(self.local_settings), NullVectors()
        )

        async def scenario() -> None:
            with patch.object(
                manager,
                "submit_unique",
                new=AsyncMock(side_effect=[(1, False), (2, False), (3, False), (4, False)]),
            ) as submit:
                # 首次：允许排队并记录时间
                await manager._queue_album_refresh()
                self.assertEqual(submit.await_count, 2)
                # 距上次不足 1 小时且任务队列未排空：跳过，不重复全库重算
                manager.queue.put_nowait((0, 999))
                await manager._queue_album_refresh()
                self.assertEqual(submit.await_count, 2)
                # 队列排空后：允许立即补刷一次，相册最终仍会更新
                manager.queue.get_nowait()
                await manager._queue_album_refresh()
                self.assertEqual(submit.await_count, 4)

        asyncio.run(scenario())


class OpsAgentTests(unittest.TestCase):
    def test_validate_service_whitelist(self) -> None:
        self.assertEqual(ops_agent.validate_service("app"), "nas-ai-space-app-1")
        self.assertEqual(ops_agent.validate_service("speech"), "nas-ai-space-speech-1")
        for bad in ("nginx", "", "ops", "app1", "../app"):
            with self.assertRaises(ValueError):
                ops_agent.validate_service(bad)

    def test_validate_memory_mb_bounds_and_type(self) -> None:
        self.assertEqual(ops_agent.validate_memory_mb(256), 256)
        self.assertEqual(ops_agent.validate_memory_mb(8192), 8192)
        for bad in (0, 255, 8193, -1):
            with self.assertRaises(ValueError):
                ops_agent.validate_memory_mb(bad)
        for bad in (True, 512.0, "512", None):
            with self.assertRaises(ValueError):
                ops_agent.validate_memory_mb(bad)

    def test_set_memory_rejects_before_docker_call(self) -> None:
        calls = []
        with patch.object(ops_agent, "docker_request", side_effect=lambda *args: calls.append(args)):
            with self.assertRaises(ValueError):
                ops_agent.set_memory("vision", 100)
            with self.assertRaises(ValueError):
                ops_agent.set_memory("nginx", 512)
        self.assertEqual(calls, [])

    def test_overrides_roundtrip_and_reapply(self) -> None:
        with tempfile.TemporaryDirectory(prefix="nas-ai-ops-") as directory:
            path = Path(directory) / "overrides.json"
            calls = []

            def fake_docker(method, url, body=None):
                calls.append((method, url, body))
                return {}

            with patch.object(ops_agent, "OVERRIDES_PATH", path), \
                    patch.object(ops_agent, "docker_request", side_effect=fake_docker):
                result = ops_agent.set_memory("vision", 3072)
                self.assertEqual(result["mem_limit_mb"], 3072)
                self.assertEqual(result["mem_limit_bytes"], 3072 * 1024 * 1024)
                self.assertEqual(calls[-1], (
                    "POST",
                    "/containers/nas-ai-space-vision-1/update",
                    {"Memory": 3072 * 1024 * 1024, "MemorySwap": 6144 * 1024 * 1024},
                ))
                ops_agent.set_memory("speech", 512)
                self.assertEqual(ops_agent.load_overrides(), {"vision": 3072, "speech": 512})
                self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["vision"], 3072)
                # 启动重放：compose 重建容器后保持管理员设定
                calls.clear()
                ops_agent.apply_overrides()
                self.assertEqual(len(calls), 2)
                self.assertTrue(all(call[0] == "POST" and call[1].endswith("/update") for call in calls))
            # 覆盖文件损坏时按空处理，不阻塞启动
            path.write_text("{bad json", encoding="utf-8")
            with patch.object(ops_agent, "OVERRIDES_PATH", path):
                self.assertEqual(ops_agent.load_overrides(), {})

    def test_list_containers_parses_engine_payload(self) -> None:
        payloads = {
            ("GET", "/containers/nas-ai-space-app-1/json"): {
                "Name": "/nas-ai-space-app-1",
                "RestartCount": 2,
                "State": {"Status": "running", "Running": True, "OOMKilled": False},
                "HostConfig": {"Memory": 1610612736},
            },
            ("GET", "/containers/nas-ai-space-app-1/stats?stream=false"): {
                "memory_stats": {"usage": 805306368},
            },
        }

        def fake_docker(method, url, body=None):
            if (method, url) in payloads:
                return payloads[(method, url)]
            return {
                "Name": "",
                "RestartCount": 0,
                "State": {"Status": "exited", "Running": False, "OOMKilled": True},
                "HostConfig": {"Memory": 0},
            }

        with patch.object(ops_agent, "docker_request", side_effect=fake_docker):
            items = ops_agent.list_containers()
        self.assertEqual(len(items), 8)
        app_item = items[0]
        self.assertEqual(app_item["service"], "app")
        self.assertEqual(app_item["name"], "nas-ai-space-app-1")
        self.assertEqual(app_item["status"], "running")
        self.assertEqual(app_item["mem_usage_bytes"], 805306368)
        self.assertEqual(app_item["mem_limit_bytes"], 1610612736)
        self.assertEqual(app_item["restart_count"], 2)
        self.assertFalse(app_item["oom_killed"])
        qdrant_item = next(item for item in items if item["service"] == "qdrant")
        self.assertEqual(qdrant_item["status"], "exited")
        self.assertEqual(qdrant_item["mem_usage_bytes"], 0)
        self.assertTrue(qdrant_item["oom_killed"])


class _FakeOpsResponse:
    def __init__(self, status_code: int, payload: dict) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> dict:
        return self._payload


class OpsProxyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client_context = TestClient(app)
        cls.client = cls.client_context.__enter__()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client_context.__exit__(None, None, None)

    def tearDown(self) -> None:
        # 匿名 owner 兜底只在 users 表为空时生效，每个用例结束后清掉测试账号避免相互影响
        state.database.execute("DELETE FROM users")

    def test_upk_socket_is_scoped_and_has_no_http_fallback(self):
        import httpx
        cfg = replace(settings, ops_url="unix:///run/nas-ai-space-upk/ops.sock")
        with patch("app.main.settings", cfg), patch("app.main._UPK_OPS_KEY", None):
            self.assertEqual(self.client.get("/api/ops/containers").status_code, 503)
        with patch("app.main.settings", cfg), patch("app.main._ops_http") as legacy, \
                patch("app.main._UPK_OPS_KEY", "test-connection"):

            with patch("app.main.httpx.HTTPTransport") as transport, patch("app.main.httpx.Client") as factory:
                client = factory.return_value.__enter__.return_value
                client.request.return_value = _FakeOpsResponse(200, {"service": "indexer", "mem_limit_mb": 656})
                self.assertEqual(self.client.post("/api/ops/containers/indexer/memory", json={"mb": 656}).status_code, 200)
                transport.assert_called_once_with(uds="/run/nas-ai-space-upk/ops.sock")
                self.assertFalse(factory.call_args.kwargs["trust_env"])
                self.assertEqual(factory.call_args.kwargs["headers"]["X-Space-Client"], "test-connection")
                client.request.assert_called_once_with("POST", "http://localhost/containers/indexer/memory", json={"mb": 656})
                self.assertEqual(self.client.post("/api/ops/containers/vision/restart").status_code, 404)
                self.assertEqual(self.client.post("/api/ops/containers/models/memory", json={"mb": "512"}).status_code, 422)
                client.request.return_value = _FakeOpsResponse(409, {"detail": "内存余量不足"})
                self.assertEqual(self.client.post("/api/ops/containers/models/memory", json={"mb": 512}).status_code, 409)
                client.request.side_effect = httpx.ConnectError("not installed")
                self.assertEqual(self.client.get("/api/ops/containers").status_code, 503)
            with patch("app.main.settings", replace(cfg, ops_url="unix:///tmp/other")):
                self.assertEqual(self.client.get("/api/ops/containers").status_code, 503)
            legacy.assert_not_called()

    def test_upk_restart_guard_while_indexing(self):
        cfg = replace(settings, ops_url="unix:///run/nas-ai-space-upk/ops.sock")
        with patch("app.main.settings", cfg), patch.object(state.database, "active_index_task", return_value={"id": 1}), \
                patch("app.main._ops_proxy") as proxy:
            self.assertEqual(self.client.post("/api/ops/containers/models/restart").status_code, 409)
            proxy.assert_not_called()

    def test_non_admin_forbidden_and_anonymous_unauthorized(self) -> None:
        username = f"ops-member-{time.time_ns()}"
        created = self.client.post("/api/users", json={
            "username": username,
            "display_name": "运维成员",
            "password": "strong-password",
            "role": "member",
            "library_ids": [],
        })
        self.assertEqual(created.status_code, 201)
        login = self.client.post("/api/auth/login", json={"username": username, "password": "strong-password"})
        self.assertEqual(login.status_code, 200)
        headers = {"Authorization": f"Bearer {login.json()['token']}"}
        self.assertEqual(self.client.get("/api/ops/containers", headers=headers).status_code, 403)
        self.assertEqual(self.client.post("/api/ops/containers/app/restart", headers=headers).status_code, 403)
        self.assertEqual(
            self.client.post("/api/ops/containers/app/memory", json={"mb": 512}, headers=headers).status_code,
            403,
        )
        secured = replace(settings, api_token="ops-proxy-token")
        with patch("app.main.settings", secured):
            self.assertEqual(self.client.get("/api/ops/containers").status_code, 401)

    def test_service_whitelist_and_memory_range_rejected(self) -> None:
        self.assertEqual(self.client.post("/api/ops/containers/nginx/memory", json={"mb": 512}).status_code, 404)
        self.assertEqual(self.client.post("/api/ops/containers/nginx/restart").status_code, 404)
        self.assertEqual(self.client.post("/api/ops/containers/app/memory", json={"mb": 100}).status_code, 422)
        self.assertEqual(self.client.post("/api/ops/containers/app/memory", json={"mb": 99999}).status_code, 422)

    def test_ops_unreachable_returns_503(self) -> None:
        import httpx

        broken = Mock()
        broken.request.side_effect = httpx.ConnectError("connection refused")
        with patch("app.main._ops_http", return_value=broken):
            response = self.client.get("/api/ops/containers")
            restart = self.client.post("/api/ops/containers/vision/restart")
        self.assertEqual(response.status_code, 503)
        self.assertIn("资源代理不可用", response.json()["detail"])
        self.assertEqual(restart.status_code, 503)

    def test_proxy_success_payloads(self) -> None:
        containers = {"containers": [{
            "name": "nas-ai-space-app-1",
            "service": "app",
            "status": "running",
            "mem_usage_bytes": 805306368,
            "mem_limit_bytes": 1610612736,
            "restart_count": 0,
            "oom_killed": False,
        }]}
        client = Mock()
        client.request.return_value = _FakeOpsResponse(200, containers)
        with patch("app.main._ops_http", return_value=client):
            response = self.client.get("/api/ops/containers")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["containers"][0]["service"], "app")

        client.request.return_value = _FakeOpsResponse(200, {
            "service": "vision",
            "mem_limit_mb": 3072,
            "mem_limit_bytes": 3072 * 1024 * 1024,
        })
        with patch("app.main._ops_http", return_value=client):
            response = self.client.post("/api/ops/containers/vision/memory", json={"mb": 3072})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["mem_limit_mb"], 3072)
        client.request.assert_called_with(
            "POST", f"{settings.ops_url}/containers/vision/memory", json={"mb": 3072},
        )

        client.request.return_value = _FakeOpsResponse(200, {"service": "app", "restarting": True})
        with patch("app.main._ops_http", return_value=client):
            response = self.client.post("/api/ops/containers/app/restart")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["restarting"])
        self.assertIn("短暂断开", response.json()["notice"])

    def test_ops_error_detail_is_forwarded(self) -> None:
        client = Mock()
        client.request.return_value = _FakeOpsResponse(400, {"detail": "内存上限需在 256-8192 MB 之间"})
        with patch("app.main._ops_http", return_value=client):
            response = self.client.post("/api/ops/containers/vision/memory", json={"mb": 512})
        self.assertEqual(response.status_code, 502)
        self.assertIn("资源代理异常", response.json()["detail"])
        self.assertIn("256-8192", response.json()["detail"])


class AccountSecurityReviewTests(unittest.TestCase):
    """账号体系设计审查修复的配套测试（匿名兜底/会话节流/登录限流/任务去重/系统信息脱敏）。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.client_context = TestClient(app)
        cls.client = cls.client_context.__enter__()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client_context.__exit__(None, None, None)

    def tearDown(self) -> None:
        state.database.execute("DELETE FROM users")
        LOGIN_FAILURES.clear()

    def _temp_database(self, prefix: str) -> Database:
        temp = tempfile.TemporaryDirectory(prefix=prefix)
        self.addCleanup(temp.cleanup)
        database = Database(Path(temp.name) / "index.db")
        database.initialize()
        return database

    def test_anonymous_owner_fallback_only_before_bootstrap(self) -> None:
        database = self._temp_database("nas-ai-anon-")
        with patch.object(state, "database", database):
            # 纯首次启动窗口（users 表为空）：匿名请求仍按本地 owner 放行
            self.assertEqual(self.client.get("/api/system").status_code, 200)
        database.create_user("occupied-admin", "已初始化管理员", "scrypt$16384$8$1$invalid$invalid", "owner", [])
        with patch.object(state, "database", database):
            # bootstrap 完成后无有效 token/会话一律 401
            self.assertEqual(self.client.get("/api/system").status_code, 401)
            # 公开端点不受影响
            self.assertEqual(self.client.get("/api/health").status_code, 200)
            self.assertEqual(self.client.get("/api/auth/bootstrap").status_code, 200)
            login = self.client.post(
                "/api/auth/login",
                json={"username": "occupied-admin", "password": "wrong-password"},
            )
            self.assertEqual(login.status_code, 401)

    def test_resolve_session_throttles_last_seen_writes(self) -> None:
        from app.security import token_digest

        database = self._temp_database("nas-ai-throttle-")
        user = database.create_user("节流用户", "节流用户", "hash", "member", [])
        token_hash = token_digest("throttle-token")
        expires_at = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(timespec="seconds")
        database.create_session(int(user["id"]), token_hash, expires_at)
        writes = 0
        original_execute = database.execute

        def counting_execute(query, params=()):
            nonlocal writes
            if "last_seen_at" in query:
                writes += 1
            return original_execute(query, params)

        with patch.object(database, "execute", side_effect=counting_execute):
            self.assertIsNotNone(database.resolve_session(token_hash))
            self.assertIsNotNone(database.resolve_session(token_hash))
        self.assertEqual(writes, 1)
        # 距上次写入超过 600 秒后再次刷新
        session_id = next(iter(database._session_seen_at))
        database._session_seen_at[session_id] -= 601
        with patch.object(database, "execute", side_effect=counting_execute):
            self.assertIsNotNone(database.resolve_session(token_hash))
        self.assertEqual(writes, 2)

    def test_login_rate_limit_account_bucket_spans_ips(self) -> None:
        from app.main import _login_failure_key, _login_retry_after, _register_login_failure

        request = Mock()
        request.client.host = "10.9.9.9"
        # 限流 key 对账号名做大小写/空白规范化
        self.assertEqual(_login_failure_key(request, "  Victim  "), "10.9.9.9\0victim")

        LOGIN_FAILURES.clear()
        try:
            for index in range(30):
                _register_login_failure(f"10.0.0.{index}\0victim")
            # 第 31 个全新 IP 也命中同一账号的跨 IP 桶
            self.assertGreaterEqual(_login_retry_after("192.168.1.1\0victim"), 1)
            # 其它账号不受影响
            self.assertEqual(_login_retry_after("192.168.1.1\0other-account"), 0)
        finally:
            LOGIN_FAILURES.clear()

    def test_reindex_and_caption_submissions_dedupe_per_file(self) -> None:
        # The API test classes share a catalog. Don't register the parent of
        # every other test's source just to exercise a single file.
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=SCAN_ROOT))).resolve()
        library = state.database.create_library(f"去重库-{time.time_ns()}", str(folder))
        self.addCleanup(state.database.execute, "DELETE FROM libraries WHERE id=?", (library["id"],))
        file_id = state.database.upsert_files([{
            "library_id": int(library["id"]),
            "path": str(folder / "dedup.txt"),
            "relative_path": "dedup.txt",
            "name": "dedup.txt",
            "extension": ".txt",
            "kind": "document",
            "mime_type": "text/plain",
            "size": 10,
            "mtime_ns": 1,
            "inode": 1,
            "scan_token": "token-1",
        }])[0][0]
        # 同一文件已有排队中的 index_files 任务时，重复提交（含 caption 重建）自动合并
        pending = state.database.create_task("index_files", {"file_ids": [file_id]}, 8)
        reindex = self.client.post(f"/api/files/{file_id}/reindex")
        self.assertEqual(reindex.status_code, 202)
        self.assertEqual(reindex.json(), {"task_id": pending, "existing": True})
        caption = self.client.put(f"/api/files/{file_id}/caption", json={"caption": "手动描述"})
        self.assertEqual(caption.status_code, 202)
        self.assertEqual(caption.json()["task_id"], pending)
        self.assertTrue(caption.json()["existing"])
        # 任务结束后再次提交会创建新任务
        state.database.mark_task_cancelled(pending)
        fresh = self.client.post(f"/api/files/{file_id}/reindex")
        self.assertEqual(fresh.status_code, 202)
        self.assertFalse(fresh.json()["existing"])
        state.database.mark_task_cancelled(fresh.json()["task_id"])

    def test_system_endpoint_masks_topology_for_members(self) -> None:
        from app.security import token_digest

        database = self._temp_database("nas-ai-mask-")
        expires_at = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(timespec="seconds")
        member = database.create_user("普通成员", "普通成员", "hash", "member", [])
        member_token = "mask-member-token"
        database.create_session(int(member["id"]), token_digest(member_token), expires_at)
        admin = database.create_user("管理员", "管理员", "hash", "admin", [])
        admin_token = "mask-admin-token"
        database.create_session(int(admin["id"]), token_digest(admin_token), expires_at)
        with patch.object(state, "database", database):
            member_view = self.client.get(
                "/api/system",
                headers={"Authorization": f"Bearer {member_token}"},
            )
            self.assertEqual(member_view.status_code, 200)
            member_config = member_view.json()["configuration"]
            for key in ("scan_root", "scan_roots", "upload_root", "recycle_root", "model_endpoints"):
                self.assertNotIn(key, member_config)
            # 前端 member 首页算力卡片依赖的字段保留
            self.assertIn("indexing", member_config)
            self.assertIn("hardware", member_view.json())
            self.assertIn("metrics", member_view.json())
            self.assertIn("configured", member_view.json()["local_ai"])
            admin_view = self.client.get(
                "/api/system",
                headers={"Authorization": f"Bearer {admin_token}"},
            )
            self.assertEqual(admin_view.status_code, 200)
            admin_config = admin_view.json()["configuration"]
            self.assertIn("scan_root", admin_config)
            self.assertIn("upload_root", admin_config)
            self.assertIn("model_endpoints", admin_config)
