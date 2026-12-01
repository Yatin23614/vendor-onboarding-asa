"""Pip's knowledge: the plain-English help pages in backend/help/, split at "## " headings.

One chunk per heading, so a question lands on one answer. A chunk id is "<page>#<slug of the heading>"."""

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

HELP_DIR = Path(__file__).resolve().parent.parent.parent / "help"


@dataclass(frozen=True)
class Chunk:
    id: str
    page: str
    title: str
    text: str


def slug(heading: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", heading.lower()).strip("-")


def split_page(page: str, markdown: str) -> list[Chunk]:
    out = []
    for part in re.split(r"(?m)^## ", markdown)[1:]:  # text before the first "## " is the page title
        heading, _, body = part.partition("\n")
        heading, body = heading.strip(), body.strip()
        if heading and body:
            out.append(Chunk(f"{page}#{slug(heading)}", page, heading, body))
    return out


@lru_cache(maxsize=1)
def chunks() -> list[Chunk]:
    out = []
    for path in sorted(HELP_DIR.glob("*.md")):
        out.extend(split_page(path.stem, path.read_text(encoding="utf-8")))
    return out
