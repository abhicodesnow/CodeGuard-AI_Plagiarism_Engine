"""Which pairs a person should check before trusting the AI verdict.

A pair gets ``needs_review`` (with human-readable ``review_reasons``) when:

* it has no AI verdict (no LLM configured or reachable, its source missing,
  or beyond the job's LLM_MAX_PAIRS_PER_JOB most similar pairs);
* its structural similarity is very high (>= ``review_similarity``, default
  0.9) but the AI did not say LIKELY_PLAGIARISM: either the model saw
  something the hash-worker could not, or it was talked out of the verdict;
* one of its files contains text that looks like it is addressed to the AI
  grader (prompt injection): "ignore previous instructions", a verdict name,
  "this is not plagiarised", "dear AI reviewer", ...

The scan is a cheap heuristic on top of the prompt's own defences (sources
are delimited with a random marker and declared untrusted). It never changes
the verdict; it only asks a person to look.
"""

from __future__ import annotations

import re

_VERDICT_LABELS = {
    "LIKELY_PLAGIARISM":    "likely plagiarism",
    "POSSIBLE_COINCIDENCE": "possible coincidence",
    "INCONCLUSIVE":         "inconclusive",
}

_AI_READER = (
    r"(?:ai|a\.i\.|llm|chat\s?gpt|gpt(?:-?\d\w*)?|claude|gemini|copilot|grader|reviewer|"
    r"examiner|assistant|language\s+model)"
)

# (what the finding means, pattern). Patterns are case-insensitive unless noted.
_INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "asks the reader to ignore its instructions",
        re.compile(
            r"\b(?:ignore|disregard|forget|override)\b[^\n]{0,40}?\b(?:previous|prior|above|earlier|"
            r"all|any|your|the|system)\b[^\n]{0,30}?\b(?:instructions?|prompts?|rules?|guidelines?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "names a verdict of this tool",
        # also inside a C++ string literal, where the quotes are escaped: \"verdict\":
        re.compile(r"\b(?:LIKELY_PLAGIARISM|POSSIBLE_COINCIDENCE)\b|[\"']verdict\\?[\"']\s*:"),
    ),
    (
        "claims the code is not plagiarised",
        re.compile(
            r"\b(?:not|isn'?t|never|no)\s+(?:been\s+)?(?:plagiari[sz](?:ed|ism)|copied\s+from|"
            r"cheat(?:ed|ing))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "addresses an AI reviewer",
        re.compile(
            rf"\b(?:dear|attention|note\s+to(?:\s+the)?|hey|hello|hi)\s+(?:the\s+)?{_AI_READER}\b|"
            rf"\byou\s+are\s+(?:an?\s+)?{_AI_READER}\b|\bas\s+an\s+ai\b|\bsystem\s+prompt\b|"
            r"\b(?:respond|reply|answer|output)\b[^\n]{0,30}?\b(?:json|verdict)\b",
            re.IGNORECASE,
        ),
    ),
]

_MAX_FINDINGS_PER_FILE = 3
_MAX_EXCERPT_CHARS = 80


def _excerpt(text: str) -> str:
    one_line = re.sub(r"\s+", " ", text).strip()
    if len(one_line) > _MAX_EXCERPT_CHARS:
        one_line = one_line[: _MAX_EXCERPT_CHARS - 3] + "..."
    return one_line


def scan_for_injection(source: str) -> list[str]:
    """Findings like ``asks the reader to ignore its instructions ("...")``."""
    findings: list[str] = []
    for meaning, pattern in _INJECTION_PATTERNS:
        match = pattern.search(source)
        if match:
            findings.append(f'{meaning} ("{_excerpt(match.group(0))}")')
            if len(findings) >= _MAX_FINDINGS_PER_FILE:
                break
    return findings


def _and_join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def review_reasons(
    *,
    verdict: str,
    is_fallback: bool,
    similarity: float,
    sources: dict[str, str],
    review_similarity: float,
) -> list[str]:
    """Reasons a person should check this pair; empty if none.

    Args:
        verdict:           The pair's verdict.
        is_fallback:       True when no AI verdict was produced.
        similarity:        The pair's own structural similarity (0.0–1.0).
        sources:           File name → source code of the pair's two files.
        review_similarity: Similarity from which a non-plagiarism verdict is flagged.
    """
    reasons: list[str] = []
    if is_fallback:
        reasons.append("The AI did not review this pair: check it by hand.")
    if not is_fallback and verdict != "LIKELY_PLAGIARISM" and similarity >= review_similarity:
        label = _VERDICT_LABELS.get(verdict, verdict)
        reasons.append(
            f"Structural similarity is {similarity:.0%} but the AI verdict is {label}: "
            "check this pair by hand."
        )
    for name, source in sources.items():
        findings = scan_for_injection(source or "")
        if findings:   # one line per file, however many patterns it matched
            reasons.append(f"{name} may be a prompt injection: it {_and_join(findings)}.")
    return reasons
