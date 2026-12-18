from __future__ import annotations

import re
from typing import Optional

from .base import SpeechToneStyle

# Technical tokens kept unmodified so mixed Urdu-English speech stays natural
_PRESERVED_TECH_TOKENS = {
    "ai",
    "api",
    "apis",
    "app",
    "audio",
    "azure",
    "backend",
    "browser",
    "code",
    "cpu",
    "css",
    "csv",
    "db",
    "elevenlabs",
    "fastapi",
    "frontend",
    "gemini",
    "git",
    "github",
    "gpu",
    "groq",
    "html",
    "http",
    "https",
    "ide",
    "json",
    "jwt",
    "linux",
    "llm",
    "mic",
    "mp3",
    "oauth",
    "os",
    "pdf",
    "python",
    "ram",
    "react",
    "rest",
    "sdk",
    "sql",
    "sqlite",
    "ssml",
    "stt",
    "tts",
    "ui",
    "url",
    "usb",
    "ux",
    "vite",
    "wav",
    "websocket",
    "whisper",
    "wifi",
    "windows",
    "xml",
    "yaml",
}

# Light, conservative Roman Urdu orthographic smoothing for cleaner pronunciation
# across neural TTS voices without distorting English words or claiming native perfection.
_ROMAN_URDU_SMOOTHING: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bAssalam\s*-?\s*o\s*-?\s*Alaikum\b", re.IGNORECASE), "Assalaamu Alaikum"),
    (re.compile(r"\bWa\s*-?\s*Alaikum\s+Assalam\b", re.IGNORECASE), "Wa Alaikum Assalaam"),
    (re.compile(r"\bInsha\s*Allah\b", re.IGNORECASE), "Insha-Allah"),
    (re.compile(r"\bMasha\s*Allah\b", re.IGNORECASE), "Masha-Allah"),
    (re.compile(r"\bShukriya\b", re.IGNORECASE), "Shukriyaa"),
    (re.compile(r"\bMeherbani\b", re.IGNORECASE), "Meherbaani"),
    (re.compile(r"\btheek\s+hai\b", re.IGNORECASE), "theek hai"),
    (re.compile(r"\bchalo\b", re.IGNORECASE), "chalo"),
    (re.compile(r"\bbatao\b", re.IGNORECASE), "bataao"),
    (re.compile(r"\bsuno\b", re.IGNORECASE), "suno"),
    (re.compile(r"\bkya\s+haal\s+hai\b", re.IGNORECASE), "kya haal hai"),
    (re.compile(r"\bkar\s+do\b", re.IGNORECASE), "kar do"),
    (re.compile(r"\bsamajh\b", re.IGNORECASE), "samajh"),
    (re.compile(r"\bzaroor\b", re.IGNORECASE), "zaroor"),
]

_ROMAN_URDU_MARKERS = {
    "aap",
    "abhi",
    "acha",
    "achha",
    "agar",
    "alaikum",
    "assalam",
    "aur",
    "baat",
    "bata",
    "batao",
    "bhai",
    "bhi",
    "chahiye",
    "chalo",
    "dobara",
    "hai",
    "hain",
    "haan",
    "hum",
    "jaan",
    "ji",
    "kaise",
    "kaisa",
    "kar",
    "karo",
    "kya",
    "kyun",
    "lekin",
    "madad",
    "main",
    "masla",
    "mein",
    "mera",
    "meri",
    "mujhe",
    "nahi",
    "nahin",
    "ruko",
    "samajh",
    "shukriya",
    "shuru",
    "suno",
    "theek",
    "thik",
    "tum",
    "urdu",
    "waqt",
    "yeh",
    "zaroor",
}

_URDU_SCRIPT_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]")
_MARKDOWN_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^\)]+)\)")
_URL_RE = re.compile(r"https?://\S+")
_CODE_FENCE_RE = re.compile(r"```[a-zA-Z0-9_-]*\n?(.*?)```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")
_MULTI_NEWLINE_RE = re.compile(r"\n{2,}")

# Abbreviations & numbers so sentence splitter avoids breaking inside e.g. 3.14 or Dr. Smith
_DOT_PLACEHOLDER = "\u2060"
_ABBREV_RE = re.compile(
    r"\b(Dr|Mr|Mrs|Ms|Prof|Sr|Jr|St|vs|etc|e\.g|i\.e|v\d+)\.",
    re.IGNORECASE,
)


def contains_urdu_script(text: str) -> bool:
    return bool(_URDU_SCRIPT_RE.search(text or ""))


def looks_like_roman_urdu(text: str) -> bool:
    words = re.findall(r"[A-Za-z']+", (text or "").lower())
    if not words:
        return False
    hits = sum(1 for w in words if w in _ROMAN_URDU_MARKERS)
    return hits >= 2 or (hits >= 1 and len(words) <= 6)


def detect_speech_language_profile(text: str, language_hint: Optional[str] = None) -> str:
    """
    Classify text into 'ur_script', 'roman_urdu_mixed', 'en', or 'mixed'.
    Used for practical TTS prosody/normalization without falsely claiming native Roman Urdu perfection.
    """
    has_ur = contains_urdu_script(text)
    has_latin = bool(re.search(r"[A-Za-z]", text or ""))
    if has_ur and has_latin:
        return "mixed"
    if has_ur:
        return "ur_script"
    if looks_like_roman_urdu(text):
        return "roman_urdu_mixed"
    if language_hint and language_hint.lower().startswith("ur"):
        return "ur_script"
    return "en"


def strip_markdown_for_speech(text: str) -> str:
    """Convert Markdown formatting into clean spoken prose without reading syntax markers aloud."""
    if not text:
        return ""

    def _code_block_repl(match: re.Match[str]) -> str:
        inner = (match.group(1) or "").strip()
        if not inner:
            return ""
        # Long code snippets read poorly aloud; speak a brief cue instead of symbols
        line_count = inner.count("\n") + 1
        if line_count > 3 or len(inner) > 180:
            return " (code snippet shown on screen) "
        return f" {inner} "

    cleaned = _CODE_FENCE_RE.sub(_code_block_repl, text)
    cleaned = _MARKDOWN_LINK_RE.sub(r"\1", cleaned)
    cleaned = _URL_RE.sub("link", cleaned)
    cleaned = _INLINE_CODE_RE.sub(r"\1", cleaned)

    # Remove heading hashes, bold/italic markers, bullet prefixes
    lines: list[str] = []
    for raw_line in cleaned.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        line = re.sub(r"^#{1,6}\s+", "", line)
        line = re.sub(r"^[-*•]\s+", "", line)
        line = re.sub(r"^>\s+", "", line)
        line = line.replace("**", "").replace("__", "").replace("~~", "")
        line = re.sub(r"(?<!\w)\*(?!\s)|(?<!\s)\*(?!\w)", "", line)
        # Ensure bullet points / headings pause naturally
        if line and line[-1] not in ".!?۔؟:":
            line = f"{line}."
        lines.append(line)

    joined = " ".join(lines)
    joined = _MULTI_SPACE_RE.sub(" ", joined).strip()
    return joined


def normalize_for_tts(
    text: str,
    *,
    language_hint: Optional[str] = None,
    tone_style: SpeechToneStyle = SpeechToneStyle.NEUTRAL,
) -> str:
    """
    Prepare AI-generated or system text for natural spoken synthesis:
    - Strips raw Markdown symbols
    - Applies conservative Roman Urdu phonetic smoothing when Roman Urdu is detected
      while preserving technical English tokens (API, FastAPI, Python, JSON, etc.)
    - Keeps punctuation pauses clean for natural cadence
    """
    cleaned = strip_markdown_for_speech(text)
    if not cleaned:
        return ""

    profile = detect_speech_language_profile(cleaned, language_hint)
    if profile == "roman_urdu_mixed":
        # Smooth only non-technical Roman Urdu phrases conservatively
        tokens = cleaned.split(" ")
        preserved_flags = [tok.strip(".,!?;:\"'()").lower() in _PRESERVED_TECH_TOKENS for tok in tokens]
        if not any(preserved_flags):
            for pat, repl in _ROMAN_URDU_SMOOTHING:
                cleaned = pat.sub(repl, cleaned)
        else:
            # Apply only to words not marked as technical tokens
            rebuilt: list[str] = []
            for tok, is_tech in zip(tokens, preserved_flags):
                if is_tech:
                    rebuilt.append(tok)
                else:
                    piece = tok
                    for pat, repl in _ROMAN_URDU_SMOOTHING:
                        piece = pat.sub(repl, piece)
                    rebuilt.append(piece)
            cleaned = " ".join(rebuilt)

    # Normalize ellipsis & repeated punctuation
    cleaned = re.sub(r"\.{3,}", "... ", cleaned)
    cleaned = re.sub(r"([!?۔؟]){2,}", r"\1", cleaned)
    cleaned = _MULTI_NEWLINE_RE.sub(" ", cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip()

    # Subtle punctuation adjustment for urgent/serious or calm phrasing without inventing words
    if tone_style == SpeechToneStyle.CALM and cleaned.endswith("!"):
        cleaned = f"{cleaned[:-1]}."
    return cleaned


def chunk_speech_text(text: str, *, max_chars: int = 420) -> list[str]:
    """
    Split normalized text at natural sentence boundaries so:
    1) Long AI responses start speaking quickly on sentence 1
    2) Words/numbers/abbreviations are never split mid-token
    3) No text is duplicated or dropped
    """
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return []
    if len(cleaned) <= max_chars:
        return [cleaned]

    # Protect decimals and common abbreviations before sentence splitting
    masked = re.sub(r"(\d)\.(\d)", rf"\1{_DOT_PLACEHOLDER}\2", cleaned)
    masked = _ABBREV_RE.sub(lambda m: f"{m.group(1)}{_DOT_PLACEHOLDER}", masked)
    masked = masked.replace("...", f"{_DOT_PLACEHOLDER * 3}")

    raw_sentences = re.split(r"(?<=[.!?۔؟])\s+", masked)
    sentences = [s.replace(_DOT_PLACEHOLDER, ".").strip() for s in raw_sentences if s.strip()]

    chunks: list[str] = []
    current = ""
    for sent in sentences:
        if len(sent) > max_chars:
            if current:
                chunks.append(current)
                current = ""
            # Split oversized sentence cleanly on commas/semicolons or spaces
            sub_parts = re.split(r"(?<=[,;،:])\s+", sent)
            sub_buf = ""
            for part in sub_parts:
                if len(part) > max_chars:
                    if sub_buf:
                        chunks.append(sub_buf)
                        sub_buf = ""
                    words = part.split(" ")
                    word_buf = ""
                    for w in words:
                        candidate = f"{word_buf} {w}".strip() if word_buf else w
                        if len(candidate) <= max_chars:
                            word_buf = candidate
                        else:
                            if word_buf:
                                chunks.append(word_buf)
                            word_buf = w
                    if word_buf:
                        chunks.append(word_buf)
                else:
                    candidate = f"{sub_buf} {part}".strip() if sub_buf else part
                    if len(candidate) <= max_chars:
                        sub_buf = candidate
                    else:
                        if sub_buf:
                            chunks.append(sub_buf)
                        sub_buf = part
            if sub_buf:
                chunks.append(sub_buf)
            continue

        candidate = f"{current} {sent}".strip() if current else sent
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                chunks.append(current)
            current = sent

    if current:
        chunks.append(current)
    return chunks


def infer_speech_tone(
    text: str,
    *,
    source: str = "ai_response",
    configured_tone: str = "auto",
) -> SpeechToneStyle:
    """
    Determine an appropriate expressive speech style from configured preference or context.
    Returns a clean SpeechToneStyle value; provider layer still enforces actual voice capability.
    """
    raw = (configured_tone or "auto").strip().lower()
    if raw and raw != SpeechToneStyle.AUTO.value:
        try:
            return SpeechToneStyle(raw)
        except ValueError:
            pass

    lower = (text or "").lower()
    if source == "activation_response":
        return SpeechToneStyle.FRIENDLY
    if source == "task_announcement":
        if any(w in lower for w in ("error", "failed", "unable", "warning", "blocked", "stopped")):
            return SpeechToneStyle.SERIOUS
        return SpeechToneStyle.PROFESSIONAL

    if any(w in lower for w in ("sorry", "apologize", "maaf", "mazrat", "unfortunately")):
        return SpeechToneStyle.APOLOGETIC
    if any(w in lower for w in ("error", "critical", "warning", "danger", "emergency", "security")):
        return SpeechToneStyle.SERIOUS
    if any(w in lower for w in ("congratulations", "awesome", "great news", "mubarak", "shabash", "amazing")):
        return SpeechToneStyle.EXCITED
    if any(w in lower for w in ("don't worry", "no worries", "safe", "pareshan", "theek ho", "resolved")):
        return SpeechToneStyle.REASSURING
    if any(w in lower for w in ("breathe", "relax", "calm", "gently", "take your time")):
        return SpeechToneStyle.CALM
    if len(lower) < 160 and any(w in lower for w in ("hello", "hi ", "hey", "assalam", "welcome", "glad")):
        return SpeechToneStyle.FRIENDLY
    return SpeechToneStyle.NEUTRAL
