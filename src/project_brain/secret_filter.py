"""Replaces likely secrets with a marker before anything is stored.

This recognises common formats. It can't catch every secret, so a leaked key
must still be changed.

Every repeat below has an upper limit where it matters, so hostile text can't
make the filter slow.
"""

import re

# Known key formats. The first letters make these safe to spot anywhere.
START = r"(?<![A-Za-z0-9])"
HAS_DIGIT = r"(?=[\w-]{0,200}\d)"
KEY_FORMATS = {
    "private-key": r"-----BEGIN [A-Z ]{0,30}PRIVATE KEY-----.*?"
    r"(?:-----END [A-Z ]{0,30}PRIVATE KEY-----|\Z)",
    "aws-key": START + r"(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Za-z0-9])",
    "github-token": START + r"(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_\w{40,})",
    "gitlab-token": START + r"glpat-[\w-]{20,}",
    "anthropic-key": START + r"sk-ant-[\w-]{20,}",
    "stripe-key": START + r"[sr]k_(?:live|test)_[A-Za-z0-9]{16,}",
    "openai-key": START + r"sk-" + HAS_DIGIT + r"[\w-]{20,}",
    "google-key": START + r"AIza[\w-]{35}",
    "slack-token": START + r"xox[a-z]-[\w-]{20,}",
    "npm-token": START + r"npm_[A-Za-z0-9]{36,}",
    "jwt": START + r"eyJ[\w-]{8,}\.eyJ[\w-]{8,}\.[\w-]{8,}",
    "brain-token": START + r"brain_[0-9a-f]{40,}",
}
KEY_PATTERNS = {
    name: re.compile(pattern, re.ASCII | re.DOTALL) for name, pattern in KEY_FORMATS.items()
}

URL_PASSWORD = re.compile(r"(://[^\s/:@]{0,100}:)([^\s/@]{1,200})(?=@)")
BEARER = re.compile(r"(\bbearer\s{1,5})((?=[\w.~+/-]{0,200}\d)[\w.~+/-]{12,}=*)", re.I | re.A)
NAMED = re.compile(
    r"""((?:password|passwd|pwd|secret|token|(?:api|access|private)[_-]?key)(?:[_-]?key)?["']?\s{0,5})
        (={1,3}|:=?|=>)(\s{0,5})
        (?: (["'])(.{1,300}?)\4 | ([^\s"',;]+) )""",
    re.I | re.X,
)
# Code and placeholders, such as None, ${SECRET}, <your-key> or get_token().
NOT_A_VALUE = re.compile(
    r"[$<{\[%]|[\w.]{1,100}[(\[]|(?:none|null|true|false|undefined|string|str)\b", re.I
)


def marker(name: str) -> str:
    return f"[REDACTED:{name}]"


def filter_secrets(text: str) -> tuple[str, list[str]]:
    """Returns the safe text and the kinds of secret that were removed."""
    found: list[str] = []

    def hide(name: str) -> str:
        found.append(name)
        return marker(name)

    def hide_url(match: re.Match) -> str:
        start, value = match.groups()
        return match[0] if NOT_A_VALUE.match(value) else start + hide("url-password")

    def hide_named(match: re.Match) -> str:
        name, sign, space, quote, quoted, plain = match.groups()
        value = quoted or plain
        if NOT_A_VALUE.match(value):
            return match[0]
        # "password: required" is normal writing. Without = or quotes, only
        # hide something that looks made up.
        looks_random = len(value) >= 8 and re.search(r"\d", value) and re.search(r"[^\W\d]", value)
        if sign == ":" and not quote and not looks_random:
            return match[0]
        quote = quote or ""
        return f"{name}{sign}{space}{quote}{hide('password')}{quote}"

    for name, pattern in KEY_PATTERNS.items():
        text = pattern.sub(lambda _, name=name: hide(name), text)
    text = URL_PASSWORD.sub(hide_url, text)
    text = BEARER.sub(lambda match: match[1] + hide("password"), text)
    text = NAMED.sub(hide_named, text)
    return text, found
