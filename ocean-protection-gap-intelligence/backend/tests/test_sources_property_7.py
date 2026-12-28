"""Property 7: Unusable Manifest gives 503 with a build hint.

**Validates: Requirements 5.3**
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import date
from pathlib import Path

import pytest
from fastapi import HTTPException
from hypothesis import given, settings, strategies as st

from backend.api.routes.sources import get_sources
from backend.services import sources as svc

HINT = "python scripts/build_data.py"
TODAY = date(2025, 1, 1)

def _is_bad(raw: bytes) -> bool:
    try:
        json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return True
    return False


def _non_object_json() -> st.SearchStrategy[bytes]:
    scalars = st.one_of(
        st.none(),
        st.booleans(),
        st.integers(),
        st.floats(allow_nan=False, allow_infinity=False),
        st.text(max_size=40),
    )
    values = st.one_of(scalars, st.lists(scalars, max_size=5))
    return values.map(lambda v: json.dumps(v).encode("utf-8"))


contents = st.one_of(
    st.none(),  # missing file
    st.binary(max_size=200).filter(_is_bad),
    _non_object_json(),
)


# Feature: data-ingestion, Property 7: Unusable Manifest gives 503 with a build hint
@settings(max_examples=150, deadline=None)
@given(raw=contents)
def test_unusable_manifest_gives_503_with_build_hint(raw):
    original = os.getcwd()
    with tempfile.TemporaryDirectory() as tmp:
        try:
            os.chdir(tmp)
            if raw is not None:
                target = Path("data/processed/manifest.json")
                target.parent.mkdir(parents=True)
                target.write_bytes(raw)
            assert svc.MANIFEST_PATH == Path("data/processed/manifest.json")
            with pytest.raises(HTTPException) as exc:
                get_sources(TODAY)
        finally:
            os.chdir(original)
        detail = exc.value.detail
        assert exc.value.status_code == 503
        assert HINT in detail
        lowered = detail.lower().replace("\\", "/")
        assert "manifest.json" not in lowered
        assert "data/processed" not in lowered
        assert tmp.lower().replace("\\", "/") not in lowered
        assert Path(tmp).name.lower() not in lowered
