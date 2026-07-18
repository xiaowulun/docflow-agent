"""Resolve whether a document request continues the active content object.

This is a narrow role in the document workflow, not another autonomous agent.
It may consult the configured model for genuinely ambiguous messages, but the
runtime supplies the only valid candidates and applies conservative fallbacks.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any


class ContentContextResolver:
    """Choose between the current content object and a genuinely new request."""

    _EXPLICIT_NEW = re.compile(
        r"(?:新建(?:一份|一个)?|另(?:一|外)(?:份|个)|换(?:一个|成|主题)|"
        r"不是(?:这|当前|刚才)(?:份|个)?|不要(?:这|当前|刚才)(?:份|个)?|"
        r"重新(?:做|生成|写|创建))"
    )
    _EXPLICIT_CURRENT = re.compile(r"(?:这份|当前(?:的)?|刚才(?:的)?|上面(?:的)?|原来(?:的)?|它)")
    _TOPIC_INTRODUCTION = re.compile(r"(?:主题|题目|关于|围绕)\s*(?:是|为|:|：)?")

    def __init__(self, infer: Callable[[str], str | None]):
        self._infer = infer

    def resolve(
        self,
        *,
        user_input: str,
        active_content_id: str | None,
        candidates: list[dict[str, Any]],
    ) -> dict[str, str]:
        active = next(
            (item for item in candidates if item.get("id") == active_content_id),
            candidates[0] if candidates else None,
        )
        if active is None:
            return {"decision": "no_active_content"}

        text = str(user_input or "").strip()
        if self._EXPLICIT_NEW.search(text):
            return {"decision": "create_new"}
        if self._EXPLICIT_CURRENT.search(text) or not self._TOPIC_INTRODUCTION.search(text):
            return self._reuse(active)

        # A message that introduces a possible new topic is ambiguous. Let the
        # model classify it, but never give it an arbitrary document identifier.
        raw = self._infer(self._build_prompt(text, candidates, active))
        decision = self._parse_decision(raw)
        if decision == "create_new":
            return {"decision": "create_new"}
        if decision == "clarify":
            return {
                "decision": "clarify",
                "content_id": str(active["id"]),
                "title": str(active.get("title") or "当前内容"),
            }
        if decision == "reuse_current":
            return self._reuse(active)
        return {
            "decision": "clarify",
            "content_id": str(active["id"]),
            "title": str(active.get("title") or "当前内容"),
        }

    @staticmethod
    def _reuse(content: dict[str, Any]) -> dict[str, str]:
        return {
            "decision": "reuse_current",
            "content_id": str(content["id"]),
            "title": str(content.get("title") or "当前内容"),
        }

    @staticmethod
    def _parse_decision(raw: str | None) -> str:
        if not raw:
            return "clarify"
        try:
            value = json.loads(raw)
            decision = str(value.get("decision") or "")
        except (TypeError, ValueError):
            match = re.search(r"\b(reuse_current|create_new|clarify)\b", str(raw))
            decision = match.group(1) if match else ""
        valid_decisions = {"reuse_current", "create_new", "clarify"}
        return decision if decision in valid_decisions else "clarify"

    @staticmethod
    def _build_prompt(
        user_input: str,
        candidates: list[dict[str, Any]],
        active: dict[str, Any],
    ) -> str:
        candidate_text = "\n".join(
            f"- id={item.get('id')}; title={item.get('title')}"
            for item in candidates[:5]
        )
        return (
            "你是文档上下文判定角色。只判断用户这句话是否应继续当前内容，"
            "不要写文档、不要提出方案。只输出 JSON："
            '{"decision":"reuse_current|create_new|clarify"}。\n'
            f"当前内容：id={active.get('id')}; title={active.get('title')}\n"
            f"允许候选：\n{candidate_text}\n"
            f"用户消息：{user_input}\n"
            "若用户没有明确给出一个替代主题或要求新建，优先 reuse_current。"
        )
