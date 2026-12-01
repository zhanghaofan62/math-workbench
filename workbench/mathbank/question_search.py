"""Shared multi-term substring search for question-bank interfaces."""

from __future__ import annotations

import re

from sqlalchemy import and_, or_

from mathbank.database import Question


QUESTION_SEARCH_FIELDS = (
    Question.content,
    Question.source,
    Question.source_file,
    Question.answer_markdown,
    Question.review,
    Question.tags,
    Question.category_compulsory,
    Question.category_chapter,
    Question.category_knowledge,
)

_IMAGE_MARKDOWN = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK_MARKDOWN = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_INCLUDEGRAPHICS = re.compile(r"\\includegraphics(?:\[[^\]]*\])?\{[^}]*\}")
_HTML_IMAGE = re.compile(r"<img\b[^>]*>", re.IGNORECASE)
_TIKZ_BLOCK = re.compile(r"\\begin\{tikzpicture\}.*?\\end\{tikzpicture\}", re.DOTALL)

# 来源里的「2025-2026学年」「2024-2025学年度」是书名/讲义名的一部分，不是题目年份。
# 老师按「26」「2026」搜来源时，这一段里的 26/2026 不能算命中，否则 2025 年的讲义题
# （题干写（2025·…·一模））会因为文件名含 2025-2026 而被搜出来。
_SCHOOL_YEAR_SPAN = re.compile(r"20\d{2}\s*[-–—~～至到]\s*20\d{2}\s*学年度?")
_PURE_YEAR_TERM = re.compile(r"^(?:\d{2}|\d{4})$")


def _source_year_text(value: object, term: str) -> str:
    """Return the source text with school-year spans hidden for a year term."""

    text = str(value or "")
    if text and _PURE_YEAR_TERM.fullmatch(term):
        text = _SCHOOL_YEAR_SPAN.sub(" ", text)
    return text



def split_question_search_terms(search_text: str | None) -> list[str]:
    """Split a search string on whitespace; each non-empty term is required."""
    return [term for term in str(search_text or "").split() if term]


def _literal_like_pattern(term: str) -> str:
    escaped_term = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped_term}%"


def field_search_filter(field, search_text: str | None):
    """Match every term as a literal substring within one SQL text field."""
    terms = split_question_search_terms(search_text)
    if not terms:
        return None

    return and_(
        *(
            field.ilike(_literal_like_pattern(term), escape="\\")
            for term in terms
        )
    )


def source_matches_terms(*values: object, search_text: str | None) -> bool:
    """True when every term occurs in one of ``values`` (source / source_file).

    A pure year term (``26`` / ``2026``) is checked against text with any
    ``20XX-XXXX学年`` span removed, so a handout named ``…2025-2026学年…``
    does not satisfy a ``26`` search for a 2025 paper.
    """
    terms = split_question_search_terms(search_text)
    if not terms:
        return True
    texts = [str(value or "") for value in values]
    for term in terms:
        target_fn = (lambda t: _source_year_text(t, term)) if _PURE_YEAR_TERM.fullmatch(term) else (lambda t: t)
        if not any(term.casefold() in target_fn(text).casefold() for text in texts):
            return False
    return True


def question_search_filter(search_text: str | None):
    """Return an AND-of-ORs substring filter across question search fields.

    Every whitespace-separated term must occur in at least one searchable
    field. SQL LIKE metacharacters are escaped so the input remains literal.

    This is only a candidate pre-filter: asset URLs such as
    ``![](/static/uploads/be8f5fb036264e9094bd494576ff37b0.png)`` still reach
    the SQL comparison, so callers that need exact user-visible matching must
    refine the candidates with :func:`apply_question_search`.
    """
    terms = split_question_search_terms(search_text)
    if not terms:
        return None

    term_filters = [
        or_(*(field_search_filter(field, term) for field in QUESTION_SEARCH_FIELDS))
        for term in terms
    ]
    return and_(*term_filters)


def searchable_text(value: object, *, term: str | None = None) -> str:
    """Return the text a user can actually read inside one stored field.

    Image and link targets are dropped (their alt/link text is kept) so that
    random hex fragments of upload file names can never make a question match
    a keyword search. Inline TikZ source is drawing code, not readable text.

    ``term`` (when a pure year) additionally hides ``20XX-XXXX学年`` spans so a
    handout file name like ``…2025-2026学年…`` cannot answer a ``2026`` keyword.
    """

    text = str(value or "")
    if not text:
        return text
    if "![" in text or "](" in text:
        text = _IMAGE_MARKDOWN.sub(lambda match: f" {match.group(1)} ", text)
        text = _LINK_MARKDOWN.sub(lambda match: f" {match.group(1)} ", text)
    if "\\includegraphics" in text:
        text = _INCLUDEGRAPHICS.sub(" ", text)
    if "<" in text and "<img" in text.lower():
        text = _HTML_IMAGE.sub(" ", text)
    if "\\begin{tikzpicture}" in text:
        text = _TIKZ_BLOCK.sub(" ", text)
    if term and _PURE_YEAR_TERM.fullmatch(term):
        text = _SCHOOL_YEAR_SPAN.sub(" ", text)
    return text


def question_matches_terms(fields, terms: list[str]) -> bool:
    """True when every term occurs as a substring of some readable field."""

    folded_terms = [term.casefold() for term in terms if term]
    if not folded_terms:
        return True
    for term in folded_terms:
        if not any(
            term in searchable_text(value, term=term).casefold()
            for value in fields
        ):
            return False
    return True


def apply_source_filter(query, search_text: str | None):
    """Narrow ``query`` by a source-box search, ignoring school-year spans.

    The source box searches both ``Question.source`` and ``Question.source_file``;
    every whitespace-separated term must occur in at least one of them. A pure
    year term (``26`` / ``2026``) is ignored inside ``20XX-XXXX学年`` spans so a
    2025 handout named ``…-2025-2026学年…`` is not mistaken for a 2026 paper.
    """
    terms = split_question_search_terms(search_text)
    if not terms:
        return query

    sql_filter = or_(
        *(
            or_(
                field_search_filter(Question.source, term),
                field_search_filter(Question.source_file, term),
            )
            for term in terms
        )
    )
    candidates = (
        query.filter(sql_filter)
        .with_entities(Question.id, Question.source, Question.source_file)
        .all()
    )
    rejected = [
        row[0]
        for row in candidates
        if not source_matches_terms(row[1], row[2], search_text=search_text)
    ]
    narrowed = query.filter(sql_filter)
    if rejected:
        narrowed = narrowed.filter(~Question.id.in_(rejected))
    return narrowed


def apply_question_search(query, search_text: str | None, extra_ids=()):
    """Narrow ``query`` to questions whose readable text matches every term.

    The SQL pre-filter keeps the existing index-free scan cheap, then rows whose
    only hits live inside asset URLs are removed. ``extra_ids`` stays matched
    regardless of the text (used by the ``#序号`` shortcut).
    """

    terms = split_question_search_terms(search_text)
    if not terms:
        return query

    superset = question_search_filter(search_text)
    pinned_ids = {int(value) for value in extra_ids if int(value or 0) > 0}
    if pinned_ids:
        superset = or_(superset, Question.id.in_(sorted(pinned_ids)))

    candidates = (
        query.filter(superset)
        .with_entities(Question.id, *QUESTION_SEARCH_FIELDS)
        .all()
    )
    rejected = [
        row[0]
        for row in candidates
        if row[0] not in pinned_ids and not question_matches_terms(row[1:], terms)
    ]

    narrowed = query.filter(superset)
    if rejected:
        narrowed = narrowed.filter(~Question.id.in_(rejected))
    return narrowed
