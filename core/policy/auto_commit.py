"""Deterministic direct-write rule (ADR-0030).

The model supplies extraction and a confidence value, but only this module
decides whether a candidate may be written as ACTIVE. Everything here is
deterministic and platform-neutral.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher

from ..model import ExtractionCandidate, MemoryEntity, MemoryType
from ..normalization import normalize_content

STABLE_TYPES = (MemoryType.FACT, MemoryType.PREFERENCE, MemoryType.EVENT)
CONFLICT_SIMILARITY = 0.6
SUPPORT_SIMILARITY = 0.5

_FIRST_PERSON = re.compile(
    r"(?<![一-龥A-Za-z])我(?!们)|本人"
    r"|(?<![A-Za-z])I(?![A-Za-z])"
    r"|(?<![A-Za-z])[Mm]y(?![A-Za-z])"
    r"|(?<![A-Za-z])[Mm]e(?![A-Za-z])"
    r"|(?<![A-Za-z])[Mm]ine(?![A-Za-z])"
    r"|(?<![A-Za-z])[Mm]yself(?![A-Za-z])"
)
# Kept for callers/tests that inspect first-person wording; declarative
# subjectless Chinese statements are accepted by explicit_first_person_sentences.
_UNCERTAIN = re.compile(r"可能|也许|大概|应该|或许|说不定|好像|似乎")
_HYPOTHETICAL = re.compile(r"如果|假如|要是|万一|假设|若")
_REQUEST = re.compile(
    r"^(?:请|帮我|给我|能不能|可以|要不要)"
    r"|(?i:^(?:please\b|can you\b|could you\b|would you\b|will you\b|help me\b|remember\b))",
)
_QUESTION_TAIL = re.compile(r"[?？]\s*$|(?:吗|呢)\s*$")
_QUESTION_START = re.compile(
    r"(?i:^(?:what|when|where|who|whom|whose|which|why|how|do|does|did|"
    r"can|could|would|should|will|is|are|was|were|have|has)\b)",
)
_VAGUE_REFERENCE = re.compile(
    r"^(?:(?:user|assistant)\s*:\s*)?(?:他|她|它)(?!们)"
    r"|这个|那个|这些|那些|上面|刚才|之前说|上述"
)
_THIRD_PARTY = re.compile(
    r"^(?:(?:user|assistant)\s*:\s*)?"
    r"(?:我(?:朋友|同事|同学|老师|老板|家人|妈妈|爸爸|哥哥|姐姐|弟弟|妹妹|"
    r"儿子|女儿|老婆|老公|对象|室友|邻居)"
    r"|(?i:my\s+(?:friends?|colleagues?|classmates?|teachers?|boss|family|"
    r"mom|mother|dad|father|brothers?|sisters?|siblings?|sons?|daughters?|"
    r"wife|husband|partner|roommates?|neighbou?rs?)\b))",
)
_NEGATION = re.compile(r"不|没|没有|别|勿|未|非|无")
_SENTENCE_SPLIT = re.compile(r"[。！？!?；;\n]+")
_HIGH_RISK_CATEGORIES = frozenset({"credential", "id_number", "bank_card", "address"})
HIGH_RISK_CATEGORIES = _HIGH_RISK_CATEGORIES

_SUPPORT_STOP_WORDS = frozenset({
    "a", "an", "the", "and", "or", "but", "if", "so", "to", "of", "in", "on",
    "at", "for", "with", "from", "by", "as", "is", "are", "was", "were", "be",
    "been", "being", "am", "i", "me", "my", "mine", "myself", "you", "your",
    "yours", "we", "our", "ours", "they", "them", "their", "he", "him", "his",
    "she", "her", "it", "its", "this", "that", "these", "those", "do", "does",
    "did", "have", "has", "had", "will", "would", "can", "could", "should",
    "may", "might", "must", "not", "no", "yes", "user", "users",
})
_SUPPORT_STOP_CHARS = frozenset("的了是我你他她它们在有和就都也很还要吗呢吧啊用户")
_WORD_TOKEN = re.compile(r"[a-z0-9]+(?:['’][a-z]+)?")
_CJK_CHAR = re.compile(r"[一-鿿]")
_SPEAKER_PREFIX = re.compile(r"(?i)^(?:user|assistant)\s*:\s*")


def _support_tokens(text: str) -> list[str]:
    value = unicodedata.normalize("NFKC", _SPEAKER_PREFIX.sub("", text.strip())).lower()
    tokens: list[str] = []
    for word in _WORD_TOKEN.findall(value):
        if len(word) <= 1 and not word.isdigit():
            continue
        if word in _SUPPORT_STOP_WORDS:
            continue
        if len(word) > 3 and word.endswith("'s"):
            word = word[:-2]
        if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        tokens.append(word)
    for char in _CJK_CHAR.findall(value):
        if char not in _SUPPORT_STOP_CHARS:
            tokens.append(char)
    return tokens


def _tokens_match(left: str, right: str) -> bool:
    if left == right:
        return True
    return (
        len(left) >= 4 and len(right) >= 4
        and (left.startswith(right) or right.startswith(left))
    )


def token_containment(candidate_text: str, source_text: str) -> float:
    """Fraction of candidate content tokens grounded in one source sentence."""
    candidate_tokens = _support_tokens(candidate_text)
    source_tokens = _support_tokens(source_text)
    if not candidate_tokens or not source_tokens:
        return 0.0
    matched = sum(
        1 for token in candidate_tokens
        if any(_tokens_match(token, source) for source in source_tokens)
    )
    return matched / len(candidate_tokens)


@dataclass(frozen=True, slots=True)
class AutoCommitDecision:
    commit: bool
    rule: str
    reason: str


def similarity(left: str, right: str) -> float:
    """Sequence ratio on normalized text; stdlib and reproducible."""
    return SequenceMatcher(
        None, normalize_content(left), normalize_content(right),
    ).ratio()


def explicit_first_person_sentences(messages: tuple[str, ...]) -> tuple[str, ...]:
    """Declarative user sentences that may support a memory.

    Chinese chat commonly omits the subject (e.g. “周一排练停电五分钟。”),
    so subjectless declarative sentences count; questions, requests,
    hypotheticals, uncertain statements and leading third-party subjects do not.
    """
    found: list[str] = []
    for message in messages:
        for sentence in _SENTENCE_SPLIT.split(message):
            text = sentence.strip()
            if not text:
                continue
            if _THIRD_PARTY.search(text):
                continue
            if (
                _QUESTION_TAIL.search(text) or _QUESTION_START.search(text)
                or _REQUEST.search(text)
            ):
                continue
            if _HYPOTHETICAL.search(text) or _UNCERTAIN.search(text):
                continue
            found.append(text)
    return tuple(found)


def is_explicit_first_person(messages: tuple[str, ...]) -> bool:
    return bool(explicit_first_person_sentences(messages))


def has_polarity_mismatch(left: str, right: str) -> bool:
    """A negation flip means the two sentences are not the same fact."""
    left_text = normalize_content(left)
    right_text = normalize_content(right)
    return bool(_NEGATION.search(left_text)) != bool(_NEGATION.search(right_text))


def has_support(candidate: ExtractionCandidate, messages: tuple[str, ...]) -> bool:
    """The candidate must be grounded in at least one captured user sentence."""
    return any(
        max(
            similarity(candidate.content, message),
            token_containment(candidate.content, message),
        ) >= SUPPORT_SIMILARITY
        for message in messages
    )


def has_vague_reference(candidate: ExtractionCandidate) -> bool:
    return _VAGUE_REFERENCE.search(candidate.content) is not None


def has_conflict(
    candidate: ExtractionCandidate, active_memories: tuple[MemoryEntity, ...],
    *, consolidation_similarity: float,
) -> bool:
    """Same-type, similar-but-not-identical ACTIVE memory means uncertainty."""
    for active in active_memories:
        if active.memory_type is not candidate.memory_type:
            continue
        score = similarity(candidate.content, active.content)
        if score < CONFLICT_SIMILARITY:
            continue
        if has_polarity_mismatch(candidate.content, active.content):
            return True
        if consolidation_similarity > 0 and score >= consolidation_similarity:
            continue
        return True
    return False


def should_auto_commit(
    candidate: ExtractionCandidate, messages: tuple[str, ...],
    active_memories: tuple[MemoryEntity, ...], *,
    confidence_threshold: float, consolidation_similarity: float,
    sensitive_detected: frozenset[str] = frozenset(),
) -> AutoCommitDecision:
    if candidate.memory_type not in STABLE_TYPES:
        return AutoCommitDecision(False, "type_not_stable", "EVENT is candidate-only")
    if candidate.confidence is None or candidate.confidence < confidence_threshold:
        return AutoCommitDecision(False, "low_confidence", "below threshold")
    if not is_explicit_first_person(messages):
        return AutoCommitDecision(
            False, "no_explicit_statement", "no declarative first-person sentence",
        )
    if not has_support(candidate, explicit_first_person_sentences(messages)):
        return AutoCommitDecision(False, "insufficient_support", "not grounded")
    if has_vague_reference(candidate):
        return AutoCommitDecision(False, "vague_reference", "unresolved reference")
    if sensitive_detected & _HIGH_RISK_CATEGORIES:
        return AutoCommitDecision(
            False, "sensitive_category", "high-risk category stays candidate",
        )
    if has_conflict(
        candidate, active_memories,
        consolidation_similarity=consolidation_similarity,
    ):
        return AutoCommitDecision(False, "conflict", "conflicting active memory")
    return AutoCommitDecision(True, "explicit_first_person_stable_attribute", "ok")
