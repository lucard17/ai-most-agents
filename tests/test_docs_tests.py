"""Every `Test:` reference in docs/*.md names a test that exists (file, class, method), found by AST."""

import ast
import glob
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REF = re.compile(r"(?:panel/)?tests/[A-Za-z0-9_]+\.py(?:::[A-Za-z0-9_]+)*")


def _index(path):
    """{class: {methods}} of a test file plus module-level function names under ''."""
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    out = {"": set()}
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            out[node.name] = {n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out[""].add(node.name)
    return out


def _resolves(idx, rest):
    """`file`, `file::Class`, `file::Class::method`, or `file::method` (the class left out)."""
    if not rest:
        return True
    if len(rest) == 1:
        return rest[0] in idx or any(rest[0] in ms for ms in idx.values())
    return rest[1] in idx.get(rest[0], ())


def dangling():
    cache, bad = {}, []
    for doc in sorted(glob.glob(os.path.join(ROOT, "docs", "*.md"))):
        with open(doc, encoding="utf-8") as f:
            text = f.read()
        # a reference counts when it follows a `Test:`/`Tests:` marker, directly or in the list that continues it
        for m in re.finditer(r"Tests?:", text):
            end = text.find("\n\n", m.end())
            chunk = text[m.end(): end if end != -1 else len(text)]
            for ref in REF.findall(chunk):
                path, *rest = ref.split("::")
                full = os.path.join(ROOT, path)
                if not os.path.isfile(full):
                    bad.append((os.path.basename(doc), ref))
                    continue
                idx = cache.setdefault(full, _index(full))
                if not _resolves(idx, rest):
                    bad.append((os.path.basename(doc), ref))
    return sorted(set(bad))


class DocsTests(unittest.TestCase):
    def test_every_test_line_of_the_docs_names_an_existing_test(self):
        bad = dangling()
        self.assertEqual(bad, [], "dangling `Test:` references:\n" + "\n".join("%s: %s" % b for b in bad))


if __name__ == "__main__":
    unittest.main()
