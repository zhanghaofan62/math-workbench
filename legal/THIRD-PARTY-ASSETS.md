# 实际随附的浏览器库；讲义与导出资源边界

范围：`workbench/static/lib/`、`handout/` 的素材和排版依赖。本清单不是整个应用或 Python 环境的 SBOM，不是发布授权。以下两份 JS 是**重新取得的上游原件**，不是开发目录中同名的旧副本。随包许可保留原文；不要把第三方资源笼统改标为项目自身的许可证。

| 分发物（从仓库根计） | 版本、版权与使用 | 随附文本与处理 |
|---|---|---|
| `workbench/static/lib/katex/katex.min.js` | KaTeX **0.19.1**；Copyright (c) 2013–2020 Khan Academy and other contributors。浏览器数学表达式 → 原生 MathML。 | [MIT](licenses/katex-MIT.txt)；原样复制官方 npm 包 `package/dist/katex.min.js`。不得移除许可和版权声明。无自定义 CSS、扩展或字体。 |
| 同一 KaTeX 脚本内部的 SVG 字形衍生数据（非单独字体文件） | 上游 `package/src/stretchy.ts` 明示：“Many of the KaTeX SVG images have been adapted from glyphs in KaTeX fonts. Copyright (c) 2009-2010, Design Science, Inc. (<www.mathjax.org>); Copyright (c) 2014-2017 Khan Academy (<www.khanacademy.org>); Licensed under the SIL Open Font License, Version 1.1.” 使用 MathML 模式不代表这些字节不存在。 | [SIL OFL 1.1](licenses/katex-glyphs-OFL-1.1.txt)，原字形的条件保留，不单卖字形，不宣称改名/改作，未分发 WOFF/TTF/OTF。OFL 原文来自 SPDX license-list-data v3.26.0。 |
| `workbench/static/lib/dompurify/purify.min.js` | DOMPurify **3.5.0**；(c) Cure53 and other contributors。仅在确需呈现 HTML 的位置用于清洗，不能用于授权；普通文本优先 `textContent`。 | 上游 `MPL-2.0 OR Apache-2.0`；本候选按 **Apache-2.0** 条件使用，保留脚本原版权头。[Apache 2.0](licenses/dompurify-Apache-2.0.txt) 及上游备选 [MPL 2.0](licenses/dompurify-MPL-2.0.txt) 均随附；核对 npm tar，无单独 NOTICE。脚本未修改。末行相对 source map 只供开发工具调试；不含 map，不构成 CDN 回退。 |
| 上述 DOMPurify 内含的 Babel/regenerator 辅助函数 | 压缩文件内声明 `regenerator-runtime -- Copyright (c) 2014-present, Facebook, Inc.` 并指向 Babel helpers 的 MIT 文件。不是另装的运行时。 | [Babel helpers MIT](licenses/babel-helpers-MIT.txt)：Copyright (c) 2014-present Sebastian McKenzie and other contributors；Copyright (c) 2014-present, Facebook, Inc. (ONLY ./src/helpers/regenerator* files)。按同系列官方 `@babel/helpers` 7.29.7 许可档核对；不是从压缩结果推断具体工具链版本。 |

### 来源、校验与调用

[asset-lock.json](asset-lock.json) 含官方 npm 精确版本 tarball URL、**完整包 SHA-512 SRI**、逐文件归档成员名/字节数及 **SHA-256**；OFL 文本单独固定 URL 和哈希。先核验完整归档再按成员原样读取，不运行包安装脚本。两个 JS 在候选运行时均从本机加载，不调用 npm，也不需要 CDN。上游 JS 源码与构建说明：[KaTeX 对应提交](https://github.com/KaTeX/KaTeX/tree/8000fbd4e29cca2c0cb1e88b745af3ed2f436b66)、[DOMPurify 对应提交](https://github.com/cure53/DOMPurify/tree/dbed59119d6761e4fc321a4173355f77b2ee29db)。两项未修改上游发行物的取源码和核验方法见[对应源码说明](SOURCE.md)。

```js
// 两个脚本均从 /static/lib/ 下加载，页面自己持有容器；不加载 KaTeX CSS。
if (window.katex) katex.render(tex, node, {output: 'mathml', trust: false, throwOnError: false});
else node.textContent = tex;
// DOMPurify 缺失或不支持：只显示纯文本，不把未净化的内容放入 innerHTML。
```

MathML 要求现代浏览器。不要开启 `html` / `htmlAndMathml` 后期待本包提供 KaTeX 网页字体。若确需这些模式，由维护者另行从同一可信上游获取完整且配套的 CSS、字体、各字族版权/保留名称与许可，确认字体文件内、本体及衍生素材的条款，再做全离线静态部署；不能只按 KaTeX JS 的 MIT 授权字体。未启用自动渲染扩展、插图 URL、用户可控的可信宏或静默网络回退。

### 明确未随包的资源

| 对象 | 决定／替代 |
|---|---|
| 开发副本 KaTeX 0.16.8 + auto-render + CSS + WOFF/WOFF2 | 用上列 0.19.1 MathML-only 方案替代。旧 CSS 还引用未随开发目录提供的 TTF。 |
| 开发副本 DOMPurify 3.0.5 | 用新核验的 3.5.0 替代；不把旧包当安全维护基线。 |
| Marked 4.3.0、html2canvas 1.4.1 | 未分发。前者旧头部署名 Christopher Jeffrey (MIT)，后者署名 Niklas von Hertzen (MIT)，本地虽有 html2canvas 的 MIT 许可文本，但另含其他代码头；本次不需要 Markdown 解析器或客户端截图，不复制。 |
| Tailwind 浏览器整包；Font Awesome Free 6.4.0（代码 MIT／字体 OFL 1.1／图标 CC BY 4.0）；Inter、Outfit WOFF2 | 未分发。旧 Tailwind 有多个内嵌工具，不能只按一行 MIT 授权；FA 组件条款不同；两个独立字体缺版本/权利包配套。用原生控件、系统字体和自写 CSS。 |
| markmap/view、d3 3.5.6、d3-flextree | 无该图形能力在此白名单，未分发；不能凭目录名给整组套同一许可。需要时应从相符版本官方包取得完整源码、LICENSE 等，不从任意 CDN 拼装。 |
| exam-zh 字体配置/题型样式及配套 `.sty`、独立文档类 | 旧目录共 21 项，非一个可直接删减重发的单一制品。`exam-zh.cls` 和 9 个 `exam-zh-*.sty` 头部 v0.3.0 / LPPL 1.3c，多名权利人；另含 `environ`、`xeCJKfntef` 等 docstrip 生成物，及 `ulem`（单独保留声明许可）、`xdyydoc.cls` 等。未分发，也未用本项目许可证覆盖。需要原版组卷版式时，由操作者在系统 TeX Live/MiKTeX 中自行获取官方完整 exam-zh 及依赖；例如 TeX Live 的 `tlmgr info exam-zh` → 审查包的 source/doc/许可与工具链版本 → 明确安装后 `kpsewhich exam-zh.cls`，缺失就提示，不应静默下载。不同年代的 TeX 内核/库不保证兼容。 |
| 开发树预制 Word/PDF 模板、存量图、成品教案/题库、文字或字体二进制 | 均未分发。简版 DOCX、HTML 从新生成；主题版采用原引擎的**样式代码**和文字配置，不读取现有 DOCX。公式保留为文本；不提供旧高保真公式版式。 |
| 导出字体（系统 Fandol/Latin Modern、Noto CJK、Liberation，及商业系统字体） | 候选不包含字体软件。主题版只按名称建议已安装的自由字体；基本版用系统默认值。旧代码引用的宋体、微软雅黑、Cambria Math 等名称不是对文件的许可。若生成 PDF，宿主打印/排版工具可能嵌入字体子集；安装者须核对实际使用的字体及其嵌入、输出分发条件，不能用本表替代。 |

### 非捆绑工具

简版 CLI 和静态讲义页不需第三方运行时（除 Python 标准库或浏览器之外）。选择主题 DOCX 需要本机 `python-docx`（MIT，内部还依赖 lxml 等）；PDF 自动重排需要本机 Playwright Python（Apache-2.0）及相配 Chromium（多组件各自许可）；可选已有 PDF 页数统计使用 PyMuPDF（AGPL/商业许可二选一）。这些安装包、浏览器、默认模板和字体都**不**在分发目录，未在应用里添加自动安装命令。可在自己的环境通过操作系统/各项目官方发行包明确获取，若以后改为捆绑它们，须另做完整依赖、许可、源码和 NOTICE 审核。没有选装时仍可用双击静态页/基本 CLI 和手动打印。
