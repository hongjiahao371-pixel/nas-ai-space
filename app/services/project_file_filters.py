import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field

from app.services.project_colors import CURRENT_PALETTE, FAMILIES


class ProjectFileFilters(BaseModel):
    status_is_empty: bool = False
    max_rating: int | None = Field(default=None, ge=0, le=5)
    color_family: str = Field(default="", max_length=20)
    file_extensions: str = Field(default="", max_length=200)
    min_size_mib: float | None = Field(default=None, ge=0, le=2**32, allow_inf_nan=False)
    max_size_mib: float | None = Field(default=None, ge=0, le=2**32, allow_inf_nan=False)
    creator_id: int | None = Field(default=None, ge=0)
    created_from: date | None = None
    created_to: date | None = None
    updated_from: date | None = None
    updated_to: date | None = None
    date_timezone: str = Field(default="UTC", min_length=1, max_length=100)
    description_contains: str = Field(default="", max_length=250)
    comment_contains: str = Field(default="", max_length=250)

    def normalized(self) -> "ProjectFileFilters":
        if self.color_family and self.color_family not in FAMILIES:
            raise ValueError("请选择有效的画面色系")
        parts = [part.removeprefix(".").lower() for part in re.split(r"[,，;；\s]+", self.file_extensions.strip()) if part]
        if len(parts) > 20 or any(not re.fullmatch(r"[a-z0-9][a-z0-9_+-]*(?:\.[a-z0-9][a-z0-9_+-]*)*", p) for p in parts):
            raise ValueError("请填写最多 20 个文件扩展名，用逗号分隔")
        if self.min_size_mib is not None and self.max_size_mib is not None and self.min_size_mib > self.max_size_mib:
            raise ValueError("最小文件不能大于最大文件")
        for start, end in ((self.created_from, self.created_to), (self.updated_from, self.updated_to)):
            if start and end and start > end:
                raise ValueError("开始日期不能晚于结束日期")
        zone = self.date_timezone if any((self.created_from, self.created_to, self.updated_from, self.updated_to)) else "UTC"
        return self.model_copy(update={
            "file_extensions": ",".join(dict.fromkeys(parts)), "date_timezone": zone,
            "description_contains": self.description_contains.strip(), "comment_contains": self.comment_contains.strip(),
        })

    def utc_date_bounds(self) -> list[tuple[str, str, str]]:
        if not any((self.created_from, self.created_to, self.updated_from, self.updated_to)):
            return []
        try:
            zone = timezone.utc if self.date_timezone == "UTC" else ZoneInfo(self.date_timezone)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError("日期筛选的时区无效") from exc
        bounds = []
        for column, start, end in (("a.created_at", self.created_from, self.created_to),
                                   ("a.updated_at", self.updated_from, self.updated_to)):
            for day, exclusive in ((start, False), (end, True)):
                if day is None:
                    continue
                try:
                    boundary = day + timedelta(days=1) if exclusive else day
                    utc = datetime.combine(boundary, time.min, zone).astimezone(timezone.utc)
                except (OverflowError, ValueError) as exc:
                    raise ValueError("日期超出可筛选范围") from exc
                bounds.append((column, "<" if exclusive else ">=", utc.isoformat(timespec="seconds")))
        return bounds

    def apply(self, clauses: list[str], params: list[Any], *, external_comments_only: bool) -> None:
        if self.max_rating is not None:
            clauses.append("a.rating <= ?")
            params.append(self.max_rating)
        if self.status_is_empty:
            clauses.append("a.status = ''")
        if self.color_family:
            clauses.append(f"""f.status <> 'missing' AND EXISTS (SELECT 1 FROM file_colors pc,
                json_each(pc.palette_json) color WHERE {CURRENT_PALETTE} AND color.key = ?)""")
            params.append(self.color_family)
        if self.file_extensions:
            extensions = self.file_extensions.split(",")
            clauses.append("(" + " OR ".join("lower(av.file_name) GLOB ?" for _ in extensions) + ")")
            params.extend("*." + ext for ext in extensions)
        if self.creator_id is not None:
            clauses.append("COALESCE(a.created_by, 0) = ?")
            params.append(self.creator_id)
        for size, operator in ((self.min_size_mib, ">="), (self.max_size_mib, "<=")):
            if size is not None:
                clauses.append(f"av.size {operator} ?")
                params.append(size * 1048576)
        for column, operator, boundary in self.utc_date_bounds():
            clauses.append(f"julianday({column}) {operator} julianday(?)")
            params.append(boundary)
        if self.description_contains:
            clauses.append("instr(lower(a.description), lower(?)) > 0")
            params.append(self.description_contains)
        if self.comment_contains:
            visibility = "AND c.visibility = 'external'" if external_comments_only else ""
            clauses.append(f"""EXISTS (SELECT 1 FROM review_comments c WHERE c.asset_id = a.id
                AND (c.version_id IS NULL OR c.version_id = av.id) {visibility}
                AND instr(lower(c.body), lower(?)) > 0)""")
            params.append(self.comment_contains)
