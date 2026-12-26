#!/usr/bin/env python3
"""Generates midpoint.postman_collection.json: a Postman collection for the midPoint REST API.

The endpoint list is taken from the REST controllers of midPoint 4.11
(model/rest-impl: ModelRestController, ExtensionSchemaRestController, SmartIntegrationRestController,
ConnectorDevelopmentRestController, ClusterRestController, RestApiIndex) and from ObjectTypes.java,
which defines the REST name of every object type.

Usage:  python3 generate.py            # writes the collection and the environment next to this file
        python3 generate.py --list     # prints "METHOD path" for every request, one per line

No dependencies beyond the Python 3 standard library.
"""

import json
import pathlib
import sys

MIDPOINT_VERSION = "4.11"
COLLECTION_ID = "6d1f3c52-9a47-4c0e-8f0b-4e1b7a2d9c11"
REST = "/ws/rest"

# OIDs of initial objects that exist in every midPoint installation.
OID_ADMINISTRATOR = "00000000-0000-0000-0000-000000000002"
OID_SYSTEM_CONFIGURATION = "00000000-0000-0000-0000-000000000001"
OID_DEFAULT_PASSWORD_POLICY = "00000000-0000-0000-0000-000000000003"
OID_SUPERUSER_ROLE = "00000000-0000-0000-0000-000000000004"


# --------------------------------------------------------------------------------------------
# Building blocks
# --------------------------------------------------------------------------------------------

def lines(text):
    """Turns a script given as one string into the list of lines Postman stores."""
    return text.strip("\n").split("\n")


def url(path, query=()):
    """Postman URL object. `query` is a list of (key, value, description, enabled)."""
    enabled = [(k, v) for k, v, _d, on in query if on]
    raw = "{{baseUrl}}" + path
    if enabled:
        raw += "?" + "&".join(f"{k}={v}" for k, v in enabled)
    segments = [segment for segment in path.split("/") if segment]
    if path.endswith("/"):
        segments.append("")  # Postman writes a trailing slash as an empty last segment
    result = {"raw": raw, "host": ["{{baseUrl}}"], "path": segments}
    if query:
        result["query"] = [
            {"key": k, "value": v, "description": d, **({} if on else {"disabled": True})}
            for k, v, d, on in query
        ]
    return result


def status_test(expect):
    codes = sorted(expect)
    label = " or ".join(str(code) for code in codes)
    return (
        f'pm.test("Status is {label}", function () {{\n'
        f"    pm.expect(pm.response.code).to.be.oneOf({json.dumps(codes)});\n"
        f"}});"
    )


DANGEROUS_GUARD = """
// Safety latch: this request changes or stops something the collection did not create.
// It is skipped unless the variable allowDangerous is set to "true".
if (String(pm.variables.get("allowDangerous")) !== "true") {
    console.log("Skipped " + pm.info.requestName + ": set allowDangerous to true to send it.");
    if (pm.execution && pm.execution.skipRequest) {
        pm.execution.skipRequest();
    } else {
        throw new Error("Skipped: allowDangerous is not true");
    }
}
"""

DANGEROUS_NOTE = (
    "\n\n**Guarded.** This request changes or stops something the collection did not create, "
    "so it is skipped unless the variable `allowDangerous` is `true`."
)


def request(name, method, path, *, description="", expect=(200,), query=(), body=None, text_body=None,
            content_type="application/json", accept="application/json", headers=(), tests="",
            dangerous=False, noauth=False):
    """One Postman request with a status check and optional extra test code."""
    header = []
    if accept:
        header.append({"key": "Accept", "value": accept})
    if body is not None or text_body is not None:
        header.append({"key": "Content-Type", "value": content_type})
    for key, value, note, enabled in headers:
        header.append({"key": key, "value": value, "description": note,
                       **({} if enabled else {"disabled": True})})

    postman_request = {
        "method": method,
        "header": header,
        "url": url(path, query),
        "description": description + (DANGEROUS_NOTE if dangerous else ""),
    }
    if body is not None:
        postman_request["body"] = {
            "mode": "raw",
            "raw": json.dumps(body, indent=2, ensure_ascii=False),
            "options": {"raw": {"language": "json"}},
        }
    elif text_body is not None:
        postman_request["body"] = {"mode": "raw", "raw": text_body.strip("\n")}
        if content_type == "application/json":
            postman_request["body"]["options"] = {"raw": {"language": "json"}}
    if noauth:
        postman_request["auth"] = {"type": "noauth"}

    test_script = status_test(expect)
    if tests:
        test_script += "\n" + tests.strip("\n")
    events = []
    if dangerous:
        events.append({"listen": "prerequest",
                       "script": {"type": "text/javascript", "exec": lines(DANGEROUS_GUARD)}})
    events.append({"listen": "test", "script": {"type": "text/javascript", "exec": lines(test_script)}})
    return {"name": name, "event": events, "request": postman_request, "response": []}


def folder(name, description, items):
    return {"name": name, "description": description, "item": items}


def save_oid_from_location(variable):
    """After a create: remember the OID of the new object, or forget a stale one if the create failed."""
    return f"""
var location = pm.response.headers.get("Location");
if (location && (pm.response.code === 201 || pm.response.code === 202)) {{
    pm.collectionVariables.set("{variable}", location.split("/").pop());
}} else {{
    // The create failed: make sure the next requests do not touch some other object.
    pm.collectionVariables.set("{variable}", "");
}}
"""


def save_first_oid(variable):
    """After a search: remember the first object found, if nothing is remembered yet."""
    return f"""
if (pm.response.code === 200 && !pm.collectionVariables.get("{variable}")) {{
    var found = (pm.response.json().object || {{}}).object;
    if (found && !Array.isArray(found)) {{ found = [found]; }}
    if (found && found.length) {{ pm.collectionVariables.set("{variable}", found[0].oid); }}
}}
"""


def save_first_resource(variable):
    """After a search of shadows: remember the resource of the first shadow found, if nothing is remembered yet."""
    return f"""
if (pm.response.code === 200 && !pm.collectionVariables.get("{variable}")) {{
    var shadows = (pm.response.json().object || {{}}).object;
    if (shadows && !Array.isArray(shadows)) {{ shadows = [shadows]; }}
    if (shadows && shadows.length && shadows[0].resourceRef) {{
        pm.collectionVariables.set("{variable}", shadows[0].resourceRef.oid);
    }}
}}
"""


def forget(variable):
    return f"""
if (pm.response.code === 204) {{ pm.collectionVariables.set("{variable}", ""); }}
"""


def delta(path, value, modification="replace"):
    """Body of the modify operation: one item delta."""
    return {"objectModification": {"itemDelta": [
        {"modificationType": modification, "path": path, "value": value}]}}


GET_QUERY = [
    ("options", "raw", "Return the object as stored, without applying definitions, templates or resource data. "
                       "Other values: noFetch, noDiscovery, resolveNames, distinct. Repeat the parameter to combine.", False),
    ("include", "jpegPhoto", "Path of an item to return even though it is not returned by default.", False),
    ("exclude", "metadata", "Path of an item to leave out of the response. Repeat the parameter for more paths.", False),
    ("resolveNames", "assignment/targetRef", "Path of a reference whose target name should be filled in.", False),
]

MODIFY_QUERY = [
    ("options", "raw", "Model execute option. Values: raw, reconcile, force, pushChanges, noCrypt, overwrite, isImport, "
                       "executeImmediatelyAfterApproval, limitPropagation, reevaluateSearchFilters. "
                       "Repeat the parameter to combine.", False),
]

SEARCH_QUERY = GET_QUERY + [
    ("returnTotalCount", "true", "Adds the header X-Total-Count with the number of all matching objects, ignoring paging.", False),
]


# --------------------------------------------------------------------------------------------
# Object types
# --------------------------------------------------------------------------------------------

def sample(element, extra):
    """Minimal object the collection creates; the name carries the run id so that runs do not collide."""
    data = {"name": f"postman-{element}-{{{{runId}}}}"}
    data.update(extra)
    return data


# (REST name, JSON element, singular, plural, sample fields or None, note)
# Types with sample fields get the full create/read/update/delete set.
CRUD_TYPES = [
    ("users", "user", "user", "users",
     {"givenName": "Postman", "familyName": "Test", "fullName": "Postman Test",
      "emailAddress": "postman-{{runId}}@example.com", "description": "Created by the midPoint Postman collection"},
     "People and other user accounts of midPoint itself."),
    ("roles", "role", "role", "roles",
     {"description": "Created by the midPoint Postman collection"},
     "Roles: sets of privileges, accounts and entitlements that can be assigned."),
    ("orgs", "org", "organization", "organizations",
     {"displayName": "Postman test organization", "description": "Created by the midPoint Postman collection"},
     "Organizational units, projects, teams and other nodes of organizational structures."),
    ("services", "service", "service", "services",
     {"description": "Created by the midPoint Postman collection"},
     "Services: applications, devices, APIs and similar non-human identities."),
    ("applications", "application", "application", "applications",
     {"description": "Created by the midPoint Postman collection"},
     "Applications (a separate object type since midPoint 4.11)."),
    ("archetypes", "archetype", "archetype", "archetypes",
     {"description": "Created by the midPoint Postman collection",
      "archetypePolicy": {"display": {"label": "Postman test archetype"}}},
     "Archetypes: named subtypes of objects with their own look, behaviour and policies."),
    ("policies", "policy", "policy", "policies",
     {"description": "Created by the midPoint Postman collection"},
     "Policies: classifications, clearances and other policy objects."),
    ("marks", "mark", "mark", "marks",
     {"description": "Created by the midPoint Postman collection"},
     "Marks: labels put on objects and events, for example by simulations or shadow policies."),
    ("genericObjects", "genericObject", "generic object", "generic objects",
     {"description": "Created by the midPoint Postman collection"},
     "Generic objects: free-form objects for data that fits no other type."),
    ("valuePolicies", "valuePolicy", "value policy", "value policies",
     {"description": "Created by the midPoint Postman collection",
      "stringPolicy": {"limitations": {"minLength": 10, "maxLength": 64}}},
     "Value policies: rules for generating and validating values, most often passwords."),
    ("securityPolicies", "securityPolicy", "security policy", "security policies",
     {"description": "Created by the midPoint Postman collection"},
     "Security policies: authentication, credentials and related settings."),
    ("objectTemplates", "objectTemplate", "object template", "object templates",
     {"description": "Created by the midPoint Postman collection"},
     "Object templates: mappings and rules applied to focal objects."),
    ("objectCollections", "objectCollection", "object collection", "object collections",
     {"description": "Created by the midPoint Postman collection", "type": "UserType"},
     "Object collections: saved searches used in views, dashboards and reports."),
    ("lookupTables", "lookupTable", "lookup table", "lookup tables",
     {"description": "Created by the midPoint Postman collection",
      "row": [{"key": "sk", "label": "Slovakia"}, {"key": "cz", "label": "Czechia"}]},
     "Lookup tables: key and label pairs offered as values of properties."),
    ("forms", "form", "form", "forms",
     {"description": "Created by the midPoint Postman collection",
      "formDefinition": {"display": {"label": "Postman test form"}}},
     "Custom forms."),
    ("sequences", "sequence", "sequence", "sequences",
     {"description": "Created by the midPoint Postman collection", "counter": 1, "maxUnusedValues": 10},
     "Sequences: generators of unique numbers."),
    ("functionLibraries", "functionLibrary", "function library", "function libraries",
     {"description": "Created by the midPoint Postman collection"},
     "Function libraries: reusable expression functions."),
    ("dashboards", "dashboard", "dashboard", "dashboards",
     {"description": "Created by the midPoint Postman collection", "display": {"label": "Postman test dashboard"}},
     "Dashboards."),
    ("messageTemplates", "messageTemplate", "message template", "message templates",
     {"description": "Created by the midPoint Postman collection"},
     "Message templates for notifications."),
    ("reports", "report", "report", "reports",
     {"description": "Created by the midPoint Postman collection"},
     "Report definitions."),
    ("connectorHosts", "connectorHost", "connector host", "connector hosts",
     {"description": "Created by the midPoint Postman collection", "hostname": "connector-host.example.com", "port": "8759"},
     "Remote connector servers."),
    ("accessCertificationDefinitions", "accessCertificationDefinition", "certification definition", "certification definitions",
     {"description": "Created by the midPoint Postman collection",
      "handlerUri": "http://midpoint.evolveum.com/xml/ns/public/certification/handlers-3#direct-assignment"},
     "Definitions of access certification campaigns."),
]

# Types the collection only reads: they are created by midPoint itself or need a working resource.
READ_TYPES = [
    ("shadows", "shadow", "shadow", "shadows",
     "Shadows: midPoint's records of accounts, groups and other objects on resources."),
    ("connectors", "connector", "connector", "connectors",
     "Connectors discovered on this node and on connector hosts."),
    ("nodes", "node", "node", "nodes", "Nodes of the midPoint cluster."),
    ("cases", "case", "case", "cases", "Cases: approvals, manual provisioning and correlation cases."),
    ("accessCertificationCampaigns", "accessCertificationCampaign", "certification campaign", "certification campaigns",
     "Running and closed access certification campaigns."),
    ("reportData", "reportData", "report output", "report outputs", "Outputs of finished reports."),
    ("simulationResults", "simulationResult", "simulation result", "simulation results", "Results of simulations."),
    ("roleAnalysisSession", "roleAnalysisSession", "role analysis session", "role analysis sessions",
     "Role mining sessions. Note the singular REST name."),
    ("roleAnalysisCluster", "roleAnalysisCluster", "role analysis cluster", "role analysis clusters",
     "Role mining clusters. Note the singular REST name."),
    ("roleAnalysisOutlier", "roleAnalysisOutlier", "role analysis outlier", "role analysis outliers",
     "Outliers found by role mining. Note the singular REST name."),
    ("schemas", "schema", "schema object", "schema objects",
     "Extension schemas stored in the repository. For the XSD files see the folder Extension schema files."),
    ("connectorDevelopments", "connectorDevelopment", "connector development", "connector developments",
     "Connector development projects of the connector generator (midPoint 4.11)."),
    ("smartIntegrationArtifacts", "smartIntegrationArtifact", "smart integration artifact", "smart integration artifacts",
     "Artifacts stored by smart integration (midPoint 4.11)."),
    ("allowedConnectorsList", "allowedConnectorsList", "allowed connectors list", "allowed connectors lists",
     "Lists of connectors that may be used. Note the singular REST name."),
]

# Abstract supertypes: useful for searching across several concrete types.
ABSTRACT_TYPES = [
    ("objects", "object", "Any object (ObjectType)."),
    ("assignmentHolders", "assignment holder", "Anything that can have assignments (AssignmentHolderType)."),
    ("focus", "focus object", "Users, roles, orgs, services and other focal objects (FocusType). Note the singular REST name."),
    ("abstractRoles", "abstract role", "Roles, orgs, services, archetypes and other assignable objects (AbstractRoleType)."),
    ("projectionHolders", "projection holder", "Objects that can have projections (ProjectionHolderType)."),
]


def oid_variable(element):
    return element + "Oid"


def create_request(rest, element, label, body, *, expect=(201,), extra_description=""):
    variable = oid_variable(element)
    return request(
        f"Create {label}", "POST", f"{REST}/{rest}",
        description=(
            f"Creates a new {label}. midPoint answers `{expect[0]}` with an empty body and the header `Location` "
            f"pointing to the new object. The test script stores its OID in the collection variable `{variable}`, "
            f"which the following requests use." + extra_description),
        expect=expect, query=MODIFY_QUERY, body={element: body}, tests=save_oid_from_location(variable))


def read_requests(rest, element, label, plural, *, autofill):
    variable = oid_variable(element)
    search_tests = save_first_oid(variable) if autofill else ""
    autofill_note = (
        f" If the variable `{variable}` is empty, the test script stores the OID of the first object found in it, "
        f"so that the request Get {label} has something to read." if autofill else "")
    return [
        request(
            f"Search {plural}", "POST", f"{REST}/{rest}/search",
            description=(
                f"Searches {plural}. The body is a query: an optional `filter` (structured, or `text` in midPoint "
                f"Query Language) and optional `paging` (`orderBy`, `orderDirection`, `offset`, `maxSize`). "
                f"The result is in `object.object`; the key is missing when nothing matches." + autofill_note),
            query=SEARCH_QUERY, body={"query": {"paging": {"orderBy": "name", "offset": 0, "maxSize": 10}}},
            tests=search_tests),
        request(
            f"List all {plural}", "GET", f"{REST}/{rest}",
            description=(
                f"Returns **all** {plural} at once, without paging. Fine on a small system; on a large one "
                f"use Search {plural} with `paging` instead."),
            query=GET_QUERY),
        request(
            f"Get {label}", "GET", f"{REST}/{rest}/{{{{{variable}}}}}",
            description=f"Returns one {label} by OID. `404` when it does not exist.",
            query=GET_QUERY),
    ]


def write_requests(rest, element, label, body, *, put_expect=(201,), upsert_expect=(200, 201), upsert_note=""):
    variable = oid_variable(element)
    replaced = dict(body, oid=f"{{{{{variable}}}}}", description="Replaced by the midPoint Postman collection (PUT)")
    upserted = dict(body, oid=f"{{{{{variable}}}}}", description="Updated by the midPoint Postman collection (upsert)")
    path = f"{REST}/{rest}/{{{{{variable}}}}}"
    return [
        request(
            f"Modify {label} (PATCH)", "PATCH", path,
            description=(
                f"Changes the {label} by a list of item deltas. Each delta has a `modificationType` (`add`, `replace` "
                f"or `delete`), a `path` and a `value`. Answers `204` with an empty body."),
            expect=(204,), query=MODIFY_QUERY,
            body=delta("description", "Modified by the midPoint Postman collection (PATCH)")),
        request(
            f"Modify {label} (POST)", "POST", path,
            description="The same operation as PATCH, for clients that cannot send PATCH.",
            expect=(204,), query=MODIFY_QUERY,
            body=delta("description", "Modified by the midPoint Postman collection (POST)")),
        request(
            f"Replace {label} (PUT)", "PUT", path,
            description=(
                f"Stores the whole {label} from the body and overwrites the existing one (the option `overwrite` is "
                f"always on). The OID is taken from the body, the one in the URL is ignored. Items that are not in "
                f"the body are lost."),
            expect=put_expect, query=MODIFY_QUERY, body={element: replaced}),
        request(
            f"Upsert {label}", "PUT", f"{REST}/upsert/{rest}",
            description=(
                f"Creates the {label} when the OID in the body is missing or unknown (`201`), otherwise computes the "
                f"difference between the stored object and the body and applies it (`200`). The answer contains the "
                f"resulting object. Added in midPoint 4.11." + upsert_note),
            expect=upsert_expect, query=MODIFY_QUERY, body={element: upserted}),
    ]


def delete_request(rest, element, label):
    variable = oid_variable(element)
    return request(
        f"Delete {label}", "DELETE", f"{REST}/{rest}/{{{{{variable}}}}}",
        description=(
            f"Deletes the {label}. Answers `204`. The test script then empties the variable `{variable}`."),
        expect=(204,), query=[("options", "raw", "Model execute option, for example raw or force.", False)],
        tests=forget(variable))


# --------------------------------------------------------------------------------------------
# Folders with type specific requests
# --------------------------------------------------------------------------------------------

def user_extras():
    user = "{{userOid}}"
    return [
        request(
            "Search users: query language, total count", "POST", f"{REST}/users/search",
            description=(
                "The same search with a filter written in midPoint Query Language and with `returnTotalCount`. "
                "The header `X-Total-Count` gives the number of all matches regardless of paging. "
                "String comparison is case sensitive; use for example `name startsWith[polyStringNorm] \"post\"` "
                "to ignore case."),
            query=[("returnTotalCount", "true", "Adds the header X-Total-Count.", True),
                   ("exclude", "metadata", "Leave value metadata out of the answer.", True)],
            body={"query": {"filter": {"text": "name startsWith \"postman-\" and givenName = \"Postman\""},
                            "paging": {"orderBy": "name", "orderDirection": "ascending", "offset": 0, "maxSize": 5}}},
            tests="""
pm.test("Header X-Total-Count is present", function () {
    pm.expect(pm.response.headers.get("X-Total-Count")).to.be.a("string");
});
"""),
        request(
            "Search users: structured filter", "POST", f"{REST}/users/search",
            description=(
                "The same condition as a structured filter. Clauses can be combined with `and`, `or` and `not`; "
                "`matching` selects the matching rule (`polyStringNorm` ignores case and diacritics in names)."),
            body={"query": {"filter": {"and": {
                "substring": {"path": "name", "value": "postman-", "anchorStart": True, "matching": "polyStringNorm"},
                "equal": {"path": "givenName", "value": "Postman"}}},
                "paging": {"maxSize": 5}}}),
        request(
            "Get user: raw, without metadata", "GET", f"{REST}/users/{user}",
            description="Get with options: the object as stored in the repository, with value metadata left out.",
            query=[("options", "raw", "Return the object as stored.", True),
                   ("exclude", "metadata", "Leave value metadata out.", True)]),
        request(
            "Disable user", "PATCH", f"{REST}/users/{user}", expect=(204,),
            description="Sets the administrative status to `disabled`. Accounts on resources follow through the usual mappings.",
            body=delta("activation/administrativeStatus", "disabled")),
        request(
            "Enable user", "PATCH", f"{REST}/users/{user}", expect=(204,),
            description="Sets the administrative status back to `enabled`.",
            body=delta("activation/administrativeStatus", "enabled")),
        request(
            "Recompute user (empty delta, reconcile)", "PATCH", f"{REST}/users/{user}", expect=(204,),
            description="An empty modification with the option `reconcile` makes midPoint recompute the user and reconcile the accounts.",
            query=[("options", "reconcile", "Reconcile the projections of the user.", True)],
            body={"objectModification": {}}),
        request(
            "Get credentials policy for user", "GET", f"{REST}/users/{user}/policy",
            description="Returns the credentials policy that applies to this user (from the security policy that is effective for the user)."),
        request(
            "Generate value for user item", "POST", f"{REST}/users/{user}/generate",
            description=(
                "Generates a value for an item of the user according to the value policy that applies to it; here a "
                "password. With `execute: false` the value is only returned, with `true` it is also stored in the user."),
            body={"policyItemsDefinition": {"policyItemDefinition": [
                {"target": {"path": "credentials/password/value"}, "execute": False}]}}),
        request(
            "Validate value for user item", "POST", f"{REST}/users/{user}/validate",
            description=(
                "Checks a value against the policy that applies to an item of the user; here a password candidate. "
                "`200` when the value is acceptable, `409` with the reasons when it is not."),
            expect=(200, 409),
            body={"policyItemsDefinition": {"policyItemDefinition": [
                {"target": {"path": "credentials/password/value"}, "value": "{{sampleValue}}"}]}}),
        request(
            "Compare user with the stored one", "POST", f"{REST}/rpc/compare",
            description=(
                "Compares the object in the body with the object of the same OID in midPoint and returns the "
                "differences as deltas. Nothing is changed. Works for any object type."),
            query=[("compareOptions", "computeCurrentToProvided", "Return the delta from the stored object to the provided one.", True),
                   ("compareOptions", "ignoreOperationalItems", "Do not report operational items such as metadata.", True),
                   ("compareOptions", "computeProvidedToCurrent", "Return the opposite delta too.", False),
                   ("compareOptions", "returnNormalized", "Return the provided object after normalization.", False),
                   ("compareOptions", "returnCurrent", "Return the stored object.", False),
                   ("readOptions", "raw", "How to read the stored object: raw, noFetch, ...", False),
                   ("ignoreItems", "description", "Path of an item to ignore. Repeat for more paths.", False)],
            body={"user": {"oid": user, "name": "postman-user-{{runId}}", "givenName": "Postman",
                           "familyName": "Test", "fullName": "Postman Compared"}}),
        request(
            "Run a bulk action on user", "POST", f"{REST}/rpc/executeScript",
            description=(
                "Runs a bulk action (midPoint scripting) and waits for it. This one takes the user as input and "
                "recomputes it. The answer contains the console output and the data output of the action."),
            body={"@ns": "http://midpoint.evolveum.com/xml/ns/public/model/scripting-3",
                  "executeScript": {
                      "pipeline": [{"@element": "action", "type": "resolve"},
                                   {"@element": "action", "type": "recompute"}],
                      "input": {"value": [{"@type": "c:ObjectReferenceType", "oid": user, "type": "UserType"}]},
                      "options": {"continueOnAnyError": True}}}),
        request(
            "Run a bulk action on user in a task", "POST", f"{REST}/rpc/executeScript",
            description=(
                "The same bulk action with `asynchronous=true`: midPoint creates a task and answers `201` with the "
                "header `Location` of the task. The test script stores its OID in `scriptTaskOid`."),
            expect=(201,),
            query=[("asynchronous", "true", "Run in a task instead of waiting for the result.", True)],
            body={"@ns": "http://midpoint.evolveum.com/xml/ns/public/model/scripting-3",
                  "executeScript": {
                      "pipeline": [{"@element": "action", "type": "resolve"},
                                   {"@element": "action", "type": "recompute"}],
                      "input": {"value": [{"@type": "c:ObjectReferenceType", "oid": user, "type": "UserType"}]}}},
            tests=save_oid_from_location("scriptTaskOid")),
        request(
            "Delete the bulk action task", "DELETE", f"{REST}/tasks/{{{{scriptTaskOid}}}}", expect=(204,),
            description="Cleans up the task created by the previous request.",
            tests=forget("scriptTaskOid")),
        request(
            "Reset password of user", "POST", f"{REST}/users/{user}/credential",
            description=(
                "Sets a new password for the user through the credentials reset mechanism. It needs a "
                "`credentialsReset` section in the security policy; without it midPoint refuses the request. "
                "Put the new password in the variable `newPassword`."),
            body={"executeCredentialResetRequest": {"resetMethod": "passwordReset", "userEntry": "{{newPassword}}"}},
            dangerous=True),
    ]


TASK_BODY = {
    "description": "Created by the midPoint Postman collection. Does nothing; scheduled for the year 2099 so that it never starts by itself.",
    "ownerRef": {"oid": OID_ADMINISTRATOR, "type": "UserType"},
    "executionState": "runnable",
    "schedulingState": "ready",
    "schedule": {"cronLikePattern": "0 0 0 1 1 ? 2099"},
    "activity": {"work": {"noOp": {"steps": 1, "delay": 0}}},
}


def task_folder():
    task = "{{taskOid}}"
    body = sample("task", TASK_BODY)
    items = [
        create_request("tasks", "task", "task", body, expect=(202,),
                       extra_description=" For tasks the status is `202 Accepted`, not `201`."),
        *read_requests("tasks", "task", "task", "tasks", autofill=False),
        request(
            "Run task now", "POST", f"{REST}/tasks/{task}/run", expect=(204,),
            description="Schedules the task to run immediately, regardless of its schedule. Works for runnable and closed tasks."),
        request(
            "Suspend task", "POST", f"{REST}/tasks/{task}/suspend", expect=(204,),
            description="Suspends the task; a running task is asked to stop and midPoint waits up to two seconds for it."),
        request(
            "Resume task", "POST", f"{REST}/tasks/{task}/resume", expect=(202,),
            description="Resumes a suspended task. Answers `202 Accepted`."),
        request(
            "Thread dump of task", "GET", f"{REST}/tasks/{task}/threads", accept="text/plain",
            description="Stack traces of the threads that currently work on the task, as plain text. Empty when the task is not running."),
        *write_requests("tasks", "task", "task", body, put_expect=(202,)),
        delete_request("tasks", "task", "task"),
    ]
    return folder("Tasks", "Server tasks: `tasks`. Creating a task answers `202`; deleting one suspends it first.", items)


RESOURCE_BODY = {
    "description": "Created by the midPoint Postman collection. Points to a CSV file that does not exist.",
    "connectorRef": {"oid": "{{csvConnectorOid}}", "type": "ConnectorType"},
    "connectorConfiguration": {
        "@ns": "http://midpoint.evolveum.com/xml/ns/public/connector/icf-1/connector-schema-3",
        "configurationProperties": {
            "@ns": "http://midpoint.evolveum.com/xml/ns/public/connector/icf-1/bundle/com.evolveum.polygon.connector-csv/com.evolveum.polygon.connector.csv.CsvConnector",
            "filePath": "/tmp/postman-{{runId}}.csv",
            "uniqueAttribute": "id",
        },
    },
}


def resource_folder():
    resource = "{{resourceOid}}"
    body = sample("resource", RESOURCE_BODY)
    search, list_all, _get = read_requests("resources", "resource", "resource", "resources", autofill=False)
    items = [
        request(
            "Find the CSV connector", "POST", f"{REST}/connectors/search",
            description=(
                "A resource needs a connector. This request looks up the bundled CSV connector and stores its OID in "
                "`csvConnectorOid` for the request Create resource."),
            body={"query": {"filter": {"text": "connectorType = \"com.evolveum.polygon.connector.csv.CsvConnector\""},
                            "paging": {"maxSize": 1}}},
            tests=save_first_oid("csvConnectorOid")),
        search, list_all,
        create_request("resources", "resource", "resource", body,
                       extra_description=(" The sample is a CSV resource whose file does not exist: enough to try "
                                          "the API, not enough to provision anything.")),
        request(
            "Get resource", "GET", f"{REST}/resources/{resource}",
            description=(
                "Returns one resource by OID. Reading a resource normally makes midPoint contact the target system "
                "to complete the schema and capabilities; `options=noFetch` returns what is stored and never "
                "touches the target system. It is switched on here because the sample resource cannot connect."),
            query=[("options", "noFetch", "Do not contact the target system.", True), *GET_QUERY[1:]]),
        request(
            "Test resource", "POST", f"{REST}/resources/{resource}/test", expect=(200, 240, 250),
            description=(
                "Runs the connection test, the same as the button in the GUI. A failed test is not an HTTP error: "
                "the outcome is in `status` and `partialResults` of the body. The sample resource fails, as its "
                "file does not exist."),
            ),
        *write_requests(
            "resources", "resource", "resource", body, upsert_expect=(200, 201, 250),
            upsert_note=(" For the sample resource midPoint answers `250` (partial error): the change is stored, "
                         "but the schema cannot be completed, because the CSV file does not exist.")),
        delete_request("resources", "resource", "resource"),
        request(
            "Import from resource", "POST", f"{REST}/resources/{{{{importResourceOid}}}}/import/{{{{importObjectClass}}}}",
            description=(
                "Starts an import task for all objects of an object class of a resource: new accounts are processed "
                "by the synchronization rules of the resource, which may create users. Answers `303` with the header "
                "`Location` of the task; Postman follows it and shows the task. Set `importResourceOid` and "
                "`importObjectClass` (for example `inetOrgPerson` or `AccountObjectClass`) first."),
            expect=(200, 303), dangerous=True),
    ]
    return folder(
        "Resources",
        "Resources: `resources`. Besides the common operations there are the connection test and the import of an object class.",
        items)


def shadow_folder():
    shadow = "{{shadowOid}}"
    raw = ("options", "raw", "Read the shadows from the repository, as they are stored.", True)
    items = [
        request(
            "Search shadows", "POST", f"{REST}/shadows/search",
            description=(
                "Searches shadows in the repository. `options=raw` is switched on on purpose: without `raw` a "
                "search of shadows must name a resource (`resourceRef`) and an object class or kind in the filter, "
                "otherwise midPoint answers `500` with *Resource not defined in a search query*. "
                "If the variables `shadowOid` and `shadowResourceOid` are empty, the test script stores the first "
                "shadow found and its resource in them for the requests below."),
            query=[raw, *SEARCH_QUERY[1:]],
            body={"query": {"paging": {"orderBy": "name", "offset": 0, "maxSize": 10}}},
            tests=save_first_oid("shadowOid") + save_first_resource("shadowResourceOid")),
        request(
            "List all shadows", "GET", f"{REST}/shadows",
            description=(
                "Returns **all** shadows at once, without paging; on a system with many accounts use Search shadows "
                "with `paging` instead. Needs `options=raw` for the same reason as the search."),
            query=[raw, *GET_QUERY[1:]]),
        request(
            "Get shadow", "GET", f"{REST}/shadows/{shadow}",
            description=(
                "Returns one shadow by OID. With `options=noFetch` (switched on here) the answer is what midPoint "
                "has stored. Switch the option off to make midPoint read the object from the resource and return "
                "its current attributes; that fails when the resource cannot be reached."),
            query=[("options", "noFetch", "Do not contact the resource.", True), *GET_QUERY[1:]]),
        request(
            "Search shadows: accounts of a resource", "POST", f"{REST}/shadows/search",
            description=(
                "The filter names a resource and a kind, so `raw` is not needed. With `options=noFetch` only the "
                "repository is searched; switch it off to make midPoint read the accounts from the resource. "
                "The resource is taken from `shadowResourceOid`, which Search shadows fills in."),
            query=[("options", "noFetch", "Do not contact the resource.", True)],
            body={"query": {"filter": {"text": "resourceRef matches (oid = \"{{shadowResourceOid}}\") and kind = \"account\""},
                            "paging": {"maxSize": 10}}}),
        request(
            "Get owner of shadow", "GET", f"{REST}/shadows/{shadow}/owner", expect=(200, 404),
            description="Returns the user (or other focus) the shadow is linked to. `404` when the shadow has no owner."),
        request(
            "Import shadow", "POST", f"{REST}/shadows/{shadow}/import",
            description=(
                "Runs the synchronization of one shadow as if it had just been found on the resource; depending on "
                "the synchronization rules this may create or change a user."),
            dangerous=True),
    ]
    return folder(
        "Shadows",
        "Shadows: `shadows`. They are created by midPoint when it reads or provisions resource objects, so this folder only reads them.",
        items)


def case_folder():
    case = "{{caseOid}}"
    work_item = f"{REST}/cases/{case}/workItems/{{{{workItemId}}}}"
    items = read_requests("cases", "case", "case", "cases", autofill=True) + [
        request(
            "Search cases: open, with work items", "POST", f"{REST}/cases/search",
            description="Open cases. The work items are in `workItem`; each has an `@id` that the work item requests below need.",
            body={"query": {"filter": {"text": "state = \"open\""}, "paging": {"maxSize": 10}}}),
        request(
            "Complete work item", "POST", f"{work_item}/complete", expect=(204,),
            description=(
                "Completes a work item, for example approves or rejects a request. `outcome` is a URI; for approvals "
                "`http://midpoint.evolveum.com/xml/ns/public/model/approval/outcome#approve` or `...#reject`. "
                "Set `caseOid` and `workItemId`."),
            body={"output": {"@type": "c:AbstractWorkItemOutputType",
                             "outcome": "http://midpoint.evolveum.com/xml/ns/public/model/approval/outcome#approve",
                             "comment": "Approved through the REST API"}},
            dangerous=True),
        request(
            "Delegate work item", "POST", f"{work_item}/delegate", expect=(204,),
            description="Hands the work item over to somebody else. `method` is `replaceAssignees` or `addAssignees`.",
            body={"delegate": {
                "@type": "c:WorkItemDelegationRequestType",
                "delegate": [{"oid": "{{delegateOid}}", "type": "c:UserType"}],
                "method": "replaceAssignees", "comment": "Delegated through the REST API"}},
            dangerous=True),
        request(
            "Claim work item", "POST", f"{work_item}/claim", expect=(204,),
            description="Takes a work item that is offered to a group of candidates.", dangerous=True),
        request(
            "Release work item", "POST", f"{work_item}/release", expect=(204,),
            description="Returns a claimed work item to the candidates.", dangerous=True),
        request(
            "Cancel case", "POST", f"{REST}/cases/{case}/cancel", expect=(204,),
            description="Cancels an open case.", dangerous=True),
    ]
    return folder(
        "Cases",
        "Cases: `cases`, with the operations on work items. The work item requests are guarded, because they act on real approvals.",
        items)


def node_folder():
    items = read_requests("nodes", "node", "node", "nodes", autofill=True) + [
        request(
            "Get current node", "GET", f"{REST}/nodes/current",
            description="Returns the node that answers the request. In a cluster this depends on where the load balancer sends you.",
            query=GET_QUERY),
    ]
    return folder("Nodes", "Nodes of the cluster: `nodes`. Read only here.", items)


def system_configuration_folder():
    path = f"{REST}/systemConfigurations/{OID_SYSTEM_CONFIGURATION}"
    items = [
        request(
            "Get system configuration", "GET", path,
            description="The system configuration is a single object with a fixed OID.",
            query=GET_QUERY),
        request(
            "Search system configurations", "POST", f"{REST}/systemConfigurations/search",
            description="There is normally exactly one.",
            body={"query": {"paging": {"maxSize": 10}}}),
        request(
            "List all system configurations", "GET", f"{REST}/systemConfigurations",
            description="There is normally exactly one.", query=GET_QUERY),
        request(
            "Set log level of a package", "PATCH", path, expect=(204,),
            description=(
                "Adds a class logger to the logging configuration; it takes effect immediately, without a restart. "
                "Remove it again with the request below."),
            body=delta("logging/classLogger",
                       {"level": "DEBUG", "package": "com.evolveum.midpoint.provisioning"}, "add"),
            dangerous=True),
        request(
            "Remove log level of a package", "PATCH", path, expect=(204,),
            description="Removes the class logger added by the previous request.",
            body=delta("logging/classLogger",
                       {"level": "DEBUG", "package": "com.evolveum.midpoint.provisioning"}, "delete"),
            dangerous=True),
    ]
    return folder(
        "System configuration",
        "System configuration: `systemConfigurations`. Reading is safe; the two modifying examples are guarded.",
        items)


def object_folders():
    result = []
    for rest, element, label, plural, body, note in CRUD_TYPES:
        full_body = sample(element, body)
        items = [create_request(rest, element, label, full_body),
                 *read_requests(rest, element, label, plural, autofill=False)]
        if rest == "users":
            items += user_extras()[:7]
        if rest == "lookupTables":
            items.append(request(
                "Get lookup table with rows", "GET", f"{REST}/lookupTables/{{{{lookupTableOid}}}}",
                description=(
                    "By default the rows of a lookup table come back empty and marked `\"@incomplete\": true`. "
                    "`include=row` returns them. The same parameter works for search."),
                query=[("include", "row", "Return the rows of the table.", True)]))
        items += write_requests(rest, element, label, full_body)
        if rest == "users":
            items += user_extras()[7:]
        items.append(delete_request(rest, element, label))
        title = plural[0].upper() + plural[1:]
        result.append((title, folder(
            title,
            f"{note}\n\nREST name: `{rest}`. Run the folder top to bottom: it creates one {label}, works with it and deletes it again.",
            items)))

    for rest, element, label, plural, note in READ_TYPES:
        if rest in ("shadows", "cases", "nodes"):
            continue
        title = plural[0].upper() + plural[1:]
        result.append((title, folder(
            title,
            f"{note}\n\nREST name: `{rest}`. This folder only reads; to change or delete such an object use the folder Any object type.",
            read_requests(rest, element, label, plural, autofill=True))))

    result += [("Tasks", task_folder()), ("Resources", resource_folder()), ("Shadows", shadow_folder()),
               ("Cases", case_folder()), ("Nodes", node_folder()),
               ("System configuration", system_configuration_folder())]
    result.sort(key=lambda pair: pair[0].lower())
    return [item for _title, item in result]


def abstract_folder():
    items = []
    for rest, label, note in ABSTRACT_TYPES:
        items.append(request(
            f"Search {rest}", "POST", f"{REST}/{rest}/search",
            description=f"{note} Searches across all concrete types below it. Always use paging here.",
            query=SEARCH_QUERY,
            body={"query": {"filter": {"text": "name startsWith \"postman-\""},
                            "paging": {"orderBy": "name", "maxSize": 10}}}))
        sample_oid, sample_name = ((OID_SUPERUSER_ROLE, "the role Superuser") if rest == "abstractRoles"
                                   else (OID_ADMINISTRATOR, "the user administrator"))
        items.append(request(
            f"Get {label} by OID", "GET", f"{REST}/{rest}/{sample_oid}",
            description=f"{note} Reads an object without knowing its concrete type; the sample OID is {sample_name}.",
            query=GET_QUERY))
    return folder(
        "Abstract types",
        "Supertypes that several object types share. They are handy for searching and reading when the concrete type "
        "is not known. `objects` refuses modification and deletion (`405`).",
        items)


def any_type_folder():
    base = f"{REST}/{{{{type}}}}"
    one = f"{base}/{{{{oid}}}}"
    return folder(
        "Any object type",
        "Every operation of the object API with the type and the OID taken from the variables `type` (REST name, "
        "for example `users`, `shadows`, `tasks`) and `oid`. Use it for types that have a read only folder, or as a "
        "template. Everything that writes is guarded. The sample bodies are roles, to match the default `type`; "
        "change the root element together with the type.",
        [
            request("Search", "POST", f"{base}/search", query=SEARCH_QUERY,
                    description="POST /{type}/search",
                    body={"query": {"paging": {"offset": 0, "maxSize": 10}}}),
            request("List all", "GET", base, query=GET_QUERY, description="GET /{type}. Returns everything, without paging."),
            request("Get", "GET", one, query=GET_QUERY, description="GET /{type}/{oid}"),
            request("Create", "POST", base, expect=(201, 202), query=MODIFY_QUERY, dangerous=True,
                    description=(
                        "POST /{type}. The root element of the body must match the type: `user` for `users`, `role` "
                        "for `roles` and so on. The test script stores the OID of the new object in `oid`, so the "
                        "requests below work with it."),
                    body={"role": {"name": "postman-any-{{runId}}"}},
                    tests=save_oid_from_location("oid")),
            request("Modify (PATCH)", "PATCH", one, expect=(204,), query=MODIFY_QUERY, dangerous=True,
                    description="PATCH /{type}/{oid}",
                    body=delta("description", "Modified through the REST API")),
            request("Modify (POST)", "POST", one, expect=(204,), query=MODIFY_QUERY, dangerous=True,
                    description="POST /{type}/{oid}. Same as PATCH.",
                    body=delta("description", "Modified through the REST API")),
            request("Replace (PUT)", "PUT", one, expect=(201, 202), query=MODIFY_QUERY, dangerous=True,
                    description="PUT /{type}/{oid}. Overwrites the stored object with the body.",
                    body={"role": {"oid": "{{oid}}", "name": "postman-any-{{runId}}"}}),
            request("Upsert", "PUT", f"{REST}/upsert/{{{{type}}}}", expect=(200, 201), query=MODIFY_QUERY, dangerous=True,
                    description="PUT /upsert/{type}. Creates the object or applies the difference.",
                    body={"role": {"oid": "{{oid}}", "name": "postman-any-{{runId}}"}}),
            request("Generate value for item", "POST", f"{one}/generate", dangerous=True,
                    description="POST /{type}/{oid}/generate. With `execute: true` the generated value is stored in the object.",
                    body={"policyItemsDefinition": {"policyItemDefinition": [
                        {"target": {"path": "credentials/password/value"}, "execute": False}]}}),
            request("Validate value for item", "POST", f"{one}/validate", expect=(200, 409),
                    description="POST /{type}/{oid}/validate. Changes nothing.",
                    body={"policyItemsDefinition": {"policyItemDefinition": [
                        {"target": {"path": "credentials/password/value"}, "value": "{{sampleValue}}"}]}}),
            request("Delete", "DELETE", one, expect=(204,), dangerous=True,
                    query=[("options", "raw", "Model execute option, for example raw or force.", False)],
                    description="DELETE /{type}/{oid}. The test script then empties the variable `oid`.",
                    tests=forget("oid")),
        ])


# --------------------------------------------------------------------------------------------
# Other parts of the API
# --------------------------------------------------------------------------------------------

def start_folder():
    return folder(
        "Start here",
        "Requests that need no preparation. If Who am I answers `200`, the base URL and the credentials are right.",
        [
            request("Who am I", "GET", f"{REST}/self",
                    description=(
                        "Returns the user the request is authenticated as.\n\nThe disabled header `Switch-To-Principal` "
                        "shows impersonation: with the OID of another user in it, the request runs with the identity "
                        "and the authorizations of that user. The caller needs the authorization "
                        "`http://midpoint.evolveum.com/xml/ns/public/security/authorization-rest-3#proxy`."),
                    headers=[("Switch-To-Principal", "{{userOid}}", "OID of the user to impersonate.", False)],
                    tests="""
pm.test("Answer contains a user", function () {
    pm.expect(pm.response.json().user.name).to.be.a("string");
});
"""),
            request("Who am I (XML)", "GET", f"{REST}/self", accept="application/xml",
                    description="The API speaks XML, JSON and YAML. XML is what you get when you send no `Accept` header."),
            request("Who am I (YAML)", "GET", f"{REST}/self", accept="application/yaml",
                    description="The same in YAML. For request bodies use `Content-Type: application/yaml`."),
            request("List of REST operations", "GET", "/ws", expect=(200, 500),
                    description=(
                        "midPoint is meant to list its own REST operations here: URL pattern, HTTP methods and media "
                        "types. **midPoint 4.11.2 answers `500` instead**, with a `NullPointerException` from "
                        "`RestApiIndex`: the class reads `RequestMappingInfo.getPatternsCondition()`, which is "
                        "`null` when Spring MVC matches paths by parsed patterns. The test accepts both answers; the "
                        "operations of 4.11 are listed in `tools/operations-4.11.json` of the repository, taken "
                        "from the source code. The API is available under three equivalent prefixes: `/ws/rest`, "
                        "`/api/model` and `/rest/model` (and likewise `/ws/schema`, `/api/schema`, ...)."),
                    tests="""
pm.test("Answer is a list of operations, or the known error", function () {
    if (pm.response.code === 200) {
        pm.expect(pm.response.json()).to.be.an("array");
    } else {
        pm.expect(pm.response.text()).to.include("getPatternsCondition");
    }
});
"""),
            request("Health", "GET", "/actuator/health", noauth=True,
                    description="Liveness of midPoint. The only endpoint that needs no authentication."),
        ])


def rpc_folder():
    return folder(
        "Value generation and validation",
        "Operations that are not tied to one object. The remaining RPC operations, `rpc/compare` and "
        "`rpc/executeScript`, are shown in the folder Users, because they need an object to work on.",
        [
            request("Generate value", "POST", f"{REST}/rpc/generate",
                    description=(
                        "Generates a value according to a value policy. With an empty definition the default "
                        "password policy is used; `valuePolicyRef` selects another one."),
                    body={"policyItemsDefinition": {"policyItemDefinition": [{}]}}),
            request("Generate value by a chosen policy", "POST", f"{REST}/rpc/generate",
                    description="The same with an explicit value policy; the sample OID is the default password policy.",
                    body={"policyItemsDefinition": {"policyItemDefinition": [
                        {"valuePolicyRef": {"oid": OID_DEFAULT_PASSWORD_POLICY, "type": "ValuePolicyType"}}]}}),
            request("Validate value", "POST", f"{REST}/rpc/validate", expect=(200, 409),
                    description=(
                        "Checks a value against a value policy. `200` when it is acceptable, `409` with the reasons "
                        "when it is not. Put the value to check in the variable `sampleValue`."),
                    body={"policyItemsDefinition": {"policyItemDefinition": [
                        {"value": "{{sampleValue}}",
                         "valuePolicyRef": {"oid": OID_DEFAULT_PASSWORD_POLICY, "type": "ValuePolicyType"}}]}}),
        ])


def notify_folder():
    return folder(
        "Notify change",
        "Lets an external system tell midPoint that an object on a resource has changed, instead of waiting for "
        "live synchronization or reconciliation.",
        [
            request("Notify change of a resource object", "POST", f"{REST}/notifyChange",
                    description=(
                        "The body describes the change: the OID of the shadow and a delta, or the whole current "
                        "shadow in `currentShadow`. midPoint then runs synchronization for that object. "
                        "Set `shadowOid` first."),
                    body={"resourceObjectShadowChangeDescription": {
                        "oldShadowOid": "{{shadowOid}}",
                        "objectDelta": {
                            "@ns": "http://prism.evolveum.com/xml/ns/public/types-3",
                            "oid": "{{shadowOid}}", "changeType": "modify", "objectType": "ShadowType",
                            "itemDelta": {"modificationType": "replace", "path": "attributes/description",
                                          "value": "Changed outside of midPoint"}}}},
                    dangerous=True),
        ])


def diagnostics_folder():
    return folder(
        "Diagnostics",
        "Log file and thread dumps of the node that answers the request. All of them answer in plain text.",
        [
            request("Log file size", "GET", f"{REST}/log/size", accept="text/plain",
                    description="Size of the midPoint log file in bytes."),
            request("Log file content", "GET", f"{REST}/log", accept="text/plain",
                    description=(
                        "A part of the log file. A negative `fromPosition` counts from the end. The headers "
                        "`ReturnedDataPosition`, `ReturnedDataComplete` and `CurrentLogFileSize` tell where the "
                        "returned part lies, so a client can follow the log by asking again from the last position."),
                    query=[("fromPosition", "-20000", "Start position in bytes; negative means from the end.", True),
                           ("maxSize", "20000", "Maximum number of bytes to return.", True)]),
            request("Thread dump", "GET", f"{REST}/threads", accept="text/plain",
                    description="Stack traces of all threads of the JVM."),
            request("Thread dump of running tasks", "GET", f"{REST}/tasks/threads", accept="text/plain",
                    description="Stack traces of the threads that currently execute tasks."),
            request("REST layer configuration", "GET", "/ws/config", accept="application/json",
                    description=(
                        "A debugging aid of the REST layer itself: the Spring MVC configurers and message "
                        "converters that are in use. Rarely needed; listed because midPoint exposes it.")),
        ])


def schema_folder():
    return folder(
        "Extension schema files",
        "The XSD files with schema extensions loaded from the `schema` directory of midPoint home. "
        "Controller prefix `/ws/schema` (also `/api/schema`, `/rest/schema`).",
        [
            request("List schema files", "GET", "/ws/schema",
                    description=(
                        "Names, namespaces and prefixes of the extension schema files. The test script stores the "
                        "first file name in `schemaFileName`."),
                    tests="""
if (pm.response.code === 200 && !pm.collectionVariables.get("schemaFileName")) {
    var answer = pm.response.json();
    var files = (answer.object || answer).schema;
    if (files && !Array.isArray(files)) { files = [files]; }
    if (files && files.length) { pm.collectionVariables.set("schemaFileName", files[0].fileName); }
}
"""),
            request("Get schema file", "GET", "/ws/schema/{{schemaFileName}}", accept="text/plain",
                    description="Content of one XSD file. The name must end with `.xsd`."),
        ])


def smart_integration_folder():
    base = "/ws/smart-integration/rpc"
    resource_ref = {"oid": "{{importResourceOid}}", "type": "ResourceType"}
    object_type = {"kind": "account", "intent": "default"}

    def status(name, operation):
        return request(name, "GET", f"{base}/{operation}",
                       description="Status and, when finished, the result of the operation started by the submit request. "
                                   "`token` is the value the submit request returned.",
                       query=[("token", "{{smartToken}}", "Token returned by the submit request.", True)])

    def submit(name, operation, body, description):
        return request(name, "POST", f"{base}/{operation}", description=description, body=body, dangerous=True,
                       tests="""
if (pm.response.code === 200) { pm.collectionVariables.set("smartToken", pm.response.text().replace(/"/g, "")); }
""")

    return folder(
        "Smart integration",
        "Suggestions for resource configuration made with the help of an AI service (midPoint 4.11). "
        "Controller prefix `/ws/smart-integration`. The submit requests start a background operation and return a "
        "token; the status requests return its state and result. They need the smart integration service to be "
        "configured, and they are guarded. Set `importResourceOid` to the resource.",
        [
            request("AI service information", "GET", f"{base}/getAiInfo", expect=(200, 500, 502),
                    description="Provider, model and health of the configured AI service."),
            submit("Suggest object types", "suggestObjectTypesSubmitOperation",
                   {"objectTypesSuggestionWorkDefinition": {"resourceRef": resource_ref, "objectclass": "ri:inetOrgPerson"}},
                   "Suggests object types and their delineation for an object class of the resource."),
            status("Suggest object types: status", "suggestObjectTypesStatusInfo"),
            submit("Suggest correlation", "suggestCorrelationsSubmitOperation",
                   {"correlationSuggestionWorkDefinition": {"resourceRef": resource_ref, "objectType": object_type}},
                   "Suggests correlation rules for an object type of the resource."),
            status("Suggest correlation: status", "suggestCorrelationsStatusInfo"),
            submit("Suggest mappings", "suggestMappingsSubmitOperation",
                   {"mappingsSuggestionWorkDefinition": {"resourceRef": resource_ref, "objectType": object_type, "inbound": True}},
                   "Suggests inbound or outbound mappings for an object type of the resource."),
            status("Suggest mappings: status", "suggestMappingsStatusInfo"),
            submit("Suggest association types", "suggestAssociationTypeSubmitOperation",
                   {"associationSuggestionWorkDefinition": {"resourceRef": resource_ref}},
                   "Suggests association types between the object types of the resource."),
            status("Suggest association types: status", "suggestAssociationTypeStatusInfo"),
            request("Suggest focus type", "POST", f"{base}/suggestFocusTypeSubmitOperation",
                    description="Suggests the midPoint type (for example `UserType`) for an object type of the resource. "
                                "Unlike the others it answers directly.",
                    query=[("resourceOid", "{{importResourceOid}}", "OID of the resource.", True),
                           ("kind", "account", "Kind of the object type.", True),
                           ("intent", "default", "Intent of the object type.", True)],
                    dangerous=True),
            status("Suggest focus type: status", "suggestFocusTypeStatusInfo"),
        ])


def connector_generator_folder():
    base = "/ws/connector-generator/rpc"
    oid = ("oid", "{{connectorDevelopmentOid}}", "OID of the connector development object.", True)

    def submit(name, operation, description, extra=()):
        return request(name, "POST", f"{base}/{operation}", description=description,
                       query=[oid, *extra], dangerous=True,
                       tests="""
if (pm.response.code === 200) { pm.collectionVariables.set("generatorToken", pm.response.text().replace(/"/g, "")); }
""")

    def status(name, operation):
        return request(name, "GET", f"{base}/{operation}",
                       description="Status of the operation started by the matching submit request.",
                       query=[("token", "{{generatorToken}}", "Token returned by the submit request.", True)])

    object_class = ("objectClass", "{{generatorObjectClass}}", "Name of the object class.", True)
    retry = ("retry", "false", "Run again even if a result already exists.", True)
    return folder(
        "Connector generator",
        "The connector development tools of midPoint 4.11, which build a connector for an application step by step "
        "with the help of an AI service. Controller prefix `/ws/connector-generator`. The tools must be enabled, "
        "otherwise every request is refused. Submit requests return a token for the matching status request. "
        "All requests that start or change something are guarded.",
        [
            request("Start a new connector", "POST", f"{base}/startFromNew",
                    description="Creates a connector development object from basic information about the application.",
                    body={"applicationInfo": {"@type": "c:ConnDevApplicationInfoType",
                                              "integrationType": "rest", "deploymentType": "cloud"}},
                    dangerous=True),
            request("Start from an existing connector", "POST", f"{base}/startFromExisting",
                    description="Creates a connector development object for a connector that already exists.",
                    query=[("oid", "{{connectorOid}}", "OID of the connector.", True)], dangerous=True),
            request("Is the connector manifest based", "GET", f"{base}/isManifestBasedConnector",
                    description="Tells whether a connector can be developed further with these tools.",
                    query=[("oid", "{{connectorOid}}", "OID of the connector.", True)], expect=(200, 403)),
            request("Continue development", "GET", f"{base}/continueFrom",
                    description="Loads the state of a connector development.", query=[oid], expect=(200, 403)),
            submit("Create connector", "createConnectorSubmitOperation", "Creates the connector skeleton."),
            status("Create connector: status", "createConnectorStatus"),
            submit("Copy connector", "copyConnectorSubmitOperation", "Copies the connector for further development."),
            status("Copy connector: status", "copyConnectorStatus"),
            submit("Discover basic information", "discoverBasicInformationSubmitOperation",
                   "Finds basic facts about the application."),
            status("Discover basic information: status", "discoverBasicInformationStatusInfo"),
            submit("Discover documentation", "discoverDocumentationSubmitOperation",
                   "Looks for the API documentation of the application."),
            status("Discover documentation: status", "discoverDocumentationStatusInfo"),
            submit("Process documentation", "processDocumentationSubmitOperation",
                   "Processes the documentation that was found."),
            status("Process documentation: status", "processDocumentationStatusInfo"),
            submit("Discover connectivity endpoint", "discoverConnectivityEndpointSubmitOperation",
                   "Finds the endpoint used for the connection test."),
            status("Discover connectivity endpoint: status", "discoverConnectivityEndpointStatusInfo"),
            submit("Generate authentication script", "generateAuthenticationScriptSubmitOperation",
                   "Generates the authentication script.", [retry]),
            submit("Discover object classes", "discoverObjectClassSubmitOperation", "Finds the object classes of the application."),
            status("Discover object classes: status", "discoverObjectClassStatusInfo"),
            submit("Discover attributes of object class", "discoverObjectClassAttributesSubmitOperation",
                   "Finds the attributes of one object class.", [object_class]),
            status("Discover attributes of object class: status", "discoverObjectClassAttributesStatusInfo"),
            submit("Discover endpoints of object class", "discoverObjectClassEndpointsSubmitOperation",
                   "Finds the API endpoints of one object class.", [object_class]),
            status("Discover endpoints of object class: status", "discoverObjectClassEndpointsStatusInfo"),
            submit("Generate native schema", "generateNativeSchemaSubmitOperation",
                   "Generates the native schema of one object class.", [object_class, retry]),
            submit("Generate artifact", "generateArtifactSubmitOperation",
                   "Generates one artifact (script) of the connector.",
                   [("artifactType", "{{generatorArtifactType}}", "Type of the artifact, a value of ConnDevArtifactType.", True), retry]),
            status("Generate artifact: status", "generateArtifactStatusInfo"),
            submit("Refresh schema", "refreshSchemaSubmitOperation", "Reloads the schema of the connector under development."),
            status("Refresh schema: status", "refreshSchemaStatusInfo"),
            request("Download connector", "GET", f"{base}/downloadConnector", accept="*/*",
                    description="Downloads the generated connector as an archive.",
                    query=[("name", "{{generatorConnectorName}}", "Directory name of the connector.", True)],
                    expect=(200, 403, 500)),
        ])


def cluster_folder():
    base = "/ws/cluster"
    note = " Internal: accepted only from another node of the cluster; a user gets `403`."
    return folder(
        "Cluster (node to node)",
        "Operations the nodes of a midPoint cluster call on each other. Controller prefix `/ws/cluster`. They "
        "require node authentication, so a request with user credentials is refused with `403`. They are listed "
        "for completeness; the ones that stop or delete something are guarded as well.",
        [
            request("Scheduler information", "GET", f"{base}/scheduler/information", expect=(200, 403),
                    description="State of the local task scheduler and the tasks it executes." + note),
            request("List user sessions", "GET", f"{base}/event/listUserSession", expect=(200, 403),
                    description="GUI sessions open on this node." + note),
            request("Get task from this node", "GET", f"{base}/tasks/{{{{taskOid}}}}", expect=(200, 403, 404),
                    description="A task as this node sees it." + note,
                    query=[("include", "result", "Item to include in the answer.", False)]),
            request("Get report file", "GET", f"{base}/reportFiles", expect=(200, 403, 404), accept="*/*",
                    description="A report output file stored on this node." + note,
                    query=[("filename", "{{reportFileName}}", "Name of the file.", True)]),
            request("Invalidate caches", "POST", f"{base}/event/invalidation/", expect=(200, 403),
                    description="Clears all caches of this node. The trailing slash is part of the address." + note,
                    dangerous=True),
            request("Invalidate caches of a type", "POST", f"{base}/event/invalidation/{{{{type}}}}", expect=(200, 403),
                    description="Clears the caches of one object type; the type is the REST name." + note, dangerous=True),
            request("Invalidate cache of an object", "POST", f"{base}/event/invalidation/{{{{type}}}}/{{{{oid}}}}",
                    expect=(200, 403), description="Clears the cache entries of one object." + note, dangerous=True),
            request("Terminate sessions", "POST", f"{base}/event/terminateSession/", expect=(200, 403),
                    description="Ends the GUI sessions of the given principals on this node. "
                                "The trailing slash is part of the address." + note,
                    body={"terminateSessionEvent": {"principal": ["{{oid}}"]}}, dangerous=True),
            request("Stop local scheduler", "POST", f"{base}/scheduler/stop", expect=(200, 403),
                    description="Stops the task scheduler of this node." + note, dangerous=True),
            request("Start local scheduler", "POST", f"{base}/scheduler/start", expect=(200, 403),
                    description="Starts the task scheduler of this node." + note, dangerous=True),
            request("Stop local task", "POST", f"{base}/tasks/{{{{taskOid}}}}/stop", expect=(200, 403),
                    description="Stops a task that runs on this node." + note, dangerous=True),
            request("Delete report file", "DELETE", f"{base}/reportFiles", expect=(200, 403),
                    description="Deletes a report output file stored on this node." + note,
                    query=[("filename", "{{reportFileName}}", "Name of the file.", True)], dangerous=True),
        ])


def actuator_folder():
    return folder(
        "Actuator",
        "Spring Boot Actuator endpoints that midPoint exposes under `/actuator`. Except for health they need "
        "authentication and an authorization for actuator endpoints (the superuser has it).",
        [
            request("Actuator index", "GET", "/actuator", description="Links to the exposed endpoints."),
            request("Health", "GET", "/actuator/health", noauth=True,
                    description="`{\"status\":\"UP\"}` when midPoint runs. No authentication."),
            request("Info", "GET", "/actuator/info", description="Build and version information."),
            request("Metrics: list", "GET", "/actuator/metrics", description="Names of the available metrics."),
            request("Metrics: one metric", "GET", "/actuator/metrics/{{metricName}}",
                    description="Value of one metric; the name comes from the list, for example `jvm.memory.used`.",
                    query=[("tag", "area:heap", "Narrow the metric by a tag.", False)]),
            request("Environment", "GET", "/actuator/env",
                    description="Configuration properties of the application. Secret values are masked."),
            request("Thread dump", "GET", "/actuator/threaddump", description="Thread dump of the JVM as JSON."),
            request("Heap dump", "GET", "/actuator/heapdump", accept="application/octet-stream",
                    description=(
                        "Downloads a heap dump of the JVM. The file is as large as the heap, the JVM pauses while it "
                        "is written, and it contains everything midPoint has in memory, including secrets."),
                    dangerous=True),
        ])


# --------------------------------------------------------------------------------------------
# Scenarios
# --------------------------------------------------------------------------------------------

def scenario_folder():
    role, user, org = "{{scenarioRoleOid}}", "{{scenarioUserOid}}", "{{scenarioOrgOid}}"
    assignment = folder(
        "Assign and unassign a role",
        "Creates a role and a user, assigns the role, checks the result, removes the assignment and cleans up.",
        [
            request("Create role", "POST", f"{REST}/roles", expect=(201,),
                    body={"role": {"name": "postman-scenario-role-{{runId}}"}},
                    description="The role to assign.", tests=save_oid_from_location("scenarioRoleOid")),
            request("Create user", "POST", f"{REST}/users", expect=(201,),
                    body={"user": {"name": "postman-scenario-user-{{runId}}", "givenName": "Scenario", "familyName": "User"}},
                    description="The user who gets the role.", tests=save_oid_from_location("scenarioUserOid")),
            request("Assign role to user", "PATCH", f"{REST}/users/{user}", expect=(204,),
                    description="An assignment is added as a new value of the item `assignment`; `targetRef` points to the role.",
                    body=delta("assignment", {"targetRef": {"oid": role, "type": "RoleType"}}, "add")),
            request("Get user with the assignment", "GET", f"{REST}/users/{user}",
                    description=(
                        "The assignment is in `assignment`, the effective membership in `roleMembershipRef`. "
                        "The test script stores the `@id` of the assignment in `scenarioAssignmentId`. Mind that a "
                        "multi-valued item with a single value comes as an object, not as an array."),
                    tests="""
var assignments = pm.response.json().user.assignment || [];
if (!Array.isArray(assignments)) { assignments = [assignments]; }
var roleOid = pm.collectionVariables.get("scenarioRoleOid");
var match = assignments.filter(function (a) { return a.targetRef && a.targetRef.oid === roleOid; })[0];
pm.test("User has the assignment", function () {
    pm.expect(match).to.be.an("object");
});
pm.collectionVariables.set("scenarioAssignmentId", match ? String(match["@id"]) : "");
"""),
            request("Search users who have the role", "POST", f"{REST}/users/search",
                    description="Members of a role are found through `roleMembershipRef`, which also covers indirect membership.",
                    body={"query": {"filter": {"text": f"roleMembershipRef matches (oid = \"{role}\")"},
                                    "paging": {"maxSize": 10}}},
                    tests="""
pm.test("The user is found", function () {
    var found = (pm.response.json().object || {}).object || [];
    if (!Array.isArray(found)) { found = [found]; }
    pm.expect(found.length).to.be.above(0);
});
"""),
            request("Unassign role from user", "PATCH", f"{REST}/users/{user}", expect=(204,),
                    description="An assignment is removed by its `@id`.",
                    text_body="""
{
  "objectModification": {
    "itemDelta": [
      {
        "modificationType": "delete",
        "path": "assignment",
        "value": {
          "@id": {{scenarioAssignmentId}}
        }
      }
    ]
  }
}
"""),
            request("Delete user", "DELETE", f"{REST}/users/{user}", expect=(204,),
                    description="Clean up.", tests=forget("scenarioUserOid")),
            request("Delete role", "DELETE", f"{REST}/roles/{role}", expect=(204,),
                    description="Clean up.", tests=forget("scenarioRoleOid")),
        ])
    membership = folder(
        "Organization membership",
        "Creates an organization and a user who is its member from the start, and finds the user through the organization.",
        [
            request("Create organization", "POST", f"{REST}/orgs", expect=(201,),
                    body={"org": {"name": "postman-scenario-org-{{runId}}", "displayName": "Postman scenario organization"}},
                    description="The organization.", tests=save_oid_from_location("scenarioOrgOid")),
            request("Create user in the organization", "POST", f"{REST}/users", expect=(201,),
                    description="Membership is an assignment whose target is the organization; it can be part of the new object.",
                    body={"user": {"name": "postman-scenario-member-{{runId}}", "givenName": "Scenario", "familyName": "Member",
                                   "assignment": [{"targetRef": {"oid": org, "type": "OrgType"}}]}},
                    tests=save_oid_from_location("scenarioUserOid")),
            request("Search users in the organization", "POST", f"{REST}/users/search",
                    description="`inOrg` finds the objects inside an organization, by default in the whole subtree.",
                    body={"query": {"filter": {"text": f". inOrg \"{org}\""}, "paging": {"maxSize": 10}}},
                    tests="""
pm.test("The member is found", function () {
    var found = (pm.response.json().object || {}).object || [];
    if (!Array.isArray(found)) { found = [found]; }
    pm.expect(found.length).to.be.above(0);
});
"""),
            request("Delete user", "DELETE", f"{REST}/users/{user}", expect=(204,),
                    description="Clean up.", tests=forget("scenarioUserOid")),
            request("Delete organization", "DELETE", f"{REST}/orgs/{org}", expect=(204,),
                    description="Clean up.", tests=forget("scenarioOrgOid")),
        ])
    return folder(
        "Scenarios",
        "Short flows that combine several operations. Each one creates what it needs and deletes it at the end.",
        [assignment, membership])


# --------------------------------------------------------------------------------------------
# Collection
# --------------------------------------------------------------------------------------------

COLLECTION_PREREQUEST = """
// Suffix for the names of the objects this collection creates, so that runs do not collide.
if (!pm.collectionVariables.get("runId")) {
    pm.collectionVariables.set("runId", Date.now().toString(36));
}

// Skip a request that refers to a variable which is still empty, for example {{userOid}} before
// Create user has run. Without this the request would go to a wrong URL.
var text = pm.request.url.toString();
if (pm.request.body && pm.request.body.raw) { text += pm.request.body.raw; }
var missing = (text.match(/{{[^{}]+}}/g) || [])
    .map(function (placeholder) { return placeholder.slice(2, -2); })
    .filter(function (name) { return name.charAt(0) !== "$" && !pm.variables.get(name); });
if (missing.length) {
    console.log("Skipped " + pm.info.requestName + ": empty variable " + missing.join(", "));
    if (pm.execution && pm.execution.skipRequest) {
        pm.execution.skipRequest();
    } else {
        throw new Error("Skipped: empty variable " + missing.join(", "));
    }
}
"""

DESCRIPTION = f"""Requests for the whole REST API of [midPoint](https://midpoint.evolveum.com), the open source identity governance platform. Built from the REST controllers of midPoint {MIDPOINT_VERSION}.

## Getting started

1. Set the variables `baseUrl` (for example `http://localhost:8080/midpoint`), `username` and `password`, either here in the collection or in an environment.
2. Send **Start here → Who am I**. `200` means the address and the credentials are right.

Authentication is HTTP Basic, set once on the collection. Requests and answers are JSON; midPoint also speaks XML and YAML (see Start here).

## How the folders work

- **Objects** has one folder per object type. A folder for a type you can create runs top to bottom: Create stores the OID of the new object in a variable such as `userOid`, the following requests use it, and Delete removes the object again. Objects are named `postman-<type>-<runId>`.
- Folders for types that midPoint creates itself (shadows, nodes, cases, ...) only read. Their Search request remembers the first object found, so that Get has something to show.
- A request whose URL or body refers to an empty variable is skipped instead of being sent to a wrong address.
- Requests that change or stop something the collection did not create are **guarded**: they are skipped unless the variable `allowDangerous` is `true`. With the default `false` the whole collection can be run with the Collection Runner or Newman without touching anything but its own test objects.

Skipping needs Postman 10.20 or Newman 6.1 or newer.

## Status codes

`200` read, search and RPC; `201` created (`202` for tasks); `204` modified or deleted; `240` success with a handled error; `250` partial error; `400` bad request; `401` not authenticated; `403` not authorized; `404` not found; `409` conflict, for example a name that already exists or a policy violation. Errors carry an operation result in the body with the reason in `message`.
"""

VARIABLES = [
    ("baseUrl", "http://localhost:8080/midpoint", "Address of midPoint including the context path, without a trailing slash."),
    ("username", "administrator", "User for HTTP Basic authentication."),
    ("password", "", "Password of that user. Prefer an environment variable of type secret."),
    ("allowDangerous", "false", "Set to true to let guarded requests through."),
    ("runId", "", "Suffix of the names of created objects. Filled in automatically; clear it to get a new one."),
    ("sampleValue", "Example-Value-2026", "Value checked by the validate requests."),
    ("newPassword", "", "New password for the request Reset password of user."),
    ("type", "roles", "REST name of the object type for the folder Any object type."),
    ("oid", "", "OID for the folder Any object type. Set it yourself, or let its request Create fill it in."),
    ("importResourceOid", "", "OID of a resource for import and smart integration."),
    ("shadowResourceOid", "", "OID of the resource of the first shadow found. Filled in by Search shadows."),
    ("importObjectClass", "", "Object class to import, for example inetOrgPerson."),
    ("workItemId", "", "Identifier (@id) of a work item inside a case."),
    ("delegateOid", "", "OID of the user a work item is delegated to."),
    ("metricName", "jvm.memory.used", "Name of an actuator metric."),
    ("reportFileName", "", "Name of a report output file on a node."),
    ("schemaFileName", "", "Name of an extension schema file. Filled in by List schema files."),
    ("smartToken", "", "Token of a smart integration operation. Filled in by the submit requests."),
    ("generatorToken", "", "Token of a connector generator operation. Filled in by the submit requests."),
    ("generatorObjectClass", "", "Object class for the connector generator."),
    ("generatorArtifactType", "", "Artifact type for the connector generator."),
    ("generatorConnectorName", "", "Directory name of a generated connector."),
    ("csvConnectorOid", "", "OID of the CSV connector. Filled in by Find the CSV connector."),
    ("scriptTaskOid", "", "OID of the task created by an asynchronous bulk action."),
    ("scenarioRoleOid", "", "Filled in by the scenarios."),
    ("scenarioUserOid", "", "Filled in by the scenarios."),
    ("scenarioOrgOid", "", "Filled in by the scenarios."),
    ("scenarioAssignmentId", "", "Filled in by the scenarios."),
]


def build():
    oid_variables = []
    for _rest, element, label, _plural, *_ in CRUD_TYPES:
        oid_variables.append((oid_variable(element), "", f"OID of the {label} the folder works with. Filled in by Create {label}."))
    for _rest, element, label, _plural, _note in READ_TYPES:
        oid_variables.append((oid_variable(element), "", f"OID of a {label}. Filled in by the Search request of its folder."))
    oid_variables += [("taskOid", "", "OID of the task the folder Tasks works with."),
                      ("resourceOid", "", "OID of the resource the folder Resources works with.")]

    items = [
        start_folder(),
        folder("Objects",
               "One folder per object type, in alphabetical order. All types share the same operations: search, "
               "list, get, create, modify, replace, upsert and delete; some add their own.",
               object_folders()),
        abstract_folder(),
        any_type_folder(),
        scenario_folder(),
        rpc_folder(),
        notify_folder(),
        diagnostics_folder(),
        schema_folder(),
        smart_integration_folder(),
        connector_generator_folder(),
        cluster_folder(),
        actuator_folder(),
    ]
    return {
        "info": {
            "_postman_id": COLLECTION_ID,
            "name": f"midPoint REST API ({MIDPOINT_VERSION})",
            "description": DESCRIPTION,
            "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
        },
        "auth": {"type": "basic", "basic": [
            {"key": "username", "value": "{{username}}", "type": "string"},
            {"key": "password", "value": "{{password}}", "type": "string"}]},
        "event": [
            {"listen": "prerequest", "script": {"type": "text/javascript", "exec": lines(COLLECTION_PREREQUEST)}},
        ],
        "variable": [{"key": key, "value": value, "description": note}
                     for key, value, note in VARIABLES + oid_variables],
        "item": items,
    }


def build_environment():
    """A matching environment: the few values that differ between midPoint instances."""
    values = [("baseUrl", "http://localhost:8080/midpoint", "default"),
              ("username", "administrator", "default"),
              ("password", "", "secret"),
              ("allowDangerous", "false", "default")]
    return {
        "id": "0b0a4c56-3f0c-4f5d-9a52-6f2f1f5c7a31",
        "name": "midPoint (local)",
        "values": [{"key": key, "value": value, "type": kind, "enabled": True} for key, value, kind in values],
        "_postman_variable_scope": "environment",
    }


def write_json(name, data):
    target = pathlib.Path(__file__).with_name(name)
    target.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return target


def walk(items, trail=()):
    for item in items:
        if "item" in item:
            yield from walk(item["item"], trail + (item["name"],))
        else:
            yield trail, item


def main():
    collection = build()
    if "--list" in sys.argv:
        for trail, item in walk(collection["item"]):
            path = "/" + "/".join(item["request"]["url"]["path"])
            print(f'{item["request"]["method"]:6s} {path:70s} {" / ".join(trail)} / {item["name"]}')
        return
    target = write_json("midpoint.postman_collection.json", collection)
    count = sum(1 for _ in walk(collection["item"]))
    print(f"{target.name}: {count} requests")
    print(write_json("midpoint.postman_environment.json", build_environment()).name)


if __name__ == "__main__":
    main()
