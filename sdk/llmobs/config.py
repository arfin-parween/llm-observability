"""Module-level settings, overridable with environment variables or llmobs.configure()."""

import os

endpoint: str = os.environ.get("LLMOBS_ENDPOINT", "http://localhost:8000")
project: str = os.environ.get("LLMOBS_PROJECT", "default")
# Store prompts and completions. Turn off for sensitive data: only metrics are kept.
capture_content: bool = os.environ.get("LLMOBS_CAPTURE_CONTENT", "true").lower() != "false"
# Longest string kept per field before truncation.
max_field_chars: int = int(os.environ.get("LLMOBS_MAX_FIELD_CHARS", "20000"))
enabled: bool = os.environ.get("LLMOBS_ENABLED", "true").lower() != "false"
