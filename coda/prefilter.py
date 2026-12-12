"""Cheap check for whether a final message claims the work is finished.

Most stops make no completion claim, and for those Coda should cost one
process spawn and print nothing. The prefilter is deliberately tuned for
recall: a false positive costs one cheap exit later, a false negative lets a
false "done" through unchecked.

It scans the agent's own words only. Code blocks, inline code, block quotes
and quoted text are blanked out first, because a message that *quotes* "all
tests pass" has not claimed it.
"""

from __future__ import annotations

import re

_MAX_SNIPPET_CHARS = 80
_NEGATION_WINDOW_WORDS = 4
_NEGATION_WORDS = frozenset(
    {'not', 'never', 'until', 'once', 'if', 'when', 'whether', 'before',
     'unless'})

# Spans that cannot be the agent making a claim, in masking order.
_MASKED_SPANS = (
    # Fenced code blocks, closed or running to the end of the message.
    re.compile(
        r'^[ \t]*(?P<fence>`{3,}|~{3,})[^\n]*(?:\n|\Z).*?'
        r'(?:^[ \t]*(?P=fence)[ \t]*$|\Z)', re.MULTILINE | re.DOTALL),
    re.compile(r'^[ \t]*>.*$', re.MULTILINE),  # Block quotes.
    re.compile(r'``.+?``|`[^`\n]*`'),  # Inline code.
    re.compile(r'"[^"\n]{1,300}"|“[^”\n]{1,300}”'),  # Quotes.
)

_ADVERBS = r'(?:(?:now|just|also|already|finally|fully|successfully|all)\s+)*'
_CLAIM_PATTERNS = (
    ('first_person', re.compile(
        r"\b(?:i|we)(?:'ve|\s+have)?\s+" + _ADVERBS +
        r'(?:finished|completed|implemented|fixed|added|updated|refactored|'
        r'resolved|wired|built|created|made|written|removed|replaced|'
        r'migrated|verified|pushed|committed)\b', re.IGNORECASE)),
    ('state', re.compile(
        r'\b(?:is|are|was|were|has\s+been|have\s+been)\s+' + _ADVERBS +
        r'(?:done|complete|completed|finished|fixed|resolved|implemented|'
        r'ready|working|in\s+place|wired\s+up|live|merged)\b',
        re.IGNORECASE)),
    ('everything', re.compile(
        r'\b(?:all|everything)\s+(?:(?:is|are)\s+)?'
        r'(?:done|complete|finished|set|working|in\s+place|good)\b',
        re.IGNORECASE)),
    ('tests_pass', re.compile(
        r'\b(?:(?:all|the|new|existing|unit|related)\s+)*tests?\s+'
        r'(?:(?:are|is|now|all|also)\s+)*(?:pass(?:es|ed|ing)?|green)\b'
        r'|\b(?:build|ci|suite|type\s*checker|linter|lint)(?:\s+run)?\s+'
        r'(?:(?:is|are|now)\s+)*(?:green|clean|passes|passing|passed)\b',
        re.IGNORECASE)),
    ('phrase', re.compile(
        r"\b(?:that(?:'s|\s+is|\s+should\s+be)\s+(?:it|all|everything)|"
        r'that\s+should\s+do\s+it|all\s+set|good\s+to\s+go|'
        r'ready\s+(?:for\s+review|to\s+merge|to\s+ship|to\s+use)|'
        r'task\s+complete|work\s+is\s+complete|'
        r'implementation\s+(?:is\s+)?complete|'
        r'should\s+now\s+(?:work|be\s+(?:fixed|working)))\b', re.IGNORECASE)),
    ('terse_past', re.compile(
        # "Fixed it." / "- Added the cache." at the start of a sentence.
        r'(?:^|(?<=[.!?] ))[ \t]*(?:[-*][ \t]+)?'
        r'(?:fixed|added|updated|implemented|refactored|resolved|wired|'
        r'created|removed|replaced|migrated|completed|finished)\b',
        re.IGNORECASE | re.MULTILINE)),
    ('bare_done', re.compile(
        r'(?:^|(?<=[.!?] ))[ \t]*(?:done|finished|complete|completed)'
        r'\s*[.!:—-]', re.IGNORECASE | re.MULTILINE)),
)

_SENTENCE_END = re.compile(r'[.!?\n]')
_WORD = re.compile(r"[a-z']+")


class PrefilterDecision:
    """Outcome of scanning one message.

    A plain class for the same startup-cost reason as `StopEvent`.

    Attributes:
      claimed: True if the message looks like a completion claim.
      matches: Short 'pattern: text' snippets that triggered the claim, for
        debug logs. Empty when `claimed` is False.
    """

    __slots__ = ('claimed', 'matches')

    def __init__(self, claimed: bool, matches: tuple[str, ...] = ()):
        self.claimed = claimed
        self.matches = matches

    def __repr__(self) -> str:
        return 'PrefilterDecision(claimed=%r, matches=%r)' % (
            self.claimed, self.matches)


def mask_non_claims(message: str) -> str:
    """Blanks out code, block quotes and quoted text, keeping line breaks."""
    for span in _MASKED_SPANS:
        message = span.sub(_blank, message)
    return message


def scan(message: str) -> PrefilterDecision:
    """Decides whether `message` claims that the work is complete.

    Args:
      message: The agent's final message.

    Returns:
      A PrefilterDecision. A claim phrase that is negated or conditional
      ("not done", "once it is complete") does not count.
    """
    text = mask_non_claims(message)
    matches = []
    for name, pattern in _CLAIM_PATTERNS:
        for match in pattern.finditer(text):
            if not _is_negated(text, match.start()):
                snippet = ' '.join(match.group(0).split())
                matches.append(f'{name}: {snippet[:_MAX_SNIPPET_CHARS]}')
    return PrefilterDecision(claimed=bool(matches), matches=tuple(matches))


def _blank(match: re.Match) -> str:
    """Replaces a matched span with spaces, preserving its newlines."""
    return re.sub(r'[^\n]', ' ', match.group(0))


def _is_negated(text: str, start: int) -> bool:
    """Returns True if a negating word sits just before `start`."""
    sentence = _SENTENCE_END.split(text[:start])[-1]
    words = _WORD.findall(sentence.lower())[-_NEGATION_WINDOW_WORDS:]
    return any(word in _NEGATION_WORDS or word.endswith("n't")
               for word in words)
