import logging
import re
from asyncio import gather
from datetime import datetime
from html import unescape
from typing import Union

from aiocache import cached
from bson import ObjectId
from fastapi import FastAPI, HTTPException, Request, status
from pymongo.errors import DuplicateKeyError

from server.helpers.cache import cache_key_exclude_request
from server.helpers.db import (
    async_dict_itr,
    datetime_time_delta,
    get_next_sequence_value,
)
from server.helpers.description_search import (
    DESCRIPTION_SEARCH_CANDIDATE_LIMIT,
    DESCRIPTION_SEARCH_RESULT_LIMIT,
    build_description_prefilter,
    normalize_search_text,
    rank_by_description_async,
)
from server.helpers.sanitize import is_valid_object_id, reject_mongo_operators
from server.models.laf import ArchivedLAFItem, ExpiredItem, LAFItem, LostReportItem

logger = logging.getLogger(__name__)


async def laf_db_setup(app: FastAPI) -> None:
    database = app.state.mongo_database
    laf_items_collection = database.get_collection("laf_items")
    lost_reports_collection = database.get_collection("lost_reports")
    laf_types_collection = database.get_collection("laf_types")
    laf_locations_collection = database.get_collection("laf_locations")

    # LAF Items indexes
    await laf_items_collection.create_index("date")
    await laf_items_collection.create_index([("description", "text")])
    await laf_items_collection.create_index("type_id")
    await laf_items_collection.create_index("archived")
    await laf_items_collection.create_index([("archived", 1), ("type_id", 1)])
    await laf_items_collection.create_index([("archived", 1), ("date", -1)])
    await laf_items_collection.create_index(
        [("archived", 1), ("type_id", 1), ("date", -1)]
    )

    # Lost Reports indexes
    await lost_reports_collection.create_index("date")
    await lost_reports_collection.create_index([("description", "text")])
    await lost_reports_collection.create_index("type_id")
    await lost_reports_collection.create_index("archived")
    await lost_reports_collection.create_index("viewed")
    await lost_reports_collection.create_index(
        [("viewed", 1), ("archived", 1), ("date", -1)]
    )
    await lost_reports_collection.create_index([("archived", 1), ("date", -1)])
    await lost_reports_collection.create_index(
        [("archived", 1), ("type_id", 1), ("date", -1)]
    )

    # LAF Types indexes - unique constraint for data integrity
    try:
        await laf_types_collection.create_index("type", unique=True)
    except DuplicateKeyError:
        logger.warning(
            "Duplicate LAF types found - skipping unique index creation. "
            "Run migration to remove duplicates."
        )
    await laf_types_collection.create_index("view")

    # LAF Locations indexes - unique constraint for data integrity
    try:
        await laf_locations_collection.create_index("location", unique=True)
    except DuplicateKeyError:
        logger.warning(
            "Duplicate LAF locations found - skipping unique index creation. "
            "Run migration to remove duplicates."
        )


# Cache for 1 hour
@cached(ttl=3600, key_builder=cache_key_exclude_request)
async def get_type_id(request: Request, type_in: str) -> ObjectId:
    laf_types_collection = request.app.state.mongo_database.get_collection("laf_types")
    laf_type = await laf_types_collection.find_one({"type": type_in})
    if laf_type:
        return laf_type["_id"]

    # Backward-compatible fallback for historical data where "&" may have been
    # stored as "&amp;" (or vice versa) due to sanitization.
    normalized_input = unescape(type_in).casefold()
    laf_types = await laf_types_collection.find({}).to_list(length=None)
    for candidate in laf_types:
        candidate_type = candidate.get("type")
        if (
            isinstance(candidate_type, str)
            and unescape(candidate_type).casefold() == normalized_input
        ):
            return candidate["_id"]

    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST, detail="LAF Type not found"
    )


# Cache for 1 day
@cached(ttl=86400, key_builder=cache_key_exclude_request)
async def get_type_from_id(request: Request, id: ObjectId) -> dict:
    laf_types_collection = request.app.state.mongo_database.get_collection("laf_types")
    laf_type = await laf_types_collection.find_one({"_id": id})
    if not laf_type:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="LAF Type not found"
        )
    if isinstance(laf_type.get("type"), str):
        laf_type["type"] = unescape(laf_type["type"])
    return laf_type


# Helper functions to convert MongoDB documents to Python dictionaries
async def laf_helper(request: Request, laf: dict) -> LAFItem:
    date = laf["date"]
    laf_type = await get_type_from_id(request, laf["type_id"])

    return {
        "id": laf["_id"],
        "type": laf_type["type"],
        "display_id": f"{laf_type['letter']}{laf['_id']}",
        "location": laf["location"],
        "date": f"{date[5:7]}/{date[8:]}/{date[:4]}",
        "description": laf["description"],
    }


def _format_date(value: datetime | str | None) -> str:
    if not value:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%m/%d/%Y")
    return f"{value[5:7]}/{value[8:]}/{value[:4]}"


async def laf_archived_helper(request: Request, laf: dict) -> ArchivedLAFItem:
    returned_date = laf.get("returned")
    date = laf["date"]
    laf_type = await get_type_from_id(request, laf["type_id"])

    return {
        "id": laf["_id"],
        "type": laf_type["type"],
        "display_id": f"{laf_type['letter']}{laf['_id']}",
        "location": laf["location"],
        "date": f"{date[5:7]}/{date[8:]}/{date[:4]}",
        "description": laf["description"],
        "found": laf["found"],
        "archived": laf["archived"],
        "name": laf.get("name") or None,
        "email": laf.get("email") or None,
        "returned": _format_date(returned_date),
    }


async def lost_report_helper(request: Request, lost_report: dict) -> LostReportItem:
    date = lost_report["date"]
    laf_type = await get_type_from_id(request, lost_report["type_id"])

    return {
        "id": str(lost_report["_id"]),
        "name": lost_report["name"],
        "email": lost_report["email"],
        "type": laf_type["type"],
        "location": [location.strip() for location in lost_report["location"]],
        "date": f"{date[5:7]}/{date[8:]}/{date[:4]}",
        "description": lost_report["description"],
        "found": lost_report["found"],
        "archived": lost_report["archived"],
    }


# LAF Queries


# Add a new laf item into to the database
async def add_laf(request: Request, laf_data: dict) -> LAFItem:
    reject_mongo_operators(laf_data)
    database = request.app.state.mongo_database
    sequence_id_collection = database.get_collection("sequence_id")
    laf_items_collection = database.get_collection("laf_items")

    type_id = await get_type_id(request, laf_data["type"])
    del laf_data["type"]

    now = datetime.now()

    laf_data["_id"] = await get_next_sequence_value(
        "laf_id",
        sequence_id_collection,
        laf_items_collection,
    )
    laf_data["description"] = laf_data["description"].strip()
    laf_data["found"] = False
    laf_data["archived"] = False
    laf_data["created"] = now
    laf_data["updated"] = now
    laf_data["name"] = None
    laf_data["email"] = None
    laf_data["returned"] = None
    laf_data["type_id"] = type_id

    laf_item = await laf_items_collection.insert_one(laf_data)
    new_laf_item = await laf_items_collection.find_one({"_id": laf_item.inserted_id})
    if new_laf_item:
        return await laf_helper(request, new_laf_item)
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="Failed to create LAF item",
    )


async def update_laf(
    request: Request, laf_id: int, laf_data: dict, now: datetime
) -> bool:
    reject_mongo_operators(laf_data)
    laf_items_collection = request.app.state.mongo_database.get_collection("laf_items")

    laf_item = await laf_items_collection.find_one({"_id": laf_id})
    if laf_item is None:
        return False

    laf_data["updated"] = now
    if laf_data.get("type", False):
        type_id = await get_type_id(request, laf_data["type"])
        del laf_data["type"]
        laf_data["type_id"] = type_id
    updated_laf_item = await laf_items_collection.update_one(
        {"_id": laf_id}, {"$set": laf_data}
    )
    if updated_laf_item.modified_count == 1:
        return True

    return False


async def found_laf_item(request: Request, laf_id: int, laf_found: dict) -> bool:
    now = datetime.now()

    laf_found["found"] = True
    laf_found["archived"] = True
    laf_found["returned"] = now

    return await update_laf(request, laf_id, laf_found, now)


async def update_laf_item(request: Request, laf_id: int, laf_data: dict) -> bool:
    now = datetime.now()

    return await update_laf(request, laf_id, laf_data, now)


async def archive_laf_items(request: Request, ids: list[int]) -> None:
    now = datetime.now()
    laf_items_collection = request.app.state.mongo_database.get_collection("laf_items")
    await laf_items_collection.update_many(
        {"_id": {"$in": ids}},
        {"$set": {"archived": True, "updated": now}},
    )


laf_item_query_mapping = {
    "dateFilter": lambda v, laf_query_data: (
        {"date": {"$lte": laf_query_data["date"]}}
        if v == "Before"
        else {"date": {"$gte": laf_query_data["date"]}}
    ),
    "location": lambda v, _: {"location": {"$in": v}},
}


# Retrieve all relevant laf items from the database
async def retrieve_laf_items(
    request: Request,
    laf_query_data: dict,
    archived: bool = False,
    export_all: bool = False,
) -> list:
    laf_items_collection = request.app.state.mongo_database.get_collection("laf_items")
    query: dict[str, Union[bool, dict, ObjectId, str, int]] = {"archived": archived}
    description_query = normalize_search_text(laf_query_data.get("description") or "")
    if laf_query_data["id"]:
        query["_id"] = int(laf_query_data["id"])
    else:
        async for k, v in async_dict_itr(laf_query_data):
            if k == "description":
                continue
            if v is not None and k in laf_item_query_mapping:
                query.update(laf_item_query_mapping[k](v, laf_query_data))
            elif k == "type" and v:
                query["type_id"] = await get_type_id(request, v)

    if description_query and not laf_query_data["id"]:
        description_prefilter = build_description_prefilter(description_query)
        if description_prefilter:
            query.update(description_prefilter)

    db_limit = (
        None
        if export_all
        else (
            DESCRIPTION_SEARCH_CANDIDATE_LIMIT
            if description_query and not laf_query_data["id"]
            else DESCRIPTION_SEARCH_RESULT_LIMIT
        )
    )

    laf_item_docs = []
    cursor = laf_items_collection.find(query).sort("date", -1)
    if db_limit is not None:
        cursor = cursor.limit(db_limit)
    async for laf_item in cursor:
        laf_item_docs.append(laf_item)

    if description_query and not laf_query_data["id"]:
        laf_item_docs = await rank_by_description_async(
            laf_item_docs,
            description_query,
            limit=None if export_all else DESCRIPTION_SEARCH_RESULT_LIMIT,
        )

    laf_items = []
    for laf_item in laf_item_docs:
        if archived:
            laf_items.append(await laf_archived_helper(request, laf_item))
        else:
            laf_items.append(await laf_helper(request, laf_item))
    return laf_items


@cached(ttl=86400, key_builder=cache_key_exclude_request)
async def water_bottle_expiration_query(
    request: Request, wb: int, c: int, u: int, now: datetime
) -> dict:
    cutoff_date = await datetime_time_delta(now, wb)
    type_id = await get_type_id(request, "Water Bottle")
    return {
        "type_id": type_id,
        "date": {"$lte": cutoff_date},
    }


@cached(ttl=86400, key_builder=cache_key_exclude_request)
async def attire_expiration_query(
    request: Request, wb: int, c: int, u: int, now: datetime
) -> dict:
    cutoff_date = await datetime_time_delta(now, c)
    type_id = await get_type_id(request, "Attire")

    return {
        "type_id": type_id,
        "date": {"$lte": cutoff_date},
    }


@cached(ttl=86400, key_builder=cache_key_exclude_request)
async def umbrella_expiration_query(
    request: Request, wb: int, c: int, u: int, now: datetime
) -> dict:
    cutoff_date = await datetime_time_delta(now, u)
    type_id = await get_type_id(request, "Umbrellas")

    return {
        "type_id": type_id,
        "date": {"$lte": cutoff_date},
    }


type_expiration_mapping = {
    "Water Bottle": water_bottle_expiration_query,
    "Attire": attire_expiration_query,
    "Umbrellas": umbrella_expiration_query,
}


async def fetch_expired_laf_items(
    request: Request, expired_query: dict
) -> list[LAFItem]:
    laf_items_collection = request.app.state.mongo_database.get_collection("laf_items")
    expired_laf_items = []
    async for laf_item in (
        laf_items_collection.find(expired_query).sort("date", -1).limit(30)
    ):
        expired_laf_items.append(await laf_helper(request, laf_item))

    return expired_laf_items


async def fetch_potentially_expired_laf_items(
    request: Request, potentially_expired_query: dict
) -> list[LAFItem]:
    laf_items_collection = request.app.state.mongo_database.get_collection("laf_items")
    potentially_expired_laf_items = []
    async for laf_item in (
        laf_items_collection.find(potentially_expired_query).sort("date", -1).limit(30)
    ):
        potentially_expired_laf_items.append(await laf_helper(request, laf_item))

    return potentially_expired_laf_items


async def retrieve_expired_laf(
    request: Request,
    water_bottle_expiration: int,
    attire_expiration: int,
    umbrella_expiration: int,
    inexpensive_expiration: int,
    expensive_expiration: int,
    type: str,
) -> ExpiredItem:
    now = datetime.now()

    if type == "All":
        wb, a, u, expensive_cutoff_date, inexpensive_cutoff_date = await gather(
            water_bottle_expiration_query(
                request,
                water_bottle_expiration,
                attire_expiration,
                umbrella_expiration,
                now,
            ),
            attire_expiration_query(
                request,
                water_bottle_expiration,
                attire_expiration,
                umbrella_expiration,
                now,
            ),
            umbrella_expiration_query(
                request,
                water_bottle_expiration,
                attire_expiration,
                umbrella_expiration,
                now,
            ),
            datetime_time_delta(now, expensive_expiration),
            datetime_time_delta(now, inexpensive_expiration),
        )

        type_ids = []
        for type_name in type_expiration_mapping.keys():
            type_id = await get_type_id(request, type_name)
            type_ids.append(type_id)

        expired_query = {
            "archived": False,
            "$or": [
                wb,
                a,
                u,
                {
                    "type_id": {"$nin": type_ids},
                    "date": {"$lte": expensive_cutoff_date},
                },
            ],
        }

        potentially_expired_query = {
            "archived": False,
            "date": {"$lte": inexpensive_cutoff_date, "$gt": expensive_cutoff_date},
        }

        expired_laf_items, potentially_expired_laf_items = await gather(
            fetch_expired_laf_items(request, expired_query),
            fetch_potentially_expired_laf_items(request, potentially_expired_query),
        )

        return {
            "expired": expired_laf_items,
            "potential": potentially_expired_laf_items,
        }

    if type in type_expiration_mapping:
        laf_items_collection = request.app.state.mongo_database.get_collection(
            "laf_items"
        )
        query = {"archived": False}
        query.update(
            await type_expiration_mapping[type](
                request,
                water_bottle_expiration,
                attire_expiration,
                umbrella_expiration,
                now,
            )
        )

        laf_items = []
        async for laf_item in (
            laf_items_collection.find(query).sort("date", -1).limit(30)
        ):
            laf_items.append(await laf_helper(request, laf_item))

        return {
            "expired": laf_items,
            "potential": [],
        }

    expensive_cutoff_date, inexpensive_cutoff_date = await gather(
        datetime_time_delta(now, expensive_expiration),
        datetime_time_delta(now, inexpensive_expiration),
    )

    type_id = await get_type_id(request, type)
    expired_query = {
        "archived": False,
        "date": {"$lte": expensive_cutoff_date},
        "type_id": type_id,
    }
    potentially_expired_query = {
        "archived": False,
        "date": {"$lte": inexpensive_cutoff_date, "$gt": expensive_cutoff_date},
        "type_id": type_id,
    }

    expired_laf_items, potentially_expired_laf_items = await gather(
        fetch_expired_laf_items(request, expired_query),
        fetch_potentially_expired_laf_items(request, potentially_expired_query),
    )

    return {
        "expired": expired_laf_items,
        "potential": potentially_expired_laf_items,
    }


# Lost Report Queries


# Add a new lost report into to the database
async def add_lost_report(
    request: Request, lost_report_data: dict, auth: bool
) -> LostReportItem:
    reject_mongo_operators(lost_report_data)
    lost_reports_collection = request.app.state.mongo_database.get_collection(
        "lost_reports"
    )

    type_id = await get_type_id(request, lost_report_data["type"])
    del lost_report_data["type"]
    now = datetime.now()
    lost_report_data["description"] = lost_report_data["description"].strip()
    lost_report_data["name"] = lost_report_data["name"].strip()
    lost_report_data["email"] = lost_report_data["email"].strip()
    lost_report_data["found"] = False
    lost_report_data["archived"] = False
    lost_report_data["created"] = now
    lost_report_data["updated"] = now
    lost_report_data["viewed"] = auth
    lost_report_data["type_id"] = type_id

    lost_report = await lost_reports_collection.insert_one(lost_report_data)
    new_lost_report = await lost_reports_collection.find_one(
        {"_id": lost_report.inserted_id}
    )
    if new_lost_report:
        return await lost_report_helper(request, new_lost_report)
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="Failed to create Lost Report",
    )


async def update_lost_report(
    request: Request,
    lost_report_id: str,
    lost_report_data: dict,
    now: datetime,
) -> bool:
    if not is_valid_object_id(lost_report_id):
        return False

    reject_mongo_operators(lost_report_data)
    lost_reports_collection = request.app.state.mongo_database.get_collection(
        "lost_reports"
    )

    lost_report_id_bson = ObjectId(lost_report_id)
    lost_report = await lost_reports_collection.find_one({"_id": lost_report_id_bson})
    if lost_report is None:
        return False

    lost_report_data["updated"] = now
    lost_report_data["viewed"] = True
    if lost_report_data.get("type", False):
        type_id = await get_type_id(request, lost_report_data["type"])
        del lost_report_data["type"]
        lost_report_data["type_id"] = type_id
    updated_lost_report = await lost_reports_collection.update_one(
        {"_id": lost_report_id_bson}, {"$set": lost_report_data}
    )
    if updated_lost_report.modified_count == 1:
        return True

    return False


async def found_lost_report(request: Request, lost_report_id: str) -> bool:
    now = datetime.now()

    lost_report_found = {
        "found": True,
        "archived": True,
        "returned": now,
    }

    return await update_lost_report(request, lost_report_id, lost_report_found, now)


async def update_lost_report_item(
    request: Request, lost_report_id: str, lost_report_data: dict
) -> bool:
    now = datetime.now()

    return await update_lost_report(request, lost_report_id, lost_report_data, now)


async def retrieve_new_lost_report_count(request: Request) -> int:
    lost_reports_collection = request.app.state.mongo_database.get_collection(
        "lost_reports"
    )
    return await lost_reports_collection.count_documents(
        {"viewed": False, "archived": False}
    )


async def retrieve_new_lost_reports(request: Request, limit: int = 30) -> list:
    lost_reports_collection = request.app.state.mongo_database.get_collection(
        "lost_reports"
    )
    lost_reports = []
    async for laf_item in (
        lost_reports_collection.find({"viewed": False, "archived": False})
        .sort("date", -1)
        .limit(limit)
    ):
        lost_reports.append(await lost_report_helper(request, laf_item))
    return lost_reports


async def mark_lost_report_as_viewed(request: Request, lost_report_id: str) -> bool:
    now = datetime.now()
    return await update_lost_report(request, lost_report_id, {"viewed": True}, now)


lost_report_query_mapping = {
    "dateFilter": lambda v, lost_report_query_data: (
        {"date": {"$lte": lost_report_query_data["date"]}}
        if v == "Before"
        else {"date": {"$gte": lost_report_query_data["date"]}}
    ),
    "location": lambda v, _: {"location": {"$in": v}},
    "name": lambda v, _: {"name": {"$regex": re.escape(v.strip()), "$options": "i"}},
    "email": lambda v, _: {"email": {"$regex": re.escape(v.strip()), "$options": "i"}},
}


# Retrieve all relevant lost reports from the database
async def retrieve_lost_reports(
    request: Request, lost_report_query_data: dict, archived: bool = False
) -> list:
    lost_reports_collection = request.app.state.mongo_database.get_collection(
        "lost_reports"
    )
    query: dict[str, Union[bool, dict, ObjectId, str]] = {"archived": archived}
    description_query = normalize_search_text(
        lost_report_query_data.get("description") or ""
    )
    async for k, v in async_dict_itr(lost_report_query_data):
        if k == "description":
            continue
        if v is not None and k in lost_report_query_mapping:
            query.update(lost_report_query_mapping[k](v, lost_report_query_data))
        elif k == "type" and v:
            query["type_id"] = await get_type_id(request, v)

    if description_query:
        description_prefilter = build_description_prefilter(description_query)
        if description_prefilter:
            query.update(description_prefilter)

    db_limit = (
        DESCRIPTION_SEARCH_CANDIDATE_LIMIT
        if description_query
        else DESCRIPTION_SEARCH_RESULT_LIMIT
    )

    lost_report_docs = []
    async for lost_report in (
        lost_reports_collection.find(query).sort("date", -1).limit(db_limit)
    ):
        lost_report_docs.append(lost_report)

    if description_query:
        lost_report_docs = await rank_by_description_async(
            lost_report_docs, description_query
        )

    lost_reports = []
    for lost_report in lost_report_docs:
        lost_reports.append(await lost_report_helper(request, lost_report))
    return lost_reports


@cached(ttl=86400, key_builder=cache_key_exclude_request)
async def retrieve_laf_types(request: Request) -> list[str]:
    laf_types_collection = request.app.state.mongo_database.get_collection("laf_types")
    laf_types = await laf_types_collection.find({"view": True}).to_list(length=None)
    return [
        unescape(laf_type["type"])
        if isinstance(laf_type.get("type"), str)
        else laf_type["type"]
        for laf_type in laf_types
    ]


async def add_laf_type(request: Request, laf_type: str) -> bool:
    database = request.app.state.mongo_database
    laf_types_collection = database.get_collection("laf_types")
    laf_type_added = await laf_types_collection.insert_one({"type": laf_type})
    new_laf_type = await laf_types_collection.find_one(
        {"_id": laf_type_added.inserted_id}
    )
    return new_laf_type is not None


async def delete_laf_type(request: Request, laf_type: str) -> bool:
    laf_types_collection = request.app.state.mongo_database.get_collection("laf_types")
    laf_type_deleted = await laf_types_collection.delete_one({"type": laf_type})
    return laf_type_deleted.deleted_count > 0


@cached(ttl=86400, key_builder=cache_key_exclude_request)
async def retrieve_laf_locations(request: Request) -> list[str]:
    laf_locations_collection = request.app.state.mongo_database.get_collection(
        "laf_locations"
    )
    laf_locations = await laf_locations_collection.distinct("location")
    return laf_locations


async def add_laf_location(request: Request, laf_location: str) -> bool:
    database = request.app.state.mongo_database
    laf_locations_collection = database.get_collection("laf_locations")
    laf_location_added = await laf_locations_collection.insert_one(
        {"location": laf_location}
    )
    new_laf_location = await laf_locations_collection.find_one(
        {"_id": laf_location_added.inserted_id}
    )
    return new_laf_location is not None


async def delete_laf_location(request: Request, laf_location: str) -> bool:
    laf_locations_collection = request.app.state.mongo_database.get_collection(
        "laf_locations"
    )
    laf_location_deleted = await laf_locations_collection.delete_one(
        {"location": laf_location}
    )
    return laf_location_deleted.deleted_count > 0
