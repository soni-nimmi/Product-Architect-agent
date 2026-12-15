"""AST-based tools for Python source: ast_outline and ast_edit.

ast_edit does not regenerate code with ast.unparse (that would destroy comments
and formatting). It uses the AST only to LOCATE a symbol's exact line range,
splices text into that range, and re-parses the result. A edit that would make
the file invalid Python is rejected and the file is left untouched.

Only Python is supported. Other languages: use read_file / write_file.
"""

from __future__ import annotations

import ast
import textwrap
from dataclasses import dataclass
from typing import Any

from .base import Tool, ToolError, require_str
from .workspace import resolve_in_workspace
from .write_file import atomic_write

_FUNC = (ast.FunctionDef, ast.AsyncFunctionDef)
_DEF = _FUNC + (ast.ClassDef,)
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_SYMBOLS_LISTED = 40


@dataclass(frozen=True)
class Sym:
    qname: str
    node: ast.AST
    kind: str

    @property
    def start(self) -> int:  # 1-based, includes decorators
        lines = [self.node.lineno] + [d.lineno for d in self.node.decorator_list]
        return min(lines)

    @property
    def end(self) -> int:
        return self.node.end_lineno


# ----------------------------------------------------------------- helpers

def _load(raw_path: str) -> tuple[Any, str, ast.Module]:
    path = resolve_in_workspace(raw_path)
    if path.suffix != ".py":
        raise ToolError(
            f"'{raw_path}' is not a .py file. AST tools support Python only; "
            "use read_file / write_file for other languages."
        )
    if not path.is_file():
        raise ToolError(f"File not found: '{raw_path}'.")
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ToolError(f"'{raw_path}' is too large for AST tools.")
    try:
        # bytes + decode: read_text() would translate CRLF to LF and hide the file's newline style
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        raise ToolError(f"'{raw_path}' is not UTF-8 text.") from None
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        raise ToolError(
            f"'{raw_path}' has a syntax error at line {exc.lineno}: {exc.msg}. "
            "Fix it with read_file + write_file (overwrite=true) before using AST tools."
        ) from None
    return path, text, tree


def _symbols(body: list[ast.stmt], prefix: str = "", in_class: bool = False) -> list[Sym]:
    """Defs directly inside a module/class body, recursing into classes."""
    found: list[Sym] = []
    for node in body:
        if isinstance(node, _DEF):
            q = f"{prefix}{node.name}"
            if isinstance(node, ast.ClassDef):
                kind = "class"
            else:
                kind = ("async method" if in_class else "async function") if isinstance(
                    node, ast.AsyncFunctionDef
                ) else ("method" if in_class else "function")
            found.append(Sym(q, node, kind))
            if isinstance(node, ast.ClassDef):
                found.extend(_symbols(node.body, q + ".", in_class=True))
    return found


def _first_line(doc: str | None) -> str:
    return doc.strip().splitlines()[0] if doc and doc.strip() else ""


def _signature(sym: Sym) -> str:
    node = sym.node
    name = sym.qname.rsplit(".", 1)[-1]
    if isinstance(node, ast.ClassDef):
        bases = [ast.unparse(b) for b in node.bases] + [ast.unparse(k) for k in node.keywords]
        return f"class {name}({', '.join(bases)})" if bases else f"class {name}"
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    ret = f" -> {ast.unparse(node.returns)}" if node.returns else ""
    return f"{prefix} {name}({ast.unparse(node.args)}){ret}"


def _find(symbols: list[Sym], qname: str, raw_path: str) -> Sym:
    matches = [s for s in symbols if s.qname == qname]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        names = [s.qname for s in symbols]
        shown = ", ".join(names[:MAX_SYMBOLS_LISTED]) or "(none)"
        more = f" (+{len(names) - MAX_SYMBOLS_LISTED} more)" if len(names) > MAX_SYMBOLS_LISTED else ""
        raise ToolError(f"Symbol '{qname}' not found in '{raw_path}'. Available: {shown}{more}.")
    spots = ", ".join(f"lines {m.start}-{m.end}" for m in matches)
    raise ToolError(
        f"Symbol '{qname}' is defined {len(matches)} times in '{raw_path}' ({spots}), "
        "so the edit would be ambiguous. Use read_file + write_file for this change."
    )


def _clean_snippet(code: str, what: str) -> tuple[str, ast.Module]:
    snippet = textwrap.dedent(code).strip("\n")
    if not snippet.strip():
        raise ToolError(f"'{what}' is empty.")
    try:
        return snippet, ast.parse(snippet)
    except SyntaxError as exc:
        raise ToolError(f"'{what}' is not valid Python (line {exc.lineno}: {exc.msg}).") from None


# ----------------------------------------------------------------- ast_outline

OUTLINE_DESCRIPTION = (
    "Show the structure of a Python file without reading all of it: imports, "
    "module-level constants, and every class, function and method with its line "
    "range, signature and first docstring line.\n\n"
    "Use it BEFORE editing a Python file, to see what already exists and to get the "
    "exact symbol names that ast_edit needs (methods are 'ClassName.method'). Use it "
    "AFTER editing to confirm the structure is what you intended. It is much cheaper "
    "than read_file for large files; use read_file when you need the bodies.\n\n"
    "Python (.py) only. Fails with the syntax error if the file does not parse. "
    "Read-only; `path` is relative to the workspace root."
)

OUTLINE_SCHEMA = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "description": "Python file path relative to the workspace root."}
    },
    "required": ["path"],
    "additionalProperties": False,
}


def _ast_outline(tool_input: dict[str, Any]) -> str:
    raw_path = require_str(tool_input, "path")
    _, text, tree = _load(raw_path)
    out = [f"{raw_path} ({len(text.splitlines())} lines)"]

    doc = _first_line(ast.get_docstring(tree))
    if doc:
        out.append(f'module docstring: "{doc}"')

    imports = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    if imports:
        out.append(f"imports: {len(imports)} (lines {imports[0].lineno}-{imports[-1].end_lineno})")

    for node in tree.body:
        targets: list[str] = []
        if isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            targets = [node.target.id]
        if targets:
            out.append(f"L{node.lineno}  {', '.join(targets)} = ...")

    for sym in _symbols(tree.body):
        depth = sym.qname.count(".")
        doc = _first_line(ast.get_docstring(sym.node))
        tail = f'  - "{doc}"' if doc else ""
        out.append(f"L{sym.start}-{sym.end}  {'  ' * depth}{_signature(sym)}{tail}")
    return "\n".join(out)


AST_OUTLINE = Tool("ast_outline", OUTLINE_DESCRIPTION, OUTLINE_SCHEMA, _ast_outline)


# ----------------------------------------------------------------- ast_edit

EDIT_DESCRIPTION = (
    "Edit a Python file by SYMBOL instead of by text: replace, insert next to, or "
    "delete a function, method or class, or add an import. The rest of the file "
    "(comments, formatting, other code) is left exactly as it was.\n\n"
    "Operations (`operation`):\n"
    "- replace: `symbol` is replaced by `code`. `code` must be exactly one function or "
    "class definition with the SAME name as the symbol (decorators allowed). Write it "
    "at column 0; indentation for methods is added for you.\n"
    "- insert_after / insert_before: add `code` (any valid statements, e.g. new "
    "functions or methods) next to `symbol`, at the same indentation level.\n"
    "- delete: remove `symbol`.\n"
    "- add_import: add import statement(s) from `code` after the existing imports; "
    "duplicates are skipped. `symbol` is not used.\n\n"
    "`symbol` is a name from ast_outline: 'func' or 'ClassName.method'.\n\n"
    "Safety: the result is re-parsed; if it would not be valid Python, nothing is "
    "written and you get the error. Ambiguous symbols (defined twice) are rejected.\n\n"
    "When to use: modifying an existing .py file. For a NEW file, or a whole-file "
    "rewrite, or any non-Python language, use write_file. Python only. It does not run "
    "or test the code."
)

EDIT_SCHEMA = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "description": "Python file path relative to the workspace root."},
        "operation": {
            "type": "string",
            "enum": ["replace", "insert_after", "insert_before", "delete", "add_import"],
        },
        "symbol": {
            "type": "string",
            "description": "Target symbol, e.g. 'create_user' or 'UserRepo.find_by_id'. Not used by add_import.",
        },
        "code": {
            "type": "string",
            "description": "New source (not needed for delete). Written at column 0; indentation is applied for you.",
        },
    },
    "required": ["path", "operation"],
    "additionalProperties": False,
}


def _indent(code: str, cols: int) -> list[str]:
    return textwrap.indent(code, " " * cols).split("\n")


def _comment_block_start(lines: list[str], start: int) -> int:
    """1-based line where the comment lines directly above `start` begin."""
    i = start - 1  # 0-based index of the anchor's first line
    while i > 0 and lines[i - 1].lstrip().startswith("#"):
        i -= 1
    return i + 1


def _blank_collapse(lines: list[str], at: int) -> None:
    """After deleting lines at index `at`, avoid leaving 3+ blank lines in a row."""
    while at < len(lines) and at > 1 and not lines[at].strip() and not lines[at - 1].strip() and not lines[at - 2].strip():
        del lines[at]


def _add_import(tree: ast.Module, lines: list[str], code: str) -> tuple[list[str], str]:
    snippet, parsed = _clean_snippet(code, "code")
    new = [n for n in parsed.body]
    if not new or not all(isinstance(n, (ast.Import, ast.ImportFrom)) for n in new):
        raise ToolError("add_import 'code' must contain only import statements.")
    existing = {ast.unparse(n) for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))}
    to_add, skipped = [], []
    for n in new:
        (skipped if ast.unparse(n) in existing else to_add).append(ast.unparse(n))
        existing.add(ast.unparse(n))
    if not to_add:
        return lines, f"No change: import(s) already present ({', '.join(skipped)})."

    top_imports = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    is_future = all(s.startswith("from __future__") for s in to_add)
    docstring_node = tree.body[0] if tree.body and isinstance(tree.body[0], ast.Expr) and isinstance(
        getattr(tree.body[0], "value", None), ast.Constant) and isinstance(tree.body[0].value.value, str) else None
    if top_imports and not is_future:
        at = top_imports[-1].end_lineno  # insert after this line
        sep: list[str] = []
    elif docstring_node is not None:
        at, sep = docstring_node.end_lineno, [""]
    else:
        at, sep = 0, []
    block = to_add + ([""] if at == 0 and not top_imports and tree.body else [])
    lines[at:at] = sep + block
    msg = f"Added import(s): {', '.join(to_add)}."
    if skipped:
        msg += f" Skipped existing: {', '.join(skipped)}."
    return lines, msg


def _ast_edit(tool_input: dict[str, Any]) -> str:
    raw_path = require_str(tool_input, "path")
    op = tool_input.get("operation")
    if op not in {"replace", "insert_after", "insert_before", "delete", "add_import"}:
        raise ToolError("'operation' must be one of: replace, insert_after, insert_before, delete, add_import.")
    code = tool_input.get("code")
    if op != "delete" and (not isinstance(code, str) or not code.strip()):
        raise ToolError(f"'code' is required for operation '{op}'.")

    path, text, tree = _load(raw_path)
    newline = "\r\n" if "\r\n" in text else "\n"
    trailing = text.endswith(("\n", "\r\n"))
    lines = text.replace("\r\n", "\n").split("\n")
    if trailing:
        lines.pop()  # drop the empty element after the final newline

    if op == "add_import":
        lines, summary = _add_import(tree, lines, code)
    else:
        symbol = require_str(tool_input, "symbol")
        sym = _find(_symbols(tree.body), symbol, raw_path)
        col = sym.node.col_offset
        s0, e0 = sym.start - 1, sym.end  # 0-based slice [s0:e0]
        sep = 2 if col == 0 else 1
        old_range = f"lines {sym.start}-{sym.end}"

        if op == "replace":
            snippet, parsed = _clean_snippet(code, "code")
            want = symbol.rsplit(".", 1)[-1]
            if len(parsed.body) != 1 or not isinstance(parsed.body[0], _DEF) or parsed.body[0].name != want:
                raise ToolError(
                    f"For replace, 'code' must be exactly one function/class definition named '{want}'. "
                    "To add other code use insert_after/insert_before; to rename, delete then insert."
                )
            lines[s0:e0] = _indent(snippet, col)
            summary = f"Replaced '{symbol}' ({old_range})."
        elif op == "delete":
            del lines[s0:e0]
            _blank_collapse(lines, s0)
            summary = f"Deleted '{symbol}' ({old_range})."
        else:
            snippet, _ = _clean_snippet(code, "code")
            block = _indent(snippet, col)
            if op == "insert_after":
                lines[e0:e0] = [""] * sep + block
                summary = f"Inserted code after '{symbol}' ({old_range})."
            else:
                at = _comment_block_start(lines, sym.start) - 1
                lines[at:at] = block + [""] * sep
                summary = f"Inserted code before '{symbol}' ({old_range})."

    new_text = "\n".join(lines) + ("\n" if trailing else "")
    try:
        ast.parse(new_text)
    except SyntaxError as exc:
        raise ToolError(
            f"That edit would leave '{raw_path}' with invalid Python "
            f"(line {exc.lineno}: {exc.msg}). The file was NOT changed."
        ) from None
    if new_text != text.replace("\r\n", "\n"):
        atomic_write(path, new_text.replace("\n", newline).encode("utf-8"))
    return summary + " Run ast_outline to confirm the new structure."


AST_EDIT = Tool("ast_edit", EDIT_DESCRIPTION, EDIT_SCHEMA, _ast_edit)
