"""Learning diagnosis snapshots built from MathBank's existing student records."""

from __future__ import annotations

import datetime as dt
import json
import os
import re
from typing import Any

from mathbank.ai_http import post_chat_completion
from mathbank.ai_json import parse_ai_json
from mathbank.ai_providers import (
    apply_bailian_thinking_policy,
    inject_reasoning_effort,
    resolve_text_provider,
)


ABILITY_DIMENSIONS = [
    ("concept_understanding", "概念理解"),
    ("reading_translation", "审题转译"),
    ("calculation_execution", "运算执行"),
    ("method_selection", "方法选择"),
    ("logical_expression", "逻辑表达"),
    ("checking_correction", "检查纠错"),
]


def _safe_array(value: Any) -> list:
    return value if isinstance(value, list) else []


def _json_object(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    if not isinstance(value, str):
        return {}
    try:
        parsed = json.loads(value or "{}")
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _percent(numerator: int | float, denominator: int | float) -> float | None:
    return round(float(numerator) / float(denominator) * 100, 1) if denominator else None


def _merge_counts(*groups: list[dict]) -> dict[str, int]:
    merged: dict[str, int] = {}
    for group in groups:
        for item in group:
            if not isinstance(item, dict):
                continue
            label = str(item.get("label") or "待确认知识点").strip()
            try:
                value = max(0, int(item.get("value") or 0))
            except (TypeError, ValueError):
                value = 0
            merged[label] = merged.get(label, 0) + value
    return merged


def _label_set(values: list) -> list[str]:
    output = []
    for item in values:
        if isinstance(item, dict):
            label = item.get("path") or item.get("point_path") or item.get("name") or item.get("original_tag")
        else:
            label = item
        label = str(label or "").strip()
        parts = re.split(r"\s*(?:>|→|／|/|｜)\s*", label)
        if len(parts) > 1:
            label = parts[-1].strip()
        if label and label not in output:
            output.append(label)
    return output


def _future_lessons(lessons: list[dict], focus: list[str], weak_types: list[str]) -> list[dict]:
    forecasts = [item for item in lessons if isinstance(item, dict) and item.get("is_forecast")]
    forecasts.sort(key=lambda item: (int(item.get("plan_slot") or item.get("lesson_number") or 99), str(item.get("lesson_date") or "")))
    planned = []
    for item in forecasts[:3]:
        topic = str(item.get("planned") or item.get("actual") or "").strip()
        if not topic:
            continue
        points = _label_set(item.get("lesson_focus_knowledge_points", [])) or _label_set(item.get("knowledge_points", []))
        if topic and points and any(word in topic for word in ("复盘", "复测", "巩固", "变式", "训练", "阶段诊断", "方法选择", "模块")):
            topic = points[0]
        topic = re.sub(r"^第?[一二三四五六七八九十0-9]+节[：:、\s]*", "", topic).strip()
        planned.append({
            "lesson": len(planned) + 1,
            "topic": topic,
            "knowledge_points": points or focus[:2],
            "question_types": _label_set(item.get("weak_question_types", [])) or weak_types[:2],
            "source": "复用模块五课后反馈生成的后续课程计划",
            "acceptance": "通过本节课堂练习与课后反馈确认掌握情况。",
        })
    seed_topics = list(focus) + [
        "二次函数的图象与性质", "相似三角形", "锐角三角比", "解直角三角形",
        "投影与视图", "圆的基本性质", "直线与圆的位置关系",
    ]
    for topic in seed_topics:
        if len(planned) >= 3:
            break
        if any(item.get("topic") == topic for item in planned):
            continue
        planned.append({
            "lesson": len(planned) + 1,
            "topic": topic,
            "knowledge_points": [topic],
            "question_types": weak_types[:2],
            "source": "结合现有学情及上海市初中数学教材顺序安排",
            "acceptance": "能说明本节知识的关键关系，并完成对应基础应用。",
        })
    quadratic = any("二次函数" in point for point in focus) or any("二次函数" in str(item.get("planned") or item.get("actual") or "") for item in forecasts[:3])
    similar = any("相似" in point for point in focus)
    if quadratic:
        curriculum = [
            ("二次函数的图象与性质", "二次函数图象开口、对称轴、顶点与增减性"),
            ("确定二次函数的表达式", "待定系数法与顶点式、一般式的选择"),
            ("二次函数与一元二次方程", "抛物线与坐标轴交点及方程根的联系"),
            ("二次函数的简单应用", "最值问题与实际情境建模"),
            ("成比例的线段", "比例线段与相似三角形的基础关系"),
            ("相似三角形", "相似三角形的判定与性质"),
            ("相似多边形", "相似多边形的对应关系与周长、面积比"),
            ("位似多边形", "位似中心、位似比与图形变换"),
            ("三角初步", "锐角三角比与直角三角形求解"),
        ]
    elif similar:
        curriculum = [
            ("成比例的线段", "比例线段与比例性质"), ("相似三角形", "相似三角形的判定与性质"),
            ("相似多边形", "相似多边形的对应关系与面积比"), ("位似多边形", "位似中心与位似比"),
            ("锐角三角比", "正弦、余弦、正切的意义"), ("解直角三角形", "用三角比解决实际测量问题"),
            ("投影", "中心投影与平行投影"), ("三视图", "主视图、俯视图与左视图"),
        ]
    else:
        curriculum = [(point, point) for point in focus]
        curriculum += [
            ("相似三角形", "相似三角形的判定与性质"), ("成比例的线段", "比例线段与相似关系"),
            ("锐角三角比", "正弦、余弦、正切的意义"), ("解直角三角形", "用三角比解决实际问题"),
            ("投影与视图", "投影及三视图的识别"),
        ]
    used = {re.sub(r"\s+", "", str(item.get("topic") or "")) for item in planned}
    used_points = {re.sub(r"\s+", "", point) for item in planned for point in item.get("knowledge_points", [])}
    for topic, point in curriculum:
        if len(planned) >= 10:
            break
        key = re.sub(r"\s+", "", topic)
        overlaps_existing = any(
            key in old or old in key
            for old in used | used_points
            if old and not ("相似三角形" in key and ("二次函数" in old or "综合" in old))
        )
        if quadratic and "确定二次函数的表达式" in topic and any("解析式" in old or "待定系数" in old for old in used | used_points):
            overlaps_existing = True
        if quadratic and "二次函数的简单应用" in topic and any("实际问题与二次函数" in old for old in used | used_points):
            overlaps_existing = True
        if overlaps_existing:
            continue
        used.add(key)
        planned.append({
            "lesson": len(planned) + 1,
            "topic": topic,
            "knowledge_points": [point],
            "question_types": weak_types[:2],
            "source": "结合上海市初中数学教材九年级上册第27—30章顺序安排",
            "acceptance": "能独立说明本节知识的关键关系，并完成对应基础应用。",
        })
    later_topics = [
        ("圆的基本性质", "圆周角与圆心角的关系"),
        ("直线与圆的位置关系", "切线判定与性质"),
        ("圆与多边形", "圆内接四边形与综合性质"),
        ("抽样与数据分析", "样本与总体及数据特征"),
        ("概率初步", "随机事件及概率计算"),
    ]
    for topic, point in later_topics:
        if len(planned) >= 10:
            break
        if any(item.get("topic") == topic for item in planned):
            continue
        planned.append({"lesson": len(planned) + 1, "topic": topic, "knowledge_points": [point], "question_types": weak_types[:2], "source": "结合上海市初中数学教材后续章节", "acceptance": "能说明知识关系并完成对应基础应用。"})
    return planned[:10]


def _feedback_summary_lines(feedback: list[dict]) -> list[str]:
    lines = []
    total = len(feedback)
    for index, item in enumerate(feedback):
        text = str(item.get("classroom_observation") or item.get("learning_status") or "").strip()
        if not text:
            continue
        text = re.sub(r"^(?:本节课|课堂上观察到[：:]?\s*)", "", text).strip()
        text = re.sub(r"^(?:本节|这节课)(?:中|里|上)?[，,：:]?\s*", "", text).strip()
        raw_date = str(item.get("lesson_date") or "")
        match = re.search(r"-(\d{2})$", raw_date)
        day = f"{int(match.group(1))}号" if match else ""
        topic = str(item.get("course_topic") or "课程重点").strip().rstrip("。；;，,")
        lesson_no = max(1, total - len(feedback) + index + 1)
        lines.append(f"{day}第{lesson_no}次课上，重点要掌握的是{topic}。{text}")
    return lines


def ability_evidence_rows(report: dict) -> list[dict]:
    """Attach countable, traceable observations to abilities marked for attention."""
    rows = []
    cases = [item for item in report.get("evidence_cases", []) if isinstance(item, dict) and item.get("status") != "已掌握"]
    feedback = [item for item in report.get("course_feedback", []) if isinstance(item, dict)]
    for ability in report.get("abilities", []):
        if not isinstance(ability, dict) or ability.get("level") != "需关注":
            continue
        key = str(ability.get("key") or "")
        linked = [item for item in cases if item.get("ability_key") == key]
        if linked:
            dates = sorted({str(item.get("last_wrong_date")) for item in linked if item.get("last_wrong_date")})
            labels = []
            for item in linked:
                for label in item.get("knowledge_points", []):
                    leaf = str(label).split("/")[-1].split("／")[-1].split("→")[-1].strip()
                    if leaf and leaf not in {"其他问题", "图形问题"} and leaf not in labels:
                        labels.append(leaf)
            date_text = dates[-1][5:].replace("-", "月") + "日" if dates else "近期"
            detail = f"{date_text}有 {len(linked)} 道关联待复测错题"
            if labels:
                detail += f"，涉及{'、'.join(labels[:2])}"
            rows.append({"key": key, "label": ability.get("label") or key, "text": detail + "。", "count": len(linked)})
            continue
        if key == "calculation_execution":
            notes = [item for item in feedback if re.search(r"计算|移项|运算|符号", " ".join(str(item.get(field) or "") for field in ("learning_status", "classroom_observation", "parent_feedback")))]
            if notes:
                date = str(notes[-1].get("lesson_date") or "")
                date_text = date[5:].replace("-", "月") + "日" if len(date) >= 10 else "近期"
                rows.append({"key": key, "label": ability.get("label") or key, "text": f"{date_text}的 {len(notes)} 条课程记录提及计算或移项易错。", "count": len(notes)})
    return rows


def decorate_diagnosis_report(report: dict) -> dict:
    report["ability_evidence_rows"] = ability_evidence_rows(report)
    supported = {item["key"] for item in report["ability_evidence_rows"]}
    report["display_abilities"] = [
        {**item, "level": "样本不足" if item.get("level") == "需关注" and item.get("key") not in supported else item.get("level")}
        for item in report.get("abilities", []) if isinstance(item, dict)
    ]
    parent_text = str(report.get("parent_message") or "")
    kept_sentences = [
        sentence for sentence in re.split(r"(?<=[。！？!?])", parent_text)
        if sentence.strip() and not re.search(r"课堂|课后反馈|课程记录|上课|本节课|授课|课堂表现", sentence)
    ]
    report["parent_message_display"] = "".join(kept_sentences).strip() or _fallback_messages(
        str((report.get("student") or {}).get("name") or "孩子"),
        report.get("overview") or {},
        report.get("current_weak_points") or report.get("historical_weak_points") or [],
        report.get("strengths") or [],
    )[0]
    if not report.get("mastered_point_rows"):
        cases = [item for item in report.get("evidence_cases", []) if isinstance(item, dict) and item.get("status") == "已掌握"]
        rows = []
        for name in report.get("mastered_knowledge_points", []):
            matching = [item for item in cases if name in item.get("knowledge_points", [])]
            first_dates = [str(item.get("first_wrong_date"))[:10] for item in matching if item.get("first_wrong_date")]
            mastered_dates = [str(item.get("mastered_at"))[:10] for item in matching if item.get("mastered_at")]
            rows.append({"name": name, "first_wrong_date": min(first_dates) if first_dates else "", "mastered_at": max(mastered_dates) if mastered_dates else "", "wrong_count": sum(int(item.get("wrong_count") or 0) for item in matching) if matching else None})
        report["mastered_point_rows"] = rows
    return report


def _fallback_messages(name: str, overview: dict, focus: list[str], strengths: list[str]) -> tuple[str, str]:
    accuracy = "暂无足够作答记录"
    if overview.get("first_attempt_rate") is not None:
        accuracy = f"首次作答正确率为 {overview['first_attempt_rate']}%"
    focus_text = "、".join(focus[:3]) if focus else "暂未观察到反复出现的薄弱知识点"
    strength_text = "、".join(strengths[:2]) if strengths else "按计划完成练习并留下了可供分析的学习记录"
    if not overview.get("question_count") and not overview.get("lesson_count") and not overview.get("submission_count"):
        return (
            f"{name}的学习档案已建立。接下来我们会结合每一次作答和订正，逐步找到已经掌握的内容与下一步重点。家长可以先鼓励孩子保持订正习惯，不必急着增加题量。",
            f"{name}，现在还在积累学习记录。每完成一次练习、认真订正一道错题，我们就能更清楚地找到你的进步和下一步目标；先把每道错题弄懂，就是很好的开始。",
        )
    question_text = (
        f"近期有 {overview.get('question_count', 0)} 道在线练习题记录，{accuracy}。"
        if overview.get("question_count")
        else f"目前还没有足够的在线首答记录计算正确率，学生档案已保存 {overview.get('submission_count', 0)} 次练习/作业记录。"
    )
    return (
        f"{name}{question_text}目前可以肯定的基础包括：{strength_text}；接下来建议优先关注 {focus_text}。后续会继续用复测确认变化。家长可每周选一道错题，请孩子讲清题目条件和关键方法，用交流代替额外加题。",
        f"{name}，你已经留下了 {overview.get('submission_count', 0)} 次练习/作业档案和 {overview.get('question_count', 0)} 道在线作答记录，这些都是进步的起点。你可以继续保持{strength_text}，再和老师一起把 {focus_text} 拆成一小步一小步来练；每次订正后能自己讲清方法，就是实实在在的进步。",
    )


def _run_ai_summary(report: dict) -> tuple[str, str, list[dict] | None, list[dict], list[dict], str]:
    try:
        provider = resolve_text_provider("deepseek-v4-pro")
        if not provider.api_key or not provider.api_base:
            return report["parent_message"], report["student_message"], None, [], [], "rules"
        evidence = [
            {
                "case_index": index,
                "question": item.get("question", ""),
                "knowledge_points": item.get("knowledge_points", []),
                "question_type": item.get("question_type", ""),
                "wrong_count": item.get("wrong_count", 0),
                "correct_answer": item.get("answer", ""),
                "student_answer": item.get("student_answer", ""),
                "explanation": item.get("explanation", ""),
                "dates": [item.get("first_wrong_date", ""), item.get("last_wrong_date", "")],
                "source": item.get("source", ""),
            }
            for index, item in enumerate(report["evidence_cases"][:10])
        ]
        payload = {
            "model": provider.model_name,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "你是初中数学学习诊断助手。只根据输入证据写结论；不能编造答题过程、能力缺陷、课堂表现或进步。"
                        "若没有保存学生具体答案或演算过程，不得推断具体错因或能力缺陷；家长寄语只谈已掌握知识点、近期作答表现与下一步练习，不引用课堂反馈、课程日期或课堂表现，也不提数据边界或证据不足。学生寄语可结合已学知识点给出鼓励。"
                        "家长版使用老师口吻，客观、具体、安定情绪并肯定进步；学生版贴合已学内容，给出可行动的小目标，鼓励但不空泛。"
                        "六维能力只在证据明确时归纳，否则写样本不足。"
                        "针对每个优先巩固知识点及有证据支持的需关注能力，分别写有区别、可执行且紧贴该知识点或能力的建议；禁止多行套用同一句模板。"
                        "家长寄语也必须结合当前学生的具体掌握与待巩固知识点重新撰写。只返回 JSON。"
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps({
                        "student": report["student"],
                        "overview": report["overview"],
                        "strengths": report["strengths"],
                        "focus_points": report["current_weak_points"],
                        "historical_points": report["historical_weak_points"],
                        "priority_weak_points": report.get("priority_weak_points", []),
                        "mastered_point_rows": report.get("mastered_point_rows", []),
                        "evidence": evidence,
                        "course_feedback": report["course_feedback"],
                        "dimensions": [{"key": key, "name": label} for key, label in ABILITY_DIMENSIONS],
                        "required_json": {
                            "parent_message": "家长版阶段反馈，2-4句；先肯定具体进步，再说明支持重点，并给出一项轻量的家庭配合方法",
                            "student_message": "学生版鼓励和下一步，2-4句；说明已经做到的事、下一步具体行动和可达成的小目标",
                            "abilities": [{"key": "dimension key", "level": "优势/需关注/样本不足", "reason": "证据依据"}],
                            "improvement_methods": ["与对应错题证据关联的可执行改进方法"],
                            "point_advice": [{"name": "priority_weak_points 中的知识点名称", "method": "针对这一知识点独有的具体练习建议，避免与其他行雷同"}],
                            "ability_advice": [{"key": "需关注能力的 dimension key", "method": "依据错题或课程记录，给出该能力独有的具体改进动作"}],
                            "case_analyses": [
                                {"case_index": "引用 evidence 中的 case_index", "error_reason": "仅在题目、学生答案或批改记录能够支持时填写；否则说明现有记录不足以判断", "ability_key": "六维能力 key 或空字符串", "improvement_method": "针对该题的一步训练动作"}
                            ],
                        },
                    }, ensure_ascii=False),
                },
            ],
            "temperature": 0.15,
            "max_tokens": 2600,
            "response_format": {"type": "json_object"},
        }
        payload = inject_reasoning_effort(payload, provider.reasoning_effort)
        payload = apply_bailian_thinking_policy(
            payload, provider_code=provider.provider_code, model_name=provider.model_name, task="parse"
        )
        if provider.provider_code == "deepseek":
            payload["thinking"] = {"type": "disabled"}
        response = post_chat_completion(provider, payload, timeout=120, provider_name=provider.credential_label)
        choices = response.json().get("choices") or []
        message = choices[0].get("message") if choices and isinstance(choices[0], dict) else None
        raw_text = message.get("content") if isinstance(message, dict) else None
        if not isinstance(raw_text, str) or not raw_text.strip():
            raise ValueError("empty response")
        result = parse_ai_json(raw_text)
        if not isinstance(result, dict):
            raise ValueError("invalid response")
        parent = str(result.get("parent_message") or report["parent_message"]).strip()[:1600]
        student = str(result.get("student_message") or report["student_message"]).strip()[:1600]
        abilities = result.get("abilities") if isinstance(result.get("abilities"), list) else None
        methods = result.get("improvement_methods") if isinstance(result.get("improvement_methods"), list) else []
        report["improvement_methods"] = [str(item).strip()[:500] for item in methods[:8] if str(item).strip()]
        valid_points = {str(item.get("name") or "") for item in report.get("priority_weak_points", []) if isinstance(item, dict)}
        report["point_advice"] = [
            {"name": str(item.get("name") or ""), "method": str(item.get("method") or "").strip()[:350]}
            for item in _safe_array(result.get("point_advice")) if isinstance(item, dict)
            and str(item.get("name") or "") in valid_points and str(item.get("method") or "").strip()
        ]
        valid_abilities = {key for key, _ in ABILITY_DIMENSIONS}
        report["ability_advice"] = [
            {"key": str(item.get("key") or ""), "method": str(item.get("method") or "").strip()[:350]}
            for item in _safe_array(result.get("ability_advice")) if isinstance(item, dict)
            and str(item.get("key") or "") in valid_abilities and str(item.get("method") or "").strip()
        ]
        case_analyses = result.get("case_analyses") if isinstance(result.get("case_analyses"), list) else []
        return parent, student, abilities, report["improvement_methods"], case_analyses, "ai"
    except Exception as error:  # Keep report generation usable when an AI provider is unavailable.
        print(f"[学情诊断] AI归因失败，使用现有记录生成保守版报告：{type(error).__name__}")
        return report["parent_message"], report["student_message"], None, [], [], "rules"


def build_diagnosis_report(
    *,
    student,
    analytics: dict,
    student_summary: dict,
    lessons: list[dict],
    weak_question_types: list[dict],
    feedback_records: list[dict],
    question_type_labels: dict[str, str],
    submitted_answers: dict[str, str],
    homework_wrong_entries: list[dict] | None,
    previous_report: dict | None,
) -> dict:
    historical_counts = analytics.get("historical_knowledge_error_counts_all") or analytics.get("historical_knowledge_error_counts") or []
    daily_counts = analytics.get("daily_knowledge_error_counts") or []
    history_by_point = _merge_counts(historical_counts)
    current_by_point = _merge_counts(daily_counts)
    active_weak = _label_set(student_summary.get("confirmed_weak_points", []))
    active_k12 = _label_set(student_summary.get("confirmed_k12_weak_points", []))
    active_weak.extend(item for item in active_k12 if item not in active_weak)
    mastered_questions = _safe_array(analytics.get("mastered_questions"))
    active_questions = _safe_array(analytics.get("wrong_questions"))
    mastered_by_point: dict[str, int] = {}
    wrong_by_point: dict[str, int] = {}
    question_type_stats: dict[str, dict] = {}
    active_question_points: dict[str, set[str]] = {}
    point_error_dates: dict[str, dict[str, int]] = {}
    for row in mastered_questions:
        question = row.get("question") if isinstance(row, dict) else {}
        for point in _label_set(question.get("knowledge_points", [])):
            mastered_by_point[point] = mastered_by_point.get(point, 0) + 1
    for row in active_questions:
        question = row.get("question") if isinstance(row, dict) else {}
        for point in _label_set(question.get("knowledge_points", [])):
            wrong_by_point[point] = wrong_by_point.get(point, 0) + 1
            active_question_points.setdefault(point, set()).add(str(row.get("wrong_key") or row.get("question_id") or id(row)))

    game_evidence_keys = set()
    for row in [*active_questions, *mastered_questions]:
        question = row.get("question") if isinstance(row, dict) and isinstance(row.get("question"), dict) else {}
        question_id = str(question.get("source_question_id") or "")
        wrong_date = str(row.get("last_wrong_date") or row.get("mastered_at") or "")
        if question_id and wrong_date:
            game_evidence_keys.add((question_id, wrong_date))

    homework_evidence = []
    for entry in homework_wrong_entries or []:
        if not isinstance(entry, dict):
            continue
        points = _label_set(entry.get("knowledge_points") or entry.get("tags") or [])
        question_id = str(entry.get("question_id") or "")
        entry_date = str(entry.get("date") or "")
        if question_id and entry_date and (question_id, entry_date) in game_evidence_keys:
            continue
        wrong_key = str(entry.get("wrong_key") or f"homework:{question_id}:{entry.get('submission_id', '')}:{entry.get('entry_id', '')}")
        wrong_count = max(1, int(entry.get("wrong_count") or 1))
        for point in points:
            history_by_point[point] = history_by_point.get(point, 0) + wrong_count
            wrong_by_point[point] = wrong_by_point.get(point, 0) + 1
            active_question_points.setdefault(point, set()).add(wrong_key)
            if entry_date:
                point_error_dates.setdefault(point, {})[entry_date] = point_error_dates.setdefault(point, {}).get(entry_date, 0) + 1
        question_type = str(entry.get("question_type") or "")
        if question_type:
            stat = question_type_stats.setdefault(question_type, {"name": question_type, "feedback_lessons": 0, "last_seen": "", "wrong_question_count": 0})
            stat["wrong_question_count"] += 1
        homework_evidence.append({
            "wrong_key": wrong_key,
            "question_id": question_id,
            "question": entry.get("question") or "题目内容未保留",
            "knowledge_points": points,
            "question_type": question_type,
            "wrong_count": wrong_count,
            "first_wrong_date": entry_date,
            "last_wrong_date": entry_date,
            "student_answer": entry.get("student_answer") or "",
            "answer": entry.get("answer") or "",
            "explanation": entry.get("explanation") or "",
            "status": "待复测",
            "source": f"{entry.get('source') or '学生作业档案'} · {entry_date or '日期未知'}",
            "error_reason": "作业错题档案没有保存学生的具体作答，暂不能判断错误原因。",
            "ability_key": "",
            "improvement_method": "先独立重做并写出关键步骤；订正后用一道同知识点、同题型的变式题复测。",
        })

    all_points = set(history_by_point) | set(current_by_point) | set(active_weak) | set(mastered_by_point) | set(wrong_by_point)
    knowledge_points = []
    for label in sorted(all_points):
        current_errors = current_by_point.get(label, 0)
        history_errors = history_by_point.get(label, 0)
        if current_errors or label in active_weak:
            status = "当前薄弱"
        elif mastered_by_point.get(label) and wrong_by_point.get(label):
            status = "正在掌握"
        elif mastered_by_point.get(label) and not active_question_points.get(label):
            status = "已掌握"
        elif mastered_by_point.get(label):
            status = "正在掌握"
        elif history_errors or wrong_by_point.get(label):
            status = "历史薄弱（待复测）"
        else:
            status = "观察中"
        knowledge_points.append({
            "name": label,
            "status": status,
            "today_error_count": current_errors,
            "historical_error_count": history_errors,
            "active_wrong_count": wrong_by_point.get(label, 0),
            "mastered_question_count": mastered_by_point.get(label, 0),
        })
    current_weak_points = [item["name"] for item in knowledge_points if item["status"] == "当前薄弱"]
    historical_weak_points = [item["name"] for item in knowledge_points if item["status"] == "历史薄弱（待复测）"]
    mastered_points = [item["name"] for item in knowledge_points if item["status"] == "已掌握"]
    in_progress_points = [item["name"] for item in knowledge_points if item["status"] == "正在掌握"]
    focus_points = current_weak_points or historical_weak_points
    mastered_point_rows = []
    for point in mastered_points:
        matched = [row for row in mastered_questions if point in _label_set((row.get("question") or {}).get("knowledge_points", []))]
        first_dates = [str(row.get("first_wrong_date"))[:10] for row in matched if row.get("first_wrong_date")]
        mastered_dates = [str(row.get("mastered_at"))[:10] for row in matched if row.get("mastered_at")]
        mastered_point_rows.append({
            "name": point,
            "first_wrong_date": min(first_dates) if first_dates else "",
            "mastered_at": max(mastered_dates) if mastered_dates else "",
            "wrong_count": sum(max(0, int(row.get("wrong_count") or 0)) for row in matched),
            "mastered_question_count": len(matched),
        })

    trend = _safe_array(analytics.get("trend"))
    trend_total = sum(max(0, int(item.get("total") or 0)) for item in trend if isinstance(item, dict))
    trend_correct = sum(max(0, int(item.get("correct") or 0)) for item in trend if isinstance(item, dict))
    first_attempt_rate = _percent(trend_correct, trend_total)
    latest_rate = trend[-1].get("rate") if trend and isinstance(trend[-1], dict) else None
    previous_overview = (previous_report or {}).get("overview") if isinstance(previous_report, dict) else {}
    previous_rate = previous_overview.get("latest_first_attempt_rate") if isinstance(previous_overview, dict) else None
    rate_change = round(float(latest_rate) - float(previous_rate), 1) if latest_rate is not None and previous_rate is not None else None

    submissions = _safe_array(student_summary.get("submissions"))
    completed_lessons = [item for item in lessons if isinstance(item, dict) and not item.get("is_forecast")]
    strengths = []
    if first_attempt_rate is not None and first_attempt_rate >= 75:
        strengths.append(f"阶段首次作答正确率达到 {first_attempt_rate}%")
    if mastered_points:
        strengths.append("部分历史错题已连续复测正确：" + "、".join(mastered_points[:3]))
    if completed_lessons:
        strengths.append(f"已有 {len(completed_lessons)} 节课程反馈记录，学习过程可以持续跟踪")
    if submissions:
        strengths.append(f"学生档案已积累 {len(submissions)} 次练习记录")

    for item in weak_question_types:
        if not isinstance(item, dict):
            continue
        label = str(item.get("name") or "").strip()
        if label:
            stat = question_type_stats.setdefault(label, {
                "name": label,
                "feedback_lessons": 0,
                "last_seen": "",
                "wrong_question_count": 0,
            })
            stat["feedback_lessons"] += int(item.get("count") or 0)
            stat["last_seen"] = max(str(stat.get("last_seen") or ""), str(item.get("last_seen") or ""))
    evidence_cases = []
    for row in active_questions:
        question = row.get("question") if isinstance(row, dict) and isinstance(row.get("question"), dict) else {}
        source_id = str(question.get("source_question_id") or "")
        raw_type = str(question.get("question_type") or "")
        question_type = question_type_labels.get(raw_type, raw_type)
        if question_type:
            stat = question_type_stats.setdefault(question_type, {"name": question_type, "feedback_lessons": 0, "last_seen": "", "wrong_question_count": 0})
            stat["wrong_question_count"] += 1
        if len(evidence_cases) >= 30:
            continue
        last_wrong_date = str(row.get("last_wrong_date") or "")
        for point in _label_set(question.get("knowledge_points", [])):
            if last_wrong_date:
                point_error_dates.setdefault(point, {})[last_wrong_date] = point_error_dates.setdefault(point, {}).get(last_wrong_date, 0) + 1
        evidence_cases.append({
            "wrong_key": row.get("wrong_key", ""),
            "question_id": source_id,
            "question": question.get("content") or "题目快照不可用",
            "knowledge_points": _label_set(question.get("knowledge_points", [])),
            "question_type": question_type,
            "wrong_count": int(row.get("wrong_count") or 1),
            "first_wrong_date": row.get("first_wrong_date") or "",
            "last_wrong_date": last_wrong_date,
            "student_answer": submitted_answers.get(source_id, ""),
            "answer": question.get("answer") or "",
            "explanation": question.get("explanation") or "",
            "status": "待复测",
            "source": "模块五首次作答错题",
            "error_reason": "学生具体作答未保留，暂不能判断错因或能力关联。" if not submitted_answers.get(source_id, "") else "",
            "ability_key": "",
            "improvement_method": "先说出题目所给条件和目标，再写第一步；订正后用一题同类变式复测。",
        })
    evidence_cases.sort(key=lambda item: (item.get("last_wrong_date") or "", item.get("wrong_count") or 0), reverse=True)
    evidence_cases.extend(homework_evidence)
    for row in mastered_questions[:20]:
        question = row.get("question") if isinstance(row.get("question"), dict) else {}
        evidence_cases.append({
            "wrong_key": row.get("wrong_key", ""),
            "question_id": str(question.get("source_question_id") or ""),
            "question": question.get("content") or "题目快照不可用",
            "knowledge_points": _label_set(question.get("knowledge_points", [])),
            "question_type": question_type_labels.get(str(question.get("question_type") or ""), str(question.get("question_type") or "")),
            "wrong_count": int(row.get("wrong_count") or 1),
            "first_wrong_date": row.get("first_wrong_date") or "",
            "last_wrong_date": row.get("last_wrong_date") or "",
        "student_answer": "",
            "answer": question.get("answer") or "",
            "explanation": question.get("explanation") or "",
            "status": "已掌握",
            "source": "模块五错题掌握记录",
            "error_reason": "该题最近两次首次作答均正确，当前证据支持这道题已掌握。",
            "ability_key": "",
            "mastered_at": row.get("mastered_at") or "",
            "improvement_method": "继续保持独立作答；阶段复测时再确认迁移到新题型的情况。",
        })
    evidence_cases.sort(key=lambda item: (item.get("last_wrong_date") or item.get("mastered_at") or "", item.get("wrong_count") or 0), reverse=True)

    public_feedback = []
    for item in feedback_records:
        if not isinstance(item, dict) or item.get("status") != "completed":
            continue
        structured = item.get("structured") if isinstance(item.get("structured"), dict) else {}
        public_feedback.append({
            "lesson_date": item.get("lesson_date") or "",
            "course_topic": str(structured.get("course_topic") or ""),
            "learning_status": str(structured.get("learning_status") or ""),
            "classroom_observation": str(structured.get("classroom_performance") or ""),
            "parent_feedback": str(structured.get("parent_feedback") or ""),
            "lesson_focus_knowledge_points": _label_set(structured.get("lesson_focus_knowledge_points", [])),
            "weak_question_types": _label_set(structured.get("weak_question_types", [])),
            "homework": str(structured.get("homework") or ""),
        })
    public_feedback.sort(key=lambda item: item["lesson_date"])
    public_feedback = public_feedback[-12:]

    overview = {
        "question_count": trend_total,
        "correct_count": trend_correct,
        "first_attempt_rate": first_attempt_rate,
        "latest_first_attempt_rate": latest_rate,
        "first_attempt_rate_change": rate_change,
        "history_day_count": len(trend),
        "submission_count": len(submissions),
        "lesson_count": len(completed_lessons),
        "active_wrong_question_count": len(active_questions) + len(homework_evidence),
        "mastered_wrong_question_count": len(mastered_questions),
    }
    priority_weak_points = []
    for item in sorted((point for point in knowledge_points if point["status"] in {"当前薄弱", "历史薄弱（待复测）", "正在掌握"}), key=lambda point: (-point["active_wrong_count"], -point["historical_error_count"], point["name"]))[:5]:
        dates = point_error_dates.get(item["name"], {})
        priority_weak_points.append({
            **item,
            "error_dates": [{"date": date, "count": count} for date, count in sorted(dates.items())[-8:]],
            "date_count_text": " · ".join(f"{date} 错 {count} 次" for date, count in sorted(dates.items())[-8:]),
        })
    parent_message, student_message = _fallback_messages(student.name, overview, focus_points, strengths)
    report = {
        "student": {"id": student.id, "name": student.name, "grade": student.grade or "", "class_name": student.class_name or ""},
        "generated_at": dt.datetime.now().astimezone().isoformat(),
        "overview": overview,
        "first_attempt_trend": [
            {"date": str(item.get("date") or ""), "rate": item.get("rate"), "correct": item.get("correct", 0), "total": item.get("total", 0)}
            for item in trend[-14:] if isinstance(item, dict)
        ],
        "strengths": strengths,
        "current_weak_points": current_weak_points,
        "historical_weak_points": historical_weak_points,
        "mastered_knowledge_points": mastered_points,
        "mastered_point_rows": mastered_point_rows,
        "in_progress_knowledge_points": in_progress_points,
        "knowledge_points": knowledge_points,
        "priority_weak_points": priority_weak_points,
        "question_types": sorted(question_type_stats.values(), key=lambda item: (-item["wrong_question_count"], -item["feedback_lessons"], item["name"])),
        "weak_topics": [
            {"name": name, "method": "回到这一知识点的基础例题，先独立说出条件与目标，再完成一道同类题并讲清关键步骤。"}
            for name in focus_points[:5]
        ],
        "abilities": [{"key": key, "label": label, "level": "样本不足", "evidence": "现有记录没有足够的过程性证据判断这一维度。"} for key, label in ABILITY_DIMENSIONS],
        "evidence_cases": evidence_cases[:20],
        "course_feedback": public_feedback,
        "lesson_plan": _future_lessons(lessons, focus_points, list(question_type_stats)),
        "parent_message": parent_message,
        "student_message": student_message,
        "improvement_methods": [],
        "point_advice": [],
        "ability_advice": [],
        "generation_mode": "rules",
        "data_notes": [
            "知识点和题型沿用题库、学生作业错题档案及课后反馈已有记录，不新建标签口径。",
            "首次作答率按模块五在线练习历史趋势中的首答数和题包题数计算；未把作业总分混入该指标。",
            "作业错题档案若没有保留学生的具体答案或书写过程，只展示题目与标签，不归因具体错因和能力短板。",
            "错题掌握状态沿用错题模块规则：同一道题最近两次首次作答正确后记为已掌握。",
            "学生端作答记录没有保留的手写过程或主观题步骤不作能力缺陷判断。",
        ],
    }
    parent, child, abilities, methods, case_analyses, mode = _run_ai_summary(report)
    report["parent_message"] = parent
    report["student_message"] = child
    report["generation_mode"] = mode
    report["improvement_methods"] = methods
    if report.get("course_feedback"):
        latest_feedback = report["course_feedback"][-1]
        topic = str(latest_feedback.get("course_topic") or "").strip()
        learning = str(latest_feedback.get("learning_status") or "").strip()
        if topic and learning:
            report["student_message"] = (
                f"{report['student_message']}\n\n"
                f"在《{topic}》的学习中，你已经有了这样的课堂表现：{learning}。"
                "把这份理解带到下一道题里，你会发现自己比以前更有办法。"
            )[:1800]
    allowed_ability_keys = {key for key, _ in ABILITY_DIMENSIONS}
    for analysis in case_analyses:
        if not isinstance(analysis, dict):
            continue
        try:
            index = int(analysis.get("case_index"))
        except (TypeError, ValueError):
            continue
        if index < 0 or index >= min(10, len(report["evidence_cases"])):
            continue
        case = report["evidence_cases"][index]
        reason = str(analysis.get("error_reason") or "").strip()
        method = str(analysis.get("improvement_method") or "").strip()
        ability_key = str(analysis.get("ability_key") or "").strip()
        response_missing = not str(case.get("student_answer") or "").strip()
        if reason and not response_missing:
            case["error_reason"] = reason[:500]
        if method:
            case["improvement_method"] = method[:500]
        if ability_key in allowed_ability_keys and not response_missing:
            case["ability_key"] = ability_key
        elif ability_key:
            case["ability_key"] = ""
    if abilities:
        ability_map = {item.get("key"): item for item in abilities if isinstance(item, dict)}
        for item in report["abilities"]:
            result = ability_map.get(item["key"])
            if not result:
                continue
            level = str(result.get("level") or "样本不足")
            item["level"] = level if level in {"优势", "需关注", "样本不足"} else "样本不足"
            item["evidence"] = str(result.get("reason") or item["evidence"])[:500]
    ability_methods = {
        "概念理解": "每次学完一个概念，用自己的话说出定义，并举一个符合条件的例子。",
        "审题转译": "读题后圈出已知条件和所求目标，再把文字关系整理成式子或图形。",
        "运算执行": "先写清运算步骤，每完成一步就检查符号、括号和移项。",
        "方法选择": "先判断题目对应的知识点，再比较一到两种解法并说明选择理由。",
        "逻辑表达": "按条件、依据、结论的顺序写出关键推理，让每一步都能找到理由。",
        "检查纠错": "完成后代回条件或用逆运算检查，并回看容易遗漏的步骤。",
    }
    for item in report["abilities"]:
        item["improvement_method"] = ability_methods.get(item.get("label"), "结合例题练习并复述关键步骤。")
    for case in report["evidence_cases"]:
        if case.get("ability_key"):
            ability = next((item for item in report["abilities"] if item["key"] == case["ability_key"]), None)
            case["ability_label"] = ability["label"] if ability else ""
    report["previous_report_comparison"] = {
        "previous_generated_at": (previous_report or {}).get("generated_at") if isinstance(previous_report, dict) else None,
        "first_attempt_rate_change": rate_change,
        "current_rate": latest_rate,
        "previous_rate": previous_rate,
    }
    return report


def set_teacher_note(report: dict, text: str) -> dict:
    """把老师在报告末尾写的备注并入快照；纯文本，最多 5000 字。"""

    updated = dict(report) if isinstance(report, dict) else {}
    note = str(text or "").strip()[:5000]
    updated["teacher_note"] = note
    updated["teacher_note_updated_at"] = dt.datetime.now().astimezone().isoformat()
    return updated


def _append_teacher_note_blocks(blocks: list[dict], report: dict) -> None:
    note = str(report.get("teacher_note") or "").strip()
    if not note:
        return
    blocks.append({"type": "title", "title": "老师备注", "style": "diagnosis"})
    blocks.append({"type": "text", "content": note[:3000], "font_size": 10})


def report_content_blocks(report: dict, audience: str) -> list[dict]:
    report = decorate_diagnosis_report(report)
    parent = audience == "parent"
    overview = report.get("overview") or {}
    priorities = report.get("priority_weak_points") or [
        item for item in report.get("knowledge_points", [])
        if isinstance(item, dict) and item.get("status") in {"当前薄弱", "历史薄弱（待复测）", "正在掌握"}
    ][:5]
    weak_topics = report.get("weak_topics") or [
        {"name": item.get("name"), "method": "回到这一知识点的基础例题，先说出条件与目标，再完成一道同类题并讲清关键步骤。"}
        for item in priorities
    ]

    def leaf(value: object) -> str:
        return str(value or "").split("/")[-1].split("／")[-1].split("→")[-1].strip()

    rewards = [str(item).split("·")[-1].strip() for item in overview.get("rewards") or []]
    paper = report.get("paper_diagnosis") if isinstance(report.get("paper_diagnosis"), dict) else None
    blocks: list[dict] = []
    if paper:
        # 普通作业：顶部只放结论（正确率 / 丢分点 / 计算 / 不会 / 薄弱 / 已掌握），
        # 逐题明细放到报告最后；线下诊断卷保持原来的诊断小节不变。
        is_homework = str(paper.get("mode") or "offline_paper") == "homework"
        accuracy = paper.get("accuracy")
        accuracy_text = f"{accuracy}%" if accuracy is not None else "—"
        graded = int(paper.get("graded") or 0)
        total = int(paper.get("total") or 0)
        ungraded = int(paper.get("ungraded") or 0)
        if is_homework:
            calc = paper.get("calc_problem") if isinstance(paper.get("calc_problem"), dict) else {}
            stuck = paper.get("stuck_problem") if isinstance(paper.get("stuck_problem"), dict) else {}
            lost = paper.get("lost_problem") if isinstance(paper.get("lost_problem"), dict) else {}
            scored_count = int(paper.get("scored") or 0)
            fallback_points = sorted(
                (
                    {**item, "lost": int(item.get("half") or 0) + int(item.get("wrong") or 0)}
                    for item in (paper.get("knowledge_points") or [])
                    if isinstance(item, dict) and item.get("name") and int(item.get("half") or 0) + int(item.get("wrong") or 0) > 0
                ),
                key=lambda item: (-item["lost"], -int(item.get("total") or 0), str(item.get("name"))),
            )
            loss_points = [item for item in (paper.get("main_loss_points") or []) if isinstance(item, dict) and item.get("name")] or fallback_points
            weak_points = [item for item in (paper.get("weak_points") or []) if isinstance(item, dict) and item.get("name")] or [
                item for item in fallback_points if int(item.get("wrong") or 0) > 0
            ] or fallback_points
            mastered_points = [item for item in (paper.get("mastered_points") or []) if isinstance(item, dict) and item.get("name")]
            calc_count = int(calc.get("count") or 0) or (int(paper.get("calc_half") or 0) + int(paper.get("calc_wrong") or 0))
            stuck_count = int(stuck.get("count") or 0) or int(paper.get("stuck") or 0)
            calc_percent = calc.get("percent")
            stuck_percent = stuck.get("percent")
            if calc_percent is None and scored_count:
                calc_percent = round(calc_count / scored_count * 100, 1)
            if stuck_percent is None and scored_count:
                stuck_percent = round(stuck_count / scored_count * 100, 1)
            calc_text = f"{calc_count} 题（{calc_percent}%）" if calc_percent is not None else f"{calc_count} 题"
            stuck_text = f"{stuck_count} 题（{stuck_percent}%）" if stuck_percent is not None else f"{stuck_count} 题"
            loss_text = "；".join(
                f"{leaf(item.get('name'))}（需订正 {int(item.get('lost') or 0)}/{int(item.get('total') or 0)} 题）"
                for item in loss_points[:4]
            ) or "本次没有明显丢分点"
            weak_text = "、".join(leaf(item.get("name")) for item in weak_points[:8]) or "本次没有需要订正的知识点"
            mastered_text = "、".join(leaf(item.get("name")) for item in mastered_points[:10]) or "本次还没有全对的知识点"
            homework_blocks = [
                {"type": "title", "title": "本次作业批改", "style": "diagnosis"},
                {"type": "text", "content": (
                    f"《{paper.get('title') or '本次作业'}》共 {total} 题，已批改 {graded} 题"
                    f"{f'（还有 {ungraded} 题未批）' if ungraded else ''}；"
                    f"答对 {int(paper.get('correct') or 0)} 题、半对 {int(paper.get('half') or 0)} 题、"
                    f"需要订正 {int(paper.get('wrong') or 0)} 题，答对率 {accuracy_text}"
                    f"（其中计算错误 {calc_count} 题）。"
                ), "font_size": 10},
                {"type": "text", "content": (
                    f"计算问题 {calc_text}；不会 {stuck_text}；主要丢分题 {int(lost.get('count') or 0)} 题。"
                ), "font_size": 10},
                {"type": "text", "content": f"主要丢分点：{loss_text}。", "font_size": 10},
                {"type": "text", "content": f"当前薄弱点：{weak_text}。", "font_size": 10},
                {"type": "text", "content": f"当前已掌握：{mastered_text}。", "font_size": 10},
            ]
            analysis_text = str(paper.get("teacher_analysis") or "").strip()
            if analysis_text:
                homework_blocks.insert(3, {
                    "type": "text",
                    "content": f"我的分析：{analysis_text}",
                    "font_size": 10,
                })
            blocks.extend(homework_blocks)
        else:
            # 本次线下诊断卷：保留原来的诊断小节（知识点表 / 已掌握 / 需订正表 / 错因）。
            section_title = "本次线下诊断卷"
            calc_total = int(paper.get("calc_half") or 0) + int(paper.get("calc_wrong") or 0)
            calc_note = f"（其中计算错误 {calc_total} 题）" if calc_total else ""
            blocks.extend([
                {"type": "title", "title": section_title, "style": "diagnosis"},
                {"type": "text", "content": (
                    f"《{paper.get('title') or section_title}》共 {total} 题，已批改 {graded} 题"
                    f"{f'（还有 {ungraded} 题未批）' if ungraded else ''}；"
                    f"答对 {int(paper.get('correct') or 0)} 题、半对 {int(paper.get('half') or 0)} 题、"
                    f"需要订正 {int(paper.get('wrong') or 0)} 题，答对率 {accuracy_text}{calc_note}。"
                ), "font_size": 10},
            ])
            rows = [["知识点", "题数", "答对", "需订正"]]
            for item in (paper.get("knowledge_points") or [])[:8]:
                if not isinstance(item, dict) or not item.get("name"):
                    continue
                rows.append([leaf(item.get("name")), str(int(item.get("total") or 0)), str(int(item.get("correct") or 0)), str(int(item.get("wrong") or 0) + int(item.get("half") or 0))])
            if len(rows) > 1:
                blocks.append({"type": "table", "style": "diagnosis", "widths": [0.55, 0.15, 0.15, 0.15], "rows": rows})
            mastered = [item for item in (paper.get("mastered_points") or []) if isinstance(item, dict) and item.get("name")][:10]
            if mastered:
                blocks.append({"type": "text", "content": "本次全对、可以视为已经掌握：" + "、".join(leaf(item.get("name")) for item in mastered) + "。", "font_size": 10})
            errors = [item for item in (paper.get("error_items") or []) if isinstance(item, dict)]
            if errors:
                error_rows = [["题号", "知识点", "判定", "学生选答", "老师备注"]]
                for item in errors[:10]:
                    points = "、".join(leaf(point) for point in (item.get("knowledge_points") or []) if point) or "—"
                    choice = str(item.get("student_choice") or "")
                    correct_choice = str(item.get("correct_choice") or "")
                    choice_text = "—"
                    if choice:
                        choice_text = choice + (f"（正确 {correct_choice}）" if correct_choice and correct_choice != choice else "")
                    note = str(item.get("note") or "").strip() or "未写备注"
                    error_rows.append([
                        str(int(item.get("number") or 0)),
                        points[:40],
                        str(item.get("verdict_label") or item.get("verdict") or ""),
                        choice_text,
                        note[:80],
                    ])
                blocks.append({"type": "title", "title": "需要订正的题", "style": "diagnosis"})
                blocks.append({"type": "table", "style": "diagnosis", "widths": [0.08, 0.26, 0.09, 0.12, 0.45], "rows": error_rows})
            causes = [item for item in (paper.get("error_causes") or []) if isinstance(item, dict)]
            if causes:
                parts = []
                for item in causes[:6]:
                    numbers = [str(int(number)) for number in (item.get("numbers") or []) if str(number).isdigit()]
                    numbers_text = f"（第 {'、'.join(numbers[:10])} 题）" if numbers else ""
                    parts.append(f"{item.get('label')} {int(item.get('count') or 0)} 题{numbers_text}")
                blocks.append({"type": "text", "content": "老师备注反映的错因：" + "；".join(parts) + "。", "font_size": 10})
            elif errors:
                blocks.append({"type": "text", "content": "老师还没有写错因备注；批改时补一句（例如「符号看错」「只写到第二步」），下一次报告会自动归类。", "font_size": 10})
    if paper and str(paper.get("mode") or "offline_paper") == "homework":
        # 普通作业报告只保留「批改情况 + 批改明细」，不再追加通用学情诊断章节。
        detail_rows = [item for item in (paper.get("question_rows") or []) if isinstance(item, dict)]
        if detail_rows:
            blocks.append({"type": "title", "title": "学生试卷与批改明细", "style": "diagnosis"})
            blocks.append({"type": "text", "content": "按题号排列；学生作答照片见线上报告。", "font_size": 9})
            rows = [["题号", "原题（摘要）", "判定", "学生选答", "老师备注"]]
            for item in detail_rows[:20]:
                stem = re.sub(r"\s+", " ", str(item.get("stem") or "")).strip()
                stem = re.sub(r"\$+", "", stem)[:60]
                choice = str(item.get("student_choice") or "")
                correct_choice = str(item.get("correct_choice") or "")
                if choice and correct_choice and correct_choice != choice:
                    choice = f"{choice}（正确 {correct_choice}）"
                note = str(item.get("note") or "").strip() or "—"
                rows.append([
                    str(int(item.get("number") or 0)),
                    stem or "—",
                    str(item.get("verdict_label") or "未批改"),
                    choice or "—",
                    note[:60],
                ])
            blocks.append({"type": "table", "style": "diagnosis", "widths": [0.07, 0.44, 0.11, 0.11, 0.27], "rows": rows})
        _append_teacher_note_blocks(blocks, report)
        return blocks

    if not paper or int(overview.get("question_count") or 0) > 0:
        blocks.extend([
            {"type": "title", "title": "阶段闯关情况", "style": "diagnosis"},
            {"type": "game_summary", "completed_runs": overview.get("completed_runs"), "failed_runs": overview.get("failed_runs"), "mastered_count": overview.get("mastered_wrong_question_count", 0), "first_attempt_rate": overview.get("first_attempt_rate"), "latest_first_attempt_rate": overview.get("latest_first_attempt_rate"), "best_performance": overview.get("best_performance") or "", "rewards": rewards},
            {"type": "title", "title": "首答正确率变化", "style": "diagnosis"},
            {"type": "chart", "values": [{"date": str(item.get("date") or ""), "rate": item.get("rate")} for item in report.get("first_attempt_trend", [])[-14:] if isinstance(item, dict) and item.get("rate") is not None]},
        ])
    blocks.append({"type": "title", "title": "已经掌握的知识点", "style": "diagnosis"})

    mastered_rows = [
        [leaf(item.get("name")), str(item.get("first_wrong_date") or "—"), str(item.get("mastered_at") or "—"), (f"{item.get('wrong_count')} 次" if item.get("wrong_count") is not None else "—")]
        for item in report.get("mastered_point_rows", []) if isinstance(item, dict)
    ]
    if mastered_rows:
        blocks.append({"type": "table", "style": "diagnosis", "widths": [0.46, 0.20, 0.20, 0.14], "rows": [["知识点", "首次错题", "掌握日期", "错过次数"], *mastered_rows]})
    else:
        blocks.append({"type": "text", "content": "新的掌握点会在后续复测中持续加入。", "font_size": 10})
    blocks.append({"type": "title", "title": "建议优先巩固", "style": "diagnosis"})

    priority_rows = []
    for item in priorities:
        if not isinstance(item, dict):
            continue
        dates = " · ".join(f"{entry.get('date')} 错 {entry.get('count')} 次" for entry in item.get("error_dates", []) if isinstance(entry, dict))
        count_text = str(item.get("date_count_text") or dates or f"累计错 {item.get('historical_error_count') or item.get('active_wrong_count') or 0} 次")
        priority_rows.append([leaf(item.get("name")), count_text])
    if len(priority_rows) >= 3:
        blocks.append({"type": "table", "style": "diagnosis", "widths": [0.43, 0.57], "rows": [["知识点", "近期记录"], *priority_rows]})
    else:
        blocks.append({"type": "text", "content": "\n".join(f"• {name}：{record}" for name, record in priority_rows) or "近期表现稳定，继续保持练习节奏。", "font_size": 10})

    blocks.extend([
        {"type": "title", "title": "六项学习能力", "style": "diagnosis"},
        {"type": "radar", "abilities": report.get("display_abilities", []), "evidence_rows": report.get("ability_evidence_rows", [])},
        {"type": "title", "title": "针对性建议", "style": "diagnosis"},
    ])
    point_methods = {str(item.get("name") or ""): str(item.get("method") or "").strip() for item in report.get("point_advice", []) if isinstance(item, dict)}
    ability_methods = {str(item.get("key") or ""): str(item.get("method") or "").strip() for item in report.get("ability_advice", []) if isinstance(item, dict)}
    default_methods = [
        "先画出题意中的关键关系，再写出对应式子，完成一道同类基础题。",
        "对照条件选择表达式形式，列出待定系数方程并验算所得结果。",
        "在图中标明已知长度与所求面积，分割图形后列式求解。",
        "把题目条件整理成表格或图示，先完成设元与列式两步。",
        "从错过的题目中挑一道独立重做，并用另一道题确认方法会用。",
    ]
    advice_rows = []
    used_methods = set()
    for index, item in enumerate(priorities):
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        method = point_methods.get(name) or default_methods[index % len(default_methods)]
        if method in used_methods:
            method = default_methods[index % len(default_methods)]
        used_methods.add(method)
        advice_rows.append([leaf(name), method])
    supported_keys = {item.get("key") for item in report.get("ability_evidence_rows", [])}
    ability_rows = [
        [str(item.get("label") or ""), ability_methods.get(str(item.get("key") or "")) or str(item.get("improvement_method") or "结合例题练习并复述关键步骤。")]
        for item in report.get("display_abilities", []) if item.get("level") == "需关注" and item.get("key") in supported_keys
    ]
    if len(advice_rows) >= 3:
        rows = [["关注点", "具体做法"], *advice_rows]
        section_rows = []
        if ability_rows:
            section_rows.append(len(rows))
            rows.append(["以下是学习能力的建议", ""])
            rows.extend(ability_rows)
        blocks.append({"type": "table", "style": "diagnosis", "widths": [0.30, 0.70], "section_rows": section_rows, "rows": rows})
    else:
        rows = [["关注点", "具体做法"], *advice_rows]
        section_rows = []
        if ability_rows:
            section_rows.append(len(rows))
            rows.append(["以下是学习能力的建议", ""])
            rows.extend(ability_rows)
        if advice_rows or ability_rows:
            blocks.append({"type": "table", "style": "diagnosis", "widths": [0.30, 0.70], "section_rows": section_rows, "rows": rows})
        else:
            blocks.append({"type": "text", "content": "按当前节奏继续练习，每周回看一次已订正题目。", "font_size": 10})

    blocks.extend([
        {"type": "title", "title": "家长寄语" if parent else "给学生的话", "style": "diagnosis"},
        {"type": "text", "style": "callout", "content": report.get("parent_message_display" if parent else "student_message", ""), "font_size": 10},
        {"type": "title", "title": "接下来十节课的知识点规划", "style": "diagnosis"},
    ])
    lesson_cards = []
    for item in report.get("lesson_plan", [])[:10]:
        if not isinstance(item, dict):
            continue
        points = [leaf(point) for point in item.get("knowledge_points", []) if leaf(point)]
        topic = leaf(item.get("topic"))
        if any(word in topic for word in ("复盘", "复测", "巩固", "变式", "训练", "诊断", "表达", "检查", "模块")) and points:
            topic = points[0]
        focus = "、".join(point for point in points if point != topic)
        lesson_cards.append({"lesson": f"第 {item.get('lesson')} 节", "topic": topic or "待确定知识点", "focus": focus or "讲清核心概念与解题方法"})
    blocks.append({"type": "lesson_grid", "items": lesson_cards})
    blocks.append({"type": "text", "content": "课间结合掌握情况安排错题回看、同类练习和阶段复测。", "font_size": 9})
    _append_teacher_note_blocks(blocks, report)
    return blocks
