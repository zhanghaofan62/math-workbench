# 数学工作台：在自己的电脑上使用

这是一个**从空库开始的单机教师工作台**。不需要账号、API 密钥、学生名单或现成题库，即可录题、组卷和批改。以下命令适用于 Linux；已验证的组合是 Linux x86-64、Python 3.10 和 Chromium。其他系统未做同等验证。

## 第一次启动

1. 将这份 `workbench` **复制**到自己有写入权限、不对外共享的普通目录。请在副本里使用，保留一份未运行的原件。打开终端进入含 `main.py` 的目录。
2. 准备 Python 3.10、`venv`、`pip` 和浏览器。若要导出 PDF / Word，还需由管理员预先安装 Pandoc、带中文和额外宏包的 TeX Live（XeLaTeX、`ctexart`、Fandol、TikZ、`adjustbox` 等）。可用 `xelatex --version`、`kpsewhich ctexart.cls`、`pandoc --version` 检查。高级导入和讲义引擎有各自的附加依赖，不是手工录题的前提。
3. 建一个新虚拟环境。安装依赖与运行工作台是两件事：**离线机器**请让管理员提供与本机系统、Python 版本相符且已审核的完整 wheel 目录，然后执行下列命令；把路径替换为实际目录。此候选不附依赖包，也不会自动下载排版工具。

   ```sh
   python3.10 -m venv .venv
   .venv/bin/python -m pip install --no-index --find-links=/path/to/wheels -r requirements.txt
   .venv/bin/python -m pip check
   ```

   若管理员允许在安装阶段使用受信任的软件源，可以用 `.venv/bin/python -m pip install -r requirements.txt` 替代安装行；**这一步会联网**，勿在必须离线时使用。

4. 在同一目录执行：

   ```sh
   .venv/bin/python -m uvicorn main:app --host 127.0.0.1 --port 8000 --no-proxy-headers --no-access-log
   ```

   保留此终端，在本机浏览器打开 `http://127.0.0.1:8000/`。首次启动会自动建库，空列表是正常现象。进入「模块一」，填写自己编写的题干、题型、难度和答案，点保存；再用左上角菜单切到「模块二」组卷。若端口被占用，把命令和浏览器地址中的 `8000` **同时**换成另一个未使用的端口。用完后回到终端按 **Ctrl+C**，等命令提示符重新出现。下次重复第 4 步，原数据仍在。

## 数据与边界

- 数据跟随这份工作副本：主库是同目录的 `math_question_bank.db`；本地备份及元数据在 `data_backup/`；本机令牌在 `.system_generated/local_token`；学生照片等在 `static/uploads/`。这些目录首次启动或使用时才会创建。**停机后备份整份工作副本**，放在受限位置。不要将运行过的目录、数据库、照片、令牌或分享链接发给别人；需要全新空库时，从未运行的原件重新复制，别删除旧库。
- 默认不启动外部推送、云同步或自动出题。Python 的出站连接与浏览器对其他站点的请求默认受限；不填写外部 URL、不要设置外联开关。AI 缺少密钥会明确报错，手动流程照常使用。没有授权的知识图谱、固定卷、字体或预置课件时，相关功能为空或降级，不会自动获取它们。
- **仅限本机回环。** 另一个设备无法使用本机的 `127.0.0.1`；请勿改为监听所有地址，也不要架代理或转发端口。系统排版工具不受 Python 网络保护约束；只导入自己信任且有权使用的内容，处理外来文档时另行隔离。
