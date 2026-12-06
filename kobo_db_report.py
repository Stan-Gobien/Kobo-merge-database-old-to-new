#!/usr/bin/env python3
"""Read-only, privacy-preserving structural report for two Kobo databases."""

from __future__ import annotations

import argparse
import sqlite3
from collections import Counter
from pathlib import Path


def q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def table(conn: sqlite3.Connection, name: str) -> str | None:
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND lower(name)=lower(?)", (name,)
    ).fetchone()
    return str(row[0]) if row else None


def columns(conn: sqlite3.Connection, table_name: str) -> list[str]:
    return [str(r[1]) for r in conn.execute(f"PRAGMA table_info({q(table_name)})")]


def report(label: str, path: Path) -> tuple[set[str], set[str], set[tuple[str, str]], dict[tuple[str, str], str]]:
    conn = sqlite3.connect(str(path.resolve()))
    try:
        content = table(conn, "content")
        if not content:
            raise RuntimeError(f"{label}: no content table found")
        cols = columns(conn, content)
        by_lower = {c.lower(): c for c in cols}
        print(f"[{label}]")
        print("content_columns:", ", ".join(cols))
        print("content_rows:", conn.execute(f"SELECT COUNT(*) FROM {q(content)}").fetchone()[0])

        ctype = by_lower.get("contenttype")
        cid = by_lower.get("contentid")
        booktitle = by_lower.get("booktitle")
        bookid = by_lower.get("bookid")
        title = by_lower.get("title") or booktitle
        author = by_lower.get("attribution")
        isbn = by_lower.get("isbn")
        mime = by_lower.get("mimetype")
        if ctype:
            print("contenttype_counts:", conn.execute(
                f"SELECT {q(ctype)}, COUNT(*) FROM {q(content)} GROUP BY {q(ctype)} ORDER BY COUNT(*) DESC"
            ).fetchall())
        else:
            print("contenttype_counts: no ContentType column")
        if cid:
            print("file_uri_rows:", conn.execute(
                f"SELECT COUNT(*) FROM {q(content)} WHERE {q(cid)} LIKE 'file://%'"
            ).fetchone()[0])
        else:
            print("file_uri_rows: no ContentID column")
        if booktitle:
            print("blank_booktitle_rows:", conn.execute(
                f"SELECT COUNT(*) FROM {q(content)} WHERE {q(booktitle)} IS NULL OR {q(booktitle)}=''"
            ).fetchone()[0])
        else:
            print("blank_booktitle_rows: no BookTitle column")

        # Use stable bibliographic keys in memory, but never print titles, ISBNs,
        # authors, filenames, or ContentIDs.
        where = []
        relaxed_where = []
        if ctype:
            where.append(f"{q(ctype)}=6")
            relaxed_where.append(f"{q(ctype)}=6")
        if cid:
            where.append(f"{q(cid)} LIKE 'file://%'")
            relaxed_where.append(f"{q(cid)} LIKE 'file://%'")
        if bookid and cid:
            # Prefer parent book rows over chapter rows for metadata matching.
            relaxed_where.append(f"({q(bookid)} IS NULL OR {q(bookid)}={q(cid)})")
        if booktitle:
            where.append(f"({q(booktitle)} IS NULL OR {q(booktitle)}='')")
        strict_rows = conn.execute(
            f"SELECT * FROM {q(content)}" + (" WHERE " + " AND ".join(where) if where else "")
        ).fetchall()
        candidate_rows = conn.execute(
            f"SELECT * FROM {q(content)}" + (" WHERE " + " AND ".join(relaxed_where) if relaxed_where else "")
        ).fetchall()
        result_cols = [d[0] for d in conn.execute(
            f"SELECT * FROM {q(content)} LIMIT 0"
        ).description]
        pos = {name.lower(): i for i, name in enumerate(result_cols)}
        ids: set[str] = set()
        isbns: set[str] = set()
        title_author: set[tuple[str, str]] = set()
        title_author_mime: dict[tuple[str, str], str] = {}
        mime_counts: Counter[str] = Counter()
        for row in candidate_rows:
            if cid and row[pos[cid.lower()]] is not None:
                ids.add(str(row[pos[cid.lower()]]))
            if isbn and row[pos[isbn.lower()]]:
                isbns.add("".join(ch for ch in str(row[pos[isbn.lower()]]).upper() if ch.isalnum()))
            if title:
                t = " ".join(str(row[pos[title.lower()]] or "").casefold().split())
                a = " ".join(str(row[pos[author.lower()]] or "").casefold().split()) if author else ""
                if t:
                    title_author.add((t, a))
                    title_author_mime[(t, a)] = str(row[pos[mime.lower()]] or "") if mime else ""
            if mime:
                mime_counts[str(row[pos[mime.lower()]] or "<empty>")] += 1
        print("book_mimetype_counts:", dict(mime_counts))
        print("strict_book_candidates:", len(strict_rows))
        print("relaxed_parent_book_candidates:", len(candidate_rows))
        print("unique_book_ids:", len(ids))
        print("unique_nonempty_isbns:", len(isbns))
        print("unique_title_author_pairs:", len(title_author))
        return ids, isbns, title_author, title_author_mime
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("old_db", type=Path)
    parser.add_argument("colour_db", type=Path)
    args = parser.parse_args()
    for path in (args.old_db, args.colour_db):
        if not path.is_file():
            parser.error(f"File not found: {path}")
    old_ids, old_isbns, old_ta, old_ta_mime = report("Old Kobo", args.old_db)
    colour_ids, colour_isbns, colour_ta, colour_ta_mime = report("New Libra Colour", args.colour_db)
    print("[comparison]")
    print("exact_contentid_matches:", len(old_ids & colour_ids))
    print("matching_isbns:", len(old_isbns & colour_isbns))
    print("matching_title_author_pairs:", len(old_ta & colour_ta))
    matching_pairs = old_ta & colour_ta
    same_mime = sum(1 for key in matching_pairs if old_ta_mime.get(key) == colour_ta_mime.get(key))
    different_mime = sum(1 for key in matching_pairs if old_ta_mime.get(key) != colour_ta_mime.get(key))
    print("matching_title_author_same_mimetype:", same_mime)
    print("matching_title_author_different_mimetype:", different_mime)
    print("No database was modified; no book details or paths were printed.")


if __name__ == "__main__":
    main()
