#!/usr/bin/env python3
"""A stand-in for midPoint, for testing the collection's own scripts without a midPoint.

It keeps objects in memory and answers the object operations (create, get, search, modify, replace,
upsert, delete) with the status codes and headers the real REST API uses, and repeats a few answers
seen on midPoint 4.11.2: the failing list of operations, the search of shadows that needs `raw` or a
resource, and the partial error on upsert of the sample resource. Everything else gets a plausible
canned answer. It knows nothing about schemas, policies or authorizations, so it cannot
tell whether a request body is right for midPoint; it tells whether the collection chains its
requests correctly: that the OID of a created object reaches the next requests, that nothing is sent
with an unresolved {{variable}}, and that every folder deletes what it created.

    python3 tools/stub-server.py 18080 &
    npx newman run midpoint.postman_collection.json \\
        --env-var baseUrl=http://127.0.0.1:18080/midpoint --env-var password=anything
    curl -s http://127.0.0.1:18080/__state     # what was left behind; {"objects": []} after a clean run

Standard library only.
"""

import json
import re
import sys
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

# oid -> {"type": REST name, "element": JSON root element, "data": {...}}; "seeded" marks what midPoint ships with
OBJECTS = {
    "11111111-0000-0000-0000-000000000001": {
        "type": "connectors", "element": "connector", "seeded": True,
        "data": {"name": "CsvConnector", "connectorType": "com.evolveum.polygon.connector.csv.CsvConnector"}},
    "11111111-0000-0000-0000-000000000002": {
        "type": "nodes", "element": "node", "seeded": True, "data": {"name": "stub"}},
    "11111111-0000-0000-0000-000000000003": {
        "type": "shadows", "element": "shadow", "seeded": True,
        "data": {"name": "uid=stub,ou=people,dc=example,dc=com", "kind": "account",
                 "resourceRef": {"oid": "11111111-0000-0000-0000-000000000004", "type": "c:ResourceType"}}},
}
PROBLEMS = []       # requests that should never have been sent
NEXT_ID = [1]

TEXT_PATHS = re.compile(r"/ws/rest/(log(/size)?|threads|tasks/threads|tasks/[^/]+/threads)$")


def root_element(document):
    """The single root element of a midPoint JSON document, ignoring @ns."""
    keys = [key for key in document if not key.startswith("@")]
    return keys[0], document[keys[0]]


def apply_delta(data, delta):
    path, kind, value = delta.get("path"), delta.get("modificationType"), delta.get("value")
    if kind == "replace":
        target = data
        segments = path.split("/")
        for segment in segments[:-1]:
            target = target.setdefault(segment, {})
        target[segments[-1]] = value
    elif kind == "add":
        values = data.setdefault(path, [])
        if isinstance(value, dict):
            value = dict(value, **{"@id": NEXT_ID[0]})
            NEXT_ID[0] += 1
        values.append(value)
    elif kind == "delete":
        wanted = value.get("@id") if isinstance(value, dict) else value
        data[path] = [item for item in data.get(path, [])
                      if (item.get("@id") if isinstance(item, dict) else item) != wanted]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *arguments):
        pass

    def reply(self, status, body=None, headers=None, content_type="application/json"):
        data = b""
        if body is not None:
            data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        self.send_response(status)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        if data:
            self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def location(self, rest_type, oid):
        return {"Location": f"http://{self.headers.get('Host')}/midpoint/ws/rest/{rest_type}/{oid}"}

    def object_list(self, rest_type):
        found = [dict(entry["data"], oid=oid) for oid, entry in OBJECTS.items()
                 if entry["type"] == rest_type or rest_type in ("objects", "assignmentHolders")]
        return {"object": {"object": found} if found else {}}

    def handle_request(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode() if length else ""
        parts = urlsplit(self.path)
        path, query = unquote(parts.path), parts.query

        if path == "/__state":
            left = [f'{entry["type"]}/{oid}' for oid, entry in OBJECTS.items() if not entry.get("seeded")]
            return self.reply(200, {"objects": left, "problems": PROBLEMS})
        if "{{" in unquote(self.path) or "{{" in raw:
            PROBLEMS.append(f"unresolved variable: {self.command} {self.path}")
            return self.reply(400, "unresolved variable", content_type="text/plain")
        document = None
        if raw and self.headers.get("Content-Type", "").startswith("application/json"):
            try:
                document = json.loads(raw)
            except ValueError:
                PROBLEMS.append(f"body is not JSON: {self.command} {self.path}")
                return self.reply(400, "body is not JSON", content_type="text/plain")

        match = re.match(r"^/midpoint/ws/rest/(.*?)/?$", path)
        if not match:
            if path == "/midpoint/ws":
                # midPoint 4.11.2 fails here; see the request List of REST operations.
                return self.reply(500, {"object": {"status": "fatal_error", "message": (
                    'Cannot invoke "PatternsRequestCondition.getPatterns()" because the return value of '
                    '"RequestMappingInfo.getPatternsCondition()" is null')}})
            if path == "/midpoint/ws/schema":
                return self.reply(200, {"schema": [{"fileName": "extension.xsd"}]})
            if path.startswith("/midpoint/ws/schema/"):
                return self.reply(200, "<xsd:schema/>", content_type="text/plain")
            return self.reply(200, {"status": "UP"})
        if TEXT_PATHS.search(path):
            return self.reply(200, "0", content_type="text/plain")

        segments = match.group(1).split("/")
        method = self.command
        first = segments[0]

        if first == "self":
            return self.reply(200, {"user": {"oid": "00000000-0000-0000-0000-000000000002", "name": "administrator"}})
        if first == "rpc":
            if "asynchronous=true" in query:
                oid = str(uuid.uuid4())
                OBJECTS[oid] = {"type": "tasks", "element": "task", "data": {"name": "bulk action"}}
                return self.reply(201, headers=self.location("tasks", oid))
            return self.reply(200, {"object": {}})
        if first == "notifyChange":
            return self.reply(200)
        if first == "upsert" and method == "PUT":
            element, data = root_element(document)
            oid = data.pop("oid", None)
            if oid in OBJECTS:
                OBJECTS[oid]["data"] = data
                if segments[1] == "resources":
                    # stored, but the schema of the sample resource cannot be completed
                    return self.reply(250, {"object": {"status": "partial_error"}})
                return self.reply(200, {element: dict(data, oid=oid)})
            oid = oid or str(uuid.uuid4())
            OBJECTS[oid] = {"type": segments[1], "element": element, "data": data}
            return self.reply(201, {element: dict(data, oid=oid)})

        searching = len(segments) == 2 and segments[1] == "search" and method == "POST"
        if first == "shadows" and (searching or len(segments) == 1 and method == "GET"):
            if "options=raw" not in query and "resourceRef" not in raw:
                return self.reply(500, {"object": {"status": "fatal_error",
                                                   "message": "Resource not defined in a search query: null"}})
        if len(segments) == 1:
            if method == "GET":
                return self.reply(200, self.object_list(first))
            if method == "POST":
                element, data = root_element(document)
                oid = data.pop("oid", None) or str(uuid.uuid4())
                OBJECTS[oid] = {"type": first, "element": element, "data": data}
                return self.reply(202 if first == "tasks" else 201, headers=self.location(first, oid))
        if searching:
            return self.reply(200, self.object_list(first), headers={"X-Total-Count": str(len(OBJECTS))})

        oid = segments[1] if len(segments) > 1 else None
        if first == "nodes" and oid == "current":
            return self.reply(200, {"node": {"name": "stub"}})
        if method == "PUT" and len(segments) == 2:
            element, data = root_element(document)
            oid = data.pop("oid", None) or oid
            OBJECTS[oid] = {"type": first, "element": element, "data": data}
            return self.reply(202 if first == "tasks" else 201, headers=self.location(first, oid))

        entry = OBJECTS.get(oid)
        built_in = oid is not None and oid.startswith("00000000-0000-0000-0000-")
        if entry is None and not built_in:
            return self.reply(404, {"object": {"message": f"Object {oid} not found"}})
        if len(segments) == 2:
            if method == "GET":
                if entry is None:
                    return self.reply(200, {"object": {"oid": oid, "name": "initial object"}})
                return self.reply(200, {entry["element"]: dict(entry["data"], oid=oid)})
            if method == "DELETE":
                OBJECTS.pop(oid, None)
                return self.reply(204)
            if method in ("PATCH", "POST"):
                if entry is not None:
                    for delta in (document or {}).get("objectModification", {}).get("itemDelta", []):
                        apply_delta(entry["data"], delta)
                return self.reply(204)
        if method == "POST" and segments[-1] in ("suspend", "run", "complete", "delegate", "claim", "release", "cancel"):
            return self.reply(204)
        if method == "POST" and segments[-1] == "resume":
            return self.reply(202)
        return self.reply(200, {"object": {}})

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = handle_request


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 18080
    print(f"midPoint stand-in on http://127.0.0.1:{port}/midpoint", file=sys.stderr)
    # Threaded: clients such as browsers keep several connections open at once.
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
