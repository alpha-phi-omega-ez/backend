from datetime import datetime
from enum import Enum
from html import unescape
from typing import Annotated, TypedDict

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    EmailStr,
    Field,
    PlainSerializer,
)

from server.helpers.sanitize import sanitize_text
from server.models.common import Name, ResponseModel

# Constants for field length limits
LOCATION_MAX_LEN = 60
DESCRIPTION_MAX_LEN = 2000
TYPE_MAX_LEN = 40


def parse_date_flexible(date_str: str) -> str:
    # Parse date string in either MM/DD/YYYY or YYYY-MM-DD format and return YYYY-MM-DD
    if not date_str:
        return date_str

    # Try MM/DD/YYYY format first
    try:
        return datetime.strptime(date_str, "%m/%d/%Y").strftime("%Y-%m-%d")
    except ValueError:
        pass

    # Try YYYY-MM-DD format
    try:
        return datetime.strptime(date_str, "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        pass

    # If neither works, raise an error
    raise ValueError(f"Date '{date_str}' must be in MM/DD/YYYY or YYYY-MM-DD format")


# TODO: limit on frontend
def validate_description(v: str) -> str:
    """Validate and sanitize description."""
    return sanitize_text(v, max_len=DESCRIPTION_MAX_LEN)


def validate_type(v: str) -> str:
    """Validate and sanitize type."""
    # bleach escapes entities (e.g. "&" -> "&amp;"), but type matching in the
    # database is exact. Unescape after sanitization so incoming filters and
    # writes use the same canonical text representation.
    return unescape(sanitize_text(v, max_len=TYPE_MAX_LEN))


def validate_location_single(v: str) -> str:
    """Validate and sanitize a single location string."""
    return sanitize_text(v, max_len=LOCATION_MAX_LEN)


# TODO: will convert to list[str] later
def validate_location(v: str) -> str:
    """Validate and sanitize location."""
    # Split by comma, sanitize each item individually, then join back
    if not v:
        return v
    location_items = [validate_location_single(location) for location in v.split(",")]
    return ",".join(location_items)


def validate_description_filter(v: str | None) -> str | None:
    """Validate and sanitize description filter."""
    if v is None:
        return None
    return validate_description(v)


def validate_type_filter(v: str | None) -> str | None:
    """Validate and sanitize type filter."""
    if v is None:
        return None
    return validate_type(v)


# Optional versions for query parameters
DescriptionFilter = Annotated[str, BeforeValidator(validate_description_filter)]
TypeFilter = Annotated[str, BeforeValidator(validate_type_filter)]

# Non-optional versions for required model fields
Description = Annotated[str, BeforeValidator(validate_description)]
TypeString = Annotated[str, BeforeValidator(validate_type)]
Location = Annotated[str, BeforeValidator(validate_location)]
LocationSingle = Annotated[str, BeforeValidator(validate_location_single)]


class LAFItemRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "type": "Apparel",
                "location": "Union",
                "description": "Red sweater",
                "date": "2024-09-01",
            }
        }
    )

    type: TypeString = Field(...)
    location: Location = Field(...)
    description: Description = Field(...)
    date: Annotated[
        str,
        Field(...),
        BeforeValidator(parse_date_flexible),
    ]


class LAFFoundItem(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {"name": "Alfred Glump", "email": "glump@rpi.edu"}
        }
    )

    name: Name = Field(...)
    email: EmailStr = Field(...)


class LAFArchiveItems(BaseModel):
    model_config = ConfigDict(json_schema_extra={"example": {"ids": [1, 2, 3]}})

    ids: list[int] = Field(...)


class LostReportRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "type": "Apparel",
                "name": "Alfred Glump",
                "email": "glump@rpi.edu",
                "description": "Red sweater",
                "date": "2024-09-01",
                "location": "Union,DCC",
            }
        }
    )

    type: TypeString = Field(...)
    name: Name = Field(...)
    email: EmailStr = Field(...)
    description: Description = Field(...)
    date: Annotated[
        str,
        Field(...),
        BeforeValidator(parse_date_flexible),
    ]
    location: Location = Field(...)


class LAFLocation(BaseModel):
    model_config = ConfigDict(json_schema_extra={"example": {"location": "ECAV"}})

    location: LocationSingle = Field(...)


class LAFType(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={"example": {"type": "Washing Machines"}}
    )

    type: TypeString = Field(...)


class DateFilter(str, Enum):
    before = "Before"
    after = "After"


DateString = Annotated[
    str,
    BeforeValidator(lambda x: None if x is None else str(x)),
    BeforeValidator(lambda x: x if x is None else parse_date_flexible(x)),
    PlainSerializer(lambda x: x, return_type=str),
]


class LAFItem(TypedDict):
    id: int
    type: str
    display_id: str
    location: str
    date: str
    description: str


class ArchivedLAFItem(LAFItem):
    found: bool
    archived: bool
    name: str | None
    email: EmailStr | None
    returned: str


class LostReportItem(TypedDict):
    id: str
    name: str
    email: EmailStr
    type: str
    location: list[str]
    date: str
    description: str
    found: bool
    archived: bool


class ExpiredItem(TypedDict):
    expired: list[LAFItem]
    potential: list[LAFItem]


class LAFItemResponse(ResponseModel):
    data: LAFItem


class LAFItemsResponse(ResponseModel):
    data: list[LAFItem]


class ExpireLAFItemsResponse(ResponseModel):
    data: ExpiredItem


class ArchivedLAFItemsResponse(ResponseModel):
    data: list[ArchivedLAFItem]


class LostReportItemResponse(ResponseModel):
    data: LostReportItem


class LostReportItemsResponse(ResponseModel):
    data: list[LostReportItem]
