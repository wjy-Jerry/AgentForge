from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict, deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any


class ContextBudgetExceeded(ValueError):
    """Mandatory context cannot fit in the configured budget."""


@dataclass(frozen=True)
class ContextItem:
    key: str
    value: Any
    priority: int = 0
    source: str | dict | None = None
    pinned: bool = False
    trimmable: bool = False
    category: str | None = None


@dataclass(frozen=True)
class PackedContext:
    text: str
    payload: dict
    report: dict


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def token_counter_for_model(model: str | None):
    """Use the model's tokenizer if its optional local package and mapping exist."""
    if not model:
        return None
    try:
        import tiktoken

        return tiktoken.encoding_for_model(model).encode_ordinary
    except (ImportError, KeyError, OSError, RuntimeError):
        return None


def count_tokens(text: str, encoder: Callable | None = None) -> int:
    if encoder is None:
        # Each UTF-8 byte consumes one budget unit. This is intentionally
        # conservative for byte-based tokenizers and portable across models.
        return len(text.encode("utf-8"))
    tokens = encoder(text)
    return tokens if isinstance(tokens, int) else len(tokens)


def _fit_prefix(value: str | list, fits: Callable[[Any], bool]):
    low, high = 1, len(value)
    best = None
    while low <= high:
        size = (low + high) // 2
        candidate = value[:size]
        if fits(candidate):
            best = candidate
            low = size + 1
        else:
            high = size - 1
    return best


def pack_context(
    items: Sequence[ContextItem],
    limit: int,
    *,
    encoder: Callable | None = None,
    balanced: bool = False,
) -> PackedContext:
    """Pack exact serialized user content and retain a metadata-only selection report."""
    if limit <= 0:
        raise ValueError("Context token limit must be positive.")
    if len({item.key for item in items}) != len(items):
        raise ValueError("Context keys must be unique.")
    pinned = [item for item in items if item.pinned]
    payload = {item.key: item.value for item in pinned}

    def estimate(value):
        return count_tokens(_json(value), encoder)

    required = estimate(payload)
    if required > limit:
        raise ContextBudgetExceeded(
            f"Mandatory context requires {required} budget units, exceeds {limit}."
        )

    def entry(item, disposition):
        return {"key": item.key, "source": item.source, "disposition": disposition}

    decisions = [entry(item, "pinned") for item in pinned]
    optional = sorted((item for item in items if not item.pinned), key=lambda item: -item.priority)
    if balanced:
        optional, duplicates = _allocate_order(optional)
        decisions.extend(entry(item, 'duplicate') for item in duplicates)
    for item in optional:
        def fits(value):
            return estimate({**payload, item.key: value}) <= limit

        value = item.value
        disposition = "included"
        if not fits(value):
            value = _fit_prefix(value, fits) if item.trimmable and isinstance(value, (str, list)) else None
            disposition = "truncated" if value is not None else "dropped"
        if disposition != "dropped":
            payload[item.key] = value
        decisions.append(entry(item, disposition))

    text = _json(payload)
    report = {
        "limit": limit,
        "estimated_tokens": count_tokens(text, encoder),
        "method": "model_tokenizer" if encoder is not None else "utf8_bytes_upper_bound",
        "items": decisions,
    }
    if balanced:
        report['allocation'] = 'balanced'
    return PackedContext(text, payload, report)


def _allocate_order(items):
    """Keep controller inputs first and then give each optional category a turn."""
    queues = defaultdict(deque)
    required, duplicates, seen = [], [], set()
    for item in items:
        if item.category is None:
            required.append(item)
            continue
        source = json.dumps(item.source, sort_keys=True, ensure_ascii=False, allow_nan=False)
        identity = item.category, source, _json(item.value)
        if identity in seen:
            duplicates.append(item)
            continue
        seen.add(identity)
        queues[item.category].append(item)
    while queues:
        for category in tuple(queues):
            queue = queues[category]
            required.append(queue.popleft())
            if not queue:
                del queues[category]
    return required, duplicates


def compress_history(
    events: Sequence[Mapping], *, keep_recent: int = 2, max_signatures: int = 8,
) -> dict:
    """Keep exact recent evidence and summarize older diagnostics without model calls."""
    if keep_recent < 0 or max_signatures < 0:
        raise ValueError("History bounds must be non-negative.")
    boundary = max(len(events) - keep_recent, 0)
    older = events[:boundary]
    types = Counter()
    signatures: dict[str, dict] = {}
    omitted = 0
    for event in older:
        kind = str(event.get("kind", "diagnostic"))[:48]
        types[kind] += 1
        external = event.get("external")
        checks = []
        if isinstance(external, list):
            for failure in external[:4]:
                if isinstance(failure, Mapping):
                    check = failure.get("name") or failure.get("case") or failure.get("check")
                    if check:
                        checks.append(str(check)[:72])
        error = str(event.get("patch_error", ""))[:96]
        signature_input = {"kind": kind, "checks": checks, "error": error,
                           "test_summary": str(event.get("test_summary", ""))}
        signature = hashlib.sha256(_json(signature_input).encode("utf-8")).hexdigest()[:16]
        if signature in signatures:
            signatures[signature]["count"] += 1
        elif len(signatures) < max_signatures:
            signatures[signature] = {"digest": signature, "count": 1, "kind": kind,
                                     "checks": checks, "error": error}
        else:
            omitted += 1
    common_types = types.most_common(8)
    return {
        "older_count": len(older),
        "counts": dict(common_types),
        "other_count": len(older) - sum(count for _, count in common_types),
        "signatures": list(signatures.values()),
        "omitted_signature_events": omitted,
        "recent": [dict(event) for event in events[boundary:]],
    }
