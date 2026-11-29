"""Whole-document fingerprints for spotting the same content in a different file (a rescan, a re-saved
PDF, a revised edition). A bottom-k MinHash sketch: one hash per 5-word shingle, keep the k smallest.
Two sketches estimate how much text two documents share (Jaccard similarity)."""
from __future__ import annotations

import hashlib
import re

METHOD = "bottomk-128-w5"
K = 128
SHINGLE = 5
_WORD = re.compile(r"[a-z0-9]+")


def _hash(s: str) -> int:
    return int.from_bytes(hashlib.blake2b(s.encode("utf-8"), digest_size=8).digest(), "big")


def sketch(text: str, k: int = K, w: int = SHINGLE) -> list[int]:
    words = _WORD.findall((text or "").lower())
    if len(words) < w:
        return sorted({_hash(" ".join(words))}) if words else []
    hashes = {_hash(" ".join(words[i:i + w])) for i in range(len(words) - w + 1)}
    return sorted(hashes)[:k]


def encode(sk: list[int]) -> str:
    return ",".join(f"{h:016x}" for h in sk)


def decode(sig: str) -> list[int]:
    return [int(x, 16) for x in sig.split(",") if x]


def similarity(a: list[int], b: list[int], k: int = K) -> float:
    """Estimated share of text in common, 0..1."""
    if not a or not b:
        return 0.0
    sa, sb = set(a), set(b)
    union_k = sorted(sa | sb)[:k]
    both = sum(1 for h in union_k if h in sa and h in sb)
    return both / len(union_k)
