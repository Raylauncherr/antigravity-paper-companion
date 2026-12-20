# Changelog

All notable changes to **论文伴读台 (Paper Companion)** will be documented in this file.

## [1.0.0] - 2026-12-20

### Added
- Antigravity MCP App plugin (`aux_pane` side pane + `global` full-page view) for local PDF reading.
- Dual-mode interaction: drag-select text and 220 DPI formula/figure region cropping with instant AI explanation bridge.
- Bilingual EN/ZH side-by-side reading, automatic paragraph alignment, and synced bilingual highlight annotations.
- Structured 4-point reading guide cards persisted as local JSON.
- Native PDF highlight and margin-note writing with automatic copy-on-write protection into `已阅标注/`.
- One-click cross-platform Antigravity installers (`install.bat`, `install.ps1`, `install.sh`) and uninstallers (`uninstall.ps1`, `uninstall.sh`) with seamless upgrade support.
- Security hardening: strict path-traversal guards, upload chunk/size limits, HTML escaping for PDF FreeText notes, and zero-PII defaults.
