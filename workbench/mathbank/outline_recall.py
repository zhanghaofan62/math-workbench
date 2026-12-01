"""按题干及解析中的词面线索召回末级知识点。

使用字符二元组加权匹配，优先考虑解析里明确提示考查点的句子。
调用方显式指定的范围优先；无可用词面证据时由调用方处理回退。
"""










































from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any, Iterable, Mapping

DEFAULT_TOPN = 120

# 三路证据权重
_W_STATEMENT = 1.2   # 「本题考查 XXX」
_W_STEM = 1.0
_W_ANSWER = 0.45

# 分母平滑：让「倒数」这类 2 字短节点不会因为分母极小拿满分
_DENOM_SMOOTHING = 8.0

_NOISE = re.compile(r"[\s$\\{}^_（）()\[\],，。、；：:;|·．.！!？?“”\"'‘’《》<>—\-]+")
_YEAR_NOISE = re.compile(r"20\d{2}\s*[-—]?\s*\d{0,4}\s*学年?")

# 解析开头常见句式：「本题考查了…」「本题主要考查…」「此题考查…」
_STATEMENT = re.compile(
    r"(?:本题|此题|该题|这题)?(?:主要)?考查(?:了)?([^。；\n]{2,50})"
)


def _bigrams(text: str) -> set[str]:
    """字符二元组。中文短词用二元组足够，不引入分词依赖。"""
    if not text:
        return set()
    cleaned = _NOISE.sub("", text)
    if len(cleaned) < 2:
        return {cleaned} if cleaned else set()
    return {cleaned[i : i + 2] for i in range(len(cleaned) - 1)}


def extract_statement(answer: str) -> str:
    """取解析里的「本题考查 XXX」片段；没有则返回空串。"""
    match = _STATEMENT.search((answer or "")[:800])
    return match.group(1).strip() if match else ""


def _clean_source(source: str) -> str:
    return _YEAR_NOISE.sub("", source or "")


class OutlineRecall:
    """预计算 + 召回的轻量对象。

    1334 个末级点的 bigram 与 IDF 只算一次；每次分类只算题目的 bigram。
    构造成本约 10ms，可全局复用。
    """

    def __init__(self, leaf_points: Iterable[Mapping[str, Any]]) -> None:
        self.leaves: list[dict[str, Any]] = [dict(item) for item in leaf_points]
        self._leaf_bigrams: dict[str, set[str]] = {}
        document_frequency: Counter[str] = Counter()
        for leaf in self.leaves:
            grams = _bigrams(str(leaf.get("path_text") or ""))
            self._leaf_bigrams[str(leaf.get("id") or "")] = grams
            document_frequency.update(grams)
        total = max(len(self.leaves), 1)
        self._idf = {
            gram: math.log((total + 1) / (count + 0.5))
            for gram, count in document_frequency.items()
        }
        self._leaf_idf_total: dict[str, float] = {
            leaf_id: self._idf_sum(grams)
            for leaf_id, grams in self._leaf_bigrams.items()
        }

    def _idf_sum(self, grams: Iterable[str]) -> float:
        return sum(self._idf.get(gram, 1.0) for gram in grams)

    def recall(
        self,
        *,
        content: str,
        answer: str = "",
        source: str = "",
        topn: int = DEFAULT_TOPN,
    ) -> list[dict[str, Any]]:
        """返回按相关度降序的前 ``topn`` 个末级点（附带 ``_recall_score``）。"""
        stem_grams = _bigrams((content or "")[:2000])
        answer_grams = _bigrams((answer or "")[:4000])
        statement_grams = _bigrams(extract_statement(answer or ""))
        if not (stem_grams or answer_grams or statement_grams):
            return []

        scored: list[tuple[float, dict[str, Any]]] = []
        for leaf in self.leaves:
            leaf_id = str(leaf.get("id") or "")
            grams = self._leaf_bigrams.get(leaf_id) or set()
            if not grams:
                continue
            numerator = (
                _W_STEM * self._idf_sum(grams & stem_grams)
                + _W_ANSWER * self._idf_sum(grams & answer_grams)
                + _W_STATEMENT * self._idf_sum(grams & statement_grams)
            )
            if numerator <= 0:
                continue
            score = numerator / (self._leaf_idf_total.get(leaf_id, 0.0) + _DENOM_SMOOTHING)
            scored.append((score, leaf))

        scored.sort(key=lambda item: (-item[0], str(item[1].get("id") or "")))
        picked = scored[: max(1, int(topn))]
        return [{**leaf, "_recall_score": round(score, 6)} for score, leaf in picked]

    def recall_with_report(
        self,
        *,
        content: str,
        answer: str = "",
        source: str = "",
        topn: int = DEFAULT_TOPN,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """召回 + 审计摘要（摘要可直接放进 API 响应或报告）。"""
        leaves = self.recall(content=content, answer=answer, source=source, topn=topn)
        report = {
            "topn": int(topn),
            "candidate_count": len(leaves),
            "total_leaf_points": len(self.leaves),
            "statement": extract_statement(answer or ""),
            "used": bool(leaves),
            "top5": [
                {
                    "id": str(item.get("id") or ""),
                    "title": str(item.get("title") or ""),
                    "score": item.get("_recall_score"),
                }
                for item in leaves[:5]
            ],
        }
        return leaves, report