# 本地讲义生成器（裁剪版）

只需 Python 3.10+ 标准库。由一份明确指定的 UTF-8 JSON 生成学生版、教师版各一份 HTML 和 DOCX，不用数据库、Office、字体文件、参照模板、账号或网络。在候选根目录运行：

```sh
python3 -B handout/build.py handout/example.json --out ./lesson-output
```

也可直接双击 `index.html`，在浏览器中修改示例 JSON → 选择学生版/教师版 → **生成讲义** → 下载当前讲义 HTML 或打印。无需启动服务，不读取本地文件，不上传，也不保存草稿。编辑页供老师自己使用，不能当作学生讲义分发；下载按钮只导出已生成的指定版本。浏览器版使用固定答题行数。CLI 才按长度估行数并生成 Word。

`--out` 必须是一个**尚不存在**的目录，父目录须已存在；不要把生成目录放进分发物。先核对两个版本，给学生的文件仅限 `student.html` 或 `student.docx`。HTML 直接打开即可打印，是否另存为 PDF 由浏览器打印功能决定。此 CLI 不可替代原服务的 intake / plan / build 接口。

`example.json` 是为此候选新写的三道点阵练习，无个人身份、教学档案或外来试题。换成自己的文件时：顶层只接受 `title`、`questions`；每题必须有 `kind`（`single_choice` / `fill_in_blank` / `detailed_answer`）、`prompt`、`answer`，可选 `explanation`。最多 60 题、文件不超过 512 KiB。标题最多 100 字符，其他文本各最多 4096 字符。可用 Unicode 数学符号、换行及示例中的 choices / fillin 记号；一般 TeX、Markdown、链接、图片、HTML 都只会被当作文字，不解析或访问资源。

学生版根据题型与解答长度留作答行，不包含答案/解析段；教师版附答案和解析。**不要把提示答案写在题干或标题里**。程序不会处理输入文件本身的分发权。本版不包括个性化排课、导入/选题、OCR、媒体、数据库、AI、教师批注归档、旧封面/思维导图/高保真公式或独立 PDF 编译。

## 可选：旧工作台导出协议

在 `handout/` 目录运行，路径换成自己生成的目录。以下为兼容子集，不会自动载入教师名、旧题库或私有配置；不会覆盖现有结果。

```sh
python3 -B build.py example.json --out ./out-basic
# PDF 可选：须自行安装 Playwright 和匹配的 Chromium；此命令不会安装。
python3 -B -m src.handout.cli pdf --dir ./out-basic --kind student
# 打包已有的学生/教师 DOCX、PDF，另附清单；不会把 HTML/JSON/其他文件收进去。
python3 -B -m src.handout.cli export --dir ./out-basic --title 示例 --out ./demo.zip
# 以下只导出一种文档，不打包：
python3 -B -m src.handout.cli export --dir ./out-basic --kind teacher --format docx --out ./teacher-copy.docx
# 原讲义主题引擎（可选，需自行安装 python-docx）；单独生成增强样式版。
python3 -B build.py example.json --out ./out-themed --styled
```

`src/handout/export.py` 保留 `safe_name` / `lesson_stem` / `describe` / `package` / `write_package` 调用形状，与工作台的导出模块查找方式兼容。页数优先用自行安装的 PyMuPDF 读取，否则未知（0），不影响打包。PDF 子命令只接受简版 CLI 直接生成的三部件 DOCX，重新提取段落，用禁脚本、禁网络的本地 Chromium 打印成 PDF；不是对原 Word 排版逐像素复刻，不接收 `--styled` 版或外部文档。这些任选功能未打包任何运行时。另见[第三方与字体边界](../legal/THIRD-PARTY-ASSETS.md)。

## 来源

`layout.py` 从原讲义引擎 `handout/src/handout/compose.py` 审选留白估算、选项展开和标题文本三个功能；移除动态装载、数据访问及依赖，用输入题目的文本估算行数。`build.py`、示例和说明为候选新作；DOCX 是现场生成的简易 Open XML 文档，不包含外来 Word 模板、字体或媒体。主项目的许可边界不变，静态库另见 [第三方资源说明](../legal/THIRD-PARTY-ASSETS.md)。
