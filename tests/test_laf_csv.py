"""Tests for the archived LAF CSV export: uncapped retrieval and CSV building."""

import asyncio
import csv
import re
from io import StringIO
from unittest.mock import AsyncMock, MagicMock, patch

from server.database import laf as laf_module
from server.helpers.laf_csv import (
    LAF_CSV_HEADERS,
    build_laf_csv_filename,
    build_laf_items_csv,
)
from server.routes import laf as laf_routes


class _FakeCursor:
    """Minimal async cursor: ``find().sort().limit()`` chain."""

    def __init__(self, docs: list[dict]) -> None:
        self._docs = docs
        self._limit: int | None = None

    def sort(self, *_args, **_kwargs) -> "_FakeCursor":
        return self

    def limit(self, n: int) -> "_FakeCursor":
        self._limit = n
        return self

    def __aiter__(self) -> "_FakeCursor":
        self._idx = 0
        return self

    async def __anext__(self) -> dict:
        cap = self._limit if self._limit is not None else len(self._docs)
        if self._idx >= min(cap, len(self._docs)):
            raise StopAsyncIteration
        doc = self._docs[self._idx]
        self._idx += 1
        return doc


def _request_with_mongo_collection(collection: MagicMock) -> MagicMock:
    mongo_db = MagicMock()
    mongo_db.get_collection = MagicMock(return_value=collection)
    state = MagicMock()
    state.mongo_database = mongo_db
    app = MagicMock()
    app.state = state
    request = MagicMock()
    request.app = app
    return request


def _laf_query(**overrides: object) -> dict:
    base = {
        "date": None,
        "dateFilter": None,
        "location": None,
        "description": None,
        "type": None,
        "id": None,
    }
    base.update(overrides)
    return base


def _archived_doc(item_id: int, description: str = "Item") -> dict:
    return {
        "_id": item_id,
        "type_id": "type-id",
        "location": "Library",
        "date": "2026-11-01",
        "description": f"{description} {item_id}",
        "found": False,
        "archived": True,
        "name": None,
        "email": None,
        "returned": None,
    }


def _run_retrieve(
    docs: list[dict], query: dict, **kwargs: object
) -> tuple[list, int | None]:
    collection = MagicMock()
    collection.find = MagicMock(return_value=_FakeCursor(docs))
    request = _request_with_mongo_collection(collection)

    async def _run() -> list:
        with patch.object(
            laf_module,
            "get_type_from_id",
            new_callable=AsyncMock,
            return_value={"type": "Other", "letter": "O"},
        ):
            return await laf_module.retrieve_laf_items(request, query, **kwargs)

    results = asyncio.run(_run())
    cursor = collection.find.return_value
    return results, cursor._limit


def test_export_all_returns_every_row_without_db_limit() -> None:
    docs = [_archived_doc(i) for i in range(1, 41)]

    results, limit = _run_retrieve(docs, _laf_query(), archived=True, export_all=True)

    assert len(results) == 40
    assert limit is None


def test_default_retrieve_still_caps_at_30() -> None:
    docs = [_archived_doc(i) for i in range(1, 41)]

    results, limit = _run_retrieve(docs, _laf_query(), archived=True)

    assert len(results) == 30
    assert limit == 30


def test_export_all_keeps_all_description_matches() -> None:
    docs = [_archived_doc(i, "blue umbrella") for i in range(1, 41)]
    query = _laf_query(description="blue umbrella")

    results, _ = _run_retrieve(docs, query, archived=True, export_all=True)
    default_results, _ = _run_retrieve(docs, query, archived=True)

    assert len(results) == 40
    assert len(default_results) == 30


def _csv_item(**overrides: object) -> dict:
    item = {
        "id": 1,
        "type": "Other",
        "display_id": "O1",
        "location": "Library",
        "date": "12/01/2026",
        "description": "Blue umbrella",
        "found": True,
        "name": "Test User",
        "email": "test@example.com",
        "returned": "12/16/2026",
    }
    item.update(overrides)
    return item


def test_build_laf_items_csv_headers_and_values() -> None:
    content = build_laf_items_csv(
        [
            _csv_item(),
            _csv_item(
                id=2,
                display_id="O2",
                found=False,
                name=None,
                email=None,
                returned="",
            ),
        ]
    )

    rows = list(csv.reader(StringIO(content)))

    assert rows[0] == list(LAF_CSV_HEADERS)
    assert rows[1] == [
        "O1",
        "Other",
        "Library",
        "Blue umbrella",
        "12/01/2026",
        "Yes",
        "Test User",
        "test@example.com",
        "12/16/2026",
    ]
    assert rows[2][0] == "O2"
    assert rows[2][5] == "No"
    assert rows[2][6:9] == ["", "", ""]


def test_build_laf_csv_filename_includes_filters() -> None:
    filename = build_laf_csv_filename("Water Bottle", ["Library", "DCC"])

    assert re.match(
        r"archived-laf-items-water-bottle-library-dcc-\d{4}-\d{2}-\d{2}\.csv",
        filename,
    )


def test_build_laf_csv_filename_without_filters() -> None:
    filename = build_laf_csv_filename(None, None)

    assert re.match(r"^archived-laf-items-\d{4}-\d{2}-\d{2}\.csv$", filename)


def test_build_laf_csv_filename_sanitizes_and_skips_empty() -> None:
    filename = build_laf_csv_filename("Health & Safety!", ["", "  "])

    assert "health-safety" in filename
    assert not filename.startswith("archived-laf-items-archived")


def test_build_laf_csv_filename_drops_locations_past_three() -> None:
    filename = build_laf_csv_filename(None, ["A", "B", "C", "D"])

    assert re.match(r"^archived-laf-items-\d{4}-\d{2}-\d{2}\.csv$", filename)


def test_build_laf_csv_filename_drops_locations_over_100_chars() -> None:
    locations = ["a" * 40, "b" * 40, "c" * 40]

    filename = build_laf_csv_filename(None, locations)

    assert re.match(r"^archived-laf-items-\d{4}-\d{2}-\d{2}\.csv$", filename)


def test_build_laf_csv_filename_keeps_three_short_locations() -> None:
    filename = build_laf_csv_filename(None, ["A", "B", "C"])

    assert re.match(r"^archived-laf-items-a-b-c-\d{4}-\d{2}-\d{2}\.csv$", filename)


def test_build_laf_items_csv_quotes_special_characters() -> None:
    description = 'Comma, "quote" and\nnewline'

    content = build_laf_items_csv([_csv_item(description=description)])

    rows = list(csv.reader(StringIO(content)))
    assert rows[1][3] == description
    assert '""quote""' in content
    assert "and\nnewline" in content


def test_get_laf_items_csv_returns_csv_response() -> None:
    items = [
        _csv_item(),
        _csv_item(
            id=2,
            display_id="O2",
            found=False,
            name=None,
            email=None,
            returned="",
        ),
    ]
    request = MagicMock()
    filters = {
        "date": None,
        "dateFilter": None,
        "location": None,
        "description": None,
        "type": None,
        "id": None,
    }

    async def _run() -> tuple[object, AsyncMock]:
        with patch.object(
            laf_routes,
            "retrieve_laf_items",
            new_callable=AsyncMock,
            return_value=items,
        ) as retrieve_mock:
            response = await laf_routes.get_laf_items_csv(
                request,
                date=None,
                dateFilter=None,
                location=None,
                description=None,
                type=None,
                id=None,
                auth={"sub": "admin"},
            )
        return response, retrieve_mock

    response, retrieve_mock = asyncio.run(_run())

    retrieve_mock.assert_called_once_with(
        request, filters, archived=True, export_all=True
    )
    assert response.media_type == "text/csv"
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert re.match(
        r'attachment; filename="archived-laf-items-\d{4}-\d{2}-\d{2}\.csv"',
        response.headers["content-disposition"],
    )
    rows = list(csv.reader(StringIO(response.body.decode())))
    assert rows[0] == list(LAF_CSV_HEADERS)
    assert len(rows) == 3
