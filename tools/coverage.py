#!/usr/bin/env python3
"""Compares the collection with the list of REST operations a running midPoint reports about itself.

midPoint publishes that list at <base>/ws (see "Start here / List of REST operations"). Save the
JSON answer to a file and run:

    python3 tools/coverage.py index.json

or let the tool download it (the password is read from the environment variable MIDPOINT_PASSWORD):

    MIDPOINT_PASSWORD=... python3 tools/coverage.py --url http://localhost:8080/midpoint --user administrator

It prints the operations of midPoint that no request of the collection uses, and the requests of
the collection that match no operation of midPoint. Exit code 0 means there are none of either.
Only the /ws/... prefix is compared; /api/... and /rest/... are aliases of the same controllers.
"""

import base64
import json
import os
import pathlib
import re
import sys
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
PLACEHOLDER = re.compile(r"{{[^{}]+}}")
# Requests that are part of midPoint but not of the REST controllers listed in the index.
OUTSIDE_INDEX = ("/actuator",)


def load_index(arguments):
    if "--url" in arguments:
        base = arguments[arguments.index("--url") + 1].rstrip("/")
        user = arguments[arguments.index("--user") + 1] if "--user" in arguments else "administrator"
        password = os.environ.get("MIDPOINT_PASSWORD", "")
        token = base64.b64encode(f"{user}:{password}".encode()).decode()
        request = urllib.request.Request(base + "/ws", headers={"Accept": "application/json",
                                                               "Authorization": "Basic " + token})
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    return json.loads(pathlib.Path(arguments[0]).read_text(encoding="utf-8"))


def operations(index):
    """(method, pattern) pairs under /ws, with the context path removed."""
    result = set()
    for operation in index:
        pattern = operation["urlPattern"]
        position = pattern.find("/ws")
        if position < 0:
            continue
        pattern = pattern[position:]
        for method in operation.get("methods") or ["*"]:
            result.add((method, pattern))
    return result


def requests_of(items):
    for item in items:
        if "item" in item:
            yield from requests_of(item["item"])
        else:
            request = item["request"]
            # An empty last segment is Postman's way of writing a trailing slash.
            yield request["method"], "/" + "/".join(request["url"]["path"]), item["name"]


def matcher(pattern):
    """Regular expression for a Spring URL pattern such as /ws/rest/{type}/{oid}."""
    parts = re.split(r"({[^{}]+})", pattern)
    return re.compile("^" + "".join("[^/]+" if part.startswith("{") else re.escape(part) for part in parts) + "$")


def specificity(pattern):
    """Spring prefers the pattern with fewer variables."""
    return pattern.count("{")


def main():
    arguments = sys.argv[1:]
    if not arguments:
        sys.exit(__doc__)
    known = operations(load_index(arguments))
    collection = json.loads((ROOT / "midpoint.postman_collection.json").read_text(encoding="utf-8"))

    used, unmatched = set(), []
    for method, path, name in requests_of(collection["item"]):
        if path.startswith(OUTSIDE_INDEX):
            continue
        concrete = PLACEHOLDER.sub("x", path)
        candidates = [(m, p) for m, p in known if m in (method, "*") and matcher(p).match(concrete)]
        if not candidates:
            unmatched.append(f"{method} {path}  ({name})")
            continue
        best = min(specificity(p) for _m, p in candidates)
        used.update(c for c in candidates if specificity(c[1]) == best)

    # midPoint lists some operations twice, with and without a trailing slash; one request covers both.
    for method, pattern in list(used):
        alias = pattern[:-1] if pattern.endswith("/") else pattern + "/"
        if (method, alias) in known:
            used.add((method, alias))

    missing = sorted(known - used)
    print(f"midPoint reports {len(known)} operations under /ws; the collection uses {len(used)} of them.")
    if missing:
        print("\nOperations without a request in the collection:")
        for method, pattern in missing:
            print(f"  {method:6s} {pattern}")
    if unmatched:
        print("\nRequests that match no operation of this midPoint:")
        for line in unmatched:
            print("  " + line)
    sys.exit(1 if missing or unmatched else 0)


if __name__ == "__main__":
    main()
