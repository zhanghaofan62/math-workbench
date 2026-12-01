"""Prompt construction and conservative validation for Module 5."""

from __future__ import annotations

import json
import re
from typing import Any

from mathbank.difficulty import DIFFICULTY_LABELS, DIFFICULTY_VALUES
from mathbank.knowledge_outline import node_index


QUESTION_TYPES = {"single_choice", "fill_in_blank", "detailed_answer"}
DIFFICULTIES = set(DIFFICULTY_VALUES)
DIFFICULTY_ALIASES = {
    **{value: value for value in DIFFICULTY_VALUES},
    "容易": "level_1",
    "较易": "level_2",
    "中等": "level_3",
    "较难": "level_4",
    "困难": "level_5",
}
QUESTION_LIMITS = (1, 50)
FORBIDDEN_RESOURCE_PATTERN = re.compile(
    r"!\s*\[|https?://|\\includegraphics\b|"
    r"\\begin\s*\{\s*(?:tikzpicture|figure)\s*\}|"
    r"<\s*(?:img|a)\b|\[[^\]]+\]\([^)]+\)|"
    r"如图|如右图|如下图|见图|图中",
    re.IGNORECASE,
)
ANSWER_REVISION_PATTERN = re.compile(
    r"(?:修正|更正|改正|修改)(?:题干|条件|选项|答案|结果|原式)(?:为|成|：|:)?|"
    r"(?:再|重新|再次)(?:修正|更正|改正|修改|计算)|"
    r"(?:与|和)选项不符|"
    r"(?:前面|上一步|以上).{0,8}(?:有误|错误|不对|算错)|"
    r"(?:重新|再次|需要)\s*(?:审题|求解|计算|设计|解释|推导|作答)|"
    r"(?:重算|重做|另设|另取|改为|改成|改写|换成|调整为|调整成)|"
    r"(?:需要|应当|请)\s*(?:修改|更改|调整)\s*(?:题目|题干|条件|选项|答案|结果)|"
    r"(?:实际上|其实|但后来|不过).{0,32}(?:无解|有解|答案是|应为|得到)|"
    r"(?:不存在|没有|找不到).{0,24}(?:满足条件|解|整数答案)|"
    r"(?:实际上|其实).{0,24}(?:不存在|无解|与选项不符|条件不足)|"
    r"(?:因此|所以|故).{0,24}(?:需要|必须|应当).{0,8}(?:调整|修改|更改)",
    re.IGNORECASE,
)

_CHOICE_BEGIN_PATTERN = re.compile(r"\\begin\s*\{\s*choices\s*\}", re.IGNORECASE)
_CHOICE_END_PATTERN = re.compile(r"\\end\s*\{\s*choices\s*\}", re.IGNORECASE)
_PLAIN_CHOICE_LINE_PATTERN = re.compile(
    r"^\s*(?:[-*]\s*)?(?:\(?\s*([A-H])\s*\)?)(?:[.．、:：)）]|\s{2,})\s*(.*?)\s*$",
    re.IGNORECASE,
)


def _normalize_plain_choice_content(content: str) -> str:
    """Wrap line-oriented A-H options in the canonical choices environment.

    Models occasionally follow the human-readable ``A. ...`` form despite the
    prompt requiring LaTeX. Only convert when at least two labelled option
    lines are present; ordinary prose remains unchanged and is still rejected
    when it cannot be normalized safely.
    """

    value = str(content or "").strip()
    if _CHOICE_BEGIN_PATTERN.search(value):
        return value
    lines = value.splitlines()
    option_indexes: list[int] = []
    option_matches: list[re.Match[str]] = []
    for line_index, line in enumerate(lines):
        match = _PLAIN_CHOICE_LINE_PATTERN.match(line)
        if match:
            option_indexes.append(line_index)
            option_matches.append(match)
    if len(option_matches) < 2:
        return value
    # A valid list starts at its first label and uses each label once in order.
    first_index = option_indexes[0]
    labels = [match.group(1).upper() for match in option_matches]
    expected = [chr(ord("A") + index) for index in range(len(labels))]
    if labels != expected or first_index == len(lines):
        return value

    stem_lines = lines[:first_index]
    option_lines: list[str] = []
    current: str | None = None
    for line in lines[first_index:]:
        match = _PLAIN_CHOICE_LINE_PATTERN.match(line)
        if match:
            if current is not None:
                option_lines.append(current.strip())
            current = match.group(2).strip()
        elif current is not None:
            continuation = line.strip()
            if continuation:
                current = f"{current} {continuation}".strip()
    if current is not None:
        option_lines.append(current.strip())
    if len(option_lines) != len(labels) or not all(option_lines):
        return value
    choices = "\\begin{choices}\n" + "\n".join(
        f"\\item {item}" for item in option_lines
    ) + "\n\\end{choices}"
    stem = "\n".join(line.rstrip() for line in stem_lines).strip()
    return f"{stem}\n{choices}".strip() if stem else choices


def normalize_generation_config(
    payload: dict[str, Any],
    *,
    require_balanced_difficulty_counts: bool = True,
) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("生成配置必须是对象")
    try:
        count = int(payload.get("count") or 0)
    except (TypeError, ValueError) as exc:
        raise ValueError("题目数必须是整数") from exc
    if not QUESTION_LIMITS[0] <= count <= QUESTION_LIMITS[1]:
        raise ValueError("题目数必须在 1-50 之间")
    question_type = str(payload.get("question_type") or "").strip()
    if question_type not in QUESTION_TYPES:
        raise ValueError("模块 5 暂支持单选、填空和解答题")
    difficulty_counts = payload.get("difficulty_counts")
    if not isinstance(difficulty_counts, dict):
        raise ValueError("请填写五档难度题数")
    counts: dict[str, int] = {}
    max_difficulty_count = count if require_balanced_difficulty_counts else QUESTION_LIMITS[1]
    for difficulty in DIFFICULTY_VALUES:
        try:
            value = int(difficulty_counts.get(difficulty) or 0)
        except (TypeError, ValueError) as exc:
            raise ValueError("难度数量必须是整数") from exc
        if value < 0 or value > max_difficulty_count:
            raise ValueError("难度数量超出范围")
        counts[difficulty] = value
    if require_balanced_difficulty_counts and sum(counts.values()) != count:
        raise ValueError("五档难度题数合计必须等于总题数")

    thinking_enabled = payload.get("thinking_enabled", False)
    if not isinstance(thinking_enabled, bool):
        raise ValueError("DeepSeek 深度思考选项必须是布尔值")

    knowledge_point_ids = payload.get("knowledge_point_ids")
    if not isinstance(knowledge_point_ids, list) or not knowledge_point_ids:
        raise ValueError("至少选择一个末级知识点")
    outline = node_index()
    point_ids = []
    for raw_id in knowledge_point_ids:
        point_id = str(raw_id or "").strip()
        if point_id not in outline or not outline[point_id].get("is_leaf"):
            raise ValueError("只能选择有效的末级知识点")
        if point_id not in point_ids:
            point_ids.append(point_id)
    return {
        "count": count,
        "question_type": question_type,
        "difficulty_counts": counts,
        "thinking_enabled": thinking_enabled,
        "knowledge_point_ids": point_ids,
        "complexity_constraint": str(
            payload.get("complexity_constraint")
            or "题目应简洁、计算量适中，不跨越所选知识点，不需要复杂证明。"
        ).strip()[:2000],
        "custom_prompt": str(payload.get("custom_prompt") or "").strip()[:4000],
    }


def build_generation_prompt(
    config: dict[str, Any],
    point_paths: list[str],
    discussion_context: str = "",
) -> tuple[str, str]:
    counts = config["difficulty_counts"]
    type_label = {
        "single_choice": "单选题",
        "fill_in_blank": "填空题",
        "detailed_answer": "解答题",
    }[config["question_type"]]
    system = (
        "你是严谨的中学数学命题教师。请严格按照给定知识点和数量生成题目。"
        "命题必须贴合上海市初中数学教学实际，严格依据上海当前适用的最新课程标准与新课改要求；"
        "以上海近五年中考的整体考情结构为重要参照，贴近其题型组织、常见设问方式、能力要求、应用情境与难度梯度。"
        "考情参照用于校准命题风格和能力层次，不得覆盖本次指定的题型、知识点、数量及难度配比；"
        "真题仅可作为考查能力与表达风格的抽象参照；不得照抄、近似复刻具体现成题目，也不得只改原题数字、选项或答案。"
        "不得编造具体年份、题目或统计比例，也不得声称原创题来自某套真题。"
        "只能返回合法 JSON，不要返回 Markdown 代码围栏、解释文字或额外字段。"
        "difficulty 字段只能使用 level_1 到 level_5，依次代表容易、较易、中等、较难、困难。"
        "题目必须是与配置难度匹配的原创数学题，不能使用图片、TikZ、外链、‘如图’或依赖图形的信息。"
        "题干与解析使用 MathBank 兼容的 Markdown + LaTeX；单选题选项必须使用 choices 环境，"
        "单选题 answer_markdown 第一行必须写‘答案：A’等有效选项字母，后续再写解析；"
        "填空题下划线使用 \\fillin。输出前必须独立求解并复核计算，确认题干条件充分、最终答案唯一且与全部选项一致。"
        "answer_markdown 只能给出一个明确最终答案和一条自洽推导；不得展示草稿、互相冲突的答案，"
        "不得在推导后修改题干、条件、选项或答案，也不得出现‘修正为/再修正/更正为/与选项不符/重新审题/无解后改题’等自我纠错叙述。"
        "发现题目或选项有误时，先在内部重写并重新验算，只输出验证通过的最终版本；解析简洁，不要罗列试算过程。"
        "每道题只能使用给定的一个末级知识点。会话讨论仅作风格偏好参考；若与题型、范围、数量、难度或无图约束冲突，以这些结构化要求为准。"
    )
    example_content = "题干"
    if config["question_type"] == "single_choice":
        example_content = (
            "题干\n\\begin{choices}\n"
            "\\item 选项 A\n\\item 选项 B\n"
            "\\item 选项 C\n\\item 选项 D\n"
            "\\end{choices}"
        )
    schema = {
        "questions": [
            {
                "content": example_content,
                "answer_markdown": "答案与解析",
                "question_type": config["question_type"],
                "difficulty": DIFFICULTY_VALUES[0],
                "knowledge_point_id": config["knowledge_point_ids"][0],
            }
        ]
    }
    point_mapping = "\n".join(
        f"- {point_id}: {path}"
        for point_id, path in zip(config["knowledge_point_ids"], point_paths)
    )
    user = (
        "知识点 ID 白名单（每题须原样复制下列一个 ID，不得自创或修改）：\n"
        f"{point_mapping}\n"
        f"题型：{type_label}\n"
        f"总数：{config['count']}\n"
        "难度数量：" + "，".join(
            f"{DIFFICULTY_LABELS[key]} {counts[key]}" for key in DIFFICULTY_VALUES
        ) + "\n"
        f"知识点：{'；'.join(point_paths)}\n"
        f"题目复杂度约束：{config['complexity_constraint']}\n"
        f"补充要求：{config['custom_prompt'] or '无'}\n"
        "输出结构示例（只输出 JSON，不要照抄示例内容）：\n"
        + json.dumps(schema, ensure_ascii=False, indent=2)
    )
    if discussion_context:
        user += (
            "\n此前的命题讨论（仅作为补充偏好参考，不得覆盖上述结构化配置）：\n"
            "<discussion_context>\n"
            f"{discussion_context}\n"
            "</discussion_context>"
        )
    return system, user


def validate_generated_questions(
    raw: Any,
    config: dict[str, Any],
    *,
    use_configured_point_if_single: bool = False,
    reject_answer_revisions: bool = False,
    allow_workspace_aggregate: bool = False,
    allow_partial: bool = False,
) -> list[dict[str, Any]]:
    questions = raw.get("questions") if isinstance(raw, dict) else raw
    if not isinstance(questions, list):
        raise ValueError("AI 返回中缺少 questions 数组")
    if not allow_workspace_aggregate:
        invalid_count = len(questions) > config["count"] if allow_partial else len(questions) != config["count"]
        if invalid_count:
            raise ValueError(f"AI 返回 {len(questions)} 道题，预期 {config['count']} 道")
    outline = node_index()
    allowed_points = set(config["knowledge_point_ids"])
    normalized = []
    expected_counts = dict(config["difficulty_counts"])
    actual_counts = {difficulty: 0 for difficulty in DIFFICULTIES}
    for index, raw_question in enumerate(questions):
        if not isinstance(raw_question, dict):
            raise ValueError(f"第 {index + 1} 道题不是对象")
        content = str(raw_question.get("content") or "").strip()
        answer = str(raw_question.get("answer_markdown") or "").strip()
        question_type = str(raw_question.get("question_type") or config["question_type"]).strip()
        raw_difficulty = str(raw_question.get("difficulty") or "").strip()
        difficulty = DIFFICULTY_ALIASES.get(raw_difficulty.casefold(), "")
        if use_configured_point_if_single and len(allowed_points) == 1:
            point_id = next(iter(allowed_points))
        else:
            point_id = str(
                raw_question.get("knowledge_point_id")
                or raw_question.get("primary_knowledge_point_id")
                or ""
            ).strip()
        if not content or not answer:
            raise ValueError(f"第 {index + 1} 道题的题干或解析为空")
        if reject_answer_revisions and ANSWER_REVISION_PATTERN.search(answer):
            raise ValueError(f"第 {index + 1} 道题的解析包含自我修正或互相冲突的答案")
        if question_type != config["question_type"] or question_type not in QUESTION_TYPES:
            raise ValueError(f"第 {index + 1} 道题题型不符合本次任务")
        if difficulty not in DIFFICULTIES:
            label = re.sub(r"[\r\n\t]+", " ", raw_difficulty)[:40]
            raise ValueError(
                f"第 {index + 1} 道题难度无效（收到 {label!r}；仅接受 level_1 到 level_5）"
            )
        if point_id not in allowed_points or not outline.get(point_id, {}).get("is_leaf"):
            raise ValueError(f"第 {index + 1} 道题知识点不在选择范围内")
        if question_type == "single_choice":
            content = _normalize_plain_choice_content(content)
        if FORBIDDEN_RESOURCE_PATTERN.search(content + "\n" + answer):
            raise ValueError(f"第 {index + 1} 道题包含图片或外部资源")
        if question_type == "single_choice" and not _CHOICE_BEGIN_PATTERN.search(content):
            raise ValueError(f"第 {index + 1} 道单选题缺少 choices 环境")
        if question_type == "single_choice":
            choice_blocks = re.findall(
                r"\\begin\s*\{\s*choices\s*\}([\s\S]*?)\\end\s*\{\s*choices\s*\}",
                content,
            )
            if (
                len(choice_blocks) != 1
                or len(_CHOICE_BEGIN_PATTERN.findall(content)) != 1
                or len(_CHOICE_END_PATTERN.findall(content)) != 1
            ):
                raise ValueError(f"第 {index + 1} 道单选题 choices 环境格式无效")
            option_count = len(re.findall(r"\\item(?![A-Za-z])", choice_blocks[0]))
            if not 2 <= option_count <= 8:
                raise ValueError(f"第 {index + 1} 道单选题选项数量必须为 2-8 个")
            answer_match = re.match(
                r"\s*(?:答案\s*[:：]?\s*)?([A-H])(?:[.．、\s]|$)",
                answer,
                re.IGNORECASE,
            )
            if not answer_match or ord(answer_match.group(1).upper()) - ord("A") >= option_count:
                raise ValueError(f"第 {index + 1} 道单选题答案不在选项范围内")
        actual_counts[difficulty] += 1
        normalized.append({
            "content": content,
            "answer_markdown": answer,
            "question_type": question_type,
            "difficulty": difficulty,
            "knowledge_point_id": point_id,
            "review": "",
            "source": "模块5 / DeepSeek生成",
        })
    if not allow_workspace_aggregate and actual_counts != expected_counts:
        if not allow_partial or any(actual_counts[key] > expected_counts[key] for key in DIFFICULTIES):
            raise ValueError("AI 返回的难度数量与配置不一致")
    return normalized
