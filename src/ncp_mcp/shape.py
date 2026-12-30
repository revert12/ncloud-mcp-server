"""Result shaping without network access: list detection, `fields` projection, size capping.

client.py uses these on API responses: find_page / find_rest_page / find_list locate the
response's list (for paging and `fields`), project keeps the requested columns (to_table
returns them as columns and rows), and cap_result trims a result to a character budget.
"""

from __future__ import annotations

import json
import re
from typing import Any


def as_count(value: Any) -> int | None:
    """A count from a response: an int, or a string of ASCII digits ("5"); else None.

    bool is not a count (True is an int in Python), nor is a negative number or a float
    with a fraction.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float):
        return int(value) if value.is_integer() and value >= 0 else None
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,18}", value.strip()):
        return int(value)
    return None


def find_page(data: Any) -> tuple[dict, str, int | None] | None:
    """Locate {totalRows, <x>List} inside a shared-gateway response.

    The total is None when totalRows is present but not a count (see as_count).
    """
    if not isinstance(data, dict):
        return None
    candidates = [data] + [v for v in data.values() if isinstance(v, dict)]
    for node in candidates:
        if "totalRows" not in node or isinstance(node["totalRows"], (dict, list)):
            continue
        lists = [k for k, v in node.items() if isinstance(v, list)]
        if len(lists) == 1:
            return node, lists[0], as_count(node["totalRows"])
    return None


def find_rest_page(data: Any) -> bool:
    """Sub Account v1 style: {items: [...], hasNext: bool, page: int}."""
    return (
        isinstance(data, dict)
        and isinstance(data.get("items"), list)
        and isinstance(data.get("hasNext"), bool)
    )


def find_list(data: Any) -> tuple[dict, str] | None:
    """The response's one list: a paging shape above, else the only list at the top level or
    one level down ({"clusters": [...]}, {"result": {"total": 0, "repository": [...]}})."""
    page = find_page(data)
    if page:
        return page[0], page[1]
    if find_rest_page(data):
        return data, "items"
    if not isinstance(data, dict):
        return None
    found = [(node, k) for node in [data, *(v for v in data.values() if isinstance(v, dict))]
             for k, v in node.items() if isinstance(v, list)]
    return found[0] if len(found) == 1 else None


def _pick_field(item: Any, path: str) -> Any:
    cur = item
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def project(items: list, fields: list[str]) -> list:
    """Keep only ``fields`` (dot paths allowed, e.g. 'serverInstanceStatus.code')."""
    return [
        {f: _pick_field(it, f) for f in fields} if isinstance(it, dict) else it for it in items
    ]


def to_table(items: list, fields: list[str]) -> dict[str, list]:
    """``fields`` as columns and one row of values per item: {"columns": [...], "rows": [[...]]}.

    Values are picked as in ``project``; an item that is not an object is kept as its own row.
    """
    return {
        "columns": list(fields),
        "rows": [[_pick_field(it, f) for f in fields] if isinstance(it, dict) else it
                 for it in items],
    }


def _json_len(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, default=str))


def cap_result(result: dict[str, Any], limit: int,
               target: tuple[dict, str] | None = None, field: str = "data") -> None:
    """Trim result[field] in place so the whole result stays within ``limit`` characters.

    ``field`` is 'data' for a response body and 'error' for an error body.

    List responses keep as many leading items as fit; anything else is replaced by its
    JSON text cut to fit. The result then carries 'truncated' with the reason. When a list
    is cut, 'paging.complete' becomes false and 'paging.returned' equals 'truncated.returned'
    (the items kept). ``target`` names the list to trim as (node, key) inside result['data'],
    e.g. a table's rows; by default it is the response's one list (find_list).
    """
    if _json_len(result) <= limit:
        return
    data = result.get(field)
    node, key = target or find_list(data) or (None, None)

    hint = ("result exceeded {limit} characters; request fewer columns with 'fields' "
            "or narrow the query with params (raise NCP_MCP_MAX_RESULT_CHARS to allow more)"
            if field == "data" else
            "the error body exceeded {limit} characters (raise NCP_MCP_MAX_RESULT_CHARS to "
            "see more of it)")
    if node is not None:
        items = node[key]
        prev = result.get("truncated") or {}
        paging = result.get("paging") if isinstance(result.get("paging"), dict) else None
        before = paging.get("returned") if paging else None
        # Put 'truncated' and the paging fields in place first, so the search below measures
        # the result exactly as it is returned.
        trunc = {"returned": len(items), "total": prev.get("total", len(items)),
                 "reason": hint.format(limit=limit)}
        result["truncated"] = trunc
        if paging is not None:
            paging["complete"] = False

        def keep(n: int) -> None:
            node[key] = items[:n]
            trunc["returned"] = n
            if paging is not None and "returned" in paging:
                paging["returned"] = n

        lo, hi = 0, len(items)
        while lo < hi:  # largest n whose result still fits
            mid = (lo + hi + 1) // 2
            keep(mid)
            if _json_len(result) <= limit:
                lo = mid
            else:
                hi = mid - 1
        keep(lo)
        if _json_len(result) <= limit:
            return
        # Not even an empty list fits: fall back to cut text of the whole data.
        node[key] = items
        if paging is not None and "returned" in paging:
            paging["returned"] = before
    result["truncated"] = {"returned": None, "total": None,
                           "reason": hint.format(limit=limit) + f"; {field} is cut JSON text"}
    text = json.dumps(data, ensure_ascii=False, default=str)
    lo, hi = 0, len(text)
    while lo < hi:  # longest prefix that fits once re-encoded (quotes get escaped)
        mid = (lo + hi + 1) // 2
        result[field] = text[:mid]
        if _json_len(result) <= limit:
            lo = mid
        else:
            hi = mid - 1
    result[field] = text[:lo]
