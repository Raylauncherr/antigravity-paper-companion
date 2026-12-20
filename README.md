<div align="center">

<img src="assets/logo.svg" alt="Paper Companion Logo" width="96" height="96" />

# Antigravity Paper Companion · 反重力 Gemini 论文伴读台

**专为 Google Antigravity（反重力）× Gemini 打造的本地 PDF 论文精读插件**  
*100% 本地运行 · 划词/框选直连 Gemini · 中英双语同步比对 · 一键生成导读与原生 PDF 批注*

[![Antigravity MCP App](https://img.shields.io/badge/Antigravity-Gemini%20MCP%20Plugin-3b82f6?style=flat-square&logo=google&logoColor=white)](https://github.com/Raylauncherr/antigravity-paper-companion)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-22c55e?style=flat-square&logo=python&logoColor=white)](#环境要求)
[![100% Local](https://img.shields.io/badge/Privacy-100%25%20Local%20Offline-0f172a?style=flat-square)](#隐私与安全设计)
[![License: MIT](https://img.shields.io/badge/License-MIT-f59e0b?style=flat-square)](LICENSE)

[✨ 核心亮点](#核心功能与闪光点) · [📦 在线范例](#内置处理后英文论文范例) · [🚀 一键安装](#一键安装到-antigravity反重力) · [🔄 无缝升级](#日常维护与一键升级) · [🔒 隐私与安全](#隐私与安全设计)

</div>

<p align="center">
  <img src="docs/images/hero_showcase.jpg" alt="Paper Companion in Antigravity IDE" width="96%" />
</p>

---

## 为什么做「论文伴读台」？

传统的英文论文阅读流程往往割裂在 **PDF 阅读器、翻译软件、截图工具、AI 网页聊天、笔记软件** 五个窗口之间，来回切屏、复制公式乱码、批注和原件混在一起。

**论文伴读台（Paper Companion）** 是专为 **Antigravity（反重力）** 打造的原生侧边栏（`aux_pane`）与全屏视图（`global`）MCP App 插件：一边在右侧沉浸式精读 PDF，一边与左侧 **Gemini** 无缝联动——**划词即问、框图即解、一键出导读、批注直接写回原生 PDF**，全程零云端中转、零遥测。

---

## 核心功能与闪光点

| 功能模块 | 解决的痛点 | 伴读台体验 |
| :--- | :--- | :--- |
| **📥 一键导入 PDF** | 手动找目录拷贝文献繁琐 | 顶部按钮一键选择本地 PDF，自动分片安全校验并归档到 `导入文献/`，支持拖拽排序与搜索 |
| **🌐 中文译本 & 中英双语比对** | 英文原版与中文翻译来回切屏 | 一键触发生成中文译本与双语批注版；自动配对同篇论文的 EN/ZH 版本，左右分栏同步滚动 + 双语同步高亮 |
| **✨ 划词 / 框选直连 Gemini** | 公式复制乱码、图表无法直接提问 | 拖选文字一键交给 Gemini 解释；框选公式/架构图以 **220 DPI** 高清截取直发对话拆解 |
| **📖 一键四重点结构化导读** | 读完长论文抓不住重点、复盘困难 | 一键让 Gemini 精读全文生成「痛点 / 架构 / 实验硬件 / 局限切入点 / 汇报一句话」卡片并本地持久化 |
| **🖍️ 一键原生 PDF 批注回写** | 网页笔记脱离 PDF、或破坏原始论文 | 写入真正符合 PDF 标准的彩色高亮与页眉/页脚笔记；首次写入自动克隆到 `已阅标注/`，**原件绝对只读保护** |
| **🔖 断点续读与状态记忆** | 下次打开忘了看到哪一页 | 自动记住每篇论文的页码、滚动偏移、缩放比例与双语模式，再次打开精准回到上次位置 |

---

### 1. 划词 & 220 DPI 框选公式图表，轻松交给 Gemini 拆解

- **🖱️ 划选文字模式**：直接在 PDF 渲染页面上拖选任意中英文段落，弹出悬浮操作条，一键执行 **「✨ 立即解析」「📎 附到输入框」「🖍️ 写入高亮批注」「📋 复制」**。
- **✂️ 框选公式 / 图表模式**：遇到复杂数学推导、网络结构图或实验表格，直接拉框以 **220 DPI** 高清裁图，直接发送给左侧 Gemini 看图精讲。
- **📖 一键生成四重点导读**：点击右侧抽屉「⚡ 一键生成四重点导读」，Gemini 会自动精读全文并通过 `paper_save_guide` 回写结构化导读卡片；卡片上的每个核心术语标签均可点击，让 Gemini 用大白话即时解释。

<p align="center">
  <img src="docs/images/ai_workflow.jpg" alt="Drag-Select Text, 220 DPI Crop to Gemini & 4-Point Reading Guide" width="94%" />
</p>

---

### 2. 英文文献生成中文版 & 中英双语同步比对 + 原生 PDF 批注

- **一键生成中文译本 / 双语批注版**：点击「✍️ 一键生成中英批注版 PDF」，即可联动 Gemini 生成对应的中文翻译批注版并自动归档。
- **离线中英段落对齐引擎**：内置 `paper_core/bilingual.py` 跨语言对齐引擎，自动关联英文原版、英文批注版、中文译本与中文批注版；开启双语分栏后支持 **页码进度联动、跨语言段落匹配与双语同步高亮**。
- **原件只读保护（Copy-on-Write）**：所有高亮批注与页眉/页脚空白处笔记均写入标准 PDF 批注对象（用 Adobe / WPS / Edge / Preview 打开同样可见）。首次对原始论文写入时，自动克隆到文献库的 `已阅标注/` 子目录，绝不修改原始干净文献。

<p align="center">
  <img src="docs/images/bilingual_sync.jpg" alt="Bilingual EN/ZH Side-by-Side Reading and Copy-on-Write Native PDF Annotation" width="94%" />
</p>

---

## 内置处理后英文论文范例

仓库内已附带一套**零个人隐私、MIT 开源可自由测试**的完整处理范例（[`examples/SpatialMem_Demo/`](examples/SpatialMem_Demo/)），克隆仓库后即可直接体验双语对照、原生批注与导读卡片：

```text
examples/SpatialMem_Demo/
├── 01_SpatialMem_Demo2026.pdf                     # 原始英文论文（含摘要、方法、图1公式框、表1、局限）
├── spatialmem_demo2026_guide.json                 # 对应的四重点结构化导读卡片 JSON
└── 已阅标注/
    ├── 01_SpatialMem_Demo2026_英文批注版.pdf       # 已写入彩色高亮 + 中文弹窗批注 + 页脚笔记
    └── 01_SpatialMem_Demo2026_中文翻译批注版.pdf   # 对应中文译本 + 双语同步高亮与页脚导读
```

详细体验步骤见 [`examples/README.md`](examples/README.md)。

---

## 一键安装到 Antigravity（反重力）

### 环境要求

- **Python 3.10+**
- 已安装 **Antigravity** 桌面端

### Windows（一键安装）

1. 从 GitHub 拉取仓库：

```powershell
git clone https://github.com/Raylauncherr/antigravity-paper-companion.git
cd antigravity-paper-companion
```

2. 双击运行 **`install.bat`**，或在 PowerShell 中执行：

```powershell
.\install.ps1
```

也支持一行命令静默安装并自定义文献目录与批注署名：

```powershell
.\install.ps1 -LibraryRoot "E:\Papers" -Author "Reader" -NonInteractive
```

### macOS / Linux（一键安装）

```bash
git clone https://github.com/Raylauncherr/antigravity-paper-companion.git
cd antigravity-paper-companion
chmod +x install.sh uninstall.sh
./install.sh
```

静默安装示例：

```bash
./install.sh --library-root "$HOME/Documents/PaperCompanionLibrary" --author "Reader" --yes
```

### 一键安装脚本会自动完成什么？

1. 自动检测本机 Python 3.10+。
2. 将插件文件复制到 Antigravity 用户插件目录：
   - Windows：`%USERPROFILE%\.gemini\config\plugins\paper-companion\`
   - macOS / Linux：`~/.gemini/config/plugins/paper-companion/`
3. 在插件目录内创建独立 `.venv` 并安装依赖（`pymupdf`、`Pillow`），不污染全局 Python 环境。
4. 原子生成/合并插件 `mcp_config.json`（**绝不修改** Antigravity 全局 `config.json`）。
5. 自动运行 `run_server.py --doctor` 执行健康自检。

安装完成后，打开 Antigravity → **Customizations / Plugins** 启用「**论文伴读台**」即可开始使用（若未立即显示，刷新或重启 Antigravity 即可）。

---

## 日常维护与一键升级

后续仓库发布新版本时，拉取最新代码并重新运行安装脚本即可无缝升级：

```powershell
# Windows
git pull
.\install.ps1
```

```bash
# macOS / Linux
git pull
./install.sh
```

升级时会自动备份 `mcp_config.json.bak`，**完整保留**你已配置的 `PAPER_LIBRARY_ROOT`、自定义环境变量、批注署名以及插件 `data/` 中的导读卡片、裁图与阅读进度。

### 安全卸载

卸载脚本内置根目录/用户目录/符号链接防护与插件清单校验，且**绝不删除你的 PDF 文献库**：

```powershell
# Windows（加 -KeepData 可保留导读与阅读进度）
.\uninstall.ps1
```

```bash
# macOS / Linux（加 --keep-data 可保留导读与阅读进度）
./uninstall.sh
```

---

## 系统架构与隐私安全

```mermaid
flowchart LR
    A["Antigravity 左侧对话 (Gemini)"] <-->|"MCP App Bridge<br/>ui/message · context"| B["右侧边栏 UI<br/>ui/reader.html (零外链)"]
    B <-->|"JSON-RPC stdio"| C["本地 MCP 服务端<br/>run_server.py"]
    C --> D["paper_core/library.py<br/>扫描 · 双语配对 · 导读持久化"]
    C --> E["paper_core/pdf_engine.py<br/>PyMuPDF 渲染 · 220 DPI 裁图 · 原生批注"]
    C --> F["paper_core/bilingual.py<br/>离线中英段落对齐与页码映射"]
    D & E --> G["本地 PDF 文献库<br/>(原件只读 · 批注写至 已阅标注/)"]
```

### 隐私与安全设计

- **100% 本地离线**：除你主动在 Antigravity 中点击发送给 Gemini 的选中片段或裁图外，插件本身无任何外网请求、无遥测、无云端上传。
- **严格路径边界**：所有读取、删除、导入、批注写入均在 `resolve()` 后逐次校验 `relative_to()`，防止路径穿越与符号链接逃逸。
- **并发与原子写保护**：PDF 批注写入采用文档级互斥锁 + 唯一临时文件原子替换；分片上传内置会话锁、顺序校验、大小上限（200 MiB）与 PDF 结构校验。
- **前端通信校验**：MCP App iframe 严格校验入站 `postMessage` 来源为父窗口并转义富文本内容。

---

## 环境变量说明

| 环境变量 | 说明 | 默认值 |
| :--- | :--- | :--- |
| `PAPER_LIBRARY_ROOT` | 本地 PDF 文献库根目录 | `~/Documents/PaperCompanionLibrary` |
| `PAPER_COMPANION_DATA_DIR` | 导读 JSON、裁图缓存、阅读状态与回收站目录 | `<plugin_dir>/data` |
| `PAPER_COMPANION_AUTHOR` | 写入原生 PDF 批注时的默认作者署名 | `Reader` |

---

## 开发与自测

```powershell
# 安装开发依赖
pip install -r requirements.txt

# 运行健康检查（默认隐藏绝对路径与文件名，加 --verbose 显示详情）
python run_server.py --doctor

# 运行全部 10 项隔离单元测试与安全联调测试
python -m unittest discover -s tests -v
```

---

## License

本项目采用 [MIT License](LICENSE) 开源，欢迎 Star、Fork 与提交 Issue / PR！
