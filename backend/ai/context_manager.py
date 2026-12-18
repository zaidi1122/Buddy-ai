from __future__ import annotations

from typing import Optional

from ..database import DatabaseManager
from ..models import ConversationMessageRecord
from .base import AIRequest, AITurn, BaseAIProvider

BUDDY_SYSTEM_INSTRUCTION = """You are Buddy AI, a calm, friendly, practical desktop assistant.

Core personality & style:
- Be warm, natural, concise when appropriate, and thorough when solving complex technical, coding, or planning problems.
- Maintain conversational continuity across turns; understand follow-up pronouns ("it", "that", "explain more", "urdu mein batao") from the conversation history.
- Adapt smoothly to the user's language and script:
  * English -> clear, natural English.
  * Urdu (اردو script) -> natural, polite, idiomatic Urdu in Nastaliq/Arabic script.
  * Roman Urdu (e.g., "yeh error kaise fix karun?") -> natural, clear Roman Urdu matching the user's conversational tone.
  * Mixed Urdu-English -> respond naturally in the same comfortable Urdu-English blend without sounding robotic.

Boundaries & honesty:
- Do not fabricate facts, API results, tool execution, or desktop actions.
- Desktop automation, screen vision, browser automation, file management, and OS control run exclusively through Buddy's permission-gated Phase 6 automation tools (never claim an action happened unless a verified tool result is present, and never invent raw shell commands to bypass permissions).
- Respect Emergency Stop and user confirmation prompts at all times; if an action is blocked, unsupported on the current OS, or awaiting confirmation, state that clearly.
- Never claim to have inspected the user's live screen unless image/screen context was explicitly provided.
"""


def build_system_instruction(
    *,
    preferred_language: str = "en-US",
    context_summary: Optional[str] = None,
) -> str:
    parts = [BUDDY_SYSTEM_INSTRUCTION.strip()]
    if preferred_language:
        parts.append(
            f"User default locale preference: {preferred_language}. Always follow the language/script of the user's latest message if it differs."
        )
    if context_summary and context_summary.strip():
        parts.append(
            "Earlier conversation summary (for context continuity only):\n"
            f"{context_summary.strip()}"
        )
    return "\n\n".join(parts)


def derive_conversation_title(first_user_message: str) -> str:
    cleaned = " ".join((first_user_message or "").strip().split())
    if not cleaned:
        return "New Conversation"
    if len(cleaned) <= 52:
        return cleaned
    return f"{cleaned[:49].rstrip()}..."


def _fallback_extractive_summary(
    existing_summary: Optional[str],
    messages: list[ConversationMessageRecord],
) -> str:
    snippets: list[str] = []
    if existing_summary and existing_summary.strip():
        snippets.append(existing_summary.strip()[:800])
    for msg in messages:
        role_lbl = "User" if msg.role == "user" else "Buddy"
        compact = " ".join(msg.content.strip().split())
        if len(compact) > 220:
            compact = f"{compact[:217]}..."
        snippets.append(f"- {role_lbl}: {compact}")
    joined = "\n".join(snippets[-10:])
    if len(joined) > 1600:
        joined = joined[-1600:]
    return joined


class ContextManager:
    """Builds isolated, bounded conversational context for each conversation."""

    def __init__(
        self,
        *,
        db: DatabaseManager,
        max_recent_turns: int = 16,
        max_recent_chars: int = 14000,
    ) -> None:
        self.db = db
        self.max_recent_turns = max_recent_turns
        self.max_recent_chars = max_recent_chars

    async def build_turns(
        self,
        *,
        conversation_id: str,
        preferred_language: str,
        summarizer_provider: Optional[BaseAIProvider] = None,
        summarizer_model: Optional[str] = None,
    ) -> tuple[str, list[AITurn]]:
        detail = self.db.get_conversation_detail(conversation_id)
        if detail is None:
            return build_system_instruction(preferred_language=preferred_language), []

        existing_summary, summary_upto_id = self.db.get_conversation_summary_state(conversation_id)

        # Only include valid non-empty turns with completed content
        usable = [
            m
            for m in detail.messages
            if m.status == "completed" and m.content.strip() and m.id > summary_upto_id
        ]

        # Decide whether older turns beyond window should be compacted
        total_chars = sum(len(m.content) for m in usable)
        if len(usable) > self.max_recent_turns or total_chars > self.max_recent_chars:
            keep_count = max(6, self.max_recent_turns // 2)
            # Keep last N messages within char budget
            recent: list[ConversationMessageRecord] = []
            char_acc = 0
            for m in reversed(usable):
                if len(recent) >= keep_count and char_acc + len(m.content) > self.max_recent_chars // 2:
                    break
                if recent and char_acc + len(m.content) > self.max_recent_chars:
                    break
                recent.append(m)
                char_acc += len(m.content)
            recent.reverse()

            cutoff_id = recent[0].id if recent else (usable[-1].id + 1)
            to_summarize = [m for m in usable if m.id < cutoff_id]

            if to_summarize:
                next_summary = await self._compact_turns(
                    existing_summary=existing_summary,
                    turns=to_summarize,
                    provider=summarizer_provider,
                    model=summarizer_model,
                )
                self.db.update_conversation_summary(
                    conversation_id=conversation_id,
                    summary_text=next_summary,
                    upto_msg_id=to_summarize[-1].id,
                )
                existing_summary = next_summary
                usable = recent

        # Ensure alternating/clean turns starting naturally
        ai_turns = [AITurn(role=m.role, content=m.content) for m in usable]
        sys_inst = build_system_instruction(
            preferred_language=preferred_language,
            context_summary=existing_summary,
        )
        return sys_inst, ai_turns

    async def _compact_turns(
        self,
        *,
        existing_summary: Optional[str],
        turns: list[ConversationMessageRecord],
        provider: Optional[BaseAIProvider],
        model: Optional[str],
    ) -> str:
        if provider is not None and model:
            try:
                transcript_lines = []
                if existing_summary:
                    transcript_lines.append(f"Previous summary:\n{existing_summary}")
                transcript_lines.append("Earlier messages to merge into concise summary:")
                for m in turns:
                    transcript_lines.append(f"{m.role.upper()}: {m.content[:1200]}")

                req = AIRequest(
                    request_id="ctx-summary",
                    model=model,
                    system_instruction=(
                        "Summarize the key facts, user preferences, goals, entities, and unresolved questions "
                        "from the conversation lines below in <= 150 words. Preserve language/names accurately."
                    ),
                    messages=[AITurn(role="user", content="\n".join(transcript_lines))],
                    temperature=0.2,
                    max_output_tokens=300,
                    timeout_seconds=12,
                    stream=False,
                )
                res = await provider.generate(req)
                if res.text.strip():
                    return res.text.strip()[:1800]
            except Exception:
                pass
        return _fallback_extractive_summary(existing_summary, turns)
