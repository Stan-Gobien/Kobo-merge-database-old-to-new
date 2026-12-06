#!/usr/bin/env python3
"""Read-only counts to diagnose Kobo collection membership transfer."""

from __future__ import annotations

import argparse
import sqlite3
import unicodedata
from collections import defaultdict
from pathlib import Path


def q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def norm(value: object) -> str:
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).casefold().split())


def open_db(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path.resolve()))
    conn.row_factory = sqlite3.Row
    return conn


def table_name(conn: sqlite3.Connection, desired: str) -> str | None:
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND lower(name)=lower(?)", (desired,)
    ).fetchone()
    return str(row[0]) if row else None


def columns(conn: sqlite3.Connection, table: str) -> dict[str, str]:
    return {str(r[1]).lower(): str(r[1]) for r in conn.execute(f"PRAGMA table_info({q(table)})")}


def books(conn: sqlite3.Connection) -> list[dict]:
    t = table_name(conn, "content")
    if not t:
        return []
    c = columns(conn, t)
    required = ("contentid", "contenttype", "booktitle", "title", "attribution")
    if any(x not in c for x in required):
        return []
    sql = (
        f"SELECT {q(c['contentid'])} AS cid, {q(c['title'])} AS title, "
        f"{q(c['attribution'])} AS author FROM {q(t)} "
        f"WHERE {q(c['contenttype'])}=6 AND {q(c['contentid'])} LIKE 'file://%' "
        f"AND ({q(c['booktitle'])} IS NULL OR {q(c['booktitle'])}='')"
    )
    return [dict(r) for r in conn.execute(sql)]


def memberships(conn: sqlite3.Connection) -> tuple[set[str], set[tuple[str, str]], int, int]:
    shelf, sc = table_name(conn, "shelf"), table_name(conn, "shelfcontent")
    if not shelf or not sc:
        return set(), set(), 0, 0
    sh = columns(conn, shelf)
    scols = columns(conn, sc)
    if not all(k in sh for k in ("name",)) or not all(k in scols for k in ("shelfname", "contentid")):
        return set(), set(), 0, 0
    conditions = []
    if "_isdeleted" in sh:
        conditions.append(f"({q(sh['_isdeleted'])} IS NULL OR lower({q(sh['_isdeleted'])})!='true')")
    if "type" in sh:
        conditions.append(f"({q(sh['type'])} IS NULL OR {q(sh['type'])}!='SystemTag')")
    shelf_sql = f"SELECT {q(sh['name'])} FROM {q(shelf)}"
    if conditions:
        shelf_sql += " WHERE " + " AND ".join(conditions)
    names = {str(r[0]) for r in conn.execute(shelf_sql) if r[0] is not None}
    entry_conditions = []
    if "_isdeleted" in scols:
        entry_conditions.append(f"({q(scols['_isdeleted'])} IS NULL OR lower({q(scols['_isdeleted'])})!='true')")
    entry_sql = f"SELECT {q(scols['shelfname'])}, {q(scols['contentid'])} FROM {q(sc)}"
    if entry_conditions:
        entry_sql += " WHERE " + " AND ".join(entry_conditions)
    rows = [(str(r[0]), str(r[1])) for r in conn.execute(entry_sql)]
    return names, set(rows), len(rows), len(names)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("old_db", type=Path)
    parser.add_argument("colour_db", type=Path)
    args = parser.parse_args()
    for path in (args.old_db, args.colour_db):
        if not path.is_file():
            parser.error(f"File not found: {path}")
    old, colour = open_db(args.old_db), open_db(args.colour_db)
    try:
        old_books, new_books = books(old), books(colour)
        old_ids = {str(b["cid"]) for b in old_books}
        new_ids = {str(b["cid"]) for b in new_books}
        id_map = {x: x for x in old_ids & new_ids}
        old_groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
        new_groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
        for b in old_books:
            key = norm(b["title"]), norm(b["author"])
            if all(key):
                old_groups[key].append(b)
        for b in new_books:
            key = norm(b["title"]), norm(b["author"])
            if all(key):
                new_groups[key].append(b)
        for key, olds in old_groups.items():
            news = new_groups.get(key, [])
            if len(olds) == len(news) == 1:
                id_map.setdefault(str(olds[0]["cid"]), str(news[0]["cid"]))

        old_names, old_entries, old_entry_count, old_shelf_count = memberships(old)
        new_names, new_entries, new_entry_count, new_shelf_count = memberships(colour)
        eligible = [(name, cid, id_map[cid]) for name, cid in old_entries if cid in id_map and name in old_names]
        expected = {(name, mapped) for name, _old, mapped in eligible}
        already = expected & new_entries

        print("old_book_candidates:", len(old_books))
        print("colour_book_candidates:", len(new_books))
        print("books_mapped_by_merge_rules:", len(id_map))
        print("old_collection_names:", old_shelf_count)
        print("old_collection_membership_rows:", old_entry_count)
        print("old_memberships_for_mapped_books:", len(eligible))
        print("colour_collection_names:", new_shelf_count)
        print("colour_collection_membership_rows:", new_entry_count)
        print("expected_memberships_already_on_colour:", len(already))
        print("expected_memberships_missing_from_colour:", len(expected - new_entries))
        print("No titles, authors, collection names, or file paths were printed; databases were not modified.")
    finally:
        old.close()
        colour.close()


if __name__ == "__main__":
    main()
