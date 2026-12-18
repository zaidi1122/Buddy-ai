from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from enum import Enum
from typing import Optional


class VoiceCommandAction(str, Enum):
    EMERGENCY_STOP = "emergency_stop"
    STOP = "stop"
    PAUSE = "pause"
    RESUME = "resume"
    STANDBY = "standby"
    ACTIVATE = "activate"
    CONVERSATION = "conversation"


@dataclass(frozen=True)
class VoiceCommandMatch:
    action: VoiceCommandAction
    priority: int  # Higher means higher safety priority
    matched_phrase: Optional[str] = None
    cleaned_query: str = ""
    raw_text: str = ""
    reason: str = ""


_PUNCT_RE = re.compile(r"[^\w\s\u0600-\u06FF]+", re.UNICODE)
_MULTI_SPACE_RE = re.compile(r"\s+")

# Words indicating the user is talking ABOUT a command rather than issuing one
_META_QUESTION_PREFIXES = (
    "what is ",
    "what does ",
    "what are ",
    "how do i ",
    "how does ",
    "explain ",
    "meaning of ",
    "define ",
    "translate ",
    "kya hota hai ",
    "iska matlab ",
    "matlab kya ",
)

# Priority order:
# 100 Emergency Stop
#  90 Stop
#  80 Pause
#  70 Resume
#  60 Standby
#  50 Activation phrase ("Hey Buddy" / "Hello Buddy")

_STOP_PATTERNS = [
    r"\b(?:buddy\s+stop|stop\s+buddy)\b",
    r"\b(?:buddy\s+(?:ab\s+)?band\s+ho\s*jao|ab\s+band\s+ho\s*jao\s+buddy)\b",
    r"\b(?:bas\s+buddy|bus\s+buddy)\b",
    r"(?:بڈی\s*(?:اب\s*)?(?:بند\s*ہو\s*جاؤ|سٹاپ|رک\s*اور\s*بند)|بس\s*بڈی)",
]

_PAUSE_PATTERNS = [
    r"\b(?:buddy\s+pause|pause\s+buddy|buddy\s+pause\s+ho\s*jao)\b",
    r"\b(?:buddy\s+ruk\s*jao|ruk\s*jao\s+buddy)\b",
    r"\b(?:thori\s+(?:der|dair)\s+ruko|thodi\s+(?:der|dair)\s+ruko|thora\s+ruko)\b",
    r"(?:بڈی\s*(?:رک\s*جاؤ|پاز\s*ہو\s*جاؤ|تھوڑی\s*دیر\s*رکو)|تھوڑی\s*دیر\s*رکو)",
]

_RESUME_PATTERNS = [
    r"\b(?:buddy\s+resume|resume\s+buddy|buddy\s+resume\s+karo)\b",
    r"\b(?:buddy\s+dobara\s+shuru\s+karo|buddy\s+dubara\s+shuru\s+karo|dobara\s+shuru\s+karo)\b",
    r"\b(?:buddy\s+wapas\s+chalo|buddy\s+wapis\s+chalo|wapas\s+chalo\s+buddy)\b",
    r"(?:بڈی\s*(?:دوبارہ\s*شروع\s*کرو|واپس\s*چلو|ریزیوم))",
]

_STANDBY_PATTERNS = [
    r"\b(?:buddy\s+go\s+to\s+standby|go\s+to\s+standby\s+buddy)\b",
    r"\b(?:buddy\s+standby|standby\s+buddy)\b",
    r"\b(?:buddy\s+so\s*jao|so\s*jao\s+buddy)\b",
    r"(?:بڈی\s*(?:سو\s*جاؤ|اسٹینڈ\s*بائی))",
]

_WAKE_PREFIX_RE = re.compile(
    r"^\s*(?:hey|hello|helo)\s*,?\s*buddy\b[\s,:\-!\.،۔]*",
    re.IGNORECASE | re.UNICODE,
)
_WAKE_URDU_PREFIX_RE = re.compile(
    r"^\s*(?:ہیلو|ہائے|ے)\s*بڈی\b[\s,:\-!\.،۔]*",
    re.UNICODE,
)


def normalize_voice_text(text: str) -> str:
    """Normalize punctuation, diacritics, and whitespace while keeping Urdu & English letters."""
    norm = unicodedata.normalize("NFKC", text or "").strip()
    norm = _PUNCT_RE.sub(" ", norm)
    norm = _MULTI_SPACE_RE.sub(" ", norm).strip().lower()
    return norm


def _matches_any(normalized: str, patterns: list[str]) -> Optional[str]:
    for pat in patterns:
        m = re.search(pat, normalized, re.IGNORECASE | re.UNICODE)
        if m:
            return m.group(0).strip()
    return None


def _looks_like_meta_question(normalized: str) -> bool:
    return any(normalized.startswith(prefix) for prefix in _META_QUESTION_PREFIXES)


def _strip_polite_filler(text: str) -> str:
    cleaned = re.sub(r"\b(?:please|plz|bhai|yaar|ab|zara|kindly|ok|okay)\b", " ", text, flags=re.I)
    return _MULTI_SPACE_RE.sub(" ", cleaned).strip()


def _is_command_utterance(normalized: str, matched_phrase: str) -> bool:
    """
    Safety guard: ensure short imperative utterances or leading commands trigger controls,
    while long explanations/questions mentioning words mid-sentence do not.
    """
    if _looks_like_meta_question(normalized):
        return False

    stripped = _strip_polite_filler(normalized)
    if stripped == matched_phrase:
        return True

    # Allow short command sentences (<= 7 words) where matched phrase is a direct command
    words = stripped.split()
    if len(words) <= 7 and (stripped.startswith(matched_phrase) or stripped.endswith(matched_phrase)):
        return True

    return False


def strip_wake_prefix(raw_text: str) -> tuple[bool, str]:
    """
    Detect leading "Hey Buddy" / "Hello Buddy" and return (had_wake_prefix, remaining_query).
    """
    text = (raw_text or "").strip()
    if not text:
        return False, ""
    m = _WAKE_PREFIX_RE.match(text)
    if m:
        return True, text[m.end() :].strip()
    m_ur = _WAKE_URDU_PREFIX_RE.match(text)
    if m_ur:
        return True, text[m_ur.end() :].strip()
    return False, text


def parse_voice_command(
    raw_text: str,
    *,
    is_paused: bool = False,
) -> VoiceCommandMatch:
    """
    Classify transcribed speech with deterministic command priority & safety rules.
    Priority order:
      1. Stop commands
      2. Pause commands
      3. Resume commands
      4. Standby commands
      5. Activation ("Hey Buddy" / "Hello Buddy")
      6. Ordinary conversational query (passed to Gemini AI Brain)
    """
    original = (raw_text or "").strip()
    normalized = normalize_voice_text(original)
    if not normalized:
        return VoiceCommandMatch(
            action=VoiceCommandAction.CONVERSATION,
            priority=0,
            cleaned_query="",
            raw_text=original,
        )

    # Strip optional wake prefix before evaluating Stop/Pause/Resume/Standby
    # e.g., "Hey Buddy, stop buddy" or "Hey Buddy, pause ho jao"
    had_wake, remainder_raw = strip_wake_prefix(original)
    eval_norm = normalize_voice_text(remainder_raw) if had_wake and remainder_raw else normalized

    # 1. STOP commands (highest control priority below Emergency Stop)
    for candidate in (normalized, eval_norm):
        hit = _matches_any(candidate, _STOP_PATTERNS)
        if hit and _is_command_utterance(candidate, hit):
            return VoiceCommandMatch(
                action=VoiceCommandAction.STOP,
                priority=90,
                matched_phrase=hit,
                cleaned_query="",
                raw_text=original,
                reason=f"Stop command recognized: '{hit}'",
            )

    # 2. PAUSE commands
    for candidate in (normalized, eval_norm):
        hit = _matches_any(candidate, _PAUSE_PATTERNS)
        if hit and _is_command_utterance(candidate, hit):
            return VoiceCommandMatch(
                action=VoiceCommandAction.PAUSE,
                priority=80,
                matched_phrase=hit,
                cleaned_query="",
                raw_text=original,
                reason=f"Pause command recognized: '{hit}'",
            )

    # 3. RESUME commands
    for candidate in (normalized, eval_norm):
        hit = _matches_any(candidate, _RESUME_PATTERNS)
        if hit and _is_command_utterance(candidate, hit):
            return VoiceCommandMatch(
                action=VoiceCommandAction.RESUME,
                priority=70,
                matched_phrase=hit,
                cleaned_query="",
                raw_text=original,
                reason=f"Resume command recognized: '{hit}'",
            )

    # 4. STANDBY commands
    for candidate in (normalized, eval_norm):
        hit = _matches_any(candidate, _STANDBY_PATTERNS)
        if hit and _is_command_utterance(candidate, hit):
            return VoiceCommandMatch(
                action=VoiceCommandAction.STANDBY,
                priority=60,
                matched_phrase=hit,
                cleaned_query="",
                raw_text=original,
                reason=f"Standby command recognized: '{hit}'",
            )

    # In PAUSED state, allow short single-word "resume" if clearly spoken, and reject ordinary AI chat
    if is_paused:
        if eval_norm in ("resume", "dobara shuru karo", "wapas chalo", "wapis chalo", "دوبارہ شروع کرو"):
            return VoiceCommandMatch(
                action=VoiceCommandAction.RESUME,
                priority=70,
                matched_phrase=eval_norm,
                cleaned_query="",
                raw_text=original,
                reason=f"Resume command recognized while paused: '{eval_norm}'",
            )
        return VoiceCommandMatch(
            action=VoiceCommandAction.CONVERSATION,
            priority=0,
            cleaned_query=original,
            raw_text=original,
            reason="Ignored conversational speech while paused.",
        )

    # 5. Standalone Activation ("Hey Buddy" / "Hello Buddy") vs inline query ("Hey Buddy, open my browser")
    if had_wake:
        if not remainder_raw or len(normalize_voice_text(remainder_raw)) == 0:
            return VoiceCommandMatch(
                action=VoiceCommandAction.ACTIVATE,
                priority=50,
                matched_phrase=normalized,
                cleaned_query="",
                raw_text=original,
                reason=f"Wake phrase recognized: '{normalized}'",
            )
        return VoiceCommandMatch(
            action=VoiceCommandAction.CONVERSATION,
            priority=10,
            matched_phrase="wake_prefix",
            cleaned_query=remainder_raw,
            raw_text=original,
            reason="Wake prefix stripped before conversational request",
        )

    # Also match standalone "hey buddy" / "hello buddy" without trailing punctuation issues
    if normalized in ("hey buddy", "hello buddy", "ہیلو بڈی"):
        return VoiceCommandMatch(
            action=VoiceCommandAction.ACTIVATE,
            priority=50,
            matched_phrase=normalized,
            cleaned_query="",
            raw_text=original,
            reason=f"Wake phrase recognized: '{normalized}'",
        )

    return VoiceCommandMatch(
        action=VoiceCommandAction.CONVERSATION,
        priority=0,
        cleaned_query=original,
        raw_text=original,
    )
