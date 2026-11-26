"""Best-effort masking for local evidence and terminal display."""
import re
import unicodedata

MASK = "[REDACTED]"
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
BEARER = re.compile(r"(?i)(\b(?:bearer|basic)[ \t]+)[a-z0-9._~+/=-]+")
ASSIGNMENT = re.compile(
    r"""(?ix)(\b(?:[a-z0-9]+[_-])?"""
    r"""(?:api[_ -]?key|password|passwd|pwd|token|secret|client[_ -]?secret|auth[_ -]?(?:token|secret)|"""
    r"""access[_ -]?token|refresh[_ -]?token|secret[_ -]?key|authorization)"""
    r"""["']?[ \t]*[:=][ \t]*)(?:"[^"\n]*"|'[^'\n]*'|\[REDACTED\]|[^\s,;&}\]]+)"""
)
KEY = re.compile(r"(?<![\w-])(?:sk-[a-zA-Z0-9_-]{16,}|ghp_[a-zA-Z0-9]{20,}|AKIA[A-Z0-9]{16})(?![\w-])")
PEM = re.compile(
    r"-----BEGIN ([A-Z0-9 ]*PRIVATE KEY)-----[\s\S]*?(?:-----END \1-----|\Z)"
)
JWT = re.compile(
    r"(?<![\w.-])eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*(?![\w.-])"
)


def redact_evidence(text: str) -> str:
    text = ANSI.sub("", text)
    text = "".join(
        char for char in text
        if char in "\n\t" or unicodedata.category(char) not in {"Cc", "Cf", "Cs"}
    )
    # Mask scheme and value together before masking labeled assignments.
    text = PEM.sub(MASK, text)
    text = BEARER.sub(MASK, text)
    text = ASSIGNMENT.sub(lambda match: match[1] + MASK, text)
    return KEY.sub(MASK, JWT.sub(MASK, text))
