"""One direct return call in a closed subset of indexed source. No file access."""
import ast
import hashlib
from pathlib import PurePosixPath
import re

NAME = r"[a-zA-Z_][a-zA-Z_0-9]{0,79}"
UNRESOLVED = "Source relationship unresolved"
LOCAL = "Same-file direct reference; runtime behavior unverified"
SIBLING = "Relative import matches shared sibling and edition; runtime resolution unverified"

# Accept complete tiny modules only. In particular there is no skipped preamble,
# arbitrary function body, JS automatic semicolon insertion or comment stripping.
IMPORT = re.compile(rf'import +\{{ *({NAME})(?: +as +({NAME}))? *\}} +from +"\./({NAME})\.(js|ts)";')
FUNCTION = re.compile(
    rf'(export +)?function +({NAME}) *\( *({NAME})? *(?:: *(number|string) *)?\) *'
    rf'\{{ *return +([^;\n]{{1,160}}); *\}}')
CALL = re.compile(rf'({NAME})\( *({NAME})? *\)')
RESERVED = set("""arguments eval await break case catch class const continue debugger default delete
do else enum export extends false finally for function if implements import in instanceof interface let
new null package private protected public return static super switch this throw true try typeof var
void while with yield""".split())


def js_module(text, suffix):
    lines = [line.strip(" \t") for line in text.split("\n") if line.strip(" \t")]
    binding = None
    if lines and (item := IMPORT.fullmatch(lines[0])):
        original, alias, module, ext = item.groups()
        if suffix != "." + ext or {original, alias} & RESERVED:
            return None
        binding = (module, original, alias or original)
        lines.pop(0)
    functions = {}
    for line in lines:
        match = FUNCTION.fullmatch(line)
        if not match:
            return None
        exported, name, arg, annotation, value = match.groups()
        if (name in functions or {name, arg} & RESERVED or name == arg
                or annotation and (suffix != ".ts" or not arg)):
            return None
        call = CALL.fullmatch(value)
        target = None
        if call:
            target, passed = call.groups()
            if target == arg or target in RESERVED or passed != arg:
                return None
        else:
            # A terminal helper may only return a simple literal or transformation.
            # ES modules are strict: legacy leading-zero integers aren't
            # decimal literals. Keep the existing decimal-only subset.
            atom = r'(?:(?:0|[1-9][0-9]*)(?:\.[0-9]+)?|"[ a-zA-Z0-9]{0,80}")'
            if arg:
                atom = rf'(?:{atom}|{arg}|\[{arg}, *{arg}\])'
            if not re.fullmatch(rf'{atom}(?: *[+*-] *{atom})?', value):
                return None
        functions[name] = (target, line, bool(exported))
    return binding, functions


def python_module(text):
    try:
        tree = ast.parse(text)
        # Parsing alone accepts constructs that fail contextual syntax checks
        # (e.g. await inside a normal function). Compile only; never execute.
        compile(tree, "<indexed source>", "exec", dont_inherit=True)
        nodes = tree.body
    except (ValueError, SyntaxError, RecursionError, OverflowError):
        return None
    binding = None
    if nodes and isinstance(nodes[0], ast.ImportFrom):
        item = nodes.pop(0)
        if item.level != 1 or len(item.names) != 1 or not re.fullmatch(NAME, item.module or ""):
            return None
        symbol = item.names[0]
        binding = (item.module, symbol.name, symbol.asname or symbol.name)
    functions = {}
    for node in nodes:
        if (not isinstance(node, ast.FunctionDef) or node.decorator_list or node.type_params
                or node.returns or node.name in functions or len(node.body) != 1
                or not isinstance(node.body[0], ast.Return)):
            return None
        args = node.args
        if (args.posonlyargs or args.kwonlyargs or args.vararg or args.kwarg or args.defaults
                or len(args.args) > 1 or any(a.annotation for a in args.args)):
            return None
        value = node.body[0].value
        target = None
        if isinstance(value, ast.Call):
            if (not isinstance(value.func, ast.Name) or value.keywords
                    or any(a.arg == value.func.id for a in args.args)
                    or any(not isinstance(a, (ast.Name, ast.Constant)) for a in value.args)):
                return None
            target = value.func.id
        elif value is None or any(isinstance(part, (ast.Call, ast.Lambda, ast.NamedExpr, ast.Yield, ast.YieldFrom))
                 for part in ast.walk(value)):
            return None
        functions[node.name] = (target, ast.get_source_segment(text, node), True)
    return binding, functions


def module(text, suffix):
    if not text.isascii() or len(text) > 1800:
        return None
    return python_module(text) if suffix == ".py" else js_module(text, suffix)


def indexed(db, field, value):
    # 'field' is one of two internal column names. Reject gaps, clipped lines,
    # old edge metadata, normalized or incomplete source, and larger modules.
    rows = db.execute(f"""SELECT d.source,d.id AS document,d.name,d.url,d.version,d.updated,
        c.id AS chunk_id,c.ordinal,c.heading,c.body,c.source_line_start,c.source_line_edges,
        d.digest AS source_sha256 FROM knowledge_documents d JOIN knowledge_chunks c
        ON c.document=d.id WHERE d.{field}=? AND d.share=1 AND d.source NOT GLOB 'sora-pack:*'
        LIMIT 3""", (value,)).fetchall()
    if not rows or len(rows) > 2:
        return None
    text = ""
    rows.sort(key=lambda row: row["ordinal"])
    for row in rows:
        if row["source_line_edges"] != 0 or row["source_line_start"] != 1 + text.count("\n"):
            return None
        text += row["body"]
    if hashlib.sha256(text.encode()).hexdigest() != rows[0]["source_sha256"]:
        return None
    return rows, text


def resolve(db, anchor, caller):
    """Return a complete companion chunk or None. Never search by basename."""
    suffix = "." + anchor["format"]
    source = indexed(db, "id", anchor["document"])
    if not source or source[0][0]["source_sha256"] != anchor.get("source_sha256"):
        return None
    rows, text = source
    parsed = module(text, suffix)
    if not parsed:
        return None
    binding, functions = parsed
    if caller not in functions:
        return None
    target, definition, _ = functions[caller]
    if (not target or target == caller or not definition or text.count(definition) != 1
            or definition not in anchor["body"]):
        return None
    relation = LOCAL
    if binding:
        path = PurePosixPath(rows[0]["source"])
        stem, original, alias = binding
        version = anchor["version"]
        if (not path.is_absolute() or path.name != anchor["name"] or not version or not version.strip()
                or rows[0]["version"] != version or alias != target or len(functions) != 1
                or text.strip() not in anchor["body"]):
            return None
        sibling = path.with_name(stem + suffix)
        if sibling == path:
            return None
        candidate = indexed(db, "source", str(sibling))
        if not candidate:
            return None
        rows, text = candidate
        if rows[0]["version"] != version or rows[0]["name"] != sibling.name:
            return None
        parsed = module(text, suffix)
        if not parsed or parsed[0] or len(parsed[1]) != 1:
            return None
        functions, target, relation = parsed[1], original, SIBLING
    if target not in functions or len(functions) > 2:
        return None
    nested, definition, exported = functions[target]
    if nested or not definition or text.count(definition) != 1 or binding and not exported:
        return None
    for row in rows:
        if definition in row["body"] and len(row["body"]) <= 720:
            item = dict(row)
            del item["source"]
            return item | {"format": anchor["format"], "match": "static", "relation": relation}
    return None
