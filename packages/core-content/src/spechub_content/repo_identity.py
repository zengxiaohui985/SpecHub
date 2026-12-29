"""Shared comparison key for registered Git origins. Never return credentials."""
from __future__ import annotations

import hashlib
import re
from urllib.parse import urlsplit


def display_remote(remote: str) -> str:
    if "://" not in remote:
        return remote
    try:
        url = urlsplit(remote)
        return url._replace(netloc=url.netloc.rsplit("@", 1)[-1], query="", fragment="").geturl()
    except ValueError:
        return ""


def origin_id(remote: str) -> str:
    text = display_remote(remote.strip()).rstrip("/").removesuffix(".git")
    if not text:
        return ""
    # HTTPS and SSH clones of the same project share a host and case-sensitive path.
    if "://" in text:
        try:
            url = urlsplit(text)
            if url.hostname:
                port = url.port
                default = {"https": 443, "http": 80, "ssh": 22}.get(url.scheme)
                text = url.hostname + (f":{port}" if port and port != default else "") + url.path
        except ValueError:
            return ""
    elif match := re.fullmatch(r"[^/@:]+@([^/:]+):(.+)", text):
        text = match[1].lower() + "/" + match[2].lstrip("/")
    return hashlib.sha256(text.encode()).hexdigest()
