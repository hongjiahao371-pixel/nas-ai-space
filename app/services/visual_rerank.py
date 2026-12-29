"""Bounded, local corroboration of already authorized visual search hits.

Never open a file, look up a new candidate, or infer absence from a missing
caption. Scores from the embedding model stay available unchanged to callers.
"""
from __future__ import annotations

import re
import unicodedata
from itertools import islice

WINDOW = 5
_EXCLUDE = re.compile(
    r"(?:排除|不要|不包含|不含|不带|\b(?:without|exclude|not)\s+|(?<!\S)-(?=[a-z\u4e00-\u9fff]))"
    r"\s*([^\s,，。;；、]+)", re.I
)
_NEGATION = re.compile(r"(?:没有|未见|未显示|不含|不是|无|\bno|\bnot|\bwithout)\s*$")
_DASHES = str.maketrans("‐‑‒–—−", "------")
_HAS_DASH = re.compile("[‐‑‒–—−]")


def _canonical(value: str) -> str:
    if value.isascii():
        return value
    text = unicodedata.normalize("NFKC", value)
    return text.translate(_DASHES) if _HAS_DASH.search(text) else text


def _normalized(value: str) -> str:
    return _canonical(value).casefold()


def split_exclusions(query: str) -> tuple[str, list[str]]:
    """Only interpret explicit exclusions, never a hyphen inside an identifier."""
    query = _canonical(query)
    negative = []

    def separate(match):
        negative.append(match[1].casefold())
        return " "

    positive = _EXCLUDE.sub(separate, query, count=6).strip(" ,，。;；、")
    return (positive, negative) if negative and positive else (query, [])


def _identifier(term: str) -> bool:
    return bool(4 <= len(term) <= 48 and re.fullmatch(r"[a-z0-9]+(?:[._-][a-z0-9]+)*", term)
                and re.search("[a-z]", term) and re.search("[0-9]", term))


def _mention(text: str, word: str) -> int:
    """Affirmed (1), expressly negated (-1), or unknown (0)."""
    if not word or word not in text:
        return 0
    pattern = re.escape(word)
    if _identifier(word):
        # Do not confirm a prefix of a dotted SKU. A sentence-ending dot is OK.
        pattern = rf"(?<![a-z0-9_-])(?<![a-z0-9]\.){pattern}(?![a-z0-9_-]|\.[a-z0-9])"
    elif word.isascii():
        pattern = rf"(?<![a-z0-9]){pattern}(?![a-z0-9])"
    result = 0
    for match in re.finditer(pattern, text):
        if not _NEGATION.search(text[max(0, match.start()-16):match.start()]):
            return 1
        result = -1
    return result


def _evidence(text: str, aliases: tuple[str, ...]) -> int:
    # Prefer the literal word. A weak alias cannot override its explicit denial.
    for word in aliases:
        state = _mention(text, word)
        if state:
            return state
    return 0


def visual_adjustments(query, groups, excluded, ordered, similarities):
    """Check five visual leaders plus up to five already profiled textual leaders.

    A caption can break a near tie but cannot trump a clearly different scene.
    Explicit IDs are stronger evidence than generic words in a model caption.
    """
    if not groups or not (similarities or excluded):
        return {}
    leaders = set(islice(similarities, WINDOW))
    leaders.update(islice((r["id"] for r in ordered if r["kind"] in ("image", "video")
                           and (excluded or r["id"] in similarities)), WINDOW))
    if not leaders:
        return {}
    positive = _normalized(query).strip()
    groups = [tuple(map(_normalized, group)) for group in groups]
    excluded = [tuple(map(_normalized, group)) for group in excluded]
    identifiers = [i for i, group in enumerate(groups) if _identifier(group[0])]
    adjustments = {}
    for row in ordered:
        if not leaders:
            break
        fid = row["id"]
        if fid not in leaders:
            continue
        leaders.remove(fid)
        if row["kind"] not in ("image", "video"):
            continue
        # Transcripts and full-document text cannot confirm a particular frame or page.
        caption = (row.get("ai_caption") or "")[:2048]
        ocr = (row.get("extracted_text") or "")[:4096] if row["kind"] == "image" else ""
        if not caption and not ocr:
            continue
        text = _normalized(caption + "。" + ocr)
        states = [_evidence(text, group) for group in groups]
        if any(_evidence(text, group) == 1 for group in excluded):
            adjustments[fid] = (-.14, "已索引的画面文字或描述包含排除项")
        elif fid not in similarities:
            # In lexical fallback only demote explicit conflicts. Positive words
            # already contributed to the text score and must not be counted twice.
            continue
        elif -1 in states:
            adjustments[fid] = (-.06, "画面描述明确否定了查询内容")
        elif identifiers:
            if all(states[i] == 1 for i in identifiers):
                adjustments[fid] = (.18, "画面文字或描述命中完整编号")
        elif all(state == 1 for state in states):
            if excluded:
                adjustments[fid] = (.06, "画面文字或描述命中正向条件")
            elif positive in text:
                adjustments[fid] = (.024, "画面文字或描述命中完整短语")
            else:
                adjustments[fid] = (.012, "画面文字或描述覆盖查询词")
    return adjustments


def _fingerprint_match(source, other) -> bool:
    """Require both a textured 48-bit gradient and a close RGB565 average."""
    a, b = source["perceptual_hash"], other["perceptual_hash"]
    if not all(re.fullmatch(r"[0-9a-f]{16}", value or "") for value in (a, b)):
        return False
    if not all(row["width"] and row["height"] for row in (source, other)):
        return False
    ratio = (source["width"] * other["height"]) / (other["width"] * source["height"])
    if not .97 <= ratio <= 1.03:
        return False
    left, right = int(a, 16), int(b, 16)
    if not 8 <= (left >> 16).bit_count() <= 40 or ((left ^ right) >> 16).bit_count() > 2:
        return False
    return all(abs(((left >> shift) & mask) - ((right >> shift) & mask)) <= tolerance
               for shift, mask, tolerance in ((11, 31, 1), (5, 63, 2), (0, 31, 1)))


def prefer_indexed_copy(source, results, files):
    """Confirm a copy or a near duplicate inside a fixed prefix, without reading originals."""
    if len(results) < 2 or source["kind"] != "image":
        return
    winner = (0, 0)
    for position, item in enumerate(results[:WINDOW]):
        other = files[item["id"]]
        if other["kind"] != "image":
            continue
        margin = results[0]["score"] - item["score"]
        full = (re.fullmatch("[0-9a-f]{64}", source["content_hash"] or "")
                and source["content_hash"] == other["content_hash"])
        # Existing quick hashes include the complete bytes only up to 1 MiB.
        small = (0 < source["size"] <= 1024**2 and not (source["content_hash"] and other["content_hash"])
                 and re.fullmatch("[0-9a-f]{32}", source["quick_hash"] or "")
                 and source["quick_hash"] == other["quick_hash"])
        if source["size"] == other["size"] and (full or small):
            winner = (2, position)
            break
        if not winner[0] and item["score"] >= .8 and margin <= .025 and _fingerprint_match(source, other):
            winner = (1, position)
    priority, position = winner
    if position:
        item = results.pop(position)
        item["sources"].append("相同文件" if priority == 2 else "画面指纹匹配")
        results.insert(0, item)
