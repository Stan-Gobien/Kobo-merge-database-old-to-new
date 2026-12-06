#!/usr/bin/env python3
"""Create a local CSV showing Kobo books whose format differs between devices."""

from __future__ import annotations

import argparse
import csv
import sqlite3
import unicodedata
from collections import defaultdict
from pathlib import Path


def normalized(value: object) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return " ".join(text.split())


def rows(path: Path) -> list[dict[str, object]]:
    conn = sqlite3.connect(str(path.resolve()))
    conn.row_factory = sqlite3.Row
    try:
        names = {str(r[1]).lower(): str(r[1]) for r in conn.execute("PRAGMA table_info(content)")}
        needed = ("contentid", "contenttype", "booktitle", "title", "attribution", "mimetype")
        if any(name not in names for name in needed):
            raise RuntimeError(f"Missing required content columns in {path}")
        sql = (
            f'SELECT "{names["contentid"]}" AS contentid, "{names["title"]}" AS title, '
            f'"{names["attribution"]}" AS author, "{names["mimetype"]}" AS mimetype '
            f'FROM content WHERE "{names["contenttype"]}"=6 '
            f'AND "{names["contentid"]}" LIKE \'file://%\' '
            f'AND ("{names["booktitle"]}" IS NULL OR "{names["booktitle"]}"=\'\')'
        )
        return [dict(row) for row in conn.execute(sql)]
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("old_db", type=Path, help="Old Kobo KoboReader.sqlite")
    parser.add_argument("colour_db", type=Path, help="New Kobo KoboReader.sqlite")
    parser.add_argument("csv_out", type=Path, help="Path for the local CSV report")
    args = parser.parse_args()
    for path in (args.old_db, args.colour_db):
        if not path.is_file():
            parser.error(f"File not found: {path}")

    old_rows = rows(args.old_db)
    new_rows = rows(args.colour_db)
    old_groups: dict[tuple[str, str], list[dict[str, object]]] = defaultdict(list)
    new_groups: dict[tuple[str, str], list[dict[str, object]]] = defaultdict(list)
    for row in old_rows:
        old_groups[(normalized(row["title"]), normalized(row["author"]))].append(row)
    for row in new_rows:
        new_groups[(normalized(row["title"]), normalized(row["author"]))].append(row)

    output: list[dict[str, str]] = []
    for key, old_matches in old_groups.items():
        new_matches = new_groups.get(key, [])
        if len(old_matches) == len(new_matches) == 1:
            old, new = old_matches[0], new_matches[0]
            same_format = normalized(old["mimetype"]) == normalized(new["mimetype"])
            output.append({
                "status": "same format" if same_format else "RESEND AS OLD FORMAT",
                "title": str(old["title"] or ""),
                "author": str(old["author"] or ""),
                "Oud formaat": str(old["mimetype"] or ""),
                "Nieuw formaat": str(new["mimetype"] or ""),
            })
        elif new_matches:
            output.append({
                "status": "AMBIGUOUS: review manually",
                "title": str(old_matches[0]["title"] or ""),
                "author": str(old_matches[0]["author"] or ""),
                "Oud formaat": "; ".join(sorted({str(r["mimetype"] or "") for r in old_matches})),
                "Nieuw formaat": "; ".join(sorted({str(r["mimetype"] or "") for r in new_matches})),
            })
        else:
            for old in old_matches:
                output.append({
                    "status": "OLD ONLY: review metadata/device copy",
                    "title": str(old["title"] or ""),
                    "author": str(old["author"] or ""),
                    "Oud formaat": str(old["mimetype"] or ""),
                    "Nieuw formaat": "",
                })
    for key, new_matches in new_groups.items():
        if key not in old_groups:
            for new in new_matches:
                output.append({
                    "status": "COLOUR ONLY",
                    "title": str(new["title"] or ""),
                    "author": str(new["author"] or ""),
                    "Oud formaat": "",
                    "Nieuw formaat": str(new["mimetype"] or ""),
                })

    args.csv_out.parent.mkdir(parents=True, exist_ok=True)
    headers = ["status", "title", "author", "Oud formaat", "Nieuw formaat"]
    with args.csv_out.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=headers)
        writer.writeheader()
        writer.writerows(output)
    print("Created local format plan:", args.csv_out)
    print("books to resend in the old Kobo format:", sum(r["status"] == "RESEND AS OLD FORMAT" for r in output))
    print("unmatched or ambiguous Libra 2 entries:", sum(r["status"] in {"OLD ONLY: review metadata/device copy", "AMBIGUOUS: review manually"} for r in output))
    print("The CSV contains book titles and authors; it was not uploaded or shared.")


if __name__ == "__main__":
    main()
