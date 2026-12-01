# -*- coding: utf-8 -*-
"""输入卡转写（AI 版）。

把老师在「新建讲义」页填的 5 个空、或一整段语音口述，交给 DeepSeek 拆成
5 个字段并转成结构化卡片；失败则返回 None，由调用方退回规则版，并在界面上
明确标注“未调用 AI”。

知识点不走“让模型抄 k12 长 id”这条路：候选项在提示词里带连续序号，模型只回
`concept_keys`（序号），服务端再按序号映射回 k12 节点 id。旧格式 `concept_ids`
仍然兼容，并容错模型截断 `@版本` 后缀、直接回中文名称等情况。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

LEVELS = ["很差", "基础", "中等", "中等偏上", "拔高"]
# 老师这次提几个知识点就收几个（2026-11-20 取消原来的 3 个上限）。
# 这里只留一个防呆上限，避免模型把整张候选表抄回来。
MAX_CONCEPTS = 60
MAX_CANDIDATE_LINES = 900
MAX_STUDENT_LINES = 60

CARD_FIELDS = ("student", "topic", "review", "focus", "scale")
FIELD_LABELS = {
    "student": "学生、学情与这次难度",
    "topic": "这次讲什么知识点",
    "review": "前课复习内容",
    "focus": "这次的重点/难点",
    "scale": "题量/时长",
}
LEGACY_FIELDS = ("last", "state", "level_word", "must", "exclude", "extra", "homework")

SYSTEM_PROMPT = """你是初中数学教研助理。老师在「新建讲义」页说明这次课的要求：可能是一整段口语（语无伦次、想到哪说到哪），也可能是分开填的几个空。请把老师的要求整理成 5 个字段，并做结构化映射。

硬规则：
1. fields 五个字段，只写老师明确说过、或能从原话直接看出的内容：
   - student：学生现在的学习状况 + 这次讲义应准备的难度（保留老师说的难度原话，如“中等偏上，别上压轴”）；老师提到学生姓名/年级时可以保留，但生成讲义不再需要选学生，名字到导出时才用。
   - topic：这次要讲的知识点或内容范围。
   - review：前课复习内容（上次讲到哪、这次上课前要先复习什么）。
   - focus：这次的重点/难点，以及老师提的“不要什么/特别要求”（如“别出纯计算”“多留点空，学生写得慢”）。
   - scale：题量/时长（如“两小时，十二三道”）。
   老师没提的字段填空字符串 ""；不要写“未提及”“无”“null”这类占位，也不要把别的字段内容复制过来充数。
2. 老师给的是一整段口述时，先按意思把原话拆进 fields，再基于 fields 做下面的映射；不要因为口述啰嗦就丢掉信息。
3. student_id 只能取自「学生候选」；匹配不到就填 null，不要猜。
   语音识别可能把名字写错一两个字，但不要把“名字看起来像”的学生硬套进来；
   拿不准就填 null，让老师自己选。
4. 知识点只能从「知识点候选」里选，用候选前面的序号填 concept_keys（整数数组）。
   - 老师这次说了几个知识点，就选几个、全部列出来，按老师这次真正要讲的顺序排列；
     不要只挑前 3 个，也不要因为数量多就合并、省略或漏掉（老师已经明确不要「限 3 个」）。
   - 只选老师原文（尤其“这次讲什么知识点”“重点/难点”“前课复习内容”几空）明确要求的内容；
     老师说的是一章或一类题（如“二次函数大题”“相似三角形”），就选该章节里最贴近的核心概念。
     老师一口气报了一串（用顿号、逗号或“和、还有”连起来），就逐个落到候选里的对应知识点，一个都不少。
   - 老师没提的知识点不要补，不要因为“顺带复习”就把别的章节塞进来。
   - 候选里确实对不上时填空数组 []，并在 assumptions 里说明，不要编序号。
5. level 只能是：很差 / 基础 / 中等 / 中等偏上 / 拔高。
   - “最低的难度”“最简单”“基础很差”“程度极差” → 很差
   - “别太难”“基础” → 基础
   - “一般”“中等” → 中等
   - “中等偏上”“中上” → 中等偏上
   - “拔高”“压轴” → 拔高
   - 老师说“别上压轴”“不要最难的”只是排除上限，档位本体仍按上面的说法判断。
6. minutes、question_count 用整数；老师没提就填 0（由程序补默认值）。
7. 不要修改老师明确说的难度、题量、知识点；只把口语转成书面。
8. 老师没说的字段不要臆造，宁可留空并在 assumptions 里说明。
9. 每次只按“这一次”的原文判断；不要沿用任何历史记录或示例。

只输出 JSON，不要解释：
{"fields": {"student": string, "topic": string, "review": string, "focus": string, "scale": string},
 "student_id": number|null,
 "concept_keys": [number],
 "level": string|null,
 "minutes": number,
 "question_count": number,
 "review_mode": "auto"|"manual",
 "goals": [string],
 "assumptions": [string]}"""


def _credentials() -> tuple[str, str, str]:
    from mathbank import teacher_portal

    if teacher_portal.get_current_teacher() is not None:
        # 教师会话只用老师自己的 DeepSeek key，绝不回退管理员 key。
        keys = teacher_portal.require_teacher_deepseek()
        base = (os.getenv("DEEPSEEK_API_BASE") or "https://api.deepseek.com").rstrip("/")
        return keys["deepseek"], base, keys["text_model"] or "deepseek-chat"
    try:
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env")
    except Exception:  # noqa: BLE001
        pass
    key = os.getenv("DEEPSEEK_API_KEY") or ""
    base = (os.getenv("DEEPSEEK_API_BASE") or "https://api.deepseek.com").rstrip("/")
    model = os.getenv("HANDOUT_AI_MODEL") or "deepseek-chat"
    return key, base, model


def _relevance(name: str, text: str) -> int:
    """粗略判断一个名称和原文的相关度：整名命中权重最高，其次是连续二字/三字片段。"""
    name = (name or "").strip()
    text = text or ""
    if len(name) < 2 or not text:
        return 0
    if name in text:
        return 100 + len(name)
    score = 0
    for size in (3, 2):
        for index in range(len(name) - size + 1):
            if name[index:index + size] in text:
                score += size
    return score


def _teacher_text(raw: dict) -> tuple[str, str]:
    """返回（主诉求, 辅助上下文）：知识点候选排序时主诉求权重更高。"""
    topic = str(raw.get("topic") or "")
    context = " ".join(
        str(raw.get(key) or "")
        for key in ("focus", "review", "student", "last", "must", "extra", "transcript")
    )
    return topic, context


def build_concept_index(concepts: list, groups: list | None, raw: dict) -> tuple[str, dict]:
    """把知识点候选排成带序号的文本，返回（候选文本, {序号: k12 节点 id}）。

    排序规则：和老师原文相关的章节/概念优先，其余保持题库原始顺序（即课程顺序），
    这样即使候选被截断，模型也先看到这次要讲的内容。
    """
    topic, context = _teacher_text(raw)
    by_id = {str(item.get("id")): item for item in concepts}
    scores = {
        cid: 3 * _relevance(str(item.get("name") or ""), topic)
        + _relevance(str(item.get("name") or ""), context)
        for cid, item in by_id.items()
    }

    blocks: list[tuple[int, int, str, list[str]]] = []
    used: set[str] = set()
    for order, group in enumerate(groups or []):
        ids = [str(cid) for cid in (group.get("concept_ids") or []) if str(cid) in by_id]
        ids = [cid for cid in ids if cid not in used]
        if not ids:
            continue
        used.update(ids)
        title = f"{group.get('name') or ''}｜{group.get('grade') or ''}".strip("｜")
        hit = _relevance(str(group.get("name") or ""), topic) * 3
        hit += _relevance(str(group.get("name") or ""), context)
        hit += max(scores.get(cid, 0) for cid in ids)
        blocks.append((-hit, order, title, ids))

    rest = [cid for cid in by_id if cid not in used]
    if rest:
        rest.sort(key=lambda cid: -scores.get(cid, 0))
        blocks.append((-max((scores.get(cid, 0) for cid in rest), default=0),
                       len(blocks), "未分组", rest))

    blocks.sort(key=lambda item: (item[0], item[1]))

    lines: list[str] = []
    key_map: dict[int, str] = {}
    counter = 0
    for _score, _order, title, ids in blocks:
        ids = sorted(ids, key=lambda cid: -scores.get(cid, 0))
        lines.append(f"【{title}】")
        for cid in ids:
            counter += 1
            if counter > MAX_CANDIDATE_LINES:
                break
            key_map[counter] = cid
            item = by_id[cid]
            name = str(item.get("name") or "").strip()
            grade = str(item.get("grade") or "").strip()
            lines.append(f"{counter}: {name}" + (f"（{grade}）" if grade else ""))
        if counter > MAX_CANDIDATE_LINES:
            break
    return "\n".join(lines), key_map


def _match_concept(token, concepts: list, by_id: dict, by_name: dict) -> str | None:
    """把模型可能写歪的 id / 去掉 @版本 的 id / 中文名称匹配回真实节点。"""
    text = str(token or "").strip()
    if not text:
        return None
    if text in by_id:
        return text
    base = text.split("@", 1)[0].strip()
    if base in by_id:
        return base
    same_base = [cid for cid in by_id if cid.split("@", 1)[0] == base]
    if len(same_base) == 1:
        return same_base[0]
    if text in by_name:
        return by_name[text]
    if base in by_name:
        return by_name[base]
    # 名称包含（模型可能把“二次函数”写成“二次函数（九年级上册）”之类）
    candidates = [
        (len(name), cid) for name, cid in by_name.items()
        if name and (name in text or text in name)
    ]
    if candidates:
        candidates.sort(reverse=True)
        return candidates[0][1]
    return None


def resolve_picks(picks: dict, concepts: list, key_map: dict) -> tuple[list[str], list[str]]:
    """把 AI 输出解析成合法 k12 节点 id；返回（id 列表, 无法识别的原始值）。"""
    by_id = {str(item.get("id")): item for item in concepts}
    by_name: dict[str, str] = {}
    for item in concepts:
        name = str(item.get("name") or "").strip()
        if name and name not in by_name:
            by_name[name] = str(item.get("id"))
    key_map = {int(key): value for key, value in (key_map or {}).items()}

    ids: list[str] = []
    unresolved: list[str] = []

    def add(concept_id: str | None) -> None:
        if concept_id and concept_id not in ids and len(ids) < MAX_CONCEPTS:
            ids.append(concept_id)

    keys = picks.get("concept_keys")
    if isinstance(keys, (list, tuple)):
        for item in keys:
            index = None
            if isinstance(item, int):
                index = item
            else:
                text = str(item or "").strip()
                if text.isdigit():
                    index = int(text)
            if index is not None and index in key_map:
                add(key_map[index])
            else:
                matched = _match_concept(item, concepts, by_id, by_name)
                if matched:
                    add(matched)
                else:
                    unresolved.append(str(item))

    raw_ids = picks.get("concept_ids")
    if isinstance(raw_ids, (list, tuple)):
        for item in raw_ids:
            matched = _match_concept(item, concepts, by_id, by_name)
            if matched:
                add(matched)
            else:
                unresolved.append(str(item))

    return ids, unresolved


def build_prompt(raw: dict, students: list, concepts: list, groups: list | None = None) -> tuple[str, dict]:
    """构造请求提示词；返回（prompt, 序号→id 映射），便于单测校对候选项。"""
    student_lines = [
        f"{item['id']}: {item['name']}（{item.get('grade') or ''}）" for item in students
    ][:MAX_STUDENT_LINES]
    candidate_text, key_map = build_concept_index(concepts, groups, raw)
    transcript = str(raw.get("transcript") or "").strip()
    if transcript:
        teacher_block = (
            "老师口述全文（没有分字段，可能很啰嗦）：\n" + transcript +
            "\n\n请先从口述全文拆出 fields，再做映射。"
        )
    else:
        teacher_block = "老师分字段填写：\n" + "\n".join(
            f"{FIELD_LABELS[key]}：{raw.get(key) or '（空）'}" for key in CARD_FIELDS
        )
        legacy = [
            f"{key}：{raw.get(key)}" for key in LEGACY_FIELDS
            if str(raw.get(key) or "").strip()
        ]
        if legacy:
            teacher_block += "\n\n旧字段补充（仅作参考）：\n" + "\n".join(legacy)
    prompt = (
        "学生候选：\n" + "\n".join(student_lines) +
        "\n\n知识点候选（序号: 名称；【】是章节名，不是可选序号）：\n" + candidate_text +
        "\n\n" + teacher_block
    )
    return prompt, key_map


def _clean_fields(value) -> dict:
    """只保留 5 个字段的纯文本，清掉模型爱写的“未提及”占位。"""
    result = {key: "" for key in CARD_FIELDS}
    if not isinstance(value, dict):
        return result
    placeholders = {"", "无", "未提及", "未说明", "暂无", "null", "none", "n/a", "（空）", "空"}
    for key in CARD_FIELDS:
        text = value.get(key)
        if not isinstance(text, str):
            continue
        text = " ".join(text.split()).strip()
        if text.lower() in placeholders:
            continue
        result[key] = text[:600]
    return result


def normalize(raw: dict, students: list, concepts: list, groups: list | None = None,
              timeout: int = 40) -> dict | None:
    """返回 {fields, student_id, concept_ids, level, minutes, question_count, ...} 或 None。"""
    key, base, model = _credentials()
    if not key:
        return None
    prompt, key_map = build_prompt(raw, students, concepts, groups)

    import requests

    started = time.time()
    try:
        response = requests.post(
            f"{base}/chat/completions",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0,
                "response_format": {"type": "json_object"},
                "max_tokens": 2400,
            },
            timeout=timeout,
        )
        if response.status_code != 200:
            return {"__error__": f"HTTP {response.status_code}: {response.text[:200]}"}
        body = response.json()
        choice = (body.get("choices") or [{}])[0]
        content = (choice.get("message") or {}).get("content") or ""
        if not content.strip():
            return {"__error__": f"空响应（finish_reason={choice.get('finish_reason')}, model={body.get('model')}）"}
        data = json.loads(content)
        if not isinstance(data, dict):
            return {"__error__": "模型返回的不是 JSON 对象"}
    except Exception as exc:  # noqa: BLE001
        return {"__error__": f"{type(exc).__name__}: {str(exc)[:200]}"}

    data["fields"] = _clean_fields(data.get("fields"))
    concept_ids, unresolved = resolve_picks(data, concepts, key_map)
    data["concept_ids"] = concept_ids
    if unresolved:
        sample = "、".join(item[:24] for item in unresolved[:3])
        notes = [item for item in (data.get("assumptions") or []) if isinstance(item, str)]
        notes.append(f"AI 返回的知识点「{sample}」不在候选里，已忽略；请核对知识点")
        data["assumptions"] = notes
    data["__model__"] = model
    data["__elapsed_ms__"] = int((time.time() - started) * 1000)
    return data


CONCEPT_PROMPT = """你是初中数学教研员，正在为一份讲义写「概念讲解」讲稿。

要求：
1. 只写这个知识点本身：定义、判定（如果有）、性质（如果有）、常用结论与易错点。
2. 3~5 条，每条以“- **小标题**　”开头，正文 40~120 字。
3. 公式一律用 $...$ 包起来；不要出现 LaTeX 环境（begin/end）。
4. 不得编造与该知识点无关的内容；不确定的条目宁可不写。
5. 语气面向初二/初三学生，可直接印在讲义上。

例子（角平分线）：
- **定义**　从一个角的顶点出发，把这个角分成两个相等的角的**射线**，叫做这个角的平分线．

只输出要点列表，不要任何解释。"""


def generate_concept(name: str, definition: str, samples: list, timeout: int = 60) -> str:
    """为一个知识点生成概念讲解要点；失败返回空字符串。"""
    key, base, model = _credentials()
    if not key:
        return ""
    sample_text = "\n".join(f"- {item[:160]}" for item in samples[:4])
    prompt = (
        f"知识点：{name}\n"
        f"题库定义：{definition or '（无）'}\n"
        f"该知识点下的题目示例：\n{sample_text or '（无）'}"
    )
    import requests

    try:
        response = requests.post(
            f"{base}/chat/completions",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": CONCEPT_PROMPT},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.3,
                "max_tokens": 900,
            },
            timeout=timeout,
        )
        if response.status_code != 200:
            return ""
        body = response.json()
        content = ((body.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        lines = [line.strip() for line in content.splitlines() if line.strip().startswith("-")]
        return "\n".join(lines)
    except Exception:  # noqa: BLE001
        return ""
