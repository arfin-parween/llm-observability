"""llmobs: record Claude API calls (tokens, cost, latency, TTFT, errors, content)
and ship them to the LLM Observability collector."""

from typing import Any

from . import config
from .context import current_trace, span, trace
from .exporter import get_exporter
from .instrument import instrument
from .pricing import PRICING, compute_cost, set_price

__all__ = [
    "instrument",
    "trace",
    "span",
    "current_trace",
    "configure",
    "flush",
    "compute_cost",
    "set_price",
    "PRICING",
]


def configure(**settings: Any) -> None:
    """Override settings: endpoint, project, capture_content, max_field_chars, enabled."""
    for key, value in settings.items():
        if not hasattr(config, key):
            raise ValueError(f"unknown llmobs setting: {key}")
        setattr(config, key, value)


def flush() -> None:
    """Send all queued spans now (also runs automatically at exit)."""
    get_exporter().flush()
