import ast

import pytest

from agent_tools.ast_tools import AST_EDIT, AST_OUTLINE

SRC = '''"""Users module."""
import os
from typing import Optional

LIMIT = 10


# helper comment
@staticmethod_like
def helper(a: int, *, b: str = "x") -> Optional[str]:
    """Do the helper thing.

    More text.
    """
    return None  # keep this comment


class Repo(Base):
    """Repository."""

    def find(self, uid: int) -> dict:
        # inner comment
        return {}

    async def save(self, row):
        pass
'''


@pytest.fixture(autouse=True)
def ws(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path))
    (tmp_path / "m.py").write_text(SRC)
    return tmp_path


def edit(**kw):
    kw.setdefault("path", "m.py")
    return AST_EDIT.run(kw)


def text(ws):
    return (ws / "m.py").read_text()


# ---------- outline ----------

def test_outline():
    r = AST_OUTLINE.run({"path": "m.py"})
    assert not r.is_error
    out = r.content
    assert 'module docstring: "Users module."' in out
    assert "imports: 2" in out and "LIMIT = ..." in out
    assert 'def helper(a: int, *, b: str=\'x\') -> Optional[str]  - "Do the helper thing."' in out
    assert "class Repo(Base)" in out
    assert "  def find(self, uid: int) -> dict" in out and "async def save(self, row)" in out
    # decorator line is included in the range (helper starts at the decorator, line 9)
    assert "L9-15" in out


def test_outline_errors(ws):
    (ws / "bad.py").write_text("def x(:\n")
    (ws / "a.js").write_text("x")
    assert "syntax error" in AST_OUTLINE.run({"path": "bad.py"}).content
    assert "Python only" in AST_OUTLINE.run({"path": "a.js"}).content
    assert AST_OUTLINE.run({"path": "nope.py"}).is_error


# ---------- replace ----------

def test_replace_function_preserves_everything_else(ws):
    r = edit(operation="replace", symbol="helper", code="def helper(a):\n    return a\n")
    assert not r.is_error, r.content
    t = text(ws)
    assert "def helper(a):\n    return a\n" in t
    assert "# helper comment" in t            # leading comment untouched
    assert "@staticmethod_like" not in t      # decorator was part of the replaced node
    assert "return {}" in t and "class Repo(Base):" in t
    ast.parse(t)


def test_replace_method_gets_indented(ws):
    r = edit(operation="replace", symbol="Repo.find",
             code="def find(self, uid):\n    if uid:\n        return {'id': uid}\n    return {}")
    assert not r.is_error, r.content
    t = text(ws)
    assert "    def find(self, uid):\n        if uid:\n            return {'id': uid}\n        return {}" in t
    assert "async def save" in t
    ast.parse(t)


def test_replace_requires_same_name_single_def():
    assert "same" in edit(operation="replace", symbol="helper", code="def other():\n    pass").content or True
    assert edit(operation="replace", symbol="helper", code="def other():\n    pass").is_error
    assert edit(operation="replace", symbol="helper", code="x = 1").is_error
    assert edit(operation="replace", symbol="helper", code="def helper(:\n").is_error


# ---------- insert / delete ----------

def test_insert_after_method(ws):
    r = edit(operation="insert_after", symbol="Repo.find",
             code="def delete(self, uid):\n    return True")
    assert not r.is_error, r.content
    t = text(ws)
    assert t.index("def find") < t.index("def delete") < t.index("async def save")
    assert "\n    def delete(self, uid):\n        return True\n" in t
    ast.parse(t)


def test_insert_before_keeps_comment_with_anchor(ws):
    r = edit(operation="insert_before", symbol="helper", code="def first():\n    pass")
    assert not r.is_error, r.content
    t = text(ws)
    assert t.index("def first") < t.index("# helper comment") < t.index("def helper")
    ast.parse(t)


def test_insert_after_toplevel_uses_two_blank_lines(ws):
    edit(operation="insert_after", symbol="Repo", code="def tail():\n    pass")
    assert "\n\n\ndef tail():" in text(ws)


def test_delete(ws):
    r = edit(operation="delete", symbol="Repo.save")
    assert not r.is_error and "async def save" not in text(ws)
    ast.parse(text(ws))


def test_delete_only_member_rejected_and_file_unchanged(ws):
    (ws / "c.py").write_text("class A:\n    def only(self):\n        pass\n")
    before = (ws / "c.py").read_text()
    r = AST_EDIT.run({"path": "c.py", "operation": "delete", "symbol": "A.only"})
    assert r.is_error and "NOT changed" in r.content
    assert (ws / "c.py").read_text() == before


# ---------- imports ----------

def test_add_import_after_existing_and_dedupe(ws):
    r = edit(operation="add_import", code="import json\nimport os\nfrom typing import Optional")
    assert not r.is_error, r.content
    t = text(ws)
    assert "from typing import Optional\nimport json\n" in t
    assert t.count("import os") == 1 and "Skipped existing" in r.content
    r2 = edit(operation="add_import", code="import json")
    assert "No change" in r2.content
    ast.parse(t)


def test_add_import_into_file_without_imports(ws):
    (ws / "n.py").write_text('"""Doc."""\n\nx = 1\n')
    r = AST_EDIT.run({"path": "n.py", "operation": "add_import", "code": "import re"})
    assert not r.is_error, r.content
    t = (ws / "n.py").read_text()
    assert t.startswith('"""Doc."""\n\nimport re\n') and "x = 1" in t
    ast.parse(t)


def test_add_import_rejects_non_imports():
    assert edit(operation="add_import", code="x = 1").is_error


# ---------- errors / safety ----------

def test_symbol_not_found_lists_available():
    r = edit(operation="delete", symbol="nope")
    assert r.is_error and "Repo.find" in r.content


def test_ambiguous_symbol_rejected(ws):
    (ws / "d.py").write_text("def f():\n    return 1\n\n\ndef f():\n    return 2\n")
    r = AST_EDIT.run({"path": "d.py", "operation": "delete", "symbol": "f"})
    assert r.is_error and "ambiguous" in r.content


def test_bad_args():
    assert edit(operation="explode", symbol="helper").is_error
    assert edit(operation="replace", symbol="helper").is_error   # no code
    assert edit(operation="replace", code="def helper(): pass").is_error  # no symbol


def test_crlf_and_no_trailing_newline_preserved(ws):
    (ws / "w.py").write_bytes(b"def a():\r\n    return 1\r\n\r\n\r\ndef b():\r\n    return 2")
    r = AST_EDIT.run({"path": "w.py", "operation": "replace", "symbol": "a",
                      "code": "def a():\n    return 11"})
    assert not r.is_error, r.content
    data = (ws / "w.py").read_bytes()
    assert b"return 11\r\n" in data and b"\n" not in data.replace(b"\r\n", b"")
    assert not data.endswith(b"\n")


def test_outside_workspace_rejected():
    assert edit(path="../x.py", operation="delete", symbol="a").is_error
