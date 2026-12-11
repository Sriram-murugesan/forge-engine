"""Recognizing secrets, so that they aren't sent to a model provider.

This catches common mistakes, not everything: a secret in an ordinary file, with no
recognizable format, looks like any other text.
"""

import re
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

_VALUES = re.compile(
    r"""
    -----BEGIN\ [A-Z ]*PRIVATE\ KEY-----.*?(?:-----END\ [A-Z ]*PRIVATE\ KEY-----|\Z)
    | \b(?:
        sk[-_](?=[\w-]*\d)[\w-]{20,}             # OpenAI, Anthropic, OpenRouter, Stripe
        | gsk_\w{20,}                            # Groq
        | gh[pousr]_\w{30,} | github_pat_\w{30,}
        | glpat-[\w-]{20,}
        | hf_[A-Za-z]{30,}
        | npm_[A-Za-z0-9]{36}
        | xox[abeprs]-[\w-]{10,}                 # Slack
        | (?:AKIA|ASIA)[A-Z0-9]{16}\b            # AWS
        | AIza[\w-]{35}                          # Google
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


def remove_secrets(text: str) -> str:
    """Replace anything in the format of a well-known kind of key."""
    return _VALUES.sub(REMOVED, text)
