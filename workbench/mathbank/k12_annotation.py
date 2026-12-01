"""Single-model K12 and Shanghai question annotation helpers.

The current production path uses one DeepSeek V4 Flash request per question.
Low-confidence and malformed inputs are recorded for review without retries.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
from collections import Counter
from typing import Any

from sqlalchemy.orm import Session

from mathbank.asset_security import normalize_raster_image, resolve_upload_asset
from mathbank.ai_http import post_chat_completion
from mathbank.ai_json import parse_ai_json
from mathbank.ai_providers import (
    inject_reasoning_effort,
    resolve_draw_provider,
    resolve_text_provider,
)
from mathbank.database import (
    AnnotationBatch,
    AnnotationReviewEvent,
    K12Edge,
    K12Node,
    Question,
    QuestionK12Label,
    QuestionShanghaiPlacement,
    ShanghaiCurriculumNode,
)
from mathbank.difficulty import difficulty_from_solve_rate, parse_expected_solve_rate
from mathbank.paths import PROJECT_ROOT, UPLOADS_DIR
from mathbank.k12_shanghai_mapping import (
    resolve_auto_mapped_review_events,
    resolve_shanghai_chapter,
    set_automatic_chapter_placement,
)


ANNOTATION_PROMPT_VERSION = "k12-shanghai-single-deepseek-v4-concept-chapter-mapping"
DEFAULT_ANNOTATION_MODEL = "DEEPSEEK/deepseek-flash"
_CJK_RE = re.compile(r"[\u3400-\u9fff]+")
_LATIN_RE = re.compile(r"[a-zA-Z0-9]+")


def _tokens(value: str) -> list[str]:
    text = str(value or "").lower()
    output = []
    for chunk in _CJK_RE.findall(text):
        if len(chunk) <= 2:
            output.append(chunk)
        else:
            output.extend(chunk[index : index + 2] for index in range(len(chunk) - 1))
    output.extend(_LATIN_RE.findall(text))
    return output


def _node_search_text(node: K12Node) -> str:
    properties = node.properties
    extra: list[str] = []
    for key in ("definition", "description", "formula", "aliases", "examples", "analysis"):
        value = properties.get(key)
        if isinstance(value, list):
            extra.extend(str(item) for item in value)
        elif value:
            extra.append(str(value))
    return " ".join([node.name, *extra])


def _overlap_score(question_tokens: Counter, candidate_text: str, question_text: str) -> float:
    tokens = Counter(_tokens(candidate_text))
    shared = sum(min(question_tokens[key], count) for key, count in tokens.items())
    total = max(1, sum(tokens.values()))
    score = shared / total
    for phrase in re.split(r"[,，、;；/]+", candidate_text):
        phrase = phrase.strip()
        if len(phrase) >= 2 and phrase in question_text:
            score += 3.0
    return score


def retrieve_candidates(
    db: Session,
    question: Question,
    batch: AnnotationBatch,
    *,
    concept_limit: int = 36,
    skill_limit: int = 20,
    section_limit: int = 18,
) -> dict[str, list[dict[str, Any]]]:
    """Recall a bounded candidate set; scores are retrieval hints, not labels."""

    question_text = "\n".join(
        item for item in (
            question.content or "", question.answer_markdown or "", question.review or "",
            question.category_compulsory or "", question.category_chapter or "",
            question.category_knowledge or "", question.source or "",
        ) if item
    )
    question_tokens = Counter(_tokens(question_text))
    nodes = (
        db.query(K12Node)
        .filter(K12Node.graph_version == batch.graph_version, K12Node.node_type.in_(["Concept", "Skill"]))
        .all()
    )
    scored_nodes = []
    for node in nodes:
        candidate_text = _node_search_text(node)
        score = _overlap_score(question_tokens, candidate_text, question_text)
        if not score:
            continue
        scored_nodes.append((score, node))
    concepts = [
        {**node.to_dict(), "retrieval_score": round(score, 5)}
        for score, node in sorted(
            (item for item in scored_nodes if item[1].node_type == "Concept"),
            key=lambda item: (-item[0], item[1].name, item[1].id),
        )[:concept_limit]
    ]
    skills = [
        {**node.to_dict(), "retrieval_score": round(score, 5)}
        for score, node in sorted(
            (item for item in scored_nodes if item[1].node_type == "Skill"),
            key=lambda item: (-item[0], item[1].name, item[1].id),
        )[:skill_limit]
    ]

    curriculum_nodes = (
        db.query(ShanghaiCurriculumNode)
        .filter(
            ShanghaiCurriculumNode.source_version == batch.curriculum_version,
            ShanghaiCurriculumNode.node_type == "section",
        )
        .all()
    )
    chapter_ids = {item.parent_id for item in curriculum_nodes if item.parent_id}
    chapters = {
        item.id: item
        for item in db.query(ShanghaiCurriculumNode)
        .filter(ShanghaiCurriculumNode.id.in_(chapter_ids or {""}))
        .all()
    }
    scored_sections = []
    five_four_bridge = "五四" in question_text or "五四制" in question_text
    for section in curriculum_nodes:
        parent = chapters.get(section.parent_id)
        text = f"{section.grade} {parent.title if parent else ''} {section.title}"
        score = _overlap_score(question_tokens, text, question_text)
        if five_four_bridge and (
            "6" in str(section.grade)
            or "六" in str(section.grade)
            or str(section.grade) == "五四衔接"
        ):
            score += 0.2
        elif five_four_bridge:
            score = 0.0
        if score:
            scored_sections.append((score, section, parent))
    result_sections = [
        {
            **section.to_dict(),
            "chapter": parent.to_dict() if parent else None,
            "retrieval_score": round(score, 5),
        }
        for score, section, parent in sorted(
            scored_sections,
            key=lambda item: (-item[0], item[1].grade, item[1].title),
        )[:section_limit]
    ]
    return {"concepts": concepts, "skills": skills, "shanghai_sections": result_sections}


def _public_question_context(question: Question) -> dict[str, Any]:
    return {
        "question_id": question.id,
        "question_type": question.question_type,
        "content": question.content or "",
        "answer_and_explanation": question.answer_markdown or "",
        "teacher_review": question.review or "",
        "source": question.source or "",
        "original_outline_category": {
            "compulsory": question.category_compulsory or "",
            "chapter": question.category_chapter or "",
            "knowledge": question.category_knowledge or "",
        },
        "image_paths": question.display_image_paths,
        "existing_tags_are_untrusted": True,
    }


def _question_digest(question: Question) -> str:
    payload = {
        "id": question.id,
        "content": question.content or "",
        "answer": question.answer_markdown or "",
        "review": question.review or "",
        "images": question.display_image_paths,
    }
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _gold_examples(db: Session, question: Question, candidates: dict[str, list[dict[str, Any]]], limit: int = 4) -> list[dict[str, Any]]:
    files = (
        PROJECT_ROOT / "docs/knowledge-labeling/k12-question-tagging/runs/2026-10-06-siliconflow-20-question-pilot/gold_standard.json",
        PROJECT_ROOT / "docs/knowledge-labeling/k12-question-tagging/runs/2026-10-06-siliconflow-50-question-comparison/2026-10-06-siliconflow-50-question-comparison-gold-standard.json",
    )
    available = {str(item["id"]): item for group in candidates.values() for item in group}
    current_text = _tokens(" ".join((question.content or "", question.answer_markdown or "")))
    scored: list[tuple[float, dict[str, Any]]] = []
    seen_ids: set[int] = set()
    for path in files:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, TypeError, ValueError):
            continue
        for row in payload.get("items", []):
            gold = row.get("manual_gold") if isinstance(row, dict) else None
            if not isinstance(gold, dict) or gold.get("reviewed") is not True:
                continue
            try:
                gold_id = int(row.get("question_id"))
            except (TypeError, ValueError):
                continue
            if gold_id in seen_ids or gold_id == question.id:
                continue
            seen_ids.add(gold_id)
            gold_question = db.query(Question).filter_by(id=gold_id).first()
            if not gold_question or _question_digest(gold_question) != str(row.get("question_sha256") or ""):
                continue
            concept_ids = [gold.get("primary_concept_id"), *(gold.get("supporting_concept_ids") or [])]
            concepts = [available[node_id]["name"] for node_id in concept_ids if node_id in available]
            skills = [available[node_id]["name"] for node_id in (gold.get("skill_ids") or []) if node_id in available]
            section = available.get(str(gold.get("shanghai_section_id") or ""), {})
            example = {
                "question": re.sub(r"\s+", " ", gold_question.content or "")[:360],
                "answer_hint": re.sub(r"\s+", " ", gold_question.answer_markdown or "")[:240],
                "concepts": concepts,
                "skills": skills,
                "shanghai_location": section.get("title", ""),
                "expected_solve_rate": gold.get("expected_solve_rate"),
            }
            overlap = len(set(_tokens(gold_question.content or "")) & set(current_text))
            scored.append((overlap, example))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in scored[:limit]]


def _make_user_prompt(question: Question, candidates: dict[str, list[dict[str, Any]]], gold_examples: list[dict[str, Any]] | None = None) -> str:
    is_five_four = "五四" in " ".join((question.content or "", question.source or "", question.category_compulsory or "", question.category_chapter or ""))
    return """请依据原题证据，给数学题输出 K12 Concept/Skill、上海教材位置和预计答对率。只输出一个 JSON 对象，不要输出 Markdown。

规则：
- K12 概念与技能标签是知识判定；上海教材位置由已登记的主 Concept 映射自动确定，不能为追求字段完整而让上海位置判断影响 Concept 判定。
- 本项目上海目录覆盖六至九年级。明确属于其他学科或超出六至九年级时，shanghai_status="out_of_scope"；属于数学但目录缺少对应小节时，shanghai_status="needs_supplement"。不得伪造目录 ID。
- “五四制小学衔接”优先映射到新增的“五四衔接/五四衔接章节”；该章节中的 K12 节点按六年级学生年级上限处理。
- 根据题干、选项、答案和解析判断核心考点；不能把题目标签、来源文字或文件名当成解题证据。
- 必须从候选 ID 中选择；没有可靠 Concept 时留空并将 needs_review 设为 true。Skill 可为空。
- 选一个主 Concept，最多三个辅助 Concept；Skill 仅选解题过程中实际需要的技能。
- Shanghai mapping 会在服务端按主 Concept 的稳定 ID 覆盖生成；模型可将 shanghai_section_id 留空。没有登记映射的 Concept 才使用上海目录候选作为后备，绝不能把人教章节直接当上海位置。
- evidence 给出能够在题干、选项、答案或解析中定位到的文字依据；理由可以概括，不要求整段理由逐字出现在原文。若题图决定考点而无法可靠看清，将对应类别写入 review_fields。
- needs_review=true 时，review_fields 列出需要复核的类别，可选 k12、shanghai、difficulty；若不能确定具体类别，列出全部相关类别。没有待复核项时 needs_review=false 且 review_fields=[]。
- expected_solve_rate 表示普通目标学生独立完成该题的预估答对率，必须是 0 到 1 的数字；难度由系统按阈值换算。分别给出 k12、shanghai、difficulty 三类 confidence，范围 0 到 1。参考下面已由教师确认的金标准示例校准判断。

输出格式：
{"out_of_scope":false,"needs_review":false,"review_fields":[],"shanghai_status":"matched","shanghai_section_id":"","primary_concept_id":"","supporting_concept_ids":[],"skill_ids":[],"expected_solve_rate":0.6,"confidence":{"k12":0.0,"shanghai":0.0,"difficulty":0.0},"evidence":{"scope":"原文片段","shanghai":"原文依据短语","primary_concept":"原文依据短语","supporting_concepts":{},"skills":{}},"reason":"简短理由"}

题目证据：
""" + json.dumps(_public_question_context(question), ensure_ascii=False) + f"\n五四衔接识别：{is_five_four}\n教师确认的金标准示例：\n" + json.dumps(gold_examples or [], ensure_ascii=False) + "\n候选目录：\n" + json.dumps(candidates, ensure_ascii=False)


def _call_json_model(
    model_setting: str,
    question: Question,
    candidates: dict[str, list[dict[str, Any]]],
    *,
    instruction: str = "",
    provider_kind: str = "text",
    gold_examples: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], str]:
    image_paths = question.display_image_paths
    provider = resolve_draw_provider(model_setting) if provider_kind == "draw" else resolve_text_provider(model_setting)
    if image_paths and provider_kind != "draw":
        image_provider = resolve_draw_provider(model_setting)
        if not image_provider.supports_image_input:
            raise RuntimeError("题目包含图片，但当前模型不支持图片输入")
        provider = image_provider
    if not provider.api_key:
        raise RuntimeError(f"未配置模型密钥: {provider.credential_label}")
    system_prompt = "你是中学数学题目知识标注员。严格遵守候选节点和证据规则，输出合法 JSON。" + ("\n" + instruction if instruction else "")
    user_content: Any = _make_user_prompt(question, candidates, gold_examples)
    if image_paths:
        if not provider.supports_image_input:
            raise RuntimeError("题目包含图片，但当前模型不支持图片输入")
        user_content = [{"type": "text", "text": user_content}]
        for reference in image_paths:
            image_path = resolve_upload_asset(
                reference,
                uploads_dir=UPLOADS_DIR,
                url_prefix="static/uploads",
                require_file=True,
            )
            image = normalize_raster_image(image_path.read_bytes())
            data_url = (
                f"data:{image.media_type};base64,"
                + base64.b64encode(image.data).decode("ascii")
            )
            user_content.append(
                {"type": "image_url", "image_url": {"url": data_url}}
            )
    request_data = {
        "model": provider.model_name,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        "temperature": 0.1,
        "max_tokens": 6000,
    }
    request_data = inject_reasoning_effort(request_data, provider.reasoning_effort)
    response = post_chat_completion(provider, request_data, timeout=180, provider_name=provider.credential_label)
    body = response.json()
    message = body.get("choices", [{}])[0].get("message", {})
    content = str(message.get("content") or "")
    parsed = parse_ai_json(content)
    if not isinstance(parsed, dict):
        raise ValueError("模型没有返回 JSON 对象")
    return parsed, provider.model_name


def _candidate_ids(candidates: dict[str, list[dict[str, Any]]]) -> tuple[set[str], set[str], set[str]]:
    return (
        {str(item["id"]) for item in candidates["concepts"]},
        {str(item["id"]) for item in candidates["skills"]},
        {str(item["id"]) for item in candidates["shanghai_sections"]},
    )


def _normal_text(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "")).casefold()


def _evidence_valid(evidence: Any, question: Question) -> bool:
    if not isinstance(evidence, str) or not evidence.strip():
        return False
    normalized_evidence = _normal_text(evidence)
    source_texts = [question.content or "", question.answer_markdown or "", question.review or ""]
    if any(normalized_evidence in _normal_text(source) for source in source_texts if source):
        return len(normalized_evidence) >= 3

    # The model may explain the evidence in its own words around a short source
    # phrase.  Require at least one three-character source phrase to overlap;
    # do not require the entire explanation to be an exact contiguous quote.
    compact_evidence = re.sub(r"[^0-9a-z\u3400-\u9fff]+", "", normalized_evidence)
    if len(compact_evidence) < 3:
        return False
    evidence_grams = {
        compact_evidence[index:index + 3]
        for index in range(len(compact_evidence) - 2)
    }
    for source in source_texts:
        compact_source = re.sub(r"[^0-9a-z\u3400-\u9fff]+", "", _normal_text(source))
        if len(compact_source) < 3:
            continue
        if any(compact_source[index:index + 3] in evidence_grams for index in range(len(compact_source) - 2)):
            return True
    return False


def _validate_output(output: dict[str, Any], candidates: dict[str, list[dict[str, Any]]], question: Question) -> tuple[bool, list[str]]:
    concept_ids, skill_ids, section_ids = _candidate_ids(candidates)
    problems = []
    if not isinstance(output.get("out_of_scope", False), bool):
        problems.append("out_of_scope_type_invalid")
    if not isinstance(output.get("needs_review", False), bool):
        problems.append("needs_review_type_invalid")
    review_fields = output.get("review_fields")
    if review_fields is not None and (
        not isinstance(review_fields, list)
        or any(str(field) not in {"k12", "shanghai", "difficulty"} for field in review_fields)
    ):
        problems.append("review_fields_invalid")
    primary_id = str(output.get("primary_concept_id") or "")
    if not primary_id:
        problems.append("primary_concept_missing")
    if primary_id and primary_id not in concept_ids:
        problems.append("primary_concept_not_in_candidates")
    support = output.get("supporting_concept_ids") or []
    skills = output.get("skill_ids") or []
    if not isinstance(support, list) or len(support) > 3 or any(str(item) not in concept_ids for item in support):
        problems.append("supporting_concepts_invalid")
    if not isinstance(skills, list) or any(str(item) not in skill_ids for item in skills):
        problems.append("skills_invalid")
    section_id = str(output.get("shanghai_section_id") or "")
    shanghai_status = str(output.get("shanghai_status") or "matched").strip()
    if shanghai_status not in {"matched", "needs_supplement", "out_of_scope"}:
        problems.append("shanghai_status_invalid")
    if output.get("out_of_scope") is True and shanghai_status == "matched":
        problems.append("out_of_scope_status_conflict")
    if shanghai_status == "matched" and not section_id:
        problems.append("shanghai_section_missing")
    if section_id and section_id not in section_ids:
        problems.append("shanghai_section_not_in_candidates")
    evidence = output.get("evidence") if isinstance(output.get("evidence"), dict) else {}
    solve_rate = output.get("expected_solve_rate")
    if isinstance(solve_rate, bool):
        problems.append("expected_solve_rate_type_invalid")
    else:
        try:
            if solve_rate is None or not 0 <= float(solve_rate) <= 1:
                problems.append("expected_solve_rate_invalid")
        except (TypeError, ValueError):
            problems.append("expected_solve_rate_type_invalid")
    confidence = output.get("confidence")
    if not isinstance(confidence, dict):
        problems.append("confidence_type_invalid")
    else:
        for key in ("k12", "shanghai", "difficulty"):
            value = confidence.get(key)
            if isinstance(value, bool):
                problems.append(f"{key}_confidence_type_invalid")
                continue
            try:
                numeric = float(value)
            except (TypeError, ValueError):
                problems.append(f"{key}_confidence_type_invalid")
                continue
            if not 0 <= numeric <= 1:
                problems.append(f"{key}_confidence_out_of_range")
    return not problems, problems


def _selection_signature(output: dict[str, Any]) -> tuple:
    return (
        bool(output.get("out_of_scope")),
        str(output.get("shanghai_section_id") or ""),
        str(output.get("primary_concept_id") or ""),
        tuple(sorted(str(item) for item in (output.get("supporting_concept_ids") or []))),
        tuple(sorted(str(item) for item in (output.get("skill_ids") or []))),
    )


def _evidence_for_output(output: dict[str, Any], node_id: str, role: str) -> str:
    evidence = output.get("evidence") if isinstance(output.get("evidence"), dict) else {}
    if role == "primary_concept":
        return str(evidence.get("primary_concept") or "")
    if role == "supporting_concept":
        items = evidence.get("supporting_concepts") if isinstance(evidence.get("supporting_concepts"), dict) else {}
        return str(items.get(node_id) or "")
    if role == "skill":
        items = evidence.get("skills") if isinstance(evidence.get("skills"), dict) else {}
        return str(items.get(node_id) or "")
    return str(evidence.get("shanghai") or "")


def _choice_details(output: dict[str, Any] | None, candidates: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    if not isinstance(output, dict):
        return {}
    by_id = {
        str(item["id"]): item
        for group in candidates.values()
        for item in group
    }
    result = {}
    for field in ("primary_concept_id", "shanghai_section_id"):
        node_id = str(output.get(field) or "")
        result[field] = by_id.get(node_id, {}).get("name") or by_id.get(node_id, {}).get("title") or node_id
    result["supporting_concepts"] = [
        by_id.get(str(node_id), {}).get("name") or str(node_id)
        for node_id in (output.get("supporting_concept_ids") or [])
    ]
    result["skills"] = [
        by_id.get(str(node_id), {}).get("name") or str(node_id)
        for node_id in (output.get("skill_ids") or [])
    ]
    return result


def annotate_question(
    db: Session,
    question: Question,
    batch: AnnotationBatch,
    *,
    saved_output: dict[str, Any] | None = None,
    saved_model_name: str = "",
    source_event_id: int | None = None,
) -> dict[str, Any]:
    """Annotate one question, or safely replay its saved model response.

    Normal runs make exactly one model request.  Historical recovery can pass a
    saved structured response so the model is not called again merely because
    the old evidence check rejected a whole question.
    """
    config = json.loads(batch.model_config_json or "{}")
    model_setting = str(config.get("model") or config.get("model_a") or "").strip()
    if not model_setting:
        raise ValueError("标注批次缺少单模型配置")
    candidates = retrieve_candidates(db, question, batch)
    replayed_saved_output = saved_output is not None
    if replayed_saved_output:
        output = saved_output
        model_name = saved_model_name or str(config.get("model_name") or model_setting)
    else:
        try:
            output, model_name = _call_json_model(
                model_setting, question, candidates, gold_examples=_gold_examples(db, question, candidates)
            )
        except Exception as exc:
            reason = f"{type(exc).__name__}: {exc}"
            db.add(AnnotationReviewEvent(
                batch_id=batch.id, question_id=question.id, action="low_confidence",
                payload_json=json.dumps({
                    "confidence": 0.0, "reason": reason, "model": model_setting,
                    "retry": False, "source_event_id": source_event_id,
                }, ensure_ascii=False),
            ))
            db.commit()
            return {"status": "reviewing", "question_id": question.id, "confidence": 0.0, "reason": reason, "retry": False}

    _, problems = _validate_output(output, candidates, question)
    concept_ids, skill_ids, section_ids = _candidate_ids(candidates)
    evidence = output.get("evidence") if isinstance(output.get("evidence"), dict) else {}
    confidence_values = output.get("confidence") if isinstance(output.get("confidence"), dict) else {}
    field_reasons: dict[str, list[str]] = {"k12": [], "shanghai": [], "difficulty": []}
    confidence: dict[str, float] = {}

    for category in ("k12", "shanghai", "difficulty"):
        value = confidence_values.get(category)
        try:
            numeric = float(value)
            if isinstance(value, bool) or not 0 <= numeric <= 1:
                raise ValueError
            confidence[category] = numeric
        except (TypeError, ValueError):
            confidence[category] = 0.0
            field_reasons[category].append("confidence_type_or_range_invalid")

    review_fields = output.get("review_fields")
    if output.get("needs_review") is True:
        if isinstance(review_fields, list) and review_fields:
            for field in review_fields:
                if str(field) in field_reasons:
                    field_reasons[str(field)].append("model_requested_review")
        else:
            for category in field_reasons:
                field_reasons[category].append("model_requested_review_without_specific_field")
    elif not isinstance(output.get("needs_review", False), bool):
        for category in field_reasons:
            field_reasons[category].append("needs_review_type_invalid")
    if "review_fields_invalid" in problems:
        for category in field_reasons:
            field_reasons[category].append("review_fields_invalid")

    for problem in problems:
        if problem.startswith(("primary_concept", "supporting_concepts", "skills_invalid", "k12_confidence")):
            field_reasons["k12"].append(problem)
        elif problem.startswith(("shanghai_", "out_of_scope_status_conflict")):
            field_reasons["shanghai"].append(problem)
        elif problem.startswith(("expected_solve_rate", "difficulty_confidence")):
            field_reasons["difficulty"].append(problem)
        elif problem in {"confidence_type_invalid", "out_of_scope_type_invalid", "needs_review_type_invalid"}:
            for category in field_reasons:
                field_reasons[category].append(problem)
        else:
            for category in field_reasons:
                field_reasons[category].append(problem)

    for category, value in confidence.items():
        if value < 0.6:
            field_reasons[category].append("confidence_below_0.6")
    effective_confidence = {
        category: min(value, 0.59) if field_reasons[category] else value
        for category, value in confidence.items()
    }
    validation_reasons = {key: list(dict.fromkeys(values)) for key, values in field_reasons.items() if values}
    votes = {
        "model": model_name,
        "single_model": True,
        "output": output,
        "validation": problems,
        "field_reasons": validation_reasons,
        "confidence": effective_confidence,
        "question_sha256": _question_digest(question),
        "saved_output_replay": replayed_saved_output,
        "backfill_repair": bool(config.get("repair_of_batch_id")),
        "source_event_id": source_event_id,
        "retry": False,
    }

    # Invalid IDs affect only their own category.  Keep every usable model tag
    # and leave the affected category in the manual-review queue.
    primary_id = str(output.get("primary_concept_id") or "")
    primary_valid = bool(primary_id and primary_id in concept_ids)
    if not primary_valid and not output.get("out_of_scope"):
        field_reasons["k12"].append("primary_concept_missing_or_not_in_candidates")
    raw_support = output.get("supporting_concept_ids")
    if not isinstance(raw_support, list) or len(raw_support) > 3:
        field_reasons["k12"].append("supporting_concepts_invalid")
        raw_support = []
    support_ids = list(dict.fromkeys(str(item) for item in raw_support if str(item) in concept_ids))
    if isinstance(raw_support, list) and any(str(item) not in concept_ids for item in raw_support):
        field_reasons["k12"].append("supporting_concepts_not_in_candidates")
    raw_skills = output.get("skill_ids")
    if not isinstance(raw_skills, list):
        field_reasons["k12"].append("skills_invalid")
        raw_skills = []
    skill_ids_valid = list(dict.fromkeys(str(item) for item in raw_skills if str(item) in skill_ids))
    if isinstance(raw_skills, list) and any(str(item) not in skill_ids for item in raw_skills):
        field_reasons["k12"].append("skills_not_in_candidates")

    def save_k12_record(node_id: str, role: str, record_evidence: str) -> bool:
        evidence_ok = _evidence_valid(record_evidence, question)
        if not evidence_ok:
            field_reasons["k12"].append(f"{role}_evidence_not_found_in_question_or_solution")
        existing = db.query(QuestionK12Label).filter_by(
            question_id=question.id, node_id=node_id, label_role=role, batch_id=batch.id,
        ).first()
        label = existing or QuestionK12Label(
            question_id=question.id, node_id=node_id, label_role=role, batch_id=batch.id,
        )
        label.confidence = effective_confidence["k12"]
        label.status = "confirmed" if effective_confidence["k12"] >= 0.6 and evidence_ok else "reviewing"
        label.evidence_json = json.dumps([record_evidence], ensure_ascii=False)
        label.model_votes_json = json.dumps(votes, ensure_ascii=False)
        db.add(label)
        return label.status == "reviewing"

    k12_rows_reviewing = False
    if primary_valid:
        k12_rows_reviewing |= save_k12_record(
            primary_id, "primary_concept", str(evidence.get("primary_concept") or "")
        )
    for node_id in support_ids:
        support_evidence = evidence.get("supporting_concepts") if isinstance(evidence.get("supporting_concepts"), dict) else {}
        k12_rows_reviewing |= save_k12_record(
            node_id, "supporting_concept", str(support_evidence.get(node_id) or "")
        )
    for node_id in skill_ids_valid:
        skill_evidence = evidence.get("skills") if isinstance(evidence.get("skills"), dict) else {}
        k12_rows_reviewing |= save_k12_record(
            node_id, "skill", str(skill_evidence.get(node_id) or "")
        )

    shanghai_rows_reviewing = False
    automatic_chapter = resolve_shanghai_chapter(
        db, primary_id, batch.curriculum_version
    ) if primary_valid else None
    if automatic_chapter:
        shanghai_status = "matched"
        effective_confidence["shanghai"] = 1.0
        confidence["shanghai"] = 1.0
        field_reasons["shanghai"] = []
        votes["confidence"] = effective_confidence
        set_automatic_chapter_placement(
            db,
            question_id=question.id,
            primary_node_id=primary_id,
            batch_id=batch.id,
            curriculum_version=batch.curriculum_version,
        )
        resolve_auto_mapped_review_events(
            db,
            question_id=question.id,
            primary_node_id=primary_id,
            curriculum_version=batch.curriculum_version,
        )
    else:
        shanghai_status = str(output.get("shanghai_status") or "matched").strip()
        section_id = str(output.get("shanghai_section_id") or "")
        section_valid = bool(section_id and section_id in section_ids and shanghai_status == "matched")
        shanghai_evidence = str(evidence.get("shanghai") or "")
        shanghai_evidence_ok = _evidence_valid(shanghai_evidence, question) if section_valid else False
        if section_id and not section_valid:
            field_reasons["shanghai"].append("shanghai_section_missing_or_not_in_candidates")
        if section_valid and not shanghai_evidence_ok:
            field_reasons["shanghai"].append("shanghai_evidence_not_found_in_question_or_solution")
        section = db.query(ShanghaiCurriculumNode).filter_by(
            id=section_id, source_version=batch.curriculum_version
        ).first() if section_valid else None
        if section:
            for node_id, is_primary in ((section.parent_id, False), (section.id, True)):
                if not node_id:
                    continue
                existing = db.query(QuestionShanghaiPlacement).filter_by(
                    question_id=question.id, curriculum_node_id=node_id, batch_id=batch.id,
                ).first()
                placement = existing or QuestionShanghaiPlacement(
                    question_id=question.id, curriculum_node_id=node_id, batch_id=batch.id,
                )
                placement.is_primary = is_primary
                placement.status = (
                    "confirmed"
                    if effective_confidence["shanghai"] >= 0.6 and shanghai_evidence_ok
                    else "reviewing"
                )
                placement.confidence = effective_confidence["shanghai"]
                placement.evidence_json = json.dumps([shanghai_evidence], ensure_ascii=False)
                placement.model_votes_json = json.dumps(votes, ensure_ascii=False)
                db.add(placement)
                shanghai_rows_reviewing |= placement.status == "reviewing"
    if shanghai_status not in {"matched", "needs_supplement", "out_of_scope"}:
        field_reasons["shanghai"].append("shanghai_status_invalid")

    difficulty_confidence = effective_confidence["difficulty"]
    solve_rate = parse_expected_solve_rate(output.get("expected_solve_rate"))
    difficulty_level = difficulty_from_solve_rate(solve_rate)
    difficulty_before = {
        "difficulty": question.difficulty or "",
        "expected_solve_rate": question.expected_solve_rate,
        "difficulty_model_confidence": question.difficulty_model_confidence,
        "difficulty_review_status": question.difficulty_review_status or "",
        "difficulty_review_reason": question.difficulty_review_reason or "",
        "difficulty_candidate_solve_rate": question.difficulty_candidate_solve_rate,
        "difficulty_candidate_level": question.difficulty_candidate_level or "",
    }
    db.add(AnnotationReviewEvent(
        batch_id=batch.id, question_id=question.id, action="difficulty_snapshot",
        payload_json=json.dumps(difficulty_before, ensure_ascii=False),
    ))
    difficulty_valid = solve_rate is not None and bool(difficulty_level)
    if not difficulty_valid:
        field_reasons["difficulty"].append("expected_solve_rate_invalid")
    if difficulty_confidence >= 0.6 and difficulty_valid:
        question.expected_solve_rate = solve_rate
        question.difficulty = difficulty_level
        question.difficulty_review_status = "confirmed"
        question.difficulty_review_reason = ""
        question.difficulty_candidate_solve_rate = None
        question.difficulty_candidate_level = ""
        question.difficulty_model_confidence = difficulty_confidence
    else:
        question.difficulty_review_status = "reviewing"
        question.difficulty_review_reason = str(output.get("reason") or "难度置信度低于 0.6")
        question.difficulty_candidate_solve_rate = solve_rate
        question.difficulty_candidate_level = difficulty_level or ""
        question.difficulty_model_confidence = confidence["difficulty"]
        db.add(AnnotationReviewEvent(
            batch_id=batch.id, question_id=question.id, action="difficulty_low_confidence",
            payload_json=json.dumps({
                "confidence": confidence["difficulty"], "candidate_solve_rate": solve_rate,
                "candidate_level": difficulty_level or "", "current_level": difficulty_before["difficulty"],
                "reason": question.difficulty_review_reason, "model": model_name,
                "retry": False, "source_event_id": source_event_id,
            }, ensure_ascii=False),
        ))

    if shanghai_status in {"needs_supplement", "out_of_scope"}:
        db.add(AnnotationReviewEvent(
            batch_id=batch.id, question_id=question.id, action="curriculum_" + shanghai_status,
            payload_json=json.dumps({
                "confidence": confidence["shanghai"], "reason": str(output.get("reason") or ""),
                "evidence": shanghai_evidence, "model": model_name,
                "retry": False, "source_event_id": source_event_id,
            }, ensure_ascii=False),
        ))

    validation_reasons = {key: list(dict.fromkeys(values)) for key, values in field_reasons.items() if values}
    votes["field_reasons"] = validation_reasons
    # Refresh the JSON on rows after field-specific evidence checks have run.
    for label in db.query(QuestionK12Label).filter_by(batch_id=batch.id, question_id=question.id).all():
        label.model_votes_json = json.dumps(votes, ensure_ascii=False)
    for placement in db.query(QuestionShanghaiPlacement).filter_by(batch_id=batch.id, question_id=question.id).all():
        placement.model_votes_json = json.dumps(votes, ensure_ascii=False)
    if validation_reasons:
        db.add(AnnotationReviewEvent(
            batch_id=batch.id, question_id=question.id, action="low_confidence",
            payload_json=json.dumps({
                "confidence": confidence, "reason": ";".join(
                    f"{field}:{','.join(reasons)}" for field, reasons in validation_reasons.items()
                ),
                "field_reasons": validation_reasons, "model": model_name, "output": output,
                "question_sha256": votes["question_sha256"], "saved_output_replay": replayed_saved_output,
                "source_event_id": source_event_id, "retry": False,
            }, ensure_ascii=False),
        ))
    db.commit()

    unresolved = bool(validation_reasons) or k12_rows_reviewing or shanghai_rows_reviewing or (
        question.difficulty_review_status != "confirmed"
    ) or shanghai_status != "matched"
    return {
        "status": "reviewing" if unresolved else "confirmed",
        "question_id": question.id,
        "confidence": {key: round(value, 3) for key, value in effective_confidence.items()},
        "difficulty": {"solve_rate": solve_rate, "level": difficulty_level, "status": question.difficulty_review_status},
        "selected": _selection_signature({
            **output, "supporting_concept_ids": support_ids, "skill_ids": skill_ids_valid,
        }),
        "model": model_name,
        "needs_review": unresolved,
        "saved_output_replay": replayed_saved_output,
    }


def annotate_batch_questions(db: Session, batch: AnnotationBatch, question_ids: list[int]) -> dict[str, Any]:
    outcomes = []
    for question_id in question_ids:
        question = db.query(Question).filter_by(id=int(question_id)).first()
        if not question:
            outcomes.append({"question_id": question_id, "status": "failed", "reason": "题目不存在"})
            continue
        try:
            outcomes.append(annotate_question(db, question, batch))
        except Exception as exc:
            db.rollback()
            outcomes.append({"question_id": question.id, "status": "failed", "reason": type(exc).__name__})
    counts = Counter(item["status"] for item in outcomes)
    batch.stats_json = json.dumps({"requested": len(question_ids), "counts": dict(counts), "outcomes": outcomes}, ensure_ascii=False)
    batch.status = "reviewing" if counts.get("reviewing") or counts.get("failed") else "completed"
    db.commit()
    return {"batch_id": batch.id, "counts": dict(counts), "outcomes": outcomes}
