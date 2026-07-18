"""Probe whether the configured OpenAI-compatible provider forwards DeepSeek V4 mode controls.

This script intentionally does not change application configuration or production
call sites. It makes one short request for each requested mode and prints only
capability metadata, never API credentials, response text, or reasoning content.

Usage:
    ./.venv/bin/python scripts/probe_deepseek_thinking_mode.py
    ./.venv/bin/python scripts/probe_deepseek_thinking_mode.py --mode enabled
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from openai import OpenAI

# Allow direct execution from the repository root without changing PYTHONPATH.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import settings  # noqa: E402


def _probe(
    client: OpenAI,
    model: str,
    mode: str,
    max_tokens: int,
    tool_call: bool,
) -> dict[str, Any]:
    request: dict[str, Any] = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": (
                    "Call the echo tool with value OK." if tool_call else "Reply with exactly: OK"
                ),
            }
        ],
        "max_tokens": max_tokens,
        "extra_body": {"thinking": {"type": mode}},
    }
    if mode == "enabled":
        request["reasoning_effort"] = "high"
    if tool_call:
        request["tools"] = [
            {
                "type": "function",
                "function": {
                    "name": "echo",
                    "description": "Return the supplied value.",
                    "parameters": {
                        "type": "object",
                        "properties": {"value": {"type": "string"}},
                        "required": ["value"],
                    },
                },
            }
        ]

    try:
        response = client.chat.completions.create(**request)
        message = response.choices[0].message
        if tool_call and message.tool_calls:
            follow_up = [
                {"role": "user", "content": "Call the echo tool with value OK."},
                message.model_dump(exclude_none=True),
                {
                    "role": "tool",
                    "tool_call_id": message.tool_calls[0].id,
                    "content": '{"value":"OK"}',
                },
            ]
            follow_up_request = dict(request)
            follow_up_request["messages"] = follow_up
            client.chat.completions.create(**follow_up_request)
        return {
            "mode": mode,
            "accepted": True,
            "response_model": getattr(response, "model", None),
            "has_reasoning_content": bool(getattr(message, "reasoning_content", None)),
            "has_content": bool(getattr(message, "content", None)),
            "has_tool_calls": bool(getattr(message, "tool_calls", None)),
            "tool_call_round_trip": bool(tool_call and message.tool_calls),
            "mode_effective": (
                bool(getattr(message, "reasoning_content", None))
                if mode == "enabled"
                else not bool(getattr(message, "reasoning_content", None))
            ),
        }
    except Exception as exc:  # The provider's error is the probe result.
        return {
            "mode": mode,
            "accepted": False,
            "error_type": type(exc).__name__,
            "error": str(exc),
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mode",
        choices=("enabled", "disabled", "all"),
        default="all",
        help="Modes to probe; default: all (two small API requests).",
    )
    parser.add_argument(
        "--tool-call",
        action="store_true",
        help="Also verify a thinking-mode tool-call round trip (uses one extra request per mode).",
    )
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=32,
        help="Maximum completion tokens per probe request (default: 32).",
    )
    args = parser.parse_args()

    if not settings.llm_api_key or not settings.llm_base_url or not settings.llm_model:
        raise SystemExit("LLM_API_KEY, LLM_BASE_URL, and LLM_MODEL must be configured.")

    client = OpenAI(
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,
        timeout=30,
    )
    modes = ("enabled", "disabled") if args.mode == "all" else (args.mode,)
    results = [
        _probe(client, settings.llm_model, mode, args.max_tokens, args.tool_call) for mode in modes
    ]
    print(json.dumps({"model": settings.llm_model, "results": results}, ensure_ascii=False))
    successful = all(result["accepted"] and result["mode_effective"] for result in results)
    if args.tool_call:
        successful = successful and all(result["tool_call_round_trip"] for result in results)
    return 0 if successful else 1


if __name__ == "__main__":
    raise SystemExit(main())
