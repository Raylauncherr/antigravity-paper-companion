"""Offline EN <-> ZH paragraph alignment and page sync mapping for 论文伴读台."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import re
from typing import Any

import pymupdf

# Canonical section buckets shared across academic papers (EN & ZH)
_SECTION_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("abstract", re.compile(r"^(abstract\b|摘要\s*[：:]?)", re.IGNORECASE)),
    ("intro", re.compile(r"^([ivx]+\.\s*introduction|1\.\s*introduction|一、\s*引言|引言)", re.IGNORECASE)),
    ("related", re.compile(r"^([ivx]+\.\s*related\s+work|2\.\s*related\s+work|二、\s*相关工作|相关工作)", re.IGNORECASE)),
    ("problem", re.compile(r"^([ivx]+\.\s*problem|问题定义|problem\s+formulation)", re.IGNORECASE)),
    ("method", re.compile(r"^([ivx]+\.\s*(method|approach|framework|system|overview)|[二三四]、\s*(方法|核心方法|系统|框架|视觉-语言)|方法（method）)", re.IGNORECASE)),
    ("experiments", re.compile(r"^([ivx]+\.\s*(experiment|evaluation|result)|[三四五]、\s*(实验|结果|评估)|实验与)", re.IGNORECASE)),
    ("discussion", re.compile(r"^([ivx]+\.\s*(discussion|limitation|conclusion)|[四五六]、\s*(讨论|局限|结论)|结论与局限)", re.IGNORECASE)),
    ("references", re.compile(r"^(references\b|参考文献\b|appendix\b|附录\b)", re.IGNORECASE)),
]

# High-value bilingual academic concept lexicon (maps both EN & ZH terms -> shared concept tag)
_CONCEPT_LEXICON: list[tuple[str, list[str], list[str]]] = [
    ("c_vlm", ["visual-language", "vision-language", "visual language", "vlm", "vlms"], ["视觉语言", "视觉-语言"]),
    ("c_llm", ["large language model", "llm", "llms", "language model"], ["大语言模型", "语言模型"]),
    ("c_nav", ["navigation", "navigating", "navigator", "navigate"], ["导航"]),
    ("c_cognitive", ["cognitive map", "cognitive maps", "physical world", "spatial memory"], ["认知地图", "物理世界", "空间记忆"]),
    ("c_map", ["spatial map", "semantic map", "obstacle map", "mapping", "map representation"], ["地图", "建图", "障碍物地图"]),
    ("c_3d", ["3d reconstruction", "3d scene", "3d", "point cloud", "depth"], ["三维重建", "三维", "3d", "点云", "深度"]),
    ("c_open_vocab", ["open-vocabulary", "open vocabulary", "zero-shot", "zero shot"], ["开放词汇", "零样本"]),
    ("c_socratic", ["socratic"], ["苏格拉底"]),
    ("c_explore", ["exploration", "explore", "frontier", "frontiers"], ["探索", "前沿"]),
    ("c_spatial", ["spatial", "landmark", "landmarks", "in between", "between"], ["空间", "地标", "之间"]),
    ("c_embodiment", ["embodiment", "embodiments", "drone", "quadruped", "wheeled"], ["形态", "载体", "无人机", "轮式"]),
    ("c_e2e", ["end-to-end", "end to end", "reinforcement learning", "policy"], ["端到端", "强化学习", "策略"]),
    ("c_slam", ["slam", "rtab-map", "odometry", "localization"], ["slam", "里程计", "定位"]),
    ("c_scene_graph", ["scene graph", "scene graphs", "object-centric", "instance"], ["场景图", "以物体为中心", "实例"]),
    ("c_sim", ["simulation", "habitat", "matterport", "ai2thor", "replica"], ["仿真", "模拟"]),
    ("c_real", ["real-world", "real world", "real robot", "hsr", "spot", "hardware"], ["真实世界", "真机", "真实机器人", "硬件"]),
    ("c_ablation", ["ablation", "baseline", "baselines", "benchmark", "metric", "spl", "success rate"], ["消融", "基线", "基准", "指标", "成功率"]),
    ("c_limit", ["limitation", "limitations", "failure", "failures", "future work", "drawback"], ["局限", "失败", "不足", "未来工作"]),
    ("c_generalize", ["generalize", "generalization", "unseen", "novel"], ["泛化", "未见过", "新指令"]),
    ("c_traversable", ["traversable", "traversability", "passable", "collision", "obstacle"], ["通行", "可通行", "避障", "障碍"]),
    ("c_prompt", ["prompt", "prompting", "few-shot", "code generation", "python"], ["提示", "少样本", "代码生成"]),
    ("c_video", ["video", "rgb-d", "rgbd", "camera", "observation", "observations", "frame", "frames"], ["视频", "相机", "观测", "帧"]),
    ("c_feature", ["feature", "features", "embedding", "embeddings", "pixel", "pixels", "fuse", "fusion"], ["特征", "嵌入", "像素", "融合"]),
    ("c_segment", ["segmentation", "segment", "mask", "masks", "sam", "lseg", "clip", "blip"], ["分割", "掩码"]),
    ("c_query", ["query", "queries", "retrieval", "index", "indexing", "localize", "localization"], ["检索", "查询", "索引", "定位"]),
    ("c_instruct", ["instruction", "instructions", "natural language", "command"], ["指令", "自然语言"]),
]

_LATIN_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9\-]{1,}|[0-9]+(?:\.[0-9]+)?%?")
_FIG_REF_RE = re.compile(r"(?:fig(?:ure)?\.?\s*|图\s*)(\d+)", re.IGNORECASE)
_TAB_REF_RE = re.compile(r"(?:tab(?:le)?\.?\s*|表\s*)(\d+|[IVX]+)", re.IGNORECASE)
_STOP_LATIN = {
    "the", "and", "for", "that", "with", "this", "from", "are", "was", "were", "can",
    "have", "has", "had", "not", "but", "our", "their", "its", "they", "which", "into",
    "such", "also", "more", "than", "when", "where", "while", "using", "used", "use",
    "based", "each", "both", "between", "over", "under", "into", "onto", "within",
    "through", "during", "before", "after", "above", "below", "between", "these",
    "those", "there", "here", "what", "how", "why", "who", "all", "any", "some",
    "one", "two", "three", "first", "second", "third", "new", "may", "might", "will",
    "would", "could", "should", "been", "being", "does", "did", "doing", "very",
    "only", "just", "most", "many", "much", "other", "another", "same", "different",
}


def _detect_section_heading(text: str) -> str | None:
    s = re.sub(r"\s+", " ", text).strip()
    if not s:
        return None
    # Abstract is often an inline paragraph (>140 chars), so check it before length cap
    if _SECTION_RULES[0][1].search(s):
        return "abstract"
    if len(s) > 140:
        return None
    for key, pat in _SECTION_RULES[1:]:
        if pat.search(s):
            return key
    # Also detect inline Chinese headings with English parenthetical hints
    low = s.lower()
    if len(s) < 60:
        if "introduction" in low:
            return "intro"
        if "related work" in low:
            return "related"
        if "problem formulation" in low:
            return "problem"
        if "method" in low and ("方法" in s or "approach" in low):
            return "method"
        if "experiment" in low and ("实验" in s or "evaluation" in low):
            return "experiments"
        if ("discussion" in low or "conclusion" in low or "limitation" in low) and (
            "结论" in s or "局限" in s or "讨论" in s
        ):
            return "discussion"
    return None


def _extract_anchors(text: str) -> set[str]:
    anchors: set[str] = set()
    low = text.lower()

    # Figure / Table refs normalized across EN & ZH
    for m in _FIG_REF_RE.finditer(text):
        anchors.add(f"fig:{m.group(1)}")
    for m in _TAB_REF_RE.finditer(text):
        anchors.add(f"tab:{m.group(1).lower()}")

    # English acronyms, technical identifiers, and numbers
    for m in _LATIN_TOKEN_RE.finditer(text):
        tok = m.group(0)
        tl = tok.lower()
        if tl in _STOP_LATIN:
            continue
        if len(tok) >= 2:
            # Acronyms / mixed-case terms (e.g., VLMaps, LSeg, RGB-D, CLIP) get extra normalized form
            anchors.add(f"tok:{tl}")
            if "-" in tl:
                anchors.add(f"tok:{tl.replace('-', '')}")

    # Bilingual concept tags
    for tag, en_terms, zh_terms in _CONCEPT_LEXICON:
        if any(t in low for t in en_terms) or any(t in text for t in zh_terms):
            anchors.add(tag)

    return anchors


def _is_cjk_heavy(text: str) -> bool:
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    return cjk >= max(4, len(text) * 0.15)


def _extract_paragraphs_uncached(pdf_path: str) -> list[dict[str, Any]]:
    """Extract clean ordered paragraphs with normalized line rects & section metadata."""
    path = Path(pdf_path)
    if not path.is_file():
        return []

    paragraphs: list[dict[str, Any]] = []
    current_section = "other"
    in_references = False

    with pymupdf.open(path) as doc:
        for page_idx, page in enumerate(doc):
            pw = page.rect.width or 1.0
            ph = page.rect.height or 1.0
            # Collect FreeText annotation bboxes so margin notes are not treated as paper body paragraphs
            freetext_rects: list[pymupdf.Rect] = []
            for annot in page.annots() or []:
                if annot.type and annot.type[1] == "FreeText":
                    freetext_rects.append(annot.rect)

            data = page.get_text("dict")
            raw_blocks = []
            for b in data.get("blocks", []):
                if b.get("type") != 0:
                    continue
                br = pymupdf.Rect(b["bbox"])
                if br.y1 < ph * 0.045 or br.y0 > ph * 0.955:
                    continue
                if any((br & fr).get_area() > br.get_area() * 0.45 for fr in freetext_rects):
                    continue
                raw_blocks.append(b)

            # Order blocks in reading order: detect genuine two-column academic pages
            left_col: list[dict[str, Any]] = []
            right_col: list[dict[str, Any]] = []
            full_width: list[dict[str, Any]] = []
            for b in raw_blocks:
                x0, y0, x1, y1 = b["bbox"]
                if x1 <= pw * 0.52:
                    left_col.append(b)
                elif x0 >= pw * 0.48:
                    right_col.append(b)
                else:
                    full_width.append(b)

            if len(left_col) >= 2 and len(right_col) >= 2:
                # Two-column page: top full-width -> left col -> right col -> bottom full-width
                top_fw = sorted([b for b in full_width if b["bbox"][1] < ph * 0.35], key=lambda b: b["bbox"][1])
                bot_fw = sorted([b for b in full_width if b["bbox"][1] >= ph * 0.35], key=lambda b: b["bbox"][1])
                ordered_blocks = (
                    top_fw
                    + sorted(left_col, key=lambda b: b["bbox"][1])
                    + sorted(right_col, key=lambda b: b["bbox"][1])
                    + bot_fw
                )
            else:
                ordered_blocks = sorted(raw_blocks, key=lambda b: (round(b["bbox"][1] / 12.0), b["bbox"][0]))

            # Merge consecutive single-line blocks that belong to the same paragraph (common in ZH PDFs)
            merged_groups: list[list[dict[str, Any]]] = []
            for b in ordered_blocks:
                lines = b.get("lines", [])
                if not lines:
                    continue
                b_text = " ".join(
                    "".join(s.get("text", "") for s in ln.get("spans", [])).strip()
                    for ln in lines
                ).strip()
                if not b_text:
                    continue
                if merged_groups:
                    prev_b = merged_groups[-1][-1]
                    px0, py0, px1, py1 = prev_b["bbox"]
                    cx0, cy0, cx1, cy1 = b["bbox"]
                    prev_lines = prev_b.get("lines", [])
                    prev_h = max(8.0, (py1 - py0) / max(1, len(prev_lines)))
                    cur_h = max(8.0, (cy1 - cy0) / max(1, len(lines)))
                    gap = cy0 - py1
                    prev_text = " ".join(
                        "".join(s.get("text", "") for s in ln.get("spans", [])).strip()
                        for ln in prev_lines
                    ).strip()
                    # New paragraph if indented to the right (Chinese 2-char indent), font size jumps, or gap is wide
                    is_indented_start = (cx0 - px0) > 10.0
                    same_font_h = abs(cur_h - prev_h) <= max(2.2, prev_h * 0.22)
                    same_col = (not is_indented_start) and (
                        abs(cx0 - px0) < pw * 0.04
                        or (0 <= (px0 - cx0) <= 26.0 and abs(cx1 - px1) < pw * 0.14)
                    )
                    is_new_heading = _detect_section_heading(b_text) is not None
                    prev_det = _detect_section_heading(prev_text)
                    prev_was_heading = prev_det is not None and prev_det != "abstract" and len(prev_text) < 42
                    if (
                        not is_new_heading
                        and not prev_was_heading
                        and same_font_h
                        and -3.0 <= gap <= prev_h * 0.78
                        and same_col
                        and len(prev_lines) <= 2
                        and len(lines) <= 2
                    ):
                        merged_groups[-1].append(b)
                        continue
                merged_groups.append([b])

            for group in merged_groups:
                line_texts: list[str] = []
                norm_rects: list[list[float]] = []
                gx0, gy0, gx1, gy1 = 1.0, 1.0, 0.0, 0.0
                for b in group:
                    for ln in b.get("lines", []):
                        txt = "".join(s.get("text", "") for s in ln.get("spans", [])).strip()
                        if not txt:
                            continue
                        lx0, ly0, lx1, ly1 = ln["bbox"]
                        if lx1 <= lx0 or ly1 <= ly0:
                            continue
                        nx0 = round(max(0.0, lx0 / pw), 5)
                        ny0 = round(max(0.0, ly0 / ph), 5)
                        nx1 = round(min(1.0, lx1 / pw), 5)
                        ny1 = round(min(1.0, ly1 / ph), 5)
                        norm_rects.append([nx0, ny0, nx1, ny1])
                        gx0 = min(gx0, nx0)
                        gy0 = min(gy0, ny0)
                        gx1 = max(gx1, nx1)
                        gy1 = max(gy1, ny1)
                        line_texts.append(txt)

                if not line_texts:
                    continue

                joined = "".join(line_texts) if _is_cjk_heavy("".join(line_texts)) else " ".join(line_texts)
                joined = re.sub(r"-\s+", "", joined) if not _is_cjk_heavy(joined) else joined
                joined = re.sub(r"\s+", " ", joined).strip()
                if len(joined) < 4:
                    continue

                detected = _detect_section_heading(joined)
                if detected == "references":
                    in_references = True
                    current_section = "references"
                elif detected is not None:
                    current_section = detected
                    if detected != "references":
                        in_references = False

                paragraphs.append(
                    {
                        "index": len(paragraphs),
                        "page_num": page_idx + 1,
                        "text": joined,
                        "norm_rects": norm_rects,
                        "bbox": [round(gx0, 5), round(gy0, 5), round(gx1, 5), round(gy1, 5)],
                        "section_key": current_section,
                        "is_references": in_references,
                        "anchors": _extract_anchors(joined),
                    }
                )

    # Compute body_ratio (excluding references) and intra-section ratio
    body_paras = [p for p in paragraphs if not p["is_references"]]
    n_body = max(1, len(body_paras) - 1)
    for i, p in enumerate(body_paras):
        p["body_ratio"] = i / n_body
    for p in paragraphs:
        if p["is_references"]:
            p["body_ratio"] = 1.0

    by_sec: dict[str, list[dict[str, Any]]] = {}
    for p in paragraphs:
        by_sec.setdefault(p["section_key"], []).append(p)
    for sec_list in by_sec.values():
        n_sec = max(1, len(sec_list) - 1)
        for i, p in enumerate(sec_list):
            p["section_ratio"] = i / n_sec

    return paragraphs


@lru_cache(maxsize=24)
def _cached_paragraphs(pdf_path: str, mtime_ns: int) -> list[dict[str, Any]]:
    return _extract_paragraphs_uncached(pdf_path)


def extract_doc_paragraphs(pdf_path: str | Path) -> list[dict[str, Any]]:
    p = Path(pdf_path).resolve()
    if not p.is_file():
        return []
    st = p.stat()
    return _cached_paragraphs(str(p), st.st_mtime_ns)


def _rect_iou_or_overlap(a: list[float], b: list[float]) -> float:
    ix0 = max(a[0], b[0])
    iy0 = max(a[1], b[1])
    ix1 = min(a[2], b[2])
    iy1 = min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    area_a = max(1e-6, (a[2] - a[0]) * (a[3] - a[1]))
    return inter / area_a


def _locate_source_context(
    source_paras: list[dict[str, Any]],
    page_num: int,
    selected_text: str,
    norm_rects: list[list[float]] | None,
) -> dict[str, Any] | None:
    page_paras = [p for p in source_paras if p["page_num"] == page_num]
    if not page_paras:
        return None

    clean_sel = re.sub(r"\s+", "", selected_text or "").lower()
    best_p = None
    best_score = -1.0

    # Compute union bbox of norm_rects if available
    sel_bbox = None
    if norm_rects:
        valid = [r for r in norm_rects if len(r) == 4]
        if valid:
            sel_bbox = [
                min(r[0] for r in valid),
                min(r[1] for r in valid),
                max(r[2] for r in valid),
                max(r[3] for r in valid),
            ]

    for p in page_paras:
        score = 0.0
        if sel_bbox is not None:
            score += 3.0 * _rect_iou_or_overlap(sel_bbox, p["bbox"])
        if clean_sel:
            clean_p = re.sub(r"\s+", "", p["text"]).lower()
            if clean_sel in clean_p:
                score += 4.0
            elif len(clean_sel) >= 12 and clean_sel[:16] in clean_p:
                score += 2.5
            elif len(clean_sel) >= 12 and clean_sel[-16:] in clean_p:
                score += 2.0
        if score > best_score:
            best_score = score
            best_p = p

    return best_p


def find_bilingual_match(
    source_pdf: str | Path,
    target_pdf: str | Path,
    *,
    source_page_num: int,
    selected_text: str = "",
    source_norm_rects: list[list[float]] | None = None,
) -> dict[str, Any]:
    """Find the best matching paragraph in target_pdf corresponding to a selection in source_pdf."""
    src_paras = extract_doc_paragraphs(source_pdf)
    tgt_paras = extract_doc_paragraphs(target_pdf)
    if not tgt_paras:
        return {"matched": False, "reason": "目标文档无可匹配文本"}

    src_ctx = _locate_source_context(src_paras, source_page_num, selected_text, source_norm_rects)
    sel_anchors = _extract_anchors(selected_text or "")
    ctx_anchors = set(src_ctx["anchors"]) if src_ctx else set()
    query_anchors = sel_anchors | ctx_anchors

    src_section = src_ctx["section_key"] if src_ctx else "other"
    src_sec_ratio = src_ctx["section_ratio"] if src_ctx else 0.5
    src_body_ratio = src_ctx["body_ratio"] if src_ctx else (
        (source_page_num - 1) / max(1, (src_paras[-1]["page_num"] if src_paras else 1) - 1)
    )

    # Filter out pure reference entries unless source itself is in references
    candidates = [p for p in tgt_paras if (src_section == "references" or not p["is_references"])]
    if not candidates:
        candidates = tgt_paras

    # Check if target actually contains the same section_key
    tgt_has_section = src_section != "other" and any(p["section_key"] == src_section for p in candidates)
    caption_re = re.compile(r"^(?:fig(?:ure)?\.?\s*\d+|table\s*(?:\d+|[ivx]+)|图\s*\d+|表\s*\d+)", re.IGNORECASE)
    src_is_caption = bool(caption_re.match((selected_text or "").strip())) or bool(
        src_ctx and caption_re.match(src_ctx["text"])
    )

    best_cand = None
    best_score = -1e9
    best_shared: list[str] = []

    for cand in candidates:
        # Skip ultra-short headings/labels unless query itself is very short
        if len(cand["text"]) < 18 and len(selected_text.strip()) > 30:
            continue

        score = 0.0
        cand_is_caption = bool(caption_re.match(cand["text"]))
        if src_is_caption and cand_is_caption:
            score += 1.6
        elif (not src_is_caption) and cand_is_caption:
            score -= 1.5
        cand_anchors = cand["anchors"]
        shared = query_anchors & cand_anchors
        if shared:
            # Weight specific tokens (acronyms, numbers, fig/tab) higher than generic concepts
            anchor_pts = 0.0
            for a in shared:
                if a.startswith(("fig:", "tab:")):
                    anchor_pts += 2.6
                elif a.startswith("tok:"):
                    anchor_pts += 1.8
                else:
                    anchor_pts += 1.2
            denom = max(1.0, (len(query_anchors) + len(cand_anchors)) ** 0.45)
            score += (anchor_pts / denom) * 2.2

        # Section alignment
        if tgt_has_section:
            if cand["section_key"] == src_section:
                score += 2.8
                score += max(0.0, 1.5 - abs(cand["section_ratio"] - src_sec_ratio) * 2.4)
            else:
                score -= 0.8

        # Global body position smoothness
        score += max(0.0, 1.8 - abs(cand["body_ratio"] - src_body_ratio) * 3.2)

        # Mild preference for substantive body paragraphs over 1-line captions
        if len(cand["text"]) >= 45:
            score += 0.35

        if score > best_score:
            best_score = score
            best_cand = cand
            best_shared = sorted(shared)[:8]

    if best_cand is None:
        return {"matched": False, "reason": "未找到对应的双语段落"}

    confidence = round(max(0.15, min(0.99, best_score / 7.5)), 2)
    return {
        "matched": True,
        "page_num": best_cand["page_num"],
        "text": best_cand["text"],
        "excerpt": best_cand["text"][:220],
        "norm_rects": best_cand["norm_rects"],
        "bbox": best_cand["bbox"],
        "section_key": best_cand["section_key"],
        "confidence": confidence,
        "shared_anchors": best_shared,
    }


def build_page_sync_map(en_pdf: str | Path, zh_pdf: str | Path) -> dict[str, Any]:
    """Compute EN <-> ZH page mapping based on shared sections and body progress."""
    en_paras = extract_doc_paragraphs(en_pdf)
    zh_paras = extract_doc_paragraphs(zh_pdf)

    with pymupdf.open(en_pdf) as d_en:
        en_total = len(d_en)
    with pymupdf.open(zh_pdf) as d_zh:
        zh_total = len(d_zh)

    en_body_pages = max([p["page_num"] for p in en_paras if not p["is_references"]], default=en_total)
    zh_body_pages = max([p["page_num"] for p in zh_paras if not p["is_references"]], default=zh_total)

    # Map each EN page -> ZH page and vice versa using median body_ratio on that page
    def _page_ratios(paras: list[dict[str, Any]], total: int, body_max: int) -> dict[int, float]:
        out: dict[int, float] = {}
        for pg in range(1, total + 1):
            ps = [p["body_ratio"] for p in paras if p["page_num"] == pg and not p["is_references"]]
            if ps:
                out[pg] = sum(ps) / len(ps)
            else:
                out[pg] = min(1.0, (pg - 1) / max(1, body_max - 1))
        return out

    en_r = _page_ratios(en_paras, en_total, en_body_pages)
    zh_r = _page_ratios(zh_paras, zh_total, zh_body_pages)

    en_to_zh: dict[str, int] = {}
    for ep, r in en_r.items():
        best_zp = min(zh_r.keys(), key=lambda zp: abs(zh_r[zp] - r))
        en_to_zh[str(ep)] = best_zp

    zh_to_en: dict[str, int] = {}
    for zp, r in zh_r.items():
        best_ep = min(en_r.keys(), key=lambda ep: abs(en_r[ep] - r))
        zh_to_en[str(zp)] = best_ep

    return {
        "en_pages": en_total,
        "zh_pages": zh_total,
        "en_body_pages": en_body_pages,
        "zh_body_pages": zh_body_pages,
        "en_to_zh": en_to_zh,
        "zh_to_en": zh_to_en,
    }
