"""Zero-dependency local stdio MCP App server for 论文伴读台 (Paper Companion).

Provides an Antigravity native side-pane (`aux_pane`) and full-page (`global`) PDF reader:
- Renders local PDFs from PAPER_LIBRARY_ROOT with PyMuPDF + selectable text overlay + formula/figure crop.
- Bridges mouse text selections & cropped formulas/figures straight into the active Antigravity chat
  via `ui/message` and `ui/update-model-context`.
- Displays & persists structured 4-point reading guides and writes real native PDF annotations.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
import threading
from typing import Any

from paper_core import __version__
from paper_core.bilingual import build_page_sync_map, find_bilingual_match
from paper_core.library import (
    DEFAULT_LIBRARY_ROOT,
    delete_document,
    doc_id_for_path,
    ensure_data_dirs,
    get_guide,
    get_reader_state_summary,
    import_pdf_chunk,
    resolve_doc,
    save_custom_order,
    save_guide,
    save_reading_position,
    scan_library,
)
from paper_core.pdf_engine import (
    add_highlight_annotation,
    add_margin_note_annotation,
    crop_region,
    delete_annotation,
    get_doc_meta,
    render_page,
)

SERVER_INFO = {"name": "paper-companion", "version": __version__}
READER_URI = "ui://paper-companion/reader.html"
MIME_MCP_APP = "text/html;profile=mcp-app"
UI_DIR = Path(__file__).resolve().parent / "ui"

RESOURCES: list[dict[str, Any]] = [
    {
        "uri": READER_URI,
        "name": "论文伴读台",
        "description": "侧边栏论文精读工作台：PDF 预览、划词/框选公式解析、四重点导读卡片与原生 PDF 批注。",
        "mimeType": MIME_MCP_APP,
        "_meta": {"ui": {"prefersBorder": False}},
    }
]

TOOLS: list[dict[str, Any]] = [
    # ---- Model-visible & Entrypoint tools ----
    {
        "name": "paper_open_reader",
        "description": "在右侧边栏打开「论文伴读台」，可指定要展开的论文 doc_id / 路径和页码（省略参数时自动打开最近阅读或批注的论文）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "doc_id": {"type": "string", "description": "可选：文献 doc_id 或相对/绝对路径"},
                "page_num": {"type": "integer", "minimum": 1, "default": 1},
                "tab": {"type": "string", "enum": ["none", "guide", "annots", "library"], "default": "guide"},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
        "_meta": {
            "ui": {"resourceUri": READER_URI},
            "com.google.antigravity/ui": {
                "entrypoints": [
                    {"type": "aux_pane", "title": "论文伴读台"},
                    {"type": "global", "title": "论文伴读台"},
                ]
            },
        },
    },
    {
        "name": "paper_list_library",
        "description": "列出本地文献库（可通过 PAPER_LIBRARY_ROOT 配置）中的所有 PDF 论文、中英文配对关系及导读状态。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
    },
    {
        "name": "paper_save_guide",
        "description": "将某篇论文的四重点结构化导读写入本地，侧边栏「论文伴读台」会立即展示该导读卡片。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "paper_key": {"type": "string", "description": "论文标识 key（可从 paper_list_library 获取）"},
                "title": {"type": "string"},
                "venue": {"type": "string"},
                "one_liner": {"type": "string"},
                "pain_point": {"type": "string"},
                "architecture": {"type": "string"},
                "experiments_hardware": {"type": "string"},
                "limitations_ideas": {"type": "string"},
                "advisor_pitch": {"type": "string"},
                "key_terms": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["paper_key", "title", "pain_point", "architecture"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
    },
    {
        "name": "paper_add_annotation",
        "description": "向指定论文的某一页写入真实原生 PDF 高亮批注或页眉/页脚读书笔记（原始文献会自动复制到 已阅标注/ 保护原件）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "doc_id": {"type": "string", "description": "文献 doc_id 或路径"},
                "page_num": {"type": "integer", "minimum": 1},
                "kind": {"type": "string", "enum": ["highlight", "margin_note"], "default": "highlight"},
                "quote_text": {"type": "string", "description": "kind=highlight 时要高亮的原文片段"},
                "note": {"type": "string", "description": "中文阅读批注内容"},
                "color": {"type": "string", "enum": ["yellow", "blue", "coral", "green"], "default": "yellow"},
                "position": {"type": "string", "enum": ["top", "bottom"], "default": "bottom"},
                "tone": {"type": "string", "enum": ["blue", "red", "green"], "default": "blue"},
            },
            "required": ["doc_id", "page_num", "note"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
    },
    # ---- App-only tools (called exclusively by side-pane UI iframe) ----
    {
        "name": "paper_app_list",
        "description": "App-only: list PDFs in library with EN/ZH siblings and guide flags.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "paper_app_doc_meta",
        "description": "App-only: fast page count and aspect ratios for continuous scrolling.",
        "inputSchema": {
            "type": "object",
            "properties": {"doc_id": {"type": "string"}},
            "required": ["doc_id"],
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "paper_app_import_pdf_chunk",
        "description": "App-only: upload a local PDF in chunks into <PAPER_LIBRARY_ROOT>/导入文献/.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "upload_id": {"type": "string"},
                "filename": {"type": "string"},
                "chunk_b64": {"type": "string"},
                "chunk_index": {"type": "integer", "minimum": 0},
                "total_chunks": {"type": "integer", "minimum": 1},
            },
            "required": ["upload_id", "filename", "chunk_b64", "chunk_index", "total_chunks"],
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "paper_app_render_page",
        "description": "App-only: render a single PDF page with selectable text boxes and existing annotations.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "doc_id": {"type": "string"},
                "page_num": {"type": "integer", "minimum": 1, "default": 1},
                "dpi": {"type": "integer", "minimum": 90, "maximum": 200, "default": 140},
            },
            "required": ["doc_id"],
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "paper_app_crop_region",
        "description": "App-only: crop a high-DPI PNG of a dragged formula/figure region for visual AI explanation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "doc_id": {"type": "string"},
                "page_num": {"type": "integer", "minimum": 1},
                "norm_rect": {
                    "type": "array",
                    "items": {"type": "number"},
                    "minItems": 4,
                    "maxItems": 4,
                },
            },
            "required": ["doc_id", "page_num", "norm_rect"],
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "paper_app_add_highlight",
        "description": "App-only: write a native PDF highlight annotation and popup note.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "doc_id": {"type": "string"},
                "page_num": {"type": "integer", "minimum": 1},
                "norm_rects": {
                    "type": "array",
                    "items": {"type": "array", "items": {"type": "number"}},
                },
                "quote_text": {"type": "string", "default": ""},
                "note": {"type": "string", "default": ""},
                "color": {"type": "string", "enum": ["yellow", "blue", "coral", "green"], "default": "yellow"},
            },
            "required": ["doc_id", "page_num"],
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "paper_app_add_margin_note",
        "description": "App-only: write a borderless Chinese margin note to page top or bottom.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "doc_id": {"type": "string"},
                "page_num": {"type": "integer", "minimum": 1},
                "note": {"type": "string"},
                "position": {"type": "string", "enum": ["top", "bottom"], "default": "bottom"},
                "tone": {"type": "string", "enum": ["blue", "red", "green"], "default": "blue"},
            },
            "required": ["doc_id", "page_num", "note"],
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "paper_app_delete_annot",
        "description": "App-only: delete a native PDF annotation by xref inside 已阅标注/.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "doc_id": {"type": "string"},
                "page_num": {"type": "integer", "minimum": 1},
                "xref": {"type": "integer"},
            },
            "required": ["doc_id", "page_num", "xref"],
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "paper_app_get_guide",
        "description": "App-only: fetch saved 4-point structured reading guide for a paper_key.",
        "inputSchema": {
            "type": "object",
            "properties": {"paper_key": {"type": "string"}},
            "required": ["paper_key"],
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "paper_app_save_guide",
        "description": "App-only: update structured reading guide from side pane.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "paper_key": {"type": "string"},
                "guide": {"type": "object"},
            },
            "required": ["paper_key", "guide"],
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "paper_app_reorder_library",
        "description": "App-only: save custom order of PDF documents in the library (pass empty doc_ids to reset).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "doc_ids": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["doc_ids"],
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "paper_app_delete_doc",
        "description": "App-only: safely remove a PDF from the library (moves to data/trash/) and update state.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "doc_id": {"type": "string"},
            },
            "required": ["doc_id"],
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "paper_app_save_state",
        "description": "App-only: persist last opened document and exact scroll/reading position.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "doc_id": {"type": "string"},
                "page_num": {"type": "integer", "minimum": 1, "default": 1},
                "page_offset_ratio": {"type": "number", "minimum": 0, "maximum": 1, "default": 0},
                "scroll_ratio": {"type": "number", "minimum": 0, "maximum": 1, "default": 0},
                "layout_mode": {"type": "string", "enum": ["scroll", "single"], "default": "scroll"},
                "zoom_pct": {"type": "integer", "minimum": 50, "maximum": 300, "default": 100},
                "drawer_tab": {"type": "string", "enum": ["none", "guide", "annots", "library"]},
                "bilingual_mode": {"type": "boolean"},
            },
            "required": ["doc_id"],
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "paper_app_get_state",
        "description": "App-only: retrieve saved reading history, per-document positions, and custom library order.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "paper_app_bilingual_meta",
        "description": "App-only: fetch page metadata for both EN and ZH PDFs plus their page sync mapping.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "en_doc_id": {"type": "string"},
                "zh_doc_id": {"type": "string"},
            },
            "required": ["en_doc_id", "zh_doc_id"],
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "paper_app_bilingual_match",
        "description": "App-only: find the corresponding paragraph in the paired EN/ZH PDF for a highlighted passage.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "source_doc_id": {"type": "string"},
                "target_doc_id": {"type": "string"},
                "source_page_num": {"type": "integer", "minimum": 1},
                "selected_text": {"type": "string", "default": ""},
                "source_norm_rects": {
                    "type": "array",
                    "items": {"type": "array", "items": {"type": "number"}},
                },
            },
            "required": ["source_doc_id", "target_doc_id", "source_page_num"],
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "paper_app_add_bilingual_highlight",
        "description": "App-only: write a synced highlight annotation to both the selected PDF and its paired EN/ZH counterpart.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "source_doc_id": {"type": "string"},
                "source_page_num": {"type": "integer", "minimum": 1},
                "source_norm_rects": {
                    "type": "array",
                    "items": {"type": "array", "items": {"type": "number"}},
                },
                "source_quote_text": {"type": "string", "default": ""},
                "target_doc_id": {"type": "string"},
                "target_page_num": {"type": "integer", "minimum": 1},
                "target_norm_rects": {
                    "type": "array",
                    "items": {"type": "array", "items": {"type": "number"}},
                },
                "target_quote_text": {"type": "string", "default": ""},
                "note": {"type": "string", "default": ""},
                "color": {"type": "string", "enum": ["yellow", "blue", "coral", "green"], "default": "yellow"},
            },
            "required": ["source_doc_id", "source_page_num", "target_doc_id"],
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
]

_STDOUT_LOCK = threading.Lock()


def _write_stdout(message: dict[str, Any]) -> None:
    payload = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")
    with _STDOUT_LOCK:
        sys.stdout.buffer.write(payload)
        sys.stdout.buffer.flush()


def _read_ui_resource(uri: str) -> str:
    if uri != READER_URI:
        raise LookupError(f"Unknown UI resource: {uri}")
    override = os.environ.get("PAPER_COMPANION_UI_HTML")
    if override:
        target = Path(override).resolve()
        if target.suffix.lower() != ".html":
            raise ValueError("PAPER_COMPANION_UI_HTML 必须指向 .html 文件")
    else:
        target = UI_DIR / "reader.html"
    if not target.is_file():
        raise FileNotFoundError(f"UI file not found: {target}")
    return target.read_text(encoding="utf-8")


def _call_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "paper_open_reader":
        items = scan_library()
        state = get_reader_state_summary(items)
        last_opened = state.get("last_opened")
        doc_positions = state.get("doc_positions") or {}

        selected = None
        restored_pos = None
        restored_from_history = False
        if args.get("doc_id"):
            selected = resolve_doc(str(args["doc_id"]))
            if "page_num" not in args and selected["doc_id"] in doc_positions:
                restored_pos = doc_positions[selected["doc_id"]]
        elif last_opened and last_opened.get("doc_id"):
            selected = next((it for it in items if it["doc_id"] == last_opened["doc_id"]), None)
            if selected:
                restored_pos = last_opened
                restored_from_history = True
        if selected is None and items:
            selected = items[0]

        if "page_num" in args and args.get("page_num"):
            initial_page = int(args["page_num"])
            initial_page_offset_ratio = 0.0
            initial_scroll_ratio = 0.0
        elif restored_pos:
            initial_page = int(restored_pos.get("page_num") or 1)
            initial_page_offset_ratio = float(restored_pos.get("page_offset_ratio") or 0.0)
            initial_scroll_ratio = float(restored_pos.get("scroll_ratio") or 0.0)
        else:
            initial_page = 1
            initial_page_offset_ratio = 0.0
            initial_scroll_ratio = 0.0

        initial_layout_mode = (
            str(restored_pos.get("layout_mode"))
            if restored_pos and restored_pos.get("layout_mode") in ("scroll", "single")
            else "scroll"
        )
        initial_zoom_pct = (
            int(restored_pos.get("zoom_pct") or 100)
            if restored_pos
            else 100
        )
        if "tab" in args and args.get("tab"):
            initial_tab = str(args["tab"])
        elif restored_pos and restored_pos.get("drawer_tab") in ("none", "guide", "annots", "library"):
            initial_tab = str(restored_pos["drawer_tab"])
        else:
            initial_tab = "guide"

        guide = get_guide(selected["paper_key"]) if selected else None
        return {
            "library_root": str(DEFAULT_LIBRARY_ROOT),
            "items": items,
            "has_custom_order": state["has_custom_order"],
            "last_opened": last_opened,
            "doc_positions": doc_positions,
            "initial_doc_id": selected["doc_id"] if selected else "",
            "initial_page": initial_page,
            "initial_page_offset_ratio": initial_page_offset_ratio,
            "initial_scroll_ratio": initial_scroll_ratio,
            "initial_layout_mode": initial_layout_mode,
            "initial_zoom_pct": initial_zoom_pct,
            "initial_tab": initial_tab,
            "initial_bilingual_mode": bool(restored_pos.get("bilingual_mode")) if restored_pos else False,
            "initial_guide": guide,
            "restored_from_history": restored_from_history,
        }

    if name == "paper_list_library":
        items = scan_library()
        return {"library_root": str(DEFAULT_LIBRARY_ROOT), "count": len(items), "items": items}

    if name == "paper_app_list":
        items = scan_library()
        state = get_reader_state_summary(items)
        return {
            "library_root": str(DEFAULT_LIBRARY_ROOT),
            "count": len(items),
            "items": items,
            "has_custom_order": state["has_custom_order"],
            "last_opened": state["last_opened"],
            "doc_positions": state["doc_positions"],
        }

    if name == "paper_app_reorder_library":
        doc_ids = [str(x) for x in (args.get("doc_ids") or [])]
        saved_order = save_custom_order(doc_ids)
        items = scan_library()
        state = get_reader_state_summary(items)
        return {
            "ok": True,
            "has_custom_order": bool(saved_order),
            "custom_order": saved_order,
            "items": items,
            "last_opened": state["last_opened"],
            "doc_positions": state["doc_positions"],
        }

    if name == "paper_app_delete_doc":
        res = delete_document(str(args["doc_id"]))
        items = scan_library()
        state = get_reader_state_summary(items)
        res.update(
            {
                "ok": True,
                "items": items,
                "has_custom_order": state["has_custom_order"],
                "last_opened": state["last_opened"],
                "doc_positions": state["doc_positions"],
            }
        )
        return res

    if name == "paper_app_save_state":
        saved = save_reading_position(
            doc_id=str(args["doc_id"]),
            page_num=int(args.get("page_num", 1)),
            page_offset_ratio=float(args.get("page_offset_ratio", 0.0)),
            scroll_ratio=float(args.get("scroll_ratio", 0.0)),
            layout_mode=str(args.get("layout_mode", "scroll")),
            zoom_pct=int(args.get("zoom_pct", 100)),
            drawer_tab=args.get("drawer_tab"),
            bilingual_mode=args.get("bilingual_mode"),
        )
        return {"ok": True, "last_opened": saved}

    if name == "paper_app_get_state":
        items = scan_library()
        return get_reader_state_summary(items)

    if name == "paper_app_bilingual_meta":
        en_doc = resolve_doc(str(args["en_doc_id"]))
        zh_doc = resolve_doc(str(args["zh_doc_id"]))
        en_meta = get_doc_meta(en_doc["path"])
        en_meta["doc_id"] = en_doc["doc_id"]
        en_meta["paper_key"] = en_doc["paper_key"]
        zh_meta = get_doc_meta(zh_doc["path"])
        zh_meta["doc_id"] = zh_doc["doc_id"]
        zh_meta["paper_key"] = zh_doc["paper_key"]
        sync_map = build_page_sync_map(en_doc["path"], zh_doc["path"])
        return {
            "en_doc": en_doc,
            "zh_doc": zh_doc,
            "en_meta": en_meta,
            "zh_meta": zh_meta,
            "sync_map": sync_map,
        }

    if name == "paper_app_bilingual_match":
        src_doc = resolve_doc(str(args["source_doc_id"]))
        tgt_doc = resolve_doc(str(args["target_doc_id"]))
        res = find_bilingual_match(
            src_doc["path"],
            tgt_doc["path"],
            source_page_num=int(args["source_page_num"]),
            selected_text=str(args.get("selected_text") or ""),
            source_norm_rects=args.get("source_norm_rects"),
        )
        res["source_doc_id"] = src_doc["doc_id"]
        res["target_doc_id"] = tgt_doc["doc_id"]
        res["target_name"] = tgt_doc["name"]
        res["target_variant_label"] = tgt_doc["variant_label"]
        return res

    if name == "paper_app_add_bilingual_highlight":
        src_doc = resolve_doc(str(args["source_doc_id"]))
        tgt_doc = resolve_doc(str(args["target_doc_id"]))
        note = str(args.get("note") or "")
        color = str(args.get("color") or "yellow")
        src_pno = int(args["source_page_num"])
        src_rects = args.get("source_norm_rects")
        src_quote = str(args.get("source_quote_text") or "")

        src_res = add_highlight_annotation(
            src_doc["path"],
            page_num=src_pno,
            norm_rects=src_rects,
            quote_text=src_quote,
            note=note,
            color=color,
        )
        src_res["new_doc_id"] = doc_id_for_path(Path(src_res["target_path"]))

        tgt_pno = args.get("target_page_num")
        tgt_rects = args.get("target_norm_rects")
        tgt_quote = str(args.get("target_quote_text") or "")
        if not tgt_pno or (not tgt_rects and not tgt_quote):
            matched = find_bilingual_match(
                src_doc["path"],
                tgt_doc["path"],
                source_page_num=src_pno,
                selected_text=src_quote,
                source_norm_rects=src_rects,
            )
            if matched.get("matched"):
                tgt_pno = int(matched["page_num"])
                tgt_rects = matched.get("norm_rects")
                tgt_quote = str(matched.get("text") or "")

        tgt_res: dict[str, Any] = {"synced": False}
        if tgt_pno and (tgt_rects or tgt_quote):
            try:
                tgt_written = add_highlight_annotation(
                    tgt_doc["path"],
                    page_num=int(tgt_pno),
                    norm_rects=tgt_rects,
                    quote_text=tgt_quote,
                    note=note,
                    color=color,
                )
                tgt_written["new_doc_id"] = doc_id_for_path(Path(tgt_written["target_path"]))
                tgt_written["synced"] = True
                tgt_res = tgt_written
            except Exception as exc:
                tgt_res = {"synced": False, "error": str(exc)}

        return {"source": src_res, "target": tgt_res}

    if name == "paper_app_doc_meta":
        doc_meta = resolve_doc(str(args["doc_id"]))
        res = get_doc_meta(doc_meta["path"])
        res["doc_id"] = doc_meta["doc_id"]
        res["paper_key"] = doc_meta["paper_key"]
        return res

    if name == "paper_app_import_pdf_chunk":
        return import_pdf_chunk(
            upload_id=str(args["upload_id"]),
            filename=str(args["filename"]),
            chunk_b64=str(args["chunk_b64"]),
            chunk_index=int(args["chunk_index"]),
            total_chunks=int(args["total_chunks"]),
        )

    if name == "paper_app_render_page":
        doc_meta = resolve_doc(str(args["doc_id"]))
        page_data = render_page(
            doc_meta["path"],
            page_num=int(args.get("page_num", 1)),
            dpi=int(args.get("dpi", 140)),
        )
        page_data["doc_id"] = doc_meta["doc_id"]
        page_data["paper_key"] = doc_meta["paper_key"]
        page_data["variant_label"] = doc_meta["variant_label"]
        page_data["is_in_annotated_dir"] = doc_meta["is_in_annotated_dir"]
        return page_data

    if name == "paper_app_crop_region":
        doc_meta = resolve_doc(str(args["doc_id"]))
        res = crop_region(
            doc_meta["path"],
            page_num=int(args["page_num"]),
            norm_rect=[float(v) for v in args["norm_rect"]],
        )
        res["doc_id"] = doc_meta["doc_id"]
        res["paper_name"] = doc_meta["name"]
        res["paper_key"] = doc_meta["paper_key"]
        return res

    if name == "paper_app_add_highlight":
        doc_meta = resolve_doc(str(args["doc_id"]))
        res = add_highlight_annotation(
            doc_meta["path"],
            page_num=int(args["page_num"]),
            norm_rects=args.get("norm_rects"),
            quote_text=str(args.get("quote_text") or ""),
            note=str(args.get("note") or ""),
            color=str(args.get("color") or "yellow"),
        )
        res["new_doc_id"] = doc_id_for_path(Path(res["target_path"]))
        return res

    if name == "paper_app_add_margin_note":
        doc_meta = resolve_doc(str(args["doc_id"]))
        res = add_margin_note_annotation(
            doc_meta["path"],
            page_num=int(args["page_num"]),
            note=str(args["note"]),
            position=str(args.get("position") or "bottom"),
            tone=str(args.get("tone") or "blue"),
        )
        res["new_doc_id"] = doc_id_for_path(Path(res["target_path"]))
        return res

    if name == "paper_app_delete_annot":
        doc_meta = resolve_doc(str(args["doc_id"]))
        return delete_annotation(doc_meta["path"], int(args["page_num"]), int(args["xref"]))

    if name == "paper_app_get_guide":
        paper_key = str(args["paper_key"])
        return {"paper_key": paper_key, "guide": get_guide(paper_key)}

    if name == "paper_app_save_guide":
        saved = save_guide(str(args["paper_key"]), dict(args.get("guide") or {}))
        return {"ok": True, "guide": saved}

    if name == "paper_save_guide":
        saved = save_guide(str(args["paper_key"]), args)
        return {"ok": True, "guide": saved}

    if name == "paper_add_annotation":
        doc_meta = resolve_doc(str(args["doc_id"]))
        kind = str(args.get("kind") or "highlight")
        if kind == "margin_note":
            res = add_margin_note_annotation(
                doc_meta["path"],
                page_num=int(args["page_num"]),
                note=str(args["note"]),
                position=str(args.get("position") or "bottom"),
                tone=str(args.get("tone") or "blue"),
            )
        else:
            res = add_highlight_annotation(
                doc_meta["path"],
                page_num=int(args["page_num"]),
                quote_text=str(args.get("quote_text") or ""),
                note=str(args["note"]),
                color=str(args.get("color") or "yellow"),
            )
        res["new_doc_id"] = doc_id_for_path(Path(res["target_path"]))
        return res

    raise LookupError(f"Unknown tool: {name}")


def handle_message(message: dict[str, Any]) -> dict[str, Any]:
    method = message.get("method")
    params = message.get("params") or {}

    if method == "initialize":
        return {
            "protocolVersion": params.get("protocolVersion", "2025-03-26"),
            "capabilities": {"tools": {}, "resources": {}},
            "serverInfo": SERVER_INFO,
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "resources/list":
        return {"resources": RESOURCES}
    if method == "resources/read":
        uri = params.get("uri")
        if not isinstance(uri, str) or not uri:
            raise ValueError("Invalid resources/read uri.")
        return {
            "contents": [
                {
                    "uri": uri,
                    "mimeType": MIME_MCP_APP,
                    "text": _read_ui_resource(uri),
                    "_meta": {"ui": {"prefersBorder": False}},
                }
            ]
        }
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        if not isinstance(name, str) or not isinstance(args, dict):
            raise ValueError("Invalid tools/call parameters.")
        try:
            data = _call_tool(name, args)
            # Keep text summary compact for image-bearing app-only calls so logs stay clean
            if name in ("paper_app_render_page", "paper_app_crop_region"):
                summary = {k: v for k, v in data.items() if not k.endswith("_data_uri") and k != "lines"}
                text_out = json.dumps(summary, ensure_ascii=False)
            else:
                text_out = json.dumps(data, ensure_ascii=False)
            return {
                "content": [{"type": "text", "text": text_out}],
                "structuredContent": data,
            }
        except (RuntimeError, ValueError, FileNotFoundError) as exc:
            return {"isError": True, "content": [{"type": "text", "text": str(exc)}]}
    raise LookupError(f"Unknown MCP method: {method}")


def _dispatch(message: dict[str, Any]) -> None:
    reply: dict[str, Any] = {"jsonrpc": "2.0", "id": message["id"]}
    try:
        reply["result"] = handle_message(message)
    except LookupError as exc:
        reply["error"] = {"code": -32601, "message": str(exc)}
    except ValueError as exc:
        reply["error"] = {"code": -32602, "message": str(exc)}
    except Exception as exc:
        reply["error"] = {"code": -32603, "message": f"PaperCompanion internal error: {exc}"}
    _write_stdout(reply)


def main(argv: list[str] | None = None) -> int:
    ensure_data_dirs()
    args = sys.argv[1:] if argv is None else argv
    if "--doctor" in args:
        items = scan_library()
        verbose = "--verbose" in args
        report: dict[str, Any] = {
            "ok": True,
            "version": __version__,
            "library_exists": DEFAULT_LIBRARY_ROOT.is_dir(),
            "pdf_count": len(items),
            "ui_html_exists": (UI_DIR / "reader.html").is_file(),
        }
        if verbose:
            report["library_root"] = str(DEFAULT_LIBRARY_ROOT)
            report["sample_docs"] = [x["name"] for x in items[:6]]
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="paper-mcp") as pool:
        for raw_line in sys.stdin.buffer:
            line = raw_line.strip()
            if not line:
                continue
            try:
                message = json.loads(line.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                _write_stdout({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Invalid JSON."}})
                continue
            if not isinstance(message, dict) or "id" not in message:
                continue
            pool.submit(_dispatch, message)
    return 0


if __name__ == "__main__":
    sys.exit(main())
