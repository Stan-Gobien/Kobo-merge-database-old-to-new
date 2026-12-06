#!/usr/bin/env python3
"""Merge Kobo reading progress and collections from an old SQLite DB into a new one.

This creates a NEW output database from the target database, then merges only
matching sideloaded book records, progress fields, and collection rows.
It never edits either input file or a Kobo device directly.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path


PROGRESS_COLUMNS = (
    "___PercentRead",
    "ReadStatus",
    "DateLastRead",
    "ChapterIDBookmarked",
    "TimeSpentReading",
    "RestOfBookEstimate",
    "FirstTimeReading",
    "LastTimeStartedReading",
    "LastTimeFinishedReading",
    "TimesStartedReading",
    "adobe_location",
    "Rating",
)


def quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def table_columns(conn: sqlite3.Connection, table: str, schema: str = "main") -> list[str]:
    rows = conn.execute(f"PRAGMA {quote(schema)}.table_info({quote(table)})").fetchall()
    return [str(row[1]) for row in rows]


def table_exists(conn: sqlite3.Connection, table: str, schema: str = "main") -> bool:
    return conn.execute(
        f"SELECT 1 FROM {quote(schema)}.sqlite_master WHERE type='table' AND lower(name)=lower(?)",
        (table,),
    ).fetchone() is not None


def find_table(conn: sqlite3.Connection, desired: str, schema: str) -> str | None:
    row = conn.execute(
        f"SELECT name FROM {quote(schema)}.sqlite_master WHERE type='table' AND lower(name)=lower(?)",
        (desired,),
    ).fetchone()
    return str(row[0]) if row else None


def common_columns(source_cols: list[str], target_cols: list[str]) -> list[str]:
    target_by_lower = {c.lower(): c for c in target_cols}
    return [target_by_lower[c.lower()] for c in source_cols if c.lower() in target_by_lower]


def source_rows(conn: sqlite3.Connection, table: str, where: str = "", params: tuple = ()) -> list[dict]:
    sql = f"SELECT * FROM src.{quote(table)}"
    if where:
        sql += " WHERE " + where
    cur = conn.execute(sql, params)
    names = [d[0] for d in cur.description]
    return [dict(zip(names, row)) for row in cur.fetchall()]


def insert_or_ignore(conn: sqlite3.Connection, table: str, cols: list[str], row: dict) -> bool:
    if not cols:
        return False
    names = ", ".join(quote(c) for c in cols)
    marks = ", ".join("?" for _ in cols)
    before = conn.total_changes
    conn.execute(
        f"INSERT OR IGNORE INTO main.{quote(table)} ({names}) VALUES ({marks})",
        [row.get(c) for c in cols],
    )
    return conn.total_changes > before


def normalized(value: object) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return " ".join(text.split())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("old_db", type=Path, help="Extracted old Kobo KoboReader.sqlite")
    parser.add_argument("colour_db", type=Path, help="A backup copy of the new Kobo KoboReader.sqlite")
    parser.add_argument("output_db", type=Path, help="New merged database file to create")
    args = parser.parse_args()

    for path in (args.old_db, args.colour_db):
        if not path.is_file():
            parser.error(f"File not found: {path}")
    if args.output_db.exists():
        parser.error(f"Output already exists; choose a new filename: {args.output_db}")
    args.output_db.parent.mkdir(parents=True, exist_ok=True)

    # Copy the Colour DB as the base using SQLite's online backup API.
    colour = sqlite3.connect(str(args.colour_db.resolve()))
    output = sqlite3.connect(str(args.output_db))
    try:
        colour.backup(output)
    finally:
        output.close()
        colour.close()

    conn = sqlite3.connect(str(args.output_db))
    conn.row_factory = sqlite3.Row
    # The source database is only queried below. Passing a normal Windows path
    # avoids SQLite URI parsing differences between Windows builds.
    conn.execute("ATTACH DATABASE ? AS src", (str(args.old_db.resolve()),))

    report = {
        "old_sideloaded_books": 0,
        "colour_sideloaded_books": 0,
        "matched_books": 0,
        "progress_updated": 0,
        "collections_added": 0,
        "collection_memberships_added": 0,
    }
    try:
        target_content = find_table(conn, "content", "main")
        source_content = find_table(conn, "content", "src")
        if not target_content or not source_content:
            raise RuntimeError("Could not find the Kobo content table in both databases.")
        target_content_cols = table_columns(conn, target_content, "main")
        source_content_cols = table_columns(conn, source_content, "src")
        source_lower = {c.lower(): c for c in source_content_cols}
        target_lower = {c.lower(): c for c in target_content_cols}
        for required in ("contentid", "contenttype", "booktitle"):
            if required not in source_lower or required not in target_lower:
                raise RuntimeError(f"Expected field {required!r} is missing from a content table; no changes were made.")

        contentid_s = quote(source_lower["contentid"])
        contenttype_s = quote(source_lower["contenttype"])
        booktitle_s = quote(source_lower["booktitle"])
        books = source_rows(
            conn,
            source_content,
            f"{contenttype_s}=6 AND {contentid_s} LIKE 'file://%' AND ({booktitle_s} IS NULL OR {booktitle_s}='')",
        )
        target_contentid = quote(target_lower["contentid"])
        target_contenttype = quote(target_lower["contenttype"])
        target_booktitle = quote(target_lower["booktitle"])
        target_books = conn.execute(
            f"SELECT * FROM main.{quote(target_content)} WHERE {target_contenttype}=6 "
            f"AND {target_contentid} LIKE 'file://%' AND ({target_booktitle} IS NULL OR {target_booktitle}='')"
        ).fetchall()
        report["old_sideloaded_books"] = len(books)
        report["colour_sideloaded_books"] = len(target_books)
        contentid_t = target_lower["contentid"]
        progress_cols = [target_lower[c.lower()] for c in PROGRESS_COLUMNS if c.lower() in source_lower and c.lower() in target_lower]
        source_id_name = source_lower["contentid"]
        target_id_name = target_lower["contentid"]
        target_title_name = target_lower.get("title")
        source_title_name = source_lower.get("title")
        target_author_name = target_lower.get("attribution")
        source_author_name = source_lower.get("attribution")
        target_rows = [dict(row) for row in target_books]
        id_map: dict[str, str] = {}
        target_by_id = {str(row[target_id_name]): row for row in target_rows if row.get(target_id_name) is not None}
        for book in books:
            old_id = book.get(source_id_name)
            if old_id is not None and str(old_id) in target_by_id:
                id_map[str(old_id)] = str(old_id)

        # If Calibre generated a different device path/ContentID, match only
        # unique normalized title + author pairs on both devices.
        if source_title_name and source_author_name and target_title_name and target_author_name:
            source_groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
            target_groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
            for book in books:
                key = (normalized(book.get(source_title_name)), normalized(book.get(source_author_name)))
                if key[0] and key[1]:
                    source_groups[key].append(book)
            for row in target_rows:
                key = (normalized(row.get(target_title_name)), normalized(row.get(target_author_name)))
                if key[0] and key[1]:
                    target_groups[key].append(row)
            for key, old_rows in source_groups.items():
                new_rows = target_groups.get(key, [])
                if len(old_rows) == 1 and len(new_rows) == 1:
                    old_id = str(old_rows[0].get(source_id_name))
                    new_id = str(new_rows[0].get(target_id_name))
                    id_map.setdefault(old_id, new_id)

        exact_matches = sum(1 for old_id, new_id in id_map.items() if old_id == new_id)
        metadata_matches = sum(1 for old_id, new_id in id_map.items() if old_id != new_id)
        report["matched_by_contentid"] = exact_matches
        report["matched_by_unique_title_author"] = metadata_matches
        report["unmatched_old_books"] = max(0, len(books) - len(id_map))
        report["position_format_mismatches"] = 0

        conn.execute("BEGIN IMMEDIATE")
        for book in books:
            book_id = book.get(source_id_name)
            if book_id is None:
                continue
            target_id = id_map.get(str(book_id))
            if not target_id:
                continue
            target_book = target_by_id.get(target_id, {})
            source_mime = normalized(book.get(source_lower.get("mimetype", "")))
            target_mime = normalized(target_book.get(target_lower.get("mimetype", "")))
            same_format = source_mime == target_mime
            if not same_format:
                report["position_format_mismatches"] += 1
            if progress_cols:
                assignments = ", ".join(f"{quote(c)}=?" for c in progress_cols)
                values = []
                for column in progress_cols:
                    source_column = source_lower[column.lower()]
                    value = book.get(source_column)
                    if column.lower() == "chapteridbookmarked" and value and str(target_id) != str(book_id):
                        # EPUB bookmark IDs often begin with the book's ContentID.
                        # Rewrite only that prefix; relative chapter fragments remain intact.
                        if str(value).startswith(str(book_id)):
                            value = str(target_id) + str(value)[len(str(book_id)):]
                    if source_mime != target_mime and column.lower() in {"chapteridbookmarked", "adobe_location"}:
                        # A location from another format cannot be trusted in the new file.
                        value = target_book.get(column)
                    values.append(value)
                conn.execute(
                    f"UPDATE main.{quote(target_content)} SET {assignments} WHERE {quote(contentid_t)}=?",
                    (*values, target_id),
                )
                report["progress_updated"] += 1

            # Kobo EPUBs may store chapter-level position rows as child records.
            source_bookid = source_lower.get("bookid")
            target_bookid = target_lower.get("bookid")
            if source_bookid and target_bookid and same_format:
                chapter_cols = [target_lower[c.lower()] for c in ("___PercentRead", "ReadStatus", "adobe_location") if c.lower() in source_lower and c.lower() in target_lower]
                if chapter_cols:
                    chapters = source_rows(
                        conn,
                        source_content,
                        f"{quote(source_bookid)}=? AND {contentid_s}!=?",
                        (book_id, book_id),
                    )
                    for chapter in chapters:
                        chapter_id = chapter.get(source_id_name)
                        mapped_chapter_id = str(chapter_id) if chapter_id is not None else None
                        if str(target_id) != str(book_id) and chapter_id is not None and str(chapter_id).startswith(str(book_id)):
                            mapped_chapter_id = str(target_id) + str(chapter_id)[len(str(book_id)):]
                        if conn.execute(
                            f"SELECT 1 FROM main.{quote(target_content)} WHERE {quote(contentid_t)}=? LIMIT 1",
                            (mapped_chapter_id,),
                        ).fetchone():
                            assignments = ", ".join(f"{quote(c)}=?" for c in chapter_cols)
                            values = [chapter.get(source_lower[c.lower()]) for c in chapter_cols]
                            conn.execute(
                                f"UPDATE main.{quote(target_content)} SET {assignments} WHERE {quote(contentid_t)}=?",
                                (*values, mapped_chapter_id),
                            )

        report["matched_books"] = len(id_map)

        # Merge named collections and membership rows for matching book IDs.
        source_shelf = find_table(conn, "shelf", "src")
        target_shelf = find_table(conn, "shelf", "main")
        source_sc = find_table(conn, "shelfcontent", "src")
        target_sc = find_table(conn, "shelfcontent", "main")
        if source_shelf and target_shelf and source_sc and target_sc:
            s_shelf_cols = table_columns(conn, source_shelf, "src")
            t_shelf_cols = table_columns(conn, target_shelf, "main")
            s_shelf = {c.lower(): c for c in s_shelf_cols}
            t_shelf = {c.lower(): c for c in t_shelf_cols}
            if "name" in s_shelf and "name" in t_shelf:
                s_sc_cols = table_columns(conn, source_sc, "src")
                t_sc_cols = table_columns(conn, target_sc, "main")
                s_sc = {c.lower(): c for c in s_sc_cols}
                t_sc = {c.lower(): c for c in t_sc_cols}
                deleted = s_shelf.get("_isdeleted")
                type_col = s_shelf.get("type")
                conditions = []
                if deleted:
                    conditions.append(f"({quote(deleted)} IS NULL OR lower({quote(deleted)})!='true')")
                if type_col:
                    conditions.append(f"({quote(type_col)} IS NULL OR {quote(type_col)}!='SystemTag')")
                shelves = source_rows(conn, source_shelf, " AND ".join(conditions))
                if all(k in s_sc and k in t_sc for k in ("shelfname", "contentid")):
                    sc_cols = common_columns(s_sc_cols, t_sc_cols)
                    target_sc_existing = {
                        (str(row[0]), str(row[1]))
                        for row in conn.execute(
                            f"SELECT {quote(t_sc['shelfname'])}, {quote(t_sc['contentid'])} FROM main.{quote(target_sc)}"
                        )
                    }
                    sc_deleted = s_sc.get("_isdeleted")
                    sc_where = f"({quote(sc_deleted)} IS NULL OR lower({quote(sc_deleted)})!='true')" if sc_deleted else ""
                    entries = source_rows(conn, source_sc, sc_where)
                    # Do not recreate empty shelf names. Only create a shelf
                    # when at least one of its books maps to the new device.
                    shelf_names_with_mapped_books = {
                        str(entry.get(s_sc["shelfname"], ""))
                        for entry in entries
                        if id_map.get(str(entry.get(s_sc["contentid"], ""))) is not None
                    }
                    shelf_by_name = {
                        str(shelf.get(s_shelf["name"])): shelf
                        for shelf in shelves
                        if shelf.get(s_shelf["name"]) is not None
                        and str(shelf.get(s_shelf["name"])) in shelf_names_with_mapped_books
                    }
                    shelf_cols = common_columns(s_shelf_cols, t_shelf_cols)
                    known_names = {str(row[0]) for row in conn.execute(f"SELECT {quote(t_shelf['name'])} FROM main.{quote(target_shelf)}")}
                    for name, shelf in shelf_by_name.items():
                        if name not in known_names:
                            if insert_or_ignore(conn, target_shelf, shelf_cols, {c: shelf.get(s_shelf.get(c.lower(), c)) for c in shelf_cols}):
                                report["collections_added"] += 1
                            known_names.add(name)
                    for entry in entries:
                        name = str(entry.get(s_sc["shelfname"], ""))
                        book_id = str(entry.get(s_sc["contentid"], ""))
                        key = (name, book_id)
                        mapped_book_id = id_map.get(book_id)
                        if name not in shelf_by_name or mapped_book_id is None or key in target_sc_existing:
                            continue
                        row = {c: entry.get(s_sc.get(c.lower(), c)) for c in sc_cols}
                        row[t_sc["contentid"]] = mapped_book_id
                        if insert_or_ignore(conn, target_sc, sc_cols, row):
                            report["collection_memberships_added"] += 1
                            target_sc_existing.add(key)
        conn.execute("COMMIT")
        check = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if check != "ok":
            raise RuntimeError(f"Merged database integrity check failed: {check}")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        try:
            conn.close()
        finally:
            args.output_db.unlink(missing_ok=True)
        raise
    finally:
        try:
            conn.execute("DETACH DATABASE src")
        except sqlite3.Error:
            pass
        conn.close()

    print("Created merged database:", args.output_db)
    for key, value in report.items():
        print(f"{key}: {value}")
    print("integrity_check: ok")
    print("Neither input database was modified.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
