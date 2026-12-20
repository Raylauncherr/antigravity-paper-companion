# 处理后英文论文范例（SpatialMem Demo）

本目录提供一套**完全开源、零个人隐私**的论文处理全流程范例，帮助你快速直观体验「论文伴读台」的核心能力。

## 目录内容

```text
examples/SpatialMem_Demo/
├── 01_SpatialMem_Demo2026.pdf                       # 原始英文论文（干净原件，受只读保护）
├── spatialmem_demo2026_guide.json                   # AI 生成的四重点结构化导读卡片 JSON
└── 已阅标注/
    ├── 01_SpatialMem_Demo2026_英文批注版.pdf         # 原生 PDF 英文高亮 + 中文弹窗批注 + 页脚笔记
    └── 01_SpatialMem_Demo2026_中文翻译批注版.pdf     # 中文译本 + 双语同步高亮与页脚导读
```

## 如何在伴读台中直接体验

1. 将整个 `SpatialMem_Demo` 文件夹复制到你的文献库目录（默认为 `~/Documents/PaperCompanionLibrary/`）。
2. 如需直接预览预置的四重点导读卡片，将 `spatialmem_demo2026_guide.json` 复制到插件数据目录的 `guides/` 下并重命名为 `spatialmem_demo2026.json`（Windows 默认位于 `%USERPROFILE%\.gemini\config\plugins\paper-companion\data\guides\`）。
3. 在 Antigravity 中打开「论文伴读台」侧边栏：
   - 即可自动识别该论文的 **英文原版 / 英文批注版 / 中文翻译批注版** 三个版本；
   - 点击顶部双语对照按钮即可体验 **中英左右分栏同步滚动 & 段落对齐 & 双语同步高亮**；
   - 拖选任意英文段落或框选 Figure 1 公式图，即可一键交给 Gemini 实时拆解。
