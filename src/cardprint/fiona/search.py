"""Local name search over Fiona people.

The xAPI has no search endpoint ("You cannot search on people in the API").
The list endpoints return ``{id, description}`` for everyone in a guestbook
or volunteer edition, so we load those once into a ``PeopleIndex`` and
search it in memory. One list call per guestbook or edition per refresh.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from difflib import SequenceMatcher
from typing import TYPE_CHECKING, Iterable

from .models import PersonKind, PersonRef, Source

if TYPE_CHECKING:
    from .client import FionaClient

# Letters NFKD does not decompose into ASCII.
_TRANSLIT = str.maketrans({"ø": "o", "æ": "ae", "œ": "oe", "đ": "d", "ł": "l", "þ": "th", "ð": "d", "ı": "i"})
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)


def normalize(text: str) -> str:
    """Lowercase, strip accents and punctuation: 'Ørjan Nåvik-Ståle' -> 'orjan navik stale'."""
    text = text.casefold().translate(_TRANSLIT)
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^0-9a-z]+", " ", text).split())


@dataclass(frozen=True)
class SearchHit:
    ref: PersonRef
    score: float


@dataclass(frozen=True)
class _Entry:
    ref: PersonRef
    norm: str
    tokens: tuple[str, ...]


def _score(query: str, q_tokens: list[str], entry: _Entry) -> float:
    if not q_tokens:
        return 0.0
    if entry.norm == query:
        return 100.0
    # Every query word is the start of some name word: "jo col" -> "Joe Cole".
    if all(any(t.startswith(q) for t in entry.tokens) for q in q_tokens):
        bonus = 10.0 if entry.norm.startswith(query) else 0.0
        return 80.0 + bonus
    # Every query word appears somewhere in the name: "ole" -> "Joe Cole".
    if all(q in entry.norm for q in q_tokens):
        return 60.0
    # Typos: each query word is close to some name word.
    sims = [max((SequenceMatcher(None, q, t).ratio() for t in entry.tokens), default=0.0) for q in q_tokens]
    avg = sum(sims) / len(sims)
    return 50.0 * avg if min(sims) >= 0.7 else 0.0


class PeopleIndex:
    def __init__(self, refs: Iterable[PersonRef] = ()):
        self._entries: list[_Entry] = []
        self.loaded_at: datetime | None = None
        self.sources: list[Source] = []
        self.errors: dict[Source, Exception] = {}
        self.replace(refs)

    def replace(self, refs: Iterable[PersonRef]) -> None:
        self._entries = []
        for r in refs:
            norm = normalize(r.name)
            self._entries.append(_Entry(r, norm, tuple(norm.split())))
        self.loaded_at = datetime.now(timezone.utc)

    def __len__(self) -> int:
        return len(self._entries)

    def refresh(self, client: FionaClient, sources: list[Source] | None = None) -> None:
        """Reload names from Fiona. A source that fails is recorded in ``errors``, not raised."""
        if sources is None:
            sources = client.list_sources(active_only=True)
        refs: list[PersonRef] = []
        errors: dict[Source, Exception] = {}
        for src in sources:
            try:
                refs.extend(client.list_people(src))
            except Exception as e:  # keep the other sources usable
                errors[src] = e
        self.sources, self.errors = sources, errors
        self.replace(refs)

    def search(self, query: str, *, limit: int = 25, kind: PersonKind | None = None) -> list[SearchHit]:
        query = query.strip()
        candidates = [e for e in self._entries if kind is None or e.ref.kind is kind]
        if _UUID_RE.match(query):
            return [SearchHit(e.ref, 100.0) for e in candidates if e.ref.id.lower() == query.lower()]
        nq = normalize(query)
        q_tokens = nq.split()
        hits = [SearchHit(e.ref, s) for e in candidates if (s := _score(nq, q_tokens, e)) > 0]
        hits.sort(key=lambda h: (-h.score, normalize(h.ref.name)))
        return hits[:limit]
