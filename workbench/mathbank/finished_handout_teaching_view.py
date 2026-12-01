"""Independent, read-only teacher handout projection; not an HTTP endpoint.

Render ``source_text`` as one document, never render segment fragments separately:
Markdown tables, fences, lists and containers may cross extraction boundaries.
Offsets are UTF-8 byte offsets, not Python/JavaScript character indices. A future
integration must map offsets to the rendered document without modifying markup,
authorize teacher access, and resolve image assets using the existing safe policy.
Source Markdown is untrusted: sanitize rendered HTML with DOMPurify and never put
source_text directly into innerHTML. Neither an occurrence ID nor a callback status
authorizes a wrong-question write.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from typing import Callable

from mathbank.finished_handout_blocks import (
    Extraction, Segment, _START, extract_finished_handout_blocks,
)

# Bound work *before* invoking the extractor, whose event scans can be quadratic.
# Over-limit documents remain intact but are never claimed to be segmented.
MAX_SOURCE_BYTES = 2 * 1024 * 1024
MAX_SOURCE_LINES = 10000
MAX_CANDIDATE_STARTS = 200


@dataclass(frozen=True)
class AssociationQuery:
    """Server-derived evidence for a trusted, read-only association lookup.

    The callback must independently validate source revision, occurrence identity,
    current bank identity and validity; it must never rely on a client-supplied ID.
    """
    source_key: str
    source_sha256: str
    block_id: str
    block_sha256: str
    start: int
    end: int


@dataclass(frozen=True)
class AssociationStatus:
    identity_verified: bool = False
    validity_verified: bool = False


class TeachingViewError(ValueError):
    """Safe error for callers; contains no file paths or underlying exceptions."""


def build_teaching_view(
    teacher_bytes: bytes,
    *,
    source_key: str,
    association_lookup: Callable[[AssociationQuery], AssociationStatus | None] | None = None,
) -> dict:
    """Build a JSON-compatible projection from already-read teacher UTF-8 bytes.

    The callback is a *trusted server-side* read-only dependency, not client data.
    Callback assertions are not independently validated by this core; write
    permission is always false. Lookup failures never expose exceptions or paths.
    Over-limit input is returned intact as one unsegmented, non-writable segment.
    The caller must bound transport/memory independently before reading bytes.
    """
    try:
        if not isinstance(teacher_bytes, bytes) or not isinstance(source_key, str) or not source_key:
            raise ValueError('invalid input')
        source_text = teacher_bytes.decode('utf-8')
        source_key_bytes = source_key.encode('utf-8')
        over_limit = len(teacher_bytes) > MAX_SOURCE_BYTES
        if not over_limit:
            lines = source_text.splitlines()
            over_limit = (len(lines) > MAX_SOURCE_LINES or
                          sum(bool(_START.match(line)) for line in lines) > MAX_CANDIDATE_STARTS)
        if over_limit:
            digest = hashlib.sha256(teacher_bytes).hexdigest()
            extraction = Extraction(digest, (Segment('other', 0, len(teacher_bytes), teacher_bytes),))
        else:
            extraction = extract_finished_handout_blocks(teacher_bytes, source_key=source_key)
    except Exception:
        raise TeachingViewError('教师版内容无效或无法解析') from None

    segments = []
    for part in extraction.segments:
        part_hash = hashlib.sha256(part.raw).hexdigest()
        # Other segments also have revision-scoped occurrence IDs, in a namespace
        # separate from extractor question IDs; these do not identify bank questions.
        block_id = part.block_id or 'fho-' + hashlib.sha256(
            source_key_bytes + b'\0' + bytes.fromhex(extraction.source_sha256)
            + b'\0' + str(part.start).encode('ascii')
        ).hexdigest()
        association = 'pending_review'
        if part.kind == 'question' and not part.reasons and association_lookup is not None:
            query = AssociationQuery(source_key, extraction.source_sha256, block_id,
                                     part_hash, part.start, part.end)
            try:
                result = association_lookup(query)
                if (isinstance(result, AssociationStatus)
                        and result.identity_verified is True
                        and result.validity_verified is True):
                    association = 'candidate_from_trusted_lookup_not_independently_validated'
            except Exception:
                pass
        segments.append({
            'kind': part.kind,
            'block_id': block_id,
            'byte_start': part.start,
            'byte_end': part.end,
            'raw': part.raw.decode('utf-8'),
            'content_sha256': part_hash,
            'label': part.label,
            'reasons': list(part.reasons),
            'association_status': association if part.kind != 'other' else 'not_applicable',
            'can_write_wrong_question': False,
        })
    has_blocks = any(part.kind != 'other' for part in extraction.segments)
    return {
        'source_sha256': extraction.source_sha256,
        'source_text': source_text,
        'segments': segments,
        'recognition_status': ('extraction_skipped_resource_limit' if over_limit else
                               'recognized_candidates' if has_blocks else
                               'no_questions_recognized' if source_text.strip() else 'empty'),
        'display_mode': 'whole_document_with_range_markers',
        'display_notice': '请整体展示原文；范围仅供定位，不可将片段独立渲染。须净化渲染结果，不可直接赋值 innerHTML。关联状态仅供核对，不能用于写错题。',
        'can_write_wrong_question': False,
    }
