"""PyMuPDF PDF rendering, selectable text-layer extraction, cropping, and native annotation writer."""

from __future__ import annotations

import base64
import html
import io
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading
import time
from typing import Any

from PIL import Image
import pymupdf

from .library import ANNOTATED_SUBDIR_NAME, CROPS_DIR, DEFAULT_LIBRARY_ROOT, ensure_data_dirs

DEFAULT_ANNOT_AUTHOR = os.environ.get("PAPER_COMPANION_AUTHOR", "Reader").strip() or "Reader"
CROP_MAX_AGE_SECONDS = 7 * 86400
CROP_MAX_FILES = 100

_DOC_LOCKS_GUARD = threading.Lock()
_DOC_LOCKS: dict[str, threading.Lock] = {}


def _get_doc_lock(path: Path) -> threading.Lock:
    key = str(path.resolve()).lower()
    with _DOC_LOCKS_GUARD:
        lock = _DOC_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _DOC_LOCKS[key] = lock
        return lock

COLOR_MAP: dict[str, tuple[float, float, float]] = {
    "yellow": (1.0, 0.93, 0.42),
    "blue": (0.64, 0.88, 0.99),
    "coral": (1.0, 0.74, 0.68),
    "green": (0.68, 0.94, 0.74),
}

NOTE_HEX_MAP: dict[str, str] = {
    "blue": "#1b3c6e",
    "red": "#8e2c1c",
    "green": "#1d5e3a",
}


def _annot_color_hex(annot: pymupdf.Annot) -> str:
    colors = annot.colors or {}
    rgb = colors.get("stroke") or colors.get("fill")
    if isinstance(rgb, (list, tuple)) and len(rgb) >= 3:
        r, g, b = [max(0, min(255, int(round(c * 255)))) for c in rgb[:3]]
        return f"#{r:02x}{g:02x}{b:02x}"
    return "#fbbc05"


def _extract_annotations(page: pymupdf.Page) -> list[dict[str, Any]]:
    pw = page.rect.width or 1.0
    ph = page.rect.height or 1.0
    result: list[dict[str, Any]] = []
    for annot in page.annots() or []:
        info = annot.info or {}
        atype = annot.type[1] if annot.type else "Annot"
        content = (info.get("content") or "").strip()
        if not content and atype == "FreeText":
            try:
                rc = page.parent.xref_get_key(annot.xref, "RC")[1]
                if rc and rc != "null":
                    content = html.unescape(re.sub(r"<[^>]+>", "", rc)).strip()
            except Exception:
                content = ""
            if not content:
                content = html.unescape(re.sub(r"<[^>]+>", "", info.get("subject") or "")).strip()
        rect = annot.rect
        # Try extracting underlying highlighted text for Highlights/Underlines
        excerpt = ""
        if atype in ("Highlight", "Underline", "Squiggly", "StrikeOut"):
            try:
                excerpt = page.get_textbox(rect).strip().replace("\n", " ")[:180]
            except Exception:
                excerpt = ""
        result.append(
            {
                "xref": annot.xref,
                "type": atype,
                "author": info.get("title") or "",
                "content": content,
                "excerpt": excerpt,
                "color": _annot_color_hex(annot),
                "rect": [
                    round(rect.x0 / pw, 5),
                    round(rect.y0 / ph, 5),
                    round(rect.x1 / pw, 5),
                    round(rect.y1 / ph, 5),
                ],
            }
        )
    return result


def _extract_selectable_lines(page: pymupdf.Page) -> list[dict[str, Any]]:
    """Extract normalized line-level text boxes for clean mouse drag-selection overlay."""
    pw = page.rect.width or 1.0
    ph = page.rect.height or 1.0
    lines_out: list[dict[str, Any]] = []
    data = page.get_text("dict")
    for block in data.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            spans = line.get("spans", [])
            text = "".join(s.get("text", "") for s in spans)
            if not text.strip():
                continue
            x0, y0, x1, y1 = line["bbox"]
            if x1 <= x0 or y1 <= y0:
                continue
            lines_out.append(
                {
                    "t": text,
                    "r": [
                        round(max(0.0, x0 / pw), 5),
                        round(max(0.0, y0 / ph), 5),
                        round(min(1.0, x1 / pw), 5),
                        round(min(1.0, y1 / ph), 5),
                    ],
                }
            )
    return lines_out


def get_doc_meta(pdf_path: str | Path) -> dict[str, Any]:
    """Return fast page count and aspect ratio for every page (for zero-jump continuous scroll)."""
    path = Path(pdf_path)
    if not path.is_file():
        raise FileNotFoundError(f"PDF 文件不存在：{path}")
    pages_meta: list[dict[str, Any]] = []
    with pymupdf.open(path) as doc:
        for i, page in enumerate(doc):
            pw = page.rect.width or 1.0
            ph = page.rect.height or 1.414
            pages_meta.append(
                {
                    "page_num": i + 1,
                    "width": round(pw, 2),
                    "height": round(ph, 2),
                    "aspect_ratio": round(ph / pw, 4),
                }
            )
    return {
        "path": str(path.resolve()),
        "name": path.name,
        "page_count": len(pages_meta),
        "pages": pages_meta,
    }


def render_page(pdf_path: str | Path, page_num: int = 1, dpi: int = 140) -> dict[str, Any]:
    """Render one page as a compact base64 JPEG plus selectable text layer and native annotations."""
    path = Path(pdf_path)
    if not path.is_file():
        raise FileNotFoundError(f"PDF 文件不存在：{path}")

    dpi = max(90, min(200, int(dpi)))
    with pymupdf.open(path) as doc:
        page_count = len(doc)
        if page_count == 0:
            raise ValueError("PDF 页数为 0")
        idx = max(0, min(page_count - 1, int(page_num) - 1))
        page = doc[idx]
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)

        # Adaptive JPEG quality so single-page payload always stays comfortably below 1 MiB MCP App cap
        buf = io.BytesIO()
        quality = 86
        img.save(buf, format="JPEG", quality=quality, optimize=True)
        if buf.tell() > 360_000:
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=76, optimize=True)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")

        lines = _extract_selectable_lines(page)
        annots = _extract_annotations(page)
        pw, ph = page.rect.width, page.rect.height

    return {
        "path": str(path.resolve()),
        "name": path.name,
        "page_num": idx + 1,
        "page_count": page_count,
        "width": round(pw, 2),
        "height": round(ph, 2),
        "aspect_ratio": round(ph / pw, 4) if pw else 1.414,
        "image_data_uri": f"data:image/jpeg;base64,{b64}",
        "lines": lines,
        "annotations": annots,
    }


def _cleanup_crop_cache(
    out_dir: Path,
    *,
    max_age_seconds: int = CROP_MAX_AGE_SECONDS,
    max_files: int = CROP_MAX_FILES,
) -> None:
    """Remove expired (>7 days) or excess (>100 newest) PNG crops to bound disk usage."""
    if not out_dir.is_dir():
        return
    now = time.time()
    entries: list[tuple[float, Path]] = []
    for p in out_dir.glob("*.png"):
        if not p.is_file():
            continue
        try:
            mtime = p.stat().st_mtime
        except OSError:
            continue
        if max_age_seconds >= 0 and (now - mtime) > max_age_seconds:
            p.unlink(missing_ok=True)
            continue
        entries.append((mtime, p))
    if max_files >= 0 and len(entries) > max_files:
        entries.sort(key=lambda item: item[0], reverse=True)
        for _, old_path in entries[max_files:]:
            old_path.unlink(missing_ok=True)


def crop_region(
    pdf_path: str | Path,
    page_num: int,
    norm_rect: list[float],
    dpi: int = 220,
    crops_dir: Path | None = None,
) -> dict[str, Any]:
    """Crop a high-DPI PNG region (formula/figure) and extract underlying text."""
    ensure_data_dirs()
    out_dir = crops_dir or CROPS_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    _cleanup_crop_cache(out_dir)
    path = Path(pdf_path)
    if not path.is_file():
        raise FileNotFoundError(f"PDF 文件不存在：{path}")
    if len(norm_rect) != 4:
        raise ValueError("norm_rect 必须是 [x0, y0, x1, y1]")
    x0, y0, x1, y1 = [max(0.0, min(1.0, float(v))) for v in norm_rect]
    if x1 - x0 < 0.01 or y1 - y0 < 0.01:
        raise ValueError("框选区域过小，请拖动稍大一些的区域")

    with pymupdf.open(path) as doc:
        idx = max(0, min(len(doc) - 1, int(page_num) - 1))
        page = doc[idx]
        pw, ph = page.rect.width, page.rect.height
        clip = pymupdf.Rect(x0 * pw, y0 * ph, x1 * pw, y1 * ph)
        pix = page.get_pixmap(clip=clip, dpi=max(150, min(300, int(dpi))), alpha=False)
        ts = int(time.time() * 1000)
        safe_stem = re.sub(r"[^0-9a-zA-Z\u4e00-\u9fff_-]+", "_", path.stem)[:40] or "crop"
        crop_file = out_dir / f"{safe_stem}_p{idx+1}_{ts}.png"
        pix.save(str(crop_file))
        _cleanup_crop_cache(out_dir)
        extracted_text = page.get_textbox(clip).strip()

        # Also create compact preview thumbnail for side-pane popup
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        img.thumbnail((640, 420))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=84, optimize=True)
        preview_uri = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

    return {
        "crop_path": str(crop_file.resolve()),
        "page_num": idx + 1,
        "width_px": pix.width,
        "height_px": pix.height,
        "extracted_text": extracted_text[:2000],
        "preview_data_uri": preview_uri,
    }


def _search_phrase_rects(page: pymupdf.Page, phrase: str) -> list[pymupdf.Rect]:
    """Find line-grouped rects for EN/CJK phrase across line wraps."""
    norm_q = re.sub(r"\s+", "", phrase)
    if not norm_q:
        return []
    # Fast path for standard search_for
    direct = page.search_for(phrase)
    if direct:
        return direct

    chars: list[str] = []
    bboxes: list[pymupdf.Rect] = []
    raw = page.get_text("rawdict")
    for b in raw.get("blocks", []):
        if b.get("type") != 0:
            continue
        for line in b.get("lines", []):
            for span in line.get("spans", []):
                for ch in span.get("chars", []):
                    c = ch.get("c", "")
                    if c.strip():
                        chars.append(c)
                        bboxes.append(pymupdf.Rect(ch["bbox"]))
    full = "".join(chars)
    idx = full.find(norm_q)
    if idx < 0:
        return []
    matched = bboxes[idx : idx + len(norm_q)]
    rects: list[pymupdf.Rect] = []
    cur: pymupdf.Rect | None = None
    for r in matched:
        if cur is None:
            cur = pymupdf.Rect(r)
        elif abs(r.y0 - cur.y0) < 5.5 and r.x0 >= cur.x0 - 2.5:
            cur |= r
        else:
            rects.append(cur)
            cur = pymupdf.Rect(r)
    if cur is not None:
        rects.append(cur)
    return rects


def _resolve_writable_target(pdf_path: Path, lib_root: Path | None = None) -> tuple[Path, bool]:
    """Compute writable target inside 已阅标注/ (preserving relative subdir to prevent same-name collisions)."""
    root = (lib_root or DEFAULT_LIBRARY_ROOT).resolve()
    resolved = pdf_path.resolve()
    try:
        rel = resolved.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"仅允许操作文献目录 {root} 内的 PDF 文件") from exc
    if ANNOTATED_SUBDIR_NAME in rel.parts:
        return resolved, False
    ann_dir_raw = root / ANNOTATED_SUBDIR_NAME
    ann_dir_raw.mkdir(parents=True, exist_ok=True)
    ann_dir = ann_dir_raw.resolve()
    try:
        ann_dir.relative_to(root)
    except ValueError as exc:
        raise ValueError("已阅标注目录路径非法（不允许符号链接逃逸）") from exc
    sub_dir_raw = (ann_dir / rel.parent) if rel.parent != Path(".") else ann_dir
    sub_dir_raw.mkdir(parents=True, exist_ok=True)
    sub_dir = sub_dir_raw.resolve()
    try:
        sub_dir.relative_to(ann_dir)
    except ValueError as exc:
        raise ValueError("批注子目录路径非法（不允许符号链接逃逸）") from exc
    target = (sub_dir / f"{resolved.stem}_批注版.pdf").resolve()
    try:
        target.relative_to(sub_dir)
    except ValueError as exc:
        raise ValueError("批注目标路径非法（不允许符号链接逃逸）") from exc
    return target, True


def _ensure_cloned_under_lock(src: Path, target: Path, needs_clone: bool) -> None:
    """Copy raw PDF into 已阅标注/ safely while holding the target document lock."""
    if needs_clone and not target.exists():
        shutil.copy2(src.resolve(), target)


def _save_pdf_atomic(doc: pymupdf.Document, target: Path) -> None:
    fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), prefix=f".{target.stem}_", suffix=".tmp.pdf")
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        doc.save(str(tmp_path), garbage=3, deflate=True)
        doc.close()
        last_exc: Exception | None = None
        for attempt in range(6):
            try:
                os.replace(tmp_path, target)
                last_exc = None
                break
            except PermissionError as exc:
                last_exc = exc
                time.sleep(0.03 * (attempt + 1))
        if last_exc is not None:
            raise last_exc
    except Exception:
        try:
            doc.close()
        except Exception:
            pass
        tmp_path.unlink(missing_ok=True)
        raise


def add_highlight_annotation(
    pdf_path: str | Path,
    page_num: int,
    *,
    norm_rects: list[list[float]] | None = None,
    quote_text: str = "",
    note: str = "",
    color: str = "yellow",
    author: str = DEFAULT_ANNOT_AUTHOR,
    lib_root: Path | None = None,
) -> dict[str, Any]:
    """Write a native PDF highlight annotation (with Chinese popup note) cleanly."""
    src = Path(pdf_path)
    if not src.is_file():
        raise FileNotFoundError(f"PDF 文件不存在：{src}")
    target, cloned = _resolve_writable_target(src, lib_root=lib_root)
    rgb = COLOR_MAP.get(color, COLOR_MAP["yellow"])

    with _get_doc_lock(target):
        _ensure_cloned_under_lock(src, target, cloned)
        doc = pymupdf.open(target)
        try:
            idx = max(0, min(len(doc) - 1, int(page_num) - 1))
            page = doc[idx]
            pw, ph = page.rect.width, page.rect.height
            rects: list[pymupdf.Rect] = []
            if norm_rects:
                for nr in norm_rects:
                    if len(nr) == 4:
                        r = pymupdf.Rect(nr[0] * pw, nr[1] * ph, nr[2] * pw, nr[3] * ph)
                        if r.width > 1 and r.height > 1:
                            rects.append(r)
            if not rects and quote_text.strip():
                rects = _search_phrase_rects(page, quote_text.strip())
            if not rects:
                raise ValueError("未能定位到高亮区域，请重新划选文本或提供更精确的原文片段")

            annot = page.add_highlight_annot(rects)
            annot.set_colors(stroke=rgb)
            annot.set_info(title=author, content=note.strip())
            annot.update()
            xref = annot.xref
        except Exception:
            doc.close()
            raise

        _save_pdf_atomic(doc, target)
    return {
        "target_path": str(target),
        "cloned_to_annotated": cloned,
        "page_num": idx + 1,
        "xref": xref,
        "color": color,
        "note": note.strip(),
    }


def add_margin_note_annotation(
    pdf_path: str | Path,
    page_num: int,
    *,
    note: str,
    position: str = "bottom",
    tone: str = "blue",
    author: str = DEFAULT_ANNOT_AUTHOR,
    lib_root: Path | None = None,
) -> dict[str, Any]:
    """Write a clean borderless Chinese FreeText note into the page top or bottom margin."""
    text = note.strip()
    if not text:
        raise ValueError("批注内容不能为空")
    src = Path(pdf_path)
    if not src.is_file():
        raise FileNotFoundError(f"PDF 文件不存在：{src}")
    target, cloned = _resolve_writable_target(src, lib_root=lib_root)
    hex_color = NOTE_HEX_MAP.get(tone, NOTE_HEX_MAP["blue"])

    with _get_doc_lock(target):
        _ensure_cloned_under_lock(src, target, cloned)
        doc = pymupdf.open(target)
        try:
            idx = max(0, min(len(doc) - 1, int(page_num) - 1))
            page = doc[idx]
            pw, ph = page.rect.width, page.rect.height
            if position == "top":
                rect = pymupdf.Rect(50, 14, pw - 50, 56)
            else:
                rect = pymupdf.Rect(50, ph - 52, pw - 50, ph - 10)
            style = (
                f"font-family: 'Microsoft YaHei', 'PingFang SC', 'Noto Sans CJK SC', sans-serif; "
                f"font-size: 8.1pt; line-height: 1.30; color: {hex_color};"
            )
            safe_richtext = html.escape(text).replace("\n", "<br/>")
            annot = page.add_freetext_annot(
                rect,
                safe_richtext,
                richtext=True,
                style=style,
                fill_color=None,
                border_color=None,
                border_width=0,
            )
            annot.set_info(title=author, content=text)
            annot.update()
            xref = annot.xref
        except Exception:
            doc.close()
            raise

        _save_pdf_atomic(doc, target)
    return {
        "target_path": str(target),
        "cloned_to_annotated": cloned,
        "page_num": idx + 1,
        "xref": xref,
        "position": position,
    }


def delete_annotation(
    pdf_path: str | Path,
    page_num: int,
    xref: int,
    *,
    lib_root: Path | None = None,
) -> dict[str, Any]:
    """Delete a native PDF annotation by xref on the given page."""
    root = (lib_root or DEFAULT_LIBRARY_ROOT).resolve()
    target = Path(pdf_path).resolve()
    try:
        rel = target.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"仅允许操作文献目录 {root} 内的 PDF 文件") from exc
    if ANNOTATED_SUBDIR_NAME not in rel.parts:
        raise ValueError("仅允许删除已阅标注目录中的批注，原始文献受保护")
    with _get_doc_lock(target):
        doc = pymupdf.open(target)
        deleted = False
        try:
            idx = max(0, min(len(doc) - 1, int(page_num) - 1))
            page = doc[idx]
            for annot in list(page.annots() or []):
                if annot.xref == int(xref):
                    page.delete_annot(annot)
                    deleted = True
                    break
            if not deleted:
                raise ValueError(f"未在第 {idx+1} 页找到 xref={xref} 的批注")
        except Exception:
            doc.close()
            raise
        _save_pdf_atomic(doc, target)
    return {"deleted": True, "page_num": idx + 1, "xref": int(xref)}
