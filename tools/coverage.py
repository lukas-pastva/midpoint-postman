#!/usr/bin/env python3
"""Compares the collection with a list of the REST operations of midPoint.

The list for midPoint 4.11 is in the repository, taken from the source code of the controllers
(tools/operations-from-source.py makes one for another version):

    python3 tools/coverage.py tools/operations-4.11.json

midPoint is also meant to publish the list itself at <base>/ws (see "Start here / List of REST
operations"), and the tool can download it; the password is read from the environment variable
MIDPOINT_PASSWORD. midPoint 4.11.2 answers 500 there, so on that version use the file above.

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
import urllib.error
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
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            sys.exit(f"GET {base}/ws answered {error.code}. midPoint 4.11.2 answers 500 there; compare with the "
                     f"list from the source code instead: python3 tools/coverage.py tools/operations-4.11.json")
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
