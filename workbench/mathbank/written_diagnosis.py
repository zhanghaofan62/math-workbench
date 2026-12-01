# -*- coding: utf-8 -*-
"""模块七作业批改 → 学情诊断「本次作业」小节。

线下答题卡卷和普通拍照作业走同一条链路：把老师逐题点的「对 / 半对 / 不会 / 错」、
选择题的学生选答（A-F）和老师备注压成一份报告用的小结，交给
``/api/written/homeworks/{id}/diagnosis`` 并入学生学情诊断快照。

设计口径：

* **不猜学生怎么错的**：错因只来自两处——老师写下的备注，以及选择题「学生选了 X、
  正确答案 Y」这条客观事实；没有备注时只按判定给保守归类（半对=过程不完整、
  不会=没有思路、错=知识或方法错误），不编造具体计算过程。
* **答对率按已判定且计分的题算**：(对 + 半对×0.5) / (对 + 半对 + 不会 + 错)；
  「忽略」的题和未批改的题不进分母，只在文字里说明还剩几题没批。
* **已经掌握 = 本次该知识点所有计分题全对**；有半对/错/不会的进入「需要订正」。
* 纯读：本模块不写库，也不调用 AI。
"""

from __future__ import annotations

import datetime
import re
from typing import Any

from sqlalchemy.orm import Session

from mathbank import written_homework as wh
from mathbank.database import Question, QuestionKnowledgePoint
from mathbank.knowledge_outline import outline_index

CHOICE_TYPES = {"single_choice", "multi_choice"}
SCORED_VERDICTS = ("correct", "half", "calc_half", "stuck", "wrong", "calc_wrong")
ERROR_VERDICTS = ("half", "calc_half", "stuck", "wrong", "calc_wrong")
HALF_VERDICTS = ("half", "calc_half")
WRONG_VERDICTS = ("wrong", "calc_wrong")

# 老师备注里的关键词 → 错因归类。顺序有意义：先认审题、计算，再认概念/过程。
CAUSE_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("审题不清", re.compile(r"审题|看错|看丢|看漏|漏看|读错|抄|条件没|没看清|题意")),
    ("计算失误", re.compile(r"计算|算错|算漏|算成|算的|算得|移项|通分|约分|再约|约掉|去括号|展开|符号|负号|加减|乘除")),
    ("概念/公式不清", re.compile(r"概念|定义|性质|定理|公式|法则|混淆|记错")),
    ("答案不完整", re.compile(r"漏解|少写|少了|还有|缺.*情况|多解|多种情况|情况|边界|不考虑")),
    ("过程不完整", re.compile(r"步骤|跳步|过程|证明不完整|只写|写到|没写|漏了|不完整")),
    ("书写不规范", re.compile(r"单位|答语|书写|格式|规范|没写答")),
    ("方法没掌握", re.compile(r"不会|没思路|没想法|无从|空白|没做|来不及")),
)

VERDICT_CAUSE = {
    "half": "过程不完整（部分得分）",
    "stuck": "没有思路",
    "wrong": "知识或方法错误",
}


def _leaf(value: Any) -> str:
    """知识点路径只取最后一级，报告里不铺整条路径。"""

    text = str(value or "").strip()
    for separator in (" / ", "／", "→"):
        text = text.split(separator)[-1]
    return text.strip()


def _point_label(point_id: str, leaves: dict[str, dict]) -> str:
    raw = leaves.get(point_id) or {}
    label = str(raw.get("path_text") or raw.get("title") or point_id)
    return _leaf(label) or point_id


def _choice_letter(answer_text: str) -> str:
    """从答案文本里认选择题的正确选项字母（题库里通常是 ``C`` 或 ``故选：C``）。"""

    text = str(answer_text or "").strip()
    match = re.match(r"^[\s（(【\[]*([A-F])(?![A-Za-z])", text)
    if match:
        return match.group(1)
    match = re.search(r"故选\s*[:：]?\s*([A-F])(?![A-Za-z])", text)
    return match.group(1) if match else ""


def _cause_label(verdict: str, note: str) -> str:
    # 老师直接点「计算错误-半对 / 全错」时，这就是明确错因，不必再靠关键词猜。
    if str(verdict or "").startswith("calc_"):
        return "计算失误"
    text = str(note or "").strip()
    if text:
        for label, pattern in CAUSE_RULES:
            if pattern.search(text):
                return label
    return VERDICT_CAUSE.get(str(verdict or ""), "知识或方法错误")


def _answer_text(question: dict) -> str:
    sections = question.get("answer") if isinstance(question.get("answer"), dict) else {}
    return str(sections.get("answer") or "").strip()


def _point_names(items, limit: int = 3) -> list[str]:
    names: list[str] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        name = _leaf(item.get("name"))
        if name and name not in names:
            names.append(name)
        if len(names) >= limit:
            break
    return names


def _teacher_analysis(
    *,
    accuracy,
    ungraded: int,
    main_loss_points: list[dict],
    weak_points: list[dict],
    calc_count: int,
    calc_percent,
    stuck_count: int,
    lost_count: int,
    mastered_points: list[dict],
) -> str:
    """用老师第一人称写一段简短的本次作业分析（规则生成，不调用 AI）。"""

    parts: list[str] = []
    if accuracy is None:
        parts.append("这次作业还没有开始计分。")
    elif accuracy >= 85:
        parts.append(f"这次作业整体很扎实，正确率 {accuracy}%。")
    elif accuracy >= 70:
        parts.append(f"这次作业整体思路是通的，正确率 {accuracy}%。")
    elif accuracy >= 50:
        parts.append(f"这次作业暴露出一些比较集中的问题，正确率 {accuracy}%。")
    else:
        parts.append(f"这次作业完成得比较吃力，正确率 {accuracy}%，需要先把基础重新过一遍。")

    loss_names = _point_names(main_loss_points, 3)
    if loss_names:
        parts.append("主要丢分在" + "、".join(loss_names) + f"，共需订正 {lost_count} 题。")
    if calc_count:
        percent_text = f"（{calc_percent}%）" if calc_percent is not None else ""
        if lost_count and calc_count >= lost_count * 0.6:
            parts.append(f"丢分题里有 {calc_count} 道是计算问题，说明方法大多会，主要栽在运算细节上。")
        elif calc_percent is not None and calc_percent >= 50:
            parts.append(f"其中计算问题 {calc_count} 题{percent_text}，说明方法大多会，主要栽在运算细节上。")
        else:
            parts.append(f"其中计算问题 {calc_count} 题{percent_text}，运算细节还要再稳一些。")
    if stuck_count:
        parts.append(f"另有 {stuck_count} 题完全没有思路，需要先回到对应知识点看例题。")

    mastered_names = _point_names(mastered_points, 3)
    if mastered_names:
        parts.append("这次全对、已经掌握的是" + "、".join(mastered_names) + "，保持得不错。")

    suggestion = loss_names[0] if loss_names else (_point_names(weak_points, 1) or [""])[0]
    if suggestion:
        parts.append(f"我建议先把「{suggestion}」这类题放慢步骤，做完代回检查，下次我会继续盯这几个点。")
    else:
        parts.append("我建议保持现在的节奏，下次可以适当加一点综合题。")
    if ungraded:
        parts.append(f"还有 {ungraded} 题没有批改，补齐后我再更新这份分析。")
    return "".join(parts)


def build_written_diagnosis_summary(db: Session, homework_id: int) -> dict | None:
    """把一份模块七作业的批改结果压成报告小节；作业不存在时返回 None。"""

    from mathbank import offline_papers

    detail = wh.homework_detail(int(homework_id))
    if not detail:
        return None

    questions = detail.get("questions") or []
    grading = detail.get("grading") or {}
    offline = detail.get("paper_mode") == "answer_card" or detail.get("origin") == "offline"
    mode = "offline_paper" if offline else "homework"

    counts = {key: 0 for key in wh.GRADE_LABELS}
    for question in questions:
        verdict = str((grading.get(str(question.get("number"))) or {}).get("verdict") or "")
        if verdict in counts:
            counts[verdict] += 1
    graded = sum(counts.values())
    ungraded = max(0, len(questions) - graded)
    half_total = counts["half"] + counts["calc_half"]
    wrong_total = counts["wrong"] + counts["calc_wrong"]
    scored = counts["correct"] + half_total + counts["stuck"] + wrong_total
    score = counts["correct"] + half_total * 0.5
    # 「没写/没拍到」只是标记档：既不算对也不算错，正确率分母里排除（同「忽略」）。
    unanswered = counts["not_written"]
    accuracy = round(score / scored * 100, 1) if scored else None
    accuracy_all = (
        round(score / max(1, len(questions) - unanswered) * 100, 1) if questions else None
    )

    question_ids = [int(item["question_id"]) for item in questions if int(item.get("question_id") or 0)]
    point_ids_by_question: dict[int, list[str]] = {}
    if question_ids:
        rows = (
            db.query(QuestionKnowledgePoint)
            .filter(QuestionKnowledgePoint.question_id.in_(question_ids))
            .all()
        )
        for row in rows:
            point_ids_by_question.setdefault(int(row.question_id), []).append(str(row.point_id))
    leaves = outline_index()
    point_names: dict[int, list[str]] = {
        qid: [_point_label(point_id, leaves) for point_id in point_ids]
        for qid, point_ids in point_ids_by_question.items()
    }

    chapter_by_question: dict[int, str] = {}
    spec = None
    if offline and (detail.get("offline_spec") or {}).get("key"):
        spec = next(
            (
                item
                for item in offline_papers.catalog_specs()
                if item.get("key") == detail["offline_spec"]["key"]
            ),
            None,
        )
        if spec:
            chapter_by_question = {
                int(item["id"]): str(item.get("chapter") or "")
                for item in spec.get("questions") or []
            }
    if question_ids:
        stored = db.query(Question).filter(Question.id.in_(question_ids)).all()
        for question in stored:
            chapter = str(question.category_chapter or "").strip()
            if chapter:
                chapter_by_question.setdefault(int(question.id), chapter)

    point_stats: dict[str, dict] = {}
    chapter_stats: dict[str, dict] = {}
    error_items: list[dict] = []
    cause_map: dict[str, dict] = {}
    for question in questions:
        number = int(question.get("number") or 0)
        question_id = int(question.get("question_id") or 0)
        grade = grading.get(str(number)) or {}
        verdict = str(grade.get("verdict") or "")
        if verdict not in SCORED_VERDICTS:
            continue
        names = point_names.get(question_id) or []
        chapter = chapter_by_question.get(question_id) or ""
        for name in names:
            stat = point_stats.setdefault(
                name, {"name": name, "total": 0, "correct": 0, "half": 0, "wrong": 0}
            )
            stat["total"] += 1
            if verdict == "correct":
                stat["correct"] += 1
            elif verdict in HALF_VERDICTS:
                stat["half"] += 1
            else:
                stat["wrong"] += 1
        if chapter:
            stat = chapter_stats.setdefault(chapter, {"name": chapter, "total": 0, "correct": 0, "wrong": 0})
            stat["total"] += 1
            if verdict == "correct":
                stat["correct"] += 1
            elif verdict in (*HALF_VERDICTS, "stuck", *WRONG_VERDICTS):
                stat["wrong"] += 1
        if verdict in ERROR_VERDICTS:
            note = str(grade.get("note") or "").strip()
            choice = str(grade.get("student_choice") or "").strip().upper()
            correct_choice = (
                _choice_letter(_answer_text(question))
                if str(question.get("type") or "") in CHOICE_TYPES
                else ""
            )
            error_items.append(
                {
                    "number": number,
                    "verdict": verdict,
                    "verdict_label": wh.GRADE_LABELS.get(verdict, verdict),
                    "note": note[:500],
                    "student_choice": choice,
                    "correct_choice": correct_choice,
                    "question_type": str(question.get("type") or ""),
                    "knowledge_points": names,
                    "chapter": chapter,
                }
            )
            cause = _cause_label(verdict, note)
            bucket = cause_map.setdefault(cause, {"label": cause, "count": 0, "numbers": []})
            bucket["count"] += 1
            bucket["numbers"].append(number)

    knowledge_points = sorted(
        point_stats.values(),
        key=lambda item: (-item["wrong"], -item["half"], -item["total"], item["name"]),
    )
    mastered_points = sorted(
        (item for item in point_stats.values() if item["total"] and item["correct"] == item["total"]),
        key=lambda item: (-item["total"], item["name"]),
    )
    causes = sorted(cause_map.values(), key=lambda item: (-item["count"], item["label"]))
    lost_points = sorted(
        (
            {**item, "lost": item["half"] + item["wrong"]}
            for item in point_stats.values()
            if item["half"] + item["wrong"]
        ),
        key=lambda item: (-item["lost"], -item["total"], item["name"]),
    )
    main_loss_points = lost_points[:3]
    weak_points = [item for item in lost_points if item["wrong"] > 0][:8] or lost_points[:8]

    def _pct(count: int) -> float:
        return round(count / scored * 100, 1) if scored else 0.0

    calc_count = counts["calc_half"] + counts["calc_wrong"]
    calc_problem = {"count": calc_count, "percent": _pct(calc_count)}
    stuck_problem = {"count": counts["stuck"], "percent": _pct(counts["stuck"])}
    lost_problem = {
        "count": half_total + wrong_total + counts["stuck"],
        "percent": _pct(half_total + wrong_total + counts["stuck"]),
    }

    # 普通作业的逐题明细：原题 + 学生作答照片 + 老师判定，报告页放在最后。
    # 一张照片可能覆盖 2–3 道题，rowspan 合并由前端按 image_group 连续分组完成。
    image_by_number: dict[int, tuple[str, str]] = {}
    if not offline:
        submission = detail.get("submission") or {}
        for item in (submission.get("photos") or []) + (submission.get("pages") or []):
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or "")
            if not url:
                continue
            index = int(item.get("index") or 0)
            for raw_number in item.get("questions") or []:
                try:
                    number = int(raw_number)
                except (TypeError, ValueError):
                    continue
                image_by_number.setdefault(number, (url, f"photo:{index}"))
        for key, crop in (submission.get("crops") or {}).items():
            if not isinstance(crop, dict) or not crop.get("url"):
                continue
            try:
                number = int(key)
            except (TypeError, ValueError):
                continue
            image_by_number.setdefault(number, (str(crop["url"]), f"crop:{number}"))
    question_rows: list[dict] = []
    if not offline:
        for question in questions:
            number = int(question.get("number") or 0)
            question_id = int(question.get("question_id") or 0)
            grade = grading.get(str(number)) or {}
            verdict = str(grade.get("verdict") or "")
            note = str(grade.get("note") or "").strip()
            choice = str(grade.get("student_choice") or "").strip().upper()
            correct_choice = (
                _choice_letter(_answer_text(question))
                if str(question.get("type") or "") in CHOICE_TYPES
                else ""
            )
            image_url, image_group = image_by_number.get(number, ("", ""))
            question_rows.append(
                {
                    "number": number,
                    "stem": str(question.get("content") or ""),
                    "question_type": str(question.get("type") or ""),
                    "verdict": verdict,
                    "verdict_label": wh.GRADE_LABELS.get(verdict, "未批改") if verdict else "未批改",
                    "note": note[:500],
                    "student_choice": choice,
                    "correct_choice": correct_choice,
                    "knowledge_points": point_names.get(question_id) or [],
                    "image_url": image_url,
                    "image_group": image_group,
                }
            )

    offline_spec = detail.get("offline_spec") or {}
    title = str(offline_spec.get("title") or detail.get("title") or "作业")
    teacher_analysis = "" if offline else _teacher_analysis(
        accuracy=accuracy,
        ungraded=ungraded,
        main_loss_points=main_loss_points,
        weak_points=weak_points,
        calc_count=calc_count,
        calc_percent=calc_problem.get("percent"),
        stuck_count=stuck_problem.get("count") or 0,
        lost_count=lost_problem.get("count") or 0,
        mastered_points=mastered_points,
    )
    return {
        "mode": mode,
        "label": "本次线下诊断卷" if offline else "本次作业批改",
        "homework_id": int(homework_id),
        "title": title,
        "grade": str(offline_spec.get("grade") or ""),
        "term": str(offline_spec.get("term") or ""),
        "exam": str(offline_spec.get("exam") or ""),
        "tier": str(offline_spec.get("tier") or ""),
        "generated_at": datetime.datetime.now().astimezone().isoformat(),
        "total": len(questions),
        "graded": graded,
        "scored": scored,
        "ungraded": ungraded,
        "correct": counts["correct"],
        "half": half_total,
        "wrong": wrong_total + counts["stuck"],
        "stuck": counts["stuck"],
        "not_written": counts["not_written"],
        "ignored": counts["ignored"],
        # 逐档位保留，报告页可以写「其中计算错误 N 题」
        "calc_half": counts["calc_half"],
        "calc_wrong": counts["calc_wrong"],
        "accuracy": accuracy,
        "accuracy_all": accuracy_all,
        "knowledge_points": knowledge_points[:20],
        "mastered_points": mastered_points[:20],
        "main_loss_points": main_loss_points,
        "weak_points": weak_points,
        "calc_problem": calc_problem,
        "stuck_problem": stuck_problem,
        "lost_problem": lost_problem,
        "question_rows": question_rows,
        "teacher_analysis": teacher_analysis,
        "chapters": sorted(chapter_stats.values(), key=lambda item: (-item["wrong"], item["name"])),
        "error_items": error_items,
        "error_causes": causes,
        "note_count": sum(1 for item in error_items if item["note"]),
        "source": (
            "线下答题卡卷 · 老师逐题批改"
            if offline
            else "模块七作业批改 · 老师逐题判定与备注"
        ),
    }