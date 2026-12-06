# -*- coding: utf-8 -*-
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from swe.observability.query import _authorized_sources


def test_admin_source_filter_is_limited_to_the_current_source():
    admin = SimpleNamespace(
        headers={"X-User-Role": "admin"},
        state=SimpleNamespace(source_id="source-current"),
    )
    assert _authorized_sources(admin, ["source-current"]) == ["source-current"]

    with pytest.raises(HTTPException) as error:
        _authorized_sources(admin, ["source-other"])

    assert error.value.status_code == 403
    assert error.value.detail == "Source scope denied"
