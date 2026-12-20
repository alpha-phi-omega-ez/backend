import csv
from io import StringIO

from server.models.laf import ArchivedLAFItem

LAF_CSV_HEADERS = [
    "ID",
    "Type",
    "Location",
    "Description",
    "Date",
    "Found",
    "Archived",
    "Name",
    "Email",
    "Returned",
]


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
                "Yes" if item["archived"] else "No",
                item["name"] or "",
                item["email"] or "",
                item["returned"],
            ]
        )
    return buffer.getvalue()
