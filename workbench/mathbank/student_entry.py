# -*- coding: utf-8 -*-
"""学生入口（上传作业）二维码：讲义末页、作业卷子末尾共用同一张码。

学生扫这张码进 ``/student/``：填上自己的名字，首页就是「上传作业」——把写完的
作业拍清楚传上来；页面顶部还能切到「每日闯关」做题。**全班共用一张**，不按学生
或某一份作业区分，所以这里只认一个固定入口地址，不生成带 token 的链接。

地址来源（优先级从高到低）：

1. 环境变量 ``STUDENT_ENTRY_URL``；
2. ``MATHBANK_PUBLIC_BASE_URL`` + ``/student/``；
3. 没有可用的明确配置时留空，不生成二维码。

本机地址（127.0.0.1 / localhost / 0.0.0.0）手机扫了打不开，一律当作没配。
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

STUDENT_ENTRY_PATH = "/student/"
# 向后兼容：保留空值，不向旧部署地址回退。
DEFAULT_STUDENT_ENTRY_URL = ""


def public_url(value: str) -> str:
    """本机地址扫了打不开（老师在外面用手机），当作没配。"""
    value = str(value or "").strip().rstrip("/")
    if not value:
        return ""
    lowered = value.lower()
    if "127.0.0.1" in lowered or "localhost" in lowered or lowered.startswith("http://0.0.0.0"):
        return ""
    return value


def _tidy(url: str) -> str:
    """学生入口统一带结尾斜杠（…/student → …/student/），和老师发群里的地址一致。"""
    return url + "/" if url.endswith(STUDENT_ENTRY_PATH.rstrip("/")) else url


def entry_url() -> str:
    """从环境里解析学生入口；没有可用公网地址时返回空串。"""
    for key in ("STUDENT_ENTRY_URL", "MATHBANK_PUBLIC_BASE_URL"):
        value = public_url(os.environ.get(key) or "")
        if not value:
            continue
        if value.endswith(STUDENT_ENTRY_PATH.rstrip("/")):
            return _tidy(value)  # 已经是 …/student，别拼成 /student/student/
        return value + STUDENT_ENTRY_PATH
    return ""


def entry_url_or_default() -> str:
    """印在纸上的地址：环境没配也退回固定公网入口，绝不印空码。"""
    return entry_url() or DEFAULT_STUDENT_ENTRY_URL


def qr_png(url: str, target: Path) -> Path:
    """按地址生成二维码 PNG（同一地址复用同一张图，重排不会越堆越多）。

    二维码只是展示辅助：生成失败交给调用方决定是降级还是照常出卷。
    """
    import qrcode

    if not url:
        raise ValueError("未配置学生入口地址")
    target = Path(target)
    if target.is_file() and target.stat().st_size > 0:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    qrcode.make(url, box_size=8, border=2).save(str(target), "PNG")
    return target


def qr_for(target: Path) -> tuple[Path | None, str]:
    """卷子首页那张码：返回 ``(PNG 路径, 入口地址)``；生成失败返回 ``(None, 地址)``。

    作业 PDF（``written_homework``）与作业错题 Word 的学生版共用这一份缓存与地址口径，
    纸面地址永远取 ``entry_url_or_default()``，不在这里另拼一份。
    """
    url = entry_url_or_default()
    if not url:
        return None, ""
    try:
        return qr_png(url, Path(target)), url
    except Exception as exc:  # noqa: BLE001 - 少一个码不拦出卷
        print(f"[学生入口二维码] 生成失败 {url}: {type(exc).__name__}: {exc}", flush=True)
        return None, url


def cached_qr(directory: Path) -> tuple[Path | None, str]:
    """按入口地址缓存的二维码：同一地址共用一张 PNG，换地址才会多一张。"""

    url = entry_url_or_default()
    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:10]
    return qr_for(Path(directory) / f"student_entry_qr_{digest}.png")