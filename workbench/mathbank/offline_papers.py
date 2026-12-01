# -*- coding: utf-8 -*-
"""线下诊断卷：固定 16 套「试卷 + 答题卡 + 答案」模板。

老师 2026-11-21 的要求：销售更愿意把纸质卷子发给家长。所以这里不再只发
模块五的诊断二维码，而是提供 4 册（六上 / 七上 / 八上 / 九上）× 期中 / 期末
× 基础版 / 提高版的 16 套线下卷：

* ``worksheet.pdf``   —— 只有题目，学生不带答题框做题；
* ``answer_card.pdf`` —— 独立答题卡，每一题一个带题号的作答框，扫描后按框切图；
* ``answer_key.pdf``  —— 教师答案与解析。

题号、题目顺序与题库题号固定写在目录 JSON（``resources/offline_papers``）里，
所以「发给销售的空卷」和「老师后来扫描批改的那份作业」始终是同一套题、同一张
答题卡。答题卡框沿用模块七的答题框颜色与 ``extract_layout`` 定位方式，扫描后
仍然能一一对应到题号。
"""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import json
import os
import random
import re
import sqlite3
from pathlib import Path

BANK_ROOT = Path(__file__).resolve().parents[1]
RESOURCE_DIR = Path(__file__).resolve().parent / "resources" / "offline_papers"
CATALOG_VERSION = "2026-11-21"
CATALOG_FILE = RESOURCE_DIR / f"{CATALOG_VERSION}.json"
OUTLINE_JSON = Path(__file__).resolve().parent / "resources" / "knowledge_outline.json"

DIFFICULTY_NAMES = {
    "level_1": "容易",
    "level_2": "较易",
    "level_3": "中等",
    "level_4": "较难",
    "level_5": "困难",
}
LEVELS = tuple(DIFFICULTY_NAMES)
TYPE_NAMES = {"single_choice": "选择题", "fill_in_blank": "填空题", "detailed_answer": "解答题"}
TYPE_ORDER = ("single_choice", "fill_in_blank", "detailed_answer")

# 每册的章节（九上第 21 章只有 1 个知识点、且与八上重复，不纳入九上卷）
CHAPTERS = {
    ("六年级", "上册"): ["第1章 有理数", "第2章 简单的代数式", "第3章 一元一次方程", "第4章 线段与角"],
    ("七年级", "上册"): ["第10章 整式的加减", "第11章 整式的乘除", "第12章 因式分解", "第13章 分式", "第14章 图形的运动"],
    ("八年级", "上册"): ["第19章 实数", "第20章 二次根式", "第21章 一元二次方程", "第22章 直角三角形"],
    ("九年级", "上册"): ["第27章 二次函数", "第28章 相似三角形", "第29章 三角初步", "第30章 投影与视图"],
}
MIDTERM_CHAPTERS = {
    ("六年级", "上册"): ["第1章 有理数", "第2章 简单的代数式"],
    ("七年级", "上册"): ["第10章 整式的加减", "第11章 整式的乘除", "第12章 因式分解"],
    ("八年级", "上册"): ["第19章 实数", "第20章 二次根式"],
    ("九年级", "上册"): ["第27章 二次函数", "第28章 相似三角形"],
}

# 每章不该出现的超纲词。题库里少数题目因主知识点过宽（如「数学常识」）挂到了
# 低年级章节，内容却是二次根式/二次函数；直接按章节范围选题会把它们印进六上卷。
CHAPTER_BANNED = {
    "第1章 有理数": ["sqrt", "根式", "平方根", "立方根", "一元一次方程", "一元二次方程", "函数", "三角形", "四边形", "圆", "相似", "三角比", "概率", "统计", "不等式", "分式", "因式分解", "二元一次"],
    "第2章 简单的代数式": ["sqrt", "根式", "平方根", "立方根", "一元一次方程", "一元二次方程", "函数", "三角形", "四边形", "圆", "相似", "三角比", "概率", "统计", "不等式", "分式", "因式分解", "二元一次"],
    "第3章 一元一次方程": ["sqrt", "根式", "平方根", "立方根", "一元二次方程", "函数", "三角形", "四边形", "圆", "相似", "三角比", "概率", "统计", "不等式", "分式", "因式分解", "二元一次"],
    "第4章 线段与角": ["sqrt", "根式", "平方根", "立方根", "一元一次方程", "一元二次方程", "函数", "四边形", "圆", "相似", "三角比", "概率", "统计", "不等式", "分式", "因式分解", "二元一次"],
    "第10章 整式的加减": ["sqrt", "根式", "平方根", "立方根", "一元二次方程", "函数", "三角形", "四边形", "圆", "相似", "三角比", "概率", "统计", "不等式", "分式", "因式分解"],
    "第11章 整式的乘除": ["sqrt", "根式", "平方根", "立方根", "一元二次方程", "函数", "三角形", "四边形", "圆", "相似", "三角比", "概率", "统计", "不等式", "分式", "因式分解"],
    "第12章 因式分解": ["sqrt", "根式", "平方根", "立方根", "一元二次方程", "函数", "三角形", "四边形", "圆", "相似", "三角比", "概率", "统计", "不等式", "分式"],
    "第13章 分式": ["sqrt", "根式", "平方根", "立方根", "一元二次方程", "函数", "三角形", "四边形", "圆", "相似", "三角比", "概率", "统计", "不等式"],
    "第14章 图形的运动": ["sqrt", "根式", "平方根", "立方根", "一元一次方程", "一元二次方程", "函数", "圆", "相似", "三角比", "概率", "统计", "不等式", "分式", "因式分解"],
    "第19章 实数": ["二次根式", "一元二次方程", "二次函数", "反比例函数", "一次函数", "三角形", "四边形", "圆", "相似", "三角比", "概率", "统计", "不等式", "分式"],
    "第20章 二次根式": ["一元二次方程", "二次函数", "反比例函数", "一次函数", "三角形", "四边形", "圆", "相似", "三角比", "概率", "统计", "不等式", "分式"],
    "第21章 一元二次方程": ["二次根式", "二次函数", "反比例函数", "一次函数", "三角形", "四边形", "圆", "相似", "三角比", "概率", "统计", "不等式", "分式"],
    "第22章 直角三角形": ["二次根式", "一元二次方程", "二次函数", "反比例函数", "一次函数", "圆", "相似", "三角比", "概率", "统计", "不等式", "分式"],
    "第27章 二次函数": ["二次根式", "相似", "三角比", "解直角三角形", "圆", "概率", "统计", "不等式", "分式", "四边形"],
    "第28章 相似三角形": ["二次函数", "三角比", "解直角三角形", "圆", "概率", "统计", "不等式", "分式"],
    "第29章 三角初步": ["二次函数", "圆", "概率", "统计", "不等式", "分式", "四边形"],
    "第30章 投影与视图": ["二次函数", "相似", "三角比", "圆", "概率", "统计", "不等式", "分式", "方程"],
}

# 每道题的类型题量与每章配额。25 题：选择 10 + 填空 6 + 解答 9。
BLUEPRINT = {"single_choice": 10, "fill_in_blank": 6, "detailed_answer": 9}
CHAPTER_SLOTS = {
    2: [(5, 3, 5), (5, 3, 4)],
    3: [(4, 2, 3), (3, 2, 3), (3, 2, 3)],
    4: [(3, 2, 3), (3, 2, 2), (2, 1, 2), (2, 1, 2)],
    5: [(2, 2, 2), (2, 1, 2), (2, 1, 2), (2, 1, 2), (2, 1, 1)],
}
# 各题型的难度配额（基础版以 level_1/2 为主，提高版以 level_3/4 为主）
DIFFICULTY_PLAN = {
    "basic": {
        "single_choice": {"level_1": 5, "level_2": 4, "level_3": 1},
        "fill_in_blank": {"level_1": 3, "level_2": 2, "level_3": 1},
        "detailed_answer": {"level_1": 2, "level_2": 4, "level_3": 3},
    },
    "advanced": {
        "single_choice": {"level_2": 2, "level_3": 5, "level_4": 3},
        "fill_in_blank": {"level_2": 1, "level_3": 3, "level_4": 2},
        "detailed_answer": {"level_2": 1, "level_3": 3, "level_4": 4, "level_5": 1},
    },
}
MINUTES = 90
GRADE_NUM = {"六年级": 6, "七年级": 7, "八年级": 8, "九年级": 9}


def _spec_defs() -> list[dict]:
    specs: list[dict] = []
    for (grade, term), chapters in CHAPTERS.items():
        for exam, exam_key in (("期中", "mid"), ("期末", "final")):
            scope = MIDTERM_CHAPTERS[(grade, term)] if exam == "期中" else chapters
            for tier, tier_key in (("基础版", "basic"), ("提高版", "advanced")):
                key = f"g{GRADE_NUM[grade]}{term[0]}-{exam_key}-{tier_key}"
                specs.append(
                    {
                        "key": key,
                        "grade": grade,
                        "grade_num": GRADE_NUM[grade],
                        "term": term,
                        "exam": exam,
                        "exam_key": exam_key,
                        "tier": tier,
                        "tier_key": tier_key,
                        "title": f"{grade}{term} · {exam}诊断卷（{tier}）",
                        "short_title": f"{grade}{term}{exam}·{tier}",
                        "chapters": list(scope),
                        "minutes": MINUTES,
                        "blueprint": dict(BLUEPRINT),
                    }
                )
    return specs


PAPER_SPECS = _spec_defs()
SPEC_BY_KEY = {item["key"]: item for item in PAPER_SPECS}


def catalog_path(version: str = CATALOG_VERSION) -> Path:
    return RESOURCE_DIR / f"{version}.json"


def load_catalog(path: Path | None = None) -> dict:
    target = Path(path) if path else catalog_path()
    if not target.is_file():
        return {"version": "", "specs": []}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"version": "", "specs": []}
    return data if isinstance(data, dict) else {"version": "", "specs": []}


def catalog_specs() -> list[dict]:
    catalog = load_catalog()
    by_key = {item.get("key"): item for item in catalog.get("specs", []) if isinstance(item, dict)}
    # 目录里缺某套时也返回基础元数据，页面不会整块空掉。
    return [by_key.get(spec["key"], spec) for spec in PAPER_SPECS]


def public_specs() -> list[dict]:
    items = []
    for spec in catalog_specs():
        questions = spec.get("questions") or []
        stats = spec.get("stats") or _stats_for_questions(questions)
        items.append(
            {
                "key": spec["key"],
                "grade": spec["grade"],
                "grade_num": spec["grade_num"],
                "term": spec["term"],
                "exam": spec["exam"],
                "tier": spec["tier"],
                "tier_key": spec["tier_key"],
                "title": spec["title"],
                "short_title": spec["short_title"],
                "chapters": spec["chapters"],
                "minutes": spec.get("minutes") or MINUTES,
                "question_count": len(questions),
                "stats": stats,
                "warnings": spec.get("warnings") or [],
            }
        )
    return items


def _stats_for_questions(questions: list[dict]) -> dict:
    by_type = collections.Counter()
    by_level = collections.Counter()
    by_chapter = collections.Counter()
    for item in questions:
        by_type[item.get("type") or ""] += 1
        by_level[item.get("difficulty") or ""] += 1
        by_chapter[item.get("chapter") or ""] += 1
    return {
        "total": len(questions),
        "by_type": {TYPE_NAMES.get(key, key): value for key, value in by_type.items()},
        "by_level": {DIFFICULTY_NAMES.get(key, key): value for key, value in by_level.items()},
        "by_chapter": dict(by_chapter),
    }


# ---------------------------------------------------------------------------
# 选题目录生成（离线、只读数据库）
# ---------------------------------------------------------------------------


def _leaf_index() -> dict[str, dict]:
    try:
        payload = json.loads(OUTLINE_JSON.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(item.get("id")): item for item in payload.get("leaf_points", []) if isinstance(item, dict)}


def _has_markdown_image(text: str) -> int:
    return len(re.findall(r"!\[[^\]]*\]\([^)]*\)", text or ""))


def _choice_count(content: str) -> int:
    match = re.search(r"\\begin\{choices\}(.*?)\\end\{choices\}", content or "", re.S)
    if not match:
        return 0
    return len(re.findall(r"\\item\b", match.group(1)))


def _looks_inline_choice(content: str) -> bool:
    text = content or ""
    return bool(re.search(r"(?:^|\s)[A-D][．.、]", text)) and len(re.findall(r"(?:^|\s)[A-D][．.、]", text)) >= 4


def _forbidden_hit(text: str, banned: list[str]) -> str:
    lower = str(text or "").lower()
    for token in banned:
        if token.lower() in lower:
            return token
    return ""


def _path_text(point: dict) -> str:
    return str(point.get("path_text") or point.get("title") or "")


def _option_texts(content: str) -> list[str]:
    """取出选择题的选项正文（兼容 ``choices`` 环境与行内 A．/B．写法）。"""

    text = str(content or "")
    match = re.search(r"\\begin\{choices\}(.*?)\\end\{choices\}", text, re.S)
    if match:
        parts = [part.strip() for part in re.split(r"\\item\b", match.group(1))]
        return [part for part in parts if part]
    labels = list(re.finditer(r"(?:^|\s)([A-D])[．.、]\s*", text))
    if len(labels) < 4:
        return []
    parts = []
    for index, label in enumerate(labels):
        start = label.end()
        end = labels[index + 1].start() if index + 1 < len(labels) else len(text)
        parts.append(text[start:end].strip())
    return parts


_MATH_SPAN_RE = re.compile(r"\$[^$]*\$", re.S)
_ALLOWED_OUTSIDE_MATH = {
    "textit", "textbf", "emph", "text", "quad", "qquad", "hfill", "ldots", "dots",
    "fillin", "begin", "end", "item", "par", "newline",
}


def _bare_latex_command(text: str) -> str:
    """找出数学定界符之外裸写的 LaTeX 命令（答案里 `\div` 没包在 $…$ 里会编译失败）。"""

    stripped = _MATH_SPAN_RE.sub("", str(text or ""))
    for match in re.finditer(r"\\([a-zA-Z]+)", stripped):
        if match.group(1) not in _ALLOWED_OUTSIDE_MATH:
            return match.group(1)
    return ""


def _suspicious_questions(content: str) -> str:
    """识别 OCR/导入时把公式吃掉的残缺题（选项只剩「是分数」、题干「与无理数最接近」）。"""

    text = str(content or "")
    options = _option_texts(text)
    for option in options:
        plain = re.sub(r"[\s\u3000\u00a0$]", "", option)
        plain = re.sub(r"^[A-D][．.、]", "", plain)
        plain = re.sub(r"[（(]\s*[）)]", "", plain)
        if len(plain) <= 1:
            return "选项为空"
        if re.match(r"^(是|为|属于|叫做|称为|都是|都不是)", plain):
            return "选项缺算式"
    if re.search(r"(?<![$\d])与无理数", text) or re.search(r"(?<![$\d])与有理数", text):
        return "题干缺算式"
    if re.search(r"(?<![$\d])的绝对值是\s*[（(]", text):
        return "题干缺算式"
    return ""


def _question_pool(conn: sqlite3.Connection, spec: dict, leafs: dict[str, dict], static_dir: Path) -> tuple[list[dict], list[dict]]:
    revision = conn.execute("SELECT MAX(revision) FROM xkw_node_locations").fetchone()[0]
    chapters = list(spec["chapters"])
    marks = ",".join("?" for _ in chapters)
    rows = conn.execute(
        f"""
        SELECT q.id, q.question_type, q.difficulty, q.content, q.answer_markdown,
               q.image_paths, q.source, l.chapter, kp.point_id
        FROM xkw_node_locations l
        JOIN question_knowledge_points kp ON kp.point_id=l.node_id AND kp.is_primary=1
        JOIN questions q ON q.id=kp.question_id
        WHERE l.revision=? AND l.status='confirmed'
          AND l.grade=? AND l.term=? AND l.chapter IN ({marks})
          AND q.question_type IN ('single_choice','fill_in_blank','detailed_answer')
        """,
        [revision, spec["grade"], spec["term"], *chapters],
    ).fetchall()
    pool: list[dict] = []
    rejected: list[dict] = []
    seen_content: set[str] = set()
    for row in rows:
        qid = int(row["id"])
        qtype = str(row["question_type"] or "")
        level = str(row["difficulty"] or "level_3")
        chapter = str(row["chapter"] or "")
        content = str(row["content"] or "")
        answer = str(row["answer_markdown"] or "")
        point = leafs.get(str(row["point_id"])) or {}
        point_text = _path_text(point)
        banned = CHAPTER_BANNED.get(chapter, [])
        reason = ""
        if not answer.strip():
            reason = "无答案"
        elif answer.count("$") % 2 or content.count("$") % 2:
            reason = "公式定界符不闭合"
        elif _bare_latex_command(answer) or _bare_latex_command(content):
            reason = f"公式未包在 $…$ 内：{_bare_latex_command(answer) or _bare_latex_command(content)}"
        elif len(content.strip()) < 8:
            reason = "题干过短"
        elif len(content) > 1200:
            reason = "题干过长"
        elif level not in LEVELS:
            reason = "难度未知"
        elif qtype == "single_choice" and _choice_count(content) not in (0, 4) and not _looks_inline_choice(content):
            reason = "选项数量异常"
        elif qtype == "single_choice" and _choice_count(content) == 0 and not _looks_inline_choice(content):
            reason = "选择题没有选项"
        elif "[公式待核对" in content or "无法安全提取" in content:
            reason = "公式待核对"
        elif _has_markdown_image(content) > 1:
            reason = "题干内多图"
        elif "如图" in content and _has_markdown_image(content) == 0 and not json.loads(row["image_paths"] or "[]"):
            reason = "题图缺失"
        else:
            # 只检查题干：知识点路径里的父级分类常含「方程与不等式」这类词，
            # 拿它去匹配「不等式」会把整章一元一次方程题全部误杀。
            hit = _forbidden_hit(content, banned)
            if hit:
                reason = f"超纲：{hit}"
            else:
                suspicious = _suspicious_questions(content)
                if suspicious:
                    reason = f"题目残缺：{suspicious}"
        if not reason:
            try:
                images = json.loads(row["image_paths"] or "[]")
            except (TypeError, ValueError):
                images = []
            images = [str(item) for item in images if item]
            if len(images) > 1:
                reason = "多张配图"
            else:
                for image in images:
                    rel = image[len("/static/"):] if image.startswith("/static/") else image
                    if not (static_dir / rel).is_file():
                        reason = "配图文件缺失"
                        break
        fingerprint = re.sub(r"\s+", "", re.sub(r"!\[[^\]]*\]\([^)]*\)", "", content))[:120]
        if not reason and fingerprint in seen_content:
            reason = "题干重复"
        if reason:
            rejected.append({"id": qid, "chapter": chapter, "reason": reason})
            continue
        seen_content.add(fingerprint)
        pool.append(
            {
                "id": qid,
                "type": qtype,
                "difficulty": level,
                "chapter": chapter,
                "point_id": str(row["point_id"] or ""),
                "point_title": str(point.get("title") or ""),
                "point_path": point_text,
                "content": content,
                "answer": answer,
                "images": json.loads(row["image_paths"] or "[]"),
                "source": str(row["source"] or ""),
            }
        )
    return pool, rejected


def _chapter_slots(spec: dict) -> dict[str, dict[str, int]]:
    chapters = spec["chapters"]
    slots = CHAPTER_SLOTS.get(len(chapters))
    if not slots:
        raise ValueError(f"没有为 {len(chapters)} 章配置题量")
    result: dict[str, dict[str, int]] = {}
    for chapter, (choice, fill, detail) in zip(chapters, slots):
        result[chapter] = {"single_choice": choice, "fill_in_blank": fill, "detailed_answer": detail}
    return result


def _nearest_levels(target: str, available: set[str]) -> list[str]:
    order = list(LEVELS)
    index = order.index(target) if target in order else 2
    ordered = sorted(available, key=lambda level: (abs(order.index(level) - index), order.index(level)))
    return ordered


def _select_for_spec(spec: dict, pool: list[dict], seed: int) -> tuple[list[dict], list[str]]:
    rng = random.Random(seed + int(hashlib.sha256(spec["key"].encode()).hexdigest()[:8], 16))
    slots = _chapter_slots(spec)
    base_slots = _chapter_slots(spec)
    base_total = {name: sum(quotas.values()) for name, quotas in base_slots.items()}
    chapter_cap = {name: total + 2 for name, total in base_total.items()}
    plan = DIFFICULTY_PLAN[spec["tier_key"]]
    used_ids: set[int] = set()
    used_points: collections.Counter = collections.Counter()
    selected_ct: collections.Counter = collections.Counter()
    selected_total: collections.Counter = collections.Counter()
    allowance = 2
    chosen: list[dict] = []
    warnings: list[str] = []
    by_type_level: dict[tuple[str, str], list[dict]] = collections.defaultdict(list)
    available_levels: dict[str, list[str]] = collections.defaultdict(list)
    for item in pool:
        by_type_level[(item["type"], item["difficulty"])].append(item)
        if item["difficulty"] not in available_levels[item["type"]]:
            available_levels[item["type"]].append(item["difficulty"])

    def candidates_for(qtype: str, level: str, chapters: set[str] | None = None) -> list[dict]:
        return [
            item
            for item in by_type_level.get((qtype, level), [])
            if item["id"] not in used_ids and (chapters is None or item["chapter"] in chapters)
        ]

    def nearest(qtype: str, target: str) -> list[str]:
        return [level for level in _nearest_levels(target, set(available_levels.get(qtype, []))) if level != target]

    for qtype in TYPE_ORDER:
        for level, need in plan[qtype].items():
            for _ in range(int(need)):
                open_chapters = {name for name, quotas in slots.items() if quotas.get(qtype, 0) > 0}
                candidates = candidates_for(qtype, level, open_chapters)
                used_level = level
                if not candidates:
                    # 本章目标难度用完了：优先从其它章节取同难度题（允许每章
                    # 超出配额几道），而不是把「提高版」整体降成中等题。
                    extra = [
                        item
                        for item in candidates_for(qtype, level)
                        if selected_total[item["chapter"]] < chapter_cap.get(item["chapter"], 0)
                    ]
                    if extra:
                        candidates = extra
                        warnings.append(f"某章{TYPE_NAMES[qtype]}的{DIFFICULTY_NAMES[level]}题不足，从同难度其它章节补题")
                if not candidates:
                    # 本章目标难度不够时，先在本章内降/升一档，保证每章都有题。
                    for alt in nearest(qtype, level):
                        candidates = candidates_for(qtype, alt, open_chapters)
                        if candidates:
                            used_level = alt
                            warnings.append(
                                f"{TYPE_NAMES[qtype]}的{DIFFICULTY_NAMES[level]}题不足，{DIFFICULTY_NAMES[alt]}题顶上"
                            )
                            break
                if not candidates:
                    # 本章完全没有这个题型时，才从其它章节补，保持题量完整。
                    candidates = candidates_for(qtype, level)
                    if candidates:
                        used_level = level
                        warnings.append(f"某章没有足够的{TYPE_NAMES[qtype]}，从其它章节补题")
                if not candidates:
                    for alt in nearest(qtype, level):
                        candidates = candidates_for(qtype, alt)
                        if candidates:
                            used_level = alt
                            warnings.append(f"全卷{TYPE_NAMES[qtype]}题不足，{DIFFICULTY_NAMES[alt]}题顶上")
                            break
                if not candidates:
                    warnings.append(f"{TYPE_NAMES[qtype]}只选到 {len(chosen)} 题，题库可用题不足")
                    break

                # 优先：本章还剩配额 → 该知识点还没用过 → 题干短、配图少。
                def score(item: dict) -> tuple:
                    chapter_left = slots.get(item["chapter"], {}).get(qtype, 0)
                    point_used = used_points.get(item["point_id"], 0)
                    return (
                        0 if chapter_left > 0 else 1,
                        point_used,
                        1 if item.get("images") else 0,
                        len(item["content"]),
                        rng.random(),
                    )

                pick = sorted(candidates, key=score)[0]
                chosen.append(pick)
                used_ids.add(pick["id"])
                used_points[pick["point_id"]] += 1
                selected_ct[(pick["chapter"], qtype)] += 1
                selected_total[pick["chapter"]] += 1
                if pick["chapter"] in slots:
                    slots[pick["chapter"]][qtype] -= 1
    # 按题型 → 章节 → 难度排序，卷面更像正式试卷。
    chapter_index = {name: index for index, name in enumerate(spec["chapters"])}
    chosen.sort(key=lambda item: (
        TYPE_ORDER.index(item["type"]) if item["type"] in TYPE_ORDER else 9,
        chapter_index.get(item["chapter"], 99),
        LEVELS.index(item["difficulty"]) if item["difficulty"] in LEVELS else 9,
        item["id"],
    ))
    if len(chosen) != 25:
        warnings.append(f"共选到 {len(chosen)} 题（目标 25 题）")
    return chosen, warnings


def build_catalog(db_path: Path, out_path: Path | None = None, seed: int = 20261121) -> dict:
    db_path = Path(db_path)
    if not db_path.is_file():
        raise FileNotFoundError(f"数据库不存在：{db_path}")
    static_dir = db_path.parent / "static"
    leafs = _leaf_index()
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    specs: list[dict] = []
    try:
        revision = conn.execute("SELECT MAX(revision) FROM xkw_node_locations").fetchone()[0]
        for spec in PAPER_SPECS:
            pool, rejected = _question_pool(conn, spec, leafs, static_dir)
            selected, warnings = _select_for_spec(spec, pool, seed)
            questions = [
                {
                    "id": item["id"],
                    "type": item["type"],
                    "difficulty": item["difficulty"],
                    "chapter": item["chapter"],
                    "point_id": item["point_id"],
                    "point_title": item["point_title"],
                }
                for item in selected
            ]
            specs.append(
                {
                    **spec,
                    "questions": questions,
                    "stats": _stats_for_questions(questions),
                    "warnings": warnings,
                    "pool_size": len(pool),
                    "rejected": len(rejected),
                }
            )
            print(
                f"{spec['key']}: 选中 {len(questions)} 题 / 池 {len(pool)} 题 / 剔除 {len(rejected)}"
                + (f" / 警告：{'；'.join(warnings)}" if warnings else ""),
                flush=True,
            )
    finally:
        conn.close()
    payload = {
        "version": CATALOG_VERSION,
        "generated_at": dt.datetime.now().astimezone().isoformat(),
        "source_db": str(db_path),
        "outline_revision": revision,
        "question_count": conn_total(db_path),
        "specs": specs,
    }
    target = Path(out_path) if out_path else catalog_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"已写入 {target}", flush=True)
    return payload


def conn_total(db_path: Path) -> int:
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            return int(conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0])
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成线下诊断卷固定选题目录")
    parser.add_argument("--db", default=str(Path(__file__).resolve().parents[1] / "math_question_bank.db"), help="只读数据库路径")
    parser.add_argument("--out", default="", help="输出 JSON（默认 resources/offline_papers/<version>.json）")
    parser.add_argument("--seed", type=int, default=20261121)
    args = parser.parse_args(argv)
    build_catalog(Path(args.db), Path(args.out) if args.out else None, seed=args.seed)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


# ---------------------------------------------------------------------------
# PDF 渲染
# ---------------------------------------------------------------------------

_RENDER_LOCK = __import__("threading").Lock()
TEMPLATE_ROOT = BANK_ROOT / "static" / "uploads" / "offline_papers"


def _spec_from_catalog(key: str) -> dict:
    for spec in catalog_specs():
        if spec.get("key") == key:
            return spec
    raise ValueError(f"没有这套线下卷：{key}")


def _latex_escape(text: str) -> str:
    from mathbank.written_homework import _latex_escape as helper

    return helper(text)


def _preamble(title: str, footer: str) -> str:
    from mathbank import latex_symbols

    return rf"""\documentclass[11pt,a4paper]{{ctexart}}
\usepackage[margin=1.8cm,top=1.6cm,bottom=1.6cm]{{geometry}}
\usepackage{{amsmath,amssymb,graphicx}}
\usepackage{{xcolor}}
\usepackage{{needspace}}
\usepackage{{fancyhdr}}
\usepackage{{multirow}}
\usepackage{{tikz}}
\xeCJKsetup{{CJKmath=true}}
\xeCJKDeclareCharClass{{CJK}}{{`①->`⑳}}
\xeCJKDeclareCharClass{{CJK}}{{"00B0, "00B1, "00D7, "00F7, "2032->"2033, "203B,}}
\xeCJKDeclareCharClass{{CJK}}{{"2190->"21FF, "2200->"22FF, "2300->"23FF,}}
\xeCJKDeclareCharClass{{CJK}}{{"25A0->"25FF, "2600->"26FF, "2A00->"2AFF}}
\providecommand{{\lt}}{{\mathrel{{<}}}}
\providecommand{{\gt}}{{\mathrel{{>}}}}
\providecommand{{\fillincm}}{{\underline{{\hspace{{2cm}}}}cm}}
\providecommand{{\fillinm}}{{\underline{{\hspace{{2cm}}}}m}}
\providecommand{{\fillindm}}{{\underline{{\hspace{{2cm}}}}dm}}
\providecommand{{\fillinkm}}{{\underline{{\hspace{{2cm}}}}km}}
\providecommand{{\fillins}}{{\underline{{\hspace{{2cm}}}}s}}
\providecommand{{\fillint}}{{\underline{{\hspace{{2cm}}}}t}}
\providecommand{{\ang}}{{\angle}}
\providecommand{{\wideparen}}[1]{{\overset{{\frown}}{{#1}}}}
\providecommand{{\plusmn}}{{\pm}}
{latex_symbols.preamble()}
\IfFontExistsTF{{Microsoft YaHei}}{{\setCJKmainfont{{Microsoft YaHei}}}}{{%
  \IfFontExistsTF{{Noto Sans CJK SC}}{{\setCJKmainfont{{Noto Sans CJK SC}}}}{{%
    \IfFontExistsTF{{Noto Serif CJK SC}}{{\setCJKmainfont{{Noto Serif CJK SC}}}}{{}}}}}}%
\definecolor{{ansline}}{{HTML}}{{B9C6DC}}
\definecolor{{ink}}{{HTML}}{{111827}}
\definecolor{{muted}}{{HTML}}{{6B7280}}
\definecolor{{accent}}{{HTML}}{{6D28D9}}
\pagestyle{{fancy}}\fancyhf{{}}
\renewcommand{{\headrulewidth}}{{0pt}}
\fancyfoot[C]{{\small\color{{muted}}{_latex_escape(footer)} · 第 \thepage\ 页}}
\setlength{{\parindent}}{{0pt}}
\newcommand{{\qnum}}[1]{{\bfseries\color{{accent}}#1.}}
"""


_SOURCE_PREFIX_RE = re.compile(
    r"^\s*(?:[（(][^（）()]{0,90}(?:学年|学期|阶段|期中|期末|一模|二模|中考|模拟|检测|考试|练习)[^（）()]{0,60}[）)]"
    r"|【[^】]{0,90}】)\s*"
)


def clean_paper_content(text: str) -> str:
    """去掉题干开头的「（24-25 九年级下·上海·阶段练习）」这类来源前缀。"""

    return _SOURCE_PREFIX_RE.sub("", str(text or ""), count=1).strip()


def _question_block(question: dict, number: int) -> str:
    from mathbank.written_homework import _choices_latex, _split_choices, _stem_latex

    stem, choices_body = _split_choices(clean_paper_content(question.get("content") or ""))
    figure = ""
    images = [item for item in (question.get("images") or []) if isinstance(item, str) and item]
    if images:
        name = os.path.basename(images[0])
        figure = (
            "\n\\par\\vspace{3pt}\\noindent\\includegraphics[height=4.8cm,width=0.45\\textwidth,"
            f"keepaspectratio]{{{name}}}\\par"
        )
    choices = "\n" + _choices_latex(choices_body) + "\n" if choices_body else ""
    return "\n".join(
        [
            r"\noindent\begin{minipage}{\linewidth}",
            r"\setlength{\parindent}{0pt}",
            rf"\noindent\qnum{{{number}}}\hangindent=2.4em\hangafter=1 {_stem_latex(stem)}{figure}{choices}",
            r"\end{minipage}\par\vspace{11pt}",
        ]
    )


def worksheet_latex(title: str, subtitle: str, questions: list[dict], minutes: int = MINUTES) -> str:
    blocks = "\n".join(_question_block(question, index) for index, question in enumerate(questions, start=1))
    template = r"""__PREAMBLE__
\begin{document}
{\fontsize{22}{26}\selectfont\bfseries\color{ink}__TITLE__}\par\vspace{3pt}
{\small\color{muted}__SUBTITLE__}\par\vspace{6pt}
{\color{accent}\hrule height 1pt}
\vspace{10pt}
\noindent{\small\color{muted}答案请写在答题卡对应题号的框内；除作图外，试卷上不需要写解答过程。}\par\vspace{10pt}
__BODY__
\end{document}
"""
    return (
        template.replace("__PREAMBLE__", _preamble(title, title))
        .replace("__TITLE__", _latex_escape(title))
        .replace("__SUBTITLE__", _latex_escape(subtitle))
        .replace("__COUNT__", str(len(questions)))
        .replace("__MINUTES__", str(int(minutes)))
        .replace("__BODY__", blocks)
    )



def _answer_card_box(number: int, height: float, hint: str) -> str:
    template = r"""\noindent{\color{ansline}\framebox[\textwidth]{%
  \parbox[t][__HEIGHT__cm][t]{\dimexpr\textwidth-2\fboxsep-2\fboxrule\relax}{%
    \vspace{2pt}{\bfseries\color{accent}第 __NUMBER__ 题}\hfill{\small\color{muted}__HINT__}\par
  }}}\par\vspace{5pt}
"""
    return (
        template.replace("__HEIGHT__", f"{height:.1f}")
        .replace("__NUMBER__", str(number))
        .replace("__HINT__", hint)
    )


def answer_card_latex(title: str, questions: list[dict]) -> str:
    from mathbank.written_homework import _effective_box_height

    boxes: list[str] = []
    for index, question in enumerate(questions, start=1):
        qtype = str(question.get("type") or "")
        if qtype in ("single_choice", "multi_choice"):
            height = 1.4
            hint = "A\\quad B\\quad C\\quad D"
        elif qtype == "fill_in_blank":
            height = 2.5
            hint = "答案："
        else:
            height = max(5.2, min(9.2, _effective_box_height(question) + 0.4))
            hint = "解答区：请写清关键步骤"
        boxes.append(_answer_card_box(index, height, hint))
    body = "\n".join(boxes)
    template = r"""__PREAMBLE__
\begin{document}
{\fontsize{21}{25}\selectfont\bfseries\color{ink}数学答题卡}\par\vspace{2pt}
{\small\color{muted}__TITLE__}\par\vspace{5pt}
{\color{accent}\hrule height 1pt}
\vspace{8pt}
\noindent{\small 姓名：\underline{\hspace{3.2cm}}\hspace{0.8cm}班级：\underline{\hspace{2.6cm}}\hspace{0.8cm}日期：\underline{\hspace{2.8cm}}}\par\vspace{4pt}
\noindent{\small\color{muted}作答要求：把答案写进对应题号的框内；选择题写字母（A/B/C/D），填空题写最终答案，解答题写清关键步骤。}\par\vspace{8pt}
__BODY__
\end{document}
"""
    return (
        template.replace("__PREAMBLE__", _preamble(title, "答题卡"))
        .replace("__TITLE__", _latex_escape(title))
        .replace("__BODY__", body)
    )


def answer_key_latex(title: str, questions: list[dict]) -> str:
    from mathbank.written_homework import _answer_sections, _split_choices, _stem_latex

    blocks: list[str] = []
    for index, question in enumerate(questions, start=1):
        stem, _choices = _split_choices(clean_paper_content(question.get("content") or ""))
        sections = _answer_sections(question.get("answer") or "")
        parts = [rf"\noindent\qnum{{{index}}}\hangindent=2.4em\hangafter=1 {_stem_latex(stem)}\par"]
        for label, key in (("答案", "answer"), ("分析", "analysis"), ("详解", "detail")):
            value = str(sections.get(key) or "").strip()
            if value:
                parts.append(rf"\par\vspace{{2pt}}{{\bfseries\color{{accent}}{label}：}}{_stem_latex(value)}\par")
        blocks.append(r"\noindent\begin{minipage}{\linewidth}" + "".join(parts) + r"\end{minipage}\par\vspace{10pt}")
    template = r"""__PREAMBLE__
\begin{document}
{\fontsize{20}{24}\selectfont\bfseries\color{ink}参考答案与解析}\par\vspace{2pt}
{\small\color{muted}__TITLE__}\par\vspace{6pt}
{\color{accent}\hrule height 1pt}
\vspace{10pt}
__BODY__
\end{document}
"""
    return (
        template.replace("__PREAMBLE__", _preamble(title, "参考答案"))
        .replace("__TITLE__", _latex_escape(title))
        .replace("__BODY__", "".join(blocks))
    )

def _pdf_page_count(path: Path) -> int:
    try:
        import pymupdf

        doc = pymupdf.open(str(path))
        try:
            return doc.page_count
        finally:
            doc.close()
    except Exception:  # noqa: BLE001
        return 0


def render_spec_pdfs(spec: dict, *, force: bool = False) -> dict:
    """把一套卷子排版到缓存目录（worksheet / answer_card / answer_key / layout）。"""

    from mathbank import written_homework as wh

    key = str(spec["key"])
    if not spec.get("questions"):
        raise ValueError(f"这套线下卷还没有题单（{key}），请先运行 `python3 -m mathbank.offline_papers` 生成目录")
    folder = TEMPLATE_ROOT / key
    folder.mkdir(parents=True, exist_ok=True)
    paths = {
        "worksheet": folder / "worksheet.pdf",
        "answer_card": folder / "answer_card.pdf",
        "answer_key": folder / "answer_key.pdf",
        "layout": folder / "answer_card_layout.json",
        "meta": folder / "meta.json",
    }
    with _RENDER_LOCK:
        if not force and all(paths[name].is_file() for name in ("worksheet", "answer_card", "answer_key", "layout")):
            meta = json.loads(paths["meta"].read_text(encoding="utf-8")) if paths["meta"].is_file() else {}
            return {**paths, "meta": meta}
        questions = wh.questions_by_ids([int(item["id"]) for item in spec.get("questions") or []])
        if len(questions) != len(spec.get("questions") or []):
            raise ValueError(f"这套卷子有题目在题库里不可用了（{len(questions)}/{len(spec.get('questions') or [])}）")
        subtitle = f"共 {len(questions)} 题 · 建议 {int(spec.get('minutes') or MINUTES)} 分钟"
        images = wh._question_image_paths(questions)
        ok, message = wh._compile_pdf(worksheet_latex(spec["title"], subtitle, questions), paths["worksheet"], images)
        if not ok:
            raise ValueError(f"试卷排版失败：{message}")
        ok, message = wh._compile_pdf(answer_card_latex(spec["title"], questions), paths["answer_card"], [])
        if not ok:
            raise ValueError(f"答题卡排版失败：{message}")
        ok, message = wh._compile_pdf(answer_key_latex(spec["title"], questions), paths["answer_key"], images)
        if not ok:
            raise ValueError(f"答案排版失败：{message}")
        layout = wh.extract_layout(paths["answer_card"])
        if len(layout) != len(questions):
            raise ValueError(f"答题卡识别到 {len(layout)} 个框，题目 {len(questions)} 道，数量不一致")
        paths["layout"].write_text(json.dumps(layout, ensure_ascii=False), encoding="utf-8")
        meta = {
            "key": key,
            "title": spec["title"],
            "question_count": len(questions),
            "worksheet_pages": _pdf_page_count(paths["worksheet"]),
            "answer_card_pages": _pdf_page_count(paths["answer_card"]),
            "answer_key_pages": _pdf_page_count(paths["answer_key"]),
            "built_at": dt.datetime.now().astimezone().isoformat(),
        }
        paths["meta"].write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        return {**paths, "meta": meta}


def build_all_templates(force: bool = False) -> list[dict]:
    results = []
    for spec in catalog_specs():
        try:
            result = render_spec_pdfs(spec, force=force)
            results.append({"key": spec["key"], "ok": True, **result["meta"]})
            print(f"OK {spec['key']} 试卷 {result['meta']['worksheet_pages']} 页 / 答题卡 {result['meta']['answer_card_pages']} 页", flush=True)
        except Exception as exc:  # noqa: BLE001
            results.append({"key": spec["key"], "ok": False, "error": f"{type(exc).__name__}: {exc}"})
            print(f"FAIL {spec['key']}: {type(exc).__name__}: {exc}", flush=True)
    return results


def create_offline_homework(
    *,
    spec_key: str,
    student_id: int,
    student_name: str,
    assign_date: str = "",
    title: str = "",
) -> dict:
    """给某个学生生成一份线下答题卡作业（试卷 / 答题卡 / 答案三份 PDF）。"""

    from mathbank import written_homework as wh

    spec = _spec_from_catalog(spec_key)
    if not spec.get("questions"):
        raise ValueError(f"这套线下卷还没有题单（{spec_key}），请先运行 `python3 -m mathbank.offline_papers` 生成目录")
    questions = wh.questions_by_ids([int(item["id"]) for item in spec.get("questions") or []])
    if len(questions) != len(spec.get("questions") or []):
        raise ValueError(
            f"这套卷子有题目在题库里不可用了（{len(questions)}/{len(spec.get('questions') or [])}），请让管理员重新生成目录"
        )
    wh.ensure_schema()
    assign_date = assign_date or dt.date.today().isoformat()
    title = (title or f"{student_name} · {spec['short_title']}").strip()
    now = wh._now()
    conn = wh._conn()
    try:
        cursor = conn.execute(
            """
            INSERT INTO written_homeworks
              (student_id, student_name, title, assign_date, estimated_minutes, config_json,
               question_ids_json, layout_json, pdf_path, token, status, created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,'published',?,?)
            """,
            (
                int(student_id or 0),
                student_name,
                title,
                assign_date,
                int(spec.get("minutes") or MINUTES),
                "{}",
                json.dumps([int(item["id"]) for item in questions]),
                "[]",
                "",
                uuid_hex(),
                now,
                now,
            ),
        )
        homework_id = int(cursor.lastrowid)
        conn.commit()
    finally:
        conn.close()

    folder = wh.homework_dir(homework_id)
    worksheet = folder / "paper.pdf"
    answer_card = folder / "answer_card.pdf"
    answer_key = folder / "answer_key.pdf"
    try:
        subtitle = f"共 {len(questions)} 题 · 建议 {int(spec.get('minutes') or MINUTES)} 分钟"
        images = wh._question_image_paths(questions)
        ok, message = wh._compile_pdf(worksheet_latex(spec["title"], subtitle, questions), worksheet, images)
        if not ok:
            raise ValueError(f"试卷排版失败：{message}")
        ok, message = wh._compile_pdf(answer_card_latex(spec["title"], questions), answer_card, [])
        if not ok:
            raise ValueError(f"答题卡排版失败：{message}")
        ok, message = wh._compile_pdf(answer_key_latex(spec["title"], questions), answer_key, images)
        if not ok:
            raise ValueError(f"答案排版失败：{message}")
        layout = wh.extract_layout(answer_card)
        if len(layout) != len(questions):
            raise ValueError(f"答题卡识别到 {len(layout)} 个框，题目 {len(questions)} 道，数量不一致")
        config = {
            "concepts": [],
            "outline": "offline",
            "origin": "offline",
            "paper_mode": "answer_card",
            "offline_spec": {
                "key": spec["key"],
                "title": spec["title"],
                "grade": spec["grade"],
                "term": spec["term"],
                "exam": spec["exam"],
                "tier": spec["tier"],
                "chapters": spec.get("chapters") or [],
            },
            "worksheet_pages": _pdf_page_count(worksheet),
            "answer_card_pages": _pdf_page_count(answer_card),
            "answer_key_pages": _pdf_page_count(answer_key),
            "answer_card_path": str(answer_card),
            "answer_key_path": str(answer_key),
        }
        conn = wh._conn()
        try:
            conn.execute(
                "UPDATE written_homeworks SET config_json=?, layout_json=?, pdf_path=?, updated_at=? WHERE id=?",
                (
                    json.dumps(config, ensure_ascii=False),
                    json.dumps(layout, ensure_ascii=False),
                    str(worksheet),
                    wh._now(),
                    homework_id,
                ),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception:
        wh._delete_homework(homework_id)
        raise
    return {
        "id": homework_id,
        "title": title,
        "question_count": len(questions),
        "paper_mode": "answer_card",
        "spec": config["offline_spec"],
    }


def uuid_hex() -> str:
    import uuid

    return uuid.uuid4().hex[:16]
