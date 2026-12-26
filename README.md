# midpoint-postman

An unofficial [Postman](https://www.postman.com/) collection for the REST API of
[midPoint](https://evolveum.com/midpoint/), the open source identity governance and administration
platform by Evolveum.

It covers every operation that the REST controllers of midPoint 4.11 define: 405 requests, each with
a description, a sample body and a test of the status code. midPoint has no OpenAPI description to
import, so the collection is built from the source code of the controllers and then run against
midPoint 4.11.2; [what that run covered](#what-has-been-tested) is at the end.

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
  Their *Search* remembers the first object found, so that *Get* has something to show. Shadows
  are read with `options=raw` or `noFetch`, so the folder does not contact your resources.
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

`tools/coverage.py` compares the collection with a list of the REST operations of midPoint, in both
directions: it prints the operations that no request uses and the requests that match no operation.
The list for 4.11 is in the repository, taken from the source code of the controllers;
`tools/operations-from-source.py` makes one from a checkout of another version. Use it after a
midPoint upgrade to see what was added or removed.

```bash
python3 tools/coverage.py tools/operations-4.11.json
```

midPoint is also meant to publish the list itself at `<baseUrl>/ws` (the request *Start here → List
of REST operations*), and the tool can read it with `--url <baseUrl> --user <name>`. On midPoint
4.11.2 that address answers `500`, see [below](#found-in-midpoint-on-the-way).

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
| Coverage against the controllers of midPoint 4.11 (`support-4.11`: `ModelRestController`, `ExtensionSchemaRestController`, `SmartIntegrationRestController`, `ConnectorDevelopmentRestController`, `ClusterRestController`, `RestApiIndex`) | All 94 operations under `/ws` have a request; no request is without an operation |
| Postman Collection Format v2.1.0 JSON schema | Valid |
| Newman 6.2.3 against `tools/stub-server.py`, `allowDangerous=false` | 325 requests sent, 80 skipped, 331 assertions, 0 failures; nothing left behind |
| The same with `allowDangerous=true` | 344 requests sent, 350 assertions, 0 failures; nothing left behind |
| `tools/browser-runner.js` against the same server | Sends the same 325 requests as Newman, 0 failures |
| **midPoint 4.11.2**, one node, PostgreSQL repository, one LDAP resource; whole collection through `tools/browser-runner.js` from a signed-in browser tab, as `administrator`, `allowDangerous=false` (2026-12-26) | **325 requests sent, 80 skipped, 331 assertions, 0 failures**; no `postman-...` object left behind |
| The folder *Any object type* on the same midPoint with `allowDangerous=true` | 10 requests sent, 0 failures; the role it created is deleted again |

The first run against the real midPoint failed in four requests, which the stand-in server could not
have found: the search and the list of shadows (they need `options=raw` or a resource in the
filter), the upsert of the sample resource (it answers `250`) and the list of REST operations (see
below). They are fixed, and the stand-in server now answers the same way as midPoint.

**What the run against midPoint did not send**, so what is still checked only against the source
code, the XSD schemas and the examples in the documentation:

- 33 requests that need an object that installation does not have, or a value you have to choose:
  a case with a work item, a certification campaign, a report output, a simulation result, role
  analysis objects, a schema object, an extension schema file, a report file on a node, and the
  objects of smart integration and of the connector generator. Smart integration needs an AI
  service and the connector generator needs the development tools to be switched on; with neither,
  only one request of each folder could be sent.
- 40 of the 47 guarded requests: work items, password reset, import from a resource, the log level
  in the system configuration, `notifyChange`, the cluster operations and the heap dump. The cluster
  operations are accepted only from another node; a user gets `403`, as the two cluster requests
  that were sent confirm.

If one of them is rejected by your midPoint, please open an issue.

## Found in midPoint on the way

`GET <baseUrl>/ws`, the list of REST operations, answers `500` on midPoint 4.11.2:

```
java.lang.NullPointerException: Cannot invoke
"org.springframework.web.servlet.mvc.condition.PatternsRequestCondition.getPatterns()" because the
return value of "org.springframework.web.servlet.mvc.method.RequestMappingInfo.getPatternsCondition()" is null
```

`RestApiIndex.OperationInfo.operationJsonStream()` reads `mappingInfo.getPatternsCondition()`, which
Spring MVC leaves `null` when it matches paths by parsed patterns (`PathPatternParser`); the
patterns are then in `getPathPatternsCondition()`. The same line is on the `master` branch (looked
at on 2026-12-26). The request *Start here → List of REST operations* accepts both answers, so it
will show when this is fixed.

## Licence

[MIT](LICENSE). Evolveum and anybody else may take the collection, the generator or any part of
them, with or without changes.

This project is not affiliated with or endorsed by Evolveum. midPoint is a trademark of Evolveum.
