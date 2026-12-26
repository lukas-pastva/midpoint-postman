# midpoint-postman

An unofficial [Postman](https://www.postman.com/) collection for the REST API of
[midPoint](https://evolveum.com/midpoint/), the open source identity governance and administration
platform by Evolveum.

It covers every operation that the REST controllers of midPoint 4.11 define: 405 requests, each with
a description, a sample body and a test of the status code. midPoint has no OpenAPI description to
import, so the collection is built from the source code of the controllers.

| Folder | Requests | What is in it |
|---|---:|---|
| Start here | 5 | Who am I (JSON, XML, YAML), midPoint's own list of REST operations, health |
| Objects | 295 | One folder for each of the 39 object types: users, roles, orgs, services, resources, tasks, shadows, cases, ... |
| Abstract types | 10 | Search and get through `objects`, `focus`, `abstractRoles`, `assignmentHolders`, `projectionHolders` |
| Any object type | 11 | Every object operation with the type and the OID taken from variables |
| Scenarios | 13 | Assign and unassign a role; organization membership |
| Value generation and validation | 3 | `rpc/generate`, `rpc/validate` |
| Notify change | 1 | `notifyChange` |
| Diagnostics | 5 | Log file, thread dumps, REST layer configuration |
| Extension schema files | 2 | `/ws/schema` |
| Smart integration | 11 | `/ws/smart-integration`: AI suggestions for resource configuration |
| Connector generator | 29 | `/ws/connector-generator`: the connector development tools |
| Cluster (node to node) | 12 | `/ws/cluster`: what the nodes of a cluster call on each other |
| Actuator | 8 | Health, info, metrics, environment, thread dump, heap dump |

## Quick start

1. Import `midpoint.postman_collection.json` into Postman. Optionally import
   `midpoint.postman_environment.json` too and select it.
2. Set `baseUrl` (for example `http://localhost:8080/midpoint`), `username` and `password`.
3. Send **Start here → Who am I**. `200` means the address and the credentials are right.

The REST API authenticates with HTTP Basic; midPoint has no API tokens. The collection sets Basic
authentication once, at the top level. If your midPoint accepts OIDC bearer tokens for REST, change
the authorization of the collection to Bearer Token.

## How it behaves

- **Folders run top to bottom.** In a folder for a type you can create, *Create* stores the OID of
  the new object in a variable such as `userOid`, the next requests use it, and *Delete* removes the
  object again. Created objects are named `postman-<type>-<runId>`.
- **Read-only folders** exist for types that midPoint creates itself (shadows, nodes, cases, ...).
  Their *Search* remembers the first object found, so that *Get* has something to show.
- **Nothing is sent to a wrong address.** A request whose URL or body refers to an empty variable
  is skipped.
- **Guarded requests.** 47 requests change or stop something the collection did not create: they
  complete work items, reset a password, import from a resource, change the system configuration,
  stop the scheduler, download a heap dump, and so on. They are skipped unless the variable
  `allowDangerous` is `true`.

With the default `allowDangerous=false` you can run the whole collection with the Collection Runner
or Newman: it creates its own test objects, works with them and deletes them. Requests that read
(search, list, thread dumps, log) are sent as they are; *List all ...* returns every object of a
type, which is slow on a large system.

Skipping uses `pm.execution.skipRequest()`, which needs Postman 10.20 or Newman 6.1 or newer.

## Running from the command line

```bash
npx newman run midpoint.postman_collection.json \
    --env-var baseUrl=http://localhost:8080/midpoint \
    --env-var username=administrator \
    --env-var password="$MIDPOINT_PASSWORD"
```

Add `--folder Users` to run one folder.

## midPoint behind single sign-on

When midPoint sits behind a login proxy, Postman and Newman cannot reach it from outside, but a tab
of a browser that is signed in can. `tools/browser-runner.js` runs the collection from such a tab
with `fetch`: it implements the part of the Postman scripting API the collection uses and leaves
authentication to the browser. The comment at the top of the file says how to use it.

## Does it match my midPoint version?

midPoint lists its REST operations at `<baseUrl>/ws` (the request *Start here → List of REST
operations*). `tools/coverage.py` compares that list with the collection, in both directions:

```bash
MIDPOINT_PASSWORD=... python3 tools/coverage.py --url http://localhost:8080/midpoint --user administrator
```

It prints the operations that no request uses and the requests that match no operation. Use it
after a midPoint upgrade to see what was added or removed.

Without a running midPoint, compare with the list taken from the source code. The one for 4.11 is
in the repository; `tools/operations-from-source.py` makes one from a checkout of another version:

```bash
python3 tools/coverage.py tools/operations-4.11.json
```

## Changing the collection

Do not edit the JSON by hand; it is generated:

```bash
python3 generate.py          # writes the collection and the environment
python3 generate.py --list   # one line per request
```

`generate.py` needs only Python 3. Object types are rows of a table at its top, so a new type is
one line.

To check the scripts of the collection without a midPoint, run it against the stand-in server,
which keeps objects in memory and answers with the status codes of the real API:

```bash
python3 tools/stub-server.py 18080 &
npx newman run midpoint.postman_collection.json \
    --env-var baseUrl=http://127.0.0.1:18080/midpoint --env-var password=anything
curl -s http://127.0.0.1:18080/__state    # {"objects": [], "problems": []} after a clean run
```

## What has been tested

| Check | Result |
|---|---|
| Coverage against the controllers of midPoint 4.11 (`support-4.11`: `ModelRestController`, `ExtensionSchemaRestController`, `SmartIntegrationRestController`, `ConnectorDevelopmentRestController`, `ClusterRestController`, `RestApiIndex`) | All 94 operations under `/ws` have a request; no request is without an operation (`python3 tools/coverage.py tools/operations-4.11.json`) |
| Postman Collection Format v2.1.0 JSON schema | Valid |
| Newman 6.2.3 against `tools/stub-server.py`, `allowDangerous=false` | 322 requests sent, 83 skipped, 328 assertions, 0 failures; nothing left behind |
| `tools/browser-runner.js` against the same server | Sends the same 322 requests as Newman, 0 failures |
| **A live midPoint** | **Not yet.** |

The last line matters. The stand-in server proves that the requests are chained correctly and that
every folder cleans up after itself; it does not know midPoint's schema. Paths, methods, parameters
and expected status codes are taken from the controllers, and the sample bodies follow the XSD
schemas and the examples in the midPoint documentation, but until the collection has run against a
real midPoint, a sample body may still be rejected. If you find one, please open an issue.

Smart integration and the connector generator need an AI service and the development tools to be
configured; cluster operations are accepted only from another node. Their requests document the
API, but most of them cannot be exercised on an ordinary installation.

## Licence

[MIT](LICENSE). Evolveum and anybody else may take the collection, the generator or any part of
them, with or without changes.

This project is not affiliated with or endorsed by Evolveum. midPoint is a trademark of Evolveum.
