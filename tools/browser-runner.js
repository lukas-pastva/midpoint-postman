/*
 * Runs a Postman collection from a browser tab, using the session the browser already has.
 *
 * Why: when midPoint sits behind a single sign-on proxy, Postman and Newman cannot reach it from
 * outside, but a tab of a signed-in browser can. Open any page of the midPoint host that has no
 * Content-Security-Policy (for example <midpoint>/actuator/health), sign in to the REST API once
 * (open <midpoint>/ws/rest/self and answer the browser's Basic authentication dialog), paste this
 * file into the console and call:
 *
 *     const collection = await (await fetch(URL_OF_THE_COLLECTION_JSON)).json();
 *     const run = midpointPostmanRunner.start(collection, { baseUrl: location.origin + "/midpoint" });
 *     await run.finished;   console.table(run.summary());
 *
 * It supports the part of the Postman scripting API that this collection uses: pm.test, pm.expect
 * (oneOf, a/an, equal, above, property, include), pm.response, pm.request, pm.variables,
 * pm.collectionVariables, pm.info.requestName and pm.execution.skipRequest. It sends no
 * Authorization header of its own: the browser adds the credentials it has.
 */
(function (global) {
    "use strict";

    var SKIP = { skip: true };

    function walk(items, trail, out) {
        items.forEach(function (item) {
            if (item.item) {
                walk(item.item, trail.concat(item.name), out);
            } else {
                out.push({ trail: trail, item: item });
            }
        });
        return out;
    }

    function scriptOf(owner, listen) {
        return (owner.event || [])
            .filter(function (event) { return event.listen === listen; })
            .map(function (event) { return event.script.exec.join("\n"); })
            .join("\n");
    }

    function typeOf(value) {
        if (Array.isArray(value)) { return "array"; }
        if (value === null) { return "null"; }
        return typeof value;
    }

    function expect(actual) {
        function fail(message) { throw new Error("expected " + JSON.stringify(actual) + " " + message); }
        var chain = {};
        chain.to = chain.be = chain.have = chain.that = chain.is = chain.and = chain;
        chain.oneOf = function (list) {
            if (list.indexOf(actual) === -1) { fail("to be one of " + JSON.stringify(list)); }
            return chain;
        };
        chain.a = chain.an = function (type) {
            if (typeOf(actual) !== type) { fail("to be of type " + type); }
            return chain;
        };
        chain.equal = function (expected) {
            if (actual !== expected) { fail("to equal " + JSON.stringify(expected)); }
            return chain;
        };
        chain.above = function (limit) {
            if (!(actual > limit)) { fail("to be above " + limit); }
            return chain;
        };
        chain.property = function (name) {
            if (actual === null || actual === undefined || !(name in Object(actual))) { fail("to have property " + name); }
            return chain;
        };
        chain.include = function (part) {
            if (actual === null || actual === undefined || actual.indexOf(part) === -1) { fail("to include " + JSON.stringify(part)); }
            return chain;
        };
        return chain;
    }

    function start(collection, options) {
        options = options || {};
        var variables = {};
        (collection.variable || []).forEach(function (variable) { variables[variable.key] = variable.value; });
        Object.keys(options.variables || {}).forEach(function (key) { variables[key] = options.variables[key]; });
        if (options.baseUrl) { variables.baseUrl = options.baseUrl; }

        var requests = walk(collection.item, [], []);
        if (options.filter) {
            requests = requests.filter(function (entry) { return options.filter(entry.trail, entry.item.name); });
        }
        var collectionPrerequest = scriptOf(collection, "prerequest");
        var results = [];
        var run = { results: results, variables: variables, total: requests.length, done: false, stopped: null };

        function resolve(text) {
            return String(text).replace(/{{([^{}]+)}}/g, function (whole, name) {
                return Object.prototype.hasOwnProperty.call(variables, name) ? variables[name] : whole;
            });
        }

        function makePm(entry, result, response) {
            var request = entry.item.request;
            var store = {
                get: function (name) { return variables[name]; },
                set: function (name, value) { variables[name] = String(value); },
                unset: function (name) { delete variables[name]; },
                has: function (name) { return Object.prototype.hasOwnProperty.call(variables, name); }
            };
            return {
                info: { requestName: entry.item.name },
                variables: store,
                collectionVariables: store,
                environment: store,
                request: {
                    method: request.method,
                    url: { toString: function () { return request.url.raw; } },
                    body: request.body ? { raw: request.body.raw } : undefined
                },
                response: response,
                expect: expect,
                execution: { skipRequest: function () { throw SKIP; } },
                test: function (name, check) {
                    try {
                        check();
                        result.tests.push({ name: name, passed: true });
                    } catch (error) {
                        result.tests.push({ name: name, passed: false, error: String(error.message || error) });
                    }
                }
            };
        }

        function execute(code, pm, result, phase) {
            if (!code) { return true; }
            try {
                new Function("pm", "console", code)(pm, { log: function () { result.log.push([].join.call(arguments, " ")); } });
                return true;
            } catch (error) {
                if (error === SKIP) { result.skipped = true; return false; }
                result.scriptError = phase + ": " + String(error.message || error);
                return true;
            }
        }

        async function send(entry) {
            var request = entry.item.request;
            var result = {
                name: entry.item.name, folder: entry.trail.join(" / "), method: request.method,
                tests: [], log: [], skipped: false
            };
            results.push(result);

            var before = makePm(entry, result, undefined);
            if (!execute(collectionPrerequest, before, result, "collection prerequest")) { return result; }
            if (!execute(scriptOf(entry.item, "prerequest"), before, result, "prerequest")) { return result; }

            var headers = {};
            (request.header || []).forEach(function (header) {
                if (!header.disabled) { headers[header.key] = resolve(header.value); }
            });
            var target = resolve(request.url.raw);
            result.url = target.replace(variables.baseUrl, "");
            var controller = new AbortController();
            var timer = setTimeout(function () { controller.abort(); }, options.timeoutMs || 30000);
            var started = Date.now();
            try {
                var answer = await fetch(target, {
                    method: request.method,
                    headers: headers,
                    body: request.body && request.method !== "GET" ? resolve(request.body.raw) : undefined,
                    credentials: "same-origin",
                    cache: "no-store",
                    signal: controller.signal
                });
                var text = await answer.text();
                result.status = answer.status;
                result.redirected = answer.redirected;
                result.time = Date.now() - started;
                result.size = text.length;
                result.body = text.slice(0, options.keepBody || 1500);
                var response = {
                    code: answer.status,
                    status: answer.statusText,
                    responseTime: result.time,
                    headers: { get: function (name) { return answer.headers.get(name) || undefined; } },
                    text: function () { return text; },
                    json: function () { return JSON.parse(text); }
                };
                execute(scriptOf(entry.item, "test"), makePm(entry, result, response), result, "test");
            } catch (error) {
                result.error = error.name === "AbortError" ? "timeout" : String(error.message || error);
            } finally {
                clearTimeout(timer);
            }
            return result;
        }

        run.finished = (async function () {
            for (var index = 0; index < requests.length; index++) {
                var result = await send(requests[index]);
                // A timeout usually means the browser is showing an authentication dialog: stop, do not repeat it.
                if (result.error === "timeout" && options.stopOnTimeout !== false) {
                    run.stopped = "timeout at " + result.name;
                    break;
                }
            }
            run.done = true;
            return run;
        })();

        run.failed = function () {
            return results.filter(function (result) {
                return result.error || result.scriptError ||
                    result.tests.some(function (test) { return !test.passed; });
            });
        };
        run.summary = function () {
            return results.map(function (result) {
                var failures = result.tests.filter(function (test) { return !test.passed; });
                return {
                    folder: result.folder, name: result.name, method: result.method,
                    status: result.skipped ? "skipped" : (result.error || result.status),
                    result: result.skipped ? "" : (result.error || result.scriptError || failures.length ? "FAIL" : "ok"),
                    detail: result.scriptError || failures.map(function (test) { return test.error; }).join("; ")
                };
            });
        };
        return run;
    }

    global.midpointPostmanRunner = { start: start };
})(typeof window !== "undefined" ? window : globalThis);
