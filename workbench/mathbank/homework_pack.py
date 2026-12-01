"""Daily homework packs: 18 choice/fill questions taken from the weak points.

The daily homework pack is deliberately kept out of the game's daily BKT package:
students still answer the 30-question BKT package inside the game, while the
homework pack is printed/exported by the teacher and uploaded back as an answer
sheet.  Packs are stored as ``PracticeDraft`` rows with ``config.homework_pack``
so the existing draft editor, Word exporter and history keep working.
"""

from __future__ import annotations

import json
import math
import os
import random
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import or_
from sqlalchemy.orm import Session

from mathbank.choice_format import extract_four_inline_options
from mathbank.database import (
    K12Node,
    PracticeDraft,
    PracticeDraftItem,
    Question,
    QuestionK12Label,
    Student,
    StudentWeakPoint,
)
from mathbank.paths import ENV_FILE, STATIC_DIR

try:  # Pillow is a hard dependency of the app, but keep the import defensive.
    from PIL import Image, ImageDraw, ImageFont
except Exception:  # pragma: no cover - pillow is required elsewhere
    Image = ImageDraw = ImageFont = None  # type: ignore[assignment]

HOMEWORK_COUNT = 18
HOMEWORK_TYPES = ("single_choice", "fill_in_blank")
HOMEWORK_TYPE_ORDER = {"single_choice": 0, "fill_in_blank": 1}
HOMEWORK_DIFFICULTIES = ("level_1", "level_2")
EXCLUDED_NAME_KEYWORDS = ("分式方程", "分式方程的检验", "解分式方程")
KEY_DIR = STATIC_DIR / "uploads" / "homework" / "keys"
BEIJING = timezone(timedelta(hours=8))

_CJK_FONT_CANDIDATES = (
    os.getenv("MATHBANK_CJK_FONT", ""),
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
)


def beijing_today() -> str:
    return datetime.now(BEIJING).date().isoformat()


def _config(draft: PracticeDraft) -> dict:
    try:
        value = json.loads(draft.config_json or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def is_homework_pack(draft: PracticeDraft | None) -> bool:
    return bool(draft is not None and _config(draft).get("homework_pack"))


def homework_pack_title(student: Student, date_text: str) -> str:
    return f"{student.name}的每日作业（{date_text}）"


def find_pack(db: Session, student_id: int, date_text: str | None = None) -> PracticeDraft | None:
    date_text = date_text or beijing_today()
    rows = (
        db.query(PracticeDraft)
        .filter_by(student_id=int(student_id), practice_date=date_text)
        .filter(PracticeDraft.status.in_(["published", "reviewed", "draft"]))
        .order_by(PracticeDraft.version.desc(), PracticeDraft.id.desc())
        .all()
    )
    for row in rows:
        if is_homework_pack(row):
            return row
    return None


def pack_question_ids(draft: PracticeDraft) -> list[int]:
    try:
        values = json.loads(draft.question_ids_json or "[]")
    except (TypeError, ValueError):
        return []
    result = []
    for value in values:
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if number > 0 and number not in result:
            result.append(number)
    return result


def today_manual_nodes(
    db: Session,
    student_id: int,
    *,
    fallback: bool = True,
    lookback_days: int = 0,
) -> list[str]:
    """Teacher-confirmed K12 weak points touched in the window, else all manual.

    The 10:00 run prepares the same day's homework pack, so a weak point the
    teacher marked the previous evening must still count as "touched".
    """

    rows = (
        db.query(StudentWeakPoint)
        .filter_by(student_id=int(student_id), status="confirmed", source_system="k12")
        .all()
    )
    today = beijing_today()
    earliest = (
        datetime.now(BEIJING).date() - timedelta(days=max(0, int(lookback_days)))
    ).isoformat()

    def touched_in_window(row: StudentWeakPoint) -> bool:
        if not row.updated_at:
            return False
        stamp = row.updated_at
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        stamp_date = stamp.astimezone(BEIJING).date().isoformat()
        return earliest <= stamp_date <= today

    picked = [row for row in rows if str(row.k12_node_id or "").strip() and touched_in_window(row)]
    if not picked and fallback:
        picked = [row for row in rows if str(row.k12_node_id or "").strip()]
    return list(dict.fromkeys(str(row.k12_node_id).strip() for row in picked))


def configured_student_ids() -> set[int] | None:
    """Students allowed to receive the daily homework pack (``None`` = everyone).

    ``MATHBANK_DAILY_HOMEWORK_STUDENT_IDS`` (comma separated ids) keeps the
    daily homework pack on a pilot student without touching the others; the
    BKT 30-question game package is not affected by this allowlist.
    """

    raw = os.environ.get("MATHBANK_DAILY_HOMEWORK_STUDENT_IDS", "").strip()
    if not raw:
        try:
            if ENV_FILE.is_file():
                for line in ENV_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
                    key, sep, value = line.strip().partition("=")
                    if sep and key.strip() == "MATHBANK_DAILY_HOMEWORK_STUDENT_IDS":
                        raw = value.strip().strip('"').strip("'")
                        break
        except OSError:
            raw = ""
    ids: set[int] = set()
    for part in re.split(r"[,，\s]+", raw or ""):
        try:
            value = int(part)
        except (TypeError, ValueError):
            continue
        if value > 0:
            ids.add(value)
    return ids or None


def confirmed_manual_nodes(db: Session, student_id: int) -> list[str]:
    """All teacher-confirmed K12 weak points, no matter when they were marked."""

    rows = (
        db.query(StudentWeakPoint)
        .filter_by(student_id=int(student_id), status="confirmed", source_system="k12")
        .all()
    )
    return list(
        dict.fromkeys(
            str(row.k12_node_id).strip()
            for row in rows
            if str(row.k12_node_id or "").strip()
        )
    )


def auto_generate_daily_packs(
    db: Session,
    date_text: str,
    *,
    student_ids: list[int] | None = None,
) -> dict:
    """Create the day's 18-question homework pack for every student with weak points.

    Runs after the 01:00 BKT preview commit.  A pack is produced as long as the

    student still has confirmed K12 weak points; the teacher no longer has to
    re-mark a point on the previous calendar day (that window silently stopped
    the pack one day after marking).  One student's failure never blocks another
    student or the BKT job itself.
    """

    wanted = {int(value) for value in student_ids or []} or None
    allowed = configured_student_ids()
    created: list[int] = []
    skipped: list[int] = []
    failed: dict[str, str] = {}
    query = db.query(Student)
    if wanted is not None:
        query = query.filter(Student.id.in_(wanted or [-1]))
    for student in query.all():
        if bool(getattr(student, "bkt_excluded", False)):
            continue
        if wanted is not None and int(student.id) not in wanted:
            continue
        if allowed is not None and int(student.id) not in allowed:
            continue
        # Keep sending the daily homework pack while the student still has
        # confirmed weak points; do not require a fresh mark every evening.
        if not confirmed_manual_nodes(db, student.id):
            continue
        existing = find_pack(db, student.id, date_text)
        if existing is not None:
            skipped.append(int(student.id))
            continue
        try:
            pack = create_pack(db, student, date_text=date_text, replace=False)
            created.append(int(pack.id))
        except Exception as exc:  # noqa: BLE001 - per-student isolation is intentional
            db.rollback()
            import traceback
            failed[str(student.id)] = traceback.format_exc()[-800:]
    return {"created": created, "skipped": skipped, "failed": failed}


def _recent_question_ids(db: Session, student_id: int, days: int = 7) -> set[int]:
    since = (datetime.now(BEIJING).date() - timedelta(days=days)).isoformat()
    used: set[int] = set()
    drafts = (
        db.query(PracticeDraft)
        .filter(PracticeDraft.student_id == int(student_id), PracticeDraft.practice_date >= since)
        .all()
    )
    for draft in drafts:
        used.update(pack_question_ids(draft))
    return used


def _node_rows(db: Session, node_ids: list[str]) -> list[K12Node]:
    if not node_ids:
        return []
    rows = db.query(K12Node).filter(K12Node.id.in_(node_ids)).all()
    order = {node_id: index for index, node_id in enumerate(node_ids)}
    return sorted(rows, key=lambda row: order.get(str(row.id), 999))


def select_question_ids(
    db: Session,
    student: Student,
    node_ids: list[str],
    *,
    count: int = HOMEWORK_COUNT,
    seed: int | None = None,
) -> list[int]:
    """Pick a balanced choice/fill set inside the teacher-marked weak points."""

    nodes = _node_rows(db, node_ids)
    if not nodes:
        return []
    node_ids = [str(node.id) for node in nodes]
    recent = _recent_question_ids(db, student.id)

    excluded_questions = {
        int(row[0])
        for row in db.query(QuestionK12Label.question_id)
        .join(K12Node, K12Node.id == QuestionK12Label.node_id)
        .filter(
            QuestionK12Label.status == "confirmed",
            or_(*[K12Node.name.like(f"%{word}%") for word in EXCLUDED_NAME_KEYWORDS]),
        )
        .all()
    }

    buckets: dict[tuple[str, str], list[int]] = {}
    difficulty_by_id: dict[int, str] = {}
    rows = (
        db.query(
            Question.id,
            Question.question_type,
            Question.difficulty,
            QuestionK12Label.node_id,
            Question.content,
        )
        .join(QuestionK12Label, QuestionK12Label.question_id == Question.id)
        .filter(
            QuestionK12Label.status == "confirmed",
            QuestionK12Label.label_role.in_(("primary_concept", "skill")),
            QuestionK12Label.node_id.in_(node_ids),
            Question.question_type.in_(HOMEWORK_TYPES),
            Question.difficulty.in_(HOMEWORK_DIFFICULTIES),
            or_(Question._image_paths.is_(None), Question._image_paths.in_(["", "[]"])),
            Question.answer_markdown.isnot(None),
            Question.answer_markdown != "",
        )
        .distinct()
        .all()
    )
    for question_id, question_type, difficulty, node_id, content in rows:
        qid = int(question_id)
        if qid in recent or qid in excluded_questions:
            continue
        text = str(content or "")
        # One answer per row on the answer sheet: skip multi-blank questions.
        if text.count("\\fillin") + text.count("＿") + len(re.findall(r"_{3,}", text)) > 1:
            continue
        # Placeholders / malformed cases read badly on a printed worksheet.
        if "□" in text or "\\begin{cases}" in text:
            continue
        buckets.setdefault((str(node_id), str(question_type)), []).append(qid)
        difficulty_by_id[qid] = str(difficulty)

    rng = random.Random(seed if seed is not None else student.id * 1000 + int(beijing_today().replace("-", "")))
    for bucket in buckets.values():
        bucket.sort()
        rng.shuffle(bucket)

    # Fill blanks first: the fill pool is the scarce side, and choice questions
    # can always absorb the remaining slots.
    slots: list[tuple[str, str]] = []
    for question_type in ("fill_in_blank", "single_choice"):
        per_type = count // len(HOMEWORK_TYPES)
        easy_count = max(1, (per_type + 1) // 2 + 1)
        for index in range(per_type):
            slots.append((question_type, "level_1" if index < easy_count else "level_2"))

    picked: list[int] = []
    per_node: dict[str, int] = {node_id: 0 for node_id in node_ids}
    node_cap = max(3, math.ceil(count / max(1, len(node_ids))) + 3)

    def choose(question_type: str, difficulty: str, *, relax_type: bool) -> tuple[str, int] | None:
        ordered_nodes = sorted(node_ids, key=lambda node_id: (per_node[node_id], node_ids.index(node_id)))
        types = (question_type,)
        if relax_type:
            types = (question_type, "fill_in_blank" if question_type == "single_choice" else "single_choice")
        for current_type in types:
            for exact_difficulty in (True, False):
                for node_id in ordered_nodes:
                    if per_node[node_id] >= node_cap:
                        continue
                    for qid in buckets.get((node_id, current_type), []):
                        if qid in picked:
                            continue
                        if exact_difficulty and difficulty_by_id.get(qid) != difficulty:
                            continue
                        return node_id, qid
        return None

    for question_type, difficulty in slots:
        if len(picked) >= count:
            break
        chosen = choose(question_type, difficulty, relax_type=True)
        if chosen is None:
            continue
        per_node[chosen[0]] += 1
        picked.append(chosen[1])

    if len(picked) < count:
        leftovers = [qid for bucket in buckets.values() for qid in bucket if qid not in picked]
        rng.shuffle(leftovers)
        picked.extend(leftovers[: count - len(picked)])
    return picked[:count]


def create_pack(
    db: Session,
    student: Student,
    *,
    date_text: str | None = None,
    question_ids: list[int] | None = None,
    title: str | None = None,
    replace: bool = True,
) -> PracticeDraft:
    """Create or refresh today's homework pack for one student."""

    date_text = date_text or beijing_today()
    existing = find_pack(db, student.id, date_text)
    if existing is not None and not replace and question_ids is None:
        return existing
    node_ids = today_manual_nodes(db, student.id)
    ids = list(dict.fromkeys(int(value) for value in (question_ids or []) if int(value) > 0))
    if not ids:
        ids = select_question_ids(db, student, node_ids)
    if len(ids) < HOMEWORK_COUNT:
        raise ValueError(f"可用题目不足：只选到 {len(ids)} 题，需要 {HOMEWORK_COUNT} 题")
    type_rows = (
        db.query(Question.id, Question.question_type)
        .filter(Question.id.in_(ids))
        .all()
    )
    type_by_id = {int(row[0]): str(row[1]) for row in type_rows}
    # 版面固定“先选择题、后填空题”，题号按新顺序连续编号；答案卡与判分同源，
    # 因此必须在建包时排序，而不是只在 Word 渲染时分组。
    ids = sorted(ids, key=lambda qid: HOMEWORK_TYPE_ORDER.get(type_by_id.get(qid, ""), 2))
    choice_count = sum(1 for qid in ids if type_by_id.get(qid) == "single_choice")
    fill_count = sum(1 for qid in ids if type_by_id.get(qid) == "fill_in_blank")
    if min(choice_count, fill_count) < 6:
        raise ValueError(
            f"选择/填空配比不足：选择 {choice_count} 题、填空 {fill_count} 题；"
            "请补足薄弱知识点中的填空（或选择）题后再生成"
        )

    if existing is not None and replace:
        existing.status = "superseded"
        db.flush()

    versions = (
        db.query(PracticeDraft.version)
        .filter_by(student_id=student.id, practice_date=date_text)
        .all()
    )
    version = max([int(row[0] or 0) for row in versions] or [0]) + 1
    draft = PracticeDraft(
        student_id=student.id,
        title=title or homework_pack_title(student, date_text),
        practice_date=date_text,
        version=version,
        status="published",
        config_json=json.dumps(
            {
                "homework_pack": True,
                "count": HOMEWORK_COUNT,
                "question_types": list(HOMEWORK_TYPES),
                "difficulties": list(HOMEWORK_DIFFICULTIES),
                "k12_node_ids": node_ids,
                "selection_source": "homework",
                "selection_date": date_text,
            },
            ensure_ascii=False,
        ),
        question_ids_json=json.dumps(ids, ensure_ascii=False),
    )
    db.add(draft)
    db.flush()
    for index, qid in enumerate(ids):
        db.add(
            PracticeDraftItem(
                draft_id=draft.id,
                question_id=qid,
                order_index=index,
                selection_source="homework",
                item_status="active",
            )
        )
    db.commit()
    db.refresh(draft)
    try:
        render_key_image(db, draft)
    except Exception:
        # A missing font must not block pack creation; the Word export and the
        # grading safety net still work, and the key image can be regenerated.
        pass
    return draft


def _strip_latex(value: str) -> str:
    text = str(value or "")
    text = text.replace("\u200b", "").replace("\ufeff", "")
    text = re.sub(r"\^\s*\{([^{}]*)\}", r"^(\1)", text)
    group = r"\{((?:[^{}]|\{[^{}]*\})*)\}"
    text = re.sub(r"\\dfrac\s*" + group + r"\s*" + group, r"(\1)/(\2)", text)
    text = re.sub(r"\\frac\s*" + group + r"\s*" + group, r"(\1)/(\2)", text)
    text = re.sub(r"\\sqrt\s*" + group, r"√(\1)", text)
    text = text.replace(r"\cdot", "·").replace(r"\times", "×").replace(r"\div", "÷")
    text = text.replace(r"\pm", "±").replace(r"\left", "").replace(r"\right", "")
    text = text.replace(r"\{", "{").replace(r"\}", "}")
    text = text.replace("$$", "").replace("$", "")
    text = re.sub(r"\s+", " ", text).strip(" 。．.")
    return text


def answer_markdown(question: Question) -> str:
    """Return the final answer as LaTeX markdown (formulas stay editable).

    The wrong-book archive and Word export need the original math source, so the
    cut below must not run the lossy ``_strip_latex`` flattening.
    """

    raw = str(question.answer_markdown or "").replace("\u200b", "")
    if question.question_type == "single_choice":
        match = re.match(r"^\s*(?:【答案】)?\s*([A-D])(?:\s|$|[．.、])", raw)
        if match:
            return match.group(1)
    # ``【答案】`` 是答案本身的前缀而不是切分点，先剥离再按后续小标题截断。
    head = re.match(r"^\s*【答案】\s*", raw)
    if head:
        raw = raw[head.end():]
    cut = re.split(
        r"【(?:知识点|分析|详解|解答|点评|难度)】|(?:^|\s)解：|(?:^|\s)分析：",
        raw,
        maxsplit=1,
    )[0]
    return cut.strip()


def answer_text(question: Question) -> str:
    """Extract the printable final answer from ``answer_markdown``."""

    return _strip_latex(answer_markdown(question))


def _pack_questions(db: Session, draft: PracticeDraft) -> list[dict]:
    ids = pack_question_ids(draft)
    if not ids:
        return []
    rows = {int(row.id): row for row in db.query(Question).filter(Question.id.in_(ids)).all()}
    result = []
    for index, qid in enumerate(ids, start=1):
        question = rows.get(qid)
        if question is None:
            continue
        result.append({
            "number": index,
            "question": question,
            "type": "choice" if question.question_type == "single_choice" else "fill",
            "answer_text": answer_text(question),
        })
    return result


def pack_context(db: Session, draft: PracticeDraft) -> dict:
    questions = _pack_questions(db, draft)
    return {
        "slug": f"hw:{draft.id}",
        "pack_id": int(draft.id),
        "name": draft.title or "每日作业",
        "date": draft.practice_date,
        "count": len(questions),
        "questions": {
            item["number"]: {
                "number": item["number"],
                "type": item["type"],
                "answer_text": item["answer_text"],
                "question_id": int(item["question"].id),
            }
            for item in questions
        },
        "ordered": questions,
        "key_path": key_image_file(draft.id),
    }


def key_image_file(pack_id: int) -> Path:
    return KEY_DIR / f"daily-{int(pack_id)}.png"


def key_image_url(pack_id: int) -> str:
    return f"/static/uploads/homework/keys/daily-{int(pack_id)}.png"


def _font(size: int):
    if ImageFont is None:
        raise RuntimeError("Pillow 不可用")
    for candidate in _CJK_FONT_CANDIDATES:
        if not candidate:
            continue
        path = Path(candidate)
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), size, index=0)
            except Exception:
                continue
    return ImageFont.load_default()


def render_key_image(db: Session, draft: PracticeDraft) -> Path:
    """Render the teacher answer card with the same 18-row layout as the sheet."""

    if Image is None or ImageDraw is None:
        raise RuntimeError("Pillow 不可用")
    questions = _pack_questions(db, draft)
    if not questions:
        raise ValueError("作业题包没有题目")
    width, height = 1240, 1754
    margin = 70
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    title_font = _font(40)
    body_font = _font(24)
    small_font = _font(20)
    number_font = _font(28)

    draw.text((margin, 46), "每日作业 · 教师答案卡", fill="black", font=title_font)
    draw.text((margin, 100), f"{draft.title or ''} · 共 {len(questions)} 题", fill="#444444", font=small_font)
    draw.text((margin, 132), "与通用答题卡同版式，仅供批改对照", fill="#666666", font=small_font)

    table_top = 190
    row_height = 72
    number_width = 150
    table_width = width - margin * 2
    header_height = 56

    def cell_box(row: int, col: int) -> tuple[int, int, int, int]:
        x0 = margin + (0 if col == 0 else number_width)
        x1 = margin + table_width if col == 1 else margin + number_width
        y0 = table_top + (header_height if row == 0 else header_height + (row - 1) * row_height)
        y1 = y0 + (header_height if row == 0 else row_height)
        return x0, y0, x1, y1

    draw.rectangle([margin, table_top, margin + table_width, table_top + header_height], fill="#f0f0f0", outline="black", width=2)
    draw.text((margin + 34, table_top + 14), "题号", fill="black", font=body_font)
    draw.text((margin + number_width + 20, table_top + 14), "教师答案（带答案）", fill="black", font=body_font)

    for item in questions:
        number = item["number"]
        x0, y0, x1, y1 = cell_box(number, 0)
        draw.rectangle([x0, y0, x1, y1], outline="black", width=2)
        draw.text((x0 + 48, y0 + 18), str(number), fill="black", font=number_font)
        ax0, ay0, ax1, ay1 = cell_box(number, 1)
        draw.rectangle([ax0, ay0, ax1, ay1], outline="black", width=2)
        text = item["answer_text"] or "（见解析）"
        if item["type"] == "choice":
            draw.text((ax0 + 24, ay0 + 14), text, fill="#0b5cad", font=_font(34))
        else:
            font = body_font
            while font.size > 14 and draw.textlength(text, font=font) > (ax1 - ax0 - 40):
                font = _font(font.size - 2)
            draw.text((ax0 + 20, ay0 + 20), text, fill="#0b5cad", font=font)

    draw.text((margin, height - 58), "教师答案卡 · 仅供批改对照 · 每日作业", fill="#777777", font=small_font)
    KEY_DIR.mkdir(parents=True, exist_ok=True)
    path = key_image_file(draft.id)
    image.save(path, format="PNG")
    return path


def plain_text(value: str) -> str:
    """Best-effort readable text for the wrong-book archive (no KaTeX server)."""

    text = _strip_latex(value)
    text = re.sub(r"\\begin\{choices\}|\\end\{choices\}", " ", text)
    text = re.sub(r"\\item\b", " ", text)
    text = re.sub(r"\\[a-zA-Z]+\s*", " ", text)
    text = text.replace("{", "").replace("}", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def question_markdown(question: Question) -> tuple[str, list[str]]:
    """Return (stem markdown, option markdown list) with formulas intact.

    Both the ``choices`` environment and an unambiguous inline ``A．… D．…`` list
    are pulled out of the stem so the wrong book can lay options out itself.
    """

    content = str(question.content or "")
    match = re.search(
        r"\\begin\s*\{\s*choices\s*\}([\s\S]*?)\\end\s*\{\s*choices\s*\}",
        content,
        re.IGNORECASE,
    )
    if match:
        choices = [part.strip() for part in re.split(r"\\item\b", match.group(1)) if part.strip()]
        return (content[: match.start()] + content[match.end():]).strip(), choices[:4]
    parsed = extract_four_inline_options(content)
    if parsed:
        stem, choices = parsed
        return stem.strip(), choices[:4]
    return content.strip(), []


def question_plain(question: Question) -> tuple[str, str]:
    """Return (stem plain text, options plain text) for the wrong book."""

    stem, choices = question_markdown(question)
    return plain_text(stem), plain_choices(choices)


def plain_choices(choices: list[str]) -> str:
    """Best-effort one-line plain rendering of choice options."""

    return "　".join(
        f"{'ABCD'[index]}. {plain_text(part)}" for index, part in enumerate(choices[:4])
    )


def build_blank_answer_sheet_docx() -> bytes:
    """Build the reusable 18-row answer sheet (no date, no pack title)."""

    import io

    from docx import Document
    from docx.enum.table import WD_ALIGN_VERTICAL
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt

    def add_run(paragraph, text, size=10.5, bold=False):
        run = paragraph.add_run(text)
        run.font.name = "微软雅黑"
        run.font.size = Pt(size)
        run.bold = bold
        run._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), "微软雅黑")

    doc = Document()
    section = doc.sections[0]
    section.page_width = Cm(21.0)
    section.page_height = Cm(29.7)
    section.left_margin = Cm(1.4)
    section.right_margin = Cm(1.4)
    section.top_margin = Cm(1.2)
    section.bottom_margin = Cm(1.0)
    style = doc.styles["Normal"]
    style.font.name = "微软雅黑"
    style.font.size = Pt(10.5)
    style.element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")

    paragraph = doc.add_paragraph()
    add_run(paragraph, "每日作业 · 选择填空答题卡", size=16, bold=True)
    paragraph = doc.add_paragraph()
    add_run(paragraph, "通用版 · 每次做作业都用这一张", size=9)
    paragraph = doc.add_paragraph()
    add_run(paragraph, "姓名：____________　班级：____________", size=10)
    paragraph = doc.add_paragraph()
    add_run(
        paragraph,
        "作答要求：选择题只写字母（A/B/C/D）；填空题只写最终答案，解题过程写在题包原稿上。"
        "拍照时答题卡和原稿分开拍：答题卡一张，原稿可多张；保证四角完整、画面平整、光线均匀。",
        size=8.5,
    )

    table = doc.add_table(rows=1, cols=2)
    table.style = "Table Grid"
    table.autofit = False
    widths = [1.4, 16.4]
    header = table.rows[0]
    for index, text in enumerate(["题号", "作答区（只写最终答案）"]):
        cell = header.cells[index]
        cell.width = Cm(widths[index])
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        cell_paragraph = cell.paragraphs[0]
        cell_paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER if index == 0 else WD_ALIGN_PARAGRAPH.LEFT
        add_run(cell_paragraph, text, size=9, bold=True)
    for number in range(1, HOMEWORK_COUNT + 1):
        row = table.add_row()
        row.height = Cm(1.02)
        for index in range(2):
            cell = row.cells[index]
            cell.width = Cm(widths[index])
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        cell_paragraph = row.cells[0].paragraphs[0]
        cell_paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        add_run(cell_paragraph, str(number), size=11, bold=True)
    paragraph = doc.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    add_run(paragraph, "每日作业答题卡 · 共 1 页 / 18 行", size=7.5)
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def export_docx(db: Session, draft: PracticeDraft) -> tuple[bytes, dict]:
    """Student version only: questions, no answers and no answer card."""

    from mathbank.homework_render import build_docx

    return build_docx(db, draft)


def export_pdf(db: Session, draft: PracticeDraft) -> bytes:
    """Student version PDF, rendered with XeLaTeX (LibreOffice fallback)."""

    from mathbank.homework_render import build_pdf

    return build_pdf(db, draft)
