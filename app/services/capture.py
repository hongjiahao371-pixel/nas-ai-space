"""Validation for project-scoped browser capture metadata and standalone SVGs."""
from __future__ import annotations

import json
import base64
import binascii
import io
from pathlib import Path
import re
from typing import Mapping
from urllib.parse import unquote
from xml.etree import ElementTree

from app.services.workspaces import normalize_project_tags


def capture_metadata(headers: Mapping[str, str]) -> tuple[list[str], int | None]:
    encoded = headers.get('x-capture-tags', '[]')
    if len(encoded) > 8000:
        raise ValueError('采集标签过长')
    try:
        tags = json.loads(unquote(encoded))
    except (ValueError, TypeError) as exc:
        raise ValueError('标签格式无效') from exc
    if not isinstance(tags, list) or len(tags) > 20 or any(not isinstance(tag, str) for tag in tags):
        raise ValueError('最多添加 20 个文字标签')
    tags = list(normalize_project_tags(tags).values())
    raw_folder = headers.get('x-capture-folder', '')
    if not raw_folder:
        return tags, None
    if not re.fullmatch(r'[1-9][0-9]{0,17}', raw_folder):
        raise ValueError('目标文件夹无效')
    return tags, int(raw_folder)


def validate_capture_svg(path: Path) -> None:
    if path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError('SVG 超过 8 MB')
    try:
        markup = path.read_text(encoding='utf-8-sig')
        if re.search(r'<!\s*(DOCTYPE|ENTITY)\b|@import\b|<\?(?!xml\s)', markup, re.I):
            raise ValueError('SVG 只能包含内嵌内容')
        root = ElementTree.fromstring(markup)
        if root.tag not in {'svg', '{http://www.w3.org/2000/svg}svg'}:
            raise ValueError('文件不是 SVG 图片')
        for index, node in enumerate(root.iter()):
            if index > 50000:
                raise ValueError('SVG 元素过多')
            tag = node.tag.rsplit('}', 1)[-1].lower()
            if tag in {'script', 'foreignobject', 'iframe', 'object', 'embed', 'animate', 'set', 'animatetransform', 'animatemotion'}:
                raise ValueError('SVG 不允许脚本、动画或嵌入网页')
            values = [node.text or ''] if tag == 'style' else []
            for key, value in node.attrib.items():
                attribute = key.rsplit('}', 1)[-1].lower()
                if attribute.startswith('on') or attribute in {'src', 'base'}:
                    raise ValueError('SVG 不允许执行脚本或读取外部资源')
                if attribute == 'href' and not (value.strip().startswith('#') or re.match(r'^data:image/(png|jpeg|gif|webp);base64,', value, re.I)):
                    raise ValueError('SVG 只能引用内部元素或内嵌图片')
                if attribute == 'href' and value.lower().startswith('data:'):
                    from PIL import Image
                    try:
                        content = base64.b64decode(value.split(',', 1)[1], validate=True)
                        with Image.open(io.BytesIO(content)) as embedded:
                            if embedded.format not in {'PNG', 'JPEG', 'GIF', 'WEBP'} or embedded.width * embedded.height > 40_000_000:
                                raise ValueError('SVG 内嵌图片格式或尺寸无效')
                            embedded.verify()
                    except (binascii.Error, Image.DecompressionBombError) as exc:
                        raise ValueError('SVG 内嵌图片无效') from exc
                values.append(value)
            for value in values:
                # CSS escapes and comments cannot disguise a remote URL in standalone captures.
                if '\\' in value or '/*' in value:
                    raise ValueError('SVG 样式包含不支持的转义，请改用截图')
                for target in re.findall(r'url\(\s*([^)]*)\)', value, re.I):
                    target = target.strip().strip('"\'')
                    if not target.startswith('#'):
                        raise ValueError('SVG 样式不能读取外部资源')
        from app.services.extractors import _render_svg_preview
        preview = path.with_name(path.name + '.validate.jpg')
        try:
            _render_svg_preview(path, preview, 256)
        finally:
            preview.unlink(missing_ok=True)
    except (UnicodeError, ElementTree.ParseError, OSError, RuntimeError) as exc:
        raise ValueError('SVG 图片无效或已损坏') from exc
