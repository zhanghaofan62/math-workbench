"""Build and deliver the compact report for the 14:00 BKT publication run."""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from mathbank.paths import PROJECT_ROOT, SYSTEM_GENERATED_DIR


BEIJING = dt.timezone(dt.timedelta(hours=8))
REPORT_DIR = SYSTEM_GENERATED_DIR / "bkt_publication_reports"
MAX_WECHAT_CHARS = 1900
# WeChat delivery is opt-in: the scheduled publication flow only writes the local
# TXT report unless MATHBANK_BKT_WECHAT_REPORT is explicitly enabled.
WECHAT_DELIVERY_ENABLED = os.environ.get(
    "MATHBANK_BKT_WECHAT_REPORT", ""
).strip().lower() in {"1", "true", "yes", "on"}


def _short(value: Any, limit: int = 220) -> str:
    text = str(value or "").replace("\r", " ").replace("\n", " ").strip()
    return text[:limit] + ("..." if len(text) > limit else "")


def build_publication_report(result: dict[str, Any], *, generated_at: dt.datetime | None = None) -> str:
    """Return a short Chinese report suitable for one WeChat text message."""

    generated_at = generated_at or dt.datetime.now(BEIJING)
    job_date = _short(result.get("job_date") or generated_at.date().isoformat(), 32)
    students = result.get("students") if isinstance(result.get("students"), list) else []
    published = [item for item in students if isinstance(item, dict) and item.get("status") == "published"]
    skipped = [item for item in students if isinstance(item, dict) and item.get("status") == "skipped"]
    failed = [
        item for item in students
        if isinstance(item, dict) and item.get("status") not in {"published", "skipped"}
    ]
    lines = [
        "BKT 14:00 题包发布报告",
        f"题包日期：{job_date}（北京时间）",
        f"任务状态：{_short(result.get('status') or '未知', 40)}；阶段：{_short(result.get('stage') or '未知', 40)}",
        "",
        f"成功发布（{len(published)} 人）：",
    ]
    if published:
        for item in published:
            name = _short(item.get("student_name") or f"学生#{item.get('student_id') or '未知'}", 60)
            count = int(item.get("question_count") or 0)
            lines.append(f"- {name}：{count} 题")
    else:
        lines.append("- 无")

    if skipped:
        lines.extend(["", f"保留/跳过（{len(skipped)} 人）："])
        for item in skipped:
            name = _short(item.get("student_name") or f"学生#{item.get('student_id') or '未知'}", 60)
            lines.append(f"- {name}：{_short(item.get('error') or '沿用原题包', 180)}")

    lines.extend(["", f"失败或待处理（{len(failed)} 人）："])
    if failed:
        for item in failed:
            name = _short(item.get("student_name") or f"学生#{item.get('student_id') or '未知'}", 60)
            reason = item.get("error") or item.get("stage") or item.get("status") or "原因未提供"
            lines.append(f"- {name}：{_short(reason)}")
    else:
        lines.append("- 无")

    if not students and (result.get("error") or result.get("scheduler_exception")):
        lines.extend(["", f"任务失败：{_short(result.get('error') or result.get('scheduler_exception'))}"])

    report = "\n".join(lines)
    if len(report) <= MAX_WECHAT_CHARS:
        return report
    return report[: MAX_WECHAT_CHARS - 20].rstrip() + "\n（报告过长，详情见本地文件）"


def write_publication_report(
    result: dict[str, Any],
    *,
    report_text: str | None = None,
    generated_at: dt.datetime | None = None,
) -> Path:
    """Persist the same compact report that is sent to WeChat."""

    generated_at = generated_at or dt.datetime.now(BEIJING)
    job_date = _short(result.get("job_date") or generated_at.date().isoformat(), 32)
    stamp = generated_at.strftime("%Y%m%d-%H%M%S")
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    path = REPORT_DIR / f"BKT题包发布报告-{job_date}-{stamp}.txt"
    suffix = 2
    while path.exists():
        path = REPORT_DIR / f"BKT题包发布报告-{job_date}-{stamp}-{suffix}.txt"
        suffix += 1
    path.write_text(report_text or build_publication_report(result, generated_at=generated_at), encoding="utf-8-sig")
    return path


def deliver_publication_report(result: dict[str, Any]) -> dict[str, Any]:
    """Write one local publication report; WeChat delivery is disabled by default."""

    generated_at = dt.datetime.now(BEIJING)
    report_text = build_publication_report(result, generated_at=generated_at)
    path = write_publication_report(result, report_text=report_text, generated_at=generated_at)
    delivery = {"success": False, "code": "OFFLINE"}
    return {
        "path": str(path),
        "recipient": "文件传输助手",
        "text_length": len(report_text),
        "wechat": delivery,
    }

