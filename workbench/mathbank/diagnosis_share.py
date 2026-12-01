# -*- coding: utf-8 -*-
"""作业批改报告的家长只读分享：签名令牌、只读数据裁剪与图片白名单。

分享链接形如 ``https://<public>/diagnosis-share/<diagnosis>-<student>-<sig>``。
签名只用本机 LOCAL_TOKEN 做 HMAC，不建表、不升 schema；同一个报告多次复制得到同一个链接。
家长页面只能读：只放行 GET，数据只含本次作业的结论、逐题明细和老师备注；学生照片走
带令牌的白名单资源接口，不能拿链接去翻其它 uploads 文件。
"""

from __future__ import annotations

import copy
import hashlib
import hmac
import re
from urllib.parse import quote

STUDENT_IMAGE_RE = re.compile(r"/static/[^\s\"')]+")
MARKDOWN_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\((/static/[^)\s]+)\)")
HTML_IMAGE_RE = re.compile(r'src="(/static/[^"]+)"')


def share_token(student_id: int, diagnosis_id: int, secret: str) -> str:
    payload = f"{int(diagnosis_id)}-{int(student_id)}"
    signature = hmac.new(str(secret or "").encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
    return f"{payload}-{signature}"


def parse_share_token(token: str, secret: str) -> tuple[int, int] | None:
    """返回 ``(student_id, diagnosis_id)``；签名不对或格式不对返回 None。"""

    parts = str(token or "").strip().split("-")
    if len(parts) != 3 or not parts[0].isdigit() or not parts[1].isdigit():
        return None
    diagnosis_id, student_id, signature = parts
    expected = hmac.new(
        str(secret or "").encode("utf-8"), f"{diagnosis_id}-{student_id}".encode("utf-8"), hashlib.sha256
    ).hexdigest()[:32]
    if not hmac.compare_digest(signature, expected):
        return None
    return int(student_id), int(diagnosis_id)


def asset_paths(report: dict) -> set[str]:
    """这份报告真正引用到的静态图片路径（去掉 ?v= 查询串）。"""

    paths: set[str] = set()
    paper = report.get("paper_diagnosis") if isinstance(report, dict) else None
    if not isinstance(paper, dict):
        return paths
    for row in paper.get("question_rows") or []:
        if not isinstance(row, dict):
            continue
        url = str(row.get("image_url") or "").split("?")[0]
        if url.startswith("/static/"):
            paths.add(url)
        for match in STUDENT_IMAGE_RE.finditer(str(row.get("stem") or "")):
            path = match.group(0).split("?")[0]
            if path.startswith("/static/"):
                paths.add(path)
    return paths


def _asset_url(base: str, path: str) -> str:
    return base + quote(str(path).split("?")[0], safe="")


def _rewrite_stem(stem: str, base: str) -> str:
    text = MARKDOWN_IMAGE_RE.sub(
        lambda match: f"![{match.group(1)}]({_asset_url(base, match.group(2))})",
        str(stem or ""),
    )
    return HTML_IMAGE_RE.sub(lambda match: f'src="{_asset_url(base, match.group(1))}"', text)


def share_report_payload(payload: dict, token: str) -> dict | None:
    """裁剪出家长可见的报告；只有普通作业报告支持分享。"""

    if not isinstance(payload, dict):
        return None
    paper = payload.get("paper_diagnosis")
    if not isinstance(paper, dict) or str(paper.get("mode") or "") != "homework":
        return None
    paper = copy.deepcopy(paper)
    base = f"/diagnosis-share/{token}/asset?path="
    for row in paper.get("question_rows") or []:
        if not isinstance(row, dict):
            continue
        image_url = str(row.get("image_url") or "")
        if image_url:
            row["image_url"] = _asset_url(base, image_url)
        row["stem"] = _rewrite_stem(row.get("stem") or "", base)
    return {
        "student": copy.deepcopy(payload.get("student") or {}),
        "generated_at": payload.get("generated_at") or "",
        "diagnosis_id": payload.get("diagnosis_id"),
        "paper_diagnosis": paper,
        "teacher_note": str(payload.get("teacher_note") or ""),
        "teacher_note_updated_at": payload.get("teacher_note_updated_at") or "",
        # 普通作业报告已去掉这些章节；保留空数组，前端渲染函数不会因缺字段报错。
        "overview": {"question_count": 0},
        "abilities": [],
        "display_abilities": [],
        "ability_evidence_rows": [],
        "knowledge_points": [],
        "priority_weak_points": [],
        "mastered_point_rows": [],
        "first_attempt_trend": [],
        "lesson_plan": [],
        "point_advice": [],
        "ability_advice": [],
        "parent_message_display": "",
        "student_message": "",
    }
