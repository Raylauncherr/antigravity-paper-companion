"""Paper library discovery, EN/ZH pairing, and structured reading guide storage."""

from __future__ import annotations

import base64
import binascii
import gc
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading
import time
from typing import Any

import pymupdf

DEFAULT_LIBRARY_ROOT = Path(
    os.environ.get("PAPER_LIBRARY_ROOT") or (Path.home() / "Documents" / "PaperCompanionLibrary")
)
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("PAPER_COMPANION_DATA_DIR") or str(BASE_DIR / "data"))
GUIDES_DIR = DATA_DIR / "guides"
CROPS_DIR = DATA_DIR / "crops"
TRASH_DIR = DATA_DIR / "trash"
ANNOTATED_SUBDIR_NAME = "已阅标注"
IMPORT_SUBDIR_NAME = "导入文献"
MAX_IMPORT_CHUNKS = 2000
MAX_IMPORT_BYTES = 200 * 1024 * 1024  # 200 MiB
UPLOAD_TTL_SECONDS = 1800  # 30 minutes
_SAFE_KEY_RE = re.compile(r"^[0-9a-zA-Z\u4e00-\u9fff_-]{1,128}$")
_WINDOWS_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)
_STATE_LOCK = threading.Lock()
_UPLOAD_LOCK = threading.Lock()
_UPLOAD_SESSIONS: dict[str, dict[str, Any]] = {}


def ensure_data_dirs(data_dir: Path | None = None) -> None:
    base = data_dir or DATA_DIR
    (base / "guides").mkdir(parents=True, exist_ok=True)
    (base / "crops").mkdir(parents=True, exist_ok=True)
    (base / "trash").mkdir(parents=True, exist_ok=True)


def _is_within_root(target: Path, root: Path) -> bool:
    try:
        target.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _safe_guide_path(paper_key: str, data_dir: Path | None = None) -> Path:
    """Validate paper_key and return a guaranteed in-bounds guide JSON path."""
    key = str(paper_key or "").strip()
    if not key or key in (".", "..") or not _SAFE_KEY_RE.fullmatch(key):
        raise ValueError(f"非法的 paper_key：{paper_key!r}")
    guides_dir = ((data_dir or DATA_DIR) / "guides").resolve()
    candidate = (guides_dir / f"{key}.json").resolve()
    try:
        candidate.relative_to(guides_dir)
    except ValueError as exc:
        raise ValueError(f"非法的导读路径：{paper_key!r}") from exc
    return candidate


def _norm_key(filename: str) -> str:
    """Derive a canonical paper key so EN/ZH/annotated variants share one guide."""
    stem = Path(filename).stem
    # Strip common version/language suffixes
    stem = re.sub(
        r"[_-]?(英文批注版|中文翻译批注版|中文译本|批注版|已阅标注|EN|ZH)$",
        "",
        stem,
        flags=re.IGNORECASE,
    )
    stem = re.sub(r"[_-]?\d{4}\.\d{4,5}(v\d+)?$", "", stem)
    stem = re.sub(r"^\d+[_-]+", "", stem)
    key = re.sub(r"[^0-9a-zA-Z\u4e00-\u9fff]+", "_", stem).strip("_").lower()
    if not key:
        return hashlib.sha1(filename.encode("utf-8")).hexdigest()[:12]
    return key[:120]


def _detect_variant(path: Path) -> str:
    name = path.name
    if "中文" in name:
        return "zh_annotated" if "批注" in name else "zh"
    if "英文批注" in name or "批注" in name:
        return "en_annotated"
    return "en_raw"


def _variant_label(variant: str) -> str:
    return {
        "zh_annotated": "中文批注版",
        "zh": "中文译本",
        "en_annotated": "英文批注版",
        "en_raw": "英文原版",
    }.get(variant, "PDF")


def doc_id_for_path(path: Path) -> str:
    norm = str(path.resolve()).lower()
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:16]


def _state_file(data_dir: Path | None = None) -> Path:
    return (data_dir or DATA_DIR) / "reader_state.json"


def _default_reader_state() -> dict[str, Any]:
    return {
        "custom_order": [],
        "last_opened": None,
        "doc_positions": {},
    }


def _read_state_unlocked(data_dir: Path | None = None) -> dict[str, Any]:
    path = _state_file(data_dir)
    if not path.is_file():
        return _default_reader_state()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return _default_reader_state()
    except (OSError, ValueError):
        return _default_reader_state()
    custom_order = raw.get("custom_order")
    if not isinstance(custom_order, list):
        custom_order = []
    doc_positions = raw.get("doc_positions")
    if not isinstance(doc_positions, dict):
        doc_positions = {}
    last_opened = raw.get("last_opened")
    if not isinstance(last_opened, dict):
        last_opened = None
    return {
        "custom_order": [str(x) for x in custom_order if isinstance(x, str) and x],
        "last_opened": last_opened,
        "doc_positions": doc_positions,
    }


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.stem}_", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _write_state_unlocked(state: dict[str, Any], data_dir: Path | None = None) -> None:
    ensure_data_dirs(data_dir)
    _write_json_atomic(_state_file(data_dir), state)


def load_reader_state(data_dir: Path | None = None) -> dict[str, Any]:
    with _STATE_LOCK:
        return _read_state_unlocked(data_dir)


def get_reader_state_summary(
    items: list[dict[str, Any]] | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    state = load_reader_state(data_dir)
    valid_ids = {it["doc_id"] for it in items} if items is not None else None
    custom_order = state["custom_order"]
    doc_positions = state["doc_positions"]
    last_opened = state["last_opened"]

    if valid_ids is not None:
        custom_order = [did for did in custom_order if did in valid_ids]
        doc_positions = {
            did: pos for did, pos in doc_positions.items() if did in valid_ids and isinstance(pos, dict)
        }
        if not last_opened or last_opened.get("doc_id") not in valid_ids:
            # Fall back to most recently updated valid document position
            fallback = None
            for pos in doc_positions.values():
                if not fallback or int(pos.get("updated_at") or 0) > int(fallback.get("updated_at") or 0):
                    fallback = pos
            last_opened = fallback

    return {
        "has_custom_order": bool(custom_order),
        "custom_order": custom_order,
        "last_opened": last_opened,
        "doc_positions": doc_positions,
    }


def save_custom_order(
    doc_ids: list[str],
    root: Path | None = None,
    data_dir: Path | None = None,
) -> list[str]:
    """Persist user-defined library order; pass empty list to reset to default sorting."""
    items = scan_library(root=root, data_dir=data_dir)
    valid_ids = {it["doc_id"] for it in items}
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw_id in doc_ids:
        did = str(raw_id or "").strip()
        if did and did in valid_ids and did not in seen:
            seen.add(did)
            cleaned.append(did)
    with _STATE_LOCK:
        state = _read_state_unlocked(data_dir)
        state["custom_order"] = cleaned
        _write_state_unlocked(state, data_dir)
    return cleaned


def save_reading_position(
    doc_id: str,
    page_num: int = 1,
    page_offset_ratio: float = 0.0,
    scroll_ratio: float = 0.0,
    layout_mode: str = "scroll",
    zoom_pct: int = 100,
    drawer_tab: str | None = None,
    bilingual_mode: bool | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Persist last opened document and exact scroll/reading position."""
    did = str(doc_id or "").strip()
    if not did:
        raise ValueError("doc_id 不能为空")
    pno = max(1, int(page_num or 1))
    por = max(0.0, min(1.0, float(page_offset_ratio or 0.0)))
    sr = max(0.0, min(1.0, float(scroll_ratio or 0.0)))
    lm = layout_mode if layout_mode in ("scroll", "single") else "scroll"
    zp = max(50, min(300, int(zoom_pct or 100)))
    now = int(time.time())

    with _STATE_LOCK:
        state = _read_state_unlocked(data_dir)
        prev_last = state.get("last_opened") if isinstance(state.get("last_opened"), dict) else {}
        tab_val = drawer_tab if drawer_tab in ("none", "guide", "annots", "library") else prev_last.get("drawer_tab")
        entry = {
            "doc_id": did,
            "page_num": pno,
            "page_offset_ratio": round(por, 5),
            "scroll_ratio": round(sr, 5),
            "layout_mode": lm,
            "zoom_pct": zp,
            "updated_at": now,
        }
        if bilingual_mode is not None:
            entry["bilingual_mode"] = bool(bilingual_mode)
        state["doc_positions"][did] = entry
        last_entry = dict(entry)
        if tab_val:
            last_entry["drawer_tab"] = tab_val
        state["last_opened"] = last_entry
        _write_state_unlocked(state, data_dir)
        return last_entry


def delete_document(
    doc_id_or_path: str,
    root: Path | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Safely remove a PDF from the library by moving it into data/trash/ and cleaning reader state."""
    lib_root = (root or DEFAULT_LIBRARY_ROOT).resolve()
    doc_meta = resolve_doc(doc_id_or_path, root=lib_root)
    src = Path(doc_meta["path"]).resolve()
    if not _is_within_root(src, lib_root):
        raise ValueError(f"仅允许删除文献目录 {lib_root} 内的 PDF 文件")
    if not src.is_file():
        raise FileNotFoundError(f"文件不存在：{src}")

    ensure_data_dirs(data_dir)
    trash_dir = (data_dir or DATA_DIR) / "trash"
    stamp = int(time.time())
    dest = trash_dir / f"{stamp}_{src.name}"
    idx = 2
    while dest.exists():
        dest = trash_dir / f"{stamp}_{idx}_{src.name}"
        idx += 1
    shutil.move(str(src), str(dest))

    removed_id = doc_meta["doc_id"]
    with _STATE_LOCK:
        state = _read_state_unlocked(data_dir)
        state["custom_order"] = [did for did in state["custom_order"] if did != removed_id]
        state["doc_positions"].pop(removed_id, None)
        if isinstance(state.get("last_opened"), dict) and state["last_opened"].get("doc_id") == removed_id:
            fallback = None
            for pos in state["doc_positions"].values():
                if isinstance(pos, dict) and (
                    not fallback or int(pos.get("updated_at") or 0) > int(fallback.get("updated_at") or 0)
                ):
                    fallback = pos
            state["last_opened"] = fallback
        _write_state_unlocked(state, data_dir)

    return {
        "deleted": True,
        "doc_id": removed_id,
        "name": doc_meta["name"],
        "trashed_path": str(dest.resolve()),
    }


def scan_library(root: Path | None = None, data_dir: Path | None = None) -> list[dict[str, Any]]:
    """Scan literature root for PDFs and link EN/ZH variants & guide availability."""
    ensure_data_dirs(data_dir)
    lib_root = (root or DEFAULT_LIBRARY_ROOT).resolve()
    if not lib_root.exists():
        return []

    raw_items: list[dict[str, Any]] = []
    guides_dir = (data_dir or DATA_DIR) / "guides"
    for pdf_path in sorted(lib_root.rglob("*.pdf")):
        if not pdf_path.is_file():
            continue
        resolved_pdf = pdf_path.resolve()
        # Prevent symlink escape outside the configured library root
        if not _is_within_root(resolved_pdf, lib_root):
            continue
        rel = resolved_pdf.relative_to(lib_root)
        group = rel.parts[0] if len(rel.parts) > 1 else "根目录"
        st = resolved_pdf.stat()
        key = _norm_key(resolved_pdf.name)
        variant = _detect_variant(resolved_pdf)
        did = doc_id_for_path(resolved_pdf)
        guide_file = guides_dir / f"{key}.json"
        raw_items.append(
            {
                "doc_id": did,
                "paper_key": key,
                "name": resolved_pdf.name,
                "title": Path(resolved_pdf.name).stem,
                "group": group,
                "variant": variant,
                "variant_label": _variant_label(variant),
                "path": str(resolved_pdf),
                "rel_path": str(rel).replace("\\", "/"),
                "size_mb": round(st.st_size / (1024 * 1024), 2),
                "mtime": int(st.st_mtime),
                "has_guide": guide_file.is_file(),
                "is_in_annotated_dir": ANNOTATED_SUBDIR_NAME in rel.parts,
                "siblings": [],
            }
        )

    # Link sibling variants (e.g., EN annotated <-> ZH annotated <-> EN raw)
    by_key: dict[str, list[dict[str, Any]]] = {}
    for item in raw_items:
        by_key.setdefault(item["paper_key"], []).append(item)

    for siblings in by_key.values():
        en_cands = [s for s in siblings if not s["variant"].startswith("zh")]
        zh_cands = [s for s in siblings if s["variant"].startswith("zh")]
        canonical_en = (
            next((s for s in en_cands if s["variant"] == "en_annotated"), None)
            or (en_cands[0] if en_cands else None)
        )
        canonical_zh = (
            next((s for s in zh_cands if s["variant"] == "zh_annotated"), None)
            or (zh_cands[0] if zh_cands else None)
        )
        pair_info = (
            {
                "paper_key": canonical_en["paper_key"],
                "en_doc_id": canonical_en["doc_id"],
                "en_name": canonical_en["name"],
                "en_variant_label": canonical_en["variant_label"],
                "zh_doc_id": canonical_zh["doc_id"],
                "zh_name": canonical_zh["name"],
                "zh_variant_label": canonical_zh["variant_label"],
            }
            if (canonical_en and canonical_zh)
            else None
        )
        for item in siblings:
            item["bilingual_pair"] = pair_info
            if len(siblings) > 1:
                item["siblings"] = [
                    {
                        "doc_id": s["doc_id"],
                        "name": s["name"],
                        "variant": s["variant"],
                        "variant_label": s["variant_label"],
                        "path": s["path"],
                    }
                    for s in siblings
                    if s["doc_id"] != item["doc_id"]
                ]

    state = load_reader_state(data_dir)
    custom_order = state.get("custom_order") or []
    order_index = {did: idx for idx, did in enumerate(custom_order)}

    # Prefer user-defined custom order first; otherwise default annotated-first sorting
    def sort_key(x: dict[str, Any]) -> tuple[int, int, int, int, str]:
        in_ann = 0 if x["is_in_annotated_dir"] else 1
        var_rank = {"zh_annotated": 0, "en_annotated": 1, "zh": 2, "en_raw": 3}.get(x["variant"], 9)
        if x["doc_id"] in order_index:
            return (0, order_index[x["doc_id"]], in_ann, var_rank, x["name"].lower())
        return (1, 0, in_ann, var_rank, x["name"].lower())

    raw_items.sort(key=sort_key)
    return raw_items


def resolve_doc(doc_id_or_path: str, root: Path | None = None) -> dict[str, Any]:
    """Resolve a doc_id or absolute/relative path safely inside library root."""
    lib_root = (root or DEFAULT_LIBRARY_ROOT).resolve()
    items = scan_library(lib_root)
    if not doc_id_or_path:
        if not items:
            raise FileNotFoundError(f"文献目录中未找到 PDF：{lib_root}")
        return items[0]

    for item in items:
        if item["doc_id"] == doc_id_or_path or item["path"].lower() == doc_id_or_path.lower():
            return item

    cand = Path(doc_id_or_path)
    if not cand.is_absolute():
        cand = lib_root / cand
    cand = cand.resolve()
    if cand.is_file() and cand.suffix.lower() == ".pdf":
        # Allow reading PDFs strictly inside library root
        if not _is_within_root(cand, lib_root):
            raise ValueError(f"仅允许访问文献目录 {lib_root} 内的 PDF 文件")
        did = doc_id_for_path(cand)
        for item in items:
            if item["doc_id"] == did:
                return item
    raise FileNotFoundError(f"未找到指定文献：{doc_id_or_path}")


def get_guide(paper_key: str, data_dir: Path | None = None) -> dict[str, Any] | None:
    ensure_data_dirs(data_dir)
    path = _safe_guide_path(paper_key, data_dir=data_dir)
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save_guide(paper_key: str, guide: dict[str, Any], data_dir: Path | None = None) -> dict[str, Any]:
    ensure_data_dirs(data_dir)
    path = _safe_guide_path(paper_key, data_dir=data_dir)
    clean_key = path.stem
    clean = {
        "paper_key": clean_key,
        "title": str(guide.get("title") or clean_key),
        "venue": str(guide.get("venue") or ""),
        "one_liner": str(guide.get("one_liner") or ""),
        "pain_point": str(guide.get("pain_point") or ""),
        "architecture": str(guide.get("architecture") or ""),
        "experiments_hardware": str(guide.get("experiments_hardware") or ""),
        "limitations_ideas": str(guide.get("limitations_ideas") or ""),
        "advisor_pitch": str(guide.get("advisor_pitch") or ""),
        "key_terms": [str(x) for x in (guide.get("key_terms") or []) if str(x).strip()],
        "updated_at": int(time.time()),
    }
    _write_json_atomic(path, clean)
    return clean


def _cleanup_stale_uploads_unlocked(tmp_dir: Path, now: float) -> None:
    stale_ids = [
        uid for uid, meta in _UPLOAD_SESSIONS.items() if (now - float(meta.get("updated_at") or 0)) > UPLOAD_TTL_SECONDS
    ]
    for uid in stale_ids:
        _UPLOAD_SESSIONS.pop(uid, None)
    if tmp_dir.is_dir():
        for part in tmp_dir.glob("*.part"):
            try:
                if (now - part.stat().st_mtime) > UPLOAD_TTL_SECONDS:
                    part.unlink(missing_ok=True)
            except OSError:
                continue


def import_pdf_chunk(
    upload_id: str,
    filename: str,
    chunk_b64: str,
    chunk_index: int,
    total_chunks: int,
    root: Path | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Receive chunked base64 PDF upload (staying safely under MCP 1 MiB cap) into <library_root>/导入文献/."""
    ensure_data_dirs(data_dir)
    lib_root = (root or DEFAULT_LIBRARY_ROOT).resolve()
    base_data = data_dir or DATA_DIR

    raw_name = Path(str(filename or "")).name
    safe_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", raw_name).strip(" .")
    if safe_name.lower().endswith(".pdf"):
        stem = safe_name[:-4].strip(" .")
    else:
        stem = safe_name
    if not stem or stem in (".", ".."):
        stem = "imported"
    if stem.split(".", 1)[0].upper() in _WINDOWS_RESERVED_NAMES:
        stem = f"paper_{stem}"
    safe_name = f"{stem[:140]}.pdf"

    if chunk_index < 0 or total_chunks < 1 or total_chunks > MAX_IMPORT_CHUNKS or chunk_index >= total_chunks:
        raise ValueError("分片索引超出范围")

    try:
        raw = base64.b64decode(chunk_b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("分片 base64 数据格式无效") from exc

    tmp_dir_raw = base_data.resolve() / "uploads_tmp"
    tmp_dir_raw.mkdir(parents=True, exist_ok=True)
    tmp_dir = tmp_dir_raw.resolve()
    if not _is_within_root(tmp_dir, base_data.resolve()):
        raise ValueError("上传临时目录路径非法（不允许符号链接逃逸）")
    safe_uid = re.sub(r"[^0-9a-zA-Z_-]+", "", str(upload_id or ""))[:40]
    if not safe_uid:
        raise ValueError("非法的上传会话标识")
    tmp_file = (tmp_dir / f"{safe_uid}.part").resolve()
    if not _is_within_root(tmp_file, tmp_dir):
        raise ValueError("非法的上传会话标识")

    with _UPLOAD_LOCK:
        now = time.time()
        _cleanup_stale_uploads_unlocked(tmp_dir, now)
        session_key = f"{tmp_dir}:{safe_uid}"

        if chunk_index == 0:
            tmp_file.unlink(missing_ok=True)
            _UPLOAD_SESSIONS[session_key] = {
                "filename": safe_name,
                "total_chunks": total_chunks,
                "expected_index": 0,
                "updated_at": now,
            }
        else:
            sess = _UPLOAD_SESSIONS.get(session_key)
            if not sess:
                raise ValueError("上传会话不存在或已过期，请重新上传")
            if sess["total_chunks"] != total_chunks or sess["filename"] != safe_name:
                raise ValueError("上传会话参数不匹配，请重新上传")
            if sess["expected_index"] != chunk_index:
                raise ValueError(f"分片顺序错误：期望第 {sess['expected_index']} 片，收到第 {chunk_index} 片")

        current_size = tmp_file.stat().st_size if tmp_file.exists() else 0
        if current_size + len(raw) > MAX_IMPORT_BYTES:
            tmp_file.unlink(missing_ok=True)
            _UPLOAD_SESSIONS.pop(session_key, None)
            raise ValueError(f"上传 PDF 超过大小上限（{MAX_IMPORT_BYTES // (1024 * 1024)} MiB）")

        with tmp_file.open("ab") as f:
            f.write(raw)

        _UPLOAD_SESSIONS[session_key]["expected_index"] = chunk_index + 1
        _UPLOAD_SESSIONS[session_key]["updated_at"] = now

        if chunk_index + 1 < total_chunks:
            return {"done": False, "received_chunks": chunk_index + 1, "total_chunks": total_chunks}

        _UPLOAD_SESSIONS.pop(session_key, None)

        # Validate PDF header and structure from disk (avoids loading up to 200 MiB into RAM)
        with tmp_file.open("rb") as f:
            head = f.read(5)
        if head != b"%PDF-":
            tmp_file.unlink(missing_ok=True)
            raise ValueError("上传文件不是有效的 PDF 格式")
        validation_err: ValueError | None = None
        try:
            with pymupdf.open(filename=str(tmp_file), filetype="pdf") as doc:
                if len(doc) < 1:
                    validation_err = ValueError("PDF 文件不包含有效页面")
        except Exception as exc:
            validation_err = ValueError(f"PDF 文件结构损坏或无法解析：{exc}")
        if validation_err is not None:
            gc.collect()
            try:
                tmp_file.unlink(missing_ok=True)
            except PermissionError:
                pass
            raise validation_err

        dest_dir_raw = lib_root / IMPORT_SUBDIR_NAME
        dest_dir_raw.mkdir(parents=True, exist_ok=True)
        dest_dir = dest_dir_raw.resolve()
        if not _is_within_root(dest_dir, lib_root):
            tmp_file.unlink(missing_ok=True)
            raise ValueError("导入目录路径非法（不允许符号链接逃逸）")

        dest = (dest_dir / safe_name).resolve()
        if not _is_within_root(dest, dest_dir):
            tmp_file.unlink(missing_ok=True)
            raise ValueError("非法的目标文件名")
        if dest.exists():
            base_stem = dest.stem
            idx = 2
            while dest.exists():
                dest = (dest_dir / f"{base_stem}_{idx}.pdf").resolve()
                if not _is_within_root(dest, dest_dir):
                    tmp_file.unlink(missing_ok=True)
                    raise ValueError("非法的目标文件名")
                idx += 1

        shutil.move(str(tmp_file), str(dest))
        return {
            "done": True,
            "doc_id": doc_id_for_path(dest),
            "name": dest.name,
            "path": str(dest.resolve()),
        }
