"""
Office request resolver.

负责聊天入口下的文档请求识别、主题提取、研究结果复用与缺失信息判断。
"""

from __future__ import annotations

import re
from typing import Any

from packages.schemas.conversation import ResearchArtifact, Session


class OfficeRequestResolver:
    def __init__(self, owner: Any):
        self._owner = owner

    def is_placeholder_topic(self, topic: str) -> bool:
        normalized = re.sub(r"\s+", "", str(topic or "")).strip("《》\"'""`").lower()
        if not normalized:
            return True
        # 常见的占位符主题
        placeholders = [
            "一个", "一份", "个", "版", "word", "docx", "doc", "pptx", "ppt",
            "powerpoint", "pdf", "文档", "报告", "幻灯片", "通用文档", "通用报告",
            "通用ppt", "通用主题", "办公文档", "演示文稿", "汇报材料", "主题汇报",
            "工作", "工作汇报", "工作总结", "工作报告",  # 添加这些常见但无意义的主题
        ]
        conversational_fillers = {"那就", "不对", "不对想", "就", "还是", "然后", "我想", "想做"}
        return normalized in placeholders or normalized in conversational_fillers

    def finalize_topic_candidate(self, topic: str, *, research: bool = False) -> str | None:
        cleaner = self._owner._clean_research_topic if research else self.clean_presentation_topic
        cleaned = cleaner(topic)
        if self.is_placeholder_topic(cleaned):
            return None
        return cleaned

    def request_mentions_document_kind(self, user_input: str, doc_kind: str) -> bool:
        if doc_kind == "ppt":
            return bool(re.search(r"(ppt|PPT|幻灯片|powerpoint)", user_input))
        return bool(re.search(r"(word|Word|WORD|docx|Docx)", user_input))

    def ordered_document_kinds_for_request(self, user_input: str) -> list[str]:
        explicit: list[str] = []
        document_kinds = getattr(self._owner, "_DIRECT_DOCUMENT_KINDS", ("ppt", "docx"))
        for doc_kind in document_kinds:
            if self.request_mentions_document_kind(user_input, doc_kind):
                explicit.append(doc_kind)
        if explicit:
            return explicit
        return list(document_kinds)

    def has_document_topic_signal(self, user_input: str, doc_kind: str) -> bool:
        text = str(user_input or "").strip()
        if not text:
            return False

        if re.search(
            r"(关于|围绕|主题|内容|讲|介绍|分析|复盘|总结|方案|计划|趋势|行业|市场|应用|发展)",
            text,
        ):
            return True

        cleaned = text
        cleaned = re.sub(r"^(我现在|我想|想|准备|打算|帮我|请|麻烦你)", "", cleaned)
        cleaned = re.sub(r"(做|制作|生成|创建|写|整理)(一个|一份|个|版)?", "", cleaned)
        cleaned = re.sub(
            r"(ppt|PPT|幻灯片|powerpoint|word|Word|WORD|docx|Docx|pdf|文档|报告)",
            "",
            cleaned,
        )
        cleaned = re.sub(r"(给|向).{0,12}?(汇报|展示|演讲|分享|路演|答辩)", "", cleaned)
        cleaned = re.sub(r"(要|想要|需要|现在|先|再|一下|一版|文件)$", "", cleaned)
        cleaned = cleaned.strip(" ，。,:：")

        candidate = self.finalize_topic_candidate(
            cleaned,
            research=self._owner._is_research_request(text),
        )
        return bool(candidate and len(candidate) >= 4)

    def build_missing_topic_clarification(self, doc_kind: str) -> str:
        noun = "PPT" if doc_kind == "ppt" else "Word 文档"
        example_lines = (
            "- 工作汇报 / 总结\n"
            "- 项目方案 / 计划\n"
            "- 某个技术或行业的分析\n"
            "- 学习材料 / 讲解稿\n"
            "- 其他你指定的内容"
        )
        return (
            f"可以，做 {noun} 没问题。\n\n"
            "你想做什么主题的？比如：\n"
            f"{example_lines}\n\n"
            "如果你愿意，也可以直接一句话告诉我："
            "做一份关于 XX 的文档，用于 XX，篇幅偏简或详细。"
        )

    def document_creation_action_pattern(self) -> str:
        return r"(?:(?:制作|生成|创建|整理|做|写)(?!过|了|着)|重做|重生成|重新生成)"

    def extract_topic_from_file_reference(self, user_input: str, doc_kind: str) -> str | None:
        suffix_pattern = r"\.pptx?|\.(?:powerpoint)" if doc_kind == "ppt" else r"\.docx?|\.(?:word)"
        match = re.search(
            rf"""([^\s，。,:：;；“”"'()（）/\\]+?)(?:{suffix_pattern})""",
            user_input,
            flags=re.IGNORECASE,
        )
        if not match:
            return None
        return self.clean_presentation_topic(match.group(1))

    def clean_presentation_topic(self, topic: str) -> str:
        cleaned = str(topic or "")
        cleaned = re.sub(r"^(帮我|请|麻烦你|给我)", "", cleaned).strip(" ，。,:："'"'"")
        cleaned = re.sub(r"^(当前的|现在的|这个|这份|上一版的|上一份的)\s*", "", cleaned)
        cleaned = re.sub(r"^(?:一个|一份)\s*", "", cleaned)
        cleaned = re.sub(r"^(?:给|向).{0,12}?(?:汇报|展示|演讲|分享|路演|答辩)的?", "", cleaned)
        cleaned = re.sub(
            r"(可以用来|适合用来|用于|拿来)?(演讲|展示|汇报|分享|路演|答辩)(展示)?的?",
            "",
            cleaned,
            flags=re.IGNORECASE,
        )
        cleaned = re.sub(r"(研究型|研究报告式|专业版|精美版|高级版)", "", cleaned)
        cleaned = re.sub(
            r"(生成出来的有问题.*|做出来的有问题.*|重新生成一版.*|重做一版.*|重生成一版.*|有(?:什么|啥)无法.*确认.*|你可以问我.*)$",
            "",
            cleaned,
        )
        cleaned = re.sub(r"(要|做得|风格|颜色|排版|格式).*$", "", cleaned).strip(" ，。,:：")
        cleaned = re.sub(r"^(?:关于|的)\s*", "", cleaned).strip(" ，。,:：")
        cleaned = re.sub(
            r"(主题汇报|主题报告|研究报告|调研报告|汇报材料)$",
            "",
            cleaned,
        ).strip(" ，。,:：")
        # 清理末尾的"的"字
        cleaned = re.sub(r"的$", "", cleaned).strip(" ，。,:：")
        return cleaned

    def extract_direct_ppt_topic(self, user_input: str) -> str | None:
        if not re.search(r"(ppt|PPT|幻灯片|powerpoint)", user_input):
            return None
        file_topic = self.extract_topic_from_file_reference(user_input, "ppt")
        if file_topic:
            return file_topic
        action_pattern = self.document_creation_action_pattern()
        if not re.search(action_pattern, user_input):
            return None

        # 改进：先清理动作词和格式词，再提取主题
        cleaned = user_input
        cleaned = re.sub(r"^(我现在|我想|想|准备|打算|帮我|请|麻烦你)", "", cleaned)
        cleaned = re.sub(r"(做|制作|生成|创建|写|整理)(一个|一份|个|版)?", "", cleaned)
        cleaned = re.sub(
            r"(ppt|PPT|幻灯片|powerpoint)",
            "",
            cleaned,
        )
        cleaned = re.sub(r"(给|向).{0,12}?(汇报|展示|演讲|分享|路演|答辩)", "", cleaned)
        cleaned = re.sub(r"(要|想要|需要|现在|先|再|一下|一版|文件)$", "", cleaned)
        cleaned = cleaned.strip(" ，。,:：")

        # 如果清理后为空，说明没有明确主题
        if not cleaned or len(cleaned) < 2:
            return None

        return self.finalize_topic_candidate(cleaned)

    def extract_direct_docx_topic(self, user_input: str) -> str | None:
        if not re.search(r"(word|Word|WORD|docx|Docx|文档|报告)", user_input):
            return None
        file_topic = self.extract_topic_from_file_reference(user_input, "docx")
        if file_topic:
            return file_topic
        action_pattern = self.document_creation_action_pattern()
        if not re.search(action_pattern, user_input):
            return None

        # 改进：先清理动作词和格式词，再提取主题
        cleaned = user_input
        cleaned = re.sub(r"^(我现在|我想|想|准备|打算|帮我|请|麻烦你)", "", cleaned)
        cleaned = re.sub(r"(做|制作|生成|创建|写|整理)(一个|一份|个|版)?", "", cleaned)
        cleaned = re.sub(
            r"(word|Word|WORD|docx|Docx|文档|报告)",
            "",
            cleaned,
        )
        cleaned = re.sub(r"(给|向).{0,12}?(汇报|展示|演讲|分享|路演|答辩)", "", cleaned)
        cleaned = re.sub(r"(要|想要|需要|现在|先|再|一下|一版|文件)$", "", cleaned)
        cleaned = cleaned.strip(" ，。,:：")

        # 如果清理后为空，说明没有明确主题
        if not cleaned or len(cleaned) < 2:
            return None

        return self.finalize_topic_candidate(cleaned)

    def user_references_previous_research(self, user_input: str) -> bool:
        return bool(
            re.search(
                r"(基于刚才|根据刚才|刚才的资料|上面的资料|这些资料|基于前面的资料|根据前面的资料|按刚才整理的内容|基于上述|根据上述|基于上面内容|根据上面内容|基于上述内容|根据上述内容)",
                user_input,
            )
        )

    def get_latest_research_artifact(self, session: Session) -> ResearchArtifact | None:
        for message in reversed(session.messages):
            metadata = message.metadata or {}
            raw_artifact = metadata.get("research_artifact")
            if not raw_artifact:
                continue
            try:
                return ResearchArtifact.model_validate(raw_artifact)
            except Exception:
                continue
        return None

    def resolve_research_artifact_for_document(
        self,
        session: Session,
        user_input: str,
        doc_kind: str,
    ) -> dict | None:
        if not self.user_references_previous_research(user_input):
            return None
        artifact = self.get_latest_research_artifact(session)
        if artifact is None:
            return None
        topic = artifact.topic
        focus = "research"
        clarification_message = self._owner._build_office_clarification_message(
            user_input,
            topic,
            doc_kind,
        )
        return {
            "topic": topic,
            "focus": focus,
            "clarification_message": clarification_message,
            "research_artifact": artifact,
        }

    def analyze_office_request(self, user_input: str, doc_kind: str) -> dict | None:
        focus = self._owner._infer_office_focus(user_input)
        topic = (
            self.extract_direct_ppt_topic(user_input)
            if doc_kind == "ppt"
            else self.extract_direct_docx_topic(user_input)
        )
        if (
            not topic
            and self.request_mentions_document_kind(user_input, doc_kind)
            and self.has_document_topic_signal(user_input, doc_kind)
        ):
            topic = self._owner._infer_topic_with_llm(
                user_input,
                doc_kind=doc_kind,
                research=focus == "research",
            )
        if not topic:
            return None
        if focus == "research":
            topic = self._owner._clean_research_topic(topic)

        clarification_message = self._owner._build_office_clarification_message(
            user_input,
            topic,
            doc_kind,
        )
        return {
            "topic": topic,
            "focus": focus,
            "clarification_message": clarification_message,
        }

    def resolve_office_request_context(
        self,
        session: Session,
        user_input: str,
        doc_kind: str,
    ) -> dict | None:
        if self.user_references_previous_research(user_input):
            from_research = self.resolve_research_artifact_for_document(
                session,
                user_input,
                doc_kind,
            )
            if from_research is not None:
                return from_research
        direct = self.analyze_office_request(user_input, doc_kind)
        if direct is not None:
            return direct
        return self.resolve_research_artifact_for_document(session, user_input, doc_kind)

    def resolve_direct_document_request(
        self,
        session: Session,
        user_input: str,
    ) -> tuple[str | None, dict | None]:
        hinted_doc_kind: str | None = None
        for doc_kind in self.ordered_document_kinds_for_request(user_input):
            payload = self._owner._prepare_office_task_payload(session, user_input, doc_kind)
            if payload is not None:
                return doc_kind, payload
            if hinted_doc_kind is None and self.request_mentions_document_kind(
                user_input,
                doc_kind,
            ):
                hinted_doc_kind = doc_kind
        if hinted_doc_kind is not None:
            return hinted_doc_kind, {
                "doc_kind": hinted_doc_kind,
                "topic": "当前主题",
                "focus": self._owner._infer_office_focus(user_input),
                "clarification_message": self.build_missing_topic_clarification(hinted_doc_kind),
                "clarification_mode": "chat",
            }
        return None, None

    def classify_office_intent(self, user_input: str) -> dict:
        """分类文档请求的意图"""
        has_search_need = bool(re.search(r"(新闻|最新|今日|实时|当前)", user_input))
        has_topic = bool(re.search(r"(关于|围绕|主题|内容|讲|介绍|分析)", user_input))
        doc_kind = "ppt" if re.search(r"(ppt|PPT|幻灯片)", user_input) else "docx"

        # 提取主题
        topic = None
        if doc_kind == "ppt":
            topic = self.extract_direct_ppt_topic(user_input)
        else:
            topic = self.extract_direct_docx_topic(user_input)

        return {
            "doc_kind": doc_kind,
            "topic": topic,
            "needs_search": has_search_need,
            "has_topic": has_topic,
            "raw_input": user_input,
        }
