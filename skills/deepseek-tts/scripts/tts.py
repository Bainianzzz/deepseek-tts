#!/usr/bin/env python3
"""DeepSeek TTS, single-request synthesis.

Usage: tts.py <text|-> <output file> [voice_id]

- voice_id defaults to stella (female)
- output format inferred from the output suffix: .pcm/.raw -> pcm, otherwise wav
- filter_markdown is always sent as true, so the server strips Markdown before reading
- text "-" means read from stdin
- requires the DEEPSEEK_API_KEY environment variable

Standard library only, Python 3.8+.
"""
from __future__ import annotations

import http.client
import json
import os
import sys
import time
import urllib.error
import urllib.request
from typing import NoReturn

API_URL = "https://api.deepseek.com/v1/tools/tts"
TIMEOUT = 300  # 秒；长文本合成可能耗时较久
RETRY_CODES = {429, 503, 504}
MAX_ATTEMPTS = 3


def fail(msg: str, code: int = 1) -> NoReturn:
    print(f"error: {msg}", file=sys.stderr)
    raise SystemExit(code)


def error_detail(raw: bytes) -> str:
    """Flatten an error response into one line, preferring error.code / error.message."""
    body = raw.decode("utf-8", "replace").strip()
    try:
        err = json.loads(body).get("error")
    except (ValueError, AttributeError):
        err = None
    if isinstance(err, dict):
        parts = [str(err[k]) for k in ("code", "message") if err.get(k)]
        if parts:
            body = " — ".join(parts)
    return body[:500]


def pick_format(out_path: str) -> str:
    suffix = os.path.splitext(out_path)[1].lower().lstrip(".")
    return "pcm" if suffix in ("pcm", "raw") else "wav"


def read_text(arg: str) -> str:
    return sys.stdin.read() if arg == "-" else arg


def synthesize(text: str, voice: str, fmt: str, api_key: str) -> bytes:
    req = urllib.request.Request(
        API_URL,
        data=json.dumps(
            {"text": text, "voice_id": voice, "format": fmt, "filter_markdown": True},
            ensure_ascii=False,
        ).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json; charset=utf-8",
        },
    )
    for attempt in range(1, MAX_ATTEMPTS + 1):
        err = ""  # 非空表示本次失败且可重试
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                audio = resp.read()
            if audio:
                return audio
            err = "got 0 bytes of audio"
        except urllib.error.HTTPError as e:
            detail = f"HTTP {e.code} {error_detail(e.read())}".strip()
            if e.code == 400:
                fail(
                    "HTTP 400 request rejected: empty text / failed content moderation / "
                    "invalid parameter; fix the text or voice_id, don't resend as-is\n" + detail
                )
            if e.code not in RETRY_CODES:
                fail(detail)
            err = detail
        except (urllib.error.URLError, http.client.HTTPException, OSError) as e:
            # 连接失败/超时/响应中途断开：整段重试，不交付半截音频。
            err = str(e)

        if attempt == MAX_ATTEMPTS:
            fail(f"synthesis failed after {MAX_ATTEMPTS} attempts: {err}")
        print(f"retry {attempt}/{MAX_ATTEMPTS - 1}: {err}", file=sys.stderr)
        time.sleep(2 * attempt)
    raise AssertionError("unreachable")


def main(argv: list[str]) -> int:
    if not 3 <= len(argv) <= 4:
        print("usage: tts.py <text|-> <output file> [voice_id]", file=sys.stderr)
        return 2

    text_arg, out_path = argv[1], argv[2]
    voice = argv[3] if len(argv) > 3 else "stella"
    fmt = pick_format(out_path)

    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        fail("DEEPSEEK_API_KEY is not set", 2)

    text = read_text(text_arg)
    if not text.strip():
        fail("text is empty", 2)

    out_dir = os.path.dirname(os.path.abspath(out_path)) or "."
    if not os.path.isdir(out_dir):
        fail(f"output directory does not exist: {out_dir}", 2)
    if os.path.isdir(out_path):
        fail(f"output path is a directory: {out_path}", 2)

    audio = synthesize(text, voice, fmt, api_key)

    # 先写同目录临时文件再原子改名，避免留下半截文件。open() 的权限天然遵守 umask。
    tmp_path = out_path + ".tmp"
    try:
        with open(tmp_path, "wb") as f:
            f.write(audio)
        os.replace(tmp_path, out_path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise

    print(f"written: {out_path} ({len(audio)} bytes, voice={voice}, format={fmt})")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv))
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        raise SystemExit(130)
