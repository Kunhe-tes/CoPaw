# -*- coding: utf-8 -*-
"""Tests for tenant source listing in user-info router."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import Request

from swe.app.routers import user_info
from swe.app.routers.user_info import list_tenants_by_source


@pytest.mark.asyncio
async def test_batch_update_passes_completed_lookup_to_store(
    monkeypatch,
):
    """Avoid a second unauthenticated lookup when only the name changed."""
    auth = "Bearer user-token"
    store = SimpleNamespace(
        get_by_tenant_prefix=AsyncMock(
            return_value=[
                {
                    "tenant_id": "80-user",
                    "source_id": "ruice",
                    "tenant_name": "旧名",
                    "bbk_id": "V00",
                },
            ],
        ),
        update_tenant_info=AsyncMock(return_value=True),
    )
    monkeypatch.setattr(
        "swe.app.workspace.tenant_init_source_store.get_tenant_init_source_store",
        lambda: store,
    )
    fetch_mock = AsyncMock(return_value=("新名", None))
    monkeypatch.setattr(user_info, "_fetch_user_info_for_tenant", fetch_mock)
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/user-info/tenants/batch-update-info",
            "headers": [(b"authorization", auth.encode())],
        },
    )

    response = await user_info.batch_update_tenant_info(request)

    assert response.updated == 1
    fetch_mock.assert_awaited_once_with(
        "80-user",
        {"Content-Type": "application/json", "Authorization": auth},
    )
    store.update_tenant_info.assert_awaited_once_with(
        tenant_id="80-user",
        source_id="ruice",
        tenant_name="新名",
        bbk_id="V00",
        bbk_id_lookup_attempted=True,
    )


@pytest.mark.asyncio
async def test_batch_update_applies_optional_filters(monkeypatch):
    store = SimpleNamespace(
        get_by_tenant_prefix=AsyncMock(return_value=[]),
        update_tenant_info=AsyncMock(),
    )
    monkeypatch.setattr(
        "swe.app.workspace.tenant_init_source_store.get_tenant_init_source_store",
        lambda: store,
    )
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/user-info/tenants/batch-update-info",
            "headers": [],
        },
    )

    await user_info.batch_update_tenant_info(
        request,
        user_info.BatchUpdateTenantInfoRequest(
            bbk_id=["110", "120"],
            tenant_id=["80-user"],
            source_id="ruice",
        ),
    )

    store.get_by_tenant_prefix.assert_awaited_once_with(
        ["80", "0", "IT"],
        bbk_ids=["110", "120"],
        tenant_ids=["80-user"],
        source_id="ruice",
    )


@pytest.mark.asyncio
async def test_list_tenants_by_source_includes_templates(monkeypatch):
    """运维租户来源列表应包含 template 条目。"""
    store = SimpleNamespace(
        get_by_source=AsyncMock(
            return_value=[
                {
                    "tenant_id": "default_ruice",
                    "tenant_name": "模板",
                    "bbk_id": None,
                    "init_source": "default",
                    "tenant_type": "template",
                },
                {
                    "tenant_id": "tenant-a",
                    "tenant_name": "用户A",
                    "bbk_id": "bbk-a",
                    "init_source": "default_ruice",
                    "tenant_type": "tenant",
                },
            ],
        ),
    )
    monkeypatch.setattr(
        "swe.app.workspace.tenant_init_source_store.get_tenant_init_source_store",
        lambda: store,
    )

    request = SimpleNamespace(state=SimpleNamespace(source_id="ruice"))
    response = await list_tenants_by_source(request, source_id=None)

    store.get_by_source.assert_awaited_once_with(
        "ruice",
        include_templates=True,
        bbk_id=None,
    )
    assert [item.tenant_id for item in response.items] == [
        "default_ruice",
        "tenant-a",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("bbk_id", "expected_ids"),
    [
        (None, ["template", "tenant-a", "tenant-b"]),
        ("bbk-a", ["tenant-a"]),
        ("missing", []),
        ("", []),
    ],
)
async def test_list_tenants_by_source_filters_bbk_id(
    monkeypatch,
    bbk_id,
    expected_ids,
):
    store = SimpleNamespace(
        get_by_source=AsyncMock(
            return_value=[
                {"tenant_id": tenant_id, "bbk_id": bbk_id}
                for tenant_id in expected_ids
            ],
        ),
    )
    monkeypatch.setattr(
        "swe.app.workspace.tenant_init_source_store.get_tenant_init_source_store",
        lambda: store,
    )
    request = SimpleNamespace(state=SimpleNamespace(source_id="header-source"))

    response = await list_tenants_by_source(
        request,
        source_id="ruice",
        bbk_id=bbk_id,
    )

    store.get_by_source.assert_awaited_once_with(
        "ruice",
        include_templates=True,
        bbk_id=bbk_id,
    )
    assert [item.tenant_id for item in response.items] == expected_ids
