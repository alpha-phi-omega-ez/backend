import csv
import re
from datetime import datetime
from io import StringIO

from server.models.laf import ArchivedLAFItem

LAF_CSV_HEADERS = [
    "ID",
    "Type",
    "Location",
    "Description",
    "Date",
    "Found",
    "Name",
    "Email",
    "Returned",
]


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def build_laf_csv_filename(type_value: str | None, locations: list[str] | None) -> str:
    segments = []
    if type_value:
        type_slug = _slug(type_value)
        if type_slug:
            segments.append(type_slug)
    if locations:
        location_slugs = [_slug(location) for location in locations]
        location_slugs = [slug for slug in location_slugs if slug]
        joined = "-".join(location_slugs)
        if location_slugs and len(location_slugs) <= 3 and len(joined) <= 100:
            segments.append(joined)
    parts = ["archived-laf-items", *segments, datetime.now().strftime("%Y-%m-%d")]
    return "-".join(parts) + ".csv"


def build_laf_items_csv(items: list[ArchivedLAFItem]) -> str:
    buffer = StringIO()
    writer = csv.writer(buffer)
    writer.writerow(LAF_CSV_HEADERS)
    for item in items:
        writer.writerow(
            [
                item["display_id"],
                item["type"],
                item["location"],
                item["description"],
                item["date"],
                "Yes" if item["found"] else "No",
                item["name"] or "",
                item["email"] or "",
                item["returned"],
            ]
        )
    return buffer.getvalue()
