"""The engine reads no language by word list and tells the model no clinical threshold (owner spec, 2026-10-04).

The only hardcoded clinical content the engine may carry is the exercise registry, its instructions and its
videos. The model recognises condition, language, intent, role, risk, rehab domain and missing evidence; the
code holds functional safety contracts and the registry, and nothing else. Four structural guards hold that:

A. LEXICON - a collection of natural-language words or phrases that code uses to read text: matched against
   tokens or substrings of a string, intersected with a token set, or welded into a regular expression; or a
   table that is by construction a language table (entries in both Latin and Cyrillic script, or several
   multi-word phrases).
B. LETTER SET - a hardcoded subset of an alphabet (``frozenset("ыщ")``, ``ch in "ўқғҳ"``) used to tell
   languages apart. Allowed instead: a whole-script check (a Unicode block range or ``unicodedata``), which
   tells Latin from Cyrillic and nothing more.
C. KEYWORD REGEX - a regular expression whose alternation offers two or more natural-language words
   (``(?:safety|stop)``): a word list that routes behaviour, written as a pattern.
D. CLINICAL EXAMPLE IN MODEL-FACING TEXT - a numeric threshold (comparator before a number, a score out of a
   maximum, a percentage, an acronym before a numeric range, a number fused to an acronym) or a named
   instrument (a run of capitalised words inside a sentence) in a system prompt or tool schema the engine
   sends. The texts are composed from the code that composes them, so no recorded corpus is needed.

No guard carries a clinical or language vocabulary of its own: each one decides by shape and use. What a
shape-only rule cannot tell apart is listed in NOT_ENGINE_LANGUAGE_READING below, each entry with the reason
the text it reads is not model or patient language (an SQL statement, a provider error, the registry's own
translation QA, a server-authored label). The items still owned by another wave are strict xfails that name
the file and the owner, so the build turns red the moment one is removed without its marker.
"""
from __future__ import annotations

import ast
import functools
import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import pytest
from tests._engine_scope import engine_python_files

ROOT = Path(__file__).resolve().parents[2]

# The permitted clinical content is the exercise registry, its instructions and its media, held by the
# DATABASE registry (exercise_library). S9c (2026-10-11): the Python copy these prefixes exempted
# (app/services/registries/, registry_index.py, video_registry.py) is deleted; nothing is exempt by path.
REGISTRY_PREFIXES: tuple[str, ...] = ()


@dataclass(frozen=True)
class Finding:
    guard: str
    path: str
    symbol: str
    line: int
    detail: str

    @property
    def key(self) -> tuple[str, str]:
        return self.path, self.symbol

    def __str__(self) -> str:
        return f"[{self.guard}] {self.path}:{self.line} {self.symbol}: {self.detail}"


# ── shape primitives ────────────────────────────────────────────────────────────────────────────────────

_APOSTROPHE = "'ʻʼ’‘`"
_WORD = re.compile(rf"[^\W\d_]+(?:[{_APOSTROPHE}\- ][^\W\d_]+){{0,3}}[{_APOSTROPHE}]?")


def _is_word(value: object) -> bool:
    """A lowercase natural-language word or short phrase: letters, inner apostrophes, hyphens or spaces."""
    return (
        isinstance(value, str)
        and value == value.strip()
        and value == value.lower()
        and bool(_WORD.fullmatch(value))
        and (sum(ch.isalpha() for ch in value) >= 2 or any(a in value for a in _APOSTROPHE))
    )


def _scripts(value: str) -> set[str]:
    found = set()
    for ch in value:
        if ch.isalpha():
            name = unicodedata.name(ch, "")
            found.add("cyrillic" if "CYRILLIC" in name else "latin" if "LATIN" in name else "other")
    return found


def _cased_letters(value: str) -> bool:
    return bool(value) and all(unicodedata.category(ch) in ("Ll", "Lu") for ch in value)


@functools.lru_cache(maxsize=1)
def _parsed_runtime() -> tuple[tuple[str, ast.Module], ...]:
    out = []
    for path in engine_python_files("app"):
        rel = path.relative_to(ROOT).as_posix()
        if not rel.startswith(REGISTRY_PREFIXES):
            out.append((rel, ast.parse(path.read_text(encoding="utf-8"))))
    return tuple(out)


# A sample under test replaces the runtime tree (see `_scan_source`); None means the engine's own app/.
_SAMPLE: list[tuple[str, ast.Module]] | None = None


def _runtime_files():
    return iter(_SAMPLE if _SAMPLE is not None else _parsed_runtime())


def _parents(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    out = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            out[child] = node
    return out


def _owner(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> str:
    """The name a finding is filed under: the enclosing function (qualified by its class), else the module-level
    assignment target, else <module>."""
    current, assigned, scopes = node, None, []
    while current in parents:
        current = parents[current]
        if assigned is None and isinstance(current, (ast.Assign, ast.AnnAssign)):
            targets = current.targets if isinstance(current, ast.Assign) else [current.target]
            for target in targets:
                if isinstance(target, (ast.Name, ast.Attribute)):
                    assigned = target.id if isinstance(target, ast.Name) else target.attr
                    break
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            scopes.append(current.name)
    if scopes:
        return ".".join(reversed(scopes))
    return assigned or "<module>"


def _collection_strings(node: ast.AST) -> list[str]:
    """Every string element of a collection literal, flattened through nested tuples, lists, sets, dicts and
    the frozenset/set/tuple/list/dict calls that wrap them. Not only top-level Constant elements: a table of
    pairs or a tuple of tuples is a collection too."""
    out: list[str] = []

    def walk(item: ast.AST) -> None:
        if isinstance(item, ast.Constant) and isinstance(item.value, str):
            out.append(item.value)
        elif isinstance(item, (ast.List, ast.Tuple, ast.Set)):
            for element in item.elts:
                walk(element)
        elif isinstance(item, ast.Dict):
            for part in (*item.keys, *item.values):
                if part is not None:
                    walk(part)
        elif isinstance(item, ast.Call) and isinstance(item.func, ast.Name) and item.func.id in {
            "frozenset", "set", "tuple", "list", "dict", "sorted", "enumerate",
        }:
            for arg in item.args:
                if not (isinstance(arg, ast.Constant) and isinstance(arg.value, str)):
                    walk(arg)
        elif isinstance(item, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            for gen in item.generators:
                walk(gen.iter)

    walk(node)
    return out


# ── guard A: lexicons ──────────────────────────────────────────────────────────────────────────────────

_STRING_METHODS = {
    "lower", "casefold", "upper", "title", "strip", "lstrip", "rstrip", "translate", "replace", "normalize",
    "findall", "finditer", "split", "splitlines", "rsplit",
}
_RE_CALLS = {"compile", "search", "match", "fullmatch", "findall", "finditer", "sub", "subn", "split", "escape"}


def _names_in(node: ast.AST) -> set[str]:
    return {sub.id for sub in ast.walk(node) if isinstance(sub, ast.Name)}


def _loops(tree: ast.AST):
    """(target names, iter expression, body nodes) for every for-statement and comprehension generator."""
    for node in ast.walk(tree):
        if isinstance(node, (ast.For, ast.AsyncFor)):
            yield _names_in(node.target), node.iter, node.body
        elif isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            body = [node.elt] if not isinstance(node, ast.DictComp) else [node.key, node.value]
            for gen in node.generators:
                yield _names_in(gen.target), gen.iter, [*body, *gen.ifs]


class _TextFlow:
    """Which expressions of a module carry text read from a string. `names` hold a string or part of one (a
    string method applied, a module function returning one, a name bound to one, a loop over one); `tokens`
    hold the pieces a tokenizer cut out of one (findall, finditer, split)."""

    _TOKENIZERS = {"findall", "finditer", "split", "rsplit", "splitlines"}

    def __init__(self, tree: ast.Module) -> None:
        self.functions: set[str] = {"str"}
        self.names: set[str] = set()
        self.tokens: set[str] = set()
        defs = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        for _ in range(4):
            for fn in defs:
                if any(isinstance(r, ast.Return) and r.value is not None and self.carries(r.value)
                       for r in ast.walk(fn)):
                    self.functions.add(fn.name)
            for node in ast.walk(tree):
                if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
                    targets = set()
                    for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                        targets |= _names_in(target)
                    if self.carries(node.value):
                        self.names |= targets
                    if self.tokenized(node.value):
                        self.tokens |= targets
            for targets, iterable, _body in _loops(tree):
                if self.carries(iterable):
                    self.names |= targets
                if self.tokenized(iterable):
                    self.tokens |= targets

    def carries(self, node: ast.AST) -> bool:
        for sub in ast.walk(node):
            if isinstance(sub, ast.Call):
                if isinstance(sub.func, ast.Attribute) and sub.func.attr in _STRING_METHODS:
                    return True
                if isinstance(sub.func, ast.Name) and sub.func.id in self.functions:
                    return True
            if isinstance(sub, ast.Name) and sub.id in self.names | self.tokens:
                return True
        return False

    def tokenized(self, node: ast.AST) -> bool:
        for sub in ast.walk(node):
            if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and sub.func.attr in self._TOKENIZERS:
                return True
            if isinstance(sub, ast.Name) and sub.id in self.tokens:
                return True
        return False


def _aliases(tree: ast.Module) -> dict[str, set[str]]:
    """name -> the names its assigned value is built from (so a use of the derived name is a use of its source)."""
    out: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                if isinstance(target, ast.Name):
                    out.setdefault(target.id, set()).update(_names_in(node.value) - {target.id})
    return out


# How code reads text with a collection. TOKEN, ALGEBRA and PATTERN are unambiguous: the tokens of a string
# looked up in it, intersected with it, or its entries welded into a regular expression. SUBSTRING and VALUE
# (each entry searched for inside a string; a whole normalised string looked up in it) are also how code checks
# an enum or a dict key, so they count only for a collection shaped like language (see `_language_shaped`).
# CALL: a table of natural-language phrases whose entries are handed one by one to a call (a query per phrase).
TOKEN = "the tokens of a string looked up in it"
ALGEBRA = "intersected with the tokens of a string"
PATTERN = "entries welded into a regular expression"
SUBSTRING = "each entry searched for inside a string"
VALUE = "a whole normalised string looked up in it"
CALL = "each phrase handed to a call"


def _text_reading_names(tree: ast.Module, flow: _TextFlow) -> dict[str, set[str]]:
    used: dict[str, set[str]] = {}

    def mark(name: str, how: str) -> None:
        used.setdefault(name, set()).add(how)

    for targets, iterable, body in _loops(tree):
        iter_names = _names_in(iterable)
        for stmt in body:
            for sub in ast.walk(stmt):
                if isinstance(sub, ast.Compare) and isinstance(sub.left, ast.Name) and sub.left.id in targets:
                    for op, right in zip(sub.ops, sub.comparators):
                        if isinstance(op, (ast.In, ast.NotIn)) and flow.carries(right):
                            for name in iter_names:
                                mark(name, SUBSTRING)
                if isinstance(sub, ast.Call) and _names_in(sub) & targets:
                    func = sub.func
                    if isinstance(func, ast.Attribute) and func.attr in _RE_CALLS:
                        for name in iter_names:
                            mark(name, PATTERN)
                    elif not (isinstance(func, ast.Attribute) and func.attr in _STRING_METHODS | {"append", "add", "get"}):
                        for name in iter_names:
                            mark(name, CALL)
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare):
            for op, right in zip(node.ops, node.comparators):
                if isinstance(op, (ast.In, ast.NotIn)) and isinstance(right, ast.Name):
                    if flow.tokenized(node.left):
                        mark(right.id, TOKEN)
                    elif flow.carries(node.left):
                        mark(right.id, VALUE)
        looked_up = None
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "get"
            and isinstance(node.func.value, ast.Name)
            and node.args
        ):
            looked_up = (node.func.value.id, node.args[0])
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name):
            looked_up = (node.value.id, node.slice)
        if looked_up:
            name, key = looked_up
            if flow.tokenized(key):
                mark(name, TOKEN)
            elif flow.carries(key):
                mark(name, VALUE)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitAnd):
            pair = (node.left, node.right)
            for side, other in (pair, pair[::-1]):
                if isinstance(side, ast.Name) and flow.tokenized(other):
                    mark(side.id, ALGEBRA)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in {
            "intersection", "isdisjoint", "issubset", "issuperset",
        }:
            parts = (node.func.value, *node.args)
            if any(flow.tokenized(p) for p in parts):
                for part in parts:
                    if isinstance(part, ast.Name):
                        mark(part.id, ALGEBRA)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            func = node.func
            joins_alternation = (
                func.attr == "join" and isinstance(func.value, ast.Constant) and "|" in str(func.value.value)
            )
            calls_re = func.attr in _RE_CALLS and isinstance(func.value, ast.Name) and func.value.id == "re"
            if calls_re or joins_alternation:
                for arg in node.args:
                    for name in _names_in(arg):
                        mark(name, PATTERN)
    # A use of a name built from a collection is a use of the collection.
    aliases = _aliases(tree)
    for _ in range(4):
        for name, hows in list(used.items()):
            for source in aliases.get(name, ()):
                for how in list(hows):
                    mark(source, how)
    return used


def _language_shaped(words: list[str]) -> str | None:
    """Why a collection of words is natural language rather than an enum or a set of keys: entries in two
    scripts, multi-word phrases, or letter-apostrophe forms. An enum is one script, one word per entry."""
    scripts = set().union(*(_scripts(w) for w in words)) if words else set()
    if {"latin", "cyrillic"} <= scripts:
        return "Latin and Cyrillic entries"
    phrases = sum(" " in w for w in words)
    if phrases >= 2:
        return f"{phrases} multi-word phrases"
    if sum(any(a in w for a in _APOSTROPHE) for w in words) >= 2:
        return "letter-apostrophe forms"
    return None


def _lookup_strings(node: ast.AST) -> list[str]:
    """The strings a lookup can match: a dict's keys, otherwise every element."""
    if isinstance(node, ast.Dict):
        return [k.value for k in node.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)]
    return _collection_strings(node)


def lexicon_findings() -> list[Finding]:
    findings: list[Finding] = []
    for rel, tree in _runtime_files():
        parents = _parents(tree)
        flow = _TextFlow(tree)
        candidates: list[tuple[ast.AST, str, str]] = []
        for node in ast.walk(tree):
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                names = [t.id if isinstance(t, ast.Name) else t.attr for t in targets
                         if isinstance(t, (ast.Name, ast.Attribute))]
                if names:
                    scope = _owner(node, parents)
                    label = names[0] if scope in ("<module>", names[0]) else f"{scope}.{names[0]}"
                    candidates.append((node.value, names[0], label))
            if isinstance(node, ast.Compare):
                for op, right in zip(node.ops, node.comparators):
                    if isinstance(op, (ast.In, ast.NotIn)) and isinstance(right, (ast.Set, ast.List, ast.Tuple, ast.Dict)):
                        candidates.append((right, f"<inline:{id(right)}>", _owner(node, parents)))
            if isinstance(node, (ast.For, ast.comprehension)) and isinstance(node.iter, (ast.Set, ast.List, ast.Tuple)):
                candidates.append((node.iter, f"<loop:{id(node.iter)}>", _owner(node.iter, parents)))
        reading = _text_reading_names(tree, flow)
        for node in ast.walk(tree):
            if isinstance(node, ast.Compare):
                for op, right in zip(node.ops, node.comparators):
                    if isinstance(op, (ast.In, ast.NotIn)):
                        key = f"<inline:{id(right)}>"
                        if flow.tokenized(node.left):
                            reading.setdefault(key, set()).add(TOKEN)
                        elif flow.carries(node.left):
                            reading.setdefault(key, set()).add(VALUE)
        for targets, iterable, body in _loops(tree):
            if any(
                isinstance(sub, ast.Compare) and isinstance(sub.left, ast.Name) and sub.left.id in targets
                and any(flow.carries(c) for c in sub.comparators)
                for stmt in body for sub in ast.walk(stmt)
            ):
                reading.setdefault(f"<loop:{id(iterable)}>", set()).add(SUBSTRING)
        for value, name, label in candidates:
            hows = reading.get(name)
            if not hows:
                continue
            every = _collection_strings(value)
            words = [s for s in every if _is_word(s)]
            keys = [s for s in _lookup_strings(value) if _is_word(s)]
            if len(words) < 4 or len(words) < 0.6 * len(every):
                continue
            shape = _language_shaped(keys)
            why = sorted(hows & {TOKEN, ALGEBRA, PATTERN})
            if shape and len(keys) >= 4:
                why += sorted(hows & {SUBSTRING, VALUE})
            if CALL in hows and sum(" " in w for w in words) >= 2:
                why.append(CALL)
            if why:
                findings.append(
                    Finding("A-lexicon", rel, label, getattr(value, "lineno", 0),
                            f"{len(words)} words{', ' + shape if shape else ''}; {'; '.join(why)}; e.g. {words[:4]}")
                )
    return findings


# ── guard B: letter sets ───────────────────────────────────────────────────────────────────────────────

def _letters_of(node: ast.AST) -> str | None:
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in {"frozenset", "set", "tuple", "list"}
        and len(node.args) == 1
    ):
        node = node.args[0]
    if isinstance(node, ast.Constant) and isinstance(node.value, str) and len(node.value) >= 2 and _cased_letters(node.value):
        return node.value
    if isinstance(node, (ast.Set, ast.List, ast.Tuple)) and len(node.elts) >= 2 and all(
        isinstance(e, ast.Constant) and isinstance(e.value, str) and len(e.value) == 1 and _cased_letters(e.value)
        for e in node.elts
    ):
        return "".join(e.value for e in node.elts)
    return None


def letter_set_findings() -> list[Finding]:
    """An alphabet subset tested against the characters of a string. A Unicode block range (`ord(ch)` against
    two numbers) or a `unicodedata` property is a whole-script check and is not a letter set."""
    findings: set[Finding] = set()
    for rel, tree in _runtime_files():
        parents = _parents(tree)
        flow = _TextFlow(tree)
        named = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                letters = _letters_of(node.value)
                if letters:
                    named[node.targets[0].id] = (node, letters)
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and node.left.id in flow.names):
                continue
            for op, right in zip(node.ops, node.comparators):
                if not isinstance(op, (ast.In, ast.NotIn)):
                    continue
                if isinstance(right, ast.Name) and right.id in named:
                    where, letters = named[right.id]
                    label = right.id
                else:
                    where, letters, label = node, _letters_of(right), _owner(node, parents)
                if letters:
                    findings.add(
                        Finding("B-letter-set", rel, label, where.lineno,
                                f"characters of a string tested against the alphabet subset {letters!r} "
                                f"({'/'.join(sorted(_scripts(letters)))})")
                    )
    return sorted(findings, key=lambda f: (f.path, f.line, f.symbol))


# ── guard C: keyword regexes ───────────────────────────────────────────────────────────────────────────

_PATTERN_CALLS = {"compile", "search", "match", "fullmatch", "findall", "finditer", "sub", "subn", "split"}


def _module_strings(tree: ast.Module) -> dict[str, str]:
    out: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            text = _resolve(node.value, out)
            if text is not None:
                out[node.targets[0].id] = text
    return out


def _resolve(node: ast.AST, names: dict[str, str]) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return names.get(node.id)
    if isinstance(node, ast.JoinedStr):
        parts = []
        for value in node.values:
            if isinstance(value, ast.Constant):
                parts.append(str(value.value))
            elif isinstance(value, ast.FormattedValue):
                parts.append(_resolve(value.value, names) or "X")
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _resolve(node.left, names), _resolve(node.right, names)
        if left is not None or right is not None:
            return (left or "X") + (right or "X")
    return None


def _alternations(pattern: str) -> list[list[str]]:
    """The alternatives of every group (and of the top level), each reduced to its literal text: anchors,
    word boundaries and lookarounds dropped, an optional single letter or optional group dropped, a
    whitespace class read as a space. An alternative holding anything else keeps a marker and is no word."""
    stack: list[dict] = [{"kind": "group", "alts": [[]]}]
    groups: list[list[str]] = []
    i = 0

    def current() -> list[str]:
        return stack[-1]["alts"][-1]

    while i < len(pattern):
        c = pattern[i]
        if c == "\\" and i + 1 < len(pattern):
            esc = pattern[i: i + 2]
            i += 2
            if esc in ("\\b", "\\B", "\\A", "\\Z"):
                continue
            if esc == "\\s":
                current().append(" ")
                if i < len(pattern) and pattern[i] in "*+?":
                    i += 1
                continue
            current().append(esc[1] if not esc[1].isalnum() else "\x00")
            continue
        if c == "[":
            j = i + 1
            if j < len(pattern) and pattern[j] == "^":
                j += 1
            if j < len(pattern) and pattern[j] == "]":
                j += 1
            while j < len(pattern) and pattern[j] != "]":
                j += 2 if pattern[j] == "\\" else 1
            current().append("\x00")
            i = j + 1
            continue
        if c == "(":
            kind, j = "group", i + 1
            if pattern.startswith("?", j):
                if pattern.startswith(("?=", "?!", "?<=", "?<!"), j):
                    kind = "look"
                    j += 3 if pattern.startswith(("?<=", "?<!"), j) else 2
                elif pattern.startswith("?P<", j):
                    j = pattern.index(">", j) + 1
                elif pattern.startswith("?:", j):
                    j += 2
                else:
                    m = re.match(r"\?[aiLmsux-]+([:)])", pattern[j:])
                    if m and m.group(1) == ")":
                        i = j + m.end()
                        continue
                    if m:
                        j += m.end()
            stack.append({"kind": kind, "alts": [[]]})
            i = j
            continue
        if c == ")" and len(stack) > 1:
            group = stack.pop()
            i += 1
            optional = i < len(pattern) and pattern[i] in "?*"
            if optional:
                i += 1
            if group["kind"] == "look":
                continue
            texts = ["".join(alt) for alt in group["alts"]]
            groups.append(texts)
            if not optional:
                current().append(texts[0] if len(texts) == 1 else "\x00")
            continue
        if c == "|":
            stack[-1]["alts"].append([])
            i += 1
            continue
        if c in "^$.":
            if c == ".":
                current().append("\x00")
            i += 1
            continue
        if c in "?*+" and current():
            if c in "?*":
                current().pop()
            i += 1
            continue
        if c == "{":
            j = pattern.find("}", i)
            i = j + 1 if j > 0 else i + 1
            continue
        current().append(c)
        i += 1
    groups.append(["".join(alt) for alt in stack[0]["alts"]])
    return groups


def keyword_regex_findings() -> list[Finding]:
    findings: list[Finding] = []
    for rel, tree in _runtime_files():
        parents = _parents(tree)
        names = _module_strings(tree)
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in _PATTERN_CALLS
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "re"
                and node.args
            ):
                continue
            pattern = _resolve(node.args[0], names)
            if not pattern:
                continue
            for alternatives in _alternations(pattern):
                words = [a.strip() for a in alternatives if _is_word(a.strip()) and len(a.strip()) >= 2]
                if len(words) >= 2:
                    findings.append(
                        Finding("C-keyword-regex", rel, _owner(node, parents), node.lineno,
                                f"alternation of words {words[:6]}")
                    )
                    break
    return findings


# ── guard D: clinical examples in model-facing text ────────────────────────────────────────────────────

def _schema_text(schema) -> list[str]:
    """Engine-authored strings of a tool schema; enum/const/pattern values are ids and grammar, not prose."""
    out: list[str] = []
    if isinstance(schema, dict):
        for key, value in schema.items():
            if key in ("enum", "const", "pattern"):
                continue
            out.extend(_schema_text(value))
    elif isinstance(schema, list):
        for value in schema:
            out.extend(_schema_text(value))
    elif isinstance(schema, str):
        out.append(schema)
    return out


def model_facing_texts() -> dict[str, str]:
    """The system prompts and tool schemas of Call 1, Call 2, Call 3 and the bounded repair, composed by the
    same code that composes the requests (candidate_pipeline._assess/_author, verification.verify/_repair)."""
    from app.features.plan_generation.application import llm_functions as lf
    from app.features.plan_generation.application.assessment_source_contract import assessment_schema
    from app.features.plan_generation.application.recommendation_coverage import COVERAGE_PROMPT, coverage_schema

    texts = {
        "call1.system": lf.ASSESS_PATIENT_CONTEXT_PROMPT,
        "call2.system": lf.AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT,
        "call3.system": lf.VERIFY_COMPLETE_ARTIFACT_PROMPT + "\n" + COVERAGE_PROMPT,
        "repair.system": lf.REPAIR_REJECTED_ARTIFACT_PATHS_PROMPT,
    }
    from app.features.plan_generation.application.pipeline.registry_orchestration import (
        author_schema_for_needs,
    )

    _needs = [{"need_id": "n1", "query": "q", "candidates": [{"exercise_id": "R1", "rank": 1, "has_video": False}]}]
    schemas = {
        "call2.schema.by_need": author_schema_for_needs(lf.GROUNDED_REHAB_PLAN_SCHEMA, _needs),
        "call1.schema": assessment_schema(()),
        "call1.schema.explicit_needs": assessment_schema((), allow_no_external_queries=True, explicit_need_states=True),
        "call2.schema": lf.GROUNDED_REHAB_PLAN_SCHEMA,
        "call2.schema.wire": lf.plan_tool_schema(),
        "call3.schema": lf.ARTIFACT_VERIFICATION_SCHEMA,
        "call3.schema.coverage": coverage_schema(lf.ARTIFACT_VERIFICATION_SCHEMA, ()),
        "repair.schema": lf.ARTIFACT_REPAIR_SCHEMA,
    }
    for name, schema in schemas.items():
        texts[name] = "\n".join(_schema_text(schema))
    # The second system block of every call: the deployed staging policy bundle, as `_policy_block` sends it.
    from app.features.plan_generation.policy.bundle import bundle_from_payload

    bundle = ROOT / "policy_bundles" / "uzcure-rehab-policy-2026-10-03.staging.json"
    payload = bundle_from_payload(json.loads(bundle.read_text(encoding="utf-8"))).canonical_payload()
    texts["policy.block"] = "\n".join(_schema_text(payload))
    return texts


_UPPER = "A-ZА-ЯЁЎҚҒҲ"
_LOWER = "a-zа-яёўқғҳ"
CLINICAL_EXAMPLE_SHAPES = {
    # A comparator before a number with a scale or unit: '<4/10', '>6/10', '≥ 90 %'.
    "threshold": re.compile(r"[<>≤≥]=?\s*\d+(?:[.,]\d+)?\s*(?:/\s*\d+|%|[^\W\d_]{1,4}\b)"),
    # A score out of a maximum: '4/10'.
    "score": re.compile(r"(?<![\w/])\d+(?:[.,]\d+)?\s*/\s*\d+(?![\w/])"),
    # Any percentage: '40-60%'.
    "percentage": re.compile(r"\d\s*%"),
    # An acronym before a numeric range: 'RPE 11-13'.
    "acronym_range": re.compile(rf"(?<!\w)[{_UPPER}]{{2,}}\w*\s*\d+(?:[.,]\d+)?\s*[-–—]\s*\d+"),
    # A number fused to an acronym or a unit: '1RM', '6MWT', '48h'.
    "fused_unit": re.compile(rf"(?<![\w.])\d+(?:[{_UPPER}]{{2,}}|[{_LOWER}]{{1,2}})(?![\w])"),
    # A run of capitalised words inside a sentence: a named instrument ('Berg Balance Scale', 'Timed Up and Go').
    "named_instrument": re.compile(
        rf"(?:(?<=[{_LOWER},;] )|(?<=\())[{_UPPER}][{_LOWER}]+(?:\s+(?:[{_LOWER}]{{1,3}}\s+)?[{_UPPER}][{_LOWER}]+){{2,}}"
    ),
    # A numbered compound followed by a name: '6-minute walk test'.
    "numbered_name": re.compile(rf"(?<![\w-])\d+-[{_LOWER}]{{3,}}(?:\s+[{_LOWER}]+){{2}}(?=[),.;])"),
}
_ORDINAL = re.compile(r"\d+(?:st|nd|rd|th)$")


def clinical_example_findings(texts: dict[str, str] | None = None) -> list[Finding]:
    findings: list[Finding] = []
    for name, text in (texts or model_facing_texts()).items():
        for shape, pattern in CLINICAL_EXAMPLE_SHAPES.items():
            for match in pattern.finditer(text):
                if shape == "fused_unit" and _ORDINAL.fullmatch(match.group(0)):
                    continue
                context = " ".join(text[max(0, match.start() - 60): match.end() + 40].split())
                findings.append(Finding("D-clinical-example", name, shape, 0, f"{match.group(0)!r} in ...{context}..."))
    return findings


# ── what a shape cannot tell apart: text that is not model or patient language ───────────────────────────
#
# Each entry reads text that is neither the model's output nor the patient's record language being
# identified: the registry's own translation QA (the registry is the permitted clinical content), input
# de-identification (a privacy contract), a provider's error strings, the server's own labels, machine ids.
# Keyed by (file, symbol); `test_every_exemption_still_names_code_that_exists` keeps the list honest.

NOT_ENGINE_LANGUAGE_READING: dict[tuple[str, str], str] = {
    ("app/core/exercise_locale.py", "_IMPERIAL"): "registry translation QA (incomplete_translations): imperial units in the registry's own English instruction",
    ("app/core/exercise_locale.py", "_SECONDS_AS_NUMBER"): "registry translation QA (incomplete_translations) over the registry's own Uzbek instruction",
    ("app/core/exercise_locale.py", "_BEFORE"): "registry translation QA (incomplete_translations): registry English vs its Russian translation",
    ("app/core/exercise_locale.py", "_RU_BARE_DO"): "registry translation QA (incomplete_translations): registry English vs its Russian translation",
    ("app/core/exercise_locale.py", "_NATIVE_TS_AS_TSE"): "registry translation QA: Uzbek Cyrillic orthography of the registry's own instruction",
    ("app/core/language_utils.py", "SUPPORTED_LANGUAGES"): "the ISO codes the product supports, validated as codes; reads no text's language",
    ("app/core/language_utils.py", "_ALIAS_MAP"): "a language NAME or code a user selects, mapped to its ISO code; reads no text's language",
    ("app/core/phi_deid.py", "_LABELED_NAME"): "input de-identification (privacy contract) of the clinician's record before Call 1",
    ("app/core/phi_deid.py", "_LABELED_PATIENT"): "input de-identification (privacy contract) of the clinician's record before Call 1",
    ("app/core/phi_deid.py", "_DEMOGRAPHIC_SPAN"): "input de-identification (privacy contract) of the clinician's record before Call 1",
    ("app/core/phi_deid.py", "_LABELED_ID"): "input de-identification (privacy contract) of the clinician's record before Call 1",
    ("app/core/phi_deid.py", "_LABELED_BIRTH_DATE"): "input de-identification (privacy contract): a labelled date of birth is an identifier, never forwarded",
    ("app/core/phi_deid.py", "_LABELED_ADDRESS"): "input de-identification (privacy contract): a labelled home address is an identifier, never forwarded",
    ("app/core/phi_deid.py", "_DATE_ALPHA"): "input de-identification (privacy contract): calendar month abbreviations of a date",
    ("app/core/phi_deid.py", "_UNIT_AFTER"): "input de-identification (privacy contract): a unit after a number marks a measurement, not an identifier",
    ("app/features/plan_generation/application/candidate_runner.py", "_without_paths"): "strips the server's own finding-detail labels ('paths:', 'at:'), not model text",
    ("app/features/plan_generation/application/pipeline/plan_metadata.py", "_IDENTIFIER"): "citation id prefixes ('policy:', 'guideline:'): machine identifiers",
    # S1 (b275c49) moved the loader's inline markers into approval_problems' module constant, the one
    # approval list the loader and scripts/policy_bundle_hash.py --check share; same content, same reason.
    ("app/features/plan_generation/infrastructure/configured_policy.py", "UNAPPROVED_METADATA_MARKERS"): "the signed policy bundle's own approval metadata (a functional approval contract)",
    ("app/services/llm_error_classifier.py", "_TRANSIENT_KEYWORDS"): "provider SDK / HTTP error strings, not model or patient text",
    ("app/services/llm_error_classifier.py", "_ACCOUNT_UNAVAILABLE_MARKERS"): "provider SDK / HTTP error strings, not model or patient text",
    ("app/services/llm_error_classifier.py", "_STATED_STATUS"): "provider SDK / HTTP error strings, not model or patient text",
}


# ── items this guard fails on that another wave owns (strict xfail) ──────────────────────────────────────
#
# A strict xfail fails the build twice over: while the item exists the test xfails (the item is visible in
# every run), and the day the item is removed the test passes, which strict turns into a failure until the
# marker is deleted with it. SPEC-X1..X5 are the audit's items owned by wave B; NEW-* are items of the same
# class this guard found that were not in the audit, unassigned until the lead assigns them.

_LC = "app/features/plan_generation/infrastructure/language_check.py"
# Host code this repository carries only because a HOST module imports it (host-integration/host_import_contract.json):
# restored byte-identical so the assembled backend does not break, never imported by the generation engine
# (test_the_engine_never_imports_host_only_code, test_host_features_stay_outside_the_engine.py). Host features are
# outside the engine's scope (owner, postponed).
HOST_ONLY_OUTSIDE_ENGINE: dict[str, str] = {
    "app/domain/exercise_frequency.py": "host app/api/endpoints/plan_exercises.py:21 (via exercise_schedule) reads a "
                                         "doctor's edited frequency text on a manual draft; the engine reads only the "
                                         "structured days_per_week integer",
}
HOST_ONLY_SYMBOLS: dict[tuple[str, str], str] = {
    ("app/services/cached_evidence_store.py", "bulk_ingest_common_conditions.CONDITIONS"):
        "host admin_evidence_cache.py:69 and background_scheduler.py:495 weekly pre-ingest (ledger EV-10/OM-58, host)",
    ("app/services/prescription_time.py", "_DAILY_COUNTS"): "host reminder parser for existing doctor-entered labels; outside the generation path",
    ("app/services/prescription_time.py", "_DAILY"): "host reminder parser for existing doctor-entered labels; outside the generation path",
    ("app/services/prescription_time.py", "_WEEKDAYS"): "host reminder parser for existing doctor-entered labels; outside the generation path",
    ("app/services/prescription_time.py", "_AS_NEEDED"): "host reminder parser for existing doctor-entered labels; outside the generation path",
    ("app/services/prescription_time.py", "exact_cadence"): "host reminder parser for existing doctor-entered labels; outside the generation path",
    ("app/services/prescription_time.py", "explicit_open_course"): "host reminder parser for existing doctor-entered labels; outside the generation path",
    ("app/services/prescription_time.py", "_LIST_SEPARATOR"): "host reminder parser for existing doctor-entered labels; outside the generation path",
    ("app/services/prescription_time.py", "_DOSE_QUALIFIER"): "host reminder parser for existing doctor-entered labels; outside the generation path",
    ("app/services/prescription_time.py", "NUMERALS"): "host reminder parser for existing doctor-entered labels; outside the generation path",
    ("app/services/eb_ingestion_service.py", "SPECIALTY_QUERIES"): "host feature outside the engine closure (doctor evidence feed); owner scope postponed; not on the generation path",
    ("app/services/eb_ingestion_service.py", "EBIngestionService._check_urgency.urgent_keywords"): "host feature outside the engine closure (doctor evidence feed); owner scope postponed; not on the generation path",
}


# B2B removed the last NEW items (absence-predicate, orthography-english removed from the code;
# prescription-time and eb-ingestion are host code, exempted above). A newly found item goes here as a
# strict xfail with its owner, and leaves with its item.
PENDING: dict[str, dict] = {}


@functools.lru_cache(maxsize=1)
def _engine_findings() -> tuple[Finding, ...]:
    return tuple(lexicon_findings() + letter_set_findings() + keyword_regex_findings())


def _all_code_findings() -> list[Finding]:
    if _SAMPLE is not None:
        return lexicon_findings() + letter_set_findings() + keyword_regex_findings()
    return list(_engine_findings())


def _unexpected(findings: list[Finding]) -> list[Finding]:
    pending = set().union(*(item["keys"] for item in PENDING.values()))
    return [f for f in findings if f.key not in NOT_ENGINE_LANGUAGE_READING and f.key not in pending
            and f.path not in HOST_ONLY_OUTSIDE_ENGINE and f.key not in HOST_ONLY_SYMBOLS]


def test_no_language_lexicon_letter_set_or_keyword_regex_in_the_engine():
    found = _unexpected(_all_code_findings())
    assert found == [], "word lists, alphabet subsets or keyword regexes reading text:\n" + "\n".join(map(str, found))


def test_model_facing_prompts_and_schemas_carry_no_clinical_example():
    found = clinical_example_findings()
    assert found == [], "clinical thresholds or named instruments in model-facing text:\n" + "\n".join(map(str, found))


def test_every_exemption_still_names_code_that_exists():
    """An exemption whose code is gone is dead weight that could later hide a new item under an old name."""
    keys = {f.key for f in _all_code_findings()}
    stale = sorted(set(NOT_ENGINE_LANGUAGE_READING) - keys)
    assert stale == [], f"exemptions with nothing left to exempt: {stale}"


def test_no_pending_engine_independence_waiver_remains():
    """The last owned item is eliminated; adding another cannot exempt a finding."""
    assert PENDING == {}, "Engine-independence findings must be fixed, never hidden in a pending waiver"


def test_a_pending_entry_cannot_silently_reopen_the_waiver_backlog(monkeypatch):
    monkeypatch.setitem(PENDING, "regression-probe", {"keys": set(), "reason": "synthetic probe"})
    with pytest.raises(AssertionError, match="must be fixed"):
        test_no_pending_engine_independence_waiver_remains()


# ── each guard catches its own shape (so a green run means absence, not blindness) ──────────────────────

def _scan_source(source: str) -> list[Finding]:
    global _SAMPLE
    _SAMPLE = [("sample.py", ast.parse(source))]
    try:
        return _all_code_findings()
    finally:
        _SAMPLE = None


@pytest.mark.parametrize(
    "source,guard",
    [
        # tokens of a string looked up in a word set
        ('_M = frozenset({"the","and","with","for"})\ndef f(t):\n    w = t.split()\n    return sum(1 for x in w if x in _M)\n', "A-lexicon"),
        # tokens intersected with a word set
        ('import re\n_U = {"va","bilan","uchun","kerak"}\ndef f(t):\n    return bool(set(re.findall("[a-z]+", t)) & _U)\n', "A-lexicon"),
        # a whole normalised string looked up in a two-script table
        ('_T = ("daily", "every day", "каждый день", "har kuni")\ndef f(t):\n    v = t.strip().lower()\n    return v in _T\n', "A-lexicon"),
        # each phrase searched for inside a string
        ('_P = ["as needed", "when required", "on demand", "if needed"]\ndef f(t):\n    return any(p in t.lower() for p in _P)\n', "A-lexicon"),
        # a table of phrases, each handed to a call (a query per phrase)
        ('ROWS = [("knee pain", "exercise therapy"), ("low back pain", "physical therapy")]\nfor a, b in ROWS:\n    search(a, b)\n', "A-lexicon"),
        # entries welded into a regular expression
        ('import re\n_W = ("alpha", "beta", "gamma", "delta")\nPAT = re.compile("|".join(_W))\n', "A-lexicon"),
        # an alphabet subset tested against the characters of a string
        ('_R = frozenset("ыщ")\ndef f(t):\n    return any(ch in _R for ch in t.lower())\n', "B-letter-set"),
        ('def f(t):\n    return any(ch in "ўқғҳ" for ch in t.lower())\n', "B-letter-set"),
        # keyword regexes, literal or composed from a module-level fragment
        ('import re\n_K = re.compile(r"(?<![^\\W_])(?:safety|stop)(?![^\\W_])", re.I)\n', "C-keyword-regex"),
        ('import re\n_U = r"(?:week|hafta|нед)"\n_X = re.compile(rf"\\d+\\s*{_U}")\n', "C-keyword-regex"),
    ],
)
def test_each_guard_catches_its_shape(source, guard):
    assert guard in {f.guard for f in _scan_source(source)}


@pytest.mark.parametrize(
    "source",
    [
        'CYR = (0x0400, 0x04FF)\ndef f(ch):\n    return CYR[0] <= ord(ch) <= CYR[1]\n',
        'import unicodedata\ndef f(ch):\n    return "CYRILLIC" in unicodedata.name(ch, "")\n',
        'STATES = ("current", "historical", "unknown", "resolved")\ndef f(v):\n    return v.strip().lower() in STATES\n',
        'FIELDS = ("notes", "monitoring", "progression", "regression")\ndef f(row):\n    return [k for k in FIELDS if k in row]\n',
        'import re\n_ID = re.compile(r"^safety_alerts(?:\\.|$)")\n',
        'KEYS = ("exercise_id", "video_url", "start_date", "plan_status")\n',
    ],
)
def test_whole_script_checks_enums_and_paths_are_not_flagged(source):
    assert _scan_source(source) == []


@pytest.mark.parametrize(
    "text,shape",
    [
        ("criteria (e.g. 'Pain <4/10 at rest')", "threshold"),
        ("e.g. 'pain >6/10 persisting 48h'", "score"),
        ("e.g. 'low', '40-60% 1RM'", "percentage"),
        ("e.g. 'moderate', 'RPE 11-13'", "acronym_range"),
        ("load of 60% 1RM", "fused_unit"),
        ("names (Berg Balance Scale, Timed Up and Go)", "named_instrument"),
        ("such as a 6-minute walk test)", "numbered_name"),
        ("критерий (например, боль >6/10)", "threshold"),
        ("масалан, Борг Шкаласи Бўйича Баҳо", "named_instrument"),
    ],
)
def test_clinical_example_shapes_are_caught_in_any_plan_language(text, shape):
    assert shape in {f.symbol for f in clinical_example_findings({"sample": text})}


def test_model_facing_texts_cover_every_call():
    texts = model_facing_texts()
    assert {"call1.system", "call2.system", "call3.system", "repair.system", "policy.block"} <= set(texts)
    assert all(len(text) > 200 for text in texts.values()), {k: len(v) for k, v in texts.items()}
    assert json.dumps(texts, ensure_ascii=False)
