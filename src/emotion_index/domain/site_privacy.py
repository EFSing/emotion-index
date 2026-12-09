"""Recognizable private text that must stay out of public site artifacts."""

import re


PRIVATE_SITE_TEXT = re.compile(
    r"(?<!\w)sk-[A-Za-z0-9_-]{8,}"
    r"|\bbearer\s+\S+"
    r"|xq_a_token|EMOTION_INDEX_SMTP_PASSWORD|EMOTION_INDEX_BARK_KEY|DEEPSEEK_API_KEY"
    r'|\b(?:set-cookie|cookie|authorization|api[_ -]key|device[_ -]key)["\x27]?\s*[:=]'
    r"|/(?:opt|var/lib|etc)/emotion-index"
    r"|(?:c:[/\\]+users|d:[/\\]+chatgpt)[/\\]+|file:/+"
    r"|(?<![\w./])/(?:home|Users|root|tmp|etc|opt|var)/[^\s/]"
    r"|(?<!\w)[a-z]:[/\\]+[^\s/\\]"
    r"|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}",
    re.IGNORECASE,
)
