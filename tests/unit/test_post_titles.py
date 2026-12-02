"""Shared post titles and per-source tags (owner decision 2026-12-02)."""

from __future__ import annotations

import pytest

from clipforge.infra.db.sources import normalise_post_tags
from clipforge.services.publish import tagged_title


def test_tag_goes_first_once_and_survives_trimming() -> None:
    assert tagged_title("Huge play", "@FoltynFamily") == "@FoltynFamily Huge play"
    assert tagged_title("Huge play @foltynfamily", "@FoltynFamily") == "Huge play @foltynfamily"
    assert tagged_title("Huge play", "") == "Huge play"
    long = tagged_title("x" * 100, "@realfoltyn")
    assert len(long) == 100 and long.startswith("@realfoltyn ")


def test_post_tags_are_normalised_and_checked() -> None:
    assert normalise_post_tags({"youtube": " FoltynFamily ", "instagram": ""}) == {
        "youtube": "@FoltynFamily"
    }
    with pytest.raises(ValueError, match="one @handle"):
        normalise_post_tags({"youtube": "@two words"})
    with pytest.raises(ValueError, match="post tags are for"):
        normalise_post_tags({"kick": "@x"})
