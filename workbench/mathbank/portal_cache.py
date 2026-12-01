"""学生答题端热点缓存（教师测试版二期）。

为什么需要：上课开始时全班同时扫码，`/api/cloud/game/portal/current` 与
`/api/cloud/game/portal/login` 都会把近 5 天题包的 JSON 全量解析一遍。
60 个学生同时进来就是 60 次大 JSON 解析，实测 P50 4 秒，学生以为页面坏了。

这里只缓存**瘦索引**（姓名 → 验证码 → assignment_id，以及题目数），不缓存
题包正文，内存占用可控；键带 package_version，重新发布自然失效。
"""
from __future__ import annotations

import threading
import time

TTL_SECONDS = 300.0
MAX_ENTRIES = 256

_LOCK = threading.Lock()
_STORE: dict = {}


def get(key):
    with _LOCK:
        item = _STORE.get(key)
        if item is None:
            return None
        expires_at, value = item
        if expires_at < time.time():
            _STORE.pop(key, None)
            return None
        return value


def put(key, value) -> None:
    with _LOCK:
        now = time.time()
        if len(_STORE) >= MAX_ENTRIES:
            for stale in [k for k, v in _STORE.items() if v[0] < now]:
                _STORE.pop(stale, None)
            while len(_STORE) >= MAX_ENTRIES:
                _STORE.pop(next(iter(_STORE)))
        _STORE[key] = (now + TTL_SECONDS, value)


def clear() -> None:
    with _LOCK:
        _STORE.clear()


def stats() -> dict:
    with _LOCK:
        now = time.time()
        live = sum(1 for expires_at, _ in _STORE.values() if expires_at >= now)
        return {"entries": len(_STORE), "live": live, "ttl_seconds": TTL_SECONDS}

_BUILD_LOCKS: dict = {}
_BUILD_LOCKS_LOCK = threading.Lock()


def get_or_build(key, loader):
    """同一键只让一个线程构建，其余等待结果。

    上课开场 60 个学生同时扫码时，如果没有这把锁，60 个线程会各自把同一份
    题包解析一遍（实测冷启动 P50 2.9 秒）；加锁后只有一次解析。
    """
    value = get(key)
    if value is not None:
        return value
    with _BUILD_LOCKS_LOCK:
        build_lock = _BUILD_LOCKS.setdefault(key, threading.Lock())
    with build_lock:
        value = get(key)          # 等锁期间可能已被别人建好
        if value is not None:
            return value
        value = loader()
        put(key, value)
        return value
