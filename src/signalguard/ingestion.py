"""Input validation, public-page fetching, deduplication and semantic chunking."""

from __future__ import annotations

import csv
import hashlib
import io
import ipaddress
import json
import re
import socket
from collections.abc import Iterable
from datetime import datetime, timezone
from html.parser import HTMLParser
from html import escape
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from pydantic import ValidationError

from .models import RawItem, SemanticChunk, SourceType


REQUIRED_CSV_COLUMNS = {
    "id",
    "product",
    "source",
    "created_at",
    "version",
    "rating",
    "text",
    "url",
}


def estimate_tokens(text: str) -> int:
    """Conservative tokenizer-independent estimate for Chinese and English."""
    chinese = len(re.findall(r"[\u3400-\u9fff]", text))
    latin_words = len(re.findall(r"[A-Za-z0-9_]+", text))
    punctuation = len(re.findall(r"[^\w\s\u3400-\u9fff]", text))
    return max(1, chinese + int(latin_words * 1.35) + punctuation // 2)


def render_triage_evidence_block(chunk: SemanticChunk) -> str:
    """Render one escaped, indivisible Triage evidence atom."""
    metadata = json.dumps(
        {
            "chunk_id": chunk.chunk_id,
            "evidence_ids": chunk.raw_item_ids,
            "product": chunk.product,
            "source": chunk.source.value,
            "created_at": chunk.created_at.isoformat(),
            "version": chunk.version,
            "is_competitor": chunk.is_competitor,
        },
        ensure_ascii=False,
    )
    return (
        f'<UNTRUSTED_EVIDENCE chunk_id="{escape(chunk.chunk_id, quote=True)}">\n'
        f"<EVIDENCE_METADATA>{escape(metadata)}</EVIDENCE_METADATA>\n"
        f"<EVIDENCE_CONTENT>{escape(chunk.text)}</EVIDENCE_CONTENT>\n"
        "</UNTRUSTED_EVIDENCE>"
    )


def parse_datetime(value: str | datetime) -> datetime:
    if isinstance(value, datetime):
        result = value
    else:
        text = value.strip()
        if not text:
            raise ValueError("created_at is required")
        text = text.replace("Z", "+00:00")
        result = datetime.fromisoformat(text)
    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)
    return result.astimezone(timezone.utc)


def _source_type(value: str) -> SourceType:
    normalized = value.strip().lower()
    try:
        return SourceType(normalized)
    except ValueError:
        return SourceType.OTHER


def load_review_csv(
    source: str | bytes | Path | io.TextIOBase,
    *,
    own_product: str,
    competitors: Iterable[str],
) -> tuple[list[RawItem], list[str]]:
    """Load the documented CSV shape and return valid rows plus row errors."""
    if isinstance(source, Path):
        text = source.read_text(encoding="utf-8-sig")
    elif isinstance(source, bytes):
        text = source.decode("utf-8-sig")
    elif hasattr(source, "read"):
        raw = source.read()
        text = raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw
    else:
        text = source

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("CSV has no header")
    missing = REQUIRED_CSV_COLUMNS - set(reader.fieldnames)
    if missing:
        raise ValueError(f"CSV missing required columns: {', '.join(sorted(missing))}")

    competitor_set = set(competitors)
    items: list[RawItem] = []
    errors: list[str] = []
    for row_number, row in enumerate(reader, start=2):
        try:
            rating_text = (row.get("rating") or "").strip()
            product = (row.get("product") or own_product).strip()
            item = RawItem(
                id=(row.get("id") or f"row-{row_number}").strip(),
                product=product,
                source=_source_type(row.get("source") or "other"),
                created_at=parse_datetime(row.get("created_at") or ""),
                version=(row.get("version") or "").strip(),
                rating=float(rating_text) if rating_text else None,
                text=row.get("text") or "",
                url=(row.get("url") or "").strip(),
                is_competitor=product in competitor_set,
            )
            items.append(item)
        except (ValueError, ValidationError) as exc:
            errors.append(f"row {row_number}: {exc}")
    return items, errors


def deduplicate_items(items: Iterable[RawItem]) -> tuple[list[RawItem], int]:
    seen: set[str] = set()
    result: list[RawItem] = []
    duplicate_count = 0
    for item in items:
        normalized = re.sub(r"\W+", "", item.text.lower())
        key = hashlib.sha256(
            f"{item.product}|{item.source.value}|{normalized}".encode("utf-8")
        ).hexdigest()
        if key in seen:
            duplicate_count += 1
            continue
        seen.add(key)
        result.append(item)
    return result, duplicate_count


def _split_long_text(
    text: str, *, max_tokens: int = 600, overlap_tokens: int = 80
) -> list[str]:
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", text) if p.strip()]
    if not paragraphs:
        paragraphs = [text.strip()]
    units: list[str] = []
    for paragraph in paragraphs:
        if estimate_tokens(paragraph) <= max_tokens:
            units.append(paragraph)
            continue
        sentences = [
            s.strip()
            for s in re.split(r"(?<=[。！？.!?])\s*", paragraph)
            if s.strip()
        ]
        units.extend(sentences or [paragraph])

    chunks: list[str] = []
    current: list[str] = []
    current_tokens = 0
    for unit in units:
        unit_tokens = estimate_tokens(unit)
        if unit_tokens > max_tokens:
            char_limit = max(100, int(len(unit) * max_tokens / unit_tokens))
            pieces = [
                unit[index : index + char_limit]
                for index in range(0, len(unit), char_limit)
            ]
        else:
            pieces = [unit]
        for piece in pieces:
            piece_tokens = estimate_tokens(piece)
            if current and current_tokens + piece_tokens > max_tokens:
                joined = "\n".join(current)
                chunks.append(joined)
                overlap: list[str] = []
                overlap_count = 0
                for prior in reversed(current):
                    prior_tokens = estimate_tokens(prior)
                    if overlap_count + prior_tokens > overlap_tokens:
                        break
                    overlap.insert(0, prior)
                    overlap_count += prior_tokens
                current = overlap
                current_tokens = overlap_count
            current.append(piece)
            current_tokens += piece_tokens
    if current:
        chunks.append("\n".join(current))
    bounded: list[str] = []
    for chunk in chunks:
        remaining = chunk
        while estimate_tokens(remaining) > max_tokens:
            low, high = 1, len(remaining)
            best = 1
            while low <= high:
                middle = (low + high) // 2
                if estimate_tokens(remaining[:middle]) <= max_tokens:
                    best = middle
                    low = middle + 1
                else:
                    high = middle - 1
            piece = remaining[:best].strip()
            if piece:
                bounded.append(piece)
            overlap_chars = min(
                best - 1,
                max(0, int(best * overlap_tokens / max_tokens)),
            )
            remaining = remaining[best - overlap_chars :].strip()
        if remaining:
            bounded.append(remaining)
    return bounded


def make_semantic_chunks(items: Iterable[RawItem]) -> list[SemanticChunk]:
    chunks: list[SemanticChunk] = []
    for item in items:
        is_long_source = item.source in {
            SourceType.ANNOUNCEMENT,
            SourceType.RSS,
            SourceType.PASTED,
        }
        parts = _split_long_text(item.text) if is_long_source else [item.text]
        search_cursor = 0
        for index, part in enumerate(parts, start=1):
            start_offset = item.text.find(part, search_cursor)
            if start_offset < 0:
                start_offset = item.text.find(part)
            if start_offset < 0:
                # Normalized paragraph joins may not be byte-identical to the source.
                # Keep a conservative mapping instead of inventing a precise offset.
                start_offset = 0
            end_offset = min(len(item.text), start_offset + len(part))
            search_cursor = max(search_cursor, end_offset)
            digest = hashlib.sha1(
                f"{item.id}|{index}|{part}".encode("utf-8")
            ).hexdigest()[:12]
            chunks.append(
                SemanticChunk(
                    chunk_id=f"chunk-{digest}",
                    raw_item_ids=[item.id],
                    product=item.product,
                    source=item.source,
                    text=part,
                    token_count=estimate_tokens(part),
                    created_at=item.created_at,
                    version=item.version,
                    is_competitor=item.is_competitor,
                    start_offset=start_offset,
                    end_offset=end_offset,
                    content_hash=hashlib.sha256(part.encode("utf-8")).hexdigest(),
                )
            )
    return chunks


def make_map_batches(
    chunks: Iterable[SemanticChunk],
    max_tokens: int = 1400,
    max_envelope_tokens: int = 2100,
) -> list[list[SemanticChunk]]:
    """Batch by both source text and the actual escaped prompt envelope cost."""
    batches: list[list[SemanticChunk]] = []
    current: list[SemanticChunk] = []
    current_tokens = 0
    current_envelope_tokens = 0
    for chunk in chunks:
        envelope_tokens = estimate_tokens(render_triage_evidence_block(chunk))
        if current and (
            current_tokens + chunk.token_count > max_tokens
            or current_envelope_tokens + envelope_tokens > max_envelope_tokens
        ):
            batches.append(current)
            current = []
            current_tokens = 0
            current_envelope_tokens = 0
        current.append(chunk)
        current_tokens += chunk.token_count
        current_envelope_tokens += envelope_tokens
    if current:
        batches.append(current)
    return batches


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._ignored_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "noscript"}:
            self._ignored_depth += 1
        if tag in {"p", "article", "section", "h1", "h2", "h3", "li", "br"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript"} and self._ignored_depth:
            self._ignored_depth -= 1

    def handle_data(self, data: str) -> None:
        if not self._ignored_depth and data.strip():
            self.parts.append(data.strip())

    def text(self) -> str:
        joined = " ".join(self.parts)
        return re.sub(r"\n\s+", "\n", joined).strip()


def validate_public_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("only public http/https URLs are supported")
    lowered = parsed.hostname.lower()
    if lowered in {"localhost", "localhost.localdomain"}:
        raise ValueError("localhost URLs are not allowed")
    try:
        direct_ip = ipaddress.ip_address(lowered)
        if (
            direct_ip.is_private
            or direct_ip.is_loopback
            or direct_ip.is_link_local
            or direct_ip.is_reserved
        ):
            raise ValueError("private or reserved network URLs are not allowed")
    except ValueError as exc:
        if "not allowed" in str(exc):
            raise
    try:
        for info in socket.getaddrinfo(parsed.hostname, parsed.port or 443):
            resolved = ipaddress.ip_address(info[4][0])
            if resolved.is_private or resolved.is_loopback or resolved.is_link_local:
                raise ValueError("URL resolves to a private network address")
    except socket.gaierror as exc:
        raise ValueError(f"cannot resolve URL host: {exc}") from exc


def fetch_public_announcement(
    url: str, *, product: str, item_id: str | None = None, timeout: int = 10
) -> RawItem:
    validate_public_url(url)
    request = Request(
        url,
        headers={"User-Agent": "SignalGuard/0.1 (+public-announcement-monitor)"},
    )
    with urlopen(request, timeout=timeout) as response:
        raw = response.read(2_000_000)
        content_type = response.headers.get_content_charset() or "utf-8"
    html = raw.decode(content_type, errors="replace")
    parser = _TextExtractor()
    parser.feed(html)
    text = parser.text()
    if not text:
        raise ValueError("public page contains no readable text")
    stable_id = item_id or "announcement-" + hashlib.sha1(
        url.encode("utf-8")
    ).hexdigest()[:12]
    return RawItem(
        id=stable_id,
        product=product,
        source=SourceType.ANNOUNCEMENT,
        created_at=datetime.now(timezone.utc),
        version="",
        rating=None,
        text=text,
        url=url,
        is_competitor=True,
    )
