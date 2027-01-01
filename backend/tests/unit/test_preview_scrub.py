"""Secret scrubbing in connector previews (review finding, v0.7.0).

``preview`` used to truncate before scrubbing, so a secret straddling
the 512-char boundary left a fragment in stored error previews.
``mapped`` stored previews with no scrubbing at all. Both fixed here.
"""

from __future__ import annotations

import pytest

from tracelab_server.connectors.base import PREVIEW_CHARS, ConnectorError, mapped, preview

SECRET = "sk-live-SECRETKEY-0123456789abcdef"


def test_preview_scrubs_the_secret() -> None:
    out = preview(f"bad token {SECRET} end", SECRET)
    assert SECRET not in out
    assert "[REDACTED]" in out


def test_preview_truncates_to_the_char_budget() -> None:
    assert len(preview("x" * 5000, None)) == PREVIEW_CHARS


def test_secret_straddling_the_boundary_leaks_no_fragment() -> None:
    # The secret starts 7 chars before the truncation point: truncate-
    # then-scrub used to keep "sk-live" of it in the stored preview.
    text = "A" * (PREVIEW_CHARS - 7) + SECRET + " tail"
    out = preview(text, SECRET)
    assert SECRET not in out
    assert SECRET[:8] not in out
    # The full "[REDACTED]" marker itself may be cut by the preview
    # budget; what must never survive is any of the secret.
    assert len(out) <= PREVIEW_CHARS


def test_mapped_failure_preview_is_scrubbed() -> None:
    document = {"echo": f"your key is {SECRET}", "output": None}
    with pytest.raises(ConnectorError) as caught:
        mapped(document, "$.missing", field_name="output", secret=SECRET)
    preview_text = caught.value.body_preview or ""
    assert SECRET not in preview_text
    assert "[REDACTED]" in preview_text


def test_mapped_without_secret_still_previews() -> None:
    # Backwards-compatible default: callers that cannot name a secret
    # still get a preview, just an unscrubbed one.
    with pytest.raises(ConnectorError) as caught:
        mapped({"a": 1}, "$.missing", field_name="output")
    assert "a" in (caught.value.body_preview or "")
