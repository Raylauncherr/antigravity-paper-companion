import base64
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pymupdf  # noqa: E402
from paper_core.library import (  # noqa: E402
    delete_document,
    get_guide,
    get_reader_state_summary,
    import_pdf_chunk,
    resolve_doc,
    save_custom_order,
    save_guide,
    save_reading_position,
    scan_library,
)
from paper_core.pdf_engine import (  # noqa: E402
    add_highlight_annotation,
    add_margin_note_annotation,
    crop_region,
    delete_annotation,
    get_doc_meta,
    render_page,
)

PYTHON_EXE = sys.executable
SERVER_SCRIPT = ROOT / "run_server.py"


class PaperCompanionTests(unittest.TestCase):
    def test_doctor_cli_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            lib_root = base / "lib"
            data_dir = base / "data"
            lib_root.mkdir(parents=True, exist_ok=True)
            sample = lib_root / "01_SamplePaper_2025.pdf"
            d = pymupdf.open()
            d.new_page().insert_text((72, 100), "Sample doctor paper content.")
            d.save(sample)
            d.close()

            env = dict(os.environ)
            env["PAPER_LIBRARY_ROOT"] = str(lib_root)
            env["PAPER_COMPANION_DATA_DIR"] = str(data_dir)
            proc = subprocess.run(
                [PYTHON_EXE, str(SERVER_SCRIPT), "--doctor"],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
                env=env,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            report = json.loads(proc.stdout)
            self.assertTrue(report["ok"])
            self.assertTrue(report["ui_html_exists"])
            self.assertEqual(report["pdf_count"], 1)
            self.assertNotIn("sample_docs", report)
            self.assertNotIn("library_root", report)

    def test_mcp_stdio_roundtrip_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            lib_root = base / "lib"
            data_dir = base / "data"
            ann_dir = lib_root / "已阅标注"
            ann_dir.mkdir(parents=True, exist_ok=True)
            sample_pdf = ann_dir / "01_DemoPaper_中文翻译批注版.pdf"
            d = pymupdf.open()
            pg = d.new_page()
            for i in range(12):
                pg.insert_text((60, 80 + i * 24), f"Line {i+1}: Visual-Language Navigation and Spatial Mapping.", fontsize=11)
            d.save(sample_pdf)
            d.close()

            add_highlight_annotation(
                sample_pdf,
                1,
                quote_text="Spatial Mapping",
                note="测试高亮批注",
                color="yellow",
                lib_root=lib_root,
            )

            env = dict(os.environ)
            env["PAPER_LIBRARY_ROOT"] = str(lib_root)
            env["PAPER_COMPANION_DATA_DIR"] = str(data_dir)
            proc = subprocess.Popen(
                [PYTHON_EXE, str(SERVER_SCRIPT)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
            assert proc.stdin is not None and proc.stdout is not None

            def rpc(req_id: int, method: str, params: dict | None = None) -> dict:
                payload = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
                proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
                proc.stdin.flush()
                line = proc.stdout.readline()
                self.assertTrue(line, f"Empty stdout for {method}")
                return json.loads(line.decode("utf-8"))

            try:
                init = rpc(1, "initialize", {"protocolVersion": "2025-03-26"})
                self.assertIn("tools", init["result"]["capabilities"])
                self.assertIn("resources", init["result"]["capabilities"])

                tools_res = rpc(2, "tools/list")
                tools = {t["name"]: t for t in tools_res["result"]["tools"]}
                self.assertIn("paper_open_reader", tools)
                open_meta = tools["paper_open_reader"]["_meta"]
                self.assertEqual(open_meta["ui"]["resourceUri"], "ui://paper-companion/reader.html")
                ep_types = {e["type"] for e in open_meta["com.google.antigravity/ui"]["entrypoints"]}
                self.assertEqual(ep_types, {"aux_pane", "global"})
                self.assertEqual(tools["paper_app_render_page"]["_meta"]["ui"]["visibility"], ["app"])

                res_list = rpc(3, "resources/list")
                self.assertEqual(res_list["result"]["resources"][0]["mimeType"], "text/html;profile=mcp-app")

                res_read = rpc(4, "resources/read", {"uri": "ui://paper-companion/reader.html"})
                html = res_read["result"]["contents"][0]["text"]
                self.assertIn("论文伴读台", html)
                self.assertLess(len(html.encode("utf-8")), 10 * 1024 * 1024)

                opened = rpc(5, "tools/call", {"name": "paper_open_reader", "arguments": {}})
                sc = opened["result"]["structuredContent"]
                self.assertEqual(len(sc["items"]), 1)
                doc_id = sc["initial_doc_id"]
                self.assertTrue(doc_id)
                self.assertIsNone(sc["initial_guide"])

                meta_res = rpc(
                    6,
                    "tools/call",
                    {"name": "paper_app_doc_meta", "arguments": {"doc_id": doc_id}},
                )
                meta_sc = meta_res["result"]["structuredContent"]
                self.assertEqual(meta_sc["page_count"], 1)
                self.assertEqual(len(meta_sc["pages"]), 1)

                rendered = rpc(
                    7,
                    "tools/call",
                    {"name": "paper_app_render_page", "arguments": {"doc_id": doc_id, "page_num": 1, "dpi": 135}},
                )
                page_sc = rendered["result"]["structuredContent"]
                self.assertTrue(page_sc["image_data_uri"].startswith("data:image/jpeg;base64,"))
                self.assertLess(len(page_sc["image_data_uri"]), 900_000)
                self.assertGreaterEqual(len(page_sc["lines"]), 10)
                self.assertEqual(len(page_sc["annotations"]), 1)

                cropped = rpc(
                    8,
                    "tools/call",
                    {
                        "name": "paper_app_crop_region",
                        "arguments": {"doc_id": doc_id, "page_num": 1, "norm_rect": [0.1, 0.2, 0.85, 0.45]},
                    },
                )
                crop_sc = cropped["result"]["structuredContent"]
                crop_path = Path(crop_sc["crop_path"])
                self.assertTrue(crop_path.is_file())
                self.assertTrue(crop_sc["preview_data_uri"].startswith("data:image/jpeg;base64,"))

                # Path traversal rejection via MCP tool
                bad_guide = rpc(
                    9,
                    "tools/call",
                    {
                        "name": "paper_save_guide",
                        "arguments": {
                            "paper_key": "../../evil",
                            "title": "Evil",
                            "pain_point": "P",
                            "architecture": "A",
                        },
                    },
                )
                self.assertTrue(bad_guide["result"].get("isError"))
            finally:
                if proc.stdin:
                    proc.stdin.close()
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()
                proc.wait(timeout=10)

    def test_annotation_write_protects_raw_and_supports_delete(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            lib_root = base / "lib"
            data_dir = base / "data"
            raw_dir = lib_root / "原始论文"
            raw_dir.mkdir(parents=True, exist_ok=True)
            sample_pdf = raw_dir / "sample_test.pdf"

            d = pymupdf.open()
            p = d.new_page()
            p.insert_text((72, 120), "Visual Language Maps fuse VLM embeddings into 3D SLAM maps.", fontsize=12)
            d.save(sample_pdf)
            d.close()
            orig_bytes = sample_pdf.read_bytes()

            # Adding highlight to raw PDF must clone into 已阅标注/ and leave raw untouched
            hl = add_highlight_annotation(
                sample_pdf,
                1,
                quote_text="fuse VLM embeddings",
                note="核心点：融合特征",
                color="yellow",
                lib_root=lib_root,
            )
            self.assertTrue(hl["cloned_to_annotated"])
            self.assertEqual(sample_pdf.read_bytes(), orig_bytes)
            target = Path(hl["target_path"])
            self.assertTrue(target.is_file())
            self.assertIn("已阅标注", target.parts)

            # Adding margin note with HTML angle brackets must escape safely
            mn = add_margin_note_annotation(
                target,
                1,
                note="测试页脚批注：<tag> & 比较 a < b",
                position="bottom",
                tone="blue",
                lib_root=lib_root,
            )
            self.assertFalse(mn["cloned_to_annotated"])

            page_data = render_page(target, 1, dpi=110)
            self.assertEqual(len(page_data["annotations"]), 2)

            # Delete highlight by xref
            del_res = delete_annotation(target, 1, hl["xref"], lib_root=lib_root)
            self.assertTrue(del_res["deleted"])
            page_data2 = render_page(target, 1, dpi=110)
            self.assertEqual(len(page_data2["annotations"]), 1)

            # Cannot delete annotation from raw PDF outside 已阅标注/
            with self.assertRaises(ValueError):
                delete_annotation(sample_pdf, 1, 1, lib_root=lib_root)

            # Verify scan_library links raw + annotated siblings
            scanned = scan_library(lib_root, data_dir=data_dir)
            self.assertEqual(len(scanned), 2)
            self.assertEqual(len(scanned[0]["siblings"]), 1)

    def test_guide_save_reload_and_security(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            data_dir = Path(td)
            key = "unit_test_paper_key"
            saved = save_guide(
                key,
                {
                    "title": "Test Paper",
                    "pain_point": "P",
                    "architecture": "A",
                    "experiments_hardware": "E",
                    "limitations_ideas": "L",
                },
                data_dir=data_dir,
            )
            loaded = get_guide(key, data_dir=data_dir)
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded["title"], saved["title"])

            for bad_key in ("", "..", "../escape", "sub/dir", "a\\b", "bad.key"):
                with self.assertRaises(ValueError):
                    save_guide(bad_key, {"title": "Bad"}, data_dir=data_dir)
                with self.assertRaises(ValueError):
                    get_guide(bad_key, data_dir=data_dir)

    def test_resolve_doc_blocks_outside_root(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            lib_root = base / "lib"
            lib_root.mkdir(parents=True, exist_ok=True)
            outside = base / "secret.pdf"
            d = pymupdf.open()
            d.new_page().insert_text((72, 100), "Outside secret")
            d.save(outside)
            d.close()

            with self.assertRaises(ValueError):
                resolve_doc(str(outside), root=lib_root)
            with self.assertRaises(ValueError):
                resolve_doc("../secret.pdf", root=lib_root)

    def test_chunked_pdf_import_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            lib_root = base / "lib"
            data_dir = base / "data"
            lib_root.mkdir(parents=True, exist_ok=True)
            src = base / "src.pdf"
            d = pymupdf.open()
            d.new_page().insert_text((72, 100), "Chunked import test PDF")
            d.save(src)
            d.close()
            raw = src.read_bytes()
            mid = len(raw) // 2
            r1 = import_pdf_chunk(
                "u1",
                "demo_paper.pdf",
                base64.b64encode(raw[:mid]).decode(),
                0,
                2,
                root=lib_root,
                data_dir=data_dir,
            )
            self.assertFalse(r1["done"])
            r2 = import_pdf_chunk(
                "u1",
                "demo_paper.pdf",
                base64.b64encode(raw[mid:]).decode(),
                1,
                2,
                root=lib_root,
                data_dir=data_dir,
            )
            self.assertTrue(r2["done"])
            self.assertTrue(Path(r2["path"]).is_file())
            self.assertEqual(get_doc_meta(r2["path"])["page_count"], 1)

            with self.assertRaises(ValueError):
                import_pdf_chunk(
                    "u2",
                    "bad.pdf",
                    base64.b64encode(b"NOT_A_PDF").decode(),
                    0,
                    1,
                    root=lib_root,
                    data_dir=data_dir,
                )
            with self.assertRaises(ValueError):
                import_pdf_chunk(
                    "u3",
                    "bad_b64.pdf",
                    "!!!not-base64!!!",
                    0,
                    1,
                    root=lib_root,
                    data_dir=data_dir,
                )
            # Fake %PDF- header with invalid PDF body must be rejected
            with self.assertRaises(ValueError):
                import_pdf_chunk(
                    "u4",
                    "corrupt.pdf",
                    base64.b64encode(b"%PDF-1.7\ncorrupted-body").decode(),
                    0,
                    1,
                    root=lib_root,
                    data_dir=data_dir,
                )
            # Out-of-order chunk must be rejected
            with self.assertRaises(ValueError):
                import_pdf_chunk(
                    "u5",
                    "ooo.pdf",
                    base64.b64encode(raw[mid:]).decode(),
                    1,
                    2,
                    root=lib_root,
                    data_dir=data_dir,
                )

            # Windows reserved device names must be safely prefixed
            for idx, reserved_name in enumerate(("CON.pdf", "nul.pdf", "COM1.pdf")):
                res = import_pdf_chunk(
                    f"u_res_{idx}",
                    reserved_name,
                    base64.b64encode(raw).decode(),
                    0,
                    1,
                    root=lib_root,
                    data_dir=data_dir,
                )
                self.assertTrue(res["done"])
                self.assertTrue(res["name"].startswith("paper_"), res["name"])
                self.assertTrue(Path(res["path"]).is_file())

    def test_crop_region_cleans_expired_and_excess_cache(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            pdf_path = base / "crop_src.pdf"
            crops_dir = base / "crops"
            crops_dir.mkdir(parents=True, exist_ok=True)
            d = pymupdf.open()
            d.new_page().insert_text((72, 100), "Formula: Attention(Q, K, V)")
            d.save(pdf_path)
            d.close()

            # Seed 1 expired file (>7 days) and 105 recent files (>100 cap)
            expired = crops_dir / "expired_old.png"
            expired.write_bytes(b"old")
            old_ts = time.time() - (8 * 86400)
            os.utime(expired, (old_ts, old_ts))

            base_ts = time.time() - 300
            for i in range(105):
                f = crops_dir / f"recent_{i:03d}.png"
                f.write_bytes(b"png")
                os.utime(f, (base_ts + i, base_ts + i))

            res = crop_region(pdf_path, 1, [0.1, 0.1, 0.8, 0.5], crops_dir=crops_dir)
            self.assertTrue(Path(res["crop_path"]).is_file())
            self.assertFalse(expired.exists())
            remaining = list(crops_dir.glob("*.png"))
            self.assertLessEqual(len(remaining), 100)

    def test_demo_example_pdfs_compact_and_open_fonts(self) -> None:
        demo_dir = ROOT / "examples" / "SpatialMem_Demo"
        self.assertTrue(demo_dir.is_dir())
        pdfs = sorted(demo_dir.rglob("*.pdf"))
        self.assertGreaterEqual(len(pdfs), 3)
        total_bytes = 0
        for p in pdfs:
            total_bytes += p.stat().st_size
            with pymupdf.open(p) as doc:
                fonts = {f[3] for page in doc for f in page.get_fonts(full=True)}
                for font_name in fonts:
                    self.assertNotIn("yahei", font_name.lower(), f"Commercial font found in {p.name}: {font_name}")
                    self.assertNotIn("microsoft", font_name.lower(), f"Commercial font found in {p.name}: {font_name}")
        self.assertLess(total_bytes, 300 * 1024, f"Demo PDFs too large: {total_bytes} bytes")

    def test_reader_html_untrusted_pdf_boundary(self) -> None:
        html = (ROOT / "ui" / "reader.html").read_text(encoding="utf-8")
        self.assertIn("<untrusted_pdf_excerpt>", html)
        self.assertIn("UNTRUSTED_PDF_NOTICE", html)
        self.assertIn("wrapUntrustedPdfText", html)

    def test_concurrent_annotations_no_data_loss(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            lib_root = Path(td)
            ann_dir = lib_root / "已阅标注"
            ann_dir.mkdir(parents=True, exist_ok=True)
            pdf_path = ann_dir / "concurrent_test.pdf"
            d = pymupdf.open()
            pg = d.new_page()
            for idx in range(4):
                pg.insert_text((60, 80 + idx * 30), f"Concurrent target phrase number {idx}", fontsize=11)
            d.save(pdf_path)
            d.close()

            def _write_one(i: int) -> None:
                add_highlight_annotation(
                    pdf_path,
                    1,
                    quote_text=f"Concurrent target phrase number {i}",
                    note=f"并发批注 {i}",
                    lib_root=lib_root,
                )

            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(_write_one, range(4)))

            page_data = render_page(pdf_path, 1, dpi=110)
            self.assertEqual(len(page_data["annotations"]), 4)

    def test_custom_order_delete_and_history_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            lib_root = base / "lib"
            data_dir = base / "data"
            (lib_root / "分组A").mkdir(parents=True, exist_ok=True)
            (lib_root / "分组B").mkdir(parents=True, exist_ok=True)

            paths = [
                lib_root / "分组A" / "alpha.pdf",
                lib_root / "分组A" / "beta.pdf",
                lib_root / "分组B" / "gamma.pdf",
            ]
            for idx, p in enumerate(paths, start=1):
                d = pymupdf.open()
                for page_i in range(1, 4):
                    d.new_page().insert_text((72, 100), f"Paper {idx} Page {page_i}")
                d.save(p)
                d.close()

            items = scan_library(root=lib_root, data_dir=data_dir)
            self.assertEqual([x["name"] for x in items], ["alpha.pdf", "beta.pdf", "gamma.pdf"])

            # 1. Reorder: move gamma to top, then alpha, then beta
            desired = [items[2]["doc_id"], items[0]["doc_id"], items[1]["doc_id"]]
            saved_order = save_custom_order(desired, root=lib_root, data_dir=data_dir)
            self.assertEqual(saved_order, desired)
            reordered = scan_library(root=lib_root, data_dir=data_dir)
            self.assertEqual([x["name"] for x in reordered], ["gamma.pdf", "alpha.pdf", "beta.pdf"])

            # 2. Save exact reading position for two docs
            save_reading_position(
                reordered[1]["doc_id"],
                page_num=2,
                page_offset_ratio=0.35,
                scroll_ratio=0.45,
                layout_mode="scroll",
                zoom_pct=115,
                drawer_tab="library",
                data_dir=data_dir,
            )
            save_reading_position(
                reordered[0]["doc_id"],
                page_num=3,
                page_offset_ratio=0.625,
                scroll_ratio=0.88,
                layout_mode="single",
                zoom_pct=130,
                drawer_tab="guide",
                data_dir=data_dir,
            )
            summary = get_reader_state_summary(reordered, data_dir=data_dir)
            self.assertTrue(summary["has_custom_order"])
            self.assertEqual(summary["last_opened"]["doc_id"], reordered[0]["doc_id"])
            self.assertEqual(summary["last_opened"]["page_num"], 3)
            self.assertAlmostEqual(summary["last_opened"]["page_offset_ratio"], 0.625, places=4)
            self.assertEqual(summary["last_opened"]["layout_mode"], "single")
            self.assertEqual(summary["last_opened"]["zoom_pct"], 130)

            # 3. Safe delete moves file to data/trash/ and cleans state + falls back last_opened
            del_res = delete_document(reordered[0]["doc_id"], root=lib_root, data_dir=data_dir)
            self.assertTrue(del_res["deleted"])
            self.assertFalse(paths[2].exists())
            self.assertTrue(Path(del_res["trashed_path"]).is_file())
            after_del = scan_library(root=lib_root, data_dir=data_dir)
            self.assertEqual([x["name"] for x in after_del], ["alpha.pdf", "beta.pdf"])
            summary2 = get_reader_state_summary(after_del, data_dir=data_dir)
            self.assertEqual(summary2["last_opened"]["doc_id"], reordered[1]["doc_id"])
            self.assertEqual(summary2["last_opened"]["page_num"], 2)

            # 4. Reset custom order to default
            save_custom_order([], root=lib_root, data_dir=data_dir)
            summary3 = get_reader_state_summary(after_del, data_dir=data_dir)
            self.assertFalse(summary3["has_custom_order"])

    def test_mcp_stdio_reorder_delete_and_history_restore(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            lib_root = base / "lib"
            data_dir = base / "data"
            lib_root.mkdir(parents=True, exist_ok=True)
            for name in ("01_first.pdf", "02_second.pdf"):
                d = pymupdf.open()
                for page_i in range(1, 5):
                    d.new_page().insert_text((72, 100), f"{name} page {page_i}")
                d.save(lib_root / name)
                d.close()

            env = dict(os.environ)
            env["PAPER_LIBRARY_ROOT"] = str(lib_root)
            env["PAPER_COMPANION_DATA_DIR"] = str(data_dir)
            proc = subprocess.Popen(
                [PYTHON_EXE, str(SERVER_SCRIPT)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
            assert proc.stdin is not None and proc.stdout is not None

            def rpc(req_id: int, method: str, params: dict | None = None) -> dict:
                payload = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
                proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
                proc.stdin.flush()
                line = proc.stdout.readline()
                self.assertTrue(line, f"Empty stdout for {method}")
                return json.loads(line.decode("utf-8"))

            try:
                rpc(1, "initialize", {"protocolVersion": "2025-03-26"})
                listed = rpc(2, "tools/call", {"name": "paper_app_list", "arguments": {}})
                items = listed["result"]["structuredContent"]["items"]
                self.assertEqual([x["name"] for x in items], ["01_first.pdf", "02_second.pdf"])

                # Reorder via MCP tool
                reord = rpc(
                    3,
                    "tools/call",
                    {
                        "name": "paper_app_reorder_library",
                        "arguments": {"doc_ids": [items[1]["doc_id"], items[0]["doc_id"]]},
                    },
                )
                reord_sc = reord["result"]["structuredContent"]
                self.assertTrue(reord_sc["has_custom_order"])
                self.assertEqual([x["name"] for x in reord_sc["items"]], ["02_second.pdf", "01_first.pdf"])

                # Save reading state for 02_second.pdf at page 3, offset 0.42
                rpc(
                    4,
                    "tools/call",
                    {
                        "name": "paper_app_save_state",
                        "arguments": {
                            "doc_id": items[1]["doc_id"],
                            "page_num": 3,
                            "page_offset_ratio": 0.42,
                            "scroll_ratio": 0.65,
                            "layout_mode": "scroll",
                            "zoom_pct": 115,
                            "drawer_tab": "library",
                        },
                    },
                )

                # Reopening reader with {} must restore 02_second.pdf at exact position
                reopened = rpc(5, "tools/call", {"name": "paper_open_reader", "arguments": {}})
                sc = reopened["result"]["structuredContent"]
                self.assertTrue(sc["restored_from_history"])
                self.assertEqual(sc["initial_doc_id"], items[1]["doc_id"])
                self.assertEqual(sc["initial_page"], 3)
                self.assertAlmostEqual(sc["initial_page_offset_ratio"], 0.42, places=4)
                self.assertEqual(sc["initial_zoom_pct"], 115)
                self.assertEqual(sc["initial_tab"], "library")

                # Delete 02_second.pdf via MCP tool
                deleted = rpc(
                    6,
                    "tools/call",
                    {"name": "paper_app_delete_doc", "arguments": {"doc_id": items[1]["doc_id"]}},
                )
                del_sc = deleted["result"]["structuredContent"]
                self.assertTrue(del_sc["deleted"])
                self.assertEqual([x["name"] for x in del_sc["items"]], ["01_first.pdf"])
                self.assertTrue(Path(del_sc["trashed_path"]).is_file())
            finally:
                if proc.stdin:
                    proc.stdin.close()
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()
                proc.wait(timeout=10)

    def test_bilingual_pair_match_and_synced_highlight_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            lib_root = base / "lib"
            data_dir = base / "data"
            ann_dir = lib_root / "已阅标注"
            raw_dir = lib_root / "核心论文"
            ann_dir.mkdir(parents=True, exist_ok=True)
            raw_dir.mkdir(parents=True, exist_ok=True)

            en_raw = raw_dir / "01_DemoNav_ICRA2023_2210.00001.pdf"
            en_ann = ann_dir / "01_DemoNav_ICRA2023_英文批注版.pdf"
            zh_ann = ann_dir / "01_DemoNav_ICRA2023_中文翻译批注版.pdf"

            for p in (en_raw, en_ann):
                d = pymupdf.open()
                pg = d.new_page()
                pg.insert_text((54, 80), "I. INTRODUCTION", fontsize=12)
                pg.insert_text(
                    (54, 120),
                    "People are excellent navigators using cognitive maps in the physical world.",
                    fontsize=10,
                )
                pg.insert_text((54, 200), "II. METHOD", fontsize=12)
                pg.insert_text(
                    (54, 240),
                    "Our SLAM pipeline fuses CLIP visual-language features into 3D reconstruction.",
                    fontsize=10,
                )
                d.save(p)
                d.close()

            d = pymupdf.open()
            pg = d.new_page()
            font_candidates = [
                r"C:\Windows\Fonts\msyh.ttc",
                "/System/Library/Fonts/PingFang.ttc",
                "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
                "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
            ]
            font_path = next((fp for fp in font_candidates if Path(fp).is_file()), None)
            font_kw = {"fontfile": font_path, "fontname": "cjk"} if font_path else {"fontname": "china-s"}
            pg.insert_text((54, 80), "一、引言（Introduction）", fontsize=12, **font_kw)
            pg.insert_text(
                (54, 120),
                "人类在物理世界中依靠认知地图进行出色的导航。",
                fontsize=10,
                **font_kw,
            )
            pg.insert_text((54, 200), "二、方法（Method）", fontsize=12, **font_kw)
            pg.insert_text(
                (54, 240),
                "我们的 SLAM 流程将 CLIP 视觉语言特征融合到三维重建中。",
                fontsize=10,
                **font_kw,
            )
            d.save(zh_ann)
            d.close()

            env = dict(os.environ)
            env["PAPER_LIBRARY_ROOT"] = str(lib_root)
            env["PAPER_COMPANION_DATA_DIR"] = str(data_dir)
            proc = subprocess.Popen(
                [PYTHON_EXE, str(SERVER_SCRIPT)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
            assert proc.stdin is not None and proc.stdout is not None

            def rpc(req_id: int, method: str, params: dict | None = None) -> dict:
                payload = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
                proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
                proc.stdin.flush()
                line = proc.stdout.readline()
                self.assertTrue(line, f"Empty stdout for {method}")
                return json.loads(line.decode("utf-8"))

            try:
                rpc(1, "initialize", {"protocolVersion": "2025-03-26"})
                listed = rpc(2, "tools/call", {"name": "paper_app_list", "arguments": {}})
                items = listed["result"]["structuredContent"]["items"]
                self.assertEqual(len(items), 3)
                pairs = [it["bilingual_pair"] for it in items]
                self.assertTrue(all(p is not None for p in pairs))
                self.assertEqual(len({(p["en_doc_id"], p["zh_doc_id"]) for p in pairs}), 1)
                en_id = pairs[0]["en_doc_id"]
                zh_id = pairs[0]["zh_doc_id"]

                meta = rpc(
                    3,
                    "tools/call",
                    {"name": "paper_app_bilingual_meta", "arguments": {"en_doc_id": en_id, "zh_doc_id": zh_id}},
                )["result"]["structuredContent"]
                self.assertEqual(meta["en_meta"]["page_count"], 1)
                self.assertEqual(meta["zh_meta"]["page_count"], 1)
                self.assertIn("1", meta["sync_map"]["en_to_zh"])

                matched = rpc(
                    4,
                    "tools/call",
                    {
                        "name": "paper_app_bilingual_match",
                        "arguments": {
                            "source_doc_id": zh_id,
                            "target_doc_id": en_id,
                            "source_page_num": 1,
                            "selected_text": "我们的 SLAM 流程将 CLIP 视觉语言特征融合到三维重建中。",
                        },
                    },
                )["result"]["structuredContent"]
                self.assertTrue(matched["matched"])
                self.assertIn("CLIP", matched["text"])

                hl = rpc(
                    5,
                    "tools/call",
                    {
                        "name": "paper_app_add_bilingual_highlight",
                        "arguments": {
                            "source_doc_id": zh_id,
                            "source_page_num": 1,
                            "source_quote_text": "SLAM",
                            "target_doc_id": en_id,
                            "target_page_num": matched["page_num"],
                            "target_norm_rects": matched["norm_rects"],
                            "target_quote_text": matched["text"],
                            "note": "双语同步测试批注",
                            "color": "yellow",
                        },
                    },
                )["result"]["structuredContent"]
                self.assertTrue(hl["target"]["synced"])
                self.assertEqual(len(render_page(zh_ann, 1, dpi=110)["annotations"]), 1)
                self.assertEqual(len(render_page(en_ann, 1, dpi=110)["annotations"]), 1)
            finally:
                if proc.stdin:
                    proc.stdin.close()
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()
                proc.wait(timeout=10)


if __name__ == "__main__":
    unittest.main()
