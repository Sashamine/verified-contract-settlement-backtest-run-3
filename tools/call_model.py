#!/usr/bin/env python3
"""Minimal bare-API wrapper for pre-registered backtest runs.

Reads the prompt from stdin, reads the vendor API key from the environment,
sends a single request with no tools, no web search, no grounding, no extra
system prompt, and no retries, prints only the model's text to stdout, and
prints the vendor's response id to stderr.

Usage:
    python3 tools/call_model.py <anthropic|openai|google> <model_id>
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

TIMEOUT_S = 600
MAX_TOKENS = 16384


def _post_json(url: str, headers: dict[str, str], payload: dict) -> dict:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc
    return json.loads(raw)


def call_anthropic(model: str, prompt: str) -> tuple[str, str]:
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        raise RuntimeError("ANTHROPIC_API_KEY is not set")
    url = "https://api.anthropic.com/v1/messages"
    headers = {
        "x-api-key": key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    payload = {
        "model": model,
        "max_tokens": MAX_TOKENS,
        "messages": [{"role": "user", "content": prompt}],
    }
    data = _post_json(url, headers, payload)
    response_id = str(data.get("id", ""))
    parts = [
        block.get("text", "")
        for block in data.get("content", [])
        if isinstance(block, dict) and block.get("type") == "text"
    ]
    text = "".join(parts)
    if not text:
        raise RuntimeError(f"empty text in Anthropic response (id={response_id})")
    return text, response_id


def call_openai(model: str, prompt: str) -> tuple[str, str]:
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("OPENAI_API_KEY is not set")
    url = "https://api.openai.com/v1/responses"
    headers = {
        "authorization": f"Bearer {key}",
        "content-type": "application/json",
    }
    payload = {
        "model": model,
        "input": prompt,
        "max_output_tokens": MAX_TOKENS,
        "tools": [],
    }
    data = _post_json(url, headers, payload)
    response_id = str(data.get("id", ""))
    parts: list[str] = []
    for item in data.get("output", []):
        if isinstance(item, dict) and item.get("type") == "message":
            for block in item.get("content", []):
                if isinstance(block, dict) and block.get("type") == "output_text":
                    parts.append(block.get("text", ""))
    text = "".join(parts) or str(data.get("output_text", ""))
    if not text:
        raise RuntimeError(f"empty text in OpenAI response (id={response_id})")
    return text, response_id


def call_google(model: str, prompt: str) -> tuple[str, str]:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GEMINI_API_KEY is not set")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    headers = {
        "x-goog-api-key": key,
        "content-type": "application/json",
    }
    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"maxOutputTokens": MAX_TOKENS},
    }
    data = _post_json(url, headers, payload)
    response_id = str(data.get("responseId", ""))
    parts: list[str] = []
    for cand in data.get("candidates", []):
        content = cand.get("content", {}) if isinstance(cand, dict) else {}
        for part in content.get("parts", []):
            if isinstance(part, dict) and "text" in part and not part.get("thought"):
                parts.append(part["text"])
    text = "".join(parts)
    if not text:
        raise RuntimeError(f"empty text in Google response (id={response_id})")
    return text, response_id


def call_openrouter(model: str, prompt: str) -> tuple[str, str]:
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        raise RuntimeError("OPENROUTER_API_KEY is not set")
    url = "https://openrouter.ai/api/v1/chat/completions"
    headers = {
        "authorization": f"Bearer {key}",
        "content-type": "application/json",
    }
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": MAX_TOKENS,
        "reasoning": {"effort": "medium"},
        "plugins": [],
    }
    data = _post_json(url, headers, payload)
    response_id = str(data.get("id", ""))
    choices = data.get("choices", [])
    if not choices or not isinstance(choices[0], dict):
        raise RuntimeError(f"no choices in OpenRouter response (id={response_id})")
    msg = choices[0].get("message", {})
    content = msg.get("content", "")
    if isinstance(content, list):
        text = "".join(
            block.get("text", "")
            for block in content
            if isinstance(block, dict) and block.get("type") == "text"
        )
    else:
        text = str(content or "")
    if not text:
        raise RuntimeError(f"empty text in OpenRouter response (id={response_id})")
    return text, response_id


def main(argv: list[str]) -> int:
    if len(argv) != 3 or argv[1] not in ("anthropic", "openai", "google", "openrouter"):
        print("usage: python3 tools/call_model.py <anthropic|openai|google|openrouter> <model_id>", file=sys.stderr)
        return 2
    vendor, model = argv[1], argv[2]
    prompt = sys.stdin.read()
    if not prompt.strip():
        print("error: empty prompt on stdin", file=sys.stderr)
        return 2
    try:
        if vendor == "anthropic":
            text, resp_id = call_anthropic(model, prompt)
        elif vendor == "openai":
            text, resp_id = call_openai(model, prompt)
        elif vendor == "google":
            text, resp_id = call_google(model, prompt)
        else:
            text, resp_id = call_openrouter(model, prompt)
    except Exception as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(f"response_id={resp_id}", file=sys.stderr)
    sys.stdout.write(text)
    if not text.endswith("\n"):
        sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
