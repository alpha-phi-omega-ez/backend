import asyncio
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from server.database import laf as laf_module
from server.models.laf import ArchivedLAFItem, ArchivedLAFItemsResponse


def _laf_doc(**overrides: object) -> dict:
    doc = {
        "_id": 1,
        "type_id": "type-id",
        "location": "Library",
        "date": "2026-12-01",
        "description": "Blue umbrella",
        "found": True,
        "archived": True,
        "name": "Test User",
        "email": "test@example.com",
        "returned": None,
    }
    doc.update(overrides)
    return doc


def _run_archived_helper(laf: dict) -> dict:
    async def _run() -> dict:
        with patch.object(
            laf_module,
            "get_type_from_id",
            new_callable=AsyncMock,
            return_value={"type": "Other", "letter": "O"},
        ):
            return await laf_module.laf_archived_helper(MagicMock(), laf)

    return asyncio.run(_run())


@pytest.mark.parametrize(
    ("returned", "expected"),
    [
        (datetime(2026, 12, 16, 14, 30), "12/16/2026"),
        ("2026-12-16", "12/16/2026"),
        (None, ""),
        ("", ""),
    ],
    ids=["datetime", "legacy_string", "none", "empty_string"],
)
def test_laf_archived_helper_formats_returned(
    returned: datetime | str | None, expected: str
) -> None:
    result = _run_archived_helper(_laf_doc(returned=returned))

    assert result["returned"] == expected


@pytest.mark.parametrize(
    ("overrides", "expected_name", "expected_email", "expected_returned"),
    [
        (
            {
                "found": True,
                "name": "Test User",
                "email": "test@example.com",
                "returned": datetime(2026, 12, 16, 14, 30),
            },
            "Test User",
            "test@example.com",
            "12/16/2026",
        ),
        (
            {"found": False, "name": None, "email": None, "returned": None},
            None,
            None,
            "",
        ),
        (
            {"found": False, "name": "", "email": "", "returned": ""},
            None,
            None,
            "",
        ),
    ],
    ids=["found", "manual_archive", "legacy_empty_contact"],
)
def test_archived_laf_response_accepts_archived_records(
    overrides: dict,
    expected_name: str | None,
    expected_email: str | None,
    expected_returned: str,
) -> None:
    result = _run_archived_helper(_laf_doc(**overrides))

    response = ArchivedLAFItemsResponse(
        data=[result], message="Retrieved Archived LAF items"
    )
    item = response.data[0]

    assert item["archived"] is True
    assert item["name"] == expected_name
    assert item["email"] == expected_email
    assert item["returned"] == expected_returned


def test_archived_helper_emits_all_model_fields() -> None:
    result = _run_archived_helper(_laf_doc())

    assert set(result) == set(ArchivedLAFItem.__annotations__)
