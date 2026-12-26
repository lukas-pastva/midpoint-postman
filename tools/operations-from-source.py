#!/usr/bin/env python3
"""Lists the REST operations defined in the midPoint source code, in the format of GET <baseUrl>/ws.

    git clone --depth 1 --branch support-4.11 https://github.com/Evolveum/midpoint.git
    python3 tools/operations-from-source.py midpoint > tools/operations-4.11.json
    python3 tools/coverage.py tools/operations-4.11.json

It reads the Spring mapping annotations of the controllers in model/rest-impl with regular
expressions and resolves the string constants they use. That is enough for the way these
controllers are written; it is not a Java parser. A running midPoint gives the same list
authoritatively at <baseUrl>/ws, so prefer that when you have one.

Only the /ws/... prefix is printed; /api/... and /rest/... are aliases of the same controllers.
"""

import json
import pathlib
import re
import sys

CONTROLLERS = "model/rest-impl/src/main/java/com/evolveum/midpoint/rest/impl"
CONSTANT = re.compile(r'String\s+(\w+)\s*=\s*"([^"]*)"\s*;')
MAPPING = re.compile(r"@(Get|Post|Put|Delete|Patch)Mapping(\((?:[^()]|\([^()]*\))*\))?")


def constants_of(root, source):
    """String constants visible in a controller: its own, and those of the classes it refers to."""
    known = dict(CONSTANT.findall(source))
    classes = set(re.findall(r"\b([A-Z]\w+)\.[A-Z_][A-Z0-9_]+\b", source))
    classes |= set(re.findall(r"import static [\w.]+\.([A-Z]\w+)\.", source))
    for name in sorted(classes):
        for file in root.rglob(name + ".java"):
            for key, value in CONSTANT.findall(file.read_text(encoding="utf-8")):
                known.setdefault(key, value)
                known[f"{name}.{key}"] = value
    return known


def evaluate(expression, known):
    """Value of an expression such as  CONST + "/{oid}"."""
    result = ""
    for part in (piece.strip() for piece in expression.split("+")):
        if part.startswith('"'):
            result += part.strip('"')
        elif part in known:
            result += known[part]
        else:
            sys.exit(f"Cannot resolve {part!r} in {expression!r}")
    return result


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    root = pathlib.Path(sys.argv[1])
    operations = []
    for file in sorted((root / CONTROLLERS).glob("*.java")):
        source = file.read_text(encoding="utf-8")
        controller = re.search(r"@RequestMapping\(\{([^}]*)\}\)\s*public class", source)
        if not controller:
            continue
        prefixes = [prefix for prefix in re.findall(r'"([^"]+)"', controller.group(1)) if prefix.startswith("/ws")]
        known = constants_of(root, source)
        for verb, arguments in MAPPING.findall(source):
            arguments = (arguments or "()")[1:-1].strip()
            value = re.search(r"value\s*=\s*([^,]+?)\s*(?:,|$)", arguments, re.S)
            if value:
                expression = value.group(1).strip()
            elif not arguments or arguments.startswith("produces"):
                expression = '""'
            else:
                expression = arguments.split(",\n")[0].strip()
            path = evaluate(expression, known)
            if path and not path.startswith("/"):
                path = "/" + path
            for prefix in prefixes:
                operations.append({"urlPattern": "/midpoint" + prefix + path, "methods": [verb.upper()],
                                   "controller": file.stem})
    json.dump(operations, sys.stdout, indent=1)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
