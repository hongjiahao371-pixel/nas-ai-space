from __future__ import annotations

import asyncio
import tempfile
import tarfile
import hashlib
import hmac
import html
import io
import json
import logging
import mimetypes
import os
import re
import secrets
import sqlite3
import subprocess
import unicodedata
import shutil
import threading
import time
import csv
import zipfile
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Any, Literal, Optional
from urllib.parse import parse_qs, quote, unquote, urlsplit

import httpx
from fastapi import BackgroundTasks, Body, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.config import mount_path, settings
from app.database import Database, configure_database
from app.security import hash_password, session_token, token_digest, verify_password
from app.services.backup_store import BackupStore
from app.services.backup_schedule import BackupSchedule
from app.services.recovery import create_database_backup, database_points
from app.services.document_preview import document_preview, supports_document_preview
from app.services.design_search import PAGE_LIMIT, document_pdf, page_count, page_thumbnail, render_page, supports_pages
from app.services.document_preview import LAYOUT_EXTENSIONS, MAX_PDF_BYTES
from app.services.office_preview import office_pdf_path
from app.services.extractors import BROWSER_IMAGE_PREVIEW_EXTENSIONS, DESIGN_EXTENSIONS, create_thumbnail
from app.services.hardware import detect_hardware, memory_runtime, runtime_metrics
from app.services.ingest import project_inbox
from app.services.local_ai import LocalAIClient, ModelMemoryPressure
from app.services.look_files import LUT_EXTENSIONS
from app.services.productivity import ARTIFACT_TYPES, ProductivityService
from app.services.proxy import comment_is_audio_only, comment_video_cache, comment_video_revision
from app.services.proxy import (
    LOW_BITRATE_PROFILES, PLAYBACK_PROFILES, library_proxy_path, low_bitrate_path,
    needs_browser_proxy, needs_browser_audio_proxy, usable_proxy,
)
from app.services.recycle import RecycleBin
from app.services.review_interchange import export_review_markers
from app.services.review_reports import REVIEW_COLUMNS, review_pdf, review_prompt, review_report_row, review_workbook
from app.services.search import SearchService
from app.services.index_scope import reset_project, scope_change, scope_page
from app.services.multimodal import MultimodalService
from app.services.video_moments import VideoMoments
from app.services.integration_keys import create_key, public_keys, resolve_key, allowed_request
from app.services.watcher import LibraryWatcher
from app.services import audio_waveform, live_preview, project_upload
from app.services.tasks import TaskManager
from app.services.vectors import VectorStore
from app.services.scanner import indexed_source_path, RAW_IMAGE_EXTENSIONS, file_kind, file_mime, is_text_source
from app.services.share_presentation import LOGO_LIMIT, POSTER_LIMIT
from app.services.share_presentation import normalize_stamp_image, normalize_share_logo, normalize_share_origin, share_qr_png
from app.services.share_settings import ShareRemoval, ShareSettingsPatch, ShareVerification
from app.services.share_settings import stamp_digest, change_share_settings, remove_share, share_settings, verify_share_link
from app.services.share_watermarks import WatermarkResolution, active_watermark_share, cleanup_deleted_watermarks, watermark_ready, watermark_request
from app.services.watermark_delivery import watermark_progress
from app.services.share_cloud_cache import cache_limits
from app.services.cloud_inventory import delete_idle_object, list_cloud_objects
from app.services.project_colors import coverage as project_color_coverage
from app.services.project_file_filters import ProjectFileFilters, MediaCriteria
from app.services.project_tags import TagConflict, list_project_tags, manage_project_tag
from app.services.workspaces import share_expiry_utc, share_expires_in_ms, share_is_active
from app.services.workspaces import COMMENT_ROLES, EDIT_ROLES, MANAGE_ROLES, WorkspaceService, normalize_project_tags, shared_versions as _shared_versions


logger = logging.getLogger(__name__)
SESSION_COOKIE = "nas_ai_session"
CSRF_COOKIE = "nas_ai_csrf"


class LibraryCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    path: str = Field(min_length=1, max_length=2048)


class AskRequest(BaseModel):
    question: str = Field(min_length=2, max_length=2000)
    kind: str = ""
    conversation_id: Optional[int] = None
    space_id: Optional[int] = None
    project_id: Optional[int] = None
    file_ids: list[int] = Field(default_factory=list, max_length=500)


class MomentAnnotationCreate(BaseModel):
    query: str = Field(min_length=2, max_length=500)
    time: float = Field(ge=0)
    revision: str = Field(min_length=1, max_length=80)
    note: str = Field(default='', max_length=300)


class IntegrationKeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    library_ids: list[int] = Field(min_length=1, max_length=100)
    expires_days: Optional[int] = Field(default=None, ge=1, le=365)


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=8, max_length=512)


class BootstrapRequest(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    display_name: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=8, max_length=512)


class UserCreate(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    display_name: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=8, max_length=512)
    role: str = "member"
    enabled: bool = True
    library_ids: list[int] = []


class UserUpdate(BaseModel):
    display_name: str = Field(min_length=1, max_length=80)
    password: str = Field(default="", max_length=512)
    role: str = "member"
    enabled: bool = True
    library_ids: list[int] = []


class PersonUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class AlbumUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class RecycleRequest(BaseModel):
    file_ids: list[int] = Field(min_length=1, max_length=100)


class SnapshotRestoreRequest(BaseModel):
    confirm: str = Field(min_length=1, max_length=200)


class OpsMemoryRequest(BaseModel):
    mb: int = Field(strict=True, ge=256, le=8192)


class CaptionUpgradeRequest(BaseModel):
    limit: int = Field(default=50, ge=1, le=200)


class CaptionUpdate(BaseModel):
    caption: str = Field(default="", max_length=4000)


class TranscriptUpdate(BaseModel):
    transcript: str = Field(default="", max_length=200000)


class FeedbackUpdate(BaseModel):
    query: str = Field(default="", max_length=1000)
    verdict: str
    note: str = Field(default="", max_length=1000)


class TagsUpdate(BaseModel):
    tags: list[str] = Field(default_factory=list, max_length=20)


class SmartAlbumCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    query: str = Field(default="", max_length=1000)
    kind: str = ""
    filters: dict[str, Any] = Field(default_factory=dict)


class SmartAlbumUpdate(SmartAlbumCreate):
    expected_updated_at: str = Field(min_length=1, max_length=64)


class PersonMerge(BaseModel):
    target_id: int
    source_ids: list[int] = Field(min_length=1, max_length=100)


class PersonSplit(BaseModel):
    face_ids: list[int] = Field(min_length=1, max_length=500)
    name: str = Field(default="", max_length=80)


class CoverUpdate(BaseModel):
    item_id: int


class EventMerge(BaseModel):
    target_id: int
    source_ids: list[int] = Field(min_length=1, max_length=100)


class EventSplit(BaseModel):
    file_ids: list[int] = Field(min_length=1, max_length=1000)
    name: str = Field(min_length=1, max_length=100)


class IndexRequest(BaseModel):
    limit: int = Field(default=200, ge=1, le=100000)
    library_id: Optional[int] = None
    kind: str = ""
    order: str = "balanced"


class IndexPolicyUpdate(BaseModel):
    enabled: bool = False
    start_hour: int = Field(default=0, ge=0, le=23)
    end_hour: int = Field(default=7, ge=0, le=23)
    batch_size: int = Field(default=200, ge=1, le=10000)
    library_id: Optional[int] = None
    kind: str = ""
    order: str = "balanced"


class IndexControllerReport(BaseModel):
    state: str = Field(default="idle", max_length=40)
    message: str = Field(default="", max_length=500)
    task_id: Optional[int] = None
    repairable: int = Field(default=0, ge=0)
    retry_waiting: int = Field(default=0, ge=0)
    terminal_failures: int = Field(default=0, ge=0)
    pending: int = Field(default=0, ge=0)
    caption_pending: int = Field(default=0, ge=0)
    available_memory_bytes: int = Field(default=0, ge=0)
    free_swap_bytes: int = Field(default=0, ge=0)


class ProjectFields(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=4000)
    color: str = Field(default="#7c8cff", pattern=r"^#[0-9A-Fa-f]{6}$")


class IngestPolicy(BaseModel, extra="forbid"):
    sidecar: bool = Field(default=False, strict=True)
    auto_sync: bool = False
    playback: Literal["", "480p", "720p", "1080p"] = ""
    editing: Literal["", "720p", "1080p"] = ""


def _validate_auto_export(policy: IngestPolicy | None, directory: Path | None):
    if policy and policy.sidecar:
        if not directory or not policy.editing:
            raise HTTPException(409, "自动写入需要关联 NAS 目录并选择 ProRes 档位")
        from app.services.editing_proxy import check_export_directory
        try:
            check_export_directory(settings, directory)
        except (OSError, ValueError) as exc:
            raise HTTPException(409, "此关联目录没有可写维护挂载，请关闭自动写入或配置挂载") from exc


class ProjectImportOnce(BaseModel, extra="forbid"):
    library_id: int = Field(ge=1, strict=True)
    directory: str = Field(min_length=1, max_length=4096)
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class ProjectCreate(ProjectFields):
    import_once: ProjectImportOnce | None = None
    ingest: IngestPolicy | None = None
    all_members: bool = False
    directory: str | None = Field(default=None, min_length=1, max_length=4096)
    exclude_ai: bool = Field(default=False, strict=True)


class ProjectVisibility(BaseModel):
    all_members: bool


class ProjectInfo(ProjectFields):
    status: str = Field(default="active", pattern=r"^(active|archived)$")


class ProjectUpdate(ProjectInfo):
    expected: Optional[ProjectInfo] = None


class ProjectNASUpdate(BaseModel):
    ingest: IngestPolicy | None = None
    expected_exclude_ai: bool | None = Field(default=None, strict=True)
    directory: Optional[str] = Field(default=None, max_length=4096)
    all_members: bool = False
    exclude_ai: bool = False


class ProjectMemberUpdate(BaseModel):
    user_id: int
    role: str = Field(pattern=r"^(manager|editor|reviewer|viewer)$")


class ProjectFolderCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    parent_id: Optional[int] = None


class ProjectFolderSnapshot(BaseModel):
    expected_name: str
    expected_parent_id: Optional[int]


class ProjectFolderUpdate(ProjectFolderCreate, ProjectFolderSnapshot):
    parent_id: Optional[int]


class ProjectStatusesUpdate(BaseModel):
    items: list[dict[str, Any]] = Field(min_length=1, max_length=20)
    replacement_status: Optional[str] = Field(default=None, min_length=1, max_length=40)


class AssetCreate(BaseModel):
    file_id: int
    folder_id: Optional[int] = None
    title: str = Field(default="", max_length=240)


class AssetUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    description: str = Field(default="", max_length=4000)
    status: str = Field(default="draft", max_length=40)
    rating: int = Field(default=0, ge=0, le=5)
    folder_id: Optional[int] = None
    assignee_id: Optional[int] = None


class AssetPatch(AssetUpdate):
    title: Optional[str] = Field(default=None, min_length=1, max_length=240)


class AssetBatchUpdate(BaseModel):
    asset_ids: list[Annotated[int, Field(gt=0)]] = Field(min_length=1, max_length=500)
    assignee_id: Optional[int] = Field(default=None, gt=0, lt=2**63)
    status: Optional[str] = Field(default=None, max_length=40)
    rating: Optional[int] = Field(default=None, ge=0, le=5)
    add_tags: list[Annotated[str, Field(max_length=40)]] = Field(default_factory=list, max_length=12)
    remove_tags: list[Annotated[str, Field(max_length=40)]] = Field(default_factory=list, max_length=12)
    folder_id: Optional[int] = Field(default=None, gt=0)


class SearchMediaCriteria(MediaCriteria):
    project_rules: str = Field(default="", max_length=4000)


class ProjectSearchRules(ProjectFileFilters):
    model_config = {"extra": "forbid"}
    folder_id: int | None = Field(default=None, gt=0, lt=2**63)
    status: str = Field(default="", max_length=40)
    min_rating: int | None = Field(default=None, ge=1, le=5)
    tags: list[Annotated[str, Field(max_length=40)]] = Field(default_factory=list, max_length=12)


class SmartFolderRules(ProjectFileFilters):
    folder_id: Optional[int] = Field(default=None, gt=0)
    query: str = Field(default="", max_length=250)
    status: str = Field(default="", max_length=40)
    kind: Literal["", "image", "video", "audio", "document", "archive", "other"] = ""
    min_rating: Optional[int] = Field(default=None, ge=1, le=5)
    min_short_edge: Optional[int] = Field(default=None, ge=1, le=65535)
    min_duration: Optional[float] = Field(default=None, ge=0, le=864000)
    max_duration: Optional[float] = Field(default=None, ge=0, le=864000)
    tags: list[Annotated[str, Field(max_length=40)]] = Field(default_factory=list, max_length=12)


class ProjectSmartFolderCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    filters: SmartFolderRules


class CaptureKeyCreate(BaseModel):
    name: str = Field(default="浏览器采集", min_length=1, max_length=80)


class AssetVersionCreate(BaseModel):
    file_id: int
    request_key: Optional[str] = Field(default=None, pattern=r"^[0-9a-f]{32}$", max_length=32)
    label: str = Field(default="", max_length=120)
    notes: str = Field(default="", max_length=2000)


class AssetVersionUpdate(BaseModel):
    label: Optional[str] = Field(default=None, min_length=1, max_length=120)
    notes: Optional[str] = Field(default=None, max_length=2000)
    archived: Optional[bool] = None
    make_current: bool = False


class AssetVersionOrder(BaseModel):
    expected_order: list[Annotated[int, Field(gt=0)]] | None = None
    version_ids: list[Annotated[int, Field(gt=0)]] = Field(min_length=1)


class LookPreviewCreate(BaseModel):
    lut_file_id: int


class BatchProxyCreate(BaseModel):
    asset_ids: list[Annotated[int, Field(gt=0)]] = Field(min_length=1, max_length=500)
    purpose: Literal["playback", "editing"]
    profile: Literal["480p", "720p", "1080p"]


class ProxyInspection(BaseModel, extra="forbid"):
    version_ids: list[Annotated[int, Field(gt=0, le=2**63-1)]] = Field(min_length=1, max_length=500)
    profile: Literal["720p", "1080p"]


class ProxyBundleRequest(ProxyInspection):
    revisions: list[Annotated[str, Field(pattern=r"^[0-9a-f]{24}$")]] = Field(min_length=1, max_length=500)


class EditingProxySidecar(BaseModel):
    profile: Literal["720p", "1080p"] = "720p"
    expected_revision: str | None = Field(default=None, pattern=r"^[0-9a-f]{24}$")


class EditingProxyCreate(BaseModel):
    profile: Literal["720p", "1080p"] = "720p"


class ReviewSessionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class DrawingPoint(BaseModel):
    x: float = Field(ge=0, le=1, allow_inf_nan=False)
    y: float = Field(ge=0, le=1, allow_inf_nan=False)


class DrawingStroke(BaseModel):
    color: str = Field(default="#ffcc57", pattern=r"^#[0-9a-fA-F]{6}$")
    space: Literal["media", "stage"] = "stage"
    points: list[DrawingPoint] = Field(min_length=2, max_length=500)


class ReviewCommentCreate(BaseModel):
    parent_id: Optional[int] = Field(default=None, gt=0)
    version_id: Optional[int] = None
    review_session_id: Optional[int] = None
    body: str = Field(min_length=1, max_length=4000)
    comment_type: str = Field(default="text", pattern=r"^(text|point|range|drawing)$")
    time_start: Optional[float] = Field(default=None, ge=0)
    time_end: Optional[float] = Field(default=None, ge=0)
    x: Optional[float] = Field(default=None, ge=0, le=1)
    y: Optional[float] = Field(default=None, ge=0, le=1)
    drawing: list[DrawingStroke] = Field(default_factory=list, max_length=200)
    visibility: str = Field(default="team", pattern=r"^(team|external)$")


class CommentResolve(BaseModel):
    resolved: bool = True


StampPosition = Literal["auto", "tl", "tc", "tr", "cl", "cc", "cr", "bl", "bc", "br"]


class BrandingImages(BaseModel):
    stamp_image: str | None = Field(default=None, max_length=4 * ((LOGO_LIMIT + 2) // 3))
    logo: Optional[str] = Field(default=None, max_length=4 * ((LOGO_LIMIT + 2) // 3))
    poster: Optional[str] = Field(default=None, max_length=4 * ((POSTER_LIMIT + 2) // 3))


class WorkspaceBrandingUpdate(BrandingImages):
    stamp_text: str | None = Field(default=None, max_length=100)
    stamp_position: StampPosition | None = None
    stamp_scale: int | None = Field(default=None, ge=12, le=70, strict=True)
    name: str = Field(default="NAS AI Space", min_length=1, max_length=100)
    color: str = Field(default="#7c8cff", pattern=r"^#[0-9a-fA-F]{6}$")
    share_origin: str = Field(default="", max_length=512)
    internal_watermark: str = Field(default="", max_length=100)
    watermark_resolution: WatermarkResolution | None = None


class ShareCreate(BaseModel):
    asset_id: Optional[int] = None
    version_id: Optional[int] = Field(default=None, gt=0)
    name: str = Field(min_length=1, max_length=120)
    access_code: str = Field(default="", max_length=120)
    expires_at: Optional[str] = None
    can_download: bool = False
    can_comment: bool = True
    can_view_versions: bool = False
    watermark_text: str = Field(default="", max_length=100)
    watermark_logo: bool = False
    watermark_position: StampPosition = "auto"
    stamp_digest: str = Field(default="", pattern=r"^(?:[0-9a-f]{64})?$")
    watermark_scale: int = Field(default=55, ge=12, le=70)
    brand_name: str = Field(default="NAS AI Space", max_length=100)
    brand_logo: str = Field(default="", max_length=4 * ((LOGO_LIMIT + 2) // 3))
    use_default_logo: bool = True
    brand_color: str = Field(default="#7c8cff", pattern=r"^#[0-9a-fA-F]{6}$")
    share_origin: str = Field(default="", max_length=512)
    asset_ids: Optional[list[Annotated[int, Field(gt=0)]]] = Field(default=None, min_length=1, max_length=500)
    folder_id: Optional[int] = Field(default=None, gt=0)
    smart_folder_id: Optional[int] = Field(default=None, gt=0)
    folder_ids: list[Annotated[int, Field(gt=0)]] | None = Field(default=None, min_length=1, max_length=500)
    visible_fields: Optional[list[Literal["description", "status", "rating", "tags", "metadata"]]] = Field(default=None, max_length=5)
    editable_fields: list[Literal["description", "status", "rating"]] = Field(default_factory=list, max_length=3)
    layout: Literal["list", "grid"] = "list"
    sort: Literal["updated", "name"] = "updated"
    cloud_quality: Literal["", "480p", "720p"] = ""
    file_watermark: bool = False
    watermark_resolution: WatermarkResolution | None = None


class FolderShareCreate(ShareCreate):
    folder_ids: list[Annotated[int, Field(gt=0)]] = Field(min_length=1, max_length=500)


class PublicShareAccess(BaseModel):
    pick: Literal["", "unrated", "rated", "4", "5"] = ""
    loaded_ids: list[Annotated[int, Field(gt=0, lt=2**63)]] = Field(default_factory=list, max_length=20000)
    reviewer_key: str = Field(default="", pattern=r"^(?:[a-f0-9]{64})?$")
    access_code: str = Field(default="", max_length=120)
    limit: int = Field(default=200, ge=1, le=200)
    offset: int = Field(default=0, ge=0, le=1000000)
    asset_id: Optional[int] = Field(default=None, gt=0)


class ShareCloudUpdate(BaseModel):
    quality: Literal["", "480p", "720p"]


class ShareCacheLimits(BaseModel):
    max_assets: int = Field(strict=True, ge=1, le=100)
    max_object_bytes: int = Field(strict=True, ge=1048576, le=2 * 1024**3, multiple_of=1048576)
    max_share_bytes: int = Field(strict=True, ge=1048576, le=32 * 1024**3, multiple_of=1048576)


class ShareCacheRetention(BaseModel):
    idle_days: Literal[-1, 0, 7, 30]


class PublicAssetEdit(BaseModel):
    reviewer_key: str = Field(default="", pattern=r"^(?:[a-f0-9]{64})?$")
    reviewer_name: str = Field(default="", max_length=60)
    access_code: str = Field(default="", max_length=120)
    description: Optional[str] = Field(default=None, max_length=4000)
    status: Optional[str] = Field(default=None, max_length=40)
    rating: Optional[int] = Field(default=None, ge=0, le=5)


class PublicReviewComment(BaseModel):
    access_code: str = Field(default="", max_length=120)
    asset_id: int
    version_id: Optional[int] = None
    parent_id: Optional[int] = Field(default=None, gt=0)
    guest_name: str = Field(min_length=1, max_length=80)
    body: str = Field(min_length=1, max_length=4000)
    time_start: Optional[float] = Field(default=None, ge=0)
    time_end: Optional[float] = Field(default=None, ge=0)
    x: Optional[float] = Field(default=None, ge=0, le=1)
    y: Optional[float] = Field(default=None, ge=0, le=1)
    drawing: list[DrawingStroke] = Field(default_factory=list, max_length=200)


class KnowledgeSpaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    project_id: Optional[int] = None


class KnowledgeSpaceUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)


class KnowledgeSpaceFiles(BaseModel):
    file_ids: list[int] = Field(min_length=1, max_length=500)


class ArtifactCreate(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    artifact_type: str = Field(default="report")
    prompt: str = Field(min_length=2, max_length=4000)
    file_ids: list[int] = Field(min_length=1, max_length=12)
    project_id: Optional[int] = None
    space_id: Optional[int] = None


class ArtifactVersionCreate(BaseModel):
    prompt: str = Field(min_length=2, max_length=4000)
    file_ids: list[int] = Field(min_length=1, max_length=12)


class AgentPlanCreate(BaseModel):
    prompt: str = Field(min_length=2, max_length=4000)
    file_ids: list[int] = Field(default_factory=list, max_length=500)
    actions: list[dict[str, Any]] = Field(min_length=1, max_length=20)
    project_id: Optional[int] = None
    space_id: Optional[int] = None


class AgentConfirm(BaseModel):
    confirmation: str = Field(min_length=1, max_length=120)


class AutomationCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    trigger_type: str = Field(default="manual")
    trigger: dict[str, Any] = Field(default_factory=dict)
    conditions: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    actions: list[dict[str, Any]] = Field(min_length=1, max_length=20)
    enabled: bool = False
    project_id: Optional[int] = None
    space_id: Optional[int] = None


class AutomationEnabled(BaseModel):
    enabled: bool


class AutomationRunCreate(BaseModel):
    file_ids: list[int] = Field(default_factory=list, max_length=500)


class AppState:
    database: Database
    ai: LocalAIClient
    vectors: VectorStore
    search: SearchService
    tasks: TaskManager
    watcher: LibraryWatcher
    recycle: RecycleBin
    workspaces: WorkspaceService
    productivity: ProductivityService
    media_tickets: dict[str, tuple[int, float]]
    proxy_bundles: dict
    workspace_tickets: dict[str, tuple[str, str, str, float, bool, str, int | None, int | None, str, bool, int | None, int, str]]


state = AppState()
INDEX_KINDS = {"", "image", "video", "audio", "document", "archive", "other"}
INDEX_ORDERS = {"balanced", "newest", "oldest", "smallest"}
# 容器资源面板可操作的服务白名单（与 ops 边车各自独立校验）
OPS_SERVICES = {"app", "vision", "reranker", "embedding", "qdrant", "speech", "multimodal", "multimodal-indexer"}
COMMENT_ATTACHMENT_MIMES = {
    "image/jpeg", "image/png", "image/gif", "image/webp", "image/bmp", "image/avif",
    "video/mp4", "video/webm", "video/quicktime", "video/x-matroska",
}
# 可在同源执行脚本的活跃内容类型，下载/预览一律强制 attachment
ACTIVE_CONTENT_MIMES = {
    "text/html", "image/svg+xml", "text/javascript", "application/javascript",
    "text/xml", "application/xhtml+xml",
}
LOGIN_FAILURES: dict[str, list[float]] = {}
PUBLIC_ACCESS_FAILURES: dict[str, list[float]] = {}
PUBLIC_COMMENT_ATTEMPTS: dict[str, list[float]] = {}
PUBLIC_RATING_ATTEMPTS: dict[str, list[float]] = {}
PUBLIC_ATTACHMENT_ATTEMPTS: dict[str, list[float]] = {}
CAPTURE_ATTEMPTS: dict[str, list[float]] = {}
CAPTURE_PROMPT_ATTEMPTS: dict[str, list[float]] = {}
AUTH_ATTACHMENT_ATTEMPTS: dict[str, list[float]] = {}
BOOTSTRAP_ATTEMPTS: dict[str, list[float]] = {}
LOGIN_FAILURES_LOCK = threading.Lock()
PUBLIC_RATE_LIMIT_LOCK = threading.Lock()
MEDIA_TICKETS_LOCK = threading.Lock()
WORKSPACE_TICKETS_LOCK = threading.Lock()
RATE_LIMIT_BUCKETS = 4096


@asynccontextmanager
async def lifespan(_: FastAPI):
    os.umask(0o077)
    settings.prepare()
    state.database = configure_database(settings.database_path)
    if not state.database.fetchone("SELECT id FROM libraries WHERE path = ?", (str(settings.upload_root),)):
        state.database.create_library("上传空间", str(settings.upload_root))
    state.ai = LocalAIClient(settings)
    state.ai.set_max_concurrency(
        detect_hardware().plan.inference_workers,
        settings.vision_concurrency,
    )
    state.vectors = VectorStore(settings)
    state.search = SearchService(state.database, state.ai, state.vectors)
    state.search.multimodal = MultimodalService(settings)
    # Existing collections get filter indexes during startup, outside queries.
    # Failure preserves the original search path and never replaces a collection.
    stores = [state.vectors] + ([state.search.multimodal.vectors] if state.search.multimodal.enabled else [])
    for store in stores:
        try:
            await asyncio.to_thread(store.ensure_filter_indexes)
        except Exception:
            logger.warning("素材筛选索引准备失败，保留现有检索", exc_info=True)
    state.video_moments = VideoMoments(state.search.multimodal)
    state.tasks = TaskManager(state.database, settings, state.ai, state.vectors)
    state.productivity = state.tasks.productivity
    state.recycle = RecycleBin(state.database, settings, state.vectors)
    state.workspaces = WorkspaceService(state.database)
    state.media_tickets = {}
    state.workspace_tickets = {}
    state.proxy_bundles = {}
    await state.tasks.start()
    state.watcher = LibraryWatcher(state.database, settings, state.tasks)
    await state.watcher.start()
    yield
    await state.watcher.stop()
    await state.tasks.stop()
    state.database.close()


app = FastAPI(
    title="NAS AI Space",
    version="1.25.0",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


@app.middleware("http")
async def production_headers(request: Request, call_next: Any) -> Any:
    request_id = request.headers.get("x-request-id", "").strip()[:128] or secrets.token_hex(12)
    if (
        request.method in {"POST", "PUT", "PATCH", "DELETE"}
        and request.cookies.get(SESSION_COOKIE)
        and not request.headers.get("authorization")
        and not request.headers.get("x-api-token")
        and not request.url.path.startswith(("/api/auth/login", "/api/auth/bootstrap", "/api/public/"))
    ):
        csrf_cookie = request.cookies.get(CSRF_COOKIE, "")
        csrf_header = request.headers.get("x-csrf-token", "")
        if not csrf_cookie or not csrf_header or not hmac.compare_digest(csrf_cookie, csrf_header):
            return JSONResponse({"detail": "CSRF 校验失败"}, status_code=403)
    if request.method in {'POST','PUT','PATCH','DELETE'} and getattr(getattr(state,'tasks',None),'quiescing',False):
        return JSONResponse({'detail':'正在创建完整恢复备份，请稍后重试'},status_code=503,headers={'Retry-After':'2'})
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if request.url.scheme == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' blob: data:; media-src 'self' blob:"
        + (f" {state.tasks.share_cloud_cache.origin}" if state.tasks.share_cloud_cache.configured else "") + "; "
        "style-src 'self' 'unsafe-inline'; script-src 'self' 'wasm-unsafe-eval'; worker-src 'self' blob:; connect-src 'self'; "
        "frame-src 'self' blob:; object-src 'none'; base-uri 'self'; frame-ancestors 'self'"
    )
    if request.url.path.startswith("/api/") and not request.url.path.startswith(("/api/media/", "/api/files/")):
        response.headers["Cache-Control"] = "no-store"
    return response


def require_auth(
    request: Request,
    authorization: Annotated[Optional[str], Header()] = None,
    x_api_token: Annotated[Optional[str], Header()] = None,
    token: Optional[str] = Query(default=None),
) -> dict[str, Any]:
    candidate = x_api_token or (token if settings.allow_query_token else None) or ""
    if authorization and authorization.lower().startswith("bearer "):
        candidate = authorization[7:].strip()
    if not candidate:
        candidate = request.cookies.get(SESSION_COOKIE, "")
    if settings.api_token and candidate and hmac.compare_digest(candidate, settings.api_token):
        return {
            "user_id": None,
            "username": "system",
            "display_name": "系统管理员",
            "role": "owner",
            "library_ids": None,
            "auth_type": "api_token",
        }
    if candidate.startswith('ais_read_'):
        principal = resolve_key(state.database, candidate)
        if not principal:
            raise HTTPException(401, '集成密钥已失效')
        if not allowed_request(request.method, request.url.path.rstrip('/')):
            raise HTTPException(403, '此集成密钥只允许检索、问答和素材预览')
        return principal
    if candidate:
        user = state.database.resolve_session(token_digest(candidate))
        if user:
            return {
                "user_id": int(user["id"]),
                "username": user["username"],
                "display_name": user["display_name"],
                "role": user["role"],
                "library_ids": user["library_ids"],
                "auth_type": "session",
            }
    # 匿名 owner 兜底只放行纯首次启动窗口（users 表为空）；bootstrap 完成后无凭据一律 401
    if not settings.api_token and state.database.user_count() == 0:
        return {
            "user_id": None,
            "username": "system",
            "display_name": "系统管理员",
            "role": "owner",
            "library_ids": None,
            "auth_type": "local",
        }
    raise HTTPException(status_code=401, detail="需要有效的访问令牌或账号会话")


Auth = Annotated[dict[str, Any], Depends(require_auth)]

_integration_vision_slot = threading.BoundedSemaphore(1)


@app.get('/api/integrations/keys')
def integration_key_list(principal: Auth) -> list[dict[str, Any]]:
    _require_admin(principal)
    return public_keys(state.database)


@app.post('/api/integrations/keys', status_code=201)
def integration_key_create(payload: IntegrationKeyCreate, principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    try:
        result = create_key(state.database, payload.name, payload.library_ids, payload.expires_days)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    _audit(principal, 'integration.key.create', 'integration_key', str(result['id']),
           {'name': result['name'], 'library_ids': result['library_ids'], 'expires_at': result['expires_at']})
    return result


@app.delete('/api/integrations/keys/{key_id}')
def integration_key_revoke(key_id: int, principal: Auth) -> dict[str, bool]:
    _require_admin(principal)
    if not state.database.fetchone('SELECT id FROM integration_keys WHERE id=?', (key_id,)):
        raise HTTPException(404, '集成密钥不存在')
    state.database.execute("UPDATE integration_keys SET revoked_at=? WHERE id=? AND revoked_at IS NULL",
                           (datetime.now(timezone.utc).isoformat(timespec='seconds'), key_id))
    _audit(principal, 'integration.key.revoke', 'integration_key', str(key_id))
    return {'revoked': True}


@app.get("/api/integrations/capabilities")
def integration_capabilities(principal: Auth) -> dict[str, Any]:
    return {
        "version": app.version,
        "credential": {"kind": principal['auth_type'], "readonly": principal['auth_type'] == 'integration_key',
                       "library_ids": _library_ids(principal)},
        "search": {"endpoint": "/api/search", "method": "GET", "media_first": True},
        "file": {"endpoint": "/api/files/{file_id}", "method": "GET"},
        "ask": {"endpoint": "/api/ask", "method": "POST", "citations": True},
        "vision": {"endpoint": "/api/integrations/vision", "method": "POST", "enabled": bool(settings.vision_model), "max_bytes": 8 * 1024 * 1024},
        "moments": {"endpoint": "/api/files/{file_id}/moments", "method": "GET", "sampled": True},
        "image_search": {"endpoint": "/api/search/image", "method": "POST"},
        "limitations": ["检索结果与视频时间点是候选，细节需核对", "索引覆盖不完整时未找到不代表不存在", "看图回答不是实时家电状态查询"],
    }


@app.post("/api/integrations/vision")
async def integration_vision(request: Request, principal: Auth,
                             question: str = Query(default="请描述这张图片中能看清的内容。", min_length=2, max_length=1000)) -> dict[str, Any]:
    if len(question.strip()) < 2:
        raise HTTPException(400, "问题至少两个有效字符")
    if not _integration_vision_slot.acquire(blocking=False):
        raise HTTPException(503, "看图分析繁忙，请稍后重试", headers={"Retry-After": "5"})
    try:
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > 8 * 1024 * 1024:
                raise HTTPException(413, "图片最大8MB")
            data.extend(chunk)
        try:
            answer = await asyncio.to_thread(state.ai.analyze_image, bytes(data), question.strip())
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except ModelMemoryPressure as exc:
            raise HTTPException(503, str(exc), headers={"Retry-After": "60"}) from exc
        except (RuntimeError, httpx.HTTPError, KeyError, IndexError, TypeError) as exc:
            raise HTTPException(503, "看图模型暂时不可用，请稍后重试") from exc
        return {"answer": answer, "source": "request_image", "stored": False,
                "limitations": "仅依据传入图片，细节与文字可能误识别；不能代替实时设备状态"}
    finally:
        _integration_vision_slot.release()


def _set_session_cookies(response: Response, request: Request, token: str) -> str:
    csrf = secrets.token_urlsafe(32)
    if request.headers.get("x-session-cookie") != "1":
        return csrf
    secure = request.url.scheme == "https"
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=30 * 86400,
        httponly=True,
        secure=secure,
        samesite="strict",
        path="/",
    )
    response.set_cookie(
        CSRF_COOKIE,
        csrf,
        max_age=30 * 86400,
        httponly=False,
        secure=secure,
        samesite="strict",
        path="/",
    )
    return csrf


def _library_ids(principal: dict[str, Any]) -> list[int] | None:
    if principal["role"] in {"owner", "admin"}:
        return None
    return [int(value) for value in principal.get("library_ids") or []]


def _is_admin(principal: dict[str, Any]) -> bool:
    return principal["role"] in {"owner", "admin"}


def _require_admin(principal: dict[str, Any]) -> None:
    if not _is_admin(principal):
        raise HTTPException(status_code=403, detail="需要管理员权限")


def _personal_user_id(principal: dict[str, Any]) -> int:
    user_id = principal.get("user_id")
    if user_id is None:
        raise HTTPException(status_code=409, detail="请使用本地账号登录后使用个人收藏、标签和对话")
    return int(user_id)


def _actor(principal: dict[str, Any]) -> str:
    return str(principal.get("username") or "system")


def _audit(
    principal: dict[str, Any],
    action: str,
    target_type: str = "",
    target_id: str = "",
    detail: dict[str, Any] | None = None,
) -> None:
    state.database.audit(
        action,
        _actor(principal),
        principal.get("user_id"),
        target_type,
        target_id,
        detail,
    )


def _allowed_library(principal: dict[str, Any], library_id: int) -> bool:
    allowed = _library_ids(principal)
    return allowed is None or library_id in allowed


def _visible_file(file_id: int, principal: dict[str, Any]) -> dict[str, Any]:
    row = state.database.get_file(file_id)
    if not row or not _allowed_library(principal, int(row["library_id"])):
        raise HTTPException(status_code=404, detail="文件不存在")
    return row


def _visible_library(library_id: int, principal: dict[str, Any]) -> dict[str, Any]:
    row = state.database.get_library(library_id)
    if not row or not _allowed_library(principal, library_id):
        raise HTTPException(status_code=404, detail="媒体库不存在")
    return row


def _project_context(
    project_id: int,
    principal: dict[str, Any],
    roles: set[str] | None = None,
) -> tuple[dict[str, Any], str]:
    project = state.workspaces.get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="项目不存在")
    role = state.workspaces.access_role(
        project_id,
        int(principal["user_id"]) if principal.get("user_id") is not None else None,
        _is_admin(principal),
    )
    if not role:
        raise HTTPException(status_code=404, detail="项目不存在")
    if roles is not None and role not in roles:
        raise HTTPException(status_code=403, detail="当前项目角色没有此操作权限")
    return project, role


def _space_context(
    space_id: int,
    principal: dict[str, Any],
) -> dict[str, Any]:
    user_id = _personal_user_id(principal)
    space = state.productivity.space_access(space_id, user_id, _is_admin(principal))
    if not space:
        raise HTTPException(status_code=404, detail="知识空间不存在")
    return space


def _validate_productivity_scope(
    principal: dict[str, Any],
    project_id: int | None,
    space_id: int | None,
    edit: bool = False,
) -> None:
    if project_id is not None:
        _project_context(project_id, principal, EDIT_ROLES if edit else None)
    if space_id is not None:
        space = _space_context(space_id, principal)
        if edit and int(space["owner_id"]) != _personal_user_id(principal) and not _is_admin(principal):
            if not space.get("project_id"):
                raise HTTPException(status_code=403, detail="只有知识空间所有者可以修改")
            _project_context(int(space["project_id"]), principal, EDIT_ROLES)


def _validate_file_ids(file_ids: list[int], principal: dict[str, Any]) -> list[int]:
    values = list(dict.fromkeys(int(value) for value in file_ids))
    for file_id in values:
        _visible_file(file_id, principal)
    return values


def _validate_scope_file_ids(
    file_ids: list[int],
    project_id: int | None,
    space_id: int | None,
) -> None:
    if project_id is None and space_id is None:
        return
    allowed = set(state.productivity.scope_file_ids(space_id, project_id) or [])
    if any(file_id not in allowed for file_id in file_ids):
        raise HTTPException(status_code=400, detail="所选资料不属于指定的工作范围")


def _validate_agent_actions(
    actions: list[dict[str, Any]],
    default_file_ids: list[int],
    principal: dict[str, Any],
) -> None:
    for action in actions:
        file_ids = [int(value) for value in action.get("file_ids") or default_file_ids]
        _validate_file_ids(file_ids, principal)
        if action.get("space_id"):
            _validate_productivity_scope(principal, None, int(action["space_id"]), edit=True)
        if action.get("project_id"):
            _validate_productivity_scope(principal, int(action["project_id"]), None, edit=True)


def _asset_context(
    asset_id: int,
    principal: dict[str, Any],
    roles: set[str] | None = None,
) -> tuple[dict[str, Any], str]:
    asset = state.workspaces.asset_detail(asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="素材不存在")
    _, role = _project_context(int(asset["project_id"]), principal, roles)
    return asset, role


def _version_context(
    version_id: int,
    principal: dict[str, Any],
    roles: set[str] | None = None,
    *,
    allow_archived: bool = False,
) -> tuple[dict[str, Any], dict[str, Any], str]:
    version = state.workspaces.version(version_id)
    if not version or (version["archived_at"] and not allow_archived):
        raise HTTPException(status_code=404, detail="素材版本不存在")
    asset, role = _asset_context(int(version["asset_id"]), principal, roles)
    return version, asset, role


def _is_active_content(mime_type: Any) -> bool:
    return str(mime_type or "").split(";")[0].strip().lower() in ACTIVE_CONTENT_MIMES


def _workspace_ticket(
    path: str,
    mime_type: str,
    filename: str,
    download: bool = False,
    lifetime: int = 3600,
    share_token: str = "",
    share_asset_id: int | None = None,
    share_version_id: int | None = None,
    cloud_object: str = "",
    text_preview: bool = False,
    attachment_comment_id: int | None = None,
    preview_pages: int = 0,
    watermark_revision: str = "",
    permission_revision: str = "",
) -> str:
    source = Path(path)
    if not source.is_file():
        raise HTTPException(status_code=404, detail="媒体文件不存在")
    now = time.monotonic()
    ticket = secrets.token_urlsafe(32)
    with WORKSPACE_TICKETS_LOCK:
        state.workspace_tickets = {
            key: value for key, value in state.workspace_tickets.items() if value[3] > now
        }
        if len(state.workspace_tickets) >= 4096:
            oldest = min(state.workspace_tickets, key=lambda key: state.workspace_tickets[key][3])
            state.workspace_tickets.pop(oldest, None)
        state.workspace_tickets[ticket] = (
            str(source),
            mime_type or "application/octet-stream",
            filename,
            now + max(60, min(86400, lifetime)),
            download,
            share_token,
            share_asset_id,
            share_version_id,
            cloud_object,
            text_preview,
            attachment_comment_id,
            preview_pages,
            watermark_revision,
            permission_revision,
        )
    return f"/api/workspace-media/{ticket}"


def _comment_attachment_path(name: str) -> Path:
    safe_name = Path(str(name)).name
    if not safe_name or safe_name in {".", ".."} or safe_name != str(name):
        raise HTTPException(status_code=404, detail="评论附件不存在")
    return settings.data_dir / "comment-attachments" / safe_name


def _comment_attachment_payload(
    attachment: dict[str, Any], share_token: str = "", share_asset_id: int | None = None,
    share_version_id: int | None = None, watermark_revision: str = "", permission_revision: str = "",
) -> dict[str, Any] | None:
    try:
        path = _comment_attachment_path(attachment["name"])
    except HTTPException:
        return None
    if not path.is_file():
        return None
    mime = str(attachment["mime"] or "")
    video = mime.startswith("video/")
    url = _workspace_ticket(
        str(path), mime, str(attachment["original_name"] or attachment["name"]), share_token=share_token,
        share_asset_id=share_asset_id, share_version_id=share_version_id,
        attachment_comment_id=attachment["comment_id"], watermark_revision=watermark_revision,
        permission_revision=permission_revision,
    )
    payload = {
        "name": attachment["name"], "original_name": attachment["original_name"],
        "mime": mime, "size_bytes": attachment["size_bytes"], "url": url,
    }
    if attachment.get("upload_id"):
        payload["upload_id"] = attachment["upload_id"]
    if video:
        try:
            cached = comment_video_cache(settings, path) / (comment_video_revision(path) + ".mp4")
        except FileNotFoundError:
            return None
        if cached.is_file():
            payload["preview_url"] = url + "?comment_preview=true"
    return payload


def _remove_comment_attachment_files(names: list[str]) -> None:
    for name in names:
        try:
            source = _comment_attachment_path(name)
            source.unlink(missing_ok=True)
            shutil.rmtree(comment_video_cache(settings, source), ignore_errors=True)
        except (HTTPException, OSError):
            continue


async def _save_comment_attachment(request: Request, comment_id: int, x_filename: str,
                                   guest_share: dict | None = None) -> dict[str, Any]:
    filename = Path(unquote((x_filename or "").replace("\x00", ""))).name.strip()
    if not filename or filename in {".", ".."}:
        raise HTTPException(status_code=400, detail="缺少有效文件名")
    mime = mimetypes.guess_type(filename)[0] or ""
    if mime not in COMMENT_ATTACHMENT_MIMES:
        raise HTTPException(status_code=400, detail="仅支持常见图片或视频附件")
    upload_key = request.headers.get("X-Attachment-Key")
    if upload_key is not None and not re.fullmatch(r"[a-f0-9]{32}", upload_key):
        raise HTTPException(status_code=400, detail="附件上传标识无效")
    digest = hashlib.sha256() if upload_key else None
    content_length = request.headers.get("content-length")
    try:
        declared_bytes = int(content_length) if content_length else 0
    except ValueError:
        declared_bytes = 0
    if declared_bytes > settings.comment_attachment_max_bytes:
        raise HTTPException(status_code=413, detail="附件超过大小限制")
    directory = settings.data_dir / "comment-attachments"
    directory.mkdir(parents=True, exist_ok=True)
    free_bytes = shutil.disk_usage(directory).free
    if declared_bytes and declared_bytes + 256 * 1024 * 1024 > free_bytes:
        raise HTTPException(status_code=507, detail="NAS 可用空间不足")
    stored_name = f"{secrets.token_hex(8)}{Path(filename).suffix.lower()}"
    destination = directory / stored_name
    temporary = destination.with_name(f".{destination.name}.{secrets.token_hex(6)}.part")
    written = 0
    last_space_check = 0
    try:
        with temporary.open("xb") as handle:
            async for chunk in request.stream():
                written += len(chunk)
                if written > settings.comment_attachment_max_bytes:
                    raise HTTPException(status_code=413, detail="附件超过大小限制")
                if written - last_space_check >= 64 * 1024 * 1024:
                    last_space_check = written
                    if shutil.disk_usage(directory).free < 256 * 1024 * 1024:
                        raise HTTPException(status_code=507, detail="NAS 可用空间不足")
                if digest is not None:
                    digest.update(chunk)
                handle.write(chunk)
            handle.flush()
            os.fsync(handle.fileno())
        if not written:
            raise HTTPException(status_code=400, detail="不能上传空文件")
        os.replace(temporary, destination)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    try:
        receipt = state.workspaces.add_comment_attachment(
            comment_id, stored_name, filename, mime, written, upload_key, digest.hexdigest() if digest else None,
            guest_share=guest_share,
        )
        if receipt["name"] != stored_name:
            destination.unlink(missing_ok=True)
        return receipt
    except ValueError as exc:
        destination.unlink(missing_ok=True)
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception:
        destination.unlink(missing_ok=True)
        raise


def _share_context(token: str, access_code: str = "") -> dict[str, Any]:
    share = state.workspaces.share_by_token(token)
    if not share:
        raise HTTPException(status_code=404, detail="分享不存在、已关闭或已过期")
    if share.get("access_code_hash") and not verify_password(access_code, str(share["access_code_hash"])):
        raise HTTPException(status_code=401, detail="访问码错误")
    if not share_is_active(share):
        raise HTTPException(status_code=404, detail="分享不存在、已关闭或已过期")
    # 记下来源 token，后续签发的 workspace ticket 消费时回查分享仍有效
    share["token"] = token
    return share


async def _queue_watermarks(share: dict[str, Any], copies: list[tuple[int, str]]) -> None:
    current = state.workspaces.share(share["id"])
    for version_id, key in copies:
        if not share_is_active(current):
            break
        await state.tasks.submit_unique(
            "share_watermark", {"share_id": share["id"], "version_id": version_id, "key": key},
            priority=9, user_id=share["created_by"],
        )

async def _prepare_asset_preview(version: dict, user_id: int | None) -> dict:
    file = state.database.get_file(version["file_id"]) if version.get("file_id") else None
    if not file or not Path(file["path"]).is_file():
        return {}
    source = Path(file["path"])
    if source.suffix.lower() in LAYOUT_EXTENSIONS:
        pdf = office_pdf_path(settings, source)
        if pdf.is_file():
            return {"office_pdf": str(pdf)}
        task_type = "office_preview"
    elif version["kind"] in {"video", "audio"}:
        if version.get("proxy_path") and Path(version["proxy_path"]).is_file():
            return {}
        compatible = needs_browser_audio_proxy if version["kind"] == "audio" else needs_browser_proxy
        if not await asyncio.to_thread(compatible, source):
            return {}
        task_type = "generate_proxy" if version.get("id") is not None else "library_media_proxy"
    else:
        return {}
    info = source.stat()
    revision = f"{info.st_size}:{info.st_mtime_ns}"
    payload = {"source_revision": revision}
    if version.get("id") is not None:
        payload["version_id"] = version["id"]
    if task_type == "office_preview":
        # All entry points render the same source PDF. Also recognize older
        # version-scoped tasks so an upgrade cannot duplicate an active render.
        payload["file_id"] = file["id"]
        scope = """coalesce(json_extract(payload_json,'$.file_id'),
            (SELECT file_id FROM asset_versions
             WHERE id=json_extract(tasks.payload_json,'$.version_id')))"""
        identifier_value = file["id"]
    elif task_type == "library_media_proxy":
        if revision != f"{file['size']}:{file['mtime_ns']}":
            return {"preview_status": "error"}
        cached = library_proxy_path(settings, file, revision)
        if usable_proxy(cached):
            return {"library_proxy": str(cached)}
        payload["file_id"] = file["id"]
        scope = "coalesce(json_extract(payload_json,'$.quality'),'')='' AND json_extract(payload_json,'$.file_id')"
        identifier_value = file["id"]
    else:
        scope = "json_extract(payload_json,'$.version_id')"
        identifier_value = version["id"]
    latest = state.database.fetchone(
        f"""SELECT status FROM tasks WHERE type=? AND {scope}=?
           AND coalesce(json_extract(payload_json,'$.source_revision'),'')=? ORDER BY id DESC LIMIT 1""",
        (task_type, identifier_value, revision),
    )
    if latest and latest["status"] in {"failed", "cancelled"}:
        return {"preview_status": "error"}
    if latest and latest["status"] in {"pending", "running"}:
        return {"preview_status": "processing"}
    await state.tasks.submit_unique(task_type, payload, priority=5, user_id=user_id)
    return {"preview_status": "processing"}


def _public_asset_payload(
    asset_id: int, share: dict[str, Any], copies: list[tuple[int, str]],
) -> dict[str, Any]:
    asset = state.workspaces.asset_detail(asset_id)
    if not asset or int(asset["project_id"]) != int(share["project_id"]):
        raise HTTPException(status_code=404, detail="分享素材不存在")
    versions = _shared_versions(asset, share)
    visible = set(share["options"].get("visible_fields", ("description", "rating", "status", "metadata")))
    protected = share["options"].get("file_watermark", False)
    public_versions = []
    share_token = str(share.get("token") or "")
    watermark_revision = share["options"].get("watermark_revision", "")
    permission_revision = share["options"].get("permission_revision", "")
    for version in versions:
        file = state.database.get_file(version["file_id"]) if version.get("file_id") else None
        image_preview = file and Path(file["path"]).suffix.lower() in BROWSER_IMAGE_PREVIEW_EXTENSIONS
        media_path = ""
        download_path = ""
        media_type = "video/mp4" if version["kind"] == "video" else (
            "audio/mp4" if version["kind"] == "audio" else str(version.get("mime_type") or "")
        )
        public_name = version["file_name"] if "metadata" in visible else f"素材-V{version['version_number']}{Path(version['file_name']).suffix}"
        watermark_status = ""
        cloud_recipe = ""
        preview_pages = 0
        if protected:
            copy, recipe = watermark_request(
                state.database, settings, share, version, Path(file["path"]),
            ) if file else (None, "")
            watermark_status = "unavailable"
            if copy and watermark_ready(copy):
                cloud_recipe = copy.key
                media_path = download_path = str(copy.destination)
                media_type = copy.mime
                watermark_status = "ready"
                if copy.kind == "pdf_pages":
                    download_path = ""
                    try:
                        with zipfile.ZipFile(copy.destination) as archive:
                            preview_pages = len(archive.infolist())
                    except (OSError, zipfile.BadZipFile):
                        pass
                    if not preview_pages:
                        media_path = ""
                        watermark_status = "error"
                else:
                    public_name = f"{Path(public_name).stem}-watermarked{copy.destination.suffix}"
            elif recipe:
                task = state.database.fetchone(
                    """SELECT status FROM tasks WHERE type = 'share_watermark'
                       AND json_extract(payload_json, '$.share_id') = ? AND json_extract(payload_json, '$.version_id') = ?
                       AND json_extract(payload_json, '$.key') = ? ORDER BY id DESC LIMIT 1""",
                    (share["id"], version["id"], recipe),
                )
                watermark_status = "error" if task and task["status"] in {"error", "cancelled", "failed"} else "pending"
                if not task or task["status"] == "completed":
                    copies.append((version["id"], recipe))
        else:
            media_path = str(version.get("proxy_path") or "")
            if not media_path or not Path(media_path).is_file():
                media_path = str(file["path"]) if file and Path(file["path"]).is_file() else ""
                media_type = str(file.get("mime_type") or version.get("mime_type") or "") if file else media_type
            if file and Path(file["path"]).is_file():
                download_path = str(file["path"])
                if image_preview:
                    try:
                        media_path = str(_cached_thumbnail(file, 1600, kind="image"))
                        media_type = "image/jpeg"
                    except (OSError, RuntimeError, ValueError, SyntaxError, EOFError, subprocess.SubprocessError):
                        media_path = ""
                elif Path(file["path"]).suffix.lower() in LAYOUT_EXTENSIONS:
                    pdf = office_pdf_path(settings, Path(file["path"]))
                    media_path = str(pdf) if pdf.is_file() else ""
                    media_type = "application/pdf"
        text_preview = bool(not protected and file and media_path == file["path"] and
                            is_text_source(Path(media_path).suffix.lower(), version["kind"]))
        if text_preview:
            media_type = "text/plain"
        media_url = (
            _workspace_ticket(media_path, media_type, public_name, share_token=share_token,
                              share_asset_id=asset_id, share_version_id=version["id"], text_preview=text_preview,
                              preview_pages=preview_pages, watermark_revision=watermark_revision,
                              permission_revision=permission_revision)
            if media_path else ""
        )
        qualities = {}
        cloud_quality = ""
        if media_path and version["kind"] == "video" and (protected or media_path == version.get("proxy_path")):
            for quality in LOW_BITRATE_PROFILES:
                rendition = low_bitrate_path(Path(media_path), quality)
                if rendition.is_file():
                    cloud_object = ""
                    if quality == share["options"].get("cloud_quality"):
                        cloud_object = state.tasks.share_cloud_cache.object_for(
                            share["id"], version["id"], quality, rendition, cloud_recipe,
                        )
                        if cloud_object:
                            cloud_quality = quality
                    qualities[quality] = _workspace_ticket(
                        str(rendition), "video/mp4", public_name, share_token=share_token,
                        share_asset_id=asset_id, share_version_id=version["id"], cloud_object=cloud_object,
                        watermark_revision=watermark_revision, permission_revision=permission_revision,
                    )
        download_url = (
            _workspace_ticket(
                download_path, media_type if protected else str(file.get("mime_type") or ""),
                public_name, True, share_token=share_token, share_asset_id=asset_id, share_version_id=version["id"],
                watermark_revision=watermark_revision, permission_revision=permission_revision,
            )
            if download_path and share["can_download"] else ""
        )
        media = {key: version[key] for key in ("id", "version_number", "kind")}
        if image_preview:
            media["kind"] = "image"
        media |= {"file_name": public_name, "mime_type": media_type,
                  "media_url": media_url, "download_url": download_url, "watermark_status": watermark_status}
        if preview_pages:
            media.update(preview_format="pdf_pages", page_count=preview_pages)
        if text_preview:
            media["preview_format"] = "text"
        if qualities:
            media["qualities"] = qualities
        if cloud_quality:
            media["cloud_quality"] = cloud_quality
        if "metadata" in visible:
            media |= {key: version.get(key) for key in ("size", "duration", "width", "height")}
            if version["kind"] == "video" and 0 < (version.get("frame_rate") or 0) < float("inf"):
                media["frame_rate"] = version["frame_rate"]
            if "visible_fields" not in share["options"]:
                media |= {key: version.get(key) for key in ("label", "notes", "proxy_status", "created_at")}
        if "description" in visible:
            media["caption"] = version.get("caption")
        public_versions.append(media)
    allowed_versions = {version["id"] for version in versions}
    comments = [
        {
            key: comment.get(key)
            for key in (
                "id", "parent_id", "version_id", "guest_name", "display_name", "body", "comment_type",
                "time_start", "time_end", "x", "y", "drawing", "resolved", "created_at",
            )
        } | {
            "attachments": [
                payload
                for attachment in comment.get("attachments", [])
                if (payload := _comment_attachment_payload(
                    attachment, share_token, asset_id, comment["version_id"], watermark_revision, permission_revision,
                ))
            ]
        }
        for comment in asset["comments"]
        if comment.get("visibility") == "external" and (not comment["version_id"] or comment["version_id"] in allowed_versions)
    ]
    public = {key: asset.get(key) for key in ("id", "title", "description", "status", "rating") if key in visible or key in {"id", "title"}}
    if "metadata" in visible and "visible_fields" not in share["options"]:
        public |= {key: asset.get(key) for key in ("created_at", "updated_at")}
    if "tags" in visible:
        public["tags"] = [row["name"] for row in state.database.fetchall(
            "SELECT name FROM project_asset_tags WHERE asset_id = ? ORDER BY tag_key", (asset_id,),
        )]
    if "status" in visible:
        status = state.database.fetchone(
            "SELECT name FROM project_statuses WHERE project_id = ? AND key = ?", (share["project_id"], asset["status"]),
        )
        public["status_label"] = status["name"] if status else asset["status"]
    if len(allowed_versions) > 1 and asset["cover_version_id"] in allowed_versions:
        public["current_version_id"] = asset["cover_version_id"]
    return public | {"versions": public_versions, "comments": comments}


def _safe_library_path(value: str) -> Path:
    path = mount_path(Path(value))
    if (not path.is_absolute() or ".." in path.parts
            or not any(path.is_relative_to(mount_path(root)) for root in settings.scan_roots)):
        raise HTTPException(400, "请选择已授权的 NAS 文件夹")
    try:
        if path.resolve(strict=True) != path or not path.is_dir():
            raise HTTPException(400, "请直接选择已授权的 NAS 文件夹")
        if not os.access(path, os.R_OK | os.X_OK):
            raise HTTPException(403, "无法读取这个文件夹，请检查 NAS 目录权限")
    except PermissionError as exc:
        raise HTTPException(403, "无法读取这个文件夹，请检查 NAS 目录权限") from exc
    except (OSError, ValueError, RuntimeError) as exc:
        raise HTTPException(400, "目录不存在或不是可用文件夹") from exc
    return path


def _validate_index_options(library_id: int | None, kind: str, order: str, principal: dict[str, Any]) -> None:
    if library_id is not None:
        _visible_library(library_id, principal)
    if kind not in INDEX_KINDS:
        raise HTTPException(status_code=400, detail="不支持的文件类型")
    if order not in INDEX_ORDERS:
        raise HTTPException(status_code=400, detail="不支持的索引顺序")


def _public_file(row: dict[str, Any]) -> dict[str, Any]:
    result = {
        key: row.get(key)
        for key in (
            "id", "library_id", "relative_path", "name", "extension", "kind", "mime_type", "size", "mtime_ns",
            "width", "height", "duration", "captured_at", "latitude", "longitude", "ai_caption", "manual_caption",
            "status", "error", "metadata_status", "vision_status", "transcription_status", "embedding_status",
            "vision_error", "transcription_error", "embedding_error", "indexed_at",
            "retry_count", "last_attempt_at", "next_retry_at", "terminal_error",
        )
    }
    try:
        result["metadata"] = json.loads(row.get("metadata_json") or "{}")
    except (TypeError, json.JSONDecodeError):
        result["metadata"] = {}
    return result


def _login_failure_key(request: Request, username: str) -> str:
    client = request.client.host if request.client else "unknown"
    return f"{client}\0{username.strip().casefold()}"


def _prune_rate_limits(
    buckets: dict[str, list[float]],
    now: float,
    window: int,
) -> None:
    for key, values in list(buckets.items()):
        active = [value for value in values if now - value < window]
        if active:
            buckets[key] = active
        else:
            buckets.pop(key, None)
    if len(buckets) > RATE_LIMIT_BUCKETS:
        oldest = sorted(buckets, key=lambda key: buckets[key][-1])
        for key in oldest[:len(buckets) - RATE_LIMIT_BUCKETS]:
            buckets.pop(key, None)


def _login_retry_after(key: str) -> int:
    now = time.monotonic()
    with LOGIN_FAILURES_LOCK:
        _prune_rate_limits(LOGIN_FAILURES, now, 900)
        client_key = f"client:{key.split(chr(0), 1)[0]}"
        # 纯账号名全局桶：跨 IP 计数，堵住多 IP 密码喷洒
        account_key = f"account:{key.split(chr(0), 1)[1]}"
        failures = LOGIN_FAILURES.get(key, [])
        client_failures = LOGIN_FAILURES.get(client_key, [])
        account_failures = LOGIN_FAILURES.get(account_key, [])
        if len(failures) < 5 and len(client_failures) < 20 and len(account_failures) < 30:
            return 0
        thresholds = []
        if len(failures) >= 5:
            thresholds.append(failures[-5])
        if len(client_failures) >= 20:
            thresholds.append(client_failures[-20])
        if len(account_failures) >= 30:
            thresholds.append(account_failures[-30])
        # Retry-After 取各超限桶中的最大等待时长（即最早脱离窗口的那次失败）
        return max(1, round(900 - (now - min(thresholds))))


def _register_login_failure(key: str) -> None:
    now = time.monotonic()
    with LOGIN_FAILURES_LOCK:
        _prune_rate_limits(LOGIN_FAILURES, now, 900)
        client_key = f"client:{key.split(chr(0), 1)[0]}"
        account_key = f"account:{key.split(chr(0), 1)[1]}"
        LOGIN_FAILURES[key] = [*LOGIN_FAILURES.get(key, []), now][-20:]
        LOGIN_FAILURES[client_key] = [*LOGIN_FAILURES.get(client_key, []), now][-40:]
        LOGIN_FAILURES[account_key] = [*LOGIN_FAILURES.get(account_key, []), now][-60:]


def _public_rate_key(request: Request, token: str) -> str:
    client = request.client.host if request.client else "unknown"
    return f"{client}:{token_digest(token)[:20]}"


def _rate_retry_after(
    buckets: dict[str, list[float]],
    lock: threading.Lock,
    key: str,
    maximum: int,
    window: int,
) -> int:
    now = time.monotonic()
    with lock:
        _prune_rate_limits(buckets, now, window)
        attempts = buckets.get(key, [])
        if len(attempts) < maximum:
            return 0
        return max(1, round(window - (now - attempts[-maximum])))


def _record_rate_attempt(
    buckets: dict[str, list[float]],
    lock: threading.Lock,
    key: str,
    maximum: int,
    window: int,
) -> None:
    now = time.monotonic()
    with lock:
        _prune_rate_limits(buckets, now, window)
        buckets[key] = [*buckets.get(key, []), now][-maximum:]


def _clear_rate_attempts(
    buckets: dict[str, list[float]],
    lock: threading.Lock,
    key: str,
) -> None:
    with lock:
        buckets.pop(key, None)


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        **({"edition": "arm-1"} if os.getenv("NAS_AI_ARM_PROFILE") else {}),
        "ok": True,
        "version": app.version,
        "auth_enabled": bool(settings.api_token),
        "bootstrap_required": state.database.bootstrap_required(),
    }


def _controller_status() -> dict[str, Any]:
    if settings.internal_index_controller:
        return state.tasks.internal_controller_status()
    policy = state.tasks.index_policy()
    if policy.get("enabled"):
        start = int(policy.get("start_hour") or 0)
        end = int(policy.get("end_hour") or 0)
        return {
            "state": "scheduled",
            "message": f"内置调度器已启用 · 每日 {start:02d}:00–{end:02d}:00",
            "stale": False,
            "age_seconds": 0,
        }
    report = state.database.get_setting("index_controller_report", {})
    if not isinstance(report, dict) or not report:
        return {"state": "unknown", "message": "尚未收到外部调度器状态", "stale": True, "age_seconds": None}
    reported_at = str(report.get("reported_at") or "")
    try:
        timestamp = datetime.fromisoformat(reported_at.replace("Z", "+00:00"))
        age = max(0, round((datetime.now(timezone.utc) - timestamp.astimezone(timezone.utc)).total_seconds()))
    except (TypeError, ValueError):
        age = None
    return {**report, "stale": age is None or age > 180, "age_seconds": age}


def _index_overview(files: dict[str, Any] | None = None, stages: dict[str, Any] | None = None) -> dict[str, Any]:
    values = files or state.database.dashboard()["files"]
    total = int(values.get("total") or 0)
    semantic_ready = int(values.get("semantic_ready") or 0)
    ready = int(values.get("ready") or 0)
    # stages 可由调用方预算一次传入（如 /api/index/status），避免同一请求内重复聚合
    stages = stages or state.database.index_stage_summary()
    pending = int(values.get("pending") or 0)
    repairable = int(stages.get("repairable") or 0)
    retry_waiting = int(stages.get("retry_waiting") or 0)
    terminal_failures = int(stages.get("terminal_failures") or 0)
    caption_pending = state.database.caption_upgrade_count()
    caption_failures = state.database.caption_upgrade_failure_summary()
    active = state.database.active_index_task()
    if active:
        status = "running" if active["status"] == "running" else "queued"
    elif pending or repairable or caption_pending or caption_failures["retryable"]:
        status = "queued"
    elif retry_waiting:
        status = "backoff"
    elif terminal_failures or caption_failures["terminal"]:
        status = "degraded"
    else:
        status = "complete"
    return {
        "status": status,
        "total": total,
        "ready": ready,
        "semantic_ready": semantic_ready,
        "semantic_percent": round(semantic_ready / total * 100, 2) if total else 0.0,
        "pipeline_percent": round(ready / total * 100, 2) if total else 0.0,
        "pending": pending,
        "repairable": repairable,
        "retry_waiting": retry_waiting,
        "terminal_failures": terminal_failures,
        "caption_pending": caption_pending,
        "caption_failures": caption_failures,
        "active": active,
        "runtime": state.database.index_runtime_summary(),
        "controller": _controller_status(),
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def _production_readiness() -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def add(name: str, level: str, detail: str, critical: bool = False) -> None:
        checks.append({"name": name, "level": level, "detail": detail, "critical": critical})

    database_check = state.database.probe()
    add("database", "ok" if database_check == "ok" else "error", database_check, True)
    vector = state.vectors.health()
    add(
        "vector_store",
        "ok" if vector.get("reachable") else "error",
        "Qdrant 可用" if vector.get("reachable") else str(vector.get("error") or vector.get("status") or "不可达"),
        True,
    )
    local_ai = state.ai.health()
    add(
        "local_ai",
        "ok" if local_ai.get("reachable") else "error",
        "本地模型端点可用" if local_ai.get("reachable") else "一个或多个本地模型端点不可达",
        True,
    )
    now = datetime.now(timezone.utc)
    recent_cutoff = now.timestamp() - max(48, settings.automatic_backup_interval_hours * 2) * 3600
    plan = state.tasks.backup_schedule()
    if plan.mode == 'calendar':
        # A weekly plan can legitimately have no new point in the last 48 hours.
        expected = plan.previous_at_or_before(now - timedelta(hours=1))
        if expected:
            recent_cutoff = min((now - timedelta(hours=48)).timestamp(), expected.timestamp())
    bundled_vector = False
    if settings.multimodal_enabled:
        mm=state.search.multimodal.status()
        mm_health=state.search.multimodal.health()
        add('multimodal_model','ok' if mm_health['reachable'] else 'warning','素材语义模型在线' if mm_health['reachable'] else '素材模型离线，已回退原检索')
        if settings.multimodal_query_url:
            query_health=state.search.multimodal.health(query_only=True)
            add('multimodal_query','ok' if query_health['reachable'] else 'warning','素材查询模型在线' if query_health['reachable'] else '素材查询模型离线，已回退原检索')
        add('multimodal_worker','ok' if mm.get('worker_alive') else 'warning',f"已索引 {mm['indexed_files']}/{mm['total_media']} · {mm.get('worker_status','等待服务')}")
        add('multimodal_errors','warning' if mm.get('errors') else 'ok',f"{mm.get('errors',0)} 个素材失败，{mm.get('terminal_errors',0)} 个需要人工检查")
        bundles=state.tasks.recovery.list()
        fresh=bool(bundles and bundles[0].get('verified') and now.timestamp() - bundles[0]['age_seconds'] >= recent_cutoff)
        bundled_vector = fresh and settings.qdrant_collection in bundles[0].get('captured_collections', [])
        add('recovery_backup','ok' if fresh else 'warning',bundles[0]['name'] if fresh else '缺少新鲜、已校验的双索引恢复包')
    token_ok = len(settings.api_token) >= 32
    add(
        "authentication",
        "ok" if token_ok else "error",
        "访问控制已启用" if token_ok else "API Token 未设置或长度不足 32 位",
        True,
    )
    bootstrap_required = state.database.bootstrap_required()
    add(
        "bootstrap",
        "error" if bootstrap_required else "ok",
        "等待用户完成首次管理员设置" if bootstrap_required else "管理员账号已初始化",
        True,
    )
    disk = shutil.disk_usage(settings.data_dir)
    disk_ok = disk.free >= 2 * 1024**3 and (not disk.total or disk.free / disk.total >= 0.02)
    add("storage", "ok" if disk_ok else "error", f"可用 {disk.free / 1024**3:.1f} GiB", True)
    memory = memory_runtime()
    available = memory["available_bytes"]
    free_swap = max(0, memory["swap_total_bytes"] - memory["swap_used_bytes"])
    memory_ok = not available or available >= settings.min_available_memory_bytes
    swap_ok = (
        not settings.min_free_swap_bytes
        or not memory["swap_total_bytes"]
        or free_swap >= settings.min_free_swap_bytes
    )
    add(
        "memory_headroom",
        "ok" if memory_ok and swap_ok else "warning",
        f"可用内存 {available / 1024**3:.1f} GiB，Swap 剩余 {free_swap / 1024**3:.1f} GiB",
    )
    backup_directory = settings.data_dir / "backups"
    backups = database_points(backup_directory)
    backup_ok = bool(backups and backups[0]["mtime"] >= recent_cutoff)
    add(
        "backup",
        "ok" if backup_ok else "warning",
        backups[0]["name"] if backup_ok else "缺少近期数据库备份",
    )
    vector_snapshots = state.vectors.list_snapshots()
    recent_snapshot = bool(vector_snapshots and
        datetime.fromisoformat(vector_snapshots[0]['created_at']).timestamp() >= (
            recent_cutoff if plan.mode == 'calendar' else now.timestamp() - 48 * 3600))
    vector_detail = "缺少近期向量备份"
    if recent_snapshot:
        vector_detail = vector_snapshots[0]["name"]
    elif bundled_vector:
        vector_detail = "完整恢复包中已保存向量索引"
    add("vector_backup", "ok" if recent_snapshot or bundled_vector else "warning", vector_detail)
    sensitive_paths = [
        settings.data_dir,
        backup_directory,
        settings.vector_backup_dir,
        settings.database_path,
        *(backup_directory / (BackupStore.filename if p["storage"] == "incremental" else p["name"]) for p in backups[:1]),
        *[
            settings.vector_backup_dir / item["name"]
            for item in vector_snapshots[:1]
        ],
    ]
    insecure_paths = [
        path.name or str(path)
        for path in sensitive_paths
        if path.exists() and path.stat().st_mode & 0o077
    ]
    add(
        "sensitive_permissions",
        "error" if insecure_paths else "ok",
        f"权限过宽：{', '.join(insecure_paths)}" if insecure_paths else "数据库与灾备文件仅限所有者访问",
        True,
    )
    if backups:
        marker_ok = backups[0]["verified"]
        add(
            "backup_verification",
            "ok" if marker_ok else "warning",
            "最新备份已通过 quick_check 与外键检查" if marker_ok else "最新备份来自旧版流程，尚无自动校验标记",
        )
    overview = _index_overview()
    if overview["terminal_failures"]:
        add("index_failures", "warning", f"{overview['terminal_failures']} 个文件已停止自动重试")
    else:
        add("index_failures", "ok", "没有终止重试的文件")
    if overview["caption_pending"]:
        add("caption_upgrades", "warning", f"{overview['caption_pending']} 张图片等待新版描述")
    else:
        add("caption_upgrades", "ok", "图片描述均为当前版本")
    caption_failures = overview["caption_failures"]
    if caption_failures["total"]:
        add(
            "caption_upgrade_failures",
            "warning",
            f"{caption_failures['retryable']} 张等待重试，{caption_failures['terminal']} 张需要人工检查；旧描述已保留",
        )
    else:
        add("caption_upgrade_failures", "ok", "没有图片描述迁移失败")
    controller = overview["controller"]
    controller_required = bool(
        overview["pending"] or overview["repairable"] or overview["retry_waiting"]
        or overview["caption_pending"] or overview["caption_failures"]["retryable"]
    )
    if settings.internal_index_controller:
        controller_warning = controller.get("stale") or controller.get("state") == "error"
    else:
        controller_warning = controller_required and controller.get("stale")
    add(
        "index_controller",
        "warning" if controller_warning else "ok",
        str(controller.get("message") or controller.get("state") or "状态未知"),
    )
    active = state.database.active_index_task()
    if active and active.get("heartbeat_at"):
        try:
            heartbeat = datetime.fromisoformat(str(active["heartbeat_at"]).replace("Z", "+00:00"))
            stale_task = (datetime.now(timezone.utc) - heartbeat.astimezone(timezone.utc)).total_seconds() > 900
        except (TypeError, ValueError):
            stale_task = True
        add("task_heartbeat", "error" if stale_task else "ok", "任务心跳超过 15 分钟" if stale_task else "任务心跳正常", True)
    else:
        add("task_heartbeat", "ok", "当前没有运行中的索引任务")
    ready = not any(item["critical"] and item["level"] == "error" for item in checks)
    return {
        "ready": ready,
        "status": "not_ready" if not ready else "degraded" if any(item["level"] == "warning" for item in checks) else "healthy",
        "checks": checks,
        "version": app.version,
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


@app.get("/api/ready")
def readiness() -> JSONResponse:
    report = _production_readiness()
    public_report = {
        "ready": report["ready"],
        "status": report["status"],
        "version": report["version"],
        "checked_at": report["checked_at"],
    }
    return JSONResponse(public_report, status_code=200 if report["ready"] else 503)


@app.get("/api/auth/bootstrap")
def bootstrap_status() -> dict[str, bool]:
    return {"required": state.database.bootstrap_required()}


def _workspace_branding() -> dict[str, Any]:
    return {"name": "NAS AI Space", "color": "#7c8cff", "logo": "", "poster": "",
            "stamp_image": "", "stamp_text": "", "stamp_position": "auto", "stamp_scale": 55,
            "share_origin": "", "internal_watermark": "", "watermark_resolution": "auto"} | state.database.get_setting("workspace_branding", {})


@app.get("/api/branding")
def public_branding() -> dict[str, str]:
    branding = _workspace_branding()
    return {key: branding[key] for key in ("name", "color", "logo", "poster")}


@app.get("/api/branding/workspace")
def workspace_branding(principal: Auth) -> dict[str, Any]:
    return _workspace_branding()


def _brand_images(payload: BrandingImages) -> dict[str, str]:
    try:
        stamp = {} if payload.stamp_image is None else {"stamp_image": normalize_stamp_image(payload.stamp_image)}
        return stamp | {key: normalize_share_logo(value, poster=key == "poster")
                for key, value in (("logo", payload.logo), ("poster", payload.poster)) if value is not None}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/branding/preview")
def preview_brand_images(payload: BrandingImages, principal: Auth) -> dict[str, str]:
    _require_admin(principal)
    return _brand_images(payload)


@app.put("/api/branding/workspace")
def update_workspace_branding(payload: WorkspaceBrandingUpdate, principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    branding = _workspace_branding()
    try:
        origin = normalize_share_origin(payload.share_origin.strip()) if payload.share_origin.strip() else ""
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="请输入品牌名称")
    branding.update(_brand_images(payload))
    for key in ("stamp_text", "stamp_position", "stamp_scale"):
        value = getattr(payload, key)
        if value is not None:
            branding[key] = value.strip() if key == "stamp_text" else value
    branding["stamp_digest"] = stamp_digest(branding["stamp_image"])
    branding.update(name=name, color=payload.color.lower(), share_origin=origin,
                    internal_watermark=" ".join(payload.internal_watermark.split()))
    if payload.watermark_resolution is not None:
        branding["watermark_resolution"] = payload.watermark_resolution
    state.database.set_setting("workspace_branding", branding)
    _audit(principal, "workspace.branding.update", "workspace", "branding",
           {"has_logo": bool(branding["logo"]), "internal_watermark": bool(branding["internal_watermark"])})
    return branding


@app.post("/api/auth/bootstrap", status_code=201)
def bootstrap_owner(payload: BootstrapRequest, request: Request, response: Response) -> dict[str, Any]:
    rate_key = _public_rate_key(request, "bootstrap")
    retry_after = _rate_retry_after(BOOTSTRAP_ATTEMPTS, PUBLIC_RATE_LIMIT_LOCK, rate_key, 5, 600)
    if retry_after:
        raise HTTPException(
            status_code=429,
            detail=f"初始化尝试过于频繁，请在 {retry_after} 秒后重试",
            headers={"Retry-After": str(retry_after)},
        )
    _record_rate_attempt(BOOTSTRAP_ATTEMPTS, PUBLIC_RATE_LIMIT_LOCK, rate_key, 5, 600)
    username = payload.username.strip()
    if not username or any(character.isspace() for character in username):
        raise HTTPException(status_code=400, detail="用户名不能包含空格")
    try:
        user = state.database.complete_initial_setup(
            username,
            payload.display_name.strip(),
            hash_password(payload.password),
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    token = session_token()
    expires_at = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(timespec="seconds")
    state.database.create_session(int(user["id"]), token_digest(token), expires_at)
    _set_session_cookies(response, request, token)
    state.database.audit("auth.bootstrap", username, int(user["id"]), "user", str(user["id"]))
    result = {**user, "expires_at": expires_at, "user": user, "cookie_session": request.headers.get("x-session-cookie") == "1"}
    if not result["cookie_session"]:
        result["token"] = token
    return result


@app.post("/api/auth/login")
def login(payload: LoginRequest, request: Request, response: Response) -> dict[str, Any]:
    key = _login_failure_key(request, payload.username.strip())
    retry_after = _login_retry_after(key)
    if retry_after:
        raise HTTPException(
            status_code=429,
            detail=f"登录失败次数过多，请在 {retry_after} 秒后重试",
            headers={"Retry-After": str(retry_after)},
        )
    credentials = state.database.user_credentials(payload.username.strip())
    if (
        not credentials
        or not credentials["enabled"]
        or credentials["password_setup_required"]
        or not verify_password(payload.password, credentials["password_hash"])
    ):
        _register_login_failure(key)
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    with LOGIN_FAILURES_LOCK:
        LOGIN_FAILURES.pop(key, None)
    token = session_token()
    expires_at = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(timespec="seconds")
    state.database.create_session(int(credentials["id"]), token_digest(token), expires_at)
    _set_session_cookies(response, request, token)
    state.database.audit("auth.login", credentials["username"], int(credentials["id"]), "user", str(credentials["id"]))
    user = state.database.get_user(int(credentials["id"])) or {}
    result = {"expires_at": expires_at, "user": user, "cookie_session": request.headers.get("x-session-cookie") == "1"}
    if not result["cookie_session"]:
        result["token"] = token
    return result


@app.get("/api/auth/me")
def auth_me(principal: Auth) -> dict[str, Any]:
    return {
        "id": principal["user_id"],
        "username": principal["username"],
        "display_name": principal["display_name"],
        "role": principal["role"],
        "library_ids": principal["library_ids"],
        "auth_type": principal["auth_type"],
    }


@app.post("/api/auth/logout")
def logout(
    principal: Auth,
    request: Request,
    response: Response,
    authorization: Annotated[Optional[str], Header()] = None,
) -> dict[str, bool]:
    candidate = ""
    if authorization and authorization.lower().startswith("bearer "):
        candidate = authorization[7:].strip()
    if not candidate:
        candidate = request.cookies.get(SESSION_COOKIE, "")
    if principal["auth_type"] == "session" and candidate:
        state.database.delete_session(token_digest(candidate))
    response.delete_cookie(SESSION_COOKIE, path="/", samesite="strict")
    response.delete_cookie(CSRF_COOKIE, path="/", samesite="strict")
    return {"ok": True}


@app.get("/api/users")
def list_users(principal: Auth) -> list[dict[str, Any]]:
    _require_admin(principal)
    return state.database.list_users()


@app.get("/api/users/{user_id}/projects")
def user_projects(
    user_id: int, principal: Auth, q: str = Query(default="", max_length=200),
    limit: int = Query(default=50, ge=1, le=100), offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    _require_admin(principal)
    user = state.database.get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    result = state.workspaces.user_project_access(
        user_id, admin=user["role"] in {"owner", "admin"}, query=q.strip(), limit=limit, offset=offset,
    )
    result["user"] = {key: user[key] for key in ("id", "username", "display_name", "role", "enabled")}
    # Disabled accounts keep their grants, but cannot use them until re-enabled.
    result["access_enabled"] = bool(user["enabled"])
    return result


@app.post("/api/users", status_code=201)
def create_user(payload: UserCreate, principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    role = payload.role if payload.role in {"admin", "member"} else "member"
    username = payload.username.strip()
    if not username or any(character.isspace() for character in username):
        raise HTTPException(status_code=400, detail="用户名不能包含空格")
    try:
        user = state.database.create_user(
            username,
            payload.display_name.strip(),
            hash_password(payload.password),
            role,
            payload.library_ids,
            enabled=payload.enabled,
        )
    except Exception as exc:
        if "UNIQUE constraint" in str(exc):
            raise HTTPException(status_code=409, detail="用户名已存在") from exc
        raise
    _audit(principal, "user.create", "user", str(user["id"]), {"username": username, "role": role})
    return user


@app.put("/api/users/{user_id}")
def update_user(user_id: int, payload: UserUpdate, principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    existing = state.database.get_user(user_id)
    if not existing:
        raise HTTPException(status_code=404, detail="用户不存在")
    if existing["role"] == "owner":
        if principal.get("user_id") not in {None, user_id}:
            raise HTTPException(status_code=403, detail="只有系统所有者可以修改自己的账号")
        if not payload.enabled:
            raise HTTPException(status_code=409, detail="不能停用系统所有者")
        role = "owner"
    else:
        role = payload.role if payload.role in {"admin", "member"} else "member"
    if principal.get("user_id") == user_id and (not payload.enabled or role != principal["role"]):
        raise HTTPException(status_code=409, detail="不能停用自己或修改自己的管理员角色")
    if payload.password and len(payload.password) < 8:
        raise HTTPException(status_code=400, detail="密码至少 8 位")
    state.database.set_user(
        user_id,
        payload.display_name.strip(),
        role,
        payload.enabled,
        payload.library_ids,
        hash_password(payload.password) if payload.password else "",
    )
    _audit(principal, "user.update", "user", str(user_id), {"role": role, "enabled": payload.enabled})
    return state.database.get_user(user_id) or {}


@app.get("/api/system")
def system(principal: Auth) -> dict[str, Any]:
    schedule = state.tasks.backup_schedule()
    result = {
        "hardware": detect_hardware().as_dict(),
        "metrics": runtime_metrics(),
        "local_ai": state.ai.health(),
        "vector_store": state.vectors.health(),
        "configuration": {
            "scan_root": str(settings.scan_root),
            "scan_roots": [str(root) for root in settings.scan_roots],
            "upload_root": str(settings.upload_root),
            "recycle_root": str(settings.recycle_root),
            "auth_enabled": bool(settings.api_token),
            "embedding_model": settings.embedding_model,
            "vision_model": settings.vision_model,
            "chat_model": settings.chat_model,
            "rerank_model": settings.rerank_model,
            "transcription_model": settings.transcription_model,
            "indexing": {
                "task_workers": len(state.tasks.workers),
                "index_workers": settings.index_workers or detect_hardware().plan.index_workers,
                "caption_upgrade_workers": settings.caption_upgrade_workers,
                "vision_concurrency": settings.vision_concurrency,
                "default_batch_size": settings.index_batch_size,
                "min_available_memory_bytes": settings.min_available_memory_bytes,
                "background_memory_floor_bytes": settings.background_memory_floor_bytes,
                "min_free_swap_bytes": settings.min_free_swap_bytes,
                "retry_max_attempts": settings.index_retry_max_attempts,
                "retry_base_seconds": settings.index_retry_base_seconds,
            },
            "maintenance": {
                "automatic_backup_mode": schedule.mode,
                "automatic_backup_enabled": (settings.automatic_backup_enabled if schedule.mode == "installation"
                                             else schedule.mode == "calendar"),
                "automatic_backup_interval_hours": settings.automatic_backup_interval_hours,
                "automatic_backup_retention": settings.automatic_backup_retention,
                "task_retention_days": settings.task_retention_days,
                "task_retention_count": settings.task_retention_count,
            },
            "people": {
                "available": settings.face_detection_model.is_file() and settings.face_recognition_model.is_file(),
                "backend": "OpenCV DNN",
                "match_threshold": settings.face_match_threshold,
            },
            "watcher": state.watcher.status(),
            "model_endpoints": {
                "embedding": settings.embedding_base_url,
                "vision": settings.vision_base_url,
                "chat": settings.chat_base_url,
                "transcription": settings.transcription_base_url,
            },
        },
    }
    if not _is_admin(principal):
        # 非管理员不暴露 NAS 绝对路径与内部模型端点等拓扑信息（前端算力卡片不依赖这些字段）
        configuration = result["configuration"]
        for key in ("scan_root", "scan_roots", "upload_root", "recycle_root", "model_endpoints"):
            configuration.pop(key, None)
        result["local_ai"].pop("endpoints", None)
    return result


@app.get("/api/system/metrics")
def system_metrics(_: Auth) -> dict[str, Any]:
    return runtime_metrics()


@app.get("/api/system/watcher")
def watcher_status(principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    return state.watcher.status()


class MultimodalPolicyUpdate(BaseModel):
    paused:bool=False
    mode:str='continuous'
    start_hour:int=Field(default=0,ge=0,le=23)
    end_hour:int=Field(default=7,ge=0,le=23)
    batch_size:int=Field(default=20,ge=1,le=200)
    order:str='latest'
    library_id:Optional[int]=None
    kind:str=''

class ClipExportRequest(BaseModel):
    start:float=Field(ge=0)
    end:float=Field(gt=0)

class IndexScopeRevision(BaseModel, extra="forbid"):
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class IndexScopeChange(IndexScopeRevision):
    project_id: int = Field(gt=0, strict=True)
    exclude_ai: bool = Field(strict=True)


class IndexScopeBatch(BaseModel, extra="forbid"):
    changes: list[IndexScopeChange] = Field(min_length=1, max_length=200)


@app.get("/api/index/projects")
def project_index_scope(principal: Auth, q: str = Query("", max_length=120), excluded_only: bool = False,
                        offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100)):
    _require_admin(principal)
    return scope_page(state.database, q.strip(), excluded_only, offset, limit)


@app.patch("/api/index/projects")
def update_project_index_scope(payload: IndexScopeBatch, principal: Auth):
    _require_admin(principal)
    scope_change(state.database, payload.changes)
    _audit(principal, "index.projects.update", "index", "projects",
           {"projects": {str(c.project_id): c.exclude_ai for c in payload.changes}})
    return {"updated": len(payload.changes)}


@app.post("/api/index/projects/{project_id}/reset", status_code=202)
def reset_project_media_index(project_id: int, payload: IndexScopeRevision, principal: Auth):
    _require_admin(principal)
    count = reset_project(state.database, state.search.multimodal, project_id, payload.revision)
    _audit(principal, "index.project.reset", "project", str(project_id), {"files": count})
    return {"files": count}


@app.put('/api/index/multimodal/policy')
def set_multimodal_policy(payload:MultimodalPolicyUpdate,principal:Auth):
    _require_admin(principal)
    if payload.library_id is not None:_visible_library(payload.library_id,principal)
    try:
        policy=state.search.multimodal.set_policy(payload.model_dump())
    except ValueError as exc:raise HTTPException(400,str(exc)) from exc
    _audit(principal,'multimodal.policy','settings','multimodal',policy)
    return policy

@app.post('/api/index/multimodal/retry')
def retry_multimodal(principal:Auth):
    _require_admin(principal)
    count=state.search.multimodal.retry()
    _audit(principal,'multimodal.retry','index','multimodal',{'files':count})
    return {'files':count}

@app.post('/api/index/multimodal/{file_id}/retry')
def retry_multimodal_file(file_id:int,principal:Auth):
    _require_admin(principal)
    file=_visible_file(file_id,principal)
    if state.database.ai_excluded(file_id):
        raise HTTPException(409, "该素材已从 AI 索引和搜索中排除")
    if file['kind'] not in {'image','video','audio'} and not supports_pages(file):
        raise HTTPException(400,'支持图片、视频、音频、PDF（1 GB）、设计源文件（256 MB）及 Office（64 MB）')
    if not state.search.multimodal.enabled:
        raise HTTPException(409,'素材语义模型尚未启用')
    with state.search.multimodal.maintenance_lock():
        count=state.search.multimodal.retry([file_id])
    _audit(principal,'multimodal.retry_file','file',str(file_id),{'files':count})
    return {'files':count,'file_id':file_id}

@app.post('/api/operations/caption-failures/retry',status_code=202)
async def retry_caption_failures(principal:Auth):
    _require_admin(principal)
    ids=[r['file_id'] for r in state.database.fetchall('SELECT file_id FROM caption_upgrade_attempts WHERE terminal=1')]
    for file_id in ids:state.database.clear_caption_upgrade_failure(file_id)
    task_id,existing=await state.tasks.submit_unique('upgrade_captions',{'limit':min(200,max(1,len(ids)))},priority=7,user_id=principal['user_id'])
    _audit(principal,'vision.retry_failed','task',str(task_id),{'files':len(ids)})
    return {'files':len(ids),'task_id':task_id,'existing':existing}

@app.get('/api/operations/recovery')
def list_recovery(principal:Auth):
    _require_admin(principal)
    return {'items': state.tasks.recovery.list(), 'notifications': state.tasks.external_notifications.status(),
            'multimodal_enabled': settings.multimodal_enabled}

@app.post('/api/operations/recovery/{name}/verify')
async def verify_recovery(name:str,principal:Auth):
    _require_admin(principal)
    try:return await __import__('asyncio').to_thread(state.tasks.recovery.verify,name)
    except FileNotFoundError as exc:raise HTTPException(404,str(exc)) from exc
    except (ValueError,tarfile.TarError) as exc:raise HTTPException(409,str(exc)) from exc

def _recovery_download_path(name: str, principal: Auth):
    _require_admin(principal)
    try:
        with state.tasks.recovery.open_bundle(name) as path:
            yield path
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except (ValueError, tarfile.TarError) as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get('/api/operations/recovery/{name}/download')
def download_recovery(name: str, path: Path = Depends(_recovery_download_path, scope='request')):
    return FileResponse(path, media_type='application/x-tar', filename=name)


def _database_download_path(name: str, principal: Auth):
    _require_admin(principal)
    if not re.fullmatch(r'nas-ai-space-[A-Za-z0-9-]+\.db', name):
        raise HTTPException(404, '备份名称无效')
    root = settings.data_dir / 'backups'
    ordinary = root / name
    if ordinary.is_file() and not ordinary.is_symlink():
        yield ordinary
        return
    try:
        with tempfile.TemporaryDirectory(dir=root, prefix='.export-') as tmp:
            path = Path(tmp) / name
            BackupStore(root).export(name, path)
            yield path
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get('/api/operations/backups/{name}/download')
def download_database_backup(name: str, path: Path = Depends(_database_download_path, scope='request')):
    return FileResponse(path, media_type='application/octet-stream', filename=name)


@app.post('/api/files/{file_id}/clips',status_code=202)
async def create_clip(file_id:int,payload:ClipExportRequest,principal:Auth):
    file=_visible_file(file_id,principal)
    if file['kind']!='video' or payload.end<=payload.start or payload.end-payload.start>300 or payload.end>float(file.get('duration') or 0)+.01:
        raise HTTPException(400,'请选择有效视频区间，最长5分钟')
    export_id=state.database.execute("INSERT INTO clip_exports(file_id,user_id,start_time,end_time,created_at) VALUES (?,?,?,?,?)",
               (file_id,principal.get('user_id'),payload.start,payload.end,datetime.now(timezone.utc).isoformat(timespec='seconds')))
    task_id=await state.tasks.submit('export_clip',{'export_id':export_id},priority=4,user_id=principal.get('user_id'))
    state.database.execute('UPDATE clip_exports SET task_id=? WHERE id=?',(task_id,export_id))
    _audit(principal,'clip.export','clip',str(export_id),{'file_id':file_id,'start':payload.start,'end':payload.end})
    return {'id':export_id,'task_id':task_id}

@app.get('/api/clips/{export_id}')
def get_clip(export_id:int,principal:Auth):
    row=state.database.fetchone('SELECT * FROM clip_exports WHERE id=?',(export_id,))
    if not row:raise HTTPException(404,'片段不存在')
    _visible_file(int(row['file_id']),principal)
    if not _is_admin(principal) and row['user_id']!=principal.get('user_id'):raise HTTPException(403,'无权访问片段')
    return {k:row[k] for k in ['id','file_id','task_id','start_time','end_time','status','error']}

@app.get('/api/clips/{export_id}/download')
def download_clip(export_id:int,principal:Auth):
    row=get_clip(export_id,principal)
    if row['status']!='ready':raise HTTPException(409,'片段尚未完成')
    path=settings.data_dir/'clip-exports'/f'clip-{export_id}.mp4'
    if not path.is_file():raise HTTPException(404,'片段已离线')
    return FileResponse(path,media_type='video/mp4',filename=f'视频片段-{export_id}.mp4')

def _search_project(project_id, principal):
    if project_id is None:
        return
    if type(project_id) is not int or project_id < 1:
        raise HTTPException(400, "无效的项目筛选")
    _project_context(project_id, principal)
    if state.workspaces.nas_settings(project_id)["exclude_ai"]:
        raise HTTPException(409, "该项目已排除 AI 索引，请改用项目内的文件名筛选")


def _visual_candidates(scope, libraries):
    if not scope:
        return None
    where, params = scope
    if libraries is not None:
        if not libraries:
            return []
        where += f" AND f.library_id IN ({','.join('?' for _ in libraries)})"
        params = [*params, *libraries]
    return [row["id"] for row in state.database.fetchall(
        f"""SELECT f.id FROM files f JOIN libraries l ON l.id=f.library_id
            WHERE l.enabled=1 AND f.status <> 'missing' AND ({where})
            AND f.id NOT IN (SELECT file_id FROM excluded_project_files)""", params)]


def _personalize_files(items, principal):
    """Load favorites and private tags in two queries per page, not per result."""
    if not items or principal.get("user_id") is None:
        return
    user = int(principal["user_id"])
    ids = [int(item["id"]) for item in items]
    slots = ",".join("?" for _ in ids)
    favorites = {row["file_id"] for row in state.database.fetchall(
        f"SELECT file_id FROM favorites WHERE user_id=? AND file_id IN ({slots})", [user, *ids])}
    tags = {}
    for row in state.database.fetchall(
        f"""SELECT ft.file_id, t.name FROM file_tags ft JOIN tags t ON t.id=ft.tag_id
            WHERE t.user_id=? AND ft.file_id IN ({slots}) ORDER BY t.name COLLATE NOCASE""", [user, *ids]):
        tags.setdefault(row["file_id"], []).append(row["name"])
    for item in items:
        file_id = int(item["id"])
        item["favorite"] = file_id in favorites
        item["tags"] = tags.get(file_id, [])


def _minimum_match(value):
    if type(value) not in (float, int) or not 0 <= value <= 1:
        raise HTTPException(400, "最低相似度应在 0 与 1 之间")
    return float(value)


def _visual_page(principal, scope, libraries, project_id, kind, limit, offset, *,
                 reference=None, scene=None, exclude_id=None, similar=False, min_score=0,
                 source_file=None, source_page=None):
    """Apply the same scope to description, reference image and similar searches."""
    size = offset + limit + 1
    ids = _visual_candidates(scope, libraries)
    vector_kind = "" if kind == "visual" else kind
    if similar:
        result = state.search.similar(exclude_id, vector_kind, size, libraries, file_ids=ids)
    else:
        model = state.search.multimodal
        vector = None
        if source_file is not None:
            try:
                path = model.source_path(source_file)
            except (OSError, ValueError, RuntimeError) as exc:
                raise HTTPException(409, "参考素材已变化或不可读，请检查来源并重新扫描") from exc
            vector = model.indexed_reference(source_file, source_page)
            if vector is None:
                reference = page_thumbnail(settings, source_file, source_page) if source_page else path
        if vector is not None:
            hits = model.visual_hits(vector, max(80, size * 3), vector_kind, libraries, ids)
        elif scene is not None:
            hits = model.scene_search(scene, max(80, size * 3), vector_kind, libraries, ids)
        else:
            hits = model.image_search(MultimodalService.image_input(reference),
                                      max(80, size * 3), vector_kind, libraries, ids)
    # Access or current versions can change while the model runs.
    if project_id is not None:
        _search_project(project_id, principal)
        ids = _visual_candidates(scope, libraries)
    if exclude_id is not None:
        current = _visible_file(exclude_id, principal)
        if current["status"] == "missing" or not _visible_library(current["library_id"], principal)["enabled"]:
            raise HTTPException(409, "参考素材已失效，请刷新后重试")
        if source_file is not None and any(current.get(k) != source_file.get(k)
                                           for k in ("path", "library_id", "mtime_ns", "size", "kind")):
            raise HTTPException(409, "素材已更改，请刷新后重试")
        if state.database.ai_excluded(exclude_id):
            raise HTTPException(409, "该素材已从 AI 索引和搜索中排除")
    permitted = set(ids) if ids is not None else None
    if similar:
        if permitted is not None:
            result["results"] = [r for r in result["results"] if r["id"] in permitted]
    else:
        if permitted is not None:
            hits = [h for h in hits if (h.get("payload") or {}).get("file_id") in permitted]
        if min_score:
            hits = [hit for hit in hits if float(hit["score"]) >= min_score]
        result = state.search.visual_results(
            hits, kind, size, libraries, exclude_id=exclude_id,
            reference=reference if exclude_id is None and kind in ("image", "visual") else None)
        if scene is not None:
            result["query"] = scene
            for item in result["results"]:
                item["sources"] = ["AI 搜画面"]
    rows = result["results"]
    if similar and min_score:
        rows = [item for item in rows if item["score"] >= min_score]
    more = len(rows) > offset + limit and offset + limit <= 1000
    result.update(results=rows[offset:offset + limit], offset=offset, has_more=more,
                  total=min(len(rows), offset + limit), mode="similar" if similar else
                  "scene" if scene is not None else "image")
    if not rows:
        result["empty_reason"] = ("scope" if ids == [] or libraries == [] else
                                  "unindexed" if similar and not result["semantic"] else "no_match")
    _personalize_files(result["results"], principal)
    return result


@app.post('/api/search/image')
async def search_image(
    request: Request, principal: Auth, kind: str = 'image', limit: int = Query(default=20, ge=1, le=60),
    library_id: Optional[int] = None, left: float = 0, top: float = 0, right: float = 1, bottom: float = 1,
    offset: Annotated[int, Query(ge=0, le=1000)] = 0,
    min_score: Annotated[float, Query(ge=0, le=1)] = 0,
    project_id: int | None = None, date_from: str = "", date_to: str = "", person_id: int | None = None, place_id: int | None = None,
    event_id: int | None = None, favorite: bool = False, tag: str = "",
    media: Annotated[SearchMediaCriteria, Depends()] = None,
):
    if kind not in {'','image','video','audio','visual','document'}:raise HTTPException(400,'检索类型无效')
    if not 0<=left<right<=1 or not 0<=top<bottom<=1:raise HTTPException(400,'框选范围无效')
    libraries=_library_ids(principal)
    if library_id is not None:
        _visible_library(library_id,principal);libraries=[library_id]
    if not state.search.multimodal.enabled:raise HTTPException(409,'素材语义模型尚未启用')
    scope = _search_filter_sql(
        principal, None, date_from, date_to, person_id, place_id, event_id, favorite, tag,
        library_scope_downstream=True, project_id=project_id, media=media,
    )

    def retrieve(target):
        return _visual_page(principal, scope, libraries, project_id, kind, limit, offset, reference=target, min_score=min_score)

    size=0
    with tempfile.TemporaryDirectory(dir=settings.cache_dir,prefix='visual-query-') as tmp:
        source=Path(tmp)/'reference';target=Path(tmp)/'crop.jpg'
        with source.open('wb') as dest:
            async for chunk in request.stream():
                size+=len(chunk)
                if size>20*1024*1024:raise HTTPException(413,'参考图片最大20MB')
                dest.write(chunk)
        def prepare():
            from PIL import Image,ImageOps
            try:
                with Image.open(source) as opened:
                    if opened.width*opened.height>40_000_000:raise ValueError('参考图片像素过大')
                    image=ImageOps.exif_transpose(opened).convert('RGB')
                    cropped=image.crop((round(left*image.width),round(top*image.height),round(right*image.width),round(bottom*image.height)))
                    if min(cropped.size)<1:raise ValueError('框选范围过小')
                    cropped.thumbnail((960,960));cropped.save(target,'JPEG',quality=88)
            except (OSError,ValueError) as exc:raise ValueError('请上传有效的JPEG、PNG或WebP图片') from exc
        try:
            await asyncio.to_thread(prepare)
            return await asyncio.to_thread(retrieve, target)
        except ValueError as exc:raise HTTPException(400,str(exc)) from exc
        except httpx.HTTPError as exc:raise HTTPException(503,'素材语义服务暂不可用，请稍后重试') from exc

@app.get('/api/files/{file_id}/visual-similar')
def visual_similar(
    file_id: int, principal: Auth, limit: int = Query(default=20, ge=1, le=60),
    page: Annotated[int | None, Query(ge=1, le=PAGE_LIMIT)] = None,
    offset: Annotated[int, Query(ge=0, le=1000)] = 0,
    min_score: Annotated[float, Query(ge=0, le=1)] = 0,
    project_id: int | None = None, library_id: int | None = None, kind: str = "",
    date_from: str = "", date_to: str = "", person_id: int | None = None, place_id: int | None = None,
    event_id: int | None = None, favorite: bool = False, tag: str = "",
    media: Annotated[SearchMediaCriteria, Depends()] = None,
):
    file = _visible_file(file_id, principal)
    if file["status"] == "missing" or not _visible_library(file["library_id"], principal)["enabled"]:
        raise HTTPException(409, "参考素材已失效，请刷新后重试")
    if kind not in {"", "visual", "image", "video", "document", "audio"}:
        raise HTTPException(400, "检索类型无效")
    if state.database.ai_excluded(file_id):
        raise HTTPException(409, "该素材已从 AI 索引和搜索中排除")
    if page is not None and not supports_pages(file):
        raise HTTPException(400, "当前文件不支持按页检索")
    scope = _search_filter_sql(principal, library_id, date_from, date_to, person_id, place_id,
                               event_id, favorite, tag, library_scope_downstream=True, project_id=project_id, media=media)
    args = (principal, scope, _library_ids(principal), project_id, kind, limit, offset)
    if page and (not state.search.multimodal.enabled or kind == "audio"):
        raise HTTPException(409, "按页检索需要启用素材语义模型并选择画面类型")
    if state.search.multimodal.enabled and (file["kind"] == "image" or page) and kind != "audio":
        try:
            return _visual_page(*args, source_file=file, source_page=page, exclude_id=file_id, min_score=min_score)
        except (httpx.HTTPError, ValueError, OSError, RuntimeError) as exc:
            if page:
                if isinstance(exc, httpx.HTTPError):
                    raise HTTPException(503, "暂时无法连接素材检索服务，请稍后重试。") from exc
                raise HTTPException(409, "无法读取该页画面，请重新打开预览") from exc
    try:
        return _visual_page(*args, exclude_id=file_id, similar=True, min_score=min_score)
    except httpx.HTTPError as exc:
        raise HTTPException(503, "暂时无法连接素材检索服务，请稍后重试。") from exc


@app.get("/api/system/multimodal")
def multimodal_status(principal: Auth) -> dict[str, Any]:
    return state.search.multimodal.status(_library_ids(principal))


@app.get("/api/dashboard")
def dashboard(principal: Auth) -> dict[str, Any]:
    result = state.database.dashboard(_library_ids(principal), None if _is_admin(principal) else principal["user_id"])
    if _is_admin(principal):
        result["indexing"] = _index_overview(result["files"])
    else:
        total = int(result["files"].get("total") or 0)
        semantic_ready = int(result["files"].get("semantic_ready") or 0)
        result["indexing"] = {
            "total": total,
            "semantic_ready": semantic_ready,
            "semantic_percent": round(semantic_ready / total * 100, 2) if total else 0.0,
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
    return result


@app.get("/api/productivity/dashboard")
def productivity_dashboard(principal: Auth) -> dict[str, Any]:
    user_id = _personal_user_id(principal)
    spaces = state.productivity.list_spaces(user_id, _is_admin(principal))
    artifacts = state.productivity.list_artifacts(user_id, _is_admin(principal))
    agent_runs = state.productivity.list_agent_runs(user_id, _is_admin(principal))
    workflows = state.productivity.list_workflows(user_id, _is_admin(principal))
    return {
        "counts": {
            "spaces": len(spaces),
            "artifacts": len(artifacts),
            "agent_runs": len(agent_runs),
            "active_automations": sum(int(item["enabled"]) for item in workflows),
        },
        "spaces": spaces[:6],
        "artifacts": artifacts[:8],
        "agent_runs": agent_runs[:8],
        "workflows": workflows[:6],
    }


@app.get("/api/knowledge-spaces")
def list_knowledge_spaces(principal: Auth) -> list[dict[str, Any]]:
    return state.productivity.list_spaces(_personal_user_id(principal), _is_admin(principal))


@app.post("/api/knowledge-spaces", status_code=201)
def create_knowledge_space(payload: KnowledgeSpaceCreate, principal: Auth) -> dict[str, Any]:
    if not payload.name.strip():
        raise HTTPException(status_code=400, detail="知识空间名称不能为空")
    user_id = _personal_user_id(principal)
    _validate_productivity_scope(principal, payload.project_id, None, edit=True)
    space = state.productivity.create_space(
        payload.name, payload.description, user_id, payload.project_id
    )
    _audit(principal, "knowledge_space.create", "knowledge_space", str(space["id"]), {"name": space["name"]})
    return space


@app.get("/api/knowledge-spaces/{space_id}")
def get_knowledge_space(space_id: int, principal: Auth) -> dict[str, Any]:
    space = _space_context(space_id, principal)
    space["files"] = state.productivity.space_files(
        space_id, _personal_user_id(principal), _is_admin(principal)
    )
    return space


@app.put("/api/knowledge-spaces/{space_id}")
def update_knowledge_space(
    space_id: int, payload: KnowledgeSpaceUpdate, principal: Auth
) -> dict[str, Any]:
    if not payload.name.strip():
        raise HTTPException(status_code=400, detail="知识空间名称不能为空")
    _validate_productivity_scope(principal, None, space_id, edit=True)
    state.productivity.update_space(space_id, payload.name, payload.description)
    _audit(principal, "knowledge_space.update", "knowledge_space", str(space_id))
    return get_knowledge_space(space_id, principal)


@app.delete("/api/knowledge-spaces/{space_id}")
def delete_knowledge_space(space_id: int, principal: Auth) -> dict[str, bool]:
    space = _space_context(space_id, principal)
    if int(space["owner_id"]) != _personal_user_id(principal) and not _is_admin(principal):
        raise HTTPException(status_code=403, detail="只有知识空间所有者可以删除")
    state.database.execute("DELETE FROM knowledge_spaces WHERE id = ?", (space_id,))
    _audit(principal, "knowledge_space.delete", "knowledge_space", str(space_id))
    return {"ok": True}


@app.post("/api/knowledge-spaces/{space_id}/files")
def add_knowledge_space_files(
    space_id: int, payload: KnowledgeSpaceFiles, principal: Auth
) -> dict[str, Any]:
    _validate_productivity_scope(principal, None, space_id, edit=True)
    file_ids = _validate_file_ids(payload.file_ids, principal)
    added = state.productivity.add_space_files(space_id, file_ids, _personal_user_id(principal))
    _audit(
        principal, "knowledge_space.files.add", "knowledge_space", str(space_id),
        {"file_ids": file_ids, "added": added},
    )
    return {
        "added": added,
        "files": state.productivity.space_files(
            space_id, _personal_user_id(principal), _is_admin(principal)
        ),
    }


@app.delete("/api/knowledge-spaces/{space_id}/files/{file_id}")
def remove_knowledge_space_file(space_id: int, file_id: int, principal: Auth) -> dict[str, bool]:
    _validate_productivity_scope(principal, None, space_id, edit=True)
    state.productivity.remove_space_file(space_id, file_id)
    _audit(principal, "knowledge_space.files.remove", "knowledge_space", str(space_id), {"file_id": file_id})
    return {"ok": True}


@app.get("/api/artifacts")
def list_artifacts(principal: Auth) -> list[dict[str, Any]]:
    return state.productivity.list_artifacts(_personal_user_id(principal), _is_admin(principal))


@app.post("/api/artifacts", status_code=202)
async def create_artifact(payload: ArtifactCreate, principal: Auth) -> dict[str, Any]:
    if payload.artifact_type not in ARTIFACT_TYPES:
        raise HTTPException(status_code=400, detail="不支持的成果类型")
    if not payload.title.strip() or not payload.prompt.strip():
        raise HTTPException(status_code=400, detail="成果标题和生成要求不能为空")
    user_id = _personal_user_id(principal)
    _validate_productivity_scope(principal, payload.project_id, payload.space_id, edit=True)
    file_ids = _validate_file_ids(payload.file_ids, principal)
    _validate_scope_file_ids(file_ids, payload.project_id, payload.space_id)
    artifact = state.productivity.create_artifact(
        payload.title, payload.artifact_type, user_id, payload.project_id, payload.space_id
    )
    try:
        task_id = await state.tasks.submit(
            "generate_artifact",
            {
                "artifact_id": artifact["id"],
                "prompt": payload.prompt,
                "file_ids": file_ids,
                "user_id": user_id,
            },
            priority=8,
            user_id=user_id,
        )
    except Exception as exc:
        state.productivity.fail_artifact(int(artifact["id"]))
        raise HTTPException(status_code=503, detail="成果任务暂时无法提交") from exc
    _audit(
        principal, "artifact.generate", "artifact", str(artifact["id"]),
        {"task_id": task_id, "file_ids": file_ids},
    )
    return {"artifact": artifact, "task_id": task_id}


@app.get("/api/artifacts/{artifact_id}")
def get_artifact(artifact_id: int, principal: Auth) -> dict[str, Any]:
    artifact = state.productivity.artifact(
        artifact_id, _personal_user_id(principal), _is_admin(principal)
    )
    if not artifact:
        raise HTTPException(status_code=404, detail="成果不存在")
    return artifact


@app.post("/api/artifacts/{artifact_id}/versions", status_code=202)
async def create_artifact_version(
    artifact_id: int, payload: ArtifactVersionCreate, principal: Auth
) -> dict[str, Any]:
    if not payload.prompt.strip():
        raise HTTPException(status_code=400, detail="生成要求不能为空")
    artifact = get_artifact(artifact_id, principal)
    _validate_productivity_scope(principal, artifact.get("project_id"), artifact.get("space_id"), edit=True)
    file_ids = _validate_file_ids(payload.file_ids, principal)
    _validate_scope_file_ids(file_ids, artifact.get("project_id"), artifact.get("space_id"))
    active = state.database.fetchone(
        """SELECT id FROM tasks WHERE type = 'generate_artifact' AND status IN ('pending', 'running')
           AND json_extract(payload_json, '$.artifact_id') = ? ORDER BY id DESC LIMIT 1""",
        (artifact_id,),
    )
    if active:
        raise HTTPException(status_code=409, detail=f"该成果已有生成任务 #{active['id']} 正在运行")
    user_id = _personal_user_id(principal)
    previous_status = str(artifact.get("status") or "ready")
    state.database.execute(
        "UPDATE artifacts SET status = 'processing', updated_at = ? WHERE id = ?",
        (datetime.now(timezone.utc).isoformat(timespec="seconds"), artifact_id),
    )
    try:
        task_id = await state.tasks.submit(
            "generate_artifact",
            {"artifact_id": artifact_id, "prompt": payload.prompt, "file_ids": file_ids, "user_id": user_id},
            priority=8,
            user_id=user_id,
        )
    except Exception as exc:
        state.database.execute(
            "UPDATE artifacts SET status = ?, updated_at = ? WHERE id = ?",
            (previous_status, datetime.now(timezone.utc).isoformat(timespec="seconds"), artifact_id),
        )
        raise HTTPException(status_code=503, detail="成果版本任务暂时无法提交") from exc
    _audit(principal, "artifact.version.generate", "artifact", str(artifact_id), {"task_id": task_id})
    return {"artifact_id": artifact_id, "task_id": task_id}


@app.get("/api/artifacts/{artifact_id}/versions/{version_id}/download")
def download_artifact_version(artifact_id: int, version_id: int, principal: Auth, format: str = "md") -> FileResponse:
    path = state.productivity.artifact_file(
        artifact_id, version_id, _personal_user_id(principal), _is_admin(principal)
    )
    if not path:
        raise HTTPException(status_code=404, detail="成果文件不存在")
    if format == "md" and os.getenv("NAS_AI_STORE_BUILD") != "1":
        return FileResponse(path, media_type="text/markdown; charset=utf-8", filename=path.name)
    from app.services.artifact_exports import export_artifact
    artifact=state.productivity.artifact(artifact_id,_personal_user_id(principal),_is_admin(principal))
    try:
        exported, mime = export_artifact(path, artifact['title'], format, settings.cache_dir/'artifact-exports',
                                         version_key=f'{artifact_id}/{version_id}')
    except ValueError as exc:raise HTTPException(400,str(exc)) from exc
    name = path.name if format == 'md' else f"{artifact['title']}-V{version_id}.{format}"
    return FileResponse(exported, media_type=mime, filename=name)


@app.delete("/api/artifacts/{artifact_id}")
def delete_artifact(artifact_id: int, principal: Auth) -> dict[str, bool]:
    artifact = get_artifact(artifact_id, principal)
    if int(artifact["created_by"]) != _personal_user_id(principal) and not _is_admin(principal):
        raise HTTPException(status_code=403, detail="只有成果创建者可以删除")
    state.productivity.delete_artifact(
        artifact_id, _personal_user_id(principal), _is_admin(principal)
    )
    _audit(principal, "artifact.delete", "artifact", str(artifact_id))
    return {"ok": True}


@app.get("/api/agent-runs")
def list_agent_runs(principal: Auth) -> list[dict[str, Any]]:
    return state.productivity.list_agent_runs(_personal_user_id(principal), _is_admin(principal))


@app.post("/api/agent-runs", status_code=201)
def create_agent_plan(payload: AgentPlanCreate, principal: Auth) -> dict[str, Any]:
    user_id = _personal_user_id(principal)
    _validate_productivity_scope(principal, payload.project_id, payload.space_id, edit=True)
    file_ids = _validate_file_ids(payload.file_ids, principal)
    _validate_scope_file_ids(file_ids, payload.project_id, payload.space_id)
    _validate_agent_actions(payload.actions, file_ids, principal)
    try:
        run = state.productivity.create_agent_run(
            user_id, payload.prompt, payload.actions, file_ids, payload.project_id, payload.space_id
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _audit(principal, "agent.plan", "agent_run", str(run["id"]), {"risk_level": run["risk_level"]})
    return run


@app.get("/api/agent-runs/{run_id}")
def get_agent_run(run_id: int, principal: Auth) -> dict[str, Any]:
    run = state.productivity.agent_run(
        run_id, _personal_user_id(principal), _is_admin(principal)
    )
    if not run:
        raise HTTPException(status_code=404, detail="AI 任务不存在")
    return run


@app.post("/api/agent-runs/{run_id}/execute", status_code=202)
async def execute_agent_plan(run_id: int, payload: AgentConfirm, principal: Auth) -> dict[str, Any]:
    user_id = _personal_user_id(principal)
    try:
        state.productivity.approve_agent_run(run_id, user_id, payload.confirmation)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    try:
        task_id = await state.tasks.submit(
            "agent_run", {"run_id": run_id}, priority=7, user_id=user_id
        )
    except Exception as exc:
        state.productivity.reset_agent_approval(run_id, user_id)
        raise HTTPException(status_code=503, detail="AI 任务暂时无法提交") from exc
    _audit(principal, "agent.execute", "agent_run", str(run_id), {"task_id": task_id})
    return {"run_id": run_id, "task_id": task_id, "status": "approved"}


@app.post("/api/agent-runs/{run_id}/undo")
def undo_agent_plan(run_id: int, principal: Auth) -> dict[str, Any]:
    try:
        run = state.productivity.undo_agent_run(run_id, _personal_user_id(principal))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _audit(principal, "agent.undo", "agent_run", str(run_id))
    return run


@app.get("/api/automations")
def list_automations(principal: Auth) -> list[dict[str, Any]]:
    return state.productivity.list_workflows(_personal_user_id(principal), _is_admin(principal))


@app.post("/api/automations", status_code=201)
def create_automation(payload: AutomationCreate, principal: Auth) -> dict[str, Any]:
    user_id = _personal_user_id(principal)
    _validate_productivity_scope(principal, payload.project_id, payload.space_id, edit=True)
    _validate_agent_actions(payload.actions, [], principal)
    try:
        workflow = state.productivity.create_workflow(
            user_id, payload.name, payload.description, payload.trigger_type, payload.trigger,
            payload.conditions, payload.actions, payload.enabled, payload.project_id, payload.space_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _audit(principal, "automation.create", "automation", str(workflow["id"]), {"enabled": payload.enabled})
    return workflow


@app.get("/api/automations/{workflow_id}")
def get_automation(workflow_id: int, principal: Auth) -> dict[str, Any]:
    workflow = state.productivity.workflow(
        workflow_id, _personal_user_id(principal), _is_admin(principal)
    )
    if not workflow:
        raise HTTPException(status_code=404, detail="自动化不存在")
    return workflow


@app.put("/api/automations/{workflow_id}")
def update_automation(
    workflow_id: int, payload: AutomationCreate, principal: Auth
) -> dict[str, Any]:
    user_id = _personal_user_id(principal)
    get_automation(workflow_id, principal)
    _validate_productivity_scope(principal, payload.project_id, payload.space_id, edit=True)
    _validate_agent_actions(payload.actions, [], principal)
    try:
        workflow = state.productivity.update_workflow(
            workflow_id, user_id, payload.name, payload.description, payload.trigger_type,
            payload.trigger, payload.conditions, payload.actions, payload.enabled,
            payload.project_id, payload.space_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _audit(principal, "automation.update", "automation", str(workflow_id))
    return workflow


@app.put("/api/automations/{workflow_id}/enabled")
def set_automation_enabled(
    workflow_id: int, payload: AutomationEnabled, principal: Auth
) -> dict[str, Any]:
    try:
        state.productivity.set_workflow_enabled(
            workflow_id, _personal_user_id(principal), payload.enabled
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    _audit(principal, "automation.enabled", "automation", str(workflow_id), {"enabled": payload.enabled})
    return get_automation(workflow_id, principal)


@app.post("/api/automations/{workflow_id}/run", status_code=202)
async def run_automation(
    workflow_id: int, payload: AutomationRunCreate, principal: Auth
) -> dict[str, Any]:
    workflow = get_automation(workflow_id, principal)
    file_ids = _validate_file_ids(payload.file_ids, principal)
    if not file_ids and not workflow.get("project_id") and not workflow.get("space_id"):
        raise HTTPException(status_code=400, detail="请为本次运行选择资料或给工作流设置默认范围")
    _validate_scope_file_ids(file_ids, workflow.get("project_id"), workflow.get("space_id"))
    try:
        automation_run_id = state.productivity.create_automation_run(workflow_id, file_ids, "manual")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    try:
        task_id = await state.tasks.submit(
            "automation_run", {"automation_run_id": automation_run_id}, priority=6,
            user_id=_personal_user_id(principal),
        )
    except Exception as exc:
        state.database.execute(
            "UPDATE automation_runs SET status = 'failed', error = ?, finished_at = ? WHERE id = ?",
            ("任务队列暂时不可用", datetime.now(timezone.utc).isoformat(timespec="seconds"), automation_run_id),
        )
        raise HTTPException(status_code=503, detail="自动化任务暂时无法提交") from exc
    _audit(
        principal, "automation.run", "automation", str(workflow_id),
        {"automation_run_id": automation_run_id, "task_id": task_id},
    )
    return {"workflow_id": workflow["id"], "automation_run_id": automation_run_id, "task_id": task_id}


@app.delete("/api/automations/{workflow_id}")
def delete_automation(workflow_id: int, principal: Auth) -> dict[str, bool]:
    workflow = get_automation(workflow_id, principal)
    if int(workflow["user_id"]) != _personal_user_id(principal) and not _is_admin(principal):
        raise HTTPException(status_code=403, detail="只有自动化所有者可以删除")
    state.database.execute("DELETE FROM automation_workflows WHERE id = ?", (workflow_id,))
    _audit(principal, "automation.delete", "automation", str(workflow_id))
    return {"ok": True}


@app.get("/api/projects")
def list_projects(principal: Auth) -> list[dict[str, Any]]:
    return state.workspaces.list_projects(
        int(principal["user_id"]) if principal.get("user_id") is not None else None,
        _is_admin(principal),
    )


def _project_source_folder(library_id: int, path: str, principal: dict[str, Any]) -> Path:
    _require_admin(principal)
    library = _visible_library(library_id, principal)
    folder = _safe_library_path(path)
    if not folder.is_relative_to(mount_path(Path(library["path"]))):
        raise HTTPException(400, "请选择已扫描资料来源中的文件夹")
    for system in (mount_path(settings.upload_root), mount_path(settings.recycle_root)):
        if folder.is_relative_to(system) or system.is_relative_to(folder):
            raise HTTPException(400, "请选择独立的素材文件夹，避开上传空间和回收站")
    return folder


@app.get("/api/libraries/{library_id}/project-preview")
def preview_project_source(library_id: int, principal: Auth, path: str = Query(min_length=1, max_length=4096)):
    folder = _project_source_folder(library_id, path, principal)
    try:
        return state.workspaces.project_source(library_id, folder)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    except (OSError, RuntimeError) as exc:
        raise HTTPException(409, "无法读取文件夹，请检查目录后重试") from exc


@app.post("/api/projects", status_code=201)
def create_project(payload: ProjectCreate, principal: Auth) -> dict[str, Any]:
    if principal.get("user_id") is None and principal.get("auth_type") != "local":
        raise HTTPException(status_code=409, detail="请使用本地账号创建项目")
    if not payload.name.strip():
        raise HTTPException(400, "请填写项目名称")
    if payload.all_members or {"directory", "exclude_ai", "ingest", "import_once"} & payload.model_fields_set:
        _require_admin(principal)
    import_once = None
    if payload.import_once:
        source = payload.import_once
        import_once = (source.library_id, _project_source_folder(source.library_id, source.directory, principal),
                       source.revision)
    directory = None
    if "directory" in payload.model_fields_set:
        if not payload.directory or not Path(payload.directory).is_absolute():
            raise HTTPException(status_code=400, detail="请选择有效的项目目录")
        try:
            directory = _safe_library_path(payload.directory)
        except (ValueError, OSError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail="无法读取项目目录，请重新选择") from exc
    _validate_auto_export(payload.ingest, directory)
    try:
        project = state.workspaces.create_project(
            payload.name,
            payload.description,
            payload.color,
            int(principal["user_id"]) if principal.get("user_id") is not None else None,
            all_members=payload.all_members, directory=directory, exclude_ai=payload.exclude_ai, ingest=payload.ingest,
            import_once=import_once,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (OSError, RuntimeError, sqlite3.IntegrityError) as exc:
        raise HTTPException(status_code=409, detail="项目创建失败，请检查项目目录后重试") from exc
    _audit(principal, "project.create", "project", str(project["id"]), {
        "name": project["name"], "all_members": payload.all_members,
        "bound": directory is not None, "exclude_ai": payload.exclude_ai,
        "imported_once": project["asset_count"] if import_once else 0,
    })
    if directory is not None:
        state.watcher.refresh()
    return project


@app.get("/api/projects/{project_id}")
def project_details(project_id: int, principal: Auth) -> dict[str, Any]:
    project, role = _project_context(project_id, principal)
    nas = state.workspaces.nas_settings(project_id)
    ingest = state.workspaces.ingest_policy(project_id) if _is_admin(principal) else {}
    return {
        "project": project,
        "access_role": role,
        "folders": state.workspaces.list_folders(project_id),
        "asset_creators": state.workspaces.asset_creators(project_id),
        "members": state.workspaces.list_members(project_id),
        "statuses": state.workspaces.list_statuses(project_id),
        "asset_status_counts": state.workspaces.asset_status_counts(project_id),
        "smart_folders": state.workspaces.smart_folders(project_id),
        "review_sessions": state.workspaces.list_review_sessions(project_id),
        "shares": state.workspaces.list_shares(project_id) if role in MANAGE_ROLES else [],
        "cloud_video_cache": role in MANAGE_ROLES and state.tasks.share_cloud_cache.configured,
        "nas": {**({"ingest": ingest} if any(ingest.values()) else {}),
                "bound": bool(nas["directory"]), "all_members": bool(nas["all_members"]),
                "exclude_ai": bool(nas["exclude_ai"]),
                "directory": nas["directory"] if _is_admin(principal) else "",
                "online": bool(nas["directory"] and nas["library_id"] and Path(nas["directory"]).is_dir())},
    }


@app.put("/api/projects/{project_id}/visibility")
def update_project_visibility(project_id: int, payload: ProjectVisibility, principal: Auth) -> dict[str, bool]:
    _require_admin(principal)
    _project_context(project_id, principal, MANAGE_ROLES)
    state.workspaces.set_visibility(project_id, payload.all_members)
    _audit(principal, "project.visibility.update", "project", str(project_id), {"all_members": payload.all_members})
    return {"all_members": payload.all_members}


@app.put("/api/projects/{project_id}/nas")
def update_project_nas(project_id: int, payload: ProjectNASUpdate, principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    _project_context(project_id, principal, MANAGE_ROLES)
    old = state.workspaces.nas_settings(project_id)
    selection = payload.directory if payload.directory is not None else old["directory"]
    directory = _safe_library_path(selection) if selection and selection != old["directory"] else Path(selection) if selection else None
    if selection != old["directory"] and any(
        int(task["payload"].get("library_id") or 0) == old["library_id"]
        for name in ("scan_library", "scan_only", "project_nas_sync")
        for task in state.database.active_tasks(name)
    ):
        raise HTTPException(status_code=409, detail="请等当前目录扫描结束后再重新关联")
    _validate_auto_export(payload.ingest, directory)
    try:
        relocated = state.workspaces.update_nas_settings(
            project_id, directory, payload.all_members, payload.exclude_ai, expected_exclude_ai=payload.expected_exclude_ai,
            ingest=payload.ingest,
        )
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _audit(principal, "project.nas.update", "project", str(project_id),
           {"bound": bool(directory), "all_members": payload.all_members, "exclude_ai": payload.exclude_ai,
            "relocated": relocated})
    state.watcher.refresh()
    return {"relocated": relocated}


def _nas_upload_destination(project_id, folder_id, principal):
    _require_admin(principal)
    if principal.get("user_id") is not None:
        user = state.database.get_user(principal["user_id"])
        if not user or not user["enabled"] or not _is_admin(user):
            raise HTTPException(403, "管理员权限已失效")
    _project_context(project_id, principal, EDIT_ROLES)
    try:
        return project_upload.destination(settings, state.workspaces, project_id, folder_id)
    except (OSError, RuntimeError) as exc:
        raise HTTPException(409, "NAS 目录无法访问，请检查挂载和权限") from exc


@app.get("/api/projects/{project_id}/nas/upload-target")
def nas_upload_target(project_id: int, principal: Auth, folder_id: int | None = Query(None, ge=1)):
    target = _nas_upload_destination(project_id, folder_id, principal)
    return {"directory": str(target.path), "revision": target.revision}


@app.post("/api/projects/{project_id}/nas/uploads", status_code=201)
async def upload_project_original(
    project_id: int, request: Request, principal: Auth, revision: str = Query(min_length=64, max_length=64),
    folder_id: int | None = Query(None, ge=1), x_filename: Annotated[Optional[str], Header()] = None,
):
    name = unquote(x_filename or "")
    project_upload.validate_name(name)

    def authorize():
        target = _nas_upload_destination(project_id, folder_id, principal)
        # A missing file can still have live project or customer references.
        if state.database.fetchone("SELECT id FROM files WHERE path=? LIMIT 1", (str(target.path / name),)):
            raise HTTPException(409, "该文件名已在资料库中使用，请改名后重试")
        return target

    target = authorize()
    if target.revision != revision:
        raise HTTPException(409, "项目目录已变化，请重新确认上传位置")
    try:
        path, next_revision = await project_upload.receive(request, target, name, settings.max_upload_bytes, authorize)
    except OSError as exc:
        raise HTTPException(409, "无法写入项目目录，请检查空间、写权限与硬链接支持") from exc
    library = target.library
    try:
        stat = path.stat()
        extension = path.suffix.lower()
        kind = file_kind(extension, path)
        file_id, _ = state.database.upsert_file({
            "library_id": library["id"], "path": str(path), "relative_path": str(path.relative_to(library["path"])),
            "name": path.name, "extension": extension, "kind": kind, "mime_type": file_mime(path, kind),
            "size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "inode": stat.st_ino, "scan_token": "upload",
        })
        assets = state.workspaces.import_asset(project_id, state.database.get_file(file_id), principal.get("user_id"),
                                               name, base_folder_id=folder_id)
        state.database.update_library_stats(library["id"])
        task = None
        if not state.database.ai_excluded(file_id):
            task = await state.tasks.submit("index_files", {"file_ids": [file_id]}, priority=9, user_id=principal.get("user_id"))
        _audit(principal, "project.nas.upload", "project", str(project_id), {"file_id": file_id, "folder_id": folder_id})
        return {"file_id": file_id, "asset_ids": assets, "task_id": task, "revision": next_revision}
    except Exception as exc:
        logger.exception("Project NAS upload published but registration incomplete for project %d", project_id)
        raise HTTPException(503, "文件已保存到 NAS，请同步项目目录恢复入库，无需重复上传") from exc


@app.post("/api/projects/{project_id}/nas/sync", status_code=202)
async def synchronize_project_nas(project_id: int, principal: Auth) -> dict[str, Any]:
    _project_context(project_id, principal, EDIT_ROLES)
    binding = state.workspaces.nas_settings(project_id)
    if not binding["library_id"] or not binding["directory"] or not Path(binding["directory"]).is_dir():
        raise HTTPException(status_code=409, detail="NAS 项目目录无法访问，请重新关联")
    task_id, existing = await state.tasks.submit_unique(
        "project_nas_sync", {"project_id": project_id, "library_id": binding["library_id"],
                             "directory": binding["directory"]}, priority=7, user_id=principal.get("user_id"),
    )
    return {"task_id": task_id, "existing": existing}


@app.put("/api/projects/{project_id}")
def update_project(project_id: int, payload: ProjectUpdate, principal: Auth) -> dict[str, Any]:
    _project_context(project_id, principal, MANAGE_ROLES)
    try:
        project = state.workspaces.update_project(
            project_id, payload.name, payload.description, payload.color, payload.status,
            expected=payload.expected.model_dump() if payload.expected else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _audit(principal, "project.update", "project", str(project_id), {"status": payload.status})
    return project


@app.delete("/api/projects/{project_id}")
def delete_project(project_id: int, principal: Auth) -> dict[str, bool]:
    _project_context(project_id, principal, {"owner"})
    attachment_names = state.workspaces.project_attachment_names(project_id)
    state.workspaces.delete_project(project_id)
    _remove_comment_attachment_files(attachment_names)
    _audit(principal, "project.delete", "project", str(project_id))
    return {"ok": True}


@app.get("/api/projects/{project_id}/members")
def project_member_management(
    project_id: int, principal: Auth, q: str = Query(default="", max_length=200),
    limit: int = Query(default=100, ge=1, le=100), offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    _project_context(project_id, principal, MANAGE_ROLES)
    return state.workspaces.member_management(project_id, q.strip(), limit, offset)


@app.put("/api/projects/{project_id}/members")
def set_project_member(
    project_id: int,
    payload: ProjectMemberUpdate,
    principal: Auth,
) -> dict[str, Any]:
    _project_context(project_id, principal, MANAGE_ROLES)
    if not state.database.get_user(payload.user_id):
        raise HTTPException(status_code=404, detail="用户不存在")
    try:
        state.workspaces.set_member(project_id, payload.user_id, payload.role)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _audit(
        principal,
        "project.member.set",
        "project",
        str(project_id),
        {"user_id": payload.user_id, "role": payload.role},
    )
    return {"items": state.workspaces.list_members(project_id)}


@app.delete("/api/projects/{project_id}/members/{user_id}")
def remove_project_member(project_id: int, user_id: int, principal: Auth) -> dict[str, bool]:
    _project_context(project_id, principal, MANAGE_ROLES)
    try:
        state.workspaces.remove_member(project_id, user_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _audit(principal, "project.member.remove", "project", str(project_id), {"user_id": user_id})
    return {"ok": True}


@app.post("/api/projects/{project_id}/folders", status_code=201)
def create_project_folder(
    project_id: int,
    payload: ProjectFolderCreate,
    principal: Auth,
) -> dict[str, Any]:
    _project_context(project_id, principal, EDIT_ROLES)
    try:
        folder = state.workspaces.create_folder(project_id, payload.name, payload.parent_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _audit(principal, "project.folder.create", "folder", str(folder["id"]), {"project_id": project_id})
    return folder


@app.patch("/api/projects/{project_id}/folders/{folder_id}")
def update_project_folder(project_id: int, folder_id: int, payload: ProjectFolderUpdate,
                          principal: Auth) -> dict[str, Any]:
    _project_context(project_id, principal, EDIT_ROLES)
    try:
        folder = state.workspaces.update_folder(project_id, folder_id, **payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _audit(principal, "project.folder.update", "folder", str(folder_id), {"project_id": project_id})
    return folder


@app.delete("/api/projects/{project_id}/folders/{folder_id}")
def delete_project_folder(project_id: int, folder_id: int, principal: Auth,
                          snapshot: Optional[ProjectFolderSnapshot] = None) -> dict[str, bool]:
    _project_context(project_id, principal, EDIT_ROLES)
    try:
        state.workspaces.delete_folder(project_id, folder_id, **(snapshot.model_dump() if snapshot else {}))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _audit(principal, "project.folder.delete", "folder", str(folder_id), {"project_id": project_id})
    return {"ok": True}


@app.get("/api/projects/{project_id}/inbox")
def project_inbox_status(project_id: int, principal: Auth) -> dict[str, Any]:
    _project_context(project_id, principal)
    try:
        inbox = project_inbox(settings, project_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    prefix = str(inbox) + "/"
    discovered = state.database.fetchone(
        "SELECT COUNT(*) AS count FROM files WHERE path LIKE ?",
        (f"{prefix}%",),
    ) or {"count": 0}
    collected = state.database.fetchone(
        """SELECT COUNT(DISTINCT av.file_id) AS count FROM asset_versions av
           JOIN assets a ON a.id = av.asset_id JOIN files f ON f.id = av.file_id
           WHERE a.project_id = ? AND f.path LIKE ?""",
        (project_id, f"{prefix}%"),
    ) or {"count": 0}
    active = state.database.fetchone(
        """SELECT id, status, progress, message FROM tasks WHERE type = 'collect_project_inbox'
           AND status IN ('pending', 'running')
           AND json_extract(payload_json, '$.project_id') = ?
           ORDER BY id DESC LIMIT 1""",
        (project_id,),
    )
    return {
        "relative_path": f"inbox/project-{project_id}",
        "container_path": str(inbox),
        "discovered_files": int(discovered["count"]),
        "collected_files": int(collected["count"]),
        "active_task": active,
    }


@app.post("/api/projects/{project_id}/inbox/collect", status_code=202)
async def collect_project_inbox_now(project_id: int, principal: Auth) -> dict[str, Any]:
    _project_context(project_id, principal, EDIT_ROLES)
    try:
        project_inbox(settings, project_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    existing = state.database.fetchone(
        """SELECT id FROM tasks WHERE type = 'collect_project_inbox'
           AND status IN ('pending', 'running')
           AND json_extract(payload_json, '$.project_id') = ?
           ORDER BY id DESC LIMIT 1""",
        (project_id,),
    )
    if existing:
        return {"task_id": int(existing["id"]), "existing": True}
    task_id = await state.tasks.submit(
        "collect_project_inbox",
        {
            "project_id": project_id,
            "user_id": int(principal["user_id"]) if principal.get("user_id") is not None else None,
        },
        priority=9,
        user_id=principal.get("user_id"),
    )
    _audit(principal, "project.inbox.collect", "project", str(project_id), {"task_id": task_id})
    return {"task_id": task_id, "existing": False}


@app.put("/api/projects/{project_id}/statuses")
def update_project_statuses(
    project_id: int,
    payload: ProjectStatusesUpdate,
    principal: Auth,
) -> dict[str, Any]:
    _project_context(project_id, principal, MANAGE_ROLES)
    try:
        items = state.workspaces.set_statuses(project_id, payload.items, payload.replacement_status)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _audit(principal, "project.statuses.update", "project", str(project_id),
           {"count": len(items), "replacement_status": payload.replacement_status})
    return {"items": items}


@app.get("/api/projects/{project_id}/colors")
def project_colors_status(project_id: int, principal: Auth) -> dict:
    _project_context(project_id, principal)
    return project_color_coverage(state.database, project_id)


@app.post("/api/projects/{project_id}/colors", status_code=202)
async def prepare_project_colors(project_id: int, principal: Auth) -> dict:
    _project_context(project_id, principal, EDIT_ROLES)
    state.database.execute("INSERT OR IGNORE INTO project_color_tracking(project_id) VALUES (?)", (project_id,))
    task_id, existing = await state.tasks.submit_unique(
        "project_colors", {"project_id": project_id, "retry": True}, priority=2, user_id=principal.get("user_id"),
    )
    return {"task_id": task_id, "existing": existing}


@app.get("/api/projects/{project_id}/assets")
def list_project_assets(
    project_id: int,
    principal: Auth,
    file_filters: Annotated[ProjectFileFilters, Depends()],
    folder_id: Optional[int] = None,
    asset_id: Optional[list[Annotated[int, Field(gt=0, lt=2**63)]]] = Query(default=None, max_length=100),
    status: str = "",
    q: str = "",
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    kind: str = Query(default="", pattern=r"^(|image|video|audio|document|archive|other)$"),
    min_rating: Optional[int] = Query(default=None, ge=1, le=5),
    min_short_edge: Optional[int] = Query(default=None, ge=1, le=65535),
    min_duration: Optional[float] = Query(default=None, ge=0, le=864000),
    max_duration: Optional[float] = Query(default=None, ge=0, le=864000),
    tag: Optional[list[Annotated[str, Field(max_length=40)]]] = Query(default=None, max_length=12),
    sort: str = Query(default="updated", pattern=r"^(updated|name|rating|rating_asc)$"),
    smart_folder_id: Optional[int] = Query(default=None, gt=0),
    selection_only: bool = False,
) -> dict[str, Any]:
    _project_context(project_id, principal, EDIT_ROLES if selection_only else None)
    if min_duration is not None and max_duration is not None and min_duration > max_duration:
        raise HTTPException(status_code=400, detail="最短时长不能超过最长时长")
    try:
        rules = dict(folder_id=folder_id, status=status, query=q, kind=kind, min_rating=min_rating,
                     min_short_edge=min_short_edge, min_duration=min_duration, max_duration=max_duration, tags=tag, file_filters=file_filters)
        if smart_folder_id is not None:
            saved = state.workspaces.smart_folder(project_id, smart_folder_id)
            if saved is None:
                raise HTTPException(status_code=404, detail="智能文件夹不存在")
            rules = saved
        page = state.workspaces.list_assets(
            project_id, **rules, limit=limit, offset=offset, sort=sort, include_tags=True,
            asset_ids=asset_id, selection_only=selection_only,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if selection_only:
        return page
    return {**page, "limit": limit, "offset": offset}


@app.post("/api/projects/{project_id}/smart-folders", status_code=201)
def create_project_smart_folder(project_id: int, payload: ProjectSmartFolderCreate, principal: Auth) -> dict[str, Any]:
    _project_context(project_id, principal, EDIT_ROLES)
    name = payload.name.strip()
    if (payload.filters.min_rating is not None and payload.filters.max_rating is not None
            and payload.filters.min_rating > payload.filters.max_rating):
        raise HTTPException(400, "最低评级不能高于最高评级")
    rules = payload.filters.model_dump(exclude=set(ProjectFileFilters.model_fields), exclude_defaults=True, exclude_none=True)
    try:
        file_filters = ProjectFileFilters.model_validate(payload.filters.model_dump()).normalized()
        # Validate calendar boundaries before making this a reusable or shareable rule.
        file_filters.utc_date_bounds()
        rules.update(file_filters.model_dump(mode="json", exclude_defaults=True, exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not name or not rules:
        raise HTTPException(status_code=400, detail="请填写名称，并至少设置一个有效的筛选条件")
    if payload.filters.min_duration is not None and payload.filters.max_duration is not None and payload.filters.min_duration > payload.filters.max_duration:
        raise HTTPException(status_code=400, detail="最短时长不能超过最长时长")
    try:
        normalize_project_tags(payload.filters.tags)
        with state.database.transaction() as connection:
            if payload.filters.folder_id and not connection.execute(
                "SELECT 1 FROM project_folders WHERE project_id = ? AND id = ?", (project_id, payload.filters.folder_id),
            ).fetchone():
                raise HTTPException(status_code=404, detail="项目文件夹不存在")
            folder_id = connection.execute(
                "INSERT INTO project_smart_folders(project_id, name, filters_json) VALUES (?, ?, ?)",
                (project_id, name, json.dumps(rules, ensure_ascii=False)),
            ).lastrowid
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except sqlite3.IntegrityError as exc:
        raise HTTPException(status_code=409, detail="已有同名智能文件夹") from exc
    _audit(principal, "project.smart_folder.create", "project", str(project_id), {"folder_id": folder_id})
    return {"id": folder_id, "name": name, "filters": rules}


@app.delete("/api/projects/{project_id}/smart-folders/{folder_id}")
def delete_project_smart_folder(project_id: int, folder_id: int, principal: Auth) -> dict[str, bool]:
    _project_context(project_id, principal, EDIT_ROLES)
    with state.database.transaction() as connection:
        deleted = connection.execute(
            "DELETE FROM project_smart_folders WHERE project_id = ? AND id = ?", (project_id, folder_id),
        ).rowcount
    if not deleted:
        raise HTTPException(status_code=404, detail="智能文件夹不存在")
    _audit(principal, "project.smart_folder.delete", "project", str(project_id), {"folder_id": folder_id})
    return {"ok": True}


@app.patch("/api/projects/{project_id}/assets/batch")
def batch_update_project_assets(project_id: int, payload: AssetBatchUpdate, principal: Auth) -> dict[str, int]:
    _project_context(project_id, principal, EDIT_ROLES)
    try:
        updated = state.workspaces.batch_update_assets(
            project_id, payload.asset_ids, payload.status, payload.add_tags, rating=payload.rating, remove_tags=payload.remove_tags,
            move="folder_id" in payload.model_fields_set, folder_id=payload.folder_id,
            assign="assignee_id" in payload.model_fields_set, assignee_id=payload.assignee_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    selected = len(set(payload.asset_ids))
    if updated:
        _audit(principal, "asset.batch_update", "project", str(project_id), {
            "selected": selected, "updated": updated, **payload.model_dump(exclude={"asset_ids"}, exclude_unset=True),
        })
    return {"selected": selected, "updated": updated}


@app.post("/api/projects/{project_id}/assets", status_code=201)
def create_project_asset(
    project_id: int,
    payload: AssetCreate,
    principal: Auth,
) -> dict[str, Any]:
    _project_context(project_id, principal, EDIT_ROLES)
    file = _visible_file(payload.file_id, principal)
    try:
        asset = state.workspaces.create_asset(
            project_id,
            file,
            payload.folder_id,
            payload.title,
            int(principal["user_id"]) if principal.get("user_id") is not None else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _audit(
        principal,
        "asset.create",
        "asset",
        str(asset["id"]),
        {"project_id": project_id, "file_id": payload.file_id},
    )
    return asset


class ProjectTagChange(BaseModel, extra="forbid"):
    name: str = Field(min_length=1, max_length=120)
    action: Literal["rename", "merge", "delete"]
    target: str | None = Field(default=None, min_length=1, max_length=120)
    filter_tags: list[Annotated[str, Field(max_length=120)]] = Field(default_factory=list, max_length=24)


@app.get("/api/projects/{project_id}/tags")
def project_tag_list(
    project_id: int, principal: Auth, filter_state: Literal["all", "unused"] = Query("all", alias="state"),
    q: str = Query("", max_length=120), offset: int = Query(0, ge=0), limit: int = Query(30, ge=1, le=100),
) -> dict[str, Any]:
    _project_context(project_id, principal, MANAGE_ROLES)
    try:
        return list_project_tags(state.database, project_id, filter_state, q, offset, limit)
    except TagConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@app.post("/api/projects/{project_id}/tags/manage")
def change_project_tag(project_id: int, payload: ProjectTagChange, principal: Auth) -> dict[str, Any]:
    _project_context(project_id, principal, MANAGE_ROLES)
    try:
        target = manage_project_tag(state.database, project_id, payload.name, payload.action, payload.target,
                                    _actor(principal), principal.get("user_id"))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except TagConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if target and payload.filter_tags:
        # An applied filter and a draft may use different spellings. The browser
        # cannot reproduce Python's Unicode case folding with toLowerCase().
        keys = {" ".join(payload.name.split()).casefold(), target.casefold()}
        matches = [tag for tag in payload.filter_tags if " ".join(tag.split()).casefold() in keys]
        return {"ok": True, "target": target, "matches": matches}
    return {"ok": True}


@app.get("/api/assets/{asset_id}/tag-options")
def asset_tag_options(asset_id: int, principal: Auth, q: str = Query("", max_length=120),
                      after: str = Query("", max_length=160), limit: int = Query(40, ge=1, le=100)) -> dict[str, Any]:
    row = state.database.fetchone("SELECT project_id FROM assets WHERE id=?", (asset_id,))
    if not row:
        raise HTTPException(status_code=404, detail="素材不存在")
    _project_context(row["project_id"], principal)
    return state.workspaces.asset_tag_options(row["project_id"], asset_id, q, after, limit)


@app.get("/api/assets/{asset_id}")
def asset_details(asset_id: int, principal: Auth) -> dict[str, Any]:
    # Read the queue first. If a render finishes while the asset is being read,
    # the client gets one more poll, never a false completion with stale bytes.
    rendering = {row["id"] for row in state.database.fetchall(
        """SELECT v.id FROM tasks t JOIN asset_versions v ON v.id=json_extract(t.payload_json,'$.version_id')
           WHERE t.type='generate_look_preview' AND t.status IN ('pending','running') AND v.asset_id=?""",
        (asset_id,),
    )}
    asset, role = _asset_context(asset_id, principal)
    for version in asset["versions"]:
        # Older servers persisted the requested name before producing a preview.
        # An interrupted job cannot reliably identify the previous cached look.
        if version["look_status"] == "processing":
            version["look_name"] = ""
            version["look_status"] = "ready" if version["look_path"] else "not_requested"
        if version["id"] in rendering:
            version.update(look_status="processing", look_error="")
    for comment in asset["comments"]:
        comment["attachments"] = [
            payload
            for attachment in comment.get("attachments", [])
            if (payload := _comment_attachment_payload(attachment))
        ]
    asset["tags"] = [row["name"] for row in state.database.fetchall(
        "SELECT name FROM project_asset_tags WHERE asset_id=? ORDER BY tag_key", (asset_id,),
    )]
    asset["access_role"] = role
    asset["statuses"] = state.workspaces.list_statuses(int(asset["project_id"]))
    asset["members"] = state.workspaces.list_members(int(asset["project_id"]))
    return asset


def _save_asset_metadata(asset_id: int, values: dict[str, Any], principal: Auth, *, partial: bool) -> dict[str, Any]:
    _asset_context(asset_id, principal, EDIT_ROLES)
    try:
        updated = state.workspaces.update_asset(asset_id, values, partial=partial)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _audit(principal, "asset.update", "asset", str(asset_id), {k: values[k] for k in ("status", "rating") if k in values})
    return updated


@app.put("/api/assets/{asset_id}")
def update_asset(asset_id: int, payload: AssetUpdate, principal: Auth) -> dict[str, Any]:
    return _save_asset_metadata(asset_id, payload.model_dump(), principal, partial=False)


@app.patch("/api/assets/{asset_id}")
def patch_asset(asset_id: int, payload: AssetPatch, principal: Auth) -> dict[str, Any]:
    return _save_asset_metadata(asset_id, payload.model_dump(exclude_unset=True), principal, partial=True)


@app.delete("/api/assets/{asset_id}")
def delete_asset(asset_id: int, principal: Auth) -> dict[str, bool]:
    asset, _ = _asset_context(asset_id, principal, EDIT_ROLES)
    attachment_names = [
        str(attachment["name"])
        for comment in asset["comments"]
        for attachment in comment.get("attachments", [])
    ]
    state.workspaces.delete_asset(asset_id)
    _remove_comment_attachment_files(attachment_names)
    _audit(principal, "asset.delete", "asset", str(asset_id))
    return {"ok": True}


@app.post("/api/assets/{asset_id}/versions", status_code=201)
def add_asset_version(
    asset_id: int,
    payload: AssetVersionCreate,
    principal: Auth,
) -> dict[str, Any]:
    _asset_context(asset_id, principal, EDIT_ROLES)
    file = _visible_file(payload.file_id, principal)
    try:
        version = state.workspaces.add_version(
            asset_id,
            file,
            payload.label,
            payload.notes,
            int(principal["user_id"]) if principal.get("user_id") is not None else None,
            request_key=payload.request_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if version.get("replayed"):
        return version
    _audit(
        principal,
        "asset.version.create",
        "asset_version",
        str(version["id"]),
        {"asset_id": asset_id, "file_id": payload.file_id},
    )
    return version


@app.patch("/api/asset-versions/{version_id}")
def update_version(version_id: int, payload: AssetVersionUpdate, principal: Auth) -> dict[str, bool]:
    _version_context(version_id, principal, EDIT_ROLES, allow_archived=True)
    changes = payload.model_dump(exclude_none=True, exclude_unset=True)
    if "label" in changes:
        changes["label"] = changes["label"].strip()
        if not changes["label"]:
            raise HTTPException(status_code=400, detail="请输入版本名称")
    try:
        state.workspaces.update_version(version_id, changes)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _audit(principal, "asset.version.update", "asset_version", str(version_id))
    return {"ok": True}


@app.put("/api/assets/{asset_id}/version-order")
def reorder_versions(asset_id: int, payload: AssetVersionOrder, principal: Auth) -> dict[str, bool]:
    _asset_context(asset_id, principal, EDIT_ROLES)
    try:
        state.workspaces.reorder_versions(asset_id, payload.version_ids, payload.expected_order)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _audit(principal, "asset.version.reorder", "asset", str(asset_id))
    return {"ok": True}


@app.delete("/api/asset-versions/{version_id}/camera-review")
def detach_camera_review(version_id: int, principal: Auth, key: str = Query(pattern=r"^[0-9a-f]{24}$")):
    from app.services import camera_review

    def authorize():
        return _version_context(version_id, principal, MANAGE_ROLES)[0]

    result = camera_review.detach(state.database, settings, authorize, key)
    _audit(principal, "asset.camera_review.detach", "asset_version", str(version_id), result)
    return result


class CameraMovieChoice(BaseModel):
    selection: str = Field(pattern=r"^[0-9a-f]{64}$")
    fps: str = Field(pattern=r"^[0-9]{1,6}(?:[/.][0-9]{1,6})?$")
    frames: int = Field(ge=1, le=3456000)
    confirmed: Literal[True]


def _camera_movie_version(version_id, principal):
    # Rendering may run for minutes. Re-read account, project and library permissions before publication.
    if principal.get("user_id") is not None:
        user = state.database.get_user(principal["user_id"])
        if not user or not user["enabled"]:
            raise HTTPException(403, "账号已不可用")
        principal = {**principal, "role": user["role"], "library_ids": user["library_ids"]}
    version = _version_context(version_id, principal, MANAGE_ROLES)[0]
    source = _visible_file(version["file_id"], principal)
    return version, source["library_id"]


@app.get("/api/asset-versions/{version_id}/camera-review/candidates")
def camera_movie_candidates(version_id: int, principal: Auth):
    from app.services import camera_review

    version, library_id = _camera_movie_version(version_id, principal)
    try:
        return [metadata for metadata, _, _ in
                camera_review.indexed_movies(state.database, settings, version, library_id)]
    except (OSError, ValueError) as exc:
        raise HTTPException(409, "请重新扫描相机原片所在目录") from exc


@app.post("/api/asset-versions/{version_id}/camera-review/candidates", status_code=201)
def attach_indexed_camera_review(version_id: int, choice: CameraMovieChoice, principal: Auth):
    from app.services import camera_review

    def resolve():
        version, library_id = _camera_movie_version(version_id, principal)
        return version, camera_review.selected_movie(
            state.database, settings, version, library_id, choice.selection)

    try:
        version, (path, identity) = resolve()
        expected = camera_review.context(state.database, settings, version)
        target = settings.cache_dir / "proxies" / str(version["asset_id"]) / str(version_id)
        if target.resolve() != settings.cache_dir.resolve() / target.relative_to(settings.cache_dir):
            raise HTTPException(409, "缓存路径已变化")
        target.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target, prefix=".pair-") as tmp:
            incoming = Path(tmp) / "incoming.mov"
            camera_review.stage_movie(path, identity, incoming)
            result = camera_review.attach(state.database, settings, lambda: resolve()[0], expected,
                                          incoming, choice.fps, choice.frames)
    except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
        raise HTTPException(409, "请核对原片及同名视频的帧率、帧数、时长和版本") from exc
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        raise HTTPException(409, "无法生成审阅代理，请检查同名视频及缓存空间") from exc
    _audit(principal, "asset.camera_review.attach", "asset_version", str(version_id), {**result, "indexed": True})
    return result


@app.post("/api/asset-versions/{version_id}/camera-review", status_code=201)
async def attach_camera_review(version_id: int, request: Request, principal: Auth,
                               fps: str = Query(pattern=r"^[0-9]{1,6}(?:[/.][0-9]{1,6})?$"),
                               frames: int = Query(ge=1, le=3456000)):
    from app.services import camera_review

    def authorize():
        return _version_context(version_id, principal, MANAGE_ROLES)[0]

    version = authorize()
    target = settings.cache_dir / "proxies" / str(version["asset_id"]) / str(version_id)
    limit = min(settings.max_upload_bytes, camera_review.MAX_BYTES)
    try:
        expected = camera_review.context(state.database, settings, version)
        target.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target, prefix=".pair-") as tmp:
            incoming = Path(tmp) / "incoming.mov"
            total = 0
            with incoming.open("xb") as output:
                async for part in request.stream():
                    total += len(part)
                    if total > limit:
                        raise HTTPException(413, "代理过大，请压缩为较小的审阅视频")
                    if shutil.disk_usage(target).free < len(part) + 256*1024*1024:
                        raise HTTPException(507, "缓存空间不足")
                    output.write(part)
            if not total:
                raise HTTPException(400, "请提供完整的 MOV 或 MP4")
            result = await asyncio.to_thread(camera_review.attach, state.database, settings, authorize,
                                             expected, incoming, fps, frames)
    except (ZeroDivisionError, ValueError, KeyError, TypeError, ArithmeticError) as exc:
        raise HTTPException(409, "原片或代理校验失败，请核对帧率、帧数、时长和版本") from exc
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        raise HTTPException(409, "无法生成审阅代理，请检查原片、视频编码及剩余空间") from exc
    _audit(principal, "asset.camera_review.attach", "asset_version", str(version_id), result)
    return result


@app.post("/api/asset-versions/{version_id}/proxy", status_code=202)
async def create_asset_proxy(version_id: int, principal: Auth) -> dict[str, Any]:
    version, _, _ = _version_context(version_id, principal, EDIT_ROLES)
    if version["kind"] not in {"video", "audio"}:
        raise HTTPException(status_code=409, detail="该素材类型不需要代理媒体")
    task_id, existing = await state.tasks.submit_unique(
        "generate_proxy",
        {"version_id": version_id},
        priority=8,
        user_id=principal.get("user_id"),
    )
    if not existing:
        state.database.execute(
            "UPDATE asset_versions SET proxy_status = 'processing', proxy_error = '' WHERE id = ?",
            (version_id,),
        )
        _audit(principal, "asset.proxy.submit", "asset_version", str(version_id), {"task_id": task_id})
    return {"task_id": task_id, "existing": existing}


def _editing_proxy_source(version_id, principal, edit=False):
    from app.services import editing_proxy
    _version_context(version_id, principal, EDIT_ROLES if edit else None)
    try:
        return editing_proxy.source_context(state.database, settings, version_id, principal.get("user_id"), edit)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except (ValueError, OSError) as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get("/api/asset-versions/{version_id}/editing-proxy")
def editing_proxy_status(version_id: int, principal: Auth, profile: Literal["720p", "1080p"] = "720p"):
    from app.services import editing_proxy
    _, _, source = _editing_proxy_source(version_id, principal)
    manifest = editing_proxy.ready(state.database, settings, version_id, profile, principal.get("user_id"))
    task = state.database.fetchone("""SELECT id,status,message,error FROM tasks WHERE type='editing_proxy'
        AND json_extract(payload_json,'$.version_id')=? AND json_extract(payload_json,'$.profile')=?
        AND json_extract(payload_json,'$.revision')=? ORDER BY id DESC LIMIT 1""",
        (version_id, profile, editing_proxy.revision(source)))
    writable = False
    if _is_admin(principal):
        try:
            editing_proxy.sidecar_parent(settings, source)
            writable = True
        except (PermissionError, OSError):
            pass
    return {"ready": bool(manifest), "manifest": manifest, "task": task, "can_write_sidecar": writable}


@app.post("/api/asset-versions/{version_id}/editing-proxy", status_code=202)
async def create_editing_proxy(version_id: int, payload: EditingProxyCreate, principal: Auth):
    from app.services import editing_proxy
    _, _, source = _editing_proxy_source(version_id, principal, edit=True)
    task_id, existing = await state.tasks.submit_unique("editing_proxy", {
        "version_id": version_id, "profile": payload.profile, "revision": editing_proxy.revision(source),
    }, priority=8, user_id=principal.get("user_id"))
    _audit(principal, "asset.editing_proxy.submit", "asset_version", str(version_id), {"task_id": task_id})
    return {"task_id": task_id, "existing": existing}


@app.post("/api/asset-versions/{version_id}/editing-proxy/download")
def download_editing_proxy(version_id: int, payload: EditingProxyCreate, principal: Auth):
    from app.services import editing_proxy
    _, _, source = _editing_proxy_source(version_id, principal)
    manifest = editing_proxy.ready(state.database, settings, version_id, payload.profile, principal.get("user_id"))
    if not manifest:
        raise HTTPException(409, "请先生成剪辑代理")
    root = editing_proxy.directory(settings, version_id, payload.profile, editing_proxy.revision(source))
    return {"url": _workspace_ticket(str(root / "editing-proxy.zip"), "application/zip",
                                    source.stem + "-" + payload.profile + "-剪辑代理.zip", download=True)}


@app.post("/api/asset-versions/{version_id}/editing-proxy/sidecar")
def publish_editing_proxy(version_id: int, payload: EditingProxySidecar, principal: Auth):
    from app.services import editing_proxy
    _require_admin(principal)
    _editing_proxy_source(version_id, principal, edit=True)
    try:
        result = editing_proxy.publish_sidecar(state.database, settings, version_id, payload.profile,
                                                principal.get("user_id"), payload.expected_revision)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except (ValueError, OSError) as exc:
        raise HTTPException(409, str(exc)) from exc
    _audit(principal, "asset.editing_proxy.sidecar", "asset_version", str(version_id), result)
    return result


@app.delete("/api/asset-versions/{version_id}/editing-proxy")
def clear_editing_proxy(version_id: int, principal: Auth, profile: Literal["720p", "1080p"] = "720p"):
    from app.services import editing_proxy
    _editing_proxy_source(version_id, principal, edit=True)
    try:
        result = editing_proxy.clear_cache(state.database, settings, version_id, profile, principal.get("user_id"))
    except (ValueError, OSError) as exc:
        raise HTTPException(409, str(exc)) from exc
    _audit(principal, "asset.editing_proxy.clear", "asset_version", str(version_id), {"profile": profile})
    return result


def _fold_picker_name(value: str) -> str:
    return unicodedata.normalize("NFC", value).casefold()


@app.get("/api/look-files")
def list_look_files(
    principal: Auth,
    q: str = Query(default="", max_length=512),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    allowed = _library_ids(principal)
    if allowed == []:
        return {"items": [], "total": 0}
    extensions = sorted(LUT_EXTENSIONS)
    placeholders = ",".join("?" for _ in extensions)
    clauses = [f"f.extension COLLATE NOCASE IN ({placeholders})", "f.status <> 'missing'"]
    params: list[Any] = list(extensions)
    if allowed is not None:
        slots = ",".join("?" for _ in allowed)
        clauses.append(f"f.library_id IN ({slots})")
        params.extend(allowed)
    with state.database.connect() as connection:
        if query := q.strip():
            connection.create_function("look_fold", 1, _fold_picker_name, deterministic=True)
            clauses.append("""(instr(look_fold(f.name), ?) OR instr(look_fold(COALESCE(f.relative_path,'')), ?)
                              OR instr(look_fold(l.name), ?))""")
            params.extend([_fold_picker_name(query)] * 3)
        source = "FROM files f JOIN libraries l ON l.id = f.library_id WHERE " + " AND ".join(clauses)
        connection.execute("BEGIN")
        total = connection.execute(f"SELECT COUNT(*) {source}", params).fetchone()[0]
        rows = connection.execute(
            f"""SELECT f.id, f.name, f.relative_path, f.size, l.name AS library_name {source}
                ORDER BY f.name COLLATE NOCASE, f.id LIMIT ? OFFSET ?""", [*params, limit, offset],
        ).fetchall()
    return {"items": [dict(row) for row in rows], "total": total}


def _active_look_task(version_id: int) -> dict[str, Any] | None:
    return state.database.fetchone(
        """SELECT id, json_extract(payload_json,'$.lut_file_id') AS lut_file_id FROM tasks
           WHERE type = 'generate_look_preview' AND status IN ('pending', 'running')
           AND json_extract(payload_json, '$.version_id') = ?
           ORDER BY id DESC LIMIT 1""",
        (version_id,),
    )


@app.post("/api/asset-versions/{version_id}/look-preview", status_code=202)
async def create_asset_look_preview(
    version_id: int,
    payload: LookPreviewCreate,
    principal: Auth,
) -> dict[str, Any]:
    from app.services.proxy import look_revision

    version, _, _ = _version_context(version_id, principal, EDIT_ROLES)
    if version["kind"] not in {"image", "video"}:
        raise HTTPException(status_code=409, detail="LUT 预览仅支持图片和视频")
    lut_file = _visible_file(payload.lut_file_id, principal)
    if lut_file["status"] == "missing":
        raise HTTPException(status_code=409, detail="LUT 已离线，请重新选择")
    if str(lut_file.get("extension") or "").lower() not in LUT_EXTENSIONS:
        raise HTTPException(status_code=409, detail="请选择 .cube、.3dl、.look 或 .lut 格式")
    source = state.database.get_file(version["file_id"]) if version.get("file_id") else None
    if not source or source["status"] == "missing":
        raise HTTPException(status_code=409, detail="素材版本的原文件已离线")
    existing = _active_look_task(version_id)
    if existing:
        if existing["lut_file_id"] != payload.lut_file_id:
            raise HTTPException(status_code=409, detail="该版本正在生成其他 LUT 预览，请稍后重试")
        return {"task_id": int(existing["id"]), "existing": True}
    task_id = await state.tasks.submit(
        "generate_look_preview",
        {"version_id": version_id, "lut_file_id": payload.lut_file_id,
         "source_revision": look_revision(source), "lut_revision": look_revision(lut_file)},
        priority=8,
        user_id=principal.get("user_id"),
    )
    _audit(
        principal,
        "asset.look.submit",
        "asset_version",
        str(version_id),
        {"task_id": task_id, "lut_file_id": payload.lut_file_id},
    )
    return {"task_id": task_id, "existing": False}


def _playback_revision(file: dict) -> str:
    return hashlib.sha256(f"{file['id']}:{file['size']}:{file['mtime_ns']}".encode()).hexdigest()


def _ready_playback_path(file, source_revision, version, quality):
    candidates = [library_proxy_path(settings, file, source_revision)]
    if version and version.get("proxy_status") == "ready":
        proxy = settings.cache_dir / "proxies" / str(version["asset_id"]) / str(version["id"]) / "proxy.mp4"
        paired = Path(version.get("proxy_path") or "")
        if paired.name.startswith("camera-") and paired.parent == proxy.parent and paired.suffix == ".mp4":
            proxy = paired
        if str(proxy) == version.get("proxy_path") and usable_proxy(proxy):
            candidates.insert(0, proxy)
    for base in candidates:
        path = low_bitrate_path(base, quality)
        if usable_proxy(path) and not path.is_symlink():
            return path
    return None


def _proxy_job(version: dict, payload: BatchProxyCreate, principal: dict):
    """Recheck the indexed original and skip existing renders without issuing media tickets."""
    if not version.get("file_id"):
        raise FileNotFoundError
    file = state.database.get_file(version["file_id"])
    if not file or file["kind"] != "video":
        raise FileNotFoundError
    source = indexed_source_path(settings, file)
    if payload.purpose == "editing":
        from app.services import editing_proxy
        revision = editing_proxy.revision(source)
        if editing_proxy.ready(state.database, settings, version["id"], payload.profile, principal.get("user_id")):
            return None
        return "editing_proxy", {"version_id": version["id"], "profile": payload.profile, "revision": revision}
    revision = f"{file['size']}:{file['mtime_ns']}"
    if _ready_playback_path(file, revision, version, payload.profile):
        return None
    return "library_media_proxy", {"file_id": file["id"], "source_revision": revision, "quality": payload.profile}


@app.post("/api/projects/{project_id}/assets/proxies", status_code=202)
async def batch_project_proxies(project_id: int, payload: BatchProxyCreate, principal: Auth):
    _project_context(project_id, principal, EDIT_ROLES)
    if payload.purpose == "editing" and payload.profile == "480p":
        raise HTTPException(400, "剪辑代理仅支持 720p 或 1080p")
    ids = list(dict.fromkeys(payload.asset_ids))
    slots = ",".join("?" for _ in ids)
    # Resolve the entire selection before scheduling anything. A cross-project
    # id or stale selection must not partially queue the valid subset.
    rows = state.database.fetchall(
        f"""SELECT a.id AS asset_id, a.title, v.id, v.file_id, v.kind, v.proxy_path, v.proxy_status
            FROM assets a LEFT JOIN asset_versions v ON v.id=a.cover_version_id
            AND v.asset_id=a.id AND v.archived_at IS NULL
            WHERE a.project_id=? AND a.id IN ({slots})""", [project_id, *ids],
    )
    if len(rows) != len(ids):
        raise HTTPException(409, "部分素材已移除或不属于当前项目，请刷新后重选")
    items = []
    for row in rows:
        item = {"asset_id": row["asset_id"], "title": row["title"], "version_id": row["id"]}
        items.append(item)
        if not row["id"] or row["kind"] != "video":
            item["status"] = "unavailable" if not row["id"] else "skipped"
            continue
        try:
            job = await asyncio.to_thread(_proxy_job, row, payload, principal)
        except PermissionError as exc:
            raise HTTPException(403, "访问权限已更改") from exc
        except (ValueError, OSError):
            item["status"] = "unavailable"
            continue
        if not job:
            item["status"] = "ready"
            continue
        task_id, existing = await state.tasks.submit_unique(*job, priority=5, user_id=principal.get("user_id"))
        item.update(task_id=task_id, status="existing" if existing else "queued")
    counts = {status: sum(item["status"] == status for item in items)
              for status in ("queued", "existing", "ready", "skipped", "unavailable")}
    _audit(principal, "asset.batch_proxy", "project", project_id,
           {"purpose": payload.purpose, "profile": payload.profile, **counts})
    return {"items": items, "counts": counts}


async def _playback_quality(file: dict | None, quality: str, revision: str, request_render: bool,
                            principal: dict, version: dict | None = None) -> dict:
    if not file or file["kind"] != "video" or quality not in PLAYBACK_PROFILES:
        raise HTTPException(status_code=400, detail="请选择视频和支持的画质")
    if revision != _playback_revision(file):
        raise HTTPException(status_code=409, detail="原片已更新，请重新打开预览")
    try:
        await asyncio.to_thread(indexed_source_path, settings, file)
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=409, detail="原片已变化，请重新扫描后打开") from exc
    source_revision = f"{file['size']}:{file['mtime_ns']}"
    latest = None
    if not request_render:
        # Read the task before checking disk. A finished worker has already
        # published the file. Polling never submits a new task.
        latest = state.database.fetchone(
            """SELECT status FROM tasks WHERE type='library_media_proxy'
               AND json_extract(payload_json,'$.file_id')=? AND json_extract(payload_json,'$.source_revision')=?
               AND json_extract(payload_json,'$.quality')=? ORDER BY id DESC LIMIT 1""",
            (file["id"], source_revision, quality),
        )
    path = _ready_playback_path(file, source_revision, version, quality)
    if path:
        name = f"{Path(file['name']).stem}-{quality}.mp4"
        return {"status": "ready", "url": _workspace_ticket(str(path), "video/mp4", name)}
    if request_render:
        await state.tasks.submit_unique(
            "library_media_proxy", {"file_id": file["id"], "source_revision": source_revision, "quality": quality},
            priority=5, user_id=principal.get("user_id"),
        )
    elif not latest or latest["status"] not in {"running", "pending"}:
        return {"status": "error"}
    return {"status": "processing"}


@app.post("/api/files/{file_id}/playback/{quality}")
async def library_playback(file_id: int, quality: str, revision: str, principal: Auth, prepare: bool = False):
    return await _playback_quality(_visible_file(file_id, principal), quality, revision, prepare, principal)


@app.post("/api/asset-versions/{version_id}/playback/{quality}")
async def version_playback(version_id: int, quality: str, revision: str, principal: Auth, prepare: bool = False):
    version, _, _ = _version_context(version_id, principal)
    file = state.database.get_file(version["file_id"]) if version.get("file_id") else None
    return await _playback_quality(file, quality, revision, prepare, principal, version)


@app.post("/api/asset-versions/{version_id}/ticket")
async def asset_version_ticket(
    version_id: int,
    principal: Auth,
    variant: str = Query(default="best", pattern=r"^(best|original|proxy|poster|filmstrip|waveform|look)$"),
    download: bool = False,
    include_document_preview: bool = False,
    auto_prepare: bool = False,
) -> dict[str, Any]:
    version, _, _ = _version_context(version_id, principal)
    file = state.database.get_file(int(version["file_id"])) if version.get("file_id") else None
    paths = {
        "proxy": str(version.get("proxy_path") or ""),
        "poster": str(version.get("poster_path") or ""),
        "filmstrip": str(version.get("filmstrip_path") or ""),
        "waveform": str(version.get("waveform_path") or ""),
        "look": str(version.get("look_path") or ""),
        "original": str(file.get("path") or "") if file else "",
    }
    preparation = await _prepare_asset_preview(version, principal.get("user_id")) if auto_prepare and variant == "best" else {}
    selected = variant
    if variant == "best":
        if file and Path(file["path"]).suffix.lower() in LAYOUT_EXTENSIONS:
            pdf = office_pdf_path(settings, Path(file["path"]))
            if pdf.is_file():
                return {"url": _workspace_ticket(str(pdf), "application/pdf", Path(file["name"]).stem + ".pdf"),
                        "variant": "office", "expires_in": 3600, "page_preview": supports_pages(file)}
        selected = "proxy" if paths["proxy"] and Path(paths["proxy"]).is_file() else "original"
        if selected == "original" and file and Path(file["path"]).suffix.lower() in BROWSER_IMAGE_PREVIEW_EXTENSIONS:
            try:
                path = await asyncio.to_thread(_cached_thumbnail, file, 1600, kind="image")
            except (OSError, RuntimeError, ValueError, SyntaxError, EOFError, subprocess.SubprocessError) as exc:
                raise HTTPException(status_code=415, detail="无法生成图片预览") from exc
            return {"url": _workspace_ticket(str(path), "image/jpeg", Path(file["name"]).stem + ".jpg"),
                    "variant": "design", "expires_in": 3600}
    path = paths.get(selected, "")
    if not path or not Path(path).is_file():
        raise HTTPException(status_code=404, detail="所选素材文件尚未生成或已经离线")
    mime = {
        "proxy": "video/mp4" if version["kind"] == "video" else "audio/mp4",
        "poster": "image/jpeg",
        "filmstrip": "image/jpeg",
        "waveform": "image/png",
        "look": "video/mp4" if version["kind"] == "video" else "image/jpeg",
    }.get(selected, str(file.get("mime_type") or version.get("mime_type") or "") if file else "")
    filename = Path(path).name if selected != "original" else str(version["file_name"])
    result = {
        "url": _workspace_ticket(path, mime, filename, selected == "original" and (download or _is_active_content(mime))),
        "variant": selected,
        "expires_in": 3600,
    }
    if include_document_preview and variant == "best" and file and supports_pages(file):
        result["page_preview"] = True
    if file and version["kind"] == "video" and variant == "best":
        result["playback_revision"] = _playback_revision(file)
        live_preview.offer(preparation, file, principal, version_id)
        if preparation.get("stream_url"):
            result["stream_url"] = preparation["stream_url"]
    if include_document_preview and variant == "best" and supports_document_preview(Path(path), version["kind"]):
        result["document_preview"] = document_preview(Path(path))
    result.update({key: value for key, value in preparation.items() if key == "preview_status"})
    return result


@app.post("/api/assets/{asset_id}/comments", status_code=201)
def create_review_comment(
    asset_id: int,
    payload: ReviewCommentCreate,
    principal: Auth,
) -> dict[str, Any]:
    _asset_context(asset_id, principal, COMMENT_ROLES)
    if payload.time_end is not None and payload.time_start is not None and payload.time_end < payload.time_start:
        raise HTTPException(status_code=400, detail="结束时间不能早于开始时间")
    if (payload.x is None) != (payload.y is None):
        raise HTTPException(status_code=400, detail="画面锚点需要同时设置横向和纵向位置")
    try:
        comment = state.workspaces.add_comment(
            asset_id,
            payload.version_id,
            payload.body,
            payload.comment_type,
            payload.time_start,
            payload.time_end,
            payload.x,
            payload.y,
            [stroke.model_dump() for stroke in payload.drawing],
            payload.visibility,
            int(principal["user_id"]) if principal.get("user_id") is not None else None,
            review_session_id=payload.review_session_id,
            parent_id=payload.parent_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _audit(principal, "review.comment.create", "comment", str(comment["id"]), {"asset_id": asset_id})
    return comment


@app.put("/api/comments/{comment_id}/resolve")
def resolve_review_comment(
    comment_id: int,
    payload: CommentResolve,
    principal: Auth,
) -> dict[str, Any]:
    comment = state.workspaces.comment(comment_id)
    if not comment:
        raise HTTPException(status_code=404, detail="审阅意见不存在")
    _asset_context(int(comment["asset_id"]), principal, COMMENT_ROLES)
    if comment.get("parent_id") is not None:
        raise HTTPException(status_code=409, detail="请修改主评论的处理状态")
    resolved = state.workspaces.resolve_comment(
        comment_id,
        int(principal["user_id"]) if principal.get("user_id") is not None else None,
        payload.resolved,
    )
    _audit(principal, "review.comment.resolve", "comment", str(comment_id), {"resolved": payload.resolved})
    return resolved


@app.post("/api/comments/{comment_id}/attachments", status_code=201)
async def upload_comment_attachment(
    comment_id: int,
    request: Request,
    principal: Auth,
    x_filename: Annotated[Optional[str], Header()] = None,
) -> dict[str, Any]:
    comment = state.workspaces.comment(comment_id)
    if not comment:
        raise HTTPException(status_code=404, detail="审阅意见不存在")
    _, role = _asset_context(int(comment["asset_id"]), principal, COMMENT_ROLES)
    user_id = int(principal["user_id"]) if principal.get("user_id") is not None else None
    if role not in MANAGE_ROLES and (user_id is None or comment.get("user_id") != user_id):
        raise HTTPException(status_code=403, detail="只能为自己发表的审阅意见添加附件")
    rate_key = f"attachment:{user_id if user_id is not None else _actor(principal)}"
    retry_after = _rate_retry_after(AUTH_ATTACHMENT_ATTEMPTS, PUBLIC_RATE_LIMIT_LOCK, rate_key, 120, 3600)
    if retry_after:
        raise HTTPException(
            status_code=429,
            detail=f"附件上传过于频繁，请在 {retry_after} 秒后重试",
            headers={"Retry-After": str(retry_after)},
        )
    _record_rate_attempt(AUTH_ATTACHMENT_ATTEMPTS, PUBLIC_RATE_LIMIT_LOCK, rate_key, 120, 3600)
    attachment = await _save_comment_attachment(request, comment_id, x_filename or "")
    _audit(
        principal,
        "review.comment.attachment",
        "comment",
        str(comment_id),
        {"name": attachment["original_name"], "size": attachment["size_bytes"]},
    )
    return attachment


@app.delete("/api/comments/{comment_id}")
def delete_review_comment(comment_id: int, principal: Auth) -> dict[str, bool]:
    comment = state.workspaces.comment(comment_id)
    if not comment:
        raise HTTPException(status_code=404, detail="审阅意见不存在")
    _, role = _asset_context(int(comment["asset_id"]), principal, COMMENT_ROLES)
    user_id = int(principal["user_id"]) if principal.get("user_id") is not None else None
    if role not in MANAGE_ROLES and (user_id is None or comment.get("user_id") != user_id):
        raise HTTPException(status_code=403, detail="只能删除自己发表的审阅意见")
    try:
        attachment_names = state.workspaces.delete_comment(comment_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _remove_comment_attachment_files(attachment_names)
    _audit(principal, "review.comment.delete", "comment", str(comment_id))
    return {"ok": True}


@app.get("/api/projects/{project_id}/review-tasks")
def project_review_tasks(project_id: int, principal: Auth) -> dict[str, Any]:
    _project_context(project_id, principal)
    rows = state.database.fetchall(
        """SELECT rc.id, rc.asset_id, rc.version_id, rc.body, rc.comment_type, rc.time_start,
           rc.time_end, rc.created_at, a.title AS asset_title,
           COALESCE(u.display_name, rc.guest_name, '访客') AS author
           FROM review_comments rc JOIN assets a ON a.id = rc.asset_id
           LEFT JOIN users u ON u.id = rc.user_id
           WHERE a.project_id = ? AND rc.resolved = 0 AND rc.parent_id IS NULL
           ORDER BY a.updated_at DESC, rc.created_at""",
        (project_id,),
    )
    return {"total": len(rows), "items": rows}


@app.post("/api/projects/{project_id}/review-sessions", status_code=201)
def create_review_session(
    project_id: int,
    payload: ReviewSessionCreate,
    principal: Auth,
) -> dict[str, Any]:
    _project_context(project_id, principal, COMMENT_ROLES)
    session = state.workspaces.create_review_session(
        project_id,
        payload.name,
        int(principal["user_id"]) if principal.get("user_id") is not None else None,
    )
    _audit(principal, "review.session.create", "review_session", str(session["id"]))
    return session


@app.post("/api/review-sessions/{session_id}/close")
def close_review_session(session_id: int, principal: Auth) -> dict[str, bool]:
    session = state.database.fetchone("SELECT * FROM review_sessions WHERE id = ?", (session_id,))
    if not session:
        raise HTTPException(status_code=404, detail="审阅会话不存在")
    _project_context(int(session["project_id"]), principal, MANAGE_ROLES)
    state.workspaces.close_review_session(session_id)
    _audit(principal, "review.session.close", "review_session", str(session_id))
    return {"ok": True}


@app.get("/api/assets/{asset_id}/qc")
def asset_quality_control(asset_id: int, principal: Auth) -> dict[str, Any]:
    asset, _ = _asset_context(asset_id, principal)
    current = next(
        (item for item in asset["versions"] if int(item["id"]) == int(asset.get("cover_version_id") or 0)),
        asset["versions"][0] if asset["versions"] else None,
    )
    checks: list[dict[str, str]] = []

    def add(name: str, level: str, detail: str) -> None:
        checks.append({"name": name, "level": level, "detail": detail})

    if not current:
        add("版本", "error", "素材没有任何版本")
    else:
        add("原文件", "ok" if current.get("file_id") else "error", "文件在线" if current.get("file_id") else "原文件离线")
        add(
            "AI 索引",
            "ok" if current.get("index_status") == "ready" else "warning",
            f"索引状态：{current.get('index_status') or '未知'}",
        )
        if current["kind"] in {"video", "audio"}:
            add(
                "代理媒体",
                "ok" if current.get("proxy_status") == "ready" else "warning",
                "代理媒体可用于流畅审阅" if current.get("proxy_status") == "ready" else "尚未生成代理媒体",
            )
        if current["kind"] == "video":
            add(
                "媒体时长",
                "ok" if float(current.get("duration") or 0) > 0 else "error",
                f"{float(current.get('duration') or 0):.2f} 秒" if current.get("duration") else "无法读取视频时长",
            )
            pixels = int(current.get("width") or 0) * int(current.get("height") or 0)
            add(
                "画面尺寸",
                "ok" if pixels >= 1280 * 720 else "warning",
                f"{current.get('width') or 0} × {current.get('height') or 0}",
            )
        add(
            "内容描述",
            "ok" if str(current.get("caption") or "").strip() else "warning",
            "已有可检索描述" if current.get("caption") else "缺少内容描述",
        )
    open_comments = [item for item in asset["comments"] if not item["resolved"] and not item["parent_id"]]
    add(
        "未解决意见",
        "ok" if not open_comments else "warning",
        "没有待处理意见" if not open_comments else f"{len(open_comments)} 条意见尚未解决",
    )
    return {
        "passed": not any(item["level"] == "error" for item in checks),
        "checks": checks,
        "open_comments": len(open_comments),
    }


@app.get("/api/assets/{asset_id}/review-brief")
def asset_review_brief(asset_id: int, principal: Auth) -> dict[str, Any]:
    asset, _ = _asset_context(asset_id, principal)
    sources: list[dict[str, Any]] = []
    for version in asset["versions"][:8]:
        evidence = str(version.get("caption") or version.get("notes") or "").strip()
        if evidence:
            sources.append({
                "path": f"{asset['title']} / V{version['version_number']}",
                "confidence": 1,
                "evidence": evidence,
            })
    for comment in asset["comments"][-30:]:
        sources.append({
            "path": f"审阅意见 / {comment.get('display_name') or comment.get('guest_name') or '成员'}",
            "confidence": 1,
            "evidence": str(comment["body"]),
        })
    if not sources:
        return {"brief": "当前素材还没有足够的版本描述或审阅意见。", "source_count": 0}
    question = (
        "请生成简洁的素材审阅摘要：先概括当前内容，再按未解决问题、版本变化、下一步修改清单分组。"
        "只依据证据，不要猜测。"
    )
    try:
        brief = state.ai.answer(question, sources)
    except RuntimeError:
        unresolved = [item["body"] for item in asset["comments"] if not item["resolved"] and not item["parent_id"]]
        brief = (
            f"当前素材共有 {len(asset['versions'])} 个版本、{len(unresolved)} 条未解决意见。"
            + (f"\n修改清单：\n- " + "\n- ".join(unresolved[:12]) if unresolved else "\n当前没有待处理审阅意见。")
        )
    return {"brief": brief, "source_count": len(sources)}


def _fill_review_media_metadata(rows: list[dict], format: str, source_timeline: bool = False) -> None:
    from app.services.extractors import _probe_media

    probed = {}
    deadline = time.monotonic() + 15
    for row in rows:
        if row["kind"] != "video" or (format != "fcpxml" and row["time_start"] is None):
            continue
        # Only a manually positioned EDL can use the indexed frame rate alone.
        has_source_timing = row["timecode_conflict"] is not None and bool(row["duration"])
        has_audio_layout = format != "premiere" or row["audio_streams"] is not None
        manual_edl = format == "edl" and not source_timeline
        if row["frame_rate"] and (manual_edl or (has_source_timing and has_audio_layout)):
            continue
        file_id = row["source_file_id"]
        if file_id not in probed:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ValueError("原片核对超时，请按单个素材导出，或先重建素材索引")
            source_file = state.database.get_file(file_id) if file_id else None
            if not source_file:
                raise ValueError("原片已离线，无法核对剪辑导出信息")
            try:
                source = MultimodalService(settings).source_path(source_file)
                info = _probe_media(source, timeout=min(5, remaining))
            except (OSError, ValueError) as exc:
                raise ValueError("原片不可用，无法核对剪辑导出信息") from exc
            metadata = info.get("metadata", {})
            if not metadata.get("frame_rate"):
                raise ValueError("无法读取原片帧率，请检查文件或先重建素材索引")
            probed[file_id] = {**metadata, **{key: info.get(key) for key in ("duration", "width", "height")}}
        info = probed[file_id]
        row.update({key: info.get(key) for key in (
            "frame_rate", "timecode_conflict", "audio_codec", "audio_streams",
            "video_frame_count", "video_offset", "video_duration", "duration", "width", "height",
        )})
        row["source_timecode"] = info.get("timecode")


class ReviewExportOptions(BaseModel):
    format: Literal["csv", "pdf", "xlsx", "fcpxml", "premiere", "edl", "prompt", "print"] = "csv"
    scope: Literal["all", "external", "team"] = "all"
    status: Literal["all", "open", "resolved"] = "all"
    sort: Literal["time", "oldest", "newest"] = "time"
    asset_id: Optional[int] = Field(default=None, gt=0)
    version_id: Optional[int] = Field(default=None, gt=0)
    timeline_start: str = Field(default="00:00:00:00", max_length=12)
    drop_frame: bool = False
    timeline_origin: Literal["manual", "source"] = "manual"
    media_manifest: bool = False


@app.get("/api/projects/{project_id}/review-export")
def export_project_review(
    project_id: int, principal: Auth, options: Annotated[ReviewExportOptions, Query()],
) -> Response:
    return _review_export_response(project_id, principal, options)


@app.post("/api/projects/{project_id}/review-export/selection")
def export_review_selection(
    project_id: int, principal: Auth, options: Annotated[ReviewExportOptions, Query()],
    comment_ids: Annotated[list[Annotated[int, Field(strict=True, gt=0)]], Body(min_length=1, max_length=10000)],
) -> Response:
    # Keep the free-text search in the browser. IDs can only narrow an authorized export.
    if not options.asset_id or not options.version_id:
        raise HTTPException(400, "请指定要导出的素材和版本")
    return _review_export_response(project_id, principal, options, comment_ids)


def _review_export_response(
    project_id: int, principal: Auth, options: ReviewExportOptions, comment_ids: list[int] | None = None,
) -> Response:
    format, scope, status = options.format, options.scope, options.status
    asset_id, version_id = options.asset_id, options.version_id
    project, _ = _project_context(project_id, principal)
    if options.media_manifest and format not in {"premiere", "fcpxml"}:
        raise HTTPException(400, "仅剪辑 XML 支持原片匹配")
    clauses = ["a.project_id = ?", "rc.parent_id IS NULL"]
    params: list[Any] = [project_id]
    if scope != "all":
        clauses.append("rc.visibility = ?")
        params.append(scope)
    if version_id is not None:
        clauses.append("(rc.version_id = ? OR rc.version_id IS NULL)" if asset_id is not None else "rc.version_id = ?")
        params.append(version_id)
    if asset_id is not None:
        clauses.append("a.id = ?")
        params.append(asset_id)
    if status != "all":
        clauses.append("rc.resolved = ?")
        params.append(int(status == "resolved"))
    if comment_ids is not None:
        clauses.append("rc.id IN (SELECT value FROM json_each(?))")
        clauses.append("EXISTS (SELECT 1 FROM asset_versions v WHERE v.id = ? AND v.asset_id = a.id AND v.archived_at IS NULL)")
        params.extend((json.dumps(comment_ids), version_id))
    order = {"time": "a.id, rc.time_start, rc.id", "oldest": "rc.created_at, rc.id",
             "newest": "rc.created_at DESC, rc.id DESC"}[options.sort]
    rows = state.database.fetchall(
        f"""SELECT a.id AS asset_id, a.title, av.file_name, av.version_number, av.kind, av.id AS version_id,
           f.id AS source_file_id, av.size AS source_bytes,
           COALESCE(NULLIF(av.duration, 0), f.duration) AS duration,
           COALESCE(NULLIF(av.width, 0), f.width) AS width, COALESCE(NULLIF(av.height, 0), f.height) AS height,
           json_extract(f.metadata_json, '$.frame_rate') AS frame_rate,
           COALESCE(json_extract(f.metadata_json, '$.timecode'), json_extract(f.metadata_json, '$.tags.timecode')) AS source_timecode,
           json_extract(f.metadata_json, '$.timecode_conflict') AS timecode_conflict,
           json_extract(f.metadata_json, '$.audio_codec') AS audio_codec,
           COALESCE(json_extract(f.metadata_json, '$.audio_streams'),
                    CASE WHEN json_type(f.metadata_json, '$.audio_codec') = 'null' THEN '[]' END) AS audio_streams,
           json_extract(f.metadata_json, '$.video_frame_count') AS video_frame_count,
           json_extract(f.metadata_json, '$.video_offset') AS video_offset,
           json_extract(f.metadata_json, '$.video_duration') AS video_duration,
           rc.id AS comment_id, rc.x, rc.y, rc.drawing_json,
           (SELECT json_group_array(json_object('评论编号', ca.comment_id, '文件名', ca.original_name,
                   '类型', ca.mime, '字节数', ca.size_bytes))
            FROM comment_attachments ca JOIN review_comments ac ON ac.id = ca.comment_id
            WHERE (ac.id = rc.id OR ac.parent_id = rc.id) AND ac.visibility = rc.visibility) AS attachments_json,
           rc.body || COALESCE((
               SELECT char(10) || GROUP_CONCAT(reply, char(10)) FROM (
                   SELECT '↳ ' || COALESCE(ru.display_name, NULLIF(r.guest_name, ''), '访客')
                          || '：' || r.body AS reply
                   FROM review_comments r LEFT JOIN users ru ON ru.id = r.user_id
                   WHERE r.parent_id = rc.id AND r.visibility = rc.visibility ORDER BY r.id
               )
           ), '') AS body, rc.time_start, rc.time_end,
           rc.resolved, rc.visibility, COALESCE(u.display_name, rc.guest_name, '访客') AS author, rc.created_at
           FROM review_comments rc JOIN assets a ON a.id = rc.asset_id
           LEFT JOIN asset_versions av ON av.id = rc.version_id
           LEFT JOIN files f ON f.id = av.file_id
           LEFT JOIN users u ON u.id = rc.user_id
           WHERE {" AND ".join(clauses)} ORDER BY {order} LIMIT 10001""",
        params,
    )
    if comment_ids is not None and len(rows) != len(comment_ids):
        raise HTTPException(409, "筛选的意见或状态已变化，请重新打开素材核对后导出")
    if len(rows) > 10000:
        raise HTTPException(status_code=400, detail="单次导出最多支持 10,000 条意见，请缩小导出范围")
    if format == "print":
        # Only expose the review sheet, never source IDs, paths or raw media metadata.
        fields = ("title", "file_name", "version_number", "time_start", "time_end",
                  "body", "author", "visibility", "resolved", "created_at")
        return JSONResponse({
            "project": project["name"], "items": [{key: row[key] for key in fields} for row in rows],
        }, headers={"Cache-Control": "no-store"})
    safe_name = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", str(project["name"])).strip("-") or "project"
    if format in {"premiere", "edl", "fcpxml"}:
        try:
            source_timeline = options.timeline_origin == "source"
            _fill_review_media_metadata(rows, format, source_timeline)
            data, filename, mime = export_review_markers(
                rows, format, options.timeline_start, options.drop_frame, source_timeline=source_timeline,
                media_manifest=options.media_manifest,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return Response(data, media_type=mime, headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
        })
    if format == "prompt":
        return Response(review_prompt(str(project["name"]), rows), media_type="text/plain; charset=utf-8", headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(f'{safe_name}-review-prompt.txt')}",
            "Cache-Control": "no-store",
        })
    if format in {"pdf", "xlsx"}:
        if format == "pdf":
            data, mime = review_pdf(str(project["name"]), rows), "application/pdf"
        else:
            data, mime = review_workbook(rows), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        return Response(data, media_type=mime, headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(f'{safe_name}-review.{format}')}",
        })
    if format == "csv":
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(REVIEW_COLUMNS)
        for row in rows:
            writer.writerow(review_report_row(row))
        return Response(
            "\ufeff" + output.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": (
                    f"attachment; filename=project-review.csv; "
                    f"filename*=UTF-8''{quote(f'{safe_name}-review.csv')}"
                )
            },
        )


def _validate_share_cache_config(share: dict[str, Any], quality: str) -> None:
    if quality == "720p" and share["options"].get("watermark_resolution") == "480p":
        raise HTTPException(status_code=400, detail="此链接的带水印视频上限为 480p，请选择 480p 云缓存")
    if not state.tasks.share_cloud_cache.configured:
        raise HTTPException(status_code=409, detail="管理员尚未配置对象存储")
    if share["can_view_versions"]:
        try:
            state.tasks.share_cloud_cache.video_scope(share)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    total = state.workspaces.list_assets(
        share["project_id"], **state.workspaces.share_asset_filters(share), limit=1,
    )["total"]
    max_assets = cache_limits(state.database)["max_assets"]
    if not 0 < total <= max_assets:
        raise HTTPException(status_code=400, detail=f"云缓存适用于包含 1 到 {max_assets} 项素材的分享")


@app.post("/api/projects/{project_id}/shares", status_code=201)
async def create_share_link(
    project_id: int,
    payload: ShareCreate,
    principal: Auth,
) -> dict[str, Any]:
    return await _create_share_link(project_id, payload, principal)


@app.post("/api/projects/{project_id}/shares/folders", status_code=201)
async def create_folder_share_link(project_id: int, payload: FolderShareCreate, principal: Auth) -> dict[str, Any]:
    return await _create_share_link(project_id, payload, principal)


async def _create_share_link(project_id: int, payload: ShareCreate, principal: dict[str, Any]) -> dict[str, Any]:
    started = datetime.now(timezone.utc)
    _project_context(project_id, principal, MANAGE_ROLES)
    folders = list(dict.fromkeys(payload.folder_ids or []))
    scopes = [payload.asset_id is not None, payload.asset_ids is not None or bool(folders),
              payload.folder_id is not None, payload.smart_folder_id is not None]
    if sum(scopes) > 1:
        raise HTTPException(status_code=400, detail="请选择一种分享范围")
    options: dict[str, Any] = {}
    if payload.version_id is not None:
        if payload.asset_id is None or payload.can_view_versions:
            raise HTTPException(status_code=400, detail="仅能为单个素材指定一个交付版本")
        options["version_id"] = payload.version_id
    if payload.asset_ids is not None:
        ids = list(dict.fromkeys(payload.asset_ids))
        if state.workspaces.list_assets(project_id, asset_ids=ids, limit=1)["total"] != len(ids):
            raise HTTPException(status_code=409, detail="部分分享素材不属于当前项目")
        options.update(scope="selection", asset_ids=ids)
    if folders:
        placeholders = ",".join("?" for _ in folders)
        found = state.database.fetchone(
            f"SELECT COUNT(*) AS n FROM project_folders WHERE project_id = ? AND id IN ({placeholders})",
            [project_id, *folders],
        )
        if found["n"] != len(folders):
            raise HTTPException(status_code=404, detail="部分分享文件夹不存在或不属于当前项目")
        options.update(scope="folders", folder_ids=folders)
    elif payload.folder_id is not None:
        if not state.database.fetchone("SELECT 1 AS present FROM project_folders WHERE id = ? AND project_id = ?",
                                       (payload.folder_id, project_id)):
            raise HTTPException(status_code=404, detail="项目文件夹不存在")
        options.update(scope="folder", folder_id=payload.folder_id)
    elif payload.smart_folder_id is not None:
        if state.workspaces.smart_folder(project_id, payload.smart_folder_id) is None:
            raise HTTPException(status_code=404, detail="智能文件夹不存在")
        options.update(scope="smart", smart_folder_id=payload.smart_folder_id)
    if payload.visible_fields is not None:
        options["visible_fields"] = list(dict.fromkeys(payload.visible_fields))
    if payload.editable_fields:
        if not set(payload.editable_fields).issubset(options.get("visible_fields", ("description", "rating", "status"))):
            raise HTTPException(status_code=400, detail="允许编辑的字段也需要勾选为客户可见")
        options["editable_fields"] = list(dict.fromkeys(payload.editable_fields))
    options.update(layout=payload.layout, sort=payload.sort)
    branding = _workspace_branding()
    color = payload.brand_color if "brand_color" in payload.model_fields_set else branding["color"]
    if color != "#7c8cff":
        options["brand_color"] = color.lower()
    try:
        brand_logo = normalize_share_logo(payload.brand_logo)
        if not brand_logo and payload.use_default_logo:
            brand_logo = branding["logo"]
        origin = normalize_share_origin(payload.share_origin) if payload.share_origin else branding["share_origin"]
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if payload.stamp_digest:
        if not payload.file_watermark or payload.watermark_logo:
            raise HTTPException(422, "独立图片仅用于文件水印，不能与品牌标识同时使用")
        if payload.stamp_digest != stamp_digest(branding["stamp_image"]):
            raise HTTPException(409, "工作台水印图已变化，请刷新后重新确认")
        options["stamp_image"] = branding["stamp_image"]
    if payload.file_watermark:
        if not payload.watermark_text.strip() and not payload.watermark_logo and not payload.stamp_digest:
            raise HTTPException(status_code=400, detail="启用文件水印时请输入文字或选择品牌标识")
        options["file_watermark"] = True
        resolution = payload.watermark_resolution or branding["watermark_resolution"]
        if resolution != "auto":
            options["watermark_resolution"] = resolution
    if payload.cloud_quality:
        _validate_share_cache_config({"project_id": project_id, "asset_id": payload.asset_id,
                                      "can_view_versions": payload.can_view_versions, "options": options}, payload.cloud_quality)
        options["cloud_quality"] = payload.cloud_quality
        options["cloud_revision"] = secrets.token_hex(12)
    if payload.watermark_logo and not brand_logo:
        raise HTTPException(status_code=400, detail="请上传用于水印的品牌标识")
    if payload.watermark_logo or payload.watermark_position != "auto" or payload.watermark_scale != 55:
        options.update(watermark_logo=payload.watermark_logo, watermark_position=payload.watermark_position,
                       watermark_scale=payload.watermark_scale)
    if payload.access_code and len(payload.access_code) < 6:
        raise HTTPException(status_code=400, detail="访问码至少 6 位，留空则不启用访问码")
    expires_at = payload.expires_at
    if expires_at:
        try:
            parsed = share_expiry_utc(expires_at)
            if parsed is None or parsed <= datetime.now(timezone.utc):
                raise ValueError
            expires_at = parsed.isoformat()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="分享过期时间无效") from exc
    try:
        share, token = state.workspaces.create_share(
            project_id,
            payload.asset_id,
            payload.name,
            hash_password(payload.access_code) if payload.access_code else "",
            expires_at,
            payload.can_download,
            payload.can_comment,
            payload.can_view_versions,
            payload.watermark_text,
            payload.brand_name if "brand_name" in payload.model_fields_set else branding["name"],
            int(principal["user_id"]) if principal.get("user_id") is not None else None,
            options or None,
            brand_logo=brand_logo,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _audit(principal, "share.create", "share", str(share["id"]), {"project_id": project_id})
    result = {**share, "url": f"/share/{token}", "token": token, "file_watermark": payload.file_watermark}
    if payload.file_watermark and share_is_active(share):
        try:
            result["watermark_task_id"], _ = await _submit_watermark_batch(share["id"], principal)
        except Exception:
            logger.warning("文件水印任务未能加入队列，分享已创建")
            result["watermark_task_failed"] = True
    if origin:
        result["public_url"] = origin + result["url"]
        try:
            result["qr_image"] = share_qr_png(result["public_url"])
        except Exception:
            logger.warning("分享二维码生成失败，分享链接已创建")
    if payload.cloud_quality and share_is_active(share):
        try:
            task_id, _ = await state.tasks.submit_unique(
                "share_cloud_cache", {"share_id": share["id"], "revision": options["cloud_revision"]},
                priority=6, user_id=principal.get("user_id"),
            )
            result["cloud_task_id"] = task_id
        except Exception:
            logger.warning("云缓存任务未能加入队列，分享已创建")
            result["cloud_task_failed"] = True
    result["expires_in_ms"] = share_expires_in_ms(share["expires_at"])
    result["authorized_expires_in_ms"] = share_expires_in_ms(share["expires_at"], started)
    return result


@app.get("/api/settings/cloud-cache")
def cloud_cache_settings(principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    return state.tasks.share_cloud_cache.summary()


@app.post("/api/settings/cloud-cache/probe")
def check_cloud_cache(principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    cache = state.tasks.share_cloud_cache
    if not cache.configured:
        raise HTTPException(409, cache.setup_hint())
    try:
        result = cache.probe()
    except ValueError as exc:
        raise HTTPException(409, "正在检查对象存储，请稍后重试") from exc
    _audit(principal, "share.cloud.probe", "workspace", "cloud-cache", {"stage": result["stage"]})
    return result


@app.put("/api/settings/cloud-cache/limits")
def set_cloud_cache_limits(payload: ShareCacheLimits, principal: Auth) -> dict[str, int]:
    _require_admin(principal)
    if payload.max_object_bytes > payload.max_share_bytes:
        raise HTTPException(422, "单文件上限不能超过单分享上限")
    limits = payload.model_dump()
    state.database.set_setting("share_cache_limits", limits)
    _audit(principal, "share.cloud.limits", "workspace", "cloud-cache", limits)
    return limits


@app.get("/api/settings/cloud-cache/objects")
def cloud_cache_objects(
    principal: Auth, filter_state: Literal["all", "active", "idle", "pending"] = Query("all", alias="state"),
    q: str = Query("", max_length=200), limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    _require_admin(principal)
    cache = state.tasks.share_cloud_cache
    if not cache.configured:
        raise HTTPException(status_code=409, detail="尚未配置云缓存")
    return list_cloud_objects(cache, filter_state, q, limit, offset)


@app.delete("/api/settings/cloud-cache/objects/{object_id}")
def remove_cloud_cache_object(object_id: str, principal: Auth) -> dict[str, bool]:
    _require_admin(principal)
    cache = state.tasks.share_cloud_cache
    if not cache.configured:
        raise HTTPException(status_code=409, detail="尚未配置云缓存")
    try:
        delete_idle_object(cache, object_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    _audit(principal, "share.cloud.delete", "cloud-cache", object_id)
    return {"ok": True}


@app.put("/api/settings/cloud-cache")
def update_cloud_cache_settings(payload: ShareCacheRetention, principal: Auth, background: BackgroundTasks) -> dict[str, Any]:
    _require_admin(principal)
    state.database.set_setting("share_cache_idle_days", payload.idle_days)
    _audit(principal, "share.cloud.retention", "workspace", "cloud-cache", {"idle_days": payload.idle_days})
    background.add_task(state.tasks.share_cloud_cache.purge)
    return state.tasks.share_cloud_cache.summary()


def _managed_share(share_id: int, principal: dict[str, Any], *, require_active: bool = True) -> dict[str, Any]:
    share = state.workspaces.share(share_id)
    if not share:
        raise HTTPException(status_code=404, detail="分享不存在")
    _project_context(share["project_id"], principal, MANAGE_ROLES)
    if require_active and not share_is_active(share):
        raise HTTPException(status_code=409, detail="分享已关闭或已过期，请使用仍在生效的链接")
    return share


def _managed_watermark_share(share_id: int, principal: dict[str, Any]) -> dict[str, Any]:
    share = _managed_share(share_id, principal)
    share["options"] = state.workspaces.share_options(share_id)
    if not active_watermark_share(share):
        raise HTTPException(status_code=409, detail="分享已关闭、已过期或未启用文件水印")
    return share


async def _submit_watermark_batch(share_id: int, principal: dict[str, Any]) -> tuple[int, bool]:
    return await state.tasks.submit_unique(
        "share_watermark_batch", {"share_id": share_id}, priority=3, user_id=principal.get("user_id"),
    )


async def _share_request(request: Request, model):
    # A normal validation error can echo a pasted customer URL or access token.
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > 4096:
            raise HTTPException(413, "分享设置内容过长")
        data.extend(chunk)
    try:
        return model.model_validate_json(data)
    except ValueError:
        raise HTTPException(422, "请核对分享设置及必填项") from None


@app.get("/api/shares/{share_id}/ratings")
def get_share_ratings(share_id: int, principal: Auth, minimum: int = Query(0, ge=0, le=5),
                      maximum: int = Query(5, ge=0, le=5), offset: int = Query(0, ge=0),
                      limit: int = Query(20, ge=1, le=100), export: bool = False,
                      group_by: Literal["vote", "asset"] = "vote",
                      minimum_votes: int = Query(1, ge=1, le=50000),
                      minimum_average: float = Query(0, ge=0, le=5),
                      asset_id: int | None = Query(None, gt=0)):
    share = _managed_share(share_id, principal, require_active=False)
    if minimum > maximum:
        raise HTTPException(422, "最低评级不能高于最高评级")
    by_asset = group_by == "asset"
    if by_asset and (minimum or maximum != 5 or asset_id is not None):
        raise HTTPException(422, "素材汇总按全部有效票计算，请改用最低均分和票数筛选")
    if not by_asset and (minimum_average or minimum_votes != 1):
        raise HTTPException(422, "最低均分和票数仅适用于素材汇总")
    result = state.workspaces.share_ratings(share["project_id"], share_id, minimum, maximum,
                                           50000 if export else limit, 0 if export else offset,
                                           by_asset=by_asset, minimum_votes=minimum_votes,
                                           minimum_average=minimum_average, asset_id=asset_id)
    if not export:
        return result
    if result["total"] > len(result["items"]):
        raise HTTPException(413, "选片超过五万条，请缩小筛选范围后导出")
    from app.services.review_reports import selection_workbook
    return Response(selection_workbook(share["name"], result["items"], by_asset=by_asset),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="selection-{share_id}.xlsx"',
                             "Cache-Control": "no-store"})


@app.get("/api/shares/{share_id}/settings")
def read_share_settings(share_id: int, principal: Auth) -> dict[str, Any]:
    started = datetime.now(timezone.utc)
    share = _managed_share(share_id, principal, require_active=False)
    result = share_settings(state.workspaces, share["project_id"], share_id)
    result["authorized_expires_in_ms"] = share_expires_in_ms(share["expires_at"], started)
    return result


# A network check is independent of guest access. Only an expiring random
# challenge travels to the test device, never a guest token or a project id.
_delivery_probes: dict[str, tuple[int, float, bool]] = {}


class AccessProbe(BaseModel):
    origin: str = Field(max_length=350)


@app.post("/api/shares/{share_id}/probe")
async def start_delivery_probe(share_id: int, payload: AccessProbe, principal: Auth):
    _managed_share(share_id, principal)
    try:
        origin = normalize_share_origin(payload.origin)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    now = time.monotonic()
    while _delivery_probes and (len(_delivery_probes) >= 256 or next(iter(_delivery_probes.values()))[1] < now):
        _delivery_probes.pop(next(iter(_delivery_probes)))
    key = secrets.token_hex(24)
    code = hashlib.sha256(key.encode()).hexdigest()
    link = origin + "/access-check#probe=" + key
    qr = share_qr_png(link)
    _delivery_probes[code] = share_id, now + 180, False
    return {"id": code, "url": link, "qr": qr}


@app.post("/api/public/access-confirm")
async def confirm_delivery_probe(payload: Annotated[str, Body(embed=True, pattern="^[0-9a-f]{48}$")]):
    code = hashlib.sha256(payload.encode()).hexdigest()
    entry = _delivery_probes.get(code)
    if not entry or entry[1] <= time.monotonic():
        raise HTTPException(404, "检查已失效")
    _delivery_probes[code] = entry[0], entry[1], True
    return {"ok": True}


@app.get("/api/shares/{share_id}/probe/{code}")
async def delivery_probe(share_id: int, code: str, principal: Auth):
    _managed_share(share_id, principal)
    entry = _delivery_probes.get(code)
    if not entry or entry[0] != share_id or entry[1] <= time.monotonic():
        raise HTTPException(404, "检查已失效")
    return {"confirmed": entry[2]}


@app.get("/api/shares/{share_id}/preflight")
def delivery_preflight(share_id: int, principal: Auth, offset: int = Query(0, ge=0),
                       revision: str = Query("", max_length=64)):
    from app.services.watermark_delivery import delivery_page
    share = _managed_share(share_id, principal, require_active=False)
    info = share_settings(state.workspaces, share["project_id"], share_id)
    share["options"] = state.workspaces.share_options(share_id)
    if revision and info["revision"] != revision:
        raise HTTPException(409, "分享设置已改变，请重新检查")
    issues = []
    def note(level, text):
        issues.append({"level": level, "text": text})

    if not info["active"]:
        note("block", "链接已过期" if info["expired"] else "链接已关闭")
    elif not info["asset_count"]:
        note("block", "分享范围内没有素材")
    protected = info["file_watermark"]
    if not offset:
        if not info["access_code_required"]:
            note("warn", "未设置访问码")
        if not info["expires_at"]:
            note("warn", "未设置到期时间")
        if info["can_download"] and not protected:
            note("warn", "访客可以下载原件")
        if info["editable_fields"]:
            note("warn", "访客可以修改" + "、".join({"status":"状态", "description":"描述", "rating":"评分"}.get(k,k)
                                                for k in info["editable_fields"]))
        if info["can_view_versions"]:
            note("warn", "访客可查看历史版本")
        if info["cloud_quality"] and info["active"]:
            try:
                cloud = state.tasks.share_cloud_cache.progress(share_id)
                if not cloud["total"] or cloud["ready"] != cloud["total"]:
                    note("warn", "云端副本尚未全部就绪")
            except (ValueError, OSError, RuntimeError):
                note("warn", "暂时无法核对云端副本")
    ready = checked = 0
    following = None
    if info["active"]:
        assets, following = delivery_page(state.workspaces, settings, share, offset, 24)
        for asset in assets.values():
            versions = _shared_versions(asset, share)
            if not versions:
                note("block", asset["title"] + " · 交付版本不存在")
            for version in versions:
                checked += 1
                label = asset["title"] + " · V" + str(version["version_number"])
                try:
                    if not version["path"] or version["status"] == "missing":
                        raise ValueError
                    source = indexed_source_path(settings, version)
                    if not source.stat().st_size or not os.access(source, os.R_OK):
                        raise ValueError
                    if protected:
                        copy, _ = watermark_request(state.database, settings, share, version, source)
                        if not watermark_ready(copy):
                            note("block", label + " · 带水印副本未就绪")
                            continue
                    elif source.suffix.lower() in LAYOUT_EXTENSIONS:
                        if not office_pdf_path(settings, source).is_file():
                            note("warn", label + " · 尚无排版预览")
                            continue
                    elif version["kind"] in ("video", "audio"):
                        needs = needs_browser_proxy if version["kind"] == "video" else needs_browser_audio_proxy
                        if not usable_proxy(Path(version["proxy_path"] or "")) and needs(source):
                            note("warn", label + " · 需要先准备兼容预览")
                            continue
                    elif source.suffix.lower() in BROWSER_IMAGE_PREVIEW_EXTENSIONS:
                        _cached_thumbnail(state.database.get_file(version["file_id"]), 1600, kind="image")
                    elif source.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
                        from PIL import Image
                        with Image.open(source) as image:
                            image.verify()
                    elif version["kind"] not in {"image", "video", "audio"} and source.suffix.lower() != ".pdf":
                        note("warn", label + " · 特殊格式请在访客预览中确认")
                        continue
                    ready += 1
                except (OSError, RuntimeError, ValueError, SyntaxError, EOFError, subprocess.SubprocessError):
                    note("block", label + " · 原件离线、已变更或无法预览")
    final = share_settings(state.workspaces, share["project_id"], share_id)
    if any(final[k] != info[k] for k in ("active", "revision", "asset_count")):
        raise HTTPException(409, "分享已变化，请重新检查")
    return {"issues": issues, "checked": checked, "ready": ready, "next_offset": following,
            "revision": info["revision"], "protected": protected, "active": info["active"],
            "can_comment": info["can_comment"], "can_download": info["can_download"]}


@app.post("/api/shares/{share_id}/verify-link")
async def verify_existing_share(share_id: int, request: Request, principal: Auth) -> dict[str, Any]:
    share = _managed_share(share_id, principal)
    payload = await _share_request(request, ShareVerification)
    verify_share_link(state.database, share["project_id"], share_id, payload.token)
    try:
        origin = normalize_share_origin(payload.share_origin)
    except ValueError:
        raise HTTPException(400, "客户访问地址应为 HTTP 或 HTTPS 站点地址，可包含端口") from None
    url = f"{origin}/share/{payload.token}"
    try:
        qr = share_qr_png(url)
    except Exception:
        raise HTTPException(503, "二维码生成失败，请稍后重试") from None
    return {"ok": True, "public_url": url, "qr_image": qr}


@app.patch("/api/shares/{share_id}/settings")
async def edit_share_settings(share_id: int, request: Request, principal: Auth, background: BackgroundTasks) -> dict[str, Any]:
    started = datetime.now(timezone.utc)
    share = _managed_share(share_id, principal, require_active=False)
    payload = await _share_request(request, ShareSettingsPatch)
    changing, revision = change_share_settings(
        state.workspaces, share["project_id"], share_id, payload, state.tasks.share_cloud_cache.configured,
    )
    _audit(principal, "share.settings", "share", str(share_id),
           {"fields": sorted(payload.model_fields_set - {"revision"}), "watermark_changed": changing})
    result = share_settings(state.workspaces, share["project_id"], share_id)
    result["authorized_expires_in_ms"] = share_expires_in_ms(share["expires_at"], started)
    result.update(watermark_reprocessing=False, cloud_reprocessing=False)
    if changing and result["active"]:
        if result["file_watermark"]:
            try:
                await _submit_watermark_batch(share_id, principal)
                result["watermark_reprocessing"] = True
            except Exception:
                result["watermark_task_failed"] = True
        if revision:
            background.add_task(state.tasks.share_cloud_cache.purge, share_id)
            try:
                await state.tasks.submit_unique(
                    "share_cloud_cache", {"share_id": share_id, "revision": revision},
                    priority=6, user_id=principal.get("user_id"),
                )
                result["cloud_reprocessing"] = True
            except Exception:
                result["cloud_task_failed"] = True
    return result


@app.delete("/api/shares/{share_id}")
async def delete_existing_share(share_id: int, request: Request, principal: Auth, background: BackgroundTasks) -> dict[str, bool]:
    share = _managed_share(share_id, principal, require_active=False)
    payload = await _share_request(request, ShareRemoval)
    remove_share(state.database, share["project_id"], share_id, payload)
    background.add_task(cleanup_deleted_watermarks, state.database, settings, share_id)
    _audit(principal, "share.delete", "share", str(share_id), {"project_id": share["project_id"]})
    if state.tasks.share_cloud_cache.configured:
        background.add_task(state.tasks.share_cloud_cache.purge, share_id)
    return {"ok": True}


@app.get("/api/shares/{share_id}/watermarks")
def share_watermark_progress(share_id: int, principal: Auth) -> dict[str, Any]:
    share = _managed_watermark_share(share_id, principal)
    return watermark_progress(state.database, settings, share)


@app.post("/api/shares/{share_id}/watermarks", status_code=202)
async def refresh_share_watermarks(share_id: int, principal: Auth) -> dict[str, Any]:
    _managed_watermark_share(share_id, principal)
    task_id, existing = await _submit_watermark_batch(share_id, principal)
    _audit(principal, "share.watermarks.refresh", "share", str(share_id), {"task_id": task_id})
    return {"task_id": task_id, "existing": existing}


@app.get("/api/shares/{share_id}/cloud-cache")
def share_cloud_cache_progress(
    share_id: int, principal: Auth, details: bool = False, verify: bool = False,
) -> dict[str, Any]:
    _managed_share(share_id, principal)
    try:
        return state.tasks.share_cloud_cache.progress(share_id, details=details, verify=verify)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/shares/{share_id}/cloud-cache/versions/{version_id}/verify")
def verify_share_cloud_video(share_id: int, version_id: int, principal: Auth) -> dict[str, str]:
    _managed_share(share_id, principal)
    try:
        result = state.tasks.share_cloud_cache.verify_content(share_id, version_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _managed_share(share_id, principal)
    return {"result": result}


@app.post("/api/shares/{share_id}/cloud-cache/versions/{version_id}", status_code=202)
async def repair_share_cloud_video(share_id: int, version_id: int, principal: Auth) -> dict[str, Any]:
    _managed_share(share_id, principal)
    options = state.workspaces.share_options(share_id)
    try:
        report = state.tasks.share_cloud_cache.progress(share_id, details=True)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not any(item["version_id"] == version_id for item in report["videos"]):
        raise HTTPException(status_code=404, detail="该视频已不在交付范围内")
    if not share_is_active(state.workspaces.share(share_id)):
        raise HTTPException(status_code=409, detail="分享已关闭或已过期")
    task_id, existing = await state.tasks.submit_unique(
        "share_cloud_cache", {"share_id": share_id, "revision": options.get("cloud_revision", ""),
                              "repair_version": version_id},
        priority=6, user_id=principal.get("user_id"),
    )
    _audit(principal, "share.cloud.repair", "share", str(share_id), {"version_id": version_id})
    return {"task_id": task_id, "existing": existing}


@app.put("/api/shares/{share_id}/cloud-cache")
async def configure_share_cloud_cache(
    share_id: int, payload: ShareCloudUpdate, principal: Auth, background: BackgroundTasks,
) -> dict[str, Any]:
    share = _managed_share(share_id, principal, require_active=bool(payload.quality))
    share["options"] = state.workspaces.share_options(share_id)
    if payload.quality:
        _validate_share_cache_config(share, payload.quality)
    with state.database.transaction() as connection:
        row = connection.execute(
            """SELECT s.enabled, s.expires_at, so.options_json FROM share_links s
               LEFT JOIN share_options so ON so.share_id=s.id WHERE s.id=?""", (share_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="分享不存在")
        if payload.quality and not share_is_active(row):
            raise HTTPException(status_code=409, detail="分享已关闭或已过期")
        options = json.loads(row["options_json"] or "{}")
        previous = options.get("cloud_quality", "")
        if previous != payload.quality:
            options.update(cloud_quality=payload.quality, cloud_revision=secrets.token_hex(12))
            connection.execute(
                """INSERT INTO share_options(share_id, options_json) VALUES (?,?)
                   ON CONFLICT(share_id) DO UPDATE SET options_json=excluded.options_json""",
                (share_id, json.dumps(options)),
            )
            connection.execute("DELETE FROM cloud_cache_links WHERE share_id=?", (share_id,))
            connection.execute(
                "UPDATE share_video_cache SET expires_at=? WHERE share_id=?",
                (datetime.now(timezone.utc).isoformat(), share_id),
            )
    _audit(principal, "share.cloud.configure", "share", str(share_id), {"quality": payload.quality})
    if previous != payload.quality:
        background.add_task(state.tasks.share_cloud_cache.purge, share_id)
    if payload.quality:
        if not share_is_active(state.workspaces.share(share_id)):
            raise HTTPException(status_code=409, detail="分享已关闭或已过期")
        task_id, existing = await state.tasks.submit_unique(
            "share_cloud_cache", {"share_id": share_id, "revision": options.get("cloud_revision", "")},
            priority=6, user_id=principal.get("user_id"),
        )
        return {"quality": payload.quality, "task_id": task_id, "existing": existing}
    return {"quality": ""}


@app.post("/api/shares/{share_id}/cloud-cache", status_code=202)
async def refresh_share_cloud_cache(share_id: int, principal: Auth) -> dict[str, Any]:
    _managed_share(share_id, principal)
    options = state.workspaces.share_options(share_id)
    if not options.get("cloud_quality"):
        raise HTTPException(status_code=409, detail="此链接未启用视频云缓存")
    if not state.tasks.share_cloud_cache.configured:
        raise HTTPException(status_code=409, detail="管理员尚未配置对象存储")
    task_id, existing = await state.tasks.submit_unique(
        "share_cloud_cache", {"share_id": share_id, "revision": options.get("cloud_revision", "")},
        priority=6, user_id=principal.get("user_id"),
    )
    return {"task_id": task_id, "existing": existing}


@app.put("/api/shares/{share_id}/enabled")
def set_share_enabled(share_id: int, enabled: bool, principal: Auth, background: BackgroundTasks) -> dict[str, bool]:
    _managed_share(share_id, principal, require_active=False)
    try:
        state.workspaces.set_share_enabled(share_id, enabled)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _audit(principal, "share.enabled", "share", str(share_id), {"enabled": enabled})
    if not enabled and state.tasks.share_cloud_cache.configured:
        background.add_task(state.tasks.share_cloud_cache.purge, share_id)
    return {"ok": True}


def _check_guest_revision(request: Request, share: dict) -> None:
    expected = request.headers.get("X-Share-Permissions")
    if expected is not None and expected != share["options"].get("permission_revision", "initial"):
        raise HTTPException(409, "访客权限已变更，请刷新分享页面")


def _public_share_access(request: Request, token: str, access_code: str) -> dict[str, Any]:
    rate_key = _public_rate_key(request, token)
    retry_after = _rate_retry_after(
        PUBLIC_ACCESS_FAILURES,
        PUBLIC_RATE_LIMIT_LOCK,
        rate_key,
        10,
        900,
    )
    if retry_after:
        raise HTTPException(
            status_code=429,
            detail=f"访问码尝试次数过多，请在 {retry_after} 秒后重试",
            headers={"Retry-After": str(retry_after)},
        )
    try:
        share = _share_context(token, access_code)
    except HTTPException as exc:
        if exc.status_code == 401:
            _record_rate_attempt(
                PUBLIC_ACCESS_FAILURES,
                PUBLIC_RATE_LIMIT_LOCK,
                rate_key,
                10,
                900,
            )
        raise
    _clear_rate_attempts(PUBLIC_ACCESS_FAILURES, PUBLIC_RATE_LIMIT_LOCK, rate_key)
    _check_guest_revision(request, share)
    return share


@app.post("/api/public/shares/{token}")
async def public_share(token: str, payload: PublicShareAccess, request: Request, background: BackgroundTasks) -> dict[str, Any]:
    started = datetime.now(timezone.utc)
    share = _public_share_access(request, token, payload.access_code)
    protected = bool(share["options"].get("file_watermark"))
    limit = min(24, payload.limit) if protected else payload.limit
    scope = state.workspaces.share_asset_filters(share)
    personal = bool(payload.reviewer_key and "rating" in share["options"].get("editable_fields", []))
    if payload.pick and (not personal or payload.asset_id is not None):
        raise HTTPException(403, "当前链接未启用个人选片")
    if payload.loaded_ids and not payload.pick:
        raise HTTPException(400, "仅选片筛选支持跳过已加载素材")
    if personal and payload.asset_id is None:
        scope.update(reviewer_vote=(share["id"], _reviewer(share, payload.reviewer_key)),
                     pick=payload.pick, loaded_ids=payload.loaded_ids)
    offset = payload.offset
    if payload.asset_id is not None:
        if not state.workspaces.share_allows_asset(share, payload.asset_id):
            raise HTTPException(status_code=404, detail="分享素材不存在")
        scope["asset_ids"] = [payload.asset_id]
        offset = 0
        limit = 1
    page = state.workspaces.list_assets(
        share["project_id"], **scope, limit=limit, offset=offset, sort=share["options"].get("sort", "updated"),
    )
    total = page["total"]
    copies: list[tuple[int, str]] = []
    preparation = {}
    # Protected requests render a browser-compatible derivative, including
    # document conversion. Don't enqueue a competing unprotected proxy.
    if not protected:
        for item in page["items"]:
            asset = state.workspaces.asset_detail(item["id"])
            for version in _shared_versions(asset, share)[:24]:
                if not share_is_active(share):
                    raise HTTPException(status_code=404, detail="分享不存在、已关闭或已过期")
                preparation[version["id"]] = await _prepare_asset_preview(version, share.get("created_by"))
    assets = await asyncio.to_thread(lambda: [_public_asset_payload(item["id"], share, copies) for item in page["items"]])
    if not share_is_active(share):
        raise HTTPException(status_code=404, detail="分享不存在、已关闭或已过期")
    if payload.reviewer_key and "rating" in share["options"].get("editable_fields", []) and assets:
        ids = [asset["id"] for asset in assets]
        votes = state.database.fetchall(
            "SELECT asset_id,rating FROM reviewer_votes WHERE share_id=? AND reviewer=? AND asset_id IN ("
            + ",".join("?" for _ in ids) + ")", (share["id"], _reviewer(share, payload.reviewer_key), *ids))
        mine = {item["asset_id"]: item["rating"] for item in votes}
        for asset in assets:
            if "rating" in asset:
                asset["rating"] = mine.get(asset["id"], 0)
    for asset in assets:
        for version in asset["versions"]:
            version.update({key: value for key, value in preparation.get(version["id"], {}).items()
                            if key == "preview_status"})
            if version.get("preview_status"):
                version["media_url"] = ""
    if copies and not state.tasks.quiescing:
        background.add_task(_queue_watermarks, share, copies[:24])
    visible = share["options"].get("visible_fields")
    if visible is not None and "description" not in visible:
        share["project_description"] = ""
    return {
        "share": {
            key: share.get(key)
            for key in (
                "id", "name", "project_name", "project_description", "asset_id",
                "can_download", "can_comment", "can_view_versions", "watermark_text",
                "brand_name", "expires_at",
            )
        } | {
            "expires_in_ms": share_expires_in_ms(share["expires_at"]),
            "authorized_expires_in_ms": share_expires_in_ms(share["expires_at"], started),
            "file_watermark": protected,
            "brand_logo": state.workspaces.share_logo(share["id"]),
            "brand_color": share["options"].get("brand_color", "#7c8cff"),
            "version_locked": share["options"].get("version_id") is not None,
            "layout": share["options"].get("layout", "list"),
            "editable_fields": share["options"].get("editable_fields", []),
            "permission_revision": share["options"].get("permission_revision", "initial"),
            "watermark_revision": share["options"].get("watermark_revision", "initial"),
            "watermark_logo": share["options"].get("watermark_logo", False),
            "watermark_position": share["options"].get("watermark_position", "auto"),
            "watermark_scale": share["options"].get("watermark_scale", 55),
            "editable_statuses": [
                {"key": status["key"], "name": status["name"]}
                for status in state.workspaces.list_statuses(share["project_id"])
            ] if "status" in share["options"].get("editable_fields", []) else [],
        },
        "assets": assets,
        "pagination": {
            **({"pick_counts": page.get("pick_counts", [0] * 6)} if personal and payload.asset_id is None else {}),
            "total": total,
            "limit": limit,
            "offset": offset,
            "has_more": offset + len(assets) < total,
        },
    }


def _reviewer(share, key):
    return hashlib.sha256(f"{share['id']}:{key}".encode()).hexdigest() if key else ""


@app.patch("/api/public/shares/{token}/assets/{asset_id}")
def edit_public_asset(token: str, asset_id: int, payload: PublicAssetEdit, request: Request) -> dict[str, bool]:
    share = _public_share_access(request, token, payload.access_code)
    if not state.workspaces.share_allows_asset(share, asset_id):
        raise HTTPException(status_code=404, detail="分享素材不存在")
    changes = payload.model_dump(exclude={"access_code", "reviewer_key", "reviewer_name"}, exclude_none=True, exclude_unset=True)
    if not changes or not changes.keys() <= set(share["options"].get("editable_fields", [])):
        raise HTTPException(status_code=403, detail="该分享不允许编辑所选字段")
    rate_key = _public_rate_key(request, token)
    # A contact sheet can easily have hundreds of independent picks. Keep a
    # separate per-client, per-link budget only for single-field personal votes.
    personal_vote = bool(payload.reviewer_key) and changes.keys() == {"rating"}
    bucket, maximum, window = ((PUBLIC_RATING_ATTEMPTS, 60, 60) if personal_vote
                               else (PUBLIC_COMMENT_ATTEMPTS, 30, 3600))
    retry_after = _rate_retry_after(bucket, PUBLIC_RATE_LIMIT_LOCK, rate_key, maximum, window)
    if retry_after:
        raise HTTPException(status_code=429, detail=f"修改过于频繁，请在 {retry_after} 秒后重试",
                            headers={"Retry-After": str(retry_after)})
    _record_rate_attempt(bucket, PUBLIC_RATE_LIMIT_LOCK, rate_key, maximum, window)
    try:
        state.workspaces.edit_published_fields(share["project_id"], asset_id, changes, guest_share=share,
                                               reviewer=_reviewer(share, payload.reviewer_key),
                                               reviewer_name=payload.reviewer_name.strip())
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _audit({"username": "share-guest"}, "share.asset.edit", "asset", str(asset_id),
           {"share_id": share["id"], "fields": sorted(changes)})
    # A vote can remove the asset from a live filter. Re-evaluate the current
    # share without disclosing the private filter rules.
    if personal_vote and share["options"].get("scope") == "smart":
        return {"ok": True, "refresh": True}
    return {"ok": True}


@app.post("/api/public/shares/{token}/comments", status_code=201)
def public_share_comment(
    token: str,
    payload: PublicReviewComment,
    request: Request,
) -> dict[str, Any]:
    rate_key = _public_rate_key(request, token)
    retry_after = _rate_retry_after(
        PUBLIC_COMMENT_ATTEMPTS,
        PUBLIC_RATE_LIMIT_LOCK,
        rate_key,
        30,
        3600,
    )
    if retry_after:
        raise HTTPException(
            status_code=429,
            detail=f"外部评论提交过于频繁，请在 {retry_after} 秒后重试",
            headers={"Retry-After": str(retry_after)},
        )
    try:
        share = _share_context(token, payload.access_code)
        _check_guest_revision(request, share)
    except HTTPException as exc:
        if exc.status_code == 401:
            _record_rate_attempt(
                PUBLIC_ACCESS_FAILURES,
                PUBLIC_RATE_LIMIT_LOCK,
                rate_key,
                10,
                900,
            )
        raise
    if not share["can_comment"]:
        raise HTTPException(status_code=403, detail="该分享不允许评论")
    if (payload.x is None) != (payload.y is None):
        raise HTTPException(status_code=400, detail="画面锚点需要同时设置横向和纵向位置")
    if payload.time_end is not None and payload.time_start is not None and payload.time_end < payload.time_start:
        raise HTTPException(status_code=400, detail="结束时间不能早于开始时间")
    if not state.workspaces.share_allows_asset(share, payload.asset_id):
        raise HTTPException(status_code=404, detail="分享素材不存在")
    asset = state.workspaces.asset_detail(payload.asset_id)
    if not asset or int(asset["project_id"]) != int(share["project_id"]):
        raise HTTPException(status_code=404, detail="分享素材不存在")
    versions = {v["id"] for v in _shared_versions(asset, share)}
    version_id = payload.version_id if payload.version_id is not None else share["options"].get("version_id")
    if version_id is not None and version_id not in versions:
        raise HTTPException(status_code=404, detail="分享版本不存在")
    _record_rate_attempt(
        PUBLIC_COMMENT_ATTEMPTS,
        PUBLIC_RATE_LIMIT_LOCK,
        rate_key,
        30,
        3600,
    )
    try:
        return state.workspaces.add_comment(
            payload.asset_id,
            version_id,
            payload.body,
            "drawing" if payload.drawing else "range" if payload.time_end is not None else "point" if payload.time_start is not None or payload.x is not None else "text",
            payload.time_start,
            payload.time_end,
            payload.x,
            payload.y,
            [stroke.model_dump() for stroke in payload.drawing],
            "external",
            None,
            payload.guest_name,
            parent_id=payload.parent_id,
            guest_share=share,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/public/shares/{token}/comments/{comment_id}/attachments", status_code=201)
async def public_share_comment_attachment(
    token: str,
    comment_id: int,
    request: Request,
    x_share_access_code: Annotated[Optional[str], Header()] = None,
    x_filename: Annotated[Optional[str], Header()] = None,
) -> dict[str, Any]:
    rate_key = _public_rate_key(request, token)
    retry_after = _rate_retry_after(
        PUBLIC_ATTACHMENT_ATTEMPTS,
        PUBLIC_RATE_LIMIT_LOCK,
        rate_key,
        60,
        3600,
    )
    if retry_after:
        raise HTTPException(
            status_code=429,
            detail=f"附件上传过于频繁，请在 {retry_after} 秒后重试",
            headers={"Retry-After": str(retry_after)},
        )
    try:
        share = _share_context(token, str(x_share_access_code or "")[:120])
        _check_guest_revision(request, share)
    except HTTPException as exc:
        if exc.status_code == 401:
            _record_rate_attempt(
                PUBLIC_ACCESS_FAILURES,
                PUBLIC_RATE_LIMIT_LOCK,
                rate_key,
                10,
                900,
            )
        raise
    if not share["can_comment"]:
        raise HTTPException(status_code=403, detail="该分享不允许评论")
    comment = state.workspaces.comment(comment_id)
    if (
        not comment
        or comment.get("visibility") != "external"
        or comment.get("user_id") is not None
        or not str(comment.get("guest_name") or "").strip()
    ):
        raise HTTPException(status_code=404, detail="审阅意见不存在")
    if not state.workspaces.share_allows_asset(share, comment["asset_id"]):
        raise HTTPException(status_code=404, detail="审阅意见不存在")
    asset = state.workspaces.asset_detail(comment["asset_id"])
    if not asset or (comment["version_id"] and comment["version_id"] not in {v["id"] for v in _shared_versions(asset, share)}):
        raise HTTPException(status_code=404, detail="审阅意见不存在")
    _record_rate_attempt(
        PUBLIC_ATTACHMENT_ATTEMPTS,
        PUBLIC_RATE_LIMIT_LOCK,
        rate_key,
        60,
        3600,
    )
    return await _save_comment_attachment(request, comment_id, x_filename or "", guest_share=share)


@app.get("/api/notifications")
def list_notifications(
    principal: Auth,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=1000000),
) -> dict[str, Any]:
    user_id = _personal_user_id(principal)
    items = state.workspaces.list_notifications(user_id, limit, offset)
    return {"unread": state.workspaces.unread_notifications(user_id), "items": items}


@app.post("/api/notifications/read")
def read_notifications(
    principal: Auth,
    notification_id: Optional[int] = None,
) -> dict[str, bool]:
    state.workspaces.read_notifications(_personal_user_id(principal), notification_id)
    return {"ok": True}


def _workspace_media_entry(ticket: str):
    with WORKSPACE_TICKETS_LOCK:
        entry = state.workspace_tickets.get(ticket)
        if not entry or entry[3] <= time.monotonic():
            state.workspace_tickets.pop(ticket, None)
            entry = None
    if not entry:
        raise HTTPException(status_code=404, detail="媒体访问链接已失效")
    # 旧票据可能没有分享及版本标识。
    path = entry[0]
    attachment_comment_id = entry[10] if len(entry) > 10 else None
    share = None
    text_preview = len(entry) > 9 and entry[9]
    share_token = str(entry[5]) if len(entry) > 5 else ""
    if share_token:
        share = state.workspaces.share_by_token(share_token)
        asset_id = entry[6] if len(entry) > 6 else None
        if not share or not asset_id or not state.workspaces.share_allows_asset(share, asset_id):
            raise HTTPException(status_code=403, detail="分享已关闭、过期或素材已移出分享范围")
        if (entry[12] if len(entry) > 12 else "") != share["options"].get("watermark_revision", ""):
            raise HTTPException(status_code=403, detail="分享水印已更新，请刷新分享页面")
        if ((entry[13] if len(entry) > 13 else "") != share["options"].get("permission_revision", "")
                or (entry[4] and not share["can_download"])):
            raise HTTPException(status_code=403, detail="访客权限已变更，请刷新分享页面")
        if text_preview and share["options"].get("file_watermark"):
            raise HTTPException(status_code=403, detail="分享要求使用带水印的预览")
        version_id = entry[7] if len(entry) > 7 else None
        if version_id is not None and not state.workspaces.share_allows_version(share, asset_id, version_id):
            raise HTTPException(status_code=403, detail="分享的交付版本已更新或已移出审阅")
    if attachment_comment_id is not None:
        row = state.database.fetchone(
            """SELECT rc.asset_id, rc.version_id, rc.visibility FROM comment_attachments ca
               JOIN review_comments rc ON rc.id=ca.comment_id WHERE ca.comment_id=? AND ca.name=?""",
            (attachment_comment_id, Path(path).name),
        )
        if not row or (share and (row["asset_id"] != entry[6] or row["version_id"] != entry[7]
                                 or row["visibility"] != "external")):
            raise HTTPException(status_code=404, detail="评论附件已移除")
    return entry, share


@app.post("/api/workspace-media/{ticket}/comment-preview")
async def prepare_comment_video(ticket: str, retry: bool = False, audio_only: bool = False) -> dict[str, str]:
    entry, _ = _workspace_media_entry(ticket)
    comment_id = entry[10] if len(entry) > 10 else None
    if not comment_id or not entry[1].startswith("video/"):
        raise HTTPException(status_code=404, detail="评论视频不存在")
    source = Path(entry[0])
    try:
        revision = comment_video_revision(source)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="评论视频已移除")
    if (comment_video_cache(settings, source) / (revision + ".mp4")).is_file():
        return {"status": "ready", "url": f"/api/workspace-media/{ticket}?comment_preview=true"}
    if audio_only and await asyncio.to_thread(comment_is_audio_only, source, revision, entry[1]):
        return {"status": "audio_only"}
    latest = state.database.fetchone(
        """SELECT status FROM tasks WHERE type='comment_video_preview' AND json_extract(payload_json,'$.comment_id')=?
           AND json_extract(payload_json,'$.name')=? AND json_extract(payload_json,'$.revision')=?
           ORDER BY id DESC LIMIT 1""", (comment_id, source.name, revision),
    )
    if latest and latest["status"] in {"pending", "running"}:
        return {"status": "processing"}
    if latest and latest["status"] in {"failed", "cancelled"} and not retry:
        return {"status": "error"}
    await state.tasks.submit_unique("comment_video_preview", {
        "comment_id": comment_id, "name": source.name, "revision": revision,
    }, priority=5)
    return {"status": "processing"}


def _inspect_proxies(project_id, payload, uid, admin=False):
    from app.services import proxy_bundle
    try:
        items = proxy_bundle.inspect_batch(state.database, settings, project_id, payload.version_ids,
                                           payload.profile, uid, admin)
    except PermissionError as exc:
        raise HTTPException(403, "项目权限已变更") from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if isinstance(payload, ProxyBundleRequest) and [r.get("revision") for r in items] != payload.revisions:
        raise HTTPException(409, "剪辑代理已过期或尚未就绪，请重新检查")
    return items


@app.post("/api/projects/{project_id}/assets/proxies/inspect")
def inspect_project_proxies(project_id: int, payload: ProxyInspection, principal: Auth):
    _project_context(project_id, principal, EDIT_ROLES)
    return {"items": _inspect_proxies(project_id, payload, principal.get("user_id"), _is_admin(principal))}


@app.post("/api/projects/{project_id}/assets/proxies/download")
def prepare_proxy_bundle(project_id: int, payload: ProxyBundleRequest, principal: Auth):
    _project_context(project_id, principal, EDIT_ROLES)
    uid = principal.get("user_id")
    _inspect_proxies(project_id, payload, uid)
    ticket = "bundle." + secrets.token_urlsafe(32)
    with WORKSPACE_TICKETS_LOCK:
        now = time.monotonic()
        state.proxy_bundles = {k: v for k, v in state.proxy_bundles.items() if v[0] > now}
        if len(state.proxy_bundles) >= 64:
            raise HTTPException(429, "下载请求过多，请稍后重试")
        state.proxy_bundles[ticket] = (now + 90, project_id, payload, uid)
    _audit(principal, "project.proxy_bundle", "project", str(project_id),
           {"count": len(payload.version_ids), "profile": payload.profile})
    return {"url": "/api/workspace-media/" + ticket}


def _stream_editing_bundle(ticket):
    from fastapi.responses import StreamingResponse
    from app.services import proxy_bundle
    with WORKSPACE_TICKETS_LOCK:
        entry = state.proxy_bundles.pop(ticket, None)
    if not entry or entry[0] <= time.monotonic():
        raise HTTPException(404, "下载链接已失效，请重新获取")
    _, project_id, payload, uid = entry
    _inspect_proxies(project_id, payload, uid)
    revisions = dict(zip(payload.version_ids, payload.revisions, strict=True))
    return StreamingResponse(proxy_bundle.stream(state.database, settings, project_id, revisions, payload.profile, uid),
                             media_type="application/zip", headers={
                                 "Content-Disposition": f'attachment; filename="editing-proxies-{payload.profile}.zip"',
                                 "Cache-Control": "private, no-store",
                             })


_guest_page_slots = threading.BoundedSemaphore(2)


@app.get("/api/workspace-media/{ticket}/pages")
def guest_pdf_page(ticket: str, page: int | None = Query(None, ge=1, le=PAGE_LIMIT)):
    # Only decode the PDF already issued to this viewer. A protected archive
    # must always use its pre-stamped JPEGs, never a source document.
    entry, share = _workspace_media_entry(ticket)
    if (not share or entry[4] or entry[1] != "application/pdf" or not entry[7]
            or share["options"].get("file_watermark") or not share["can_view_versions"]):
        raise HTTPException(404, "此预览没有可对比的页面")
    path = Path(entry[0])
    if not _guest_page_slots.acquire(timeout=2):
        raise HTTPException(429, "文档正在生成，请稍后再试")
    headers = {"Cache-Control": "private, no-store"}
    try:
        stat = path.stat()
        if path.is_symlink() or not path.is_file() or stat.st_size > MAX_PDF_BYTES:
            raise ValueError("unavailable")
        if page is None:
            result = JSONResponse({"available": min(PAGE_LIMIT, page_count(path))}, headers=headers)
        else:
            with tempfile.TemporaryDirectory() as tmp:
                frame = Path(tmp) / "preview.jpg"
                render_page(path, page, frame)
                result = Response(frame.read_bytes(), media_type="image/jpeg", headers=headers)
        updated = path.stat()
        if (stat.st_ino, stat.st_size, stat.st_mtime_ns) != (updated.st_ino, updated.st_size, updated.st_mtime_ns):
            raise ValueError("changed")
        _workspace_media_entry(ticket)
        return result
    except (OSError, ValueError, RuntimeError) as exc:
        raise HTTPException(409, "该页无法读取，请检查原件或重新打开分享") from exc
    finally:
        _guest_page_slots.release()


@app.get("/api/workspace-media/{ticket}/waveform")
def workspace_waveform(ticket: str):
    entry, _ = _workspace_media_entry(ticket)
    if entry[4] or not entry[1].startswith("audio/"):
        raise HTTPException(404, "此预览没有音频波形")
    levels = audio_waveform.peaks(Path(entry[0]))
    _workspace_media_entry(ticket)  # Link permissions can change during decoding.
    return JSONResponse({"peaks": levels}, headers={"Cache-Control": "private, no-store"})


@app.get("/api/workspace-media/{ticket}")
def workspace_media(ticket: str, local: bool = False, comment_preview: bool = False, page: int = 1) -> Response:
    if ticket.startswith("bundle."):
        return _stream_editing_bundle(ticket)
    entry, share = _workspace_media_entry(ticket)
    path, mime_type, filename, _, download = entry[:5]
    object_key = entry[8] if len(entry) > 8 else ""
    text_preview = len(entry) > 9 and entry[9]
    if len(entry) > 11 and entry[11]:
        if not 1 <= page <= entry[11] or not Path(path).is_file():
            raise HTTPException(status_code=404, detail="该页预览不存在")
        with zipfile.ZipFile(path) as archive:
            return Response(archive.read(f"{page}.jpg"), media_type="image/jpeg")
    if comment_preview:
        if len(entry) <= 10 or not entry[10] or not mime_type.startswith("video/") or not Path(path).is_file():
            raise HTTPException(status_code=404, detail="评论视频不存在")
        source = Path(path)
        path = comment_video_cache(settings, source) / (comment_video_revision(source) + ".mp4")
        mime_type, filename = "video/mp4", Path(filename).stem + ".mp4"
    if share and object_key and not local:
        cloud_url = state.tasks.share_cloud_cache.signed_url(share["id"], object_key)
        if cloud_url:
            return RedirectResponse(cloud_url, status_code=307)
    if not Path(path).is_file():
        raise HTTPException(status_code=404, detail="媒体文件不存在")
    if text_preview:
        if Path(path).suffix.lower() == ".ts" and file_kind(".ts", Path(path)) != "document":
            raise HTTPException(status_code=409, detail="素材类型已改变，请重新扫描后刷新预览")
        preview = document_preview(Path(path))
        if preview.get("format") != "text":
            raise HTTPException(status_code=404, detail="文本预览已不可用")
        text = preview["sections"][0]["text"]
        if preview["truncated"]:
            text += "\n\n〔仅显示文件的开头部分〕"
        return Response(text, media_type="text/plain; charset=utf-8", headers={"Cache-Control": "no-store"})
    return FileResponse(
        path,
        media_type=mime_type,
        filename=filename,
        content_disposition_type="attachment" if download else "inline",
    )


@app.get("/api/libraries")
def list_libraries(principal: Auth) -> list[dict[str, Any]]:
    rows = state.database.list_libraries(include_discovery=_is_admin(principal))
    system = {mount_path(settings.upload_root), mount_path(settings.recycle_root)}
    visible = []
    for row in rows:
        if not _allowed_library(principal, int(row["id"])):
            continue
        row["is_system"] = mount_path(Path(row["path"])) in system
        task = row.get("last_discovery")
        if task:
            # Never surface file paths from exceptions or historical task logs in the picker.
            if "/" in task["error"] or "\\" in task["error"]:
                task["error"] = "扫描失败，请检查目录权限和挂载，或到任务中心查看详情"
            if "/" in task["message"] or "\\" in task["message"]:
                task["message"] = "部分内容无法读取，已保留旧索引" if task["incomplete"] else ""
        visible.append(row)
    return visible


@app.get("/api/libraries/folders")
def library_folders(principal: Auth, path: str = "", offset: int = 0, q: str = "") -> dict[str, Any]:
    """Browse only mounted library roots; members cannot inspect host directories."""
    _require_admin(principal)
    if offset < 0 or offset > 100000:
        raise HTTPException(status_code=400, detail="分页位置无效")
    term = q.strip().casefold()
    roots = []
    for configured_root in settings.scan_roots:
        root = mount_path(configured_root)
        try:
            if root.is_dir() and root.resolve() == root and root not in roots:
                roots.append(root)
        except (OSError, RuntimeError):
            continue
    if not path:
        configured = os.environ.get("NAS_AI_LIBRARY_LABEL", "").strip()
        if "/" in configured or "\\" in configured or not configured.isprintable() or configured in {".", ".."}:
            configured = ""
        folders = []
        for i, root in enumerate(roots):
            name = "资料文件夹" + (f" {i + 1}" if len(roots) > 1 else "")
            label = configured if root == mount_path(settings.scan_root) else ""
            friendly = label or (root.name if root.name != "library" else "") or name
            folders.append({"name": name, "path": str(root), "friendly_name": friendly,
                            "readable": os.access(root, os.R_OK | os.X_OK)})
        return {"path": "", "label": "可用资料文件夹", "parent": None, "next_offset": None, "folders": folders}
    current = _safe_library_path(path)
    root = next((root for root in roots if current.is_relative_to(root)), None)
    try:
        if root is None or current.resolve() != current:
            raise HTTPException(409, "文件夹已变化，请重新选择")
        children = []
        for child in current.iterdir():
            if term and term not in child.name.casefold():
                continue
            if child.name.startswith('.') or child.is_symlink() or not child.is_dir():
                continue
            resolved = child.resolve()
            if resolved == child and resolved.is_relative_to(root):
                children.append({"name": child.name, "path": str(resolved)})
        children.sort(key=lambda item: (item['name'].casefold(), item['name']))
    except (OSError, RuntimeError) as exc:
        raise HTTPException(403, "无法读取这个文件夹，请检查 NAS 目录权限") from exc
    page = children[offset:offset + 100]
    for child in page:
        child["readable"] = os.access(child["path"], os.R_OK | os.X_OK)
    return {"path": str(current), "label": "资料文件夹" if current == root else str(current.relative_to(root)),
            "parent": "" if current == root else str(current.parent), "folders": page,
            "next_offset": offset + 100 if len(children) > offset + 100 else None}


@app.post("/api/libraries", status_code=201)
def create_library(payload: LibraryCreate, principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    path = _safe_library_path(payload.path)
    if not payload.name.strip():
        raise HTTPException(400, "请填写资料来源名称")
    try:
        library = state.database.create_library(payload.name.strip(), str(path), require_disjoint=True)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, "无法读取这个文件夹，请检查 NAS 目录权限") from exc
    except (OSError, RuntimeError) as exc:
        raise HTTPException(409, "文件夹已变化，请重新选择") from exc
    state.watcher.refresh()
    _audit(principal, "library.create", "library", str(library["id"]), {"path": str(path)})
    return library


@app.delete("/api/libraries/{library_id}")
def delete_library(library_id: int, principal: Auth) -> dict[str, bool]:
    _require_admin(principal)
    library = _visible_library(library_id, principal)
    if Path(library["path"]) == settings.upload_root:
        raise HTTPException(status_code=409, detail="上传空间不能删除")
    # Serialize with project creation and file imports. One-time imports and
    # review attachments reference files even without a directory binding.
    with state.database.transaction() as conn:
        if conn.execute("SELECT 1 FROM project_nas_settings WHERE library_id=?", (library_id,)).fetchone():
            raise HTTPException(status_code=409, detail="请先解除项目与此资料来源的目录绑定")
        if conn.execute(
            """SELECT 1 FROM asset_versions av JOIN files f ON f.id=av.file_id WHERE f.library_id=?
               UNION ALL
               SELECT 1 FROM comment_attachments ca JOIN files f ON f.id=ca.file_id WHERE f.library_id=?
               LIMIT 1""", (library_id, library_id),
        ).fetchone():
            raise HTTPException(status_code=409, detail="项目素材或审阅附件仍在使用此资料来源，请先处理相关引用")
        if not conn.execute("DELETE FROM libraries WHERE id=?", (library_id,)).rowcount:
            raise HTTPException(status_code=404, detail="资料来源不存在")
    # Keep network I/O outside the write transaction and never remove vectors
    # on a rejected or rolled-back deletion.
    try:
        state.vectors.delete_library(library_id)
    except Exception as exc:
        logger.warning("删除媒体库 %s 的向量数据失败：%s", library_id, exc)
    state.watcher.refresh()
    _audit(principal, "library.delete", "library", str(library_id))
    return {"ok": True}


@app.post("/api/libraries/{library_id}/scan", status_code=202)
async def scan_library(library_id: int, principal: Auth) -> dict[str, int]:
    _require_admin(principal)
    _visible_library(library_id, principal)
    task_id = await state.tasks.submit(
        "scan_library", {"library_id": library_id}, priority=10, user_id=principal["user_id"]
    )
    _audit(principal, "library.scan", "library", str(library_id), {"task_id": task_id})
    return {"task_id": task_id}


@app.post("/api/libraries/{library_id}/discover", status_code=202)
async def discover_library(library_id: int, principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    _visible_library(library_id, principal)
    task_id, existing = await state.tasks.submit_unique(
        "scan_only", {"library_id": library_id}, priority=10, user_id=principal["user_id"]
    )
    result = {"task_id": task_id, "deduplicated": existing}
    _audit(principal, "library.discover", "library", str(library_id), result)
    return result


@app.get("/api/index/status")
def index_status(principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    memory = memory_runtime()
    # stages 与 caption_pending 复用 overview 已算结果，同一请求不再重复聚合
    stages = state.database.index_stage_summary()
    overview = _index_overview(stages=stages)
    return {
        "pending": state.database.pending_summary(),
        "stages": stages,
        "caption_upgrades": {
            "version": 4,
            "pending": overview["caption_pending"],
            "failures": overview["caption_failures"],
        },
        "policy": state.tasks.index_policy(),
        "scheduler": state.tasks.scheduler_status(),
        "caption_runtime": state.database.get_setting("caption_upgrade_runtime", {}),
        "active": overview["active"],
        "active_tasks": state.database.active_task_count(),
        "overview": overview,
        "multimodal": state.search.multimodal.status(_library_ids(principal)),
        "resources": {
            "available_memory_bytes": memory["available_bytes"],
            "minimum_memory_bytes": settings.min_available_memory_bytes,
            "background_memory_floor_bytes": settings.background_memory_floor_bytes,
            "free_swap_bytes": max(0, memory["swap_total_bytes"] - memory["swap_used_bytes"]),
            "minimum_free_swap_bytes": settings.min_free_swap_bytes,
            "index_workers": settings.index_workers or detect_hardware().plan.index_workers,
            "caption_upgrade_workers": settings.caption_upgrade_workers,
            "vision_concurrency": settings.vision_concurrency,
            "default_batch_size": settings.index_batch_size,
        },
    }


@app.post("/api/index/controller/report")
def update_index_controller(report: IndexControllerReport, principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    if report.state not in {"idle", "running", "recycling", "waiting", "complete", "degraded", "error"}:
        raise HTTPException(status_code=400, detail="不支持的调度器状态")
    values = {
        **report.model_dump(),
        "reported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    state.database.set_setting("index_controller_report", values)
    return values


@app.post("/api/index", status_code=202)
async def index_pending(principal: Auth, payload: Optional[IndexRequest] = None) -> dict[str, Any]:
    _require_admin(principal)
    options = payload or IndexRequest(limit=settings.index_batch_size)
    _validate_index_options(options.library_id, options.kind, options.order, principal)
    task_id, existing = await state.tasks.submit_unique(
        "index_pending",
        options.model_dump(),
        priority=5,
        user_id=principal["user_id"],
    )
    _audit(principal, "index.submit", "task", str(task_id), {**options.model_dump(), "existing": existing})
    return {"task_id": task_id, "existing": existing}


@app.post("/api/index/repair", status_code=202)
async def repair_index(principal: Auth, payload: Optional[CaptionUpgradeRequest] = None) -> dict[str, Any]:
    _require_admin(principal)
    options = payload or CaptionUpgradeRequest(limit=50)
    task_id, existing = await state.tasks.submit_unique(
        "repair_index",
        {"limit": options.limit, "source": "manual"},
        priority=7,
        user_id=principal["user_id"],
    )
    _audit(principal, "index.repair", "task", str(task_id), {"limit": options.limit, "existing": existing})
    return {"task_id": task_id, "existing": existing}


@app.put("/api/index/policy")
def update_index_policy(payload: IndexPolicyUpdate, principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    values = payload.model_dump()
    _validate_index_options(payload.library_id, payload.kind, payload.order, principal)
    policy = state.tasks.set_index_policy(values)
    _audit(principal, "index.policy", "settings", "index_policy", policy)
    return policy


@app.post("/api/reindex", status_code=202)
async def reindex_all(principal: Auth) -> dict[str, int]:
    _require_admin(principal)
    existing = state.database.active_task("reindex_all")
    if existing:
        return {"task_id": int(existing["id"])}
    active = state.database.active_index_task()
    if active:
        raise HTTPException(status_code=409, detail="已有索引任务运行，请等待完成后再全量重建")
    task_id, _ = await state.tasks.submit_unique(
        "reindex_all",
        {"order": "balanced"},
        priority=5,
        user_id=principal["user_id"],
    )
    return {"task_id": task_id}


@app.post("/api/vision/upgrade", status_code=202)
async def upgrade_vision_captions(payload: CaptionUpgradeRequest, principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    task_id, existing = await state.tasks.submit_unique(
        "upgrade_captions",
        {"limit": payload.limit},
        priority=3,
        user_id=principal["user_id"],
    )
    _audit(
        principal,
        "vision.upgrade",
        "task",
        str(task_id),
        {"limit": payload.limit, "existing": existing},
    )
    return {"task_id": task_id, "existing": existing}


@app.get("/api/tasks")
def list_tasks(principal: Auth, limit: int = Query(default=100, ge=1, le=500)) -> list[dict[str, Any]]:
    return state.database.list_tasks(limit, None if _is_admin(principal) else principal["user_id"])


@app.post("/api/tasks/{task_id}/cancel")
def cancel_task(task_id: int, principal: Auth) -> dict[str, bool]:
    task = state.database.get_task(task_id)
    if not task or (not _is_admin(principal) and task.get("user_id") != principal["user_id"]):
        raise HTTPException(status_code=404, detail="任务不存在")
    state.database.cancel_task(task_id)
    _audit(principal, "task.cancel", "task", str(task_id))
    return {"ok": True}


@app.post("/api/tasks/{task_id}/retry", status_code=202)
async def retry_task(task_id: int, principal: Auth) -> dict[str, int]:
    task = state.database.get_task(task_id)
    if not task or (not _is_admin(principal) and task.get("user_id") != principal["user_id"]):
        raise HTTPException(status_code=404, detail="任务不存在")
    if task["status"] not in {"failed", "cancelled"}:
        raise HTTPException(status_code=409, detail="只有失败或已取消的任务可以重试")
    if task["type"] in {"share_cloud_cache", "share_watermark_batch", "share_watermark"}:
        _managed_share(task["payload"].get("share_id"), principal)
    if task["type"] == "generate_look_preview" and _active_look_task(task["payload"]["version_id"]):
        raise HTTPException(status_code=409, detail="该版本正在生成 LUT 预览，请稍后重试")
    await state.tasks.retry(task_id)
    return {"task_id": task_id}


@app.get("/api/files")
def list_files(
    principal: Auth,
    kind: str = "",
    status: str = "",
    library_id: Optional[int] = None,
    date_from: str = "",
    date_to: str = "",
    min_size: Optional[int] = Query(default=None, ge=0),
    max_size: Optional[int] = Query(default=None, ge=0),
    favorite: bool = False,
    tag: str = "",
    sort: str = "newest",
    limit: int = Query(default=60, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    media: Annotated[MediaCriteria, Depends()] = None,
) -> dict[str, Any]:
    clauses: list[str] = []
    params: list[Any] = []
    if media:
        try:
            media.apply(clauses, params)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    if kind:
        clauses.append("kind = ?")
        params.append(kind)
    if status:
        clauses.append("status = ?")
        params.append(status)
    if library_id is not None:
        if not _allowed_library(principal, library_id):
            raise HTTPException(status_code=404, detail="媒体库不存在")
        clauses.append("library_id = ?")
        params.append(library_id)
    else:
        allowed = _library_ids(principal)
        if allowed is not None:
            if not allowed:
                return {"total": 0, "items": []}
            clauses.append(f"library_id IN ({','.join('?' for _ in allowed)})")
            params.extend(allowed)
    time_value = "COALESCE(NULLIF(captured_at, ''), datetime(mtime_ns / 1000000000.0, 'unixepoch'))"
    if date_from:
        clauses.append(f"{time_value} >= ?")
        params.append(date_from)
    if date_to:
        clauses.append(f"{time_value} < datetime(?, '+1 day')")
        params.append(date_to)
    if min_size is not None:
        clauses.append("size >= ?")
        params.append(min_size)
    if max_size is not None:
        clauses.append("size <= ?")
        params.append(max_size)
    personal_user_id: int | None = None
    if favorite or tag:
        personal_user_id = _personal_user_id(principal)
    if favorite:
        clauses.append("id IN (SELECT file_id FROM favorites WHERE user_id = ?)")
        params.append(personal_user_id)
    if tag:
        clauses.append(
            """id IN (SELECT ft.file_id FROM file_tags ft JOIN tags t ON t.id = ft.tag_id
               WHERE t.user_id = ? AND t.name = ? COLLATE NOCASE)"""
        )
        params.extend([personal_user_id, tag.strip()])
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    order = {
        "newest": f"{time_value} DESC, id DESC",
        "oldest": f"{time_value}, id",
        "largest": "size DESC, id",
        "name": "name COLLATE NOCASE, id",
    }.get(sort, f"{time_value} DESC, id DESC")
    total = state.database.fetchone(f"SELECT COUNT(*) AS count FROM files f{where}", params) or {"count": 0}
    rows = state.database.fetchall(
        f"SELECT * FROM files f{where} ORDER BY {order} LIMIT ? OFFSET ?",
        [*params, limit, offset],
    )
    items = [_public_file(row) for row in rows]
    _personalize_files(items, principal)
    return {"total": total["count"], "items": items}


@app.get("/api/project-media")
def project_media(
    principal: Auth,
    q: str = Query("", max_length=512),
    file_id: Optional[int] = Query(None, ge=1),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    """Stable, compact library pages for project and version pickers."""
    allowed = _library_ids(principal)
    if allowed == []:
        return {"items": [], "total": 0}
    clauses, params = ["f.status <> 'missing'"], []
    if allowed is not None:
        clauses.append(f"f.library_id IN ({','.join('?' for _ in allowed)})")
        params.extend(allowed)
    if file_id is not None:
        clauses.append("f.id=?")
        params.append(file_id)
    with state.database.connect() as connection:
        if query := q.strip():
            if "\0" in query:
                raise HTTPException(status_code=400, detail="文件搜索词包含无效字符")
            connection.create_function("media_fold", 1, _fold_picker_name, deterministic=True)
            # Keep unindexed file names searchable and quote the FTS phrase.
            # Trigram indices cannot resolve one- or two-character terms.
            params.extend([_fold_picker_name(query)] * 2)
            if len(query) >= 3:
                content = "f.id IN (SELECT rowid FROM files_fts WHERE files_fts MATCH ?)"
                params.append('{content caption} : "' + query.replace('"', '""') + '"')
            else:
                content = "(instr(lower(f.extracted_text), lower(?)) OR instr(lower(f.ai_caption), lower(?)) OR instr(lower(f.manual_caption), lower(?)))"
                params.extend([query] * 3)
            clauses.append(f"""(instr(media_fold(f.relative_path), ?) OR instr(media_fold(l.name), ?)
                OR (f.id NOT IN (SELECT file_id FROM excluded_project_files) AND {content}))""")
        source = "FROM files f JOIN libraries l ON l.id=f.library_id WHERE " + " AND ".join(clauses)
        connection.execute("BEGIN")
        total = connection.execute(f"SELECT COUNT(*) {source}", params).fetchone()[0]
        rows = connection.execute(
            f"""SELECT f.id, f.name, f.relative_path, f.size, f.kind, f.mime_type, f.mtime_ns, l.name AS library_name
                {source} ORDER BY f.mtime_ns DESC, f.id DESC LIMIT ? OFFSET ?""", [*params, limit, offset],
        ).fetchall()
    return {"items": [dict(row) for row in rows], "total": total}


@app.get("/api/timeline")
def timeline(
    principal: Auth,
    year: Optional[int] = Query(default=None, ge=1970, le=2200),
    month: Optional[int] = Query(default=None, ge=1, le=12),
    kind: str = "",
    limit: int = Query(default=120, ge=1, le=240),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    time_value = "COALESCE(NULLIF(captured_at, ''), datetime(mtime_ns / 1000000000.0, 'unixepoch'))"
    clauses: list[str] = []
    params: list[Any] = []
    if year is not None:
        clauses.append(f"CAST(strftime('%Y', {time_value}) AS INTEGER) = ?")
        params.append(year)
    if month is not None:
        clauses.append(f"CAST(strftime('%m', {time_value}) AS INTEGER) = ?")
        params.append(month)
    if kind:
        clauses.append("kind = ?")
        params.append(kind)
    allowed = _library_ids(principal)
    if allowed is not None:
        if not allowed:
            return {"total": 0, "years": [], "items": []}
        clauses.append(f"library_id IN ({','.join('?' for _ in allowed)})")
        params.extend(allowed)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    total = state.database.fetchone(f"SELECT COUNT(*) AS count FROM files{where}", params) or {"count": 0}
    rows = state.database.fetchall(
        f"SELECT *, date({time_value}) AS timeline_date FROM files{where} ORDER BY {time_value} DESC, id DESC LIMIT ? OFFSET ?",
        [*params, limit, offset],
    )
    years_where = " WHERE " + " AND ".join(
        clause for clause in clauses if not clause.startswith("CAST(strftime('%Y'") and not clause.startswith("CAST(strftime('%m'")
    ) if any(
        not clause.startswith("CAST(strftime('%Y'") and not clause.startswith("CAST(strftime('%m'") for clause in clauses
    ) else ""
    years_params: list[Any] = []
    if kind:
        years_params.append(kind)
    if allowed is not None:
        years_params.extend(allowed)
    years = state.database.fetchall(
        f"""SELECT CAST(strftime('%Y', {time_value}) AS INTEGER) AS year, COUNT(*) AS count
            FROM files{years_where} GROUP BY year HAVING year IS NOT NULL ORDER BY year DESC""",
        years_params,
    )
    items = []
    for row in rows:
        item = _public_file(row)
        item["timeline_date"] = row["timeline_date"]
        items.append(item)
    return {"total": total["count"], "years": years, "items": items}


@app.get("/api/organizer/duplicates")
def duplicates(principal: Auth, limit: int = Query(default=30, ge=1, le=100), offset: int = Query(default=0, ge=0)) -> dict[str, Any]:
    result = state.database.duplicate_groups(limit, offset, _library_ids(principal))
    groups = []
    for group in result["groups"]:
        def keeper_score(row: dict[str, Any]) -> tuple[Any, ...]:
            lowered = f"{row.get('name', '')} {row.get('relative_path', '')}".lower()
            copy_markers = ("副本", "拷贝", "copy", "(1)", "_1")
            return (
                -int(any(marker in lowered for marker in copy_markers)),
                int(bool(row.get("captured_at"))),
                int(row.get("width") or 0) * int(row.get("height") or 0),
                -len(str(row.get("relative_path") or "")),
                -int(row.get("mtime_ns") or 0),
            )
        keep_id = int(max(group["items"], key=keeper_score)["id"])
        groups.append({
            "size": group["size"],
            "member_count": group["member_count"],
            "reclaimable_bytes": group["reclaimable_bytes"],
            "recommended_keep_id": keep_id,
            "items": [{**_public_file(row), "recommended_keep": int(row["id"]) == keep_id} for row in group["items"]],
        })
    result["groups"] = groups
    return result


@app.get("/api/organizer/similar")
def similar(principal: Auth, limit: int = Query(default=30, ge=1, le=100), offset: int = Query(default=0, ge=0)) -> dict[str, Any]:
    result = state.database.similarity_groups(limit, offset, _library_ids(principal))
    result["groups"] = [
        {**group, "items": [{**_public_file(row), "distance": row["distance"]} for row in group["items"]]}
        for group in result["groups"]
    ]
    return result


@app.post("/api/organizer/analyze/{mode}", status_code=202)
async def analyze_organizer(mode: str, principal: Auth) -> dict[str, int]:
    _require_admin(principal)
    task_types = {"duplicates": "analyze_duplicates", "similar": "analyze_similar"}
    if mode not in task_types:
        raise HTTPException(status_code=404, detail="未知整理模式")
    task_type = task_types[mode]
    existing = state.database.fetchone(
        "SELECT id FROM tasks WHERE type = ? AND status IN ('pending', 'running') ORDER BY id DESC LIMIT 1",
        (task_type,),
    )
    if existing:
        return {"task_id": int(existing["id"])}
    task_id = await state.tasks.submit(task_type, {}, priority=2, user_id=principal["user_id"])
    _audit(principal, "organizer.analyze", "task", str(task_id), {"mode": mode})
    return {"task_id": task_id}


def _album_permission(
    principal: dict[str, Any],
    file_alias: str = "f",
) -> tuple[str, list[Any]]:
    allowed = _library_ids(principal)
    if allowed is None:
        return "", []
    if not allowed:
        return " AND 0", []
    return f" AND {file_alias}.library_id IN ({','.join('?' for _ in allowed)})", list(allowed)


@app.post("/api/places/analyze", status_code=202)
async def analyze_place_albums(principal: Auth) -> dict[str, int]:
    _require_admin(principal)
    task_id, _ = await state.tasks.submit_unique(
        "analyze_places", {}, priority=2, user_id=principal["user_id"]
    )
    _audit(principal, "places.analyze", "task", str(task_id))
    return {"task_id": task_id}


@app.get("/api/places")
def list_places(principal: Auth) -> dict[str, Any]:
    permission_sql, params = _album_permission(principal)
    rows = state.database.fetchall(
        """SELECT p.id, p.name, p.is_named, p.latitude, p.longitude, p.radius_m,
           COUNT(pf.file_id) AS file_count,
           (SELECT pf2.file_id FROM place_files pf2 JOIN files f2 ON f2.id = pf2.file_id
            WHERE pf2.place_id = p.id""" + permission_sql.replace("f.", "f2.") + """
            ORDER BY f2.mtime_ns DESC LIMIT 1) AS cover_file_id
           FROM places p JOIN place_files pf ON pf.place_id = p.id JOIN files f ON f.id = pf.file_id
           WHERE 1=1""" + permission_sql + """ GROUP BY p.id HAVING COUNT(pf.file_id) > 0
           ORDER BY file_count DESC, p.id""",
        [*params, *params],
    )
    return {"total": len(rows), "files": sum(int(row["file_count"]) for row in rows), "items": rows}


@app.get("/api/places/{place_id}")
def place_details(place_id: int, principal: Auth) -> dict[str, Any]:
    place = state.database.fetchone("SELECT * FROM places WHERE id = ?", (place_id,))
    if not place:
        raise HTTPException(status_code=404, detail="地点不存在")
    permission_sql, params = _album_permission(principal)
    files = state.database.fetchall(
        """SELECT f.*, pf.distance_m FROM place_files pf JOIN files f ON f.id = pf.file_id
           WHERE pf.place_id = ?""" + permission_sql + " ORDER BY f.mtime_ns DESC LIMIT 1000",
        [place_id, *params],
    )
    if not files:
        raise HTTPException(status_code=404, detail="地点不存在")
    return {"place": place, "files": [{**_public_file(row), "distance_m": row["distance_m"]} for row in files]}


@app.put("/api/places/{place_id}")
def rename_place(place_id: int, payload: AlbumUpdate, principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    if not state.database.fetchone("SELECT id FROM places WHERE id = ?", (place_id,)):
        raise HTTPException(status_code=404, detail="地点不存在")
    state.database.execute(
        "UPDATE places SET name = ?, is_named = 1, updated_at = ? WHERE id = ?",
        (payload.name.strip(), datetime.now(timezone.utc).isoformat(timespec="seconds"), place_id),
    )
    _audit(principal, "places.rename", "place", str(place_id), {"name": payload.name.strip()})
    return state.database.fetchone("SELECT * FROM places WHERE id = ?", (place_id,)) or {}


@app.post("/api/events/analyze", status_code=202)
async def analyze_event_albums(principal: Auth) -> dict[str, int]:
    _require_admin(principal)
    task_id, _ = await state.tasks.submit_unique(
        "analyze_events", {}, priority=2, user_id=principal["user_id"]
    )
    _audit(principal, "events.analyze", "task", str(task_id))
    return {"task_id": task_id}


@app.get("/api/events")
def list_events(
    principal: Auth,
    limit: int = Query(default=60, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    permission_sql, params = _album_permission(principal)
    rows = state.database.fetchall(
        """SELECT e.id, e.name, e.is_named, e.start_at, e.end_at, e.latitude, e.longitude,
           COUNT(ef.file_id) AS file_count,
           (SELECT ef2.file_id FROM event_files ef2 JOIN files f2 ON f2.id = ef2.file_id
            WHERE ef2.event_id = e.id""" + permission_sql.replace("f.", "f2.") + """
            ORDER BY f2.mtime_ns DESC LIMIT 1) AS cover_file_id
           FROM events e JOIN event_files ef ON ef.event_id = e.id JOIN files f ON f.id = ef.file_id
           WHERE e.hidden = 0""" + permission_sql + """ GROUP BY e.id HAVING COUNT(ef.file_id) > 0
           ORDER BY e.start_at DESC""",
        [*params, *params],
    )
    return {
        "total": len(rows),
        "files": sum(int(row["file_count"]) for row in rows),
        "items": rows[offset:offset + limit],
        "offset": offset,
        "has_more": offset + limit < len(rows),
    }


@app.get("/api/events/{event_id}")
def event_details(event_id: int, principal: Auth) -> dict[str, Any]:
    event = state.database.fetchone("SELECT * FROM events WHERE id = ?", (event_id,))
    if not event:
        raise HTTPException(status_code=404, detail="事件不存在")
    permission_sql, params = _album_permission(principal)
    files = state.database.fetchall(
        """SELECT f.* FROM event_files ef JOIN files f ON f.id = ef.file_id
           WHERE ef.event_id = ?""" + permission_sql + """
           ORDER BY COALESCE(f.captured_at, datetime(f.mtime_ns / 1000000000, 'unixepoch')), f.id LIMIT 2000""",
        [event_id, *params],
    )
    if not files:
        raise HTTPException(status_code=404, detail="事件不存在")
    return {"event": event, "files": [_public_file(row) for row in files]}


@app.put("/api/events/{event_id}")
def rename_event(event_id: int, payload: AlbumUpdate, principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    if not state.database.fetchone("SELECT id FROM events WHERE id = ?", (event_id,)):
        raise HTTPException(status_code=404, detail="事件不存在")
    state.database.execute(
        "UPDATE events SET name = ?, is_named = 1, updated_at = ? WHERE id = ?",
        (payload.name.strip(), datetime.now(timezone.utc).isoformat(timespec="seconds"), event_id),
    )
    _audit(principal, "events.rename", "event", str(event_id), {"name": payload.name.strip()})
    return state.database.fetchone("SELECT * FROM events WHERE id = ?", (event_id,)) or {}


def _refresh_event(connection: Any, event_id: int, now: str) -> None:
    row = connection.execute(
        """SELECT MIN(COALESCE(f.captured_at, datetime(f.mtime_ns / 1000000000, 'unixepoch'))) AS start_at,
           MAX(COALESCE(f.captured_at, datetime(f.mtime_ns / 1000000000, 'unixepoch'))) AS end_at,
           COUNT(*) AS count FROM event_files ef JOIN files f ON f.id = ef.file_id WHERE ef.event_id = ?""",
        (event_id,),
    ).fetchone()
    connection.execute(
        """UPDATE events SET start_at = COALESCE(?, start_at), end_at = COALESCE(?, end_at),
           file_count = ?, cover_file_id = COALESCE(cover_file_id, (
             SELECT f.id FROM event_files ef JOIN files f ON f.id = ef.file_id
             WHERE ef.event_id = ? ORDER BY COALESCE(f.width, 0) * COALESCE(f.height, 0) DESC LIMIT 1
           )), updated_at = ? WHERE id = ?""",
        (row["start_at"], row["end_at"], row["count"], event_id, now, event_id),
    )


@app.post("/api/events/merge")
def merge_events(payload: EventMerge, principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    source_ids = sorted({int(value) for value in payload.source_ids if int(value) != payload.target_id})
    if not source_ids or not state.database.fetchone("SELECT id FROM events WHERE id = ?", (payload.target_id,)):
        raise HTTPException(status_code=404, detail="事件不存在")
    placeholders = ",".join("?" for _ in source_ids)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with state.database.transaction() as connection:
        connection.execute(
            f"""INSERT OR IGNORE INTO event_files(event_id, file_id)
                SELECT ?, file_id FROM event_files WHERE event_id IN ({placeholders})""",
            [payload.target_id, *source_ids],
        )
        connection.execute("UPDATE events SET is_named = 1 WHERE id = ?", (payload.target_id,))
        connection.execute(f"DELETE FROM events WHERE id IN ({placeholders})", source_ids)
        _refresh_event(connection, payload.target_id, now)
    _audit(principal, "events.merge", "event", str(payload.target_id), {"sources": source_ids})
    return state.database.fetchone("SELECT * FROM events WHERE id = ?", (payload.target_id,)) or {}


@app.post("/api/events/{event_id}/split", status_code=201)
def split_event(event_id: int, payload: EventSplit, principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    file_ids = sorted({int(value) for value in payload.file_ids})
    placeholders = ",".join("?" for _ in file_ids)
    rows = state.database.fetchall(
        f"SELECT file_id FROM event_files WHERE event_id = ? AND file_id IN ({placeholders})",
        [event_id, *file_ids],
    )
    if len(rows) != len(file_ids):
        raise HTTPException(status_code=409, detail="选择的文件不属于该事件")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with state.database.transaction() as connection:
        cursor = connection.execute(
            """INSERT INTO events(event_key, name, is_named, start_at, end_at, file_count, cover_file_id, created_at, updated_at)
               VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?)""",
            (f"manual:{secrets.token_hex(12)}", payload.name.strip(), now, now, len(file_ids), file_ids[0], now, now),
        )
        new_id = int(cursor.lastrowid)
        connection.executemany(
            "INSERT INTO event_files(event_id, file_id) VALUES (?, ?)",
            [(new_id, file_id) for file_id in file_ids],
        )
        connection.execute(
            f"DELETE FROM event_files WHERE event_id = ? AND file_id IN ({placeholders})",
            [event_id, *file_ids],
        )
        connection.execute("UPDATE events SET is_named = 1 WHERE id = ?", (event_id,))
        _refresh_event(connection, new_id, now)
        _refresh_event(connection, event_id, now)
        connection.execute(
            "DELETE FROM events WHERE id = ? AND NOT EXISTS (SELECT 1 FROM event_files WHERE event_id = ?)",
            (event_id, event_id),
        )
    _audit(principal, "events.split", "event", str(event_id), {"new_id": new_id, "files": file_ids})
    return state.database.fetchone("SELECT * FROM events WHERE id = ?", (new_id,)) or {}


@app.put("/api/events/{event_id}/cover")
def update_event_cover(event_id: int, payload: CoverUpdate, principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    if not state.database.fetchone(
        "SELECT 1 AS value FROM event_files WHERE event_id = ? AND file_id = ?",
        (event_id, payload.item_id),
    ):
        raise HTTPException(status_code=409, detail="封面文件不属于该事件")
    state.database.execute(
        "UPDATE events SET cover_file_id = ?, is_named = 1, updated_at = ? WHERE id = ?",
        (payload.item_id, datetime.now(timezone.utc).isoformat(timespec="seconds"), event_id),
    )
    return {"cover_file_id": payload.item_id}


@app.delete("/api/events/{event_id}")
def hide_event(event_id: int, principal: Auth) -> dict[str, bool]:
    _require_admin(principal)
    state.database.execute(
        "UPDATE events SET hidden = 1, is_named = 1, updated_at = ? WHERE id = ?",
        (datetime.now(timezone.utc).isoformat(timespec="seconds"), event_id),
    )
    return {"ok": True}


@app.get("/api/recycle")
def list_recycle(principal: Auth, limit: int = Query(default=200, ge=1, le=500)) -> dict[str, Any]:
    _require_admin(principal)
    items = state.database.list_trash(limit)
    return {
        "total": len(items),
        "bytes": sum(int(item["size"]) for item in items),
        "items": items,
    }


@app.post("/api/recycle", status_code=201)
def recycle_duplicates(payload: RecycleRequest, principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    try:
        result = state.recycle.move_duplicates(payload.file_ids, _actor(principal))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (PermissionError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _audit(principal, "recycle.move", "trash", ",".join(map(str, result["items"])), result)
    return result


@app.post("/api/recycle/{item_id}/restore")
async def restore_recycle(item_id: int, principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    try:
        result = state.recycle.restore(item_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (FileExistsError, PermissionError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    task_id = await state.tasks.submit(
        "restore_file",
        {"library_id": result["library_id"], "path": result["path"]},
        priority=10,
        user_id=principal["user_id"],
    )
    _audit(principal, "recycle.restore", "trash", str(item_id), {**result, "task_id": task_id})
    return {**result, "task_id": task_id}


@app.delete("/api/recycle/{item_id}")
def purge_recycle(item_id: int, principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    try:
        result = state.recycle.purge(item_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    _audit(principal, "recycle.purge", "trash", str(item_id), result)
    return result


@app.get("/api/files/{file_id}")
def file_details(file_id: int, principal: Auth) -> dict[str, Any]:
    row = _visible_file(file_id, principal)
    result = _public_file(row)
    if row.get("kind") in {"audio", "video"}:
        result["manual_transcript"] = str(row.get("manual_transcript") or "")[:200000]
        result["extracted_text"] = str(row.get("extracted_text") or "")[:200000]
    result["chunks"] = state.database.fetchall(
        """SELECT chunk_index, content, start_offset, end_offset, start_time, end_time, source_label
           FROM content_chunks WHERE file_id = ? ORDER BY chunk_index LIMIT 100""",
        (file_id,),
    )
    if principal.get("user_id") is not None:
        user_id = int(principal["user_id"])
        result["favorite"] = state.database.is_favorite(user_id, file_id)
        result["tags"] = state.database.file_tag_names(user_id, file_id)
    else:
        result["favorite"] = False
        result["tags"] = []
    return result


def _moment_file(file_id: int, principal: dict[str, Any]) -> dict[str, Any]:
    row = _visible_file(file_id, principal)
    library = state.database.get_library(int(row["library_id"]))
    if not library or not library.get("enabled"):
        raise HTTPException(404, "媒体库未启用")
    if row["kind"] != "video":
        raise HTTPException(400, "只有视频可查看候选画面")
    return row


@app.get("/api/files/{file_id}/moments")
def video_moments(file_id: int, principal: Auth, q: str = Query(default="", max_length=500), refine: bool = False) -> dict[str, Any]:
    row = _moment_file(file_id, principal)
    if q.strip() and state.database.ai_excluded(file_id):
        raise HTTPException(409, "该素材已从 AI 索引和搜索中排除")
    try:
        result = state.video_moments.refine(row, q.strip()) if refine else state.video_moments.candidates(row, q.strip())
        result = dict(result)
        if q.strip():
            annotation = state.database.fetchone(
                'SELECT id,time,note,created_by FROM video_moment_annotations WHERE file_id=? AND query_key=? AND revision=?',
                (file_id, _moment_query_key(q), result.get('revision', '')))
            if annotation:
                result['unassisted_first_time'] = result['moments'][0]['time'] if result['moments'] else None
                result['moments'] = [{'time': annotation['time'], 'source_label':'人工确认画面',
                    'annotation_id': annotation['id'], 'note': annotation['note'], 'human_confirmed':True,
                    'can_unconfirm': _is_admin(principal) or (principal.get('user_id') is not None and annotation['created_by'] == principal.get('user_id'))}] + [
                    item for item in result['moments'] if abs(item['time']-annotation['time']) > .001]
                result['manual_confirmation'] = True
        return result
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(409, str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(503, "候选画面暂时无法搜索，请稍后重试") from exc
    except (TimeoutError, OSError) as exc:
        raise HTTPException(503, "画面细查繁忙，请稍后重试", headers={'Retry-After':'5'}) from exc


def _moment_query_key(query: str) -> str:
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', query).casefold())


@app.post('/api/files/{file_id}/moments/annotations', status_code=201)
def confirm_video_moment(file_id: int, payload: MomentAnnotationCreate, principal: Auth) -> dict[str, Any]:
    row = _moment_file(file_id, principal)
    query = payload.query.strip()
    if len(query) < 2:
        raise HTTPException(400, '请输入至少两个有效字符的画面描述')
    revision = f"{row['mtime_ns']}:{row['size']}"
    if payload.revision != revision:
        raise HTTPException(409, '素材版本已变化，请重新观看后确认')
    try:
        stamp = state.video_moments.valid_time(row, payload.time)
        state.video_moments.frame(row, stamp)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(409, str(exc)) from exc
    except (TimeoutError, OSError) as exc:
        raise HTTPException(503, '画面暂时无法核对，请稍后重试') from exc
    previous = state.database.fetchone('SELECT created_by FROM video_moment_annotations WHERE file_id=? AND query_key=? AND revision=?', (file_id, _moment_query_key(query), revision))
    if previous and not _is_admin(principal) and previous['created_by'] != principal.get('user_id'):
        raise HTTPException(403, '只能修改自己的画面确认记录')
    state.database.execute(
        """INSERT INTO video_moment_annotations(file_id,query_key,query,time,revision,note,created_by,created_at)
           VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(file_id,query_key,revision) DO UPDATE SET
           time=excluded.time,note=excluded.note,created_by=excluded.created_by,created_at=excluded.created_at""",
        (file_id, _moment_query_key(query), query, stamp, revision, payload.note.strip(), principal.get('user_id'),
         datetime.now(timezone.utc).isoformat(timespec='seconds')))
    _audit(principal, 'video.moment.confirm', 'file', str(file_id), {'time':stamp, 'revision':revision})
    return {'time':stamp, 'revision':revision, 'human_confirmed':True}


@app.delete('/api/files/{file_id}/moments/annotations/{annotation_id}')
def delete_video_moment_annotation(file_id: int, annotation_id: int, principal: Auth) -> dict[str, bool]:
    _moment_file(file_id, principal)
    annotation = state.database.fetchone('SELECT * FROM video_moment_annotations WHERE id=? AND file_id=?', (annotation_id, file_id))
    if not annotation:
        raise HTTPException(404, '画面确认记录不存在')
    if not _is_admin(principal) and annotation['created_by'] != principal.get('user_id'):
        raise HTTPException(403, '只能撤销自己的画面确认记录')
    state.database.execute('DELETE FROM video_moment_annotations WHERE id=?', (annotation_id,))
    _audit(principal, 'video.moment.unconfirm', 'file', str(file_id))
    return {'deleted':True}


@app.get("/api/files/{file_id}/frame")
def video_frame(file_id: int, principal: Auth, time: float = Query(ge=0), revision: str = Query(default="", max_length=80)) -> Response:
    row = _moment_file(file_id, principal)
    if revision and revision != f"{row['mtime_ns']}:{row['size']}":
        raise HTTPException(409, "素材版本已变化，请重新打开视频")
    try:
        data = state.video_moments.frame(row, time)
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(409, str(exc)) from exc
    except (TimeoutError, OSError) as exc:
        raise HTTPException(503, "画面读取繁忙，请稍后重试") from exc


@app.get("/api/files/{file_id}/similar")
def similar_files(
    file_id: int,
    principal: Auth,
    kind: str = "",
    limit: int = Query(default=20, ge=1, le=60),
) -> dict[str, Any]:
    _visible_file(file_id, principal)
    result = state.search.similar(file_id, kind, limit, _library_ids(principal))
    _personalize_files(result["results"], principal)
    return result


@app.post("/api/files/{file_id}/reindex", status_code=202)
async def reindex_file(file_id: int, principal: Auth) -> dict[str, Any]:
    _visible_file(file_id, principal)
    if state.database.ai_excluded(file_id):
        raise HTTPException(status_code=409, detail="所属项目已排除 AI 索引")
    state.database.reset_file_retry(file_id, pending=True)
    # 按文件去重：同一文件的排队/进行中的重索引任务直接复用，避免重复提交堆积重资源任务
    task_id, existing = await state.tasks.submit_unique_file(
        "index_files", file_id, {"file_ids": [file_id]}, priority=8, user_id=principal["user_id"]
    )
    return {"task_id": task_id, "existing": existing}


@app.put("/api/files/{file_id}/caption", status_code=202)
async def update_file_caption(file_id: int, payload: CaptionUpdate, principal: Auth) -> dict[str, Any]:
    _visible_file(file_id, principal)
    state.database.set_manual_caption(file_id, payload.caption)
    # 手动描述变更触发的重建与重索引同属 index_files，按同一文件去重合并
    task_id, existing = await state.tasks.submit_unique_file(
        "index_files", file_id, {"file_ids": [file_id], "source": "manual_caption"}, priority=9,
        user_id=principal.get("user_id"),
    )
    _audit(principal, "file.caption", "file", str(file_id), {"manual": bool(payload.caption.strip())})
    return {"task_id": task_id, "existing": existing, "manual": bool(payload.caption.strip())}


@app.put("/api/files/{file_id}/transcript", status_code=202)
async def update_file_transcript(file_id: int, payload: TranscriptUpdate, principal: Auth) -> dict[str, Any]:
    file = _visible_file(file_id, principal)
    if file["kind"] not in {"audio", "video"}:
        raise HTTPException(status_code=400, detail="只有音频和视频支持人工转写")
    state.database.set_manual_transcript(file_id, payload.transcript)
    task_id, existing = await state.tasks.submit_unique_file(
        "index_files", file_id, {"file_ids": [file_id], "source": "manual_transcript"}, priority=9,
        user_id=principal.get("user_id"),
    )
    _audit(principal, "file.transcript", "file", str(file_id), {"manual": bool(payload.transcript.strip())})
    return {"task_id": task_id, "existing": existing, "manual": bool(payload.transcript.strip())}


@app.post("/api/files/{file_id}/feedback")
def update_file_feedback(file_id: int, payload: FeedbackUpdate, principal: Auth) -> dict[str, bool]:
    _visible_file(file_id, principal)
    if payload.verdict not in {"relevant", "irrelevant", "caption_wrong"}:
        raise HTTPException(status_code=400, detail="不支持的反馈类型")
    state.database.save_feedback(
        principal.get("user_id"), file_id, payload.query, payload.verdict, payload.note
    )
    _audit(principal, "search.feedback", "file", str(file_id), {"verdict": payload.verdict})
    return {"ok": True}


@app.put("/api/files/{file_id}/favorite")
def update_favorite(file_id: int, enabled: bool, principal: Auth) -> dict[str, bool]:
    _visible_file(file_id, principal)
    user_id = _personal_user_id(principal)
    state.database.set_favorite(user_id, file_id, enabled)
    return {"favorite": enabled}


@app.put("/api/files/{file_id}/tags")
def update_file_tags(file_id: int, payload: TagsUpdate, principal: Auth) -> dict[str, Any]:
    _visible_file(file_id, principal)
    user_id = _personal_user_id(principal)
    tags = state.database.set_file_tags(user_id, file_id, payload.tags)
    return {"tags": tags}


@app.get("/api/tags")
def list_tags(principal: Auth) -> list[dict[str, Any]]:
    return state.database.list_tags(_personal_user_id(principal))


@app.get("/api/smart-albums")
def list_smart_albums(principal: Auth) -> list[dict[str, Any]]:
    return state.database.list_smart_albums(_personal_user_id(principal))


def _album_criteria(filters, principal, kind):
    try:
        media = SearchMediaCriteria.model_validate(filters)
        media.apply([], [])
    except ValueError as exc:
        raise HTTPException(400, "请检查格式、方向、分辨率、时长和大小筛选") from exc
    _project_rule_sql(filters.get("project_id"), media.project_rules)
    source = filters.get("source_id")
    page = filters.get("source_page")
    if source is not None or page is not None:
        if (type(source) is not int or not 0 < source < 2**63 or filters.get("scene") or
                kind not in ("", "image", "video", "audio", "document")):
            raise HTTPException(400, "相似素材条件无效")
        row = _visible_file(source, principal)
        if (row["status"] == "missing" or not _visible_library(row["library_id"], principal)["enabled"]
                or state.database.ai_excluded(source)):
            raise HTTPException(409, "参考素材不可用于检索")
        if page is not None and (type(page) is not int or not 1 <= page <= PAGE_LIMIT or
                                 not supports_pages(row) or kind == "audio"):
            raise HTTPException(400, "参考页无效")
    return media


def _validate_album(payload: SmartAlbumCreate, principal: Auth) -> None:
    if not payload.name.strip():
        raise HTTPException(400, "请输入相册名称")
    if payload.kind not in INDEX_KINDS:
        raise HTTPException(status_code=400, detail="不支持的文件类型")
    filters = payload.filters
    for key in ("scene", "favorite"):
        if key in filters and type(filters[key]) is not bool:
            raise HTTPException(400, "请检查画面检索和收藏条件")
    for key in ("tag", "date_from", "date_to"):
        if key in filters and not isinstance(filters[key], str):
            raise HTTPException(400, "请检查标签和日期条件")
    if "tag" in filters:
        filters["tag"] = filters["tag"].strip()
    for key in ("date_from", "date_to"):
        if filters.get(key):
            try:
                filters[key] = datetime.strptime(filters[key], "%Y-%m-%d").date().isoformat()
            except ValueError:
                raise HTTPException(400, "请检查日期条件") from None
    if filters.get("date_from") and filters.get("date_to") and filters["date_from"] > filters["date_to"]:
        raise HTTPException(400, "开始日期不能晚于结束日期")
    for key in ("project_id", "library_id", "person_id", "place_id", "event_id"):
        value = filters.get(key)
        if value is not None and (type(value) is not int or not 0 < value < 2**63):
            raise HTTPException(400, "请检查筛选范围")
    _search_project(filters.get("project_id"), principal)
    if filters.get("library_id") is not None:
        _visible_library(filters["library_id"], principal)
    _minimum_match(filters.get("min_score", 0))
    media = _album_criteria(filters, principal, payload.kind)
    if filters.get("scene") and payload.kind not in ("", "image", "video", "document"):
        raise HTTPException(400, "画面检索仅支持图片、视频和文档")
    if not payload.query.strip() and not filters.get("source_id"):
        if filters.get("scene"):
            raise HTTPException(400, "请输入画面描述")
        clauses: list[str] = []
        media.apply(clauses, [])
        if not (clauses or payload.kind or any(filters.get(k) for k in (
                "project_id", "library_id", "person_id", "place_id", "event_id",
                "favorite", "tag", "date_from", "date_to"))):
            raise HTTPException(400, "请设置至少一个筛选条件或输入关键词")


@app.post("/api/smart-albums", status_code=201)
def create_smart_album(payload: SmartAlbumCreate, principal: Auth) -> dict[str, Any]:
    _validate_album(payload, principal)
    return state.database.create_smart_album(
        _personal_user_id(principal),
        payload.name,
        payload.query,
        payload.kind,
        payload.filters,
    )


@app.put("/api/smart-albums/{album_id}")
def update_smart_album(album_id: int, payload: SmartAlbumUpdate, principal: Auth) -> dict[str, Any]:
    user_id = _personal_user_id(principal)
    if not state.database.get_smart_album(album_id, user_id):
        raise HTTPException(404, "智能相册不存在")
    _validate_album(payload, principal)
    result = state.database.update_smart_album(album_id, user_id, payload.expected_updated_at,
                                               payload.name, payload.query, payload.kind, payload.filters)
    if not result:
        raise HTTPException(409, "相册已经修改或删除，请重新打开，或另存为新相册")
    return result


@app.get("/api/smart-albums/{album_id}/items")
def smart_album_items(
    album_id: int,
    principal: Auth,
    limit: int = Query(default=40, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=2**31-1),
) -> dict[str, Any]:
    album = state.database.get_smart_album(album_id, _personal_user_id(principal))
    if not album:
        raise HTTPException(status_code=404, detail="智能相册不存在")
    filters = album.get("filters") or {}
    if offset > 1000 and (filters.get("source_id") or album["query"].strip() or filters.get("scene")):
        raise HTTPException(422, "检索结果过多，请缩小范围")
    common = dict(
        principal=principal, kind=str(album["kind"]), media=_album_criteria(filters, principal, album["kind"]),
        limit=limit, offset=offset, library_id=filters.get("library_id"), project_id=filters.get("project_id"),
        date_from=str(filters.get("date_from") or ""), date_to=str(filters.get("date_to") or ""),
        person_id=filters.get("person_id"), place_id=filters.get("place_id"), event_id=filters.get("event_id"),
        favorite=bool(filters.get("favorite")), tag=str(filters.get("tag") or ""),
        min_score=_minimum_match(filters.get("min_score", 0)),
    )
    if filters.get("source_id") is not None:
        result = visual_similar(file_id=filters["source_id"], page=filters.get("source_page"),
                                **{**common, "kind": album["kind"] or "visual"})
    else:
        result = search(q=str(album["query"]), precise=False, scene=bool(filters.get("scene")), **common)
    result["album"] = album
    return result


@app.delete("/api/smart-albums/{album_id}")
def delete_smart_album(album_id: int, principal: Auth) -> dict[str, bool]:
    state.database.delete_smart_album(album_id, _personal_user_id(principal))
    return {"ok": True}


@app.get("/api/files/{file_id}/content")
def file_content(file_id: int, principal: Auth) -> FileResponse:
    row = _visible_file(file_id, principal)
    if not Path(row["path"]).is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    disposition = "attachment" if _is_active_content(row["mime_type"]) else "inline"
    return FileResponse(
        row["path"],
        media_type=row["mime_type"],
        filename=row["name"],
        content_disposition_type=disposition,
    )


@app.post("/api/files/{file_id}/ticket")
async def media_ticket(file_id: int, principal: Auth, include_document_preview: bool = False,
                       prepare_media_preview: bool = False) -> dict[str, Any]:
    row = _visible_file(file_id, principal)
    if not Path(row["path"]).is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    now = time.monotonic()
    ticket = secrets.token_urlsafe(32)
    with MEDIA_TICKETS_LOCK:
        state.media_tickets = {key: value for key, value in state.media_tickets.items() if value[1] > now}
        if len(state.media_tickets) >= 2048:
            state.media_tickets.pop(min(state.media_tickets, key=lambda key: state.media_tickets[key][1]), None)
        state.media_tickets[ticket] = (file_id, now + 3600)
    result: dict[str, Any] = {"url": f"/api/media/{ticket}", "expires_in": 3600}
    if include_document_preview and supports_pages(row):
        result["page_preview"] = True
    if Path(row["path"]).suffix.lower() in BROWSER_IMAGE_PREVIEW_EXTENSIONS:
        try:
            preview = await asyncio.to_thread(_cached_thumbnail, row, 1600, kind="image")
            result["preview_url"] = _workspace_ticket(str(preview), "image/jpeg", Path(row["name"]).stem + ".jpg")
        except (OSError, RuntimeError, ValueError, SyntaxError, EOFError, subprocess.SubprocessError):
            result["preview_unavailable"] = True
    elif prepare_media_preview and row["kind"] in {"video", "audio"}:
        if row["kind"] == "video":
            result["playback_revision"] = _playback_revision(row)
        preparation = await _prepare_asset_preview({"file_id": file_id, "kind": row["kind"]}, principal.get("user_id"))
        live_preview.offer(preparation, row, principal)
        if cached := preparation.get("library_proxy"):
            mime = "video/mp4" if row["kind"] == "video" else "audio/mp4"
            result["preview_url"] = _workspace_ticket(cached, mime, Path(row["name"]).stem + Path(cached).suffix)
        else:
            result.update(preparation)
    elif include_document_preview and supports_document_preview(Path(row["path"]), row["kind"]):
        result["document_preview"] = document_preview(Path(row["path"]))
        if Path(row["path"]).suffix.lower() in LAYOUT_EXTENSIONS:
            preparation = await _prepare_asset_preview({"id": None, "file_id": file_id, "kind": row["kind"]},
                                                       principal.get("user_id"))
            if preparation.get("office_pdf"):
                result["preview_url"] = _workspace_ticket(preparation["office_pdf"], "application/pdf",
                                                          Path(row["name"]).stem + ".pdf")
                result["preview_format"] = "pdf"
            else:
                result.update(preparation)
    return result


@app.get("/api/live-preview/{ticket}")
async def live_video(ticket: str):
    file_id, size, mtime, principal, version_id = live_preview.claim(ticket)
    if principal["user_id"] is not None:
        user = state.database.get_user(principal["user_id"])
        if not user or not user["enabled"]:
            raise HTTPException(403, "当前账号不可用")
        principal = dict(principal, role=user["role"], library_ids=user["library_ids"])
    elif principal["auth_type"] == "local" and state.database.user_count():
        raise HTTPException(403, "请登录")
    if version_id:
        version, _, _ = _version_context(version_id, principal)
        if version.get("file_id") != file_id:
            raise HTTPException(409, "版本已变化")
        file = state.database.get_file(file_id)
    else:
        file = _visible_file(file_id, principal)
    if not file or (file["size"], file["mtime_ns"]) != (size, mtime) or file["status"] == "missing":
        raise HTTPException(409, "原片已变化")
    try:
        path = indexed_source_path(settings, file)
    except (ValueError, OSError) as exc:
        raise HTTPException(409, "请重新扫描素材") from exc
    return await live_preview.stream(path)


def _ticketed_file(ticket: str):
    with MEDIA_TICKETS_LOCK:
        entry = state.media_tickets.get(ticket)
        if not entry or entry[1] <= time.monotonic():
            state.media_tickets.pop(ticket, None)
            entry = None
    if not entry:
        raise HTTPException(status_code=404, detail="媒体访问链接已失效")
    row = state.database.get_file(entry[0])
    if not row or not Path(row["path"]).is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    return row


@app.get("/api/media/{ticket}/waveform")
def media_waveform(ticket: str):
    row = _ticketed_file(ticket)
    if row["kind"] != "audio":
        raise HTTPException(404, "此素材没有音频波形")
    levels = audio_waveform.peaks(Path(row["path"]))
    _ticketed_file(ticket)
    return JSONResponse({"peaks": levels}, headers={"Cache-Control": "private, no-store"})


@app.get("/api/media/{ticket}")
def ticketed_media(ticket: str) -> FileResponse:
    row = _ticketed_file(ticket)
    disposition = "attachment" if _is_active_content(row["mime_type"]) else "inline"
    return FileResponse(
        row["path"],
        media_type=row["mime_type"],
        filename=row["name"],
        content_disposition_type=disposition,
    )


def _cached_thumbnail(row: dict, size: int, *, kind: str | None = None, compact: bool = False,
                      box: tuple[int, int] | None = None) -> Path:
    from app.services.thumbnails import cached
    return cached(settings, row, size, kind or row["kind"], create_thumbnail, compact=compact, box=box)


@app.get("/api/asset-versions/{version_id}/pages")
def review_document_page(version_id: int, principal: Auth, page: int | None = Query(None, ge=1, le=PAGE_LIMIT)):
    version, _, _ = _version_context(version_id, principal)
    row = state.database.get_file(version["file_id"]) if version.get("file_id") else None
    if not row or not supports_pages(row):
        raise HTTPException(415, "此版本不能逐页预览")
    if page is None:
        result = _document_info(row)
    else:
        try:
            path = page_thumbnail(settings, row, page, large=True)
        except (OSError, ValueError, RuntimeError) as exc:
            raise HTTPException(409, "此页无法读取，请检查页码和原件") from exc
        result = FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})
    # Access may change while a cold layout is rendered.
    current, _, _ = _version_context(version_id, principal)
    if current.get("file_id") != row["id"]:
        raise HTTPException(409, "原件已变更，请重新打开")
    return result


@app.get("/api/files/{file_id}/pages")
def document_pages(file_id: int, principal: Auth):
    return _document_info(_visible_file(file_id, principal))


def _document_info(row):
    if not supports_pages(row):
        raise HTTPException(415, "当前文件不支持逐页预览")
    try:
        source = indexed_source_path(settings, row)
        total = page_count(document_pdf(settings, source))
        indexed_source_path(settings, row)
    except (OSError, ValueError, RuntimeError) as exc:
        raise HTTPException(409, "无法读取文档页，请检查原件或重新扫描") from exc
    return {"total": total, "available": min(total, PAGE_LIMIT)}


@app.get("/api/files/{file_id}/thumbnail")
def file_thumbnail(file_id: int, principal: Auth, page: int | None = Query(None, ge=1, le=PAGE_LIMIT),
                   large: bool = False, compact: bool = False,
                   card_width: Annotated[int, Query(ge=0, le=512)] = 0,
                   card_height: Annotated[int, Query(ge=0, le=512)] = 0) -> FileResponse:
    row = _visible_file(file_id, principal)
    if not Path(row["path"]).is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    try:
        kind = "image" if Path(row["path"]).suffix.lower() in DESIGN_EXTENSIONS else row["kind"]
        destination = (page_thumbnail(settings, row, page, large=large) if page is not None else
                       _cached_thumbnail(row, settings.thumbnail_size, kind=kind, compact=compact and not large,
                                         box=(card_width, card_height) if card_width and card_height else None))
    except Exception as exc:
        raise HTTPException(status_code=415, detail=f"无法生成缩略图：{exc}") from exc
    return FileResponse(destination, media_type="image/jpeg")


def _project_rule_sql(project_id: int | None, raw: str) -> tuple[list[str], list[Any]]:
    """Apply project-only criteria to one current asset, even when several use the same source."""
    clauses: list[str] = []
    params: list[Any] = []
    if not raw:
        return clauses, params
    if not project_id:
        raise HTTPException(400, "请先选择对应的项目，或清除项目筛选")
    try:
        rules = ProjectSearchRules.model_validate_json(raw).normalized()
        if rules.creator_id is not None and rules.creator_id >= 2**63:
            raise ValueError("创建人无效")
        if rules.min_rating is not None and rules.max_rating is not None and rules.min_rating > rules.max_rating:
            raise ValueError("最低评级不能高于最高评级")
        rules.apply(clauses, params, external_comments_only=False)
        for field, op, value in (("folder_id", "=", rules.folder_id), ("status", "=", rules.status),
                                 ("rating", ">=", rules.min_rating)):
            if value:
                clauses.append(f"a.{field} {op} ?")
                params.append(value)
        for key in normalize_project_tags(rules.tags):
            clauses.append("EXISTS (SELECT 1 FROM project_asset_tags t WHERE t.asset_id=a.id AND t.tag_key=?)")
            params.append(key)
    except (ValueError, OverflowError) as exc:
        raise HTTPException(400, "项目筛选无效，请返回项目调整筛选条件") from exc
    return clauses, params


def _search_filter_sql(
    principal: dict[str, Any],
    library_id: int | None = None,
    date_from: str = "",
    date_to: str = "",
    person_id: int | None = None,
    place_id: int | None = None,
    event_id: int | None = None,
    favorite: bool = False,
    tag: str = "",
    library_scope_downstream: bool = False,
    project_id: int | None = None,
    media: SearchMediaCriteria | None = None,
) -> tuple[str, list[Any]] | None:
    # 过滤条件以 SQL 片段（作用于 files 别名 f）返回，由搜索侧下推为 JOIN/子查询，
    # 不再物化全量 id 拼巨型 IN 列表。
    clauses: list[str] = []
    params: list[Any] = []
    if media:
        try:
            media.apply(clauses, params)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    project_terms, project_params = _project_rule_sql(project_id, media.project_rules if media else "")
    if project_id is not None:
        _search_project(project_id, principal)
        criteria = "".join(f" AND ({term})" for term in project_terms)
        clauses.append(f"""f.id IN (SELECT av.file_id FROM assets a JOIN asset_versions av
                         ON av.id=a.cover_version_id AND av.asset_id=a.id
                         JOIN files f ON f.id=av.file_id
                         WHERE a.project_id=? AND av.archived_at IS NULL{criteria})""")
        params.extend([project_id, *project_params])
    allowed = _library_ids(principal)
    if library_id is not None:
        _visible_library(library_id, principal)
        clauses.append("f.library_id = ?")
        params.append(library_id)
    elif allowed is not None:
        if not allowed:
            return ("1 = 0", [])
        if not library_scope_downstream:
            clauses.append(f"f.library_id IN ({','.join('?' for _ in allowed)})")
            params.extend(allowed)
    time_value = "COALESCE(NULLIF(f.captured_at, ''), datetime(f.mtime_ns / 1000000000.0, 'unixepoch'))"
    if date_from:
        clauses.append(f"{time_value} >= ?")
        params.append(date_from)
    if date_to:
        clauses.append(f"{time_value} < datetime(?, '+1 day')")
        params.append(date_to)
    if person_id is not None:
        clauses.append("f.id IN (SELECT file_id FROM faces WHERE person_id = ?)")
        params.append(person_id)
    if place_id is not None:
        clauses.append("f.id IN (SELECT file_id FROM place_files WHERE place_id = ?)")
        params.append(place_id)
    if event_id is not None:
        clauses.append("f.id IN (SELECT file_id FROM event_files WHERE event_id = ?)")
        params.append(event_id)
    if favorite or tag:
        user_id = _personal_user_id(principal)
        if favorite:
            clauses.append("f.id IN (SELECT file_id FROM favorites WHERE user_id = ?)")
            params.append(user_id)
        if tag:
            clauses.append(
                """f.id IN (SELECT ft.file_id FROM file_tags ft JOIN tags t ON t.id = ft.tag_id
                   WHERE t.user_id = ? AND t.name = ? COLLATE NOCASE)"""
            )
            params.extend([user_id, tag.strip()])
    if not clauses:
        return None
    return " AND ".join(clauses), params


def _natural_date_filter(query: str, now: Optional[datetime] = None) -> tuple[str, str, str]:
    current = (now or datetime.now().astimezone()).date()
    start = current
    end = current
    matched = ""
    year_month = re.search(r"(?P<year>20\d{2})年(?P<month>1[0-2]|0?[1-9])月", query)
    year_only = re.search(r"(?P<year>20\d{2})年", query)
    recent_days = re.search(r"(?:最近|近)(?P<days>\d{1,3})天", query)
    if year_month:
        year = int(year_month.group("year"))
        month = int(year_month.group("month"))
        start = current.replace(year=year, month=month, day=1)
        next_month = start.replace(year=year + int(month == 12), month=1 if month == 12 else month + 1)
        end = next_month - timedelta(days=1)
        matched = year_month.group(0)
    elif recent_days:
        days = max(1, min(3660, int(recent_days.group("days"))))
        start, end, matched = current - timedelta(days=days - 1), current, recent_days.group(0)
    elif "前天" in query:
        start = end = current - timedelta(days=2)
        matched = "前天"
    elif "昨天" in query:
        start = end = current - timedelta(days=1)
        matched = "昨天"
    elif "今天" in query:
        matched = "今天"
    elif "上周" in query:
        start = current - timedelta(days=current.weekday() + 7)
        end = start + timedelta(days=6)
        matched = "上周"
    elif "本周" in query or "这周" in query:
        start = current - timedelta(days=current.weekday())
        matched = "本周" if "本周" in query else "这周"
    elif "上个月" in query or "上月" in query:
        end = current.replace(day=1) - timedelta(days=1)
        start = end.replace(day=1)
        matched = "上个月" if "上个月" in query else "上月"
    elif "这个月" in query or "本月" in query:
        start = current.replace(day=1)
        matched = "这个月" if "这个月" in query else "本月"
    elif "去年" in query:
        start = current.replace(year=current.year - 1, month=1, day=1)
        end = current.replace(year=current.year - 1, month=12, day=31)
        matched = "去年"
    elif "今年" in query:
        start = current.replace(month=1, day=1)
        matched = "今年"
    elif year_only:
        year = int(year_only.group("year"))
        start = current.replace(year=year, month=1, day=1)
        end = current.replace(year=year, month=12, day=31)
        matched = year_only.group(0)
    if not matched:
        return "", "", query.strip()
    cleaned = re.sub(r"\s+", " ", query.replace(matched, " ")).strip(" ，,。;；")
    cleaned = re.sub(r"^的\s*", "", cleaned)
    return start.isoformat(), end.isoformat(), cleaned or query.strip()


def _filtered_files(principal, kind, scope, libraries, limit, offset):
    """Browse a saved rule without inventing an FTS query or invoking a model."""
    if not scope and not kind:
        raise HTTPException(400, "请设置筛选条件或输入关键词")
    if kind not in INDEX_KINDS:
        raise HTTPException(400, "不支持的文件类型")
    criteria = ["l.enabled=1", "f.status <> 'missing'",
                "f.id NOT IN (SELECT file_id FROM excluded_project_files)"]
    params = []
    if scope:
        criteria.append(f"({scope[0]})")
        params.extend(scope[1])
    if libraries is not None:
        criteria.append(f"f.library_id IN ({','.join('?' for _ in libraries)})" if libraries else "0")
        params.extend(libraries)
    if kind:
        criteria.append("f.kind=?")
        params.append(kind)
    sql = "FROM files f JOIN libraries l ON l.id=f.library_id WHERE " + " AND ".join(criteria)
    count = state.database.fetchone("SELECT COUNT(*) AS n " + sql, params)["n"]
    items = state.database.fetchall(
        "SELECT f.id,f.library_id,f.name,f.relative_path,f.extension,f.kind,f.mime_type,f.size,f.mtime_ns,"
        "f.width,f.height,f.captured_at,f.duration,f.ai_caption " + sql +
        " ORDER BY f.mtime_ns DESC,f.id DESC LIMIT ? OFFSET ?", [*params, limit, offset])
    _personalize_files(items, principal)
    return {"results": items, "total": count, "offset": offset, "has_more": offset + len(items) < count,
            "mode": "filters", "semantic": False, "precise": False, "multimodal": False}


@app.get("/api/search")
def search(
    principal: Auth,
    q: str = Query(max_length=1000),
    kind: str = "",
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=2**31-1),
    precise: bool = True,
    semantic: bool = True,
    media_first: bool = False,
    library_id: Optional[int] = None,
    date_from: str = "",
    date_to: str = "",
    person_id: Optional[int] = None,
    place_id: Optional[int] = None,
    event_id: Optional[int] = None,
    favorite: bool = False,
    tag: str = "",
    project_id: int | None = None,
    scene: bool = False,
    min_score: Annotated[float, Query(ge=0, le=1)] = 0,
    media: Annotated[SearchMediaCriteria, Depends()] = None,
) -> dict[str, Any]:
    effective_query = q.strip()
    if offset > 1000 and (effective_query or scene):
        raise HTTPException(422, "检索结果过多，请缩小范围")
    inferred_from = inferred_to = ""
    if not date_from and not date_to:
        inferred_from, inferred_to, effective_query = _natural_date_filter(effective_query)
        date_from, date_to = inferred_from, inferred_to
    filter_sql = _search_filter_sql(
        principal, library_id, date_from, date_to, person_id, place_id, event_id, favorite, tag,
        library_scope_downstream=True, project_id=project_id, media=media,
    )
    libraries = _library_ids(principal)
    if not scene and not q.strip():
        return _filtered_files(principal, kind, filter_sql, libraries, limit, offset)
    if scene:
        if kind not in ("", "image", "video", "document") or not effective_query:
            raise HTTPException(400, "请输入画面描述，并选择图片、视频或文档")
        if not state.search.multimodal.enabled:
            raise HTTPException(409, "未启用素材语义模型，可切换到综合搜索，或请管理员启用素材语义服务")
        try:
            result = _visual_page(principal, filter_sql, libraries, project_id, kind, limit, offset,
                                  scene=effective_query, min_score=min_score)
        except (httpx.HTTPError, ValueError, RuntimeError, OSError) as exc:
            raise HTTPException(503, "画面检索服务暂不可用，请检查素材语义模型和向量库") from exc
    else:
        result = state.search.search(
            effective_query, kind, limit, libraries, precise, None, offset, semantic,
            filter_sql=filter_sql, media_first=media_first
        )
        if project_id is not None:
            _search_project(project_id, principal)
            valid = set(_visual_candidates(filter_sql, libraries))
            rows = result["results"]
            result["results"] = [item for item in rows if item["id"] in valid]
            if len(rows) != len(result["results"]):
                result.update(total=len(result["results"]), has_more=False)
        _personalize_files(result["results"], principal)
    if inferred_from:
        result["applied_filters"] = {"date_from": inferred_from, "date_to": inferred_to}
        result["effective_query"] = effective_query
    return result


def _select_answer_sources(
    candidates: list[dict[str, Any]], minimum_sources: int = 1, prefer_single: bool = False
) -> list[dict[str, Any]]:
    if not candidates:
        return []
    reranked = [
        source for source in candidates
        if source.get("rerank_reason") or "精准重排" in source.get("sources", [])
    ]
    supported_reranked = [
        source for source in reranked
        if not any(
            marker in str(source.get("rerank_reason") or "")
            for marker in ("非生日", "非聚会", "不涉及", "不是", "不属于", "无关", "不符合", "完全无")
        )
    ]
    if len(supported_reranked) >= 2:
        candidates = supported_reranked
    elif len(reranked) >= 2:
        candidates = reranked
    best_confidence = max(float(source.get("confidence") or 0) for source in candidates)
    confidence_floor = max(0.25, best_confidence * (0.5 if minimum_sources >= 2 else 0.65))
    best_coverage = max(float(source.get("coverage") or 0) for source in candidates)
    if best_coverage > 0:
        minimum_coverage = 0.5 if best_coverage >= 0.75 else max(0.35, best_coverage - 0.2)
        relevant = [
            source for source in candidates
            if float(source.get("confidence") or 0) >= confidence_floor
            and float(source.get("coverage") or 0) >= minimum_coverage
        ]
        if prefer_single and relevant:
            best = relevant[0]
            runner_up = relevant[1] if len(relevant) > 1 else None
            if runner_up is None or (
                float(best.get("coverage") or 0) - float(runner_up.get("coverage") or 0) >= 0.2
            ):
                return [best]
        if relevant:
            selected = relevant[:8]
            if len(selected) >= minimum_sources:
                return selected
    fallback = [source for source in candidates if float(source.get("confidence") or 0) >= confidence_floor]
    selected = fallback or candidates
    if len(selected) < minimum_sources:
        selected_refs = {id(source) for source in selected}
        selected = selected + [
            source for source in candidates
            if id(source) not in selected_refs
        ][:minimum_sources - len(selected)]
    return selected[:max(4, minimum_sources)]


def _focus_answer_evidence(source: dict[str, Any]) -> dict[str, Any]:
    evidence = str(source.get("evidence") or source.get("snippet") or source.get("caption") or "").strip()
    terms = [str(term).lower() for term in source.get("matched_terms", []) if str(term).strip()]
    if not evidence or not terms:
        return source
    sentences = [sentence.strip() for sentence in re.split(r"(?<=[。！？!?；;])|\n+", evidence) if sentence.strip()]
    matched = {
        index for index, sentence in enumerate(sentences)
        if any(term in sentence.lower() for term in terms)
    }
    selected = matched | {index - 1 for index in matched if index > 0}
    if len(matched) == 1:
        index = next(iter(matched))
        if index + 1 < len(sentences):
            selected.add(index + 1)
    focused = [sentence for index, sentence in enumerate(sentences) if index in selected]
    if not focused:
        return source
    return {**source, "evidence": "".join(focused)[:1000]}


@app.post("/api/ask")
def ask(payload: AskRequest, principal: Auth) -> dict[str, Any]:
    if principal.get('auth_type') == 'integration_key' and any(
        value is not None for value in (payload.conversation_id, payload.project_id, payload.space_id)):
        raise HTTPException(403, '集成密钥仅允许授权媒体库或文件范围的问答')
    question = payload.question.strip()
    if payload.space_id is not None and payload.project_id is not None:
        raise HTTPException(status_code=400, detail="知识空间和项目范围不能同时指定")
    scoped_file_ids: list[int] | None = None
    if payload.space_id is not None or payload.project_id is not None:
        _validate_productivity_scope(principal, payload.project_id, payload.space_id)
        scoped_file_ids = state.productivity.scope_file_ids(payload.space_id, payload.project_id) or []
    if payload.file_ids:
        selected_file_ids = _validate_file_ids(payload.file_ids, principal)
        scoped_file_ids = (
            [file_id for file_id in selected_file_ids if file_id in set(scoped_file_ids)]
            if scoped_file_ids is not None else selected_file_ids
        )
    conversation_id = payload.conversation_id
    history: list[dict[str, Any]] = []
    if conversation_id is not None:
        user_id = _personal_user_id(principal)
        conversation = state.database.conversation(conversation_id, user_id)
        if not conversation:
            raise HTTPException(status_code=404, detail="对话不存在")
        history = conversation["messages"]
    elif principal.get("user_id") is not None:
        conversation = state.database.create_conversation(int(principal["user_id"]), question[:40])
        conversation_id = int(conversation["id"])
    retrieval_question = question
    followup_markers = ("这些", "那些", "其中", "刚才", "上面", "它们", "这个", "还有", "谁")
    previous_user = next(
        (str(message.get("content") or "") for message in reversed(history) if message.get("role") == "user"),
        "",
    )
    if previous_user and (len(question) <= 30 or any(marker in question for marker in followup_markers)):
        retrieval_question = f"{previous_user}；追问：{question}"
    date_from, date_to, effective_question = _natural_date_filter(retrieval_question)
    filter_sql = _search_filter_sql(principal, date_from=date_from, date_to=date_to)
    search_result = (
        state.search.search(
            effective_question, payload.kind, 24, _library_ids(principal), True,
            file_ids=scoped_file_ids, filter_sql=filter_sql,
        )
        if scoped_file_ids is None or scoped_file_ids
        else {"results": []}
    )
    candidates = search_result["results"]
    common_question = any(marker in question for marker in ("共同", "相同", "都有哪些", "都有什么", "都有"))
    field_question = any(
        marker in question
        for marker in ("金额", "多少", "编号", "日期", "时间", "地址", "状态", "分别")
    )
    sources = [
        _focus_answer_evidence(source)
        for source in _select_answer_sources(
            candidates,
            minimum_sources=2 if common_question else 1,
            prefer_single=field_question and not common_question,
        )
    ]
    if not sources:
        answer_text = "当前索引中没有找到足够相关的资料。"
        if conversation_id is not None:
            state.database.add_conversation_message(conversation_id, "user", question)
            state.database.add_conversation_message(conversation_id, "assistant", answer_text)
        return {"answer": answer_text, "sources": [], "conversation_id": conversation_id}
    try:
        answer_text = state.ai.answer(question, sources, history)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if conversation_id is not None:
        state.database.add_conversation_message(conversation_id, "user", question)
        saved_sources = [
            {
                key: source.get(key)
                for key in ("id", "name", "path", "source_label", "match_time", "confidence", "evidence")
            }
            for source in sources[:8]
        ]
        state.database.add_conversation_message(conversation_id, "assistant", answer_text, saved_sources)
    return {"answer": answer_text, "sources": sources, "conversation_id": conversation_id}


@app.get("/api/conversations")
def list_conversations(principal: Auth) -> list[dict[str, Any]]:
    return state.database.list_conversations(_personal_user_id(principal))


@app.get("/api/conversations/{conversation_id}")
def get_conversation(conversation_id: int, principal: Auth) -> dict[str, Any]:
    conversation = state.database.conversation(conversation_id, _personal_user_id(principal))
    if not conversation:
        raise HTTPException(status_code=404, detail="对话不存在")
    return conversation


@app.delete("/api/conversations/{conversation_id}")
def delete_conversation(conversation_id: int, principal: Auth) -> None:
    state.database.delete_conversation(conversation_id, _personal_user_id(principal))


def _publish_upload(temporary: Path, destination_directory: Path, filename: str) -> Path:
    """Atomically publish an upload without ever replacing an existing file."""
    requested = destination_directory / filename
    destination = requested
    while True:
        try:
            os.link(temporary, destination, follow_symlinks=False)
            break
        except FileExistsError:
            destination = requested.with_name(
                f"{requested.stem}-{secrets.token_hex(4)}{requested.suffix}"
            )
    try:
        temporary.unlink()
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    return destination


async def _receive_upload(request: Request, destination_directory: Path, filename: str) -> Path:
    content_length = request.headers.get("content-length")
    try:
        declared_bytes = int(content_length) if content_length else 0
    except ValueError:
        declared_bytes = 0
    if declared_bytes > settings.max_upload_bytes:
        raise HTTPException(status_code=413, detail="文件超过上传大小限制")
    free_bytes = shutil.disk_usage(settings.upload_root).free
    if declared_bytes and declared_bytes + 256 * 1024 * 1024 > free_bytes:
        raise HTTPException(status_code=507, detail="NAS 可用空间不足")
    destination_directory.mkdir(parents=True, exist_ok=True)
    temporary = destination_directory / f".{secrets.token_hex(8)}.part"
    written = 0
    last_space_check = 0
    try:
        with temporary.open("xb") as handle:
            async for chunk in request.stream():
                written += len(chunk)
                if written > settings.max_upload_bytes:
                    raise HTTPException(status_code=413, detail="文件超过上传大小限制")
                if written - last_space_check >= 64 * 1024 * 1024:
                    last_space_check = written
                    if shutil.disk_usage(settings.upload_root).free < 256 * 1024 * 1024:
                        raise HTTPException(status_code=507, detail="NAS 可用空间不足")
                handle.write(chunk)
            handle.flush()
            os.fsync(handle.fileno())
        if not written:
            raise HTTPException(status_code=400, detail="不能上传空文件")
        destination = _publish_upload(temporary, destination_directory, filename)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return destination


@app.post("/api/uploads", status_code=201)
async def upload_file(
    request: Request,
    principal: Auth,
    x_filename: Annotated[Optional[str], Header()] = None,
) -> dict[str, Any]:
    filename = Path(unquote((x_filename or "").replace("\x00", ""))).name.strip()
    if not filename or filename in {".", ".."}:
        raise HTTPException(status_code=400, detail="缺少有效文件名")
    library = state.database.fetchone("SELECT * FROM libraries WHERE path = ?", (str(settings.upload_root),))
    if not library:
        raise HTTPException(status_code=503, detail="上传空间尚未就绪")
    if not _allowed_library(principal, int(library["id"])):
        raise HTTPException(status_code=403, detail="没有上传空间权限")
    relative_directory = Path(datetime.now().strftime("%Y/%m"))
    destination_directory = settings.upload_root / relative_directory
    destination = await _receive_upload(request, destination_directory, filename)
    stat = destination.stat()
    relative_path = str(destination.relative_to(settings.upload_root))
    extension = destination.suffix.lower()
    try:
        kind = file_kind(extension, destination)
        file_id, _ = state.database.upsert_file({
            "library_id": int(library["id"]),
            "path": str(destination),
            "relative_path": relative_path,
            "name": destination.name,
            "extension": extension,
            "kind": kind,
            "mime_type": file_mime(destination, kind),
            "size": stat.st_size,
            "mtime_ns": stat.st_mtime_ns,
            "inode": getattr(stat, "st_ino", 0),
            "scan_token": "upload",
        })
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    state.database.update_library_stats(int(library["id"]))
    task_id = await state.tasks.submit(
        "index_files", {"file_ids": [file_id]}, priority=9, user_id=principal["user_id"]
    )
    _audit(
        principal,
        "file.upload",
        "file",
        str(file_id),
        {"name": destination.name, "size": stat.st_size, "task_id": task_id},
    )
    return {"file": _public_file(state.database.get_file(file_id) or {}), "task_id": task_id}


@app.post("/api/asset-versions/{version_id}/eagle-import", status_code=202)
async def parse_project_eaglepack(version_id: int, principal: Auth) -> dict[str, Any]:
    from app.services.ingest import project_eagle_source

    _version_context(version_id, principal, EDIT_ROLES)
    user_id = principal.get("user_id")
    try:
        version, source, revision = project_eagle_source(state.database, settings, version_id, user_id)
        if not zipfile.is_zipfile(source):
            raise ValueError("无法读取 Eaglepack 压缩包")
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except (ValueError, OSError) as exc:
        raise HTTPException(409, "原文件无法读取" if isinstance(exc, OSError) else str(exc)) from exc
    task_id, existing = await state.tasks.submit_unique(
        "collect_project_inbox",
        {"project_id": version["project_id"], "folder_id": version["folder_id"], "eagle_version_id": version_id,
         "source_revision": revision, "user_id": user_id},
        priority=9, user_id=user_id,
    )
    if not existing:
        _audit(principal, "project.eagle.parse", "asset_version", str(version_id), {"task_id": task_id})
    return {"task_id": task_id, "existing": existing}


@app.post("/api/projects/{project_id}/eagle-import", status_code=202)
async def upload_project_eaglepack(
    project_id: int,
    request: Request,
    principal: Auth,
    folder_id: Optional[int] = Query(default=None, gt=0),
    x_filename: Annotated[Optional[str], Header()] = None,
) -> dict[str, int]:
    _project_context(project_id, principal, EDIT_ROLES)
    if folder_id is not None and not state.database.fetchone(
        "SELECT id FROM project_folders WHERE id = ? AND project_id = ?", (folder_id, project_id),
    ):
        raise HTTPException(status_code=404, detail="目标项目文件夹不存在")
    name = Path(unquote((x_filename or "").replace("\x00", ""))).name.strip()
    if not name.lower().endswith(".eaglepack"):
        raise HTTPException(status_code=400, detail="请选择 Eagle 导出的 .eaglepack 文件")
    folder_name = Path(name).stem.strip()[:120] or "Eagle"
    if state.database.fetchone(
        "SELECT 1 FROM project_folders WHERE project_id=? AND parent_id IS ? AND name=? COLLATE NOCASE",
        (project_id, folder_id, folder_name),
    ):
        raise HTTPException(status_code=409, detail="目标位置已有同名文件夹，请更换导入位置或给素材包改名")
    key = secrets.token_hex(16)
    directory = (settings.upload_root / "eagle-imports" / f"project-{project_id}" / key).resolve()
    if not directory.is_relative_to(settings.upload_root):
        raise HTTPException(status_code=409, detail="Eagle 导入目录无效")
    archive = await _receive_upload(request, directory, name)
    if not zipfile.is_zipfile(archive):
        archive.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="无法读取 Eaglepack 压缩包")
    user_id = principal.get("user_id")
    task_id = await state.tasks.submit(
        "collect_project_inbox",
        {"project_id": project_id, "user_id": user_id, "eagle_upload": key, "folder_id": folder_id},
        priority=9, user_id=user_id,
    )
    _audit(principal, "project.eagle.import", "project", str(project_id), {"task_id": task_id, "folder_id": folder_id})
    return {"task_id": task_id}


@app.get("/api/projects/{project_id}/capture-keys")
def list_project_capture_keys(project_id: int, principal: Auth) -> list[dict[str, Any]]:
    _, role = _project_context(project_id, principal, EDIT_ROLES)
    user_id = _personal_user_id(principal)
    return state.database.fetchall(
        """SELECT id, name, user_id, expires_at FROM project_capture_keys
           WHERE project_id = ? AND expires_at > ? AND (user_id = ? OR ?) ORDER BY id DESC""",
        (project_id, datetime.now(timezone.utc).isoformat(), user_id, role in MANAGE_ROLES),
    )


@app.get("/api/capture/extension")
def download_capture_extension(browser: Literal["chromium", "firefox", "safari"] = "chromium") -> Response:
    directory = Path(__file__).resolve().parent.parent / "integrations" / "browser-clipper"
    output = io.BytesIO()
    try:
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        if browser != "chromium":
            manifest["background"] = {"scripts": ["shared.js", "upload-queue.js", "worker.js"]}
        if browser == "firefox":
            manifest["browser_specific_settings"] = {"gecko": {
                "id": "clipper@nas-ai-space.local", "strict_min_version": "128.0",
                "data_collection_permissions": {"required": ["none"]},
            }}
        prefix = "nas-ai-space-clipper/" if browser == "chromium" else ""
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(prefix + "manifest.json", json.dumps(manifest, ensure_ascii=False))
            for name in ("worker.js", "clipper.html", "clipper.css", "clipper.js", "shared.js", "upload-queue.js", "page-tools.js", "collector.js", "capture-page.js", "prompt.js",
                         "icon-16.png", "icon-48.png", "icon-128.png", "icon-512.png"):
                archive.writestr(prefix + name, (directory / name).read_bytes())
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="此安装包未包含浏览器扩展") from exc
    filename = {"chromium": "nas-ai-space-clipper.zip", "firefox": "nas-ai-space-clipper-firefox.xpi",
                "safari": "nas-ai-space-clipper-safari.zip"}[browser]
    return Response(output.getvalue(), media_type="application/zip", headers={
        "Content-Disposition": f"attachment; filename={filename}",
    })


@app.post("/api/projects/{project_id}/capture-keys", status_code=201)
def create_project_capture_key(project_id: int, payload: CaptureKeyCreate, principal: Auth, request: Request) -> dict[str, Any]:
    _project_context(project_id, principal, EDIT_ROLES)
    user_id = _personal_user_id(principal)
    now = datetime.now(timezone.utc)
    expiry = (now + timedelta(days=7)).isoformat()
    token = secrets.token_urlsafe(32)
    with state.database.transaction() as connection:
        if connection.execute(
            "SELECT COUNT(*) FROM project_capture_keys WHERE project_id = ? AND user_id = ? AND expires_at > ?",
            (project_id, user_id, now.isoformat()),
        ).fetchone()[0] >= 10:
            raise HTTPException(status_code=409, detail="最多同时保留 10 把采集密钥，请先撤销闲置密钥")
        key_id = connection.execute(
            "INSERT INTO project_capture_keys(project_id,user_id,name,token_hash,expires_at) VALUES (?,?,?,?,?)",
            (project_id, user_id, payload.name.strip() or "浏览器采集", token_digest(token), expiry),
        ).lastrowid
        if policy := getattr(state, "capture_policy", None):
            policy.bind(connection, key_id, request)
    _audit(principal, "project.capture_key.create", "project", str(project_id), {"key_id": key_id})
    return {"id": key_id, "token": token, "expires_at": expiry}


@app.delete("/api/projects/{project_id}/capture-keys/{key_id}")
def delete_project_capture_key(project_id: int, key_id: int, principal: Auth) -> dict[str, bool]:
    _, role = _project_context(project_id, principal, EDIT_ROLES)
    user_id = _personal_user_id(principal)
    with state.database.transaction() as connection:
        deleted = connection.execute(
            "DELETE FROM project_capture_keys WHERE project_id = ? AND id = ? AND (user_id = ? OR ?)",
            (project_id, key_id, user_id, role in MANAGE_ROLES),
        ).rowcount
    if not deleted:
        raise HTTPException(status_code=404, detail="采集密钥不存在")
    _audit(principal, "project.capture_key.delete", "project", str(project_id), {"key_id": key_id})
    return {"ok": True}


def _project_capture_key(authorization: str) -> tuple[dict[str, Any], dict[str, Any]]:
    scheme, _, token = authorization.partition(" ")
    key = state.database.fetchone(
        "SELECT id,project_id,user_id FROM project_capture_keys WHERE token_hash = ? AND expires_at > ?",
        (token_digest(token), datetime.now(timezone.utc).isoformat()),
    ) if scheme.lower() == "bearer" and 40 <= len(token) <= 64 else None
    if not key:
        raise HTTPException(status_code=401, detail="采集密钥无效或已过期")
    if policy := getattr(state, "capture_policy", None):
        policy.check(key["id"])
    user = state.database.get_user(key["user_id"])
    principal = {"user_id": user["id"], "username": user["username"], "role": user["role"]} if user else {}
    if not user or not user["enabled"]:
        raise HTTPException(status_code=403, detail="采集密钥所属账号已停用")
    _project_context(key["project_id"], principal, EDIT_ROLES)
    return key, principal


def _capture_image_format(path: Path) -> tuple[str, str]:
    from PIL import Image, UnidentifiedImageError

    supported = {"PNG": (".png", "image/png"), "JPEG": (".jpg", "image/jpeg"),
                 "WEBP": (".webp", "image/webp"), "GIF": (".gif", "image/gif")}
    with path.open("rb") as handle:
        prefix = handle.read(512).lstrip(b"\xef\xbb\xbf \t\r\n")
    if prefix.startswith((b"<svg", b"<?xml")):
        from app.services.capture import validate_capture_svg
        validate_capture_svg(path)
        return ".svg", "image/svg+xml"
    try:
        with Image.open(path) as image:
            if image.format not in supported or image.width * image.height > 40_000_000:
                raise ValueError("仅支持 4000 万像素以内的 PNG、JPEG、WebP 或 GIF")
            result = supported[image.format]
            image.verify()
            return result
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError, SyntaxError) as exc:
        raise ValueError("图片无效或已损坏") from exc


SOCIAL_CAPTURE_SITES = {
    "m.weibo.cn": "微博", "bilibili.com": "哔哩哔哩", "item.jd.com": "京东",
    "item.taobao.com": "淘宝", "detail.tmall.com": "天猫",
    "douyin.com": "抖音", "xiaohongshu.com": "小红书", "pinterest.com": "Pinterest",
    "weibo.com": "微博", "x.com": "X", "twitter.com": "X", "instagram.com": "Instagram",
}


def _capture_video_format(path: Path) -> tuple[str, str]:
    with path.open("rb") as handle:
        if handle.read(8)[4:] != b"ftyp":
            raise ValueError("该链接没有返回可保存的 MP4 视频")
    try:
        probe = subprocess.run([
            "ffprobe", "-v", "error", "-protocol_whitelist", "file", "-f", "mov",
            "-enable_drefs", "0", "-use_absolute_path", "0", "-select_streams", "v:0",
            "-show_entries", "stream=width,height:format=duration", "-of", "json", str(path),
        ], capture_output=True, check=True, timeout=20)
        metadata = json.loads(probe.stdout)
        stream = metadata["streams"][0]
        width, height = int(stream["width"]), int(stream["height"])
        duration = float(metadata["format"]["duration"])
        if not (0 < width <= 4096 and 0 < height <= 4096 and width * height <= 9_437_184 and 0 < duration <= 900):
            raise ValueError
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, IndexError, KeyError) as exc:
        raise ValueError("视频无效或超过 4K / 15 分钟的采集限制") from exc
    return ".mp4", "video/mp4"


@app.post("/api/capture/images", status_code=201)
async def capture_project_image(request: Request) -> dict[str, Any]:
    return await _capture_project_media(request, "image")


@app.post("/api/capture/videos", status_code=201)
async def capture_project_video(request: Request) -> dict[str, Any]:
    return await _capture_project_media(request, "video")


@app.post("/api/capture/links", status_code=201)
async def capture_project_link(request: Request) -> dict[str, Any]:
    return await _capture_project_media(request, "link")


@app.get("/api/capture/context")
def project_capture_context(request: Request) -> dict[str, Any]:
    key, _ = _project_capture_key(request.headers.get("authorization", ""))
    project = state.database.fetchone("SELECT id, name FROM projects WHERE id = ?", (key["project_id"],))
    folders = state.database.fetchall(
        "SELECT id, name, parent_id FROM project_folders WHERE project_id = ? ORDER BY sort_order, id",
        (key["project_id"],),
    )
    return {"project": project, "folders": folders,
            "prompt_model": {"enabled": bool(settings.vision_model), "name": settings.vision_model or ""}}


@app.post("/api/capture/prompt")
async def capture_project_prompt(request: Request,
                                 preference: str = Query(default="", max_length=600)) -> dict[str, Any]:
    key, principal = _project_capture_key(request.headers.get("authorization", ""))
    rate_key = str(key["user_id"])
    retry = _rate_retry_after(CAPTURE_PROMPT_ATTEMPTS, PUBLIC_RATE_LIMIT_LOCK, rate_key, 10, 300)
    if retry:
        raise HTTPException(429, "生成过于频繁，请稍后再试", headers={"Retry-After": str(retry)})
    _record_rate_attempt(CAPTURE_PROMPT_ATTEMPTS, PUBLIC_RATE_LIMIT_LOCK, rate_key, 10, 300)
    question = (
        "把这张参考图片整理为可用于图像创作的提示词，描述能看清的主体、场景、构图、光线、色彩和风格。"
        "只输出一段不超过 350 字的提示词，不猜测身份、拍摄地点或看不清的细节；这不是原作者的提示词。"
    )
    if preference.strip():
        question += "用户的表达偏好：" + preference.strip()
    result = await integration_vision(request, principal, question)
    return {"prompt": result["answer"][:400], "model": settings.vision_model, "stored": False}


async def _capture_project_media(request: Request, kind: Literal["image", "video", "link"]) -> dict[str, Any]:
    authorization = request.headers.get("authorization", "")
    key, principal = _project_capture_key(authorization)
    from app.services.capture import capture_metadata
    try:
        tags, folder_id = capture_metadata(request.headers)
        if folder_id is not None and not state.database.fetchone(
            "SELECT id FROM project_folders WHERE id = ? AND project_id = ?", (folder_id, key["project_id"]),
        ):
            raise ValueError("目标文件夹不存在或不属于当前项目")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    rate_key = str(key["id"])
    retry_after = _rate_retry_after(CAPTURE_ATTEMPTS, PUBLIC_RATE_LIMIT_LOCK, rate_key, 30, 300)
    if retry_after:
        raise HTTPException(status_code=429, detail="网页采集过于频繁，请稍后再试",
                            headers={"Retry-After": str(retry_after)})
    _record_rate_attempt(CAPTURE_ATTEMPTS, PUBLIC_RATE_LIMIT_LOCK, rate_key, 30, 300)
    maximum = min(settings.max_upload_bytes, (100 if kind == "video" else 20) * 1024 * 1024)
    if kind == "link":
        maximum = min(maximum, 2048)
    directory = (settings.upload_root / "captures" / f"project-{key['project_id']}").resolve()
    if not directory.is_relative_to(settings.upload_root.resolve()):
        raise HTTPException(status_code=409, detail="采集目录无效")
    library = state.database.fetchone("SELECT id FROM libraries WHERE path = ?", (str(settings.upload_root),))
    if not library:
        raise HTTPException(status_code=503, detail="上传空间尚未就绪")
    directory.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(directory).free < maximum + 256 * 1024 * 1024:
        raise HTTPException(status_code=507, detail="NAS 可用空间不足")
    name = Path(unquote(request.headers.get("x-filename", ""))[:400]).stem.strip()
    name = "".join(char for char in name if char.isprintable())[:90] or "网页采集"
    source = unquote(request.headers.get("x-capture-source", ""))[:2000]
    site = ""
    try:
        parsed = urlsplit(source)
        host = str(parsed.hostname or "").lower()
        if parsed.scheme in {"http", "https"} and host and parsed.username is None:
            source = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
            if host in {"item.taobao.com","detail.tmall.com"} and parsed.path == "/item.htm":
                ids = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=128).get("id", [])
                if len(ids) == 1 and re.fullmatch("[0-9]{1,30}", ids[0]):
                    source += "?id=" + ids[0]
            site = next((label for name, label in SOCIAL_CAPTURE_SITES.items()
                         if host == name or host.endswith("." + name)), "")
        else:
            source = ""
    except ValueError:
        source = ""
    prompt = unquote(request.headers.get("x-capture-prompt", ""))[:400].strip()
    author = " ".join(unquote(request.headers.get("x-capture-author", ""))[:120].split()) if site else ""
    total = 0
    url = ""
    with tempfile.TemporaryDirectory(prefix=".capture-", dir=directory) as staged:
        temporary = Path(staged) / "capture"
        with temporary.open("wb") as file:
            async for chunk in request.stream():
                total += len(chunk)
                if total > maximum:
                    raise HTTPException(status_code=413, detail="采集文件超过上传大小限制")
                file.write(chunk)
        try:
            if kind == "link":
                url = temporary.read_text(encoding="utf-8").strip()
                parsed = urlsplit(url)
                if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None
                        or any(char.isspace() or char == "\\" or ord(char) < 32 for char in url)):
                    raise ValueError("链接必须是有效的 HTTP 或 HTTPS 地址")
                _ = parsed.port
                suffix, mime = ".txt", "text/plain"
            else:
                probe = _capture_video_format if kind == "video" else _capture_image_format
                suffix, mime = await asyncio.to_thread(probe, temporary)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        _project_capture_key(authorization)
        path = _publish_upload(temporary, directory, f"{name}{suffix}")
    file_id = None
    try:
        info = path.stat()
        file_id, _ = state.database.upsert_file({
            "library_id": library["id"], "path": str(path), "relative_path": str(path.relative_to(settings.upload_root)),
            "name": path.name, "extension": suffix, "kind": "document" if kind == "link" else kind,
            "mime_type": mime, "size": info.st_size,
            "mtime_ns": info.st_mtime_ns, "inode": info.st_ino, "scan_token": "capture",
        })
        assets = state.workspaces.import_asset(
            key["project_id"], state.database.get_file(file_id), principal["user_id"], name,
            description="\n".join(filter(None, (
                f"网页链接：{url}" if url else "",
                f"网页来源：{source}" if source else "",
                f"平台作者：{author}" if author else "",
                f"提示词：{prompt}" if prompt else "",
            ))), tags=["网页采集", *([site] if site else []), *tags], base_folder_id=folder_id,
        )
    except Exception as exc:
        if file_id is not None:
            state.database.delete_file_record(file_id)
        path.unlink(missing_ok=True)
        if isinstance(exc, ValueError):
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        raise
    state.database.update_library_stats(library["id"])
    await state.tasks.submit("index_files", {"file_ids": [file_id]}, priority=9, user_id=principal["user_id"])
    _audit(principal, f"project.capture_{kind}", "project", str(key["project_id"]), {"asset_id": assets[0]})
    return {"asset_id": assets[0], "project_id": key["project_id"], "title": name}


@app.post("/api/people/analyze", status_code=202)
async def analyze_faces(principal: Auth) -> dict[str, int]:
    _require_admin(principal)
    existing = state.database.fetchone(
        "SELECT id FROM tasks WHERE type = 'analyze_people' AND status IN ('pending', 'running') ORDER BY id DESC LIMIT 1"
    )
    if existing:
        return {"task_id": int(existing["id"])}
    task_id = await state.tasks.submit("analyze_people", {}, priority=1, user_id=principal["user_id"])
    _audit(principal, "people.analyze", "task", str(task_id))
    return {"task_id": task_id}


@app.get("/api/people")
def list_people(
    principal: Auth,
    limit: int = Query(default=60, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    allowed = _library_ids(principal)
    permission_sql = ""
    params: list[Any] = []
    if allowed is not None:
        if not allowed:
            return {"total": 0, "faces": 0, "items": []}
        permission_sql = f" AND f.library_id IN ({','.join('?' for _ in allowed)})"
        params.extend(allowed)
    subquery_params = list(allowed or []) if allowed is not None else []
    rows = state.database.fetchall(
        """SELECT p.id, p.name, p.is_named, COUNT(fa.id) AS face_count,
           COUNT(DISTINCT f.id) AS file_count,
           (SELECT fa2.id FROM faces fa2 JOIN files f2 ON f2.id = fa2.file_id
            WHERE fa2.person_id = p.id""" + (
                f" AND f2.library_id IN ({','.join('?' for _ in allowed)})" if allowed is not None else ""
            ) + """ ORDER BY fa2.confidence * fa2.width * fa2.height DESC LIMIT 1) AS cover_face_id
           FROM people p JOIN faces fa ON fa.person_id = p.id JOIN files f ON f.id = fa.file_id
           WHERE p.hidden = 0""" + permission_sql + """ GROUP BY p.id HAVING COUNT(fa.id) > 0
           ORDER BY face_count DESC, p.id""",
        [*subquery_params, *params],
    )
    face_total = sum(int(row["face_count"]) for row in rows)
    return {
        "total": len(rows),
        "faces": face_total,
        "items": rows[offset:offset + limit],
        "offset": offset,
        "has_more": offset + limit < len(rows),
    }


@app.get("/api/people/{person_id}")
def person_details(person_id: int, principal: Auth) -> dict[str, Any]:
    person = state.database.fetchone("SELECT * FROM people WHERE id = ?", (person_id,))
    if not person:
        raise HTTPException(status_code=404, detail="人物不存在")
    allowed = _library_ids(principal)
    permission_sql = ""
    params: list[Any] = [person_id]
    if allowed is not None:
        if not allowed:
            raise HTTPException(status_code=404, detail="人物不存在")
        permission_sql = f" AND f.library_id IN ({','.join('?' for _ in allowed)})"
        params.extend(allowed)
    files = state.database.fetchall(
        """SELECT f.*, MIN(fa.id) AS face_id FROM faces fa JOIN files f ON f.id = fa.file_id
           WHERE fa.person_id = ?""" + permission_sql + " GROUP BY f.id ORDER BY f.mtime_ns DESC LIMIT 500",
        params,
    )
    if not files:
        raise HTTPException(status_code=404, detail="人物不存在")
    return {"person": person, "files": [{**_public_file(row), "face_id": row["face_id"]} for row in files]}


@app.put("/api/people/{person_id}")
def rename_person(person_id: int, payload: PersonUpdate, principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    if not state.database.fetchone("SELECT id FROM people WHERE id = ?", (person_id,)):
        raise HTTPException(status_code=404, detail="人物不存在")
    state.database.execute(
        "UPDATE people SET name = ?, is_named = 1, updated_at = ? WHERE id = ?",
        (payload.name.strip(), datetime.now(timezone.utc).isoformat(timespec="seconds"), person_id),
    )
    _audit(principal, "people.rename", "person", str(person_id), {"name": payload.name.strip()})
    return state.database.fetchone("SELECT * FROM people WHERE id = ?", (person_id,)) or {}


@app.post("/api/people/merge")
def merge_people(payload: PersonMerge, principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    source_ids = sorted({int(value) for value in payload.source_ids if int(value) != payload.target_id})
    if not source_ids or not state.database.fetchone("SELECT id FROM people WHERE id = ?", (payload.target_id,)):
        raise HTTPException(status_code=404, detail="人物不存在")
    placeholders = ",".join("?" for _ in source_ids)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with state.database.transaction() as connection:
        connection.execute(
            f"UPDATE faces SET person_id = ? WHERE person_id IN ({placeholders})",
            [payload.target_id, *source_ids],
        )
        connection.execute(f"DELETE FROM people WHERE id IN ({placeholders})", source_ids)
        connection.execute(
            """UPDATE people SET face_count = (SELECT COUNT(*) FROM faces WHERE person_id = ?),
               cover_face_id = COALESCE(cover_face_id, (
                 SELECT id FROM faces WHERE person_id = ? ORDER BY confidence * width * height DESC LIMIT 1
               )), updated_at = ? WHERE id = ?""",
            (payload.target_id, payload.target_id, now, payload.target_id),
        )
    _audit(principal, "people.merge", "person", str(payload.target_id), {"sources": source_ids})
    return state.database.fetchone("SELECT * FROM people WHERE id = ?", (payload.target_id,)) or {}


@app.post("/api/people/{person_id}/split", status_code=201)
def split_person(person_id: int, payload: PersonSplit, principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    face_ids = sorted({int(value) for value in payload.face_ids})
    placeholders = ",".join("?" for _ in face_ids)
    rows = state.database.fetchall(
        f"SELECT id FROM faces WHERE person_id = ? AND id IN ({placeholders})",
        [person_id, *face_ids],
    )
    if len(rows) != len(face_ids):
        raise HTTPException(status_code=409, detail="选择的人脸不属于该人物")
    with state.database.transaction() as connection:
        cursor = connection.execute(
            """INSERT INTO people(name, is_named, face_count, cover_face_id, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                payload.name.strip() or "待命名人物",
                int(bool(payload.name.strip())),
                len(face_ids),
                face_ids[0],
                now,
                now,
            ),
        )
        new_id = int(cursor.lastrowid)
        connection.execute(
            f"UPDATE faces SET person_id = ? WHERE id IN ({placeholders})",
            [new_id, *face_ids],
        )
        connection.execute(
            """UPDATE people SET face_count = (SELECT COUNT(*) FROM faces WHERE person_id = ?),
               cover_face_id = (SELECT id FROM faces WHERE person_id = ?
                 ORDER BY confidence * width * height DESC LIMIT 1), updated_at = ? WHERE id = ?""",
            (person_id, person_id, now, person_id),
        )
        connection.execute(
            "DELETE FROM people WHERE id = ? AND NOT EXISTS (SELECT 1 FROM faces WHERE person_id = ?)",
            (person_id, person_id),
        )
    _audit(principal, "people.split", "person", str(person_id), {"new_id": new_id, "faces": face_ids})
    return state.database.fetchone("SELECT * FROM people WHERE id = ?", (new_id,)) or {}


@app.put("/api/people/{person_id}/cover")
def update_person_cover(person_id: int, payload: CoverUpdate, principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    face = state.database.fetchone(
        "SELECT id FROM faces WHERE id = ? AND person_id = ?",
        (payload.item_id, person_id),
    )
    if not face:
        raise HTTPException(status_code=409, detail="封面人脸不属于该人物")
    state.database.execute(
        "UPDATE people SET cover_face_id = ?, updated_at = ? WHERE id = ?",
        (payload.item_id, datetime.now(timezone.utc).isoformat(timespec="seconds"), person_id),
    )
    return {"cover_face_id": payload.item_id}


@app.delete("/api/people/{person_id}")
def hide_person(person_id: int, principal: Auth) -> dict[str, bool]:
    _require_admin(principal)
    state.database.execute(
        "UPDATE people SET hidden = 1, updated_at = ? WHERE id = ?",
        (datetime.now(timezone.utc).isoformat(timespec="seconds"), person_id),
    )
    return {"ok": True}


@app.get("/api/faces/{face_id}/thumbnail")
def face_thumbnail(face_id: int, principal: Auth) -> FileResponse:
    row = state.database.fetchone(
        """SELECT fa.*, f.path, f.mtime_ns, f.library_id FROM faces fa
           JOIN files f ON f.id = fa.file_id WHERE fa.id = ?""",
        (face_id,),
    )
    if not row or not _allowed_library(principal, int(row["library_id"])) or not Path(row["path"]).is_file():
        raise HTTPException(status_code=404, detail="人脸不存在")
    key = hashlib.sha256(f"{face_id}:{row['mtime_ns']}".encode()).hexdigest()
    destination = settings.cache_dir / "faces" / key[:2] / f"{key}.jpg"
    if not destination.exists():
        try:
            from PIL import Image, ImageOps

            destination.parent.mkdir(parents=True, exist_ok=True)
            with Image.open(row["path"]) as source:
                image = ImageOps.exif_transpose(source).convert("RGB")
                padding = max(float(row["width"]), float(row["height"])) * 0.3
                box = (
                    max(0, int(float(row["x"]) - padding)),
                    max(0, int(float(row["y"]) - padding)),
                    min(image.width, int(float(row["x"]) + float(row["width"]) + padding)),
                    min(image.height, int(float(row["y"]) + float(row["height"]) + padding)),
                )
                cropped = image.crop(box)
                cropped.thumbnail((360, 360))
                cropped.save(destination, "JPEG", quality=88, optimize=True)
        except Exception as exc:
            raise HTTPException(status_code=415, detail=f"无法生成人脸缩略图：{exc}") from exc
    return FileResponse(destination, media_type="image/jpeg")


@app.get("/api/operations/history")
def operations_history(principal: Auth) -> JSONResponse:
    _require_admin(principal)
    return JSONResponse(state.tasks.runtime_history.report(), headers={"Cache-Control": "private, no-store"})


@app.get("/api/operations/status")
def operations_status(principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    backups = settings.data_dir / "backups"
    backup_files = database_points(backups)
    database_bytes = sum(
        path.stat().st_size for path in (
            settings.database_path,
            settings.database_path.with_name(settings.database_path.name + "-wal"),
            settings.database_path.with_name(settings.database_path.name + "-shm"),
        ) if path.exists()
    )
    task_stats = state.database.fetchall("SELECT status, COUNT(*) AS count FROM tasks GROUP BY status")
    faces = state.database.fetchone("SELECT COUNT(*) AS faces, COUNT(DISTINCT person_id) AS people FROM faces") or {}
    trash = state.database.fetchone(
        "SELECT COUNT(*) AS count, COALESCE(SUM(size), 0) AS bytes FROM trash_items WHERE status = 'trashed'"
    ) or {"count": 0, "bytes": 0}
    vector_snapshots = state.vectors.list_snapshots()
    disk = shutil.disk_usage(settings.data_dir)
    return {
        "database": {
            "quick_check": state.database.probe(),
            "check_type": "connection_probe",
            "bytes": database_bytes,
        },
        "backups": {
            "count": len(backup_files),
            "latest": backup_files[0]["name"] if backup_files else "",
            "latest_bytes": backup_files[0]["bytes"] if backup_files else 0,
            "format": "incremental" if state.database.get_setting("incremental_backups", False) is True else "full",
            "points": backup_files,
            "schedule": state.tasks.backup_schedule_status(),
        },
        "storage": {"total": disk.total, "used": disk.used, "free": disk.free},
        "tasks": task_stats,
        "indexing": {
            "pending": state.database.pending_summary(),
            "stages": state.database.index_stage_summary(),
            "policy": state.tasks.index_policy(),
            "scheduler": state.tasks.scheduler_status(),
        },
        "runtime": runtime_metrics(),
        "people": faces,
        "vision_captions": {
            "version": 4,
            "pending_upgrade": state.database.caption_upgrade_count(),
            "failures": state.database.caption_upgrade_failure_summary(),
            "runtime": state.database.get_setting("caption_upgrade_runtime", {}),
        },
        "feedback": state.database.feedback_counts(),
        "watcher": state.watcher.status(),
        "maintenance": state.tasks.maintenance_status(),
        "production": _production_readiness(),
        "recycle": trash,
        "vector_snapshots": {
            "count": len(vector_snapshots),
            "latest": vector_snapshots[0]["name"] if vector_snapshots else "",
            "latest_bytes": vector_snapshots[0]["bytes"] if vector_snapshots else 0,
        },
        "uploads": {"path": str(settings.upload_root), "max_file_bytes": settings.max_upload_bytes},
    }


def _index_consistency_report() -> dict[str, Any]:
    sql_rows = state.database.fetchall(
        """SELECT c.file_id, COUNT(*) AS count FROM content_chunks c
           JOIN files f ON f.id = c.file_id WHERE f.embedding_status = 'ready'
           GROUP BY c.file_id"""
    )
    sql_counts = {int(row["file_id"]): int(row["count"]) for row in sql_rows}
    vector_counts = state.vectors.file_point_counts()
    known_ids = {
        int(row["id"])
        for row in state.database.fetchall("SELECT id FROM files")
    }
    missing_vectors = sorted(
        file_id for file_id, count in sql_counts.items()
        if count > 0 and vector_counts.get(file_id, 0) == 0
    )
    stale_vectors = sorted(file_id for file_id in vector_counts if file_id not in sql_counts or file_id not in known_ids)
    count_mismatches = sorted(
        file_id for file_id in sql_counts.keys() & vector_counts.keys()
        if sql_counts[file_id] != vector_counts[file_id]
    )
    return {
        "ok": not missing_vectors and not stale_vectors and not count_mismatches,
        "sql_files": len(sql_counts),
        "vector_files": len(vector_counts),
        "missing_vectors": missing_vectors[:500],
        "stale_vectors": stale_vectors[:500],
        "count_mismatches": count_mismatches[:500],
        "truncated": any(len(items) > 500 for items in (missing_vectors, stale_vectors, count_mismatches)),
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def _index_consistency_or_503() -> dict[str, Any]:
    try:
        return _index_consistency_report()
    except Exception as exc:
        logger.warning("Index consistency check unavailable: %s", exc)
        raise HTTPException(status_code=503, detail="向量数据库不可用，暂时无法核对索引一致性") from exc


@app.get("/api/operations/index-consistency")
def index_consistency(principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    return _index_consistency_or_503()


@app.post("/api/operations/index-consistency/repair", status_code=202)
async def repair_index_consistency(principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    report = _index_consistency_or_503()
    stale = [int(value) for value in report["stale_vectors"]]
    if stale:
        state.vectors.delete_files(stale)
    rebuild = sorted({
        *(int(value) for value in report["missing_vectors"]),
        *(int(value) for value in report["count_mismatches"]),
    })
    task_id = None
    if rebuild:
        task_id, _ = await state.tasks.submit_unique(
            "index_files",
            {"file_ids": rebuild[:500], "source": "consistency_repair"},
            priority=8,
            user_id=principal["user_id"],
        )
    _audit(
        principal,
        "index.consistency.repair",
        "task",
        str(task_id or ""),
        {"deleted_stale": len(stale), "rebuild": len(rebuild)},
    )
    return {"task_id": task_id, "deleted_stale": len(stale), "rebuild": len(rebuild)}


@app.get("/api/operations/backups")
def list_backup_choices(principal: Auth) -> dict[str, list[str]]:
    _require_admin(principal)
    directory = settings.data_dir / "backups"
    return {'database': [p['name'] for p in database_points(directory)],
            'recovery': [p['name'] for p in state.tasks.recovery.list()]}


@app.get('/api/operations/backups/schedule')
def read_backup_schedule(principal: Auth):
    _require_admin(principal)
    return state.tasks.backup_schedule_status()


@app.put('/api/operations/backups/schedule')
async def change_backup_schedule(plan: BackupSchedule, principal: Auth):
    _require_admin(principal)
    if plan != state.tasks.backup_schedule():
        state.database.set_setting('backup_schedule', plan.model_dump())
        state.tasks.backup_changed.set()
        _audit(principal, 'backup.schedule', 'backup', plan.mode, plan.model_dump())
    return state.tasks.backup_schedule_status()


@app.put('/api/operations/backups/format/{mode}')
def set_backup_format(mode: Literal['full', 'incremental'], principal: Auth):
    _require_admin(principal)
    state.database.set_setting('incremental_backups', mode == 'incremental')
    _audit(principal, 'backup.format', 'backup', mode, {})
    return {'format': mode}


@app.post("/api/operations/backups", status_code=201)
async def create_backup(principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    async with state.tasks.quiesce():
        point = await asyncio.to_thread(create_database_backup, state.database, settings)
        recovery = await asyncio.to_thread(state.tasks.recovery.create) if settings.multimodal_enabled else None
    _audit(principal, 'backup.create', 'backup', point['name'], {'bytes': point['bytes']})
    return {**point, 'retained': settings.automatic_backup_retention, 'recovery': recovery}


@app.post("/api/operations/database/compact")
def compact_database(principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    if state.database.active_task_count():
        raise HTTPException(status_code=409, detail="请等待后台任务完成后再压缩数据库")
    consistency = _index_consistency_or_503()
    if not consistency["ok"]:
        raise HTTPException(status_code=409, detail="SQLite 与向量索引尚不一致，请先执行索引一致性修复")
    backup_directory = settings.data_dir / "backups"
    filename = f"pre-compact-{datetime.now().strftime('%Y%m%d-%H%M%S')}.db"
    state.database.backup(backup_directory / filename)
    result = state.database.compact()
    _audit(principal, "database.compact", "backup", filename, result)
    return {**result, "backup": filename}


@app.get("/api/operations/vector-snapshots")
def list_vector_snapshots(principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    items = state.vectors.list_snapshots()
    return {"total": len(items), "items": items, "collection": settings.qdrant_collection}


@app.post("/api/operations/vector-snapshots", status_code=201)
def create_vector_snapshot(principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    if state.database.active_task_count():
        raise HTTPException(status_code=409, detail="请等待当前任务完成后再创建向量快照")
    try:
        result = state.vectors.create_snapshot(3)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _audit(principal, "vector_snapshot.create", "snapshot", result["name"], result)
    return result


@app.post("/api/operations/vector-snapshots/{name}/restore")
def restore_vector_snapshot(name: str, payload: SnapshotRestoreRequest, principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    if payload.confirm.strip() != settings.qdrant_collection:
        raise HTTPException(status_code=409, detail=f"请输入向量集合名 {settings.qdrant_collection} 以确认恢复")
    if state.database.active_task_count():
        raise HTTPException(status_code=409, detail="请等待当前任务完成后再恢复向量快照")
    backup_directory = settings.data_dir / "backups"
    backup_name = f"pre-vector-restore-{datetime.now().strftime('%Y%m%d-%H%M%S')}.db"
    state.database.backup(backup_directory / backup_name)
    try:
        result = state.vectors.restore_snapshot(name)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _audit(
        principal,
        "vector_snapshot.restore",
        "snapshot",
        name,
        {"database_backup": backup_name, **result},
    )
    return {"database_backup": backup_name, **result}


@app.delete("/api/operations/vector-snapshots/{name}")
def delete_vector_snapshot(name: str, principal: Auth) -> dict[str, bool]:
    _require_admin(principal)
    try:
        state.vectors.delete_snapshot(name)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _audit(principal, "vector_snapshot.delete", "snapshot", name)
    return {"ok": True}


# The UPK can contact only this application-specific host socket. The Docker
# engine socket and the standalone deployment's HTTP agent are never fallback targets.
_UPK_OPS_KEY: str | None = None
_UPK_OPS_SOCKET = "/run/nas-ai-space-upk/ops.sock"
_UPK_SERVICES = frozenset({"app", "indexer", "models", "speech", "qdrant"})
_ops_http_lock = threading.Lock()
_ops_http_client: httpx.Client | None = None


def _ops_http() -> httpx.Client:
    # 复用同一 httpx.Client（连接池），避免每次操作重建 TCP 连接；
    # httpx.Client 线程安全，懒初始化（参考 VectorStore._http）
    global _ops_http_client
    if _ops_http_client is None:
        with _ops_http_lock:
            if _ops_http_client is None:
                _ops_http_client = httpx.Client(timeout=httpx.Timeout(10.0, connect=3.0))
    return _ops_http_client


def _ops_proxy(method: str, path: str, payload: dict[str, Any] | None = None) -> httpx.Response:
    if not settings.ops_url:
        raise HTTPException(status_code=503, detail="资源代理不可用：未配置 NAS_AI_OPS_URL")
    local = settings.ops_url.startswith("unix:")
    try:
        if local:
            if settings.ops_url != "unix://" + _UPK_OPS_SOCKET:
                raise HTTPException(503, "资源代理地址与安装配置不符")
            if not _UPK_OPS_KEY:
                raise HTTPException(503, "内置资源代理尚未就绪，请在应用中心重新启动 NAS AI Space。")
            transport = httpx.HTTPTransport(uds=_UPK_OPS_SOCKET)
            with httpx.Client(transport=transport, trust_env=False, timeout=httpx.Timeout(35, connect=3),
                              headers={"X-Space-Client": _UPK_OPS_KEY}) as client:
                return client.request(method, "http://localhost" + path, json=payload)
        return _ops_http().request(method, f"{settings.ops_url}{path}", json=payload)
    except httpx.HTTPError as exc:
        if local:
            raise HTTPException(503, "内置资源代理暂不可用，请检查应用中心的运行状态。其他功能仍可使用。") from exc
        raise HTTPException(status_code=503, detail=f"资源代理不可用：{exc.__class__.__name__}") from exc


def _ops_require_ok(response: httpx.Response) -> dict[str, Any]:
    if response.status_code >= 400:
        try:
            detail = str(response.json().get("detail") or "")
        except ValueError:
            detail = ""
        if settings.ops_url.startswith("unix:") and response.status_code in (400, 403, 409, 422, 429):
            raise HTTPException(response.status_code, detail or "容器操作未执行")
        raise HTTPException(status_code=502, detail=f"资源代理异常：{detail or f'HTTP {response.status_code}'}")
    return response.json()


def _ops_service_or_404(service: str) -> str:
    allowed = _UPK_SERVICES if settings.ops_url.startswith("unix:") else OPS_SERVICES
    if service not in allowed:
        raise HTTPException(status_code=404, detail="不支持的容器服务")
    return service


@app.get("/api/ops/containers")
def ops_containers(principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    return _ops_require_ok(_ops_proxy("GET", "/containers"))


@app.post("/api/ops/containers/{service}/memory")
def ops_set_memory(service: str, payload: OpsMemoryRequest, principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    _ops_service_or_404(service)
    result = _ops_require_ok(_ops_proxy("POST", f"/containers/{service}/memory", {"mb": payload.mb}))
    _audit(principal, "ops.container.memory", "container", service, {"mb": payload.mb})
    return result


@app.post("/api/ops/containers/{service}/restart")
def ops_restart_container(service: str, principal: Auth) -> dict[str, Any]:
    _require_admin(principal)
    _ops_service_or_404(service)
    if settings.ops_url.startswith("unix:") and state.database.active_index_task():
        raise HTTPException(409, "正在进行索引任务，请在结束或暂停后重试")
    result = _ops_require_ok(_ops_proxy("POST", f"/containers/{service}/restart"))
    result["restarting"] = True
    if service == "app":
        result["notice"] = "正在重启应用容器，页面将短暂断开"
    _audit(principal, "ops.container.restart", "container", service)
    return result


@app.get("/api/audit")
def audit_log(principal: Auth, limit: int = Query(default=100, ge=1, le=500)) -> list[dict[str, Any]]:
    _require_admin(principal)
    return state.database.list_audit(limit)


STATIC_DIR = Path(__file__).parent / "static"
app.mount("/assets", StaticFiles(directory=STATIC_DIR), name="assets")


@app.get("/access-check", include_in_schema=False)
def access_check() -> FileResponse:
    return FileResponse(STATIC_DIR / "access-check.html", headers={"Cache-Control": "no-store"})


@app.get("/{path:path}", include_in_schema=False)
def frontend(path: str = "") -> FileResponse:
    candidate = (STATIC_DIR / path).resolve()
    if path and candidate.is_relative_to(STATIC_DIR) and candidate.is_file():
        # 静态资源随 index.html 里的 ?v= 版本号更新，可长缓存加速加载
        return FileResponse(candidate, headers={"Cache-Control": "public, max-age=86400"})
    # index.html 每次回源校验（etag 保证廉价），避免旧 HTML 引用过期静态资源
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})
