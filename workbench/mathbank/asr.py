# -*- coding: utf-8 -*-
"""语音转文字（讲义输入卡的语音录入）。

走 SiliconFlow 的 OpenAI 兼容音频转写接口（默认 SenseVoiceSmall）。
未配置密钥、上传内容不合法或接口失败时抛出可读错误，由前端提示改用手打字，
不在服务端伪造识别结果。
"""

from __future__ import annotations

import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

MAX_AUDIO_BYTES = 10 * 1024 * 1024
MIN_AUDIO_BYTES = 512
DEFAULT_MODEL = "FunAudioLLM/SenseVoiceSmall"
SUFFIX_TYPES = {
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".webm": "audio/webm",
    ".ogg": "audio/ogg",
    ".opus": "audio/ogg",
    ".amr": "audio/amr",
    ".flac": "audio/flac",
}
# SenseVoice 有时会带 <|zh|><|NEUTRAL|> 这类控制标记，落库前去掉。
CONTROL_TAG_RE = re.compile(r"<\|[^|<>]{0,40}\|>")


def _credentials() -> tuple[str, str, str]:
    from mathbank import teacher_portal

    if teacher_portal.get_current_teacher() is not None:
        keys = teacher_portal.teacher_ai_keys(teacher_portal.get_current_teacher()["id"])
        if not keys["siliconflow"]:
            raise ValueError("语音输入需要 SiliconFlow API Key，请在「我的 AI 设置」里补充（可选功能）。")
        base = (os.getenv("SILICONFLOW_BASE_URL") or "https://api.siliconflow.cn/v1").rstrip("/")
        return keys["siliconflow"], base, os.getenv("HANDOUT_ASR_MODEL") or DEFAULT_MODEL
    try:
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env")
    except Exception:  # noqa: BLE001
        pass
    key = os.getenv("SILICONFLOW_API_KEY") or ""
    base = (os.getenv("SILICONFLOW_BASE_URL") or "https://api.siliconflow.cn/v1").rstrip("/")
    model = os.getenv("HANDOUT_ASR_MODEL") or DEFAULT_MODEL
    return key, base, model


def clean_transcript(text: str) -> str:
    """去掉控制标记并把连续空白压成单个空格。"""
    value = CONTROL_TAG_RE.sub("", str(text or ""))
    return " ".join(value.split()).strip()


def _audio_type(filename: str, data: bytes) -> tuple[str, str]:
    """校验上传内容，返回（文件名后缀, Content-Type）。"""
    if not data:
        raise ValueError("没有收到音频内容")
    if len(data) < MIN_AUDIO_BYTES:
        raise ValueError("音频太短，请重新录一段")
    if len(data) > MAX_AUDIO_BYTES:
        raise ValueError("音频超过 10MB，请缩短到 3 分钟以内再试")
    suffix = Path(str(filename or "voice.wav")).suffix.lower() or ".wav"
    if suffix not in SUFFIX_TYPES:
        raise ValueError("不支持的音频格式，请重新录音")
    if suffix == ".wav" and not (data[:4] == b"RIFF" and data[8:12] == b"WAVE"):
        raise ValueError("音频内容不是有效的 WAV 文件")
    return suffix, SUFFIX_TYPES[suffix]


def transcribe(data: bytes, filename: str = "voice.wav", timeout: int = 90) -> dict:
    """把一段音频转成文字；返回 {text, model, provider}。"""
    key, base, model = _credentials()
    if not key:
        raise RuntimeError("没有配置 SILICONFLOW_API_KEY，暂时无法语音识别；可以直接打字")
    suffix, content_type = _audio_type(filename, data)

    from mathbank.ai_http import robust_request_post

    try:
        response = robust_request_post(
            f"{base}/audio/transcriptions",
            headers={"Authorization": f"Bearer {key}"},
            files={
                "file": (f"voice{suffix}", data, content_type),
                "model": (None, model),
            },
            timeout=(10, timeout),
        )
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"语音识别请求失败：{type(exc).__name__}") from exc

    if response.status_code != 200:
        request_id = ""
        headers = getattr(response, "headers", None)
        if headers:
            request_id = headers.get("x-siliconcloud-trace-id") or ""
        suffix_text = f"（request_id={request_id}）" if request_id else ""
        raise RuntimeError(f"语音识别接口错误：HTTP {response.status_code}{suffix_text}")

    try:
        body = response.json()
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("语音识别返回的不是合法 JSON") from exc
    text = clean_transcript((body or {}).get("text") or "")
    return {"text": text, "model": model, "provider": "siliconflow"}
