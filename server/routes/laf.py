from datetime import datetime
from typing import Optional, Tuple

from fastapi import (
    APIRouter,
    Body,
    Depends,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)
from fastapi.encoders import jsonable_encoder
from pydantic import EmailStr

from server.database.laf import (
    add_laf,
    add_laf_location,
    add_laf_type,
    add_lost_report,
    archive_laf_items,
    delete_laf_location,
    delete_laf_type,
    found_laf_item,
    found_lost_report,
    mark_lost_report_as_viewed,
    retrieve_expired_laf,
    retrieve_laf_items,
    retrieve_laf_locations,
    retrieve_laf_types,
    retrieve_lost_reports,
    retrieve_new_lost_report_count,
    retrieve_new_lost_reports,
    update_laf_item,
    update_lost_report_item,
)
from server.helpers.auth import required_auth, simple_auth_check
from server.helpers.laf_csv import build_laf_items_csv
from server.helpers.sanitize import sanitize_text
from server.models.common import (
    BoolResponse,
    IntResponse,
    NameFilter,
    ObjectId,
    StringListResponse,
)
from server.models.laf import (
    LOCATION_MAX_LEN,
    ArchivedLAFItemsResponse,
    DateFilter,
    DateString,
    DescriptionFilter,
    ExpireLAFItemsResponse,
    LAFArchiveItems,
    LAFFoundItem,
    LAFItemRequest,
    LAFItemResponse,
    LAFItemsResponse,
    LAFLocation,
    LAFType,
    LostReportItemResponse,
    LostReportItemsResponse,
    LostReportRequest,
    TypeFilter,
)

router = APIRouter()


# LAF Type routes


@router.get(
    "/types/",
    response_description="LAF types list retrieved",
    response_model=StringListResponse,
)
async def get_laf_types(request: Request) -> StringListResponse:
    laf_types = await retrieve_laf_types(request)
    return StringListResponse(
        data=laf_types, message="Laf types data retrieved successfully"
    )


@router.post(
    "/type/",
    response_description="Created a new LAF Type",
    response_model=BoolResponse,
)
async def new_laf_type(
    request: Request,
    laf_type: LAFType = Body(...),
    auth: dict = Depends(required_auth),
) -> BoolResponse:
    dict_laf_type = jsonable_encoder(laf_type)
    if await add_laf_type(request, dict_laf_type["type"]):
        return BoolResponse(data=True, message="LAF type added successfully")
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="Failed to add LAF type",
    )


@router.delete(
    "/type/", response_description="Delete a LAF type", response_model=BoolResponse
)
async def delete_laf_type_route(
    request: Request,
    laf_type: LAFType = Body(...),
    auth: dict = Depends(required_auth),
) -> BoolResponse:
    dict_laf_type = jsonable_encoder(laf_type)
    if await delete_laf_type(request, dict_laf_type["type"]):
        return BoolResponse(data=True, message="LAF type deleted successfully")
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="Failed to delete LAF type",
    )


# LAF Location routes


@router.get(
    "/locations/",
    response_description="LAF locations list retrieved",
    response_model=StringListResponse,
)
async def get_laf_locations(request: Request) -> StringListResponse:
    laf_locations = await retrieve_laf_locations(request)
    return StringListResponse(
        data=laf_locations, message="Laf locations data retrieved successfully"
    )


@router.post(
    "/location/",
    response_description="Created a new LAF Location",
    response_model=BoolResponse,
)
async def new_laf_location(
    request: Request,
    laf_location: LAFLocation = Body(...),
    auth: dict = Depends(required_auth),
) -> BoolResponse:
    dict_laf_location = jsonable_encoder(laf_location)
    if await add_laf_location(request, dict_laf_location["location"]):
        return BoolResponse(data=True, message="LAF location added successfully")
    raise HTTPException(status_code=500, detail="Failed to add LAF location")


@router.delete(
    "/location/",
    response_description="Delete a LAF location",
    response_model=BoolResponse,
)
async def delete_laf_location_route(
    request: Request,
    laf_location: LAFLocation = Body(...),
    auth: dict = Depends(required_auth),
) -> BoolResponse:
    dict_laf_location = jsonable_encoder(laf_location)
    if await delete_laf_location(request, dict_laf_location["location"]):
        return BoolResponse(data=True, message="LAF location deleted successfully")
    raise HTTPException(status_code=500, detail="Failed to delete LAF location")


# LAF Item routes


@router.post(
    "/item/",
    response_description="Created a new LAF item",
    response_model=LAFItemResponse,
)
async def new_laf_item(
    request: Request,
    laf_item: LAFItemRequest = Body(...),
    auth: dict = Depends(required_auth),
) -> LAFItemResponse:
    dict_laf = jsonable_encoder(laf_item)
    new_laf_item = await add_laf(request, dict_laf)
    return LAFItemResponse(data=new_laf_item, message="LAF added successfully")


def _build_laf_filters(
    date: Optional[DateString],
    dateFilter: Optional[DateFilter],
    location: Optional[list[str]],
    description: Optional[DescriptionFilter],
    type: Optional[TypeFilter],
    id: Optional[int],
) -> dict:
    sanitized_locations = (
        [sanitize_text(x, max_len=LOCATION_MAX_LEN) for x in location]
        if location is not None
        else None
    )
    return {
        "date": date,
        "dateFilter": dateFilter,
        "location": sanitized_locations,
        "description": description,
        "type": type,
        "id": id,
    }


@router.get(
    "/items/",
    response_description="Filter for LAF items",
    response_model=LAFItemsResponse | ArchivedLAFItemsResponse,
)
async def get_laf_items(
    request: Request,
    date: Optional[DateString] = Query(None, description="Date of the item"),
    dateFilter: Optional[DateFilter] = Query(None, description="Filter for date"),
    location: Optional[list[str]] = Query(
        None, description="List of possible locations"
    ),
    description: Optional[DescriptionFilter] = Query(
        None, description="Description of the item"
    ),
    type: Optional[TypeFilter] = Query(None, description="Type of the item"),
    archived: bool = Query(False, description="Archived items"),
    id: Optional[int] = Query(None, description="ID of the item", ge=1),
    auth: dict = Depends(required_auth),
) -> LAFItemsResponse | ArchivedLAFItemsResponse:
    dict_laf_filters = _build_laf_filters(
        date, dateFilter, location, description, type, id
    )

    laf_items = await retrieve_laf_items(request, dict_laf_filters, archived)
    if archived:
        return ArchivedLAFItemsResponse(
            data=laf_items, message="Retrieved Archived LAF items"
        )
    return LAFItemsResponse(data=laf_items, message="Retrieved LAF items")


@router.get(
    "/items/csv/",
    response_description="Export all matching archived LAF items as CSV",
)
async def get_laf_items_csv(
    request: Request,
    date: Optional[DateString] = Query(None, description="Date of the item"),
    dateFilter: Optional[DateFilter] = Query(None, description="Filter for date"),
    location: Optional[list[str]] = Query(
        None, description="List of possible locations"
    ),
    description: Optional[DescriptionFilter] = Query(
        None, description="Description of the item"
    ),
    type: Optional[TypeFilter] = Query(None, description="Type of the item"),
    id: Optional[int] = Query(None, description="ID of the item", ge=1),
    auth: dict = Depends(required_auth),
) -> Response:
    dict_laf_filters = _build_laf_filters(
        date, dateFilter, location, description, type, id
    )
    laf_items = await retrieve_laf_items(
        request,
        dict_laf_filters,
        archived=True,
        export_all=True,
    )
    csv_content = build_laf_items_csv(laf_items)
    filename = f"archived-laf-items-{datetime.now():%Y-%m-%d}.csv"
    return Response(
        content=csv_content,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get(
    "/items/expired/",
    response_description="Filter for LAF items",
    response_model=ExpireLAFItemsResponse,
)
async def get_laf_items_expired(
    request: Request,
    water_bottle: int = Query(30, description="Water Bottle days to expiration"),
    clothing: int = Query(90, description="Clothing days to expiration"),
    umbrella: int = Query(90, description="Umbrella days to expiration"),
    inexpensive: int = Query(180, description="Inexpensive days to expiration"),
    expensive: int = Query(365, description="Expensive days to expiration"),
    type: TypeFilter = Query("All", description="Type of the item"),
    auth: dict = Depends(required_auth),
) -> ExpireLAFItemsResponse:
    laf_items = await retrieve_expired_laf(
        request,
        water_bottle,
        clothing,
        umbrella,
        inexpensive,
        expensive,
        type,
    )
    return ExpireLAFItemsResponse(
        data=laf_items, message="Retrieved expired LAF items"
    )


@router.put(
    "/item/found/{id}",
    response_description="Found a LAF item",
    response_model=BoolResponse,
)
async def found_laf_item_route(
    request: Request,
    id: int,
    laf_found: LAFFoundItem = Body(...),
    auth: dict = Depends(required_auth),
) -> BoolResponse:
    laf_found_dict = jsonable_encoder(laf_found)
    if await found_laf_item(request, id, laf_found_dict):
        return BoolResponse(data=True, message="LAF item updated successfully")
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="LAF item not found",
    )


@router.put(
    "/item/{id}", response_description="Update a LAF item", response_model=BoolResponse
)
async def update_laf_item_route(
    request: Request,
    id: int,
    laf_item: LAFItemRequest = Body(...),
    auth: dict = Depends(required_auth),
) -> BoolResponse:
    dict_laf = jsonable_encoder(laf_item)
    if await update_laf_item(request, id, dict_laf):
        return BoolResponse(data=True, message="LAF item updated successfully")
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="LAF item not found",
    )


@router.put(
    "/items/archive/",
    response_description="Archive LAF items",
    response_model=BoolResponse,
)
async def archive_laf_items_route(
    request: Request,
    laf_items: LAFArchiveItems = Body(...),
    auth: dict = Depends(required_auth),
) -> BoolResponse:
    dict_laf = jsonable_encoder(laf_items)
    await archive_laf_items(request, dict_laf["ids"])
    return BoolResponse(data=True, message="LAF items archived successfully")


@router.put(
    "/item/archive/{id}",
    response_description="Archive LAF item",
    response_model=BoolResponse,
)
async def archive_single_laf_item(
    request: Request, id: int, auth: dict = Depends(required_auth)
) -> BoolResponse:
    await archive_laf_items(request, [id])
    return BoolResponse(data=True, message="LAF item archived successfully")


# Lost Report Routes


@router.post(
    "/report/",
    response_description="Created a new Lost Report",
    response_model=LostReportItemResponse,
)
async def new_lost_report(
    request: Request,
    lost_report: LostReportRequest = Body(...),
    auth: Tuple[bool, str, dict | None] = Depends(simple_auth_check),
) -> LostReportItemResponse:
    authenticated = auth[0]

    dict_lost_report = jsonable_encoder(lost_report)
    dict_lost_report["location"] = [
        sanitize_text(location, max_len=LOCATION_MAX_LEN)
        for location in dict_lost_report["location"].split(",")
    ]
    new_lost_report = await add_lost_report(request, dict_lost_report, authenticated)
    return LostReportItemResponse(
        data=new_lost_report, message="Lost report added successfully"
    )


@router.get(
    "/reports/",
    response_description="Filter for Lost Reports",
    response_model=LostReportItemsResponse,
)
async def get_lost_reports(
    request: Request,
    date: Optional[DateString] = Query(None, description="Date of the item"),
    dateFilter: Optional[DateFilter] = Query(None, description="Filter for date"),
    location: Optional[list[str]] = Query(
        None, description="List of possible locations"
    ),
    description: Optional[DescriptionFilter] = Query(
        None, description="Description of the item"
    ),
    type: Optional[TypeFilter] = Query(None, description="Type of the item"),
    name: Optional[NameFilter] = Query(None, description="Name of the owner"),
    email: Optional[EmailStr] = Query(None, description="Email of the owner"),
    archived: bool = Query(False, description="Archived items"),
    auth: bool = Depends(required_auth),
) -> LostReportItemsResponse:
    sanitized_locations = (
        [sanitize_text(x, max_len=LOCATION_MAX_LEN) for x in location]
        if location is not None
        else None
    )
    dict_lost_report_filters = {
        "date": date,
        "dateFilter": dateFilter,
        "location": sanitized_locations,
        "description": description,
        "type": type,
        "name": name,
        "email": email,
    }
    lost_reports = await retrieve_lost_reports(
        request, dict_lost_report_filters, archived
    )
    return LostReportItemsResponse(data=lost_reports, message="Retrieved Lost Reports")


@router.put(
    "/report/found/{id}",
    response_description="Found a Lost Report",
    response_model=BoolResponse,
)
async def found_lost_report_route(
    request: Request,
    id: ObjectId,
    auth: dict = Depends(required_auth),
) -> BoolResponse:
    if await found_lost_report(request, str(id)):
        return BoolResponse(data=True, message="Lost Report updated successfully")
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Lost report not found",
    )


@router.put(
    "/report/{id}",
    response_description="Update a Lost Report",
    response_model=BoolResponse,
)
async def update_lost_report_route(
    request: Request,
    id: ObjectId,
    lost_report: LostReportRequest = Body(...),
    auth: dict = Depends(required_auth),
) -> BoolResponse:
    dict_lost_report = jsonable_encoder(lost_report)
    dict_lost_report["location"] = [
        sanitize_text(loc, max_len=LOCATION_MAX_LEN)
        for loc in dict_lost_report["location"].split(",")
    ]
    if await update_lost_report_item(request, str(id), dict_lost_report):
        return BoolResponse(data=True, message="Lost Report updated successfully")
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Lost report not found",
    )


@router.get(
    "/reports/new/count",
    response_description="Get the number of new reports",
    response_model=IntResponse,
)
async def get_new_report_count(
    request: Request, auth: dict = Depends(required_auth)
) -> IntResponse:
    return IntResponse(
        data=await retrieve_new_lost_report_count(request),
        message="Lost Report count retrieved",
    )


@router.get(
    "/reports/new",
    response_description="Get the new reports",
    response_model=LostReportItemsResponse,
)
async def get_new_reports(
    request: Request, auth: dict = Depends(required_auth)
) -> LostReportItemsResponse:
    return LostReportItemsResponse(
        data=await retrieve_new_lost_reports(request),
        message="New Lost Reports retrieved",
    )


@router.put(
    "/reports/new/viewed/{id}",
    response_description="Mark a new lost report as viewed",
    response_model=BoolResponse,
)
async def mark_new_report_as_viewed(
    request: Request, id: ObjectId, auth: dict = Depends(required_auth)
) -> BoolResponse:
    if await mark_lost_report_as_viewed(request, str(id)):
        return BoolResponse(data=True, message="New report marked as viewed")
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Lost report not found",
    )
