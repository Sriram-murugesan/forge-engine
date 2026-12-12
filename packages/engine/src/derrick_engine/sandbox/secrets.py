"""Recognizing secrets, so that they aren't sent to a model provider.

This catches common mistakes, not everything: a secret in an ordinary file, with no
recognizable format, looks like any other text.
"""

import math
import re
from collections import Counter
from collections.abc import Iterable
from pathlib import PurePath

REMOVED = "[secret removed by Derrick]"

_FILES = re.compile(
    r"""
    \.env(\..+)? | .+\.env | \.envrc
    | \.netrc | \.npmrc | \.pypirc | \.pgpass | \.htpasswd | \.git-credentials
    | id_(rsa|dsa|ecdsa|ed25519)
    | credentials\.json | service[-_]?account.*\.json | secrets\.(json|ya?ml|toml)
    | .+\.(p12|pfx|jks|keystore|kdbx|tfvars|tfstate)
    """,
    re.VERBOSE | re.IGNORECASE,
)
# Roughly the same, for programs that take shell-style patterns. These hide more than they
# need to, such as templates and public certificates.
SECRET_PATTERNS = (
    *(".env", ".env.*", "*.env", ".envrc"),
    *(".netrc", ".npmrc", ".pypirc", ".pgpass", ".htpasswd", ".git-credentials"),
    *("id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "*.pem", "*.key"),
    *("credentials.json", "service*account*.json"),
    *("secrets.json", "secrets.yml", "secrets.yaml", "secrets.toml"),
    *("*.p12", "*.pfx", "*.jks", "*.keystore", "*.kdbx", "*.tfvars", "*.tfstate"),
    *(".aws/**", ".azure/**", ".gnupg/**", ".kube/**", ".ssh/**"),
)
_TEMPLATE = re.compile(r".+\.(example|sample|template|dist)", re.IGNORECASE)
_DIRECTORIES = frozenset({".aws", ".azure", ".gnupg", ".kube", ".ssh"})

# Names that suggest secrets, in files that hold settings rather than code. Reading them needs
# the user's permission each time.
_SENSITIVE_WORD = r"secrets?|credentials?|passwords?|passwd|tokens?|private|prod|production"
_SENSITIVE_FILE = re.compile(
    rf"(?:.*[._-])?(?:{_SENSITIVE_WORD})(?:[._-].*)?\.(?:ya?ml|json|toml|ini|cfg|conf|properties"
    rf"|txt|xml|plist)|(?:[^.]*[_-])?(?:{_SENSITIVE_WORD})(?:[_-][^.]*)?",
    re.IGNORECASE,
)
# Only these, as code often has directories called private or prod.
_SENSITIVE_DIRECTORY = re.compile(r"secrets?|credentials?", re.IGNORECASE)

_VALUES = re.compile(
    r"""
    -----BEGIN\ [A-Z ]*PRIVATE\ KEY-----.*?(?:-----END\ [A-Z ]*PRIVATE\ KEY-----|\Z)
    | \b(?:
        (?P<sk>sk[-_][\w-]{20,})                # OpenAI, Anthropic, OpenRouter, Stripe
        | gsk_\w{20,}                            # Groq
        | gh[pousr]_\w{30,} | github_pat_\w{30,}
        | glpat-[\w-]{20,}
        | hf_[A-Za-z]{30,}
        | npm_[A-Za-z0-9]{36}
        | xox[abeprs]-[\w-]{10,}                 # Slack
        | (?:AKIA|ASIA)[A-Z0-9]{16}\b            # AWS
        | AIza[\w-]{35}                          # Google
        | ya29\.[\w-]{20,}                        # Google OAuth
        | eyJ[\w-]{10,}\.eyJ[\w-]{10,}\.[\w-]{10,}  # JSON web token
        | SG\.[\w-]{16,}\.[\w-]{16,}              # SendGrid
        | rk_(?:live|test)_\w{20,}               # Stripe
        | shp(?:at|ca|pa|ss)_[a-fA-F0-9]{32}     # Shopify
        | dop_v1_[a-f0-9]{64}                    # DigitalOcean
        | hvs\.[\w-]{20,}                        # Vault
        | (?<=[Bb]earer\ )[\w~+/.-]{16,}=*       # an Authorization header
    )
    """,
    re.VERBOSE | re.DOTALL,
)


def is_secret_file(name: str) -> bool:
    return _FILES.fullmatch(name) is not None and _TEMPLATE.fullmatch(name) is None


def is_secret_directory(name: str) -> bool:
    return name.casefold() in _DIRECTORIES


def is_secret_path(path: PurePath) -> bool:
    return is_secret_file(path.name) or any(map(is_secret_directory, path.parts))


# A password in a URL, such as a Git remote's.
# Found from "://", as looking for a scheme first would scan long words again and again.
_URL_PASSWORD = re.compile(r"(://[^\s/:@]+:)[^\s/@]+(?=@)")
# A setting whose name suggests a secret, on a line of its own, such as `password: hunter2`
# or `"api_key": "x"`. Code that only refers to a secret, such as `token = get_token()`, is left.
_SETTING = re.compile(
    r"""
    ^(?P<name>[ \t]*(?:export[ \t]+)?["']?[\w.-]{0,80}
        (?:passw(?:or)?d|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|auth)
        [\w.-]{0,80}["']?[ \t]*[:=][ \t]*)
    (?P<value>"[^"\n]{4,}"|'[^'\n]{4,}'|(?![\w]+(?:\.[\w]+)+[ \t]*,?$)[^\s"'#;,()\[\]{}]{6,})
    (?P<rest>[ \t]*,?[ \t]*(?:\#.*)?)$
    """,
    re.VERBOSE | re.IGNORECASE | re.MULTILINE,
)
# Long base64, such as one line of a private key found by searching. Hexadecimal, like Git's
# hashes, has no capital letters, so isn't mistaken for it.
_BASE64 = re.compile(r"[A-Za-z0-9+/]{40,}={0,2}")

# Shorter random-looking tokens, which keys in no known format often are. Words, even run
# together as names in code, have long runs of one case, so they are left. Tested on 5,000
# files of code: it catches about 80% of random 24 to 40 character tokens, and mistook 7 names.
_TOKEN = re.compile(r"(?<![\w/+=.-])[A-Za-z0-9_-]{24,}(?![\w/+=-])")
_WORD = re.compile(r"[a-z]{6,}|[A-Z]{6,}")
_MIN_BITS_PER_CHARACTER = 4.0


def _looks_random(token: str) -> bool:
    if sum(c.isdigit() for c in token) < 2 or token.isupper() or token.islower():
        return False
    if _WORD.search(token):
        return False
    counts = Counter(token).values()
    bits = -sum(n / len(token) * math.log2(n / len(token)) for n in counts)
    return bits >= _MIN_BITS_PER_CHARACTER


# Secrets Derrick knows exactly, such as the user's own API keys, to remove wherever they are.
_known: frozenset[str] = frozenset()
_MIN_KNOWN = 8


def remember_secrets(values: Iterable[str]) -> None:
    """Remove these from all text from now on, in this process."""
    global _known
    _known = _known | {value for value in values if len(value) >= _MIN_KNOWN}


_PRIVATE_KEY = re.compile(rb"^-----BEGIN [A-Z ]*PRIVATE KEY-----", re.MULTILINE)


def holds_private_key(data: bytes) -> bool:
    return _PRIVATE_KEY.search(data) is not None


def is_sensitive_path(path: PurePath | str) -> bool:
    """Whether a file may hold secrets although its name isn't certain to. Includes `.git`.

    A string must be a relative path with "/" between its parts.
    """
    parts = path.split("/") if isinstance(path, str) else path.parts
    *directories, name = parts or ("",)
    if any(part.casefold() == ".git" for part in parts):
        return True
    if any(_SENSITIVE_DIRECTORY.fullmatch(part) for part in directories):
        return True
    return _SENSITIVE_FILE.fullmatch(name) is not None and _TEMPLATE.fullmatch(name) is None


def remove_secrets(text: str) -> str:
    """Replace anything that looks like a secret: the user's own keys, well-known kinds of key,
    passwords in URLs, settings named like secrets, long base64 such as the lines of a private
    key, and other random-looking tokens.
    """
    for known in _known:
        text = text.replace(known, REMOVED)
    # Each pattern finds candidates in one pass, and code checks them, as conditions written
    # into a pattern can make it scan the same text again and again: seconds for a long line.
    text = _VALUES.sub(_value, text)
    text = _URL_PASSWORD.sub(rf"\1{REMOVED}", text)
    text = _SETTING.sub(lambda m: f"{m['name']}{_quoted(m['value'])}{m['rest']}", text)
    text = _BASE64.sub(_base64, text)
    return _TOKEN.sub(lambda m: REMOVED if _looks_random(m[0]) else m[0], text)


def _quoted(value: str) -> str:
    quote = value[0] if value[0] in "\"'" else ""
    return f"{quote}{REMOVED}{quote}"


def _value(match: re.Match[str]) -> str:
    # These keys always have a digit, unlike words such as sk-learn-something.
    if match["sk"] and not any(c.isdigit() for c in match["sk"]):
        return match[0]
    return REMOVED


def _base64(match: re.Match[str]) -> str:
    # Hexadecimal, like Git's hashes, has no capital letters, so isn't mistaken for it.
    found = match[0]
    return REMOVED if any(c.isupper() for c in found) and any(c.islower() for c in found) else found
