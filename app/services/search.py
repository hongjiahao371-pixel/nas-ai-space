from __future__ import annotations

import math
import logging
import re
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from app.services.design_search import PAGE_LIMIT, supports_pages
from app.database import Database
from app.services.local_ai import LocalAIClient
from app.services.vectors import VectorStore, similarity_hit_key
from app.services.visual_rerank import WINDOW, prefer_indexed_copy, split_exclusions, visual_adjustments

logger = logging.getLogger(__name__)

# Bound outstanding work as well as threads: do not pile up background reads
# when the NAS is busy. Saturation uses the existing sequential path.
_MEDIA_READERS = ThreadPoolExecutor(max_workers=4, thread_name_prefix="media-search")
_MEDIA_SLOTS = threading.BoundedSemaphore(4)


def _prefetch_media(call):
    if not _MEDIA_SLOTS.acquire(blocking=False):
        return None
    try:
        future = _MEDIA_READERS.submit(call)
    except BaseException:
        _MEDIA_SLOTS.release()
        raise
    future.add_done_callback(lambda _: _MEDIA_SLOTS.release())
    return future


SYNONYMS = {
    "猫": ("猫咪", "小猫", "喵"),
    "猫咪": ("猫", "小猫", "喵"),
    "狗": ("狗狗", "小狗", "犬"),
    "狗狗": ("狗", "小狗", "犬"),
    "花盆": ("盆栽", "盆景", "植物盆"),
    "海边": ("海滩", "沙滩", "海岸", "海滨"),
    "日落": ("夕阳", "落日", "晚霞", "黄昏"),
    "人物": ("男士", "女士", "男性", "女性", "男子", "女人", "男孩", "女孩"),
    "聚会": ("派对", "宴会", "生日派对", "生日宴", "庆祝", "聚餐"),
    "聊天": ("对话", "消息", "微信"),
    "记录": ("纪录", "聊天记录"),
    "截图": ("屏幕", "界面", "截屏"),
    "生日": ("birthday", "happy birthday", "寿星"),
    "桌上": ("桌面", "桌前", "桌子上"),
    "发票": ("票据", "账单", "收据"),
    "汽车": ("车辆", "轿车", "车"),
    "宝宝": ("婴儿", "小孩", "儿童"),
    "结婚证": ("婚姻登记证", "结婚证明"),
    "大熊猫": ("熊猫",),
    "熊猫": ("大熊猫",),
    "鱼缸": ("水族箱", "水族缸"),
    "鱼": ("鱼类",),
    "退款": ("退费",),
    "金额": ("费用", "价款"),
    "实付": ("实际支付",),
    "竹叶": ("竹子", "竹枝"),
    "木质": ("木制",),
    "平台": ("台面",),
}
STOP_PHRASES = (
    "共同出现的布置和物品", "共同出现了哪些布置和物品", "布置和物品", "布置与物品", "布置及物品",
    "共同出现了哪些布置", "共同出现的布置", "共同的布置元素", "共同布置元素", "共同的布置",
    "共同布置", "布置元素", "共同的", "相同的", "共同", "相同", "区别", "不同点", "对比", "比较",
    "请帮我", "帮我", "请问", "告诉我", "查找", "找到", "找出", "搜索", "看看", "相关的", "相关",
    "可以确认", "能够确认", "能否确认", "确认", "可以", "能否", "是否", "有哪些", "哪些", "什么",
    "能够看到", "可以看到", "能看到", "看到", "看见",
    "正在做", "分别", "主要", "多少", "上的", "里的",
    "这些", "那些", "其中", "同时拍到了", "拍到了", "出现了", "出现", "同时",
    "拍摄的", "拍的", "显示的", "显示", "包含", "照片", "图片", "视频", "文件", "内容",
    "物品", "东西", "资料中", "资料里",
)
SCREENSHOT_QUERY_MARKERS = ("截图", "截屏", "屏幕", "界面", "聊天", "对话", "消息", "微信", "页面", "app")
SCREENSHOT_CONTENT_MARKERS = ("聊天界面", "微信界面", "手机屏幕", "电脑屏幕", "应用界面", "网页截图", "屏幕截图")
KNOWN_QUERY_TERMS = tuple(sorted(
    {term for key, values in SYNONYMS.items() for term in (key, *values)},
    key=len,
    reverse=True,
))
AMBIGUOUS_REVERSE_ALIASES = {"喵"}


def _highlight(text: str, query: str, radius: int = 100) -> str:
    if not text:
        return ""
    index = text.lower().find(query.lower())
    if index < 0:
        return text[: radius * 2].strip()
    start = max(0, index - radius)
    end = min(len(text), index + len(query) + radius)
    return ("…" if start else "") + text[start:end].strip() + ("…" if end < len(text) else "")


def _compact(value: str) -> str:
    return re.sub(r"[\W_]+", "", value.lower(), flags=re.UNICODE)


def _partial_coverage_cap(coverage: float) -> float:
    if coverage >= 0.75:
        return 0.74
    if coverage >= 0.6:
        return 0.68
    if coverage >= 0.5:
        return 0.58
    if coverage > 0:
        return 0.45
    return 0.3


def _term_aliases(term: str) -> tuple[str, ...]:
    values = [term]
    for key, aliases in SYNONYMS.items():
        group = (key, *aliases)
        if term in group:
            values.extend(
                value
                for value in group
                if value == term or value not in AMBIGUOUS_REVERSE_ALIASES
            )
    return tuple(dict.fromkeys(values))


def _chinese_terms(value: str) -> list[str]:
    occupied = [False] * len(value)
    positioned: list[tuple[int, str]] = []
    for start in range(len(value)):
        if occupied[start]:
            continue
        term = next(
            (candidate for candidate in KNOWN_QUERY_TERMS if value.startswith(candidate, start)),
            "",
        )
        if not term:
            continue
        positioned.append((start, term))
        for index in range(start, start + len(term)):
            occupied[index] = True

    start = 0
    while start < len(value):
        if occupied[start]:
            start += 1
            continue
        end = start + 1
        while end < len(value) and not occupied[end]:
            end += 1
        fragment = value[start:end]
        cursor = start
        for piece in fragment.split("的"):
            piece_start = value.find(piece, cursor, end) if piece else cursor
            cursor = piece_start + len(piece) + 1
            if len(piece) > 2 and piece.startswith("在"):
                piece_start += 1
                piece = piece[1:]
            if len(piece) == 1 and piece in "的在里中和与":
                continue
            if len(piece) >= 4:
                positioned.extend(
                    (piece_start + index, piece[index:index + 2])
                    for index in range(0, len(piece), 2)
                    if len(piece[index:index + 2]) > 1
                )
            elif len(piece) > 1:
                positioned.append((piece_start, piece))
        start = end
    return [term for _, term in sorted(positioned, key=lambda item: item[0])]


def _query_groups(query: str) -> list[tuple[str, ...]]:
    normalized = query.strip().lower()
    for phrase in STOP_PHRASES:
        normalized = normalized.replace(phrase, " ")
    parts = re.findall(r"[a-z0-9][a-z0-9._-]*|[\u4e00-\u9fff]+", normalized)
    terms: list[str] = []
    for part in parts:
        if re.fullmatch(r"[\u4e00-\u9fff]+", part):
            terms.extend(_chinese_terms(part))
        elif len(part) > 1:
            terms.append(part)
    groups: list[tuple[str, ...]] = []
    seen: set[str] = set()
    for term in terms[:8]:
        if term in seen:
            continue
        aliases = _term_aliases(term)
        groups.append(aliases)
        seen.add(term)
    return groups


def _fts_expression(query: str) -> str:
    # 复用 _query_groups 的停用词清理与同义词展开，把任意用户输入转成合法的 FTS5 表达式，
    # 供 MATCH 抛 OperationalError（未闭合引号、纯停用词等）时重试，而不是直接退到 LIKE 全表扫。
    terms = [alias for group in _query_groups(query) for alias in group]
    return " OR ".join(f'"{term.replace(chr(34), chr(34) * 2)}"' for term in terms)


# search() 结果构造实际使用的列（见 results 组装）。extracted_text 体积大（整篇文本），
# 不再随候选行物化，仅对进入最终排序页的候选单独补取（见 search() 中的回填逻辑）。
FILE_COLUMNS = "id, library_id, name, relative_path, kind, mime_type, size, mtime_ns, width, height, duration, ai_caption"
FILE_COLUMNS_F = ", ".join(f"f.{column}" for column in FILE_COLUMNS.split(", "))

# profile 对单条候选得分的最大影响：+0.28 覆盖 +0.18 精确 +0.08 文件名 +0.14 全覆盖奖励，
# 反向最多 -0.08 零覆盖 -0.06 截图惩罚；两者之和即任意候选相对截断线的最大可逆转分差。
PROFILE_MAX_SWING = 0.28 + 0.18 + 0.08 + 0.14 + 0.08 + 0.06


def _match_profile(
    row: dict[str, Any],
    groups: list[tuple[str, ...]],
    query: str,
    compact_groups: list[list[tuple[str, str]]] | None = None,
    compact_query: str | None = None,
) -> dict[str, Any]:
    name = str(row.get("name") or "")
    path = str(row.get("relative_path") or "")
    caption = str(row.get("ai_caption") or "")
    content = str(row.get("extracted_text") or "")
    combined = _compact("\n".join((name, path, caption, content)))
    # 别名的 _compact 结果是查询级常量，由 search() 入口预算一次传入，
    # 避免在每行×每组×每别名上重复跑正则
    if compact_groups is None:
        compact_groups = [[(alias, _compact(alias)) for alias in group] for group in groups]
    matched_aliases: list[str] = []
    for compact_aliases in compact_groups:
        match = next(
            (alias for alias, compact in compact_aliases if compact and compact in combined),
            "",
        )
        if match:
            matched_aliases.append(match)
    coverage = len(matched_aliases) / len(groups) if groups else 0.0
    if compact_query is None:
        compact_query = _compact(query)
    exact = bool(compact_query and compact_query in combined)
    compact_name = _compact(name)
    name_match = any(
        compact and compact in compact_name
        for compact_aliases in compact_groups
        for _, compact in compact_aliases
    )
    return {
        "coverage": coverage,
        "matched": matched_aliases,
        "exact": exact,
        "name_match": name_match,
        "screenshot": name.lower().startswith(("screenshot", "screen_", "截屏", "截图"))
        or any(marker in caption or marker in content for marker in SCREENSHOT_CONTENT_MARKERS),
    }


class SearchService:
    def __init__(self, database: Database, ai: LocalAIClient, vectors: VectorStore):
        self.database = database
        self.ai = ai
        self.vectors = vectors
        self.multimodal = None

    def _files_by_ids(self, file_ids: list[int], columns: str = FILE_COLUMNS, *,
                      filter_sql: tuple[str, list[Any]] | None = None) -> dict[int, dict[str, Any]]:
        # 按 id 批量取回文件行建 dict，替代逐条 get_file（每条新开连接）的 N+1；
        # SQLite 单条语句变量上限 999，按 900 分批
        result: dict[int, dict[str, Any]] = {}
        unique = list(dict.fromkeys(int(file_id) for file_id in file_ids))
        clause, params = filter_sql or ("", [])
        filters = f" AND ({clause})" if clause else ""
        for start in range(0, len(unique), 900):
            batch = unique[start:start + 900]
            placeholders = ",".join("?" for _ in batch)
            for row in self.database.fetchall(
                f"""SELECT {columns} FROM files f WHERE id IN ({placeholders}) AND status != 'missing'
                    AND library_id IN (SELECT id FROM libraries WHERE enabled=1){filters}""", [*batch, *params]
            ):
                result[int(row["id"])] = row
        return result

    def _lexical(
        self,
        match_query: str,
        kind: str,
        limit: int,
        library_ids: list[int] | None = None,
        like_terms: list[str] | None = None,
        file_ids: list[int] | None = None,
        filter_sql: tuple[str, list[Any]] | None = None,
        allow_like: bool = True,
    ) -> list[dict[str, Any]]:
        filters = " AND f.status != 'missing' AND f.library_id IN (SELECT id FROM libraries WHERE enabled=1)"
        if kind:
            filters += " AND f.kind = ?"
        params: list[Any] = [match_query]
        if kind:
            params.append(kind)
        if library_ids is not None:
            if not library_ids:
                return []
            filters += f" AND f.library_id IN ({','.join('?' for _ in library_ids)})"
            params.extend(library_ids)
        if file_ids is not None:
            if not file_ids:
                return []
            filters += f" AND f.id IN ({','.join('?' for _ in file_ids)})"
            params.extend(file_ids)
        if filter_sql is not None:
            clause, clause_params = filter_sql
            filters += f" AND ({clause})"
            params.extend(clause_params)
        params.append(limit)
        fts_sql = (
            f"""SELECT {FILE_COLUMNS_F}, files_fts.rank AS rank
                    FROM files_fts CROSS JOIN files f ON f.id = files_fts.rowid
                    WHERE files_fts MATCH ?
                      AND files_fts.rank MATCH 'bm25(7.0,3.0,1.0,3.5)'
                      {filters} ORDER BY files_fts.rank LIMIT ?"""
        )
        try:
            rows = self.database.fetchall(fts_sql, params)
        except sqlite3.OperationalError:
            rows = []
            cleaned = _fts_expression(match_query)
            if cleaned and cleaned != match_query:
                try:
                    rows = self.database.fetchall(fts_sql, [cleaned, *params[1:]])
                except sqlite3.OperationalError:
                    rows = []
        if rows:
            return rows
        if not allow_like:
            return []

        # LIKE 兜底成本极高（模糊扫描整表），整个搜索过程只允许第一组执行一次。
        # 长度 >= 3 的词 FTS5 本身能覆盖内容列，兜底只扫 name/relative_path 两个短列；
        # 长度 < 3 的词（如双字中文）超出 trigram 的最小匹配长度，FTS 结构性无法命中，
        # 这些词的兜底必须保留 extracted_text/ai_caption，否则短词搜索会整体漏结果。
        terms = list(dict.fromkeys(term for term in (like_terms or [match_query]) if term))
        if not terms:
            return []
        clauses = []
        like_params: list[Any] = []
        for term in terms:
            pattern = f"%{term}%"
            if len(term) < 3:
                clauses.append("(f.name LIKE ? OR f.relative_path LIKE ? OR f.extracted_text LIKE ? OR f.ai_caption LIKE ?)")
                like_params.extend([pattern, pattern, pattern, pattern])
            else:
                clauses.append("(f.name LIKE ? OR f.relative_path LIKE ?)")
                like_params.extend([pattern, pattern])
        if kind:
            like_params.append(kind)
        if library_ids is not None:
            like_params.extend(library_ids)
        if file_ids is not None:
            like_params.extend(file_ids)
        if filter_sql is not None:
            like_params.extend(filter_sql[1])
        like_params.append(limit)
        return self.database.fetchall(
            f"""SELECT {FILE_COLUMNS_F}, 1.0 AS rank FROM files f WHERE ({' OR '.join(clauses)})
                {filters} ORDER BY f.mtime_ns DESC LIMIT ?""",
            like_params,
        )

    def search(
        self,
        query: str,
        kind: str = "",
        limit: int = 40,
        library_ids: list[int] | None = None,
        precise: bool = False,
        file_ids: list[int] | None = None,
        offset: int = 0,
        semantic: bool = True,
        filter_sql: tuple[str, list[Any]] | None = None,
        media_first: bool = False,
    ) -> dict[str, Any]:
        started = time.monotonic()
        policy = "f.id NOT IN (SELECT file_id FROM excluded_project_files)"
        if self.database.has_ai_exclusions():
            filter_sql = (f"({filter_sql[0]}) AND {policy}", filter_sql[1]) if filter_sql else (policy, [])
            live_filter = filter_sql
        elif semantic:
            # An exclusion can be added while inference runs. Check in the
            # existing candidate read without expanding every file ID up front.
            policy = f"(NOT EXISTS (SELECT 1 FROM project_nas_settings WHERE exclude_ai=1) OR {policy})"
            live_filter = (f"({filter_sql[0]}) AND {policy}", filter_sql[1]) if filter_sql else (policy, [])
        else:
            live_filter = filter_sql
        timings: dict[str, float] = {}
        page_size = max(1, limit)
        offset = max(0, offset)
        candidate_limit = max(80, min(1000, (page_size + offset) * 5))
        rows: dict[int, dict[str, Any]] = {}
        allowed_file_ids = set(file_ids) if file_ids is not None else None
        # Explicit IDs never override scope filters (including AI-excluded projects).
        # Both vector backends must receive the intersection and recheck their hits.
        if allowed_file_ids and filter_sql is not None and semantic:
            clause, params = filter_sql
            requested = sorted(allowed_file_ids)
            allowed_file_ids.clear()
            for start in range(0, len(requested), 900):
                batch = requested[start:start + 900]
                placeholders = ",".join("?" for _ in batch)
                allowed_file_ids.update(int(row["id"]) for row in self.database.fetchall(
                    f"SELECT f.id FROM files f WHERE f.id IN ({placeholders}) AND ({clause})", [*batch, *params]
                ))
        scores: dict[int, float] = {}
        snippets: dict[int, str] = {}
        match_times: dict[int, float] = {}
        match_pages: dict[int, int] = {}
        sources: dict[int, set[str]] = {}
        semantic_requested = bool(semantic)
        prefer_media = bool(media_first and semantic_requested and kind in {'image','video','audio'}
                            and self.multimodal and self.multimodal.enabled)

        def fetch_media():
            begin = time.monotonic()
            try:
                media_filter = sorted(allowed_file_ids) if allowed_file_ids is not None else None
                if media_filter is None and filter_sql is not None:
                    clause, params = filter_sql
                    media_filter = [int(row["id"]) for row in self.database.fetchall(
                        f"SELECT f.id FROM files f WHERE {clause}", params)]
                hits = []
                if media_filter is None:
                    hits = self.multimodal.search(query, candidate_limit, kind, library_ids)
                else:
                    for start in range(0, len(media_filter), 2000):
                        hits.extend(self.multimodal.search(
                            query, candidate_limit, kind, library_ids, media_filter[start:start + 2000]))
                return hits, media_filter
            finally:
                timings['media_ms'] = round((time.monotonic() - begin) * 1000, 2)

        # Only overlap independent text/vector reads in the existing media-first
        # mode. Candidate merging and ranking retain their original order.
        media_future = _prefetch_media(fetch_media) if prefer_media else None
        lexical_started = time.monotonic()
        # Start the independently scoped media lookup before tokenizing the query.
        if semantic and self.multimodal and self.multimodal.enabled and kind in ("", "image", "video"):
            positive, excluded = split_exclusions(query)
        else:
            positive, excluded = query, []
        groups = _query_groups(positive)
        compact_query = _compact(positive)
        compact_groups = [[(alias, _compact(alias)) for alias in group] for group in groups]
        screenshot_intent = any(marker in query.lower() for marker in SCREENSHOT_QUERY_MARKERS)
        # 唯一的 LIKE 兜底挂在第一组上：词取原始查询 + 全部组的别名，
        # 后续各组（allow_like=False）不再各自触发全表模糊扫描。
        fallback_terms = [positive, *(alias for group in groups for alias in group)]
        # A lone hyphenated identifier is never a valid bare FTS5 phrase. Use
        # the same quoted fallback directly; a failed MATCH otherwise closes
        # the SQLite reader and discards its prepared statements on every call.
        single_term = (len(groups) == 1 and len(groups[0]) == 1 and groups[0][0] == positive.lower()
                       and re.fullmatch(r"[a-zA-Z0-9\u4e00-\u9fff]+(?:[._-][a-zA-Z0-9]+)*", positive))
        primary = f'"{groups[0][0]}"' if single_term else positive
        lexical_batches = [
            self._lexical(
                primary, kind, candidate_limit, library_ids, fallback_terms, file_ids, filter_sql=filter_sql
            )
        ]
        group_limit = max(20, (limit + offset) * 2)
        for aliases in groups:
            expression = " OR ".join(f'"{alias.replace(chr(34), chr(34) * 2)}"' for alias in aliases)
            if expression == primary and group_limit <= candidate_limit:
                # Preserve the original two fusion weights. LIKE fallback
                # rows (rank=1) were not returned by the second, FTS-only pass.
                first = lexical_batches[0]
                lexical_batches.append(first[:group_limit] if first and first[0]["rank"] != 1.0 else [])
                continue
            lexical_batches.append(
                self._lexical(
                    expression, kind, group_limit, library_ids, list(aliases), file_ids,
                    filter_sql=filter_sql, allow_like=False,
                )
            )

        for batch_index, batch in enumerate(lexical_batches):
            weight = 1.2 if batch_index == 0 else 0.75
            for position, row in enumerate(batch):
                file_id = int(row["id"])
                rows[file_id] = row
                scores[file_id] = scores.get(file_id, 0.0) + weight / (24 + position)
                sources.setdefault(file_id, set()).add("全文")
                if file_id not in snippets:
                    # extracted_text 已不随候选物化，此处先按 caption 生成；
                    # 进入最终排序页的候选会在回填文本后按原公式重算（见下方 profiled 循环）
                    text = row.get("extracted_text") or ""
                    snippets[file_id] = _highlight(
                        row["ai_caption"] or text,
                        next((alias for group in groups for alias in group if alias in (row["ai_caption"] or text)), query),
                    )

        timings['lexical_ms'] = round((time.monotonic() - lexical_started) * 1000, 2)

        semantic_used = False
        semantic_scores: dict[int, float] = {}
        multimodal_scores: dict[int, float] = {}
        multimodal_used = False
        def add_qwen_candidates():
            nonlocal allowed_file_ids, semantic_used
            if semantic_requested and self.ai.settings.embedding_base_url and self.ai.settings.embedding_model:
                try:
                    embedding_query = self.ai.embedding_query(query) if hasattr(self.ai, "embedding_query") else query
                    embedding = self.ai.embeddings([embedding_query], interactive=True)[0]
                    # 过滤条件下推：SQL 过滤（filter_sql）只在这里物化一次 id 列表供向量过滤用，
                    # 不再拼进词法查询的 IN；超过 Qdrant 单批上限时按 2000 分批原生 filter，
                    # 避免旧逻辑超过 2000 个 id 就静默放弃过滤导致的召回丢失。
                    vector_id_filter: list[int] | None = None
                    if allowed_file_ids is not None:
                        vector_id_filter = sorted(allowed_file_ids)
                    elif filter_sql is not None:
                        clause, clause_params = filter_sql
                        id_rows = self.database.fetchall(f"SELECT f.id FROM files f WHERE {clause}", clause_params)
                        allowed_file_ids = {int(row["id"]) for row in id_rows}
                        vector_id_filter = sorted(allowed_file_ids)
                    hits: list[dict[str, Any]] = []
                    if vector_id_filter is not None:
                        for start in range(0, len(vector_id_filter), 2000):
                            chunk = vector_id_filter[start:start + 2000]
                            if chunk:
                                hits.extend(self.vectors.search(embedding, candidate_limit, kind, library_ids, chunk))
                    else:
                        hits = self.vectors.search(embedding, candidate_limit, kind, library_ids, None)
                    best_hits: dict[int, dict[str, Any]] = {}
                    for hit in hits:
                        payload = hit.get("payload", {})
                        file_id = int(payload["file_id"])
                        if allowed_file_ids is not None and file_id not in allowed_file_ids:
                            continue
                        if file_id not in best_hits or float(hit.get("score") or 0) > float(best_hits[file_id].get("score") or 0):
                            best_hits[file_id] = hit
                    semantic = sorted(best_hits.values(), key=lambda hit: float(hit.get("score") or 0), reverse=True)
                    semantic_used = True
                    # 语义候选未命中词法结果时一次批量取回，替代逐条 get_file 的 N+1
                    prefetched = self._files_by_ids(
                        [int(hit.get("payload", {})["file_id"]) for hit in semantic], filter_sql=live_filter
                    )
                    for position, hit in enumerate(semantic):
                        payload = hit.get("payload", {})
                        file_id = int(payload["file_id"])
                        if file_id not in rows:
                            row = prefetched.get(file_id)
                            if not row:
                                continue
                            if library_ids is not None and int(row["library_id"]) not in library_ids:
                                continue
                            rows[file_id] = row
                        similarity = max(0.0, min(1.0, float(hit.get("score") or 0)))
                        semantic_scores[file_id] = similarity
                        scores[file_id] = scores.get(file_id, 0.0) + 1.15 / (24 + position) + similarity * 0.18
                        sources.setdefault(file_id, set()).add("语义")
                        snippets[file_id] = payload.get("content", "")[:500]
                        if payload.get("source_label"):
                            sources.setdefault(file_id, set()).add(str(payload["source_label"]))
                        if payload.get("start_time") is not None and file_id not in match_times:
                            match_times[file_id] = float(payload["start_time"])
                except Exception:
                    semantic_used = False

        if not prefer_media:
            add_qwen_candidates()

        if semantic_requested and self.multimodal and self.multimodal.enabled:
            try:
                media_hits, media_filter = media_future.result() if media_future is not None else fetch_media()
                ids = [int(hit["payload"]["file_id"]) for hit in media_hits]
                # Small image pages need the short image text for corroboration.
                # Fetch it in the same read as freshness and visibility metadata.
                # Keep large result windows and documents on the narrow path.
                columns = FILE_COLUMNS
                if kind == "image" and len(ids) <= min(128, max(offset + page_size, 8)):
                    columns += ", CASE WHEN kind='image' THEN extracted_text END AS extracted_text"
                prefetched = self._files_by_ids(ids, columns, filter_sql=live_filter)
                media_allowed = set(media_filter) if media_filter is not None else None
                best_media = {}
                for hit in media_hits:
                    payload = hit.get("payload") or {}
                    file_id = int(payload["file_id"])
                    row = prefetched.get(file_id)
                    if not row or (library_ids is not None and int(row["library_id"]) not in library_ids):
                        continue
                    if (kind and row["kind"] != kind) or (media_allowed is not None and file_id not in media_allowed):
                        continue
                    if (payload.get("library_id", row["library_id"]) != row["library_id"]
                            or payload.get("kind", row["kind"]) != row["kind"]
                            or int(payload.get("mtime_ns") or 0) != int(row["mtime_ns"])
                            or int(payload.get("size") or 0) != int(row["size"])):
                        continue
                    if file_id not in best_media or hit["score"] > best_media[file_id]["score"]:
                        best_media[file_id] = hit
                for position, hit in enumerate(sorted(best_media.values(), key=lambda item: item["score"], reverse=True)):
                    payload = hit["payload"]
                    file_id = int(payload["file_id"])
                    row = prefetched[file_id]
                    rows[file_id] = row
                    similarity = max(0.0, min(1.0, float(hit["score"])))
                    if row["kind"] == "document" and type(payload.get("page_number")) is int:
                        if 1 <= payload["page_number"] <= PAGE_LIMIT:
                            match_pages[file_id] = payload["page_number"]
                    multimodal_scores[file_id] = similarity
                    scores[file_id] = scores.get(file_id, 0) + 1.2 / (24 + position) + similarity * 0.35
                    sources.setdefault(file_id, set()).add("素材语义")
                    sources[file_id].add(payload.get("source_label") or "直接素材")
                    if file_id not in snippets or not snippets[file_id]:
                        snippets[file_id] = payload.get("content") or "直接素材语义匹配"
                    if payload.get("start_time") is not None:
                        match_times[file_id] = float(payload["start_time"])
                multimodal_used = bool(best_media)
            except Exception:
                # A unavailable new service must not take down the established text search.
                logger.warning("素材语义检索暂不可用", exc_info=True)

        if prefer_media and not multimodal_used:
            add_qwen_candidates() # Empty, stale or failed media results retain Qwen fallback.

        profiles: dict[int, dict[str, Any]] = {}
        feedback_rows = self.database.fetchall(
            """SELECT file_id, verdict, COUNT(*) AS count FROM file_feedback
               WHERE query = ? GROUP BY file_id, verdict""",
            (query.strip(),),
        )
        feedback: dict[int, float] = {}
        for item in feedback_rows:
            file_id = int(item["file_id"])
            direction = 1 if item["verdict"] == "relevant" else -1 if item["verdict"] == "irrelevant" else 0
            feedback[file_id] = feedback.get(file_id, 0.0) + direction * min(0.2, 0.06 * int(item["count"]))
        # 先加与 profile 无关的分（多来源奖励、反馈），得到基础分排序
        for file_id in rows:
            score = scores.get(file_id, 0.0)
            if len(sources.get(file_id, set())) > 1:
                score += 0.03
            scores[file_id] = score + feedback.get(file_id, 0.0)
        # profile 只对可能进入最终排序页（含重排前 8 名）的候选计算：按基础分排序后，
        # 截断线为第 K 名基础分减去 profile 最大可逆转分差，线外候选无论如何进不了页面，
        # 跳过计算且不影响排序结果
        cutoff = max(offset + page_size, 8)
        if len(rows) <= cutoff:
            profiled_ids = rows.keys()
        else:
            threshold = sorted((scores[fid] for fid in rows), reverse=True)[cutoff - 1] - PROFILE_MAX_SWING
            profiled_ids = {fid for fid in rows if scores[fid] >= threshold}
        # 只为这些候选回填 extracted_text（profile 内容匹配与 snippet/evidence 需要），
        # 避免随全部候选物化整篇文本
        missing_text = [file_id for file_id in profiled_ids if "extracted_text" not in rows[file_id]]
        fresh = self._files_by_ids(missing_text, "id, library_id, kind, size, mtime_ns, extracted_text",
                                   filter_sql=live_filter)
        for file_id in missing_text:
            row = fresh.get(file_id)
            if row is None or any(row[k] != rows[file_id][k] for k in ("library_id", "kind", "size", "mtime_ns")):
                # A lexical hit may have vanished or lost access during inference.
                del rows[file_id]
                multimodal_scores.pop(file_id, None)
                continue
            rows[file_id]["extracted_text"] = row["extracted_text"]
        for file_id in profiled_ids:
            if file_id not in rows:
                continue
            row = rows[file_id]
            profile = _match_profile(row, groups, positive, compact_groups, compact_query)
            profiles[file_id] = profile
            score = scores.get(file_id, 0.0)
            score += profile["coverage"] * 0.28
            score += 0.18 if profile["exact"] else 0.0
            score += 0.08 if profile["name_match"] else 0.0
            if len(groups) > 1:
                if profile["coverage"] == 1:
                    score += 0.14
                elif profile["coverage"] == 0 and file_id not in multimodal_scores:
                    score -= 0.08
            if profile["screenshot"] and not screenshot_intent:
                score -= 0.06
            scores[file_id] = score
            if file_id not in semantic_scores and file_id not in multimodal_scores:
                # 纯词法行的 snippet 在合并阶段缺少 extracted_text，这里按原公式用完整文本重算；
                # 语义行的 snippet 来自向量 payload，不依赖 extracted_text
                text = row.get("extracted_text") or ""
                snippets[file_id] = _highlight(
                    row["ai_caption"] or text,
                    next((alias for group in groups for alias in group if alias in (row["ai_caption"] or text)), query),
                )

        ordered = sorted(rows.values(), key=lambda row: scores.get(int(row["id"]), -math.inf), reverse=True)
        rerank_scores: dict[int, float] = {}
        rerank_reasons: dict[int, str] = {}
        precise_used = False
        if precise and ordered:
            candidates = []
            # A text-only reranker cannot disprove a direct image/audio match using a missing caption.
            for row in [row for row in ordered if int(row["id"]) not in multimodal_scores][:4]:
                file_id = int(row["id"])
                candidates.append({
                    "id": file_id,
                    "name": row["name"],
                    "path": row["relative_path"],
                    "kind": row["kind"],
                    "content": snippets.get(file_id) or row["ai_caption"] or row.get("extracted_text") or "",
                })
            try:
                if not candidates:
                    raise ValueError("仅有直接素材匹配，无文字候选需要重排")
                reranked = self.ai.rerank(query, candidates)
                for file_id, item in reranked.items():
                    if file_id in scores:
                        profile = profiles.get(file_id, {})
                        coverage = float(profile.get("coverage") or 0)
                        reason = str(item.get("reason") or "")
                        rerank_score = float(item["score"])
                        if len(groups) > 1:
                            rerank_score *= 0.45 + 0.55 * coverage
                            if coverage < 1:
                                rerank_score = min(rerank_score, _partial_coverage_cap(coverage))
                            if any(
                                marker in reason
                                for marker in ("非生日", "非聚会", "不涉及", "不是", "不属于", "无关", "不符合", "完全无")
                            ):
                                rerank_score = min(rerank_score, 0.2)
                            elif any(marker in reason for marker in ("未显示", "未明确", "只满足", "仅")):
                                rerank_score = min(rerank_score, 0.45)
                        if profile.get("screenshot") and not screenshot_intent:
                            rerank_score *= 0.85
                        rerank_scores[file_id] = rerank_score
                        rerank_reasons[file_id] = reason
                        scores[file_id] = scores[file_id] * 0.35 + rerank_score * 0.65
                        sources.setdefault(file_id, set()).add("精准重排")
                precise_used = bool(rerank_scores)
                ordered = sorted(rows.values(), key=lambda row: scores.get(int(row["id"]), -math.inf), reverse=True)
            except Exception:
                precise_used = False

        # Apply to all visual candidates, including those outside the text-profile window.
        visual_reranked = 0
        if multimodal_scores or excluded:
            filename_query = bool(re.search(r"(?:\.[a-zA-Z0-9]{2,5}$|(?:IMG|VID|DSC)[_-]?\d)", query.strip(), re.I))
            adjustments = {} if filename_query else visual_adjustments(
                positive, groups, [_term_aliases(term) for term in excluded], ordered, multimodal_scores
            )
            for file_id, similarity in multimodal_scores.items():
                filename_hit = filename_query and query.casefold() in rows[file_id]["name"].casefold()
                scores[file_id] = similarity + feedback.get(file_id, 0) + int(filename_hit)
            for file_id, (change, reason) in adjustments.items():
                # Never offset explicit user feedback with automated evidence.
                if change * feedback.get(file_id, 0) < 0:
                    continue
                scores[file_id] += change
                rerank_reasons[file_id] = "。".join(filter(None, (rerank_reasons.get(file_id), reason)))
                sources[file_id].add("画面核对")
                visual_reranked += 1
            ordered = sorted(rows.values(), key=lambda row: scores.get(int(row["id"]), 0), reverse=True)

        total_candidates = len(ordered)
        selected = ordered[offset:offset + page_size]
        raw_values = [scores.get(int(row["id"]), 0.0) for row in selected]
        high = max(raw_values, default=1.0)
        low = min(raw_values, default=0.0)
        results = []
        for row in selected:
            file_id = int(row["id"])
            if high > low:
                confidence = 0.2 + 0.75 * (scores[file_id] - low) / (high - low)
            else:
                confidence = min(0.95, max(0.05, scores.get(file_id, 0.0)))
            profile = profiles.get(file_id, {})
            if file_id not in multimodal_scores and precise_used and len(groups) > 1 and float(profile.get("coverage") or 0) < 1:
                confidence = min(confidence, _partial_coverage_cap(float(profile.get("coverage") or 0)))
            if precise_used and any(
                marker in rerank_reasons.get(file_id, "")
                for marker in ("未显示", "未明确", "无关", "不符合", "只满足", "仅")
            ):
                confidence = min(confidence, 0.45)
            results.append({
                "id": file_id,
                "name": row["name"],
                "path": row["relative_path"],
                "kind": row["kind"],
                "mime_type": row["mime_type"],
                "size": row["size"],
                "mtime_ns": row["mtime_ns"],
                "width": row["width"],
                "height": row["height"],
                "duration": row["duration"],
                "caption": row["ai_caption"],
                "snippet": snippets.get(file_id, ""),
                "evidence": snippets.get(file_id) or row["ai_caption"] or row.get("extracted_text") or "",
                "match_time": match_times.get(file_id),
                "match_page": match_pages.get(file_id),
                "source_label": next(
                    (value for value in sources.get(file_id, set()) if value not in {"全文", "语义", "精准重排", "画面核对"}),
                    "",
                ),
                "sources": sorted(sources.get(file_id, set())),
                "score": scores.get(file_id, 0.0),
                "confidence": max(0.0, min(1.0, confidence)),
                "matched_terms": profiles.get(file_id, {}).get("matched", []),
                "coverage": float(profiles.get(file_id, {}).get("coverage") or 0),
                "rerank_reason": rerank_reasons.get(file_id, ""),
                "semantic_score": semantic_scores.get(file_id),
                "multimodal_score": multimodal_scores.get(file_id),
            })
        return {
            "query": query,
            "timings_ms": {**timings, "total_ms": round((time.monotonic() - started) * 1000, 2)},
            "semantic": semantic_used,
            "multimodal": multimodal_used,
            "visual_reranked": visual_reranked,
            "retrieval_strategy": "media_first" if prefer_media and multimodal_used else "hybrid_fallback" if prefer_media else "hybrid",
            "multimodal_available": bool(self.multimodal and self.multimodal.enabled),
            "precise": precise_used,
            "terms": [group[0] for group in groups],
            "total": total_candidates,
            "offset": offset,
            "limit": page_size,
            "has_more": offset + len(selected) < total_candidates,
            "results": results,
        }

    def visual_results(self,hits,kind,limit,library_ids=None,exclude_id=None,*,reference=None):
        candidate_ids = [int(h.get('payload',{}).get('file_id',0)) for h in hits]
        indexed = exclude_id is not None and kind in ('image', 'visual') and reference is None
        if indexed:
            candidate_ids.append(exclude_id)
        candidates = self.database.allowed_index_files(candidate_ids)
        columns = 'id,name,kind,mime_type,size,mtime_ns,width,height,duration,relative_path,ai_caption,library_id,status,path'
        if indexed:
            columns += ',content_hash,quick_hash,perceptual_hash'
        files = self._files_by_ids(candidates, columns)
        results=[];seen=set()
        enabled_libraries={row['id'] for row in self.database.fetchall('SELECT id FROM libraries WHERE enabled=1')}
        for hit in sorted(hits, key=similarity_hit_key):
            payload=hit.get('payload') or {};file_id=int(payload.get('file_id') or 0);row=files.get(file_id)
            if not row or row['status']=='missing' or file_id==exclude_id or file_id in seen or row['library_id'] not in enabled_libraries:continue
            if library_ids is not None and row['library_id'] not in library_ids:continue
            if (payload.get("library_id", row["library_id"]) != row["library_id"]
                    or payload.get("kind", row["kind"]) != row["kind"]):
                continue
            if kind != "audio" and payload.get("source_label") == "视频音轨":
                continue
            if row["kind"] == "document":
                page = payload.get("page_number")
                if not supports_pages(row) or type(page) is not int or not 1 <= page <= PAGE_LIMIT:
                    continue
            if kind in ("visual", ""):
                if row["kind"] not in {"image", "video", "document"}:continue
            elif kind and row['kind']!=kind:continue
            if row['mtime_ns']!=payload.get('mtime_ns') or row['size']!=payload.get('size'):continue
            seen.add(file_id)
            score=float(hit['score'])
            results.append({**{k:row[k] for k in ['id','name','kind','mime_type','size','mtime_ns','width','height','duration']},
                'path':row['relative_path'],'caption':row['ai_caption'],'snippet':row['ai_caption'] or payload.get('content',''),
                'match_page':page if row["kind"] == "document" else None,
                'match_time':payload.get('start_time'),'sources':['以图搜图'],'score':score,'confidence':max(0,min(1,score)),
                'multimodal_score':score,'matched_terms':[],'coverage':0,'rerank_reason':''})
            if len(results)>=(max(WINDOW,limit) if reference or indexed else limit):break
        if reference and kind in ('image','visual') and self.multimodal:
            from app.services.visual_reference import prefer_reference
            prefer_reference(reference, results, files, self.multimodal.settings)
        elif indexed and exclude_id in files:
            source = files[exclude_id]
            if library_ids is None or source['library_id'] in library_ids:
                prefer_indexed_copy(source, results, files)
        results = results[:limit]
        return {'query':'以图搜图','total':len(results),'results':results,'multimodal':True,'semantic':True,'precise':False}

    def similar(
        self,
        file_id: int,
        kind: str = "",
        limit: int = 20,
        library_ids: list[int] | None = None,
        file_ids: list[int] | None = None,
    ) -> dict[str, Any]:
        vector = None if self.database.ai_excluded(file_id) else self.vectors.representative_vector(file_id)
        if not vector:
            return {"file_id": file_id, "semantic": False, "total": 0, "results": []}
        window = max(80, limit * 5)
        permitted = set(file_ids) if file_ids is not None else None
        if file_ids is None:
            hits = sorted(self.vectors.search(vector, window, kind, library_ids), key=similarity_hit_key)
        else:
            hits = []
            for start in range(0, len(file_ids), 2000):
                hits.extend(self.vectors.search(vector, window, kind, library_ids, file_ids[start:start+2000]))
                hits.sort(key=similarity_hit_key)
                del hits[window:]
        enabled = {r["id"] for r in self.database.fetchall("SELECT id FROM libraries WHERE enabled=1")}
        # 候选一次批量取回（SELECT * 保持原有完整字段），替代逐条 get_file 的 N+1
        prefetched = self._files_by_ids(
            self.database.allowed_index_files([
                candidate_id
                for hit in hits
                if (candidate_id := int((hit.get("payload") or {}).get("file_id") or 0)) and candidate_id != file_id
            ]),
            "*",
        )
        rows: list[tuple[dict[str, Any], float, dict[str, Any]]] = []
        seen = {file_id}
        for hit in hits:
            payload = hit.get("payload") or {}
            candidate_id = int(payload.get("file_id") or 0)
            if not candidate_id or candidate_id in seen:
                continue
            row = prefetched.get(candidate_id)
            if not row or row["status"] == "missing" or row["library_id"] not in enabled:
                continue
            if permitted is not None and candidate_id not in permitted:
                continue
            if library_ids is not None and row["library_id"] not in library_ids:
                continue
            if kind and row["kind"] != kind:
                continue
            seen.add(candidate_id)
            rows.append((row, max(0.0, min(1.0, float(hit.get("score") or 0))), payload))
            if len(rows) >= limit:
                break
        results = []
        for row, similarity, payload in rows:
            results.append({
                "id": int(row["id"]),
                "name": row["name"],
                "path": row["relative_path"],
                "kind": row["kind"],
                "mime_type": row["mime_type"],
                "size": row["size"],
                "mtime_ns": row["mtime_ns"],
                "width": row["width"],
                "height": row["height"],
                "duration": row["duration"],
                "caption": row["ai_caption"],
                "snippet": str(payload.get("content") or row["ai_caption"] or row["extracted_text"])[:500],
                "evidence": str(payload.get("content") or row["ai_caption"] or row["extracted_text"])[:500],
                "match_time": payload.get("start_time"),
                "sources": ["相似内容"],
                "score": similarity,
                "confidence": similarity,
                "semantic_score": similarity,
                "matched_terms": [],
                "coverage": 1.0,
                "rerank_reason": "",
            })
        return {"file_id": file_id, "semantic": True, "total": len(results), "results": results}
