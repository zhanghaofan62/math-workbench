"""Lossless, conservative extraction from a *teacher* finished Markdown document.

This module does no I/O and does not consult report.json, a plan, or a database.
Input is UTF-8 bytes, not a file path. Offsets are half-open byte offsets in that
exact input. ``segments`` partition the input, including all non-question text.
A candidate marked ``review`` is NOT safe for automatic matching. A ``question``
with ``detail_unverified`` has an explicitly delimited stem and answer, but its
undelimited detail may contain non-question prose and must not be treated as
verified detail or used as evidence without review.
IDs identify an occurrence in this exact source revision, not a bank question;
they deliberately change when the source bytes or source_key change.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re


@dataclass(frozen=True)
class Segment:
    kind: str                    # other, question, review
    start: int
    end: int
    raw: bytes
    block_id: str | None = None
    label: str | None = None
    stem: bytes = b""
    answer: bytes = b""
    detail: bytes = b""
    reasons: tuple[str, ...] = ()

    @property
    def stem_content(self) -> bytes:
        """Stem without its explicit starting label and surrounding whitespace.

        This is a derived view; ``stem`` and ``raw`` remain untouched.
        """
        if not self.label:
            return b''
        prefix = self.label.encode('utf-8')
        if not self.stem.startswith(prefix):
            return b''
        return self.stem[len(prefix):].decode('utf-8').strip().encode('utf-8')


@dataclass(frozen=True)
class Extraction:
    source_sha256: str
    segments: tuple[Segment, ...]

    @property
    def blocks(self) -> tuple[Segment, ...]:
        return tuple(s for s in self.segments if s.kind != "other")


_START = re.compile(r'^\*\*(?:(练习|例|变式)\s*(\d+)|(\d+)[．.、])\*\*')
_DIV = re.compile(r'^\s*:{3,}\s*\{custom-style="(Exam Answer|Answer)"\}\s*$')
_CLOSE = re.compile(r'^\s*:{3,}\s*$')
_HEADING = re.compile(r'^#{1,6}\s+')
_DETAIL = re.compile(r'^\s*\*\*【详解】\*\*')
_FENCE = re.compile(r'^\s*(`{3,}|~{3,})')


def extract_finished_handout_blocks(data: bytes, *, source_key: str) -> Extraction:
    """Partition UTF-8 bytes into source-ordered segments; never infer bank IDs.

    ``source_key`` is a caller-provided stable document identity. It is required
    to distinguish identical documents; changing it or the source revision changes
    occurrence IDs. Invalid UTF-8 and empty keys are rejected, never normalized.
    ``stem``, ``answer``, ``detail`` are exact slices, with markers intact.
    Candidate fields need not cover interstitial whitespace; ``raw`` always does.
    """
    if not isinstance(data, bytes):
        raise TypeError("data must be bytes")
    if not isinstance(source_key, str) or not source_key:
        raise ValueError("source_key must be nonempty")
    text = data.decode('utf-8')
    lines = text.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line.encode('utf-8')))
    digest = hashlib.sha256(data).hexdigest()
    # Collect structural events only outside fenced code and answer containers.
    events = []
    in_answer = False
    fence = None
    for i, line in enumerate(lines):
        s = line.rstrip('\r\n')
        fm = _FENCE.match(s)
        if fm:
            token = fm.group(1)
            if fence is None:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence):
                fence = None
            continue
        if fence is not None:
            continue
        if in_answer:
            if _CLOSE.match(s):
                events.append((i, 'close', None))
                in_answer = False
            elif _DIV.match(s):
                events.append((i, 'nested', None))
            continue
        match = _START.match(s)
        if match:
            events.append((i, 'start', match.group(0)))
        elif _DIV.match(s):
            events.append((i, 'answer', None))
            in_answer = True
        elif _DETAIL.match(s):
            events.append((i, 'detail', None))
        elif _HEADING.match(s):
            events.append((i, 'heading', None))
    segments = []
    cursor = 0
    starts = [j for j, event in enumerate(events) if event[1] == 'start']
    for event_index in starts:
        line_index, _, label = events[event_index]
        begin = offsets[line_index]
        if begin < cursor:
            continue
        stop_event = next((e for e in events[event_index + 1:] if e[1] in ('start', 'heading')), None)
        limit = offsets[stop_event[0]] if stop_event else len(data)
        relevant = [e for e in events[event_index + 1:] if offsets[e[0]] < limit]
        answers = [e for e in relevant if e[1] == 'answer']
        details = [e for e in relevant if e[1] == 'detail']
        reasons = []
        answer_start = offsets[answers[0][0]] if answers else limit
        closes = [e for e in relevant if e[1] == 'close' and offsets[e[0]] > answer_start]
        answer_end = offsets[closes[0][0] + 1] if closes else answer_start
        if not answers:
            reasons.append('missing_answer_container')
        elif not closes:
            reasons.append('unclosed_answer_container')
        if len(answers) > 1 or len(closes) > 1 or any(e[1] == 'nested' for e in relevant):
            reasons.append('ambiguous_answer_container')
        detail_start = offsets[details[0][0]] if details else answer_end
        if len(details) > 1 or (details and detail_start < answer_end):
            reasons.append('ambiguous_detail')
        # Exam answer container is explicitly closed: trailing prose is outside.
        is_exam = bool(answers and 'Exam Answer' in lines[answers[0][0]])
        if is_exam and closes and not details:
            end = answer_end
            detail_start = end
        else:
            end = limit
            if details:
                reasons.append('detail_unverified')
            elif closes:
                # Do not attach unmarked material after the answer to the question.
                end = answer_end
                detail_start = end
        stem_bytes = data[begin:answer_start]
        if not stem_bytes[len(label.encode('utf-8')):].strip():
            reasons.append('missing_stem')
        # A text-only extractor cannot establish whether the original Word had
        # answer figures. An explicit figure reference without a local anchor is
        # therefore a review condition, not proof that the figure was absent.
        if closes and not data[offsets[answers[0][0] + 1]:offsets[closes[0][0]]].strip():
            reasons.append('empty_answer_container')
        for part_name, part in (('stem', stem_bytes), ('answer', data[answer_start:answer_end]), ('detail', data[detail_start:end])):
            part_text = part.decode('utf-8')
            if re.search(r'如图|见图|图中|下图|上图', part_text) and not re.search(r'!\[|<img\b|\\\\includegraphics', part_text, re.I):
                reasons.append(part_name + '_figure_reference_without_anchor')
        if cursor < begin:
            segments.append(Segment('other', cursor, begin, data[cursor:begin]))
        identity = hashlib.sha256(source_key.encode('utf-8') + b'\0' + bytes.fromhex(digest) + b'\0' + str(begin).encode('ascii')).hexdigest()
        detail = data[detail_start:end]
        if is_exam and answer_end > answer_start:
            # Exam details live inside the answer container, not after it.
            detail_at = data.find('【详解】'.encode('utf-8'), answer_start, answer_end)
            if detail_at >= 0:
                detail = data[detail_at:answer_end]
        hard_reasons = [reason for reason in reasons if reason != 'detail_unverified']
        segments.append(Segment('review' if hard_reasons else 'question', begin, end, data[begin:end],
                                'fhb-' + identity, label, data[begin:answer_start],
                                data[answer_start:answer_end], detail, tuple(reasons)))
        cursor = end
    if cursor < len(data):
        segments.append(Segment('other', cursor, len(data), data[cursor:]))
    return Extraction(digest, tuple(segments))
