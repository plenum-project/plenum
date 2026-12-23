"""The formula language (0.20.6; docs/data-quality.md, What Plenum misses;
plan.md, road to version 1, step 6: formulas, not programs).

A small language a person types: arithmetic and comparisons over a point's
samples. It can do nothing else. There is no assignment, no loop, no call
to anything but the three functions below, and no way to name a table or a
file, so a formula typed into a browser is safe to keep and to run.

    value > 85
    value = 0 and [Supply Fan Run Status] = on
    abs(change) > 5 and seconds < 120
    value < [Zone Air Temperature Setpoint] - 4
    value > 78 and hour >= 8 and hour < 18 and weekday <= friday
    average(60) > 85

What a formula can name:

    value       this sample's value (a bool is 1 or 0)
    previous    the sample before it
    change      value - previous
    seconds     seconds since the sample before it
    hour        the time of day of this sample, 0 up to 24, where the check
                says the hours are read (half past seven is 7.5) (0.35.0)
    weekday     the day of the week, monday (1) to sunday (7) (0.35.0)
    average(n)  the average of this point's value over the n minutes up to
                this sample (0.35.0)
    [A name]    the value, at that moment, of another point of the same
                equipment, meter or room: its name, or its Brick class
    on, off, true, false     1, 0, 1, 0
    monday ... sunday        1 ... 7

and + - * /, parentheses, = != < <= > >=, and or not, abs(x), min(a, b),
max(a, b).

A formula is parsed here once into a tree, checked (a condition must come
out true or false; arithmetic is on numbers), and turned into an
expression the data foundation runs. Nothing a person typed reaches the
store as text: names become columns Plenum chose, numbers are written out
again from their parsed value, and a `[name]` is looked up in the model.
Saved custom checks use it first; generated points will use the same.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

MAX_LENGTH = 500  # a check's formula; a virtual point's has its own (0.45.1)
MAX_REFS = 3
NAMES = ("value", "previous", "change", "seconds", "hour", "weekday")
CLOCK = ("hour", "weekday")  # read in a time zone, which the check gives
MAX_AVERAGE = 24 * 60  # minutes an average looks back, at most
MAX_AVERAGES = 2
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_CONSTANTS = {
    "on": 1.0,
    "off": 0.0,
    "true": 1.0,
    "false": 0.0,
    **{d: float(i) for i, d in enumerate(DAYS, 1)},
}
_FUNCTIONS = {"abs": 1, "min": 2, "max": 2}
_COMPARE = ("=", "!=", "<", "<=", ">", ">=")
_TOKEN = re.compile(
    r"\s*(?:(?P<num>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|\.\d+)"
    r"|(?P<ref>\[[^\[\]]+\])"
    r"|(?P<word>[A-Za-z_][A-Za-z_0-9]*)"
    r"|(?P<op><=|>=|!=|<>|==|[-+*/()<>=,]))"
)


class FormulaError(ValueError):
    """What is wrong with a formula, in words for the person who typed it."""


@dataclass
class Formula:
    text: str  # as Plenum writes it back: one spelling for one meaning
    tree: tuple
    refs: list[str] = field(default_factory=list)  # each [name], in the order first used
    type: str = "bool"  # bool: a condition; number: a value


def _tokens(text: str) -> list[tuple[str, str]]:
    out, at = [], 0
    text = text.rstrip()
    while at < len(text):
        m = _TOKEN.match(text, at)
        if m is None:
            raise FormulaError(f"not understood at: {text[at:].strip()[:20]!r}")
        at = m.end()
        kind = m.lastgroup
        out.append((kind, m.group(kind)))
    return out


class _Parser:
    def __init__(self, text: str, max_refs: int = MAX_REFS, this_point: bool = True):
        self.toks = _tokens(text)
        self.at = 0
        self.refs: list[str] = []
        self.averages: set[float] = set()
        self.max_refs = max_refs
        self.this_point = this_point

    def peek(self) -> tuple[str, str]:
        return self.toks[self.at] if self.at < len(self.toks) else ("end", "")

    def take(self) -> tuple[str, str]:
        t = self.peek()
        self.at += 1
        return t

    def word(self, w: str) -> bool:
        k, v = self.peek()
        if k == "word" and v.lower() == w:
            self.at += 1
            return True
        return False

    def op(self, *ops: str) -> str | None:
        k, v = self.peek()
        if k == "op" and v in ops:
            self.at += 1
            return v
        return None

    # or < and < not < comparison < + - < * / < unary < atom
    def either(self) -> tuple:
        left = self.both()
        while self.word("or"):
            left = ("or", left, self.both())
        return left

    def both(self) -> tuple:
        left = self.negation()
        while self.word("and"):
            left = ("and", left, self.negation())
        return left

    def negation(self) -> tuple:
        if self.word("not"):
            return ("not", self.negation())
        return self.comparison()

    def comparison(self) -> tuple:
        left = self.sum()
        op = self.op("=", "==", "!=", "<>", "<", "<=", ">", ">=")
        if op is None:
            return left
        op = {"==": "=", "<>": "!="}.get(op, op)
        right = self.sum()
        if self.op("=", "==", "!=", "<>", "<", "<=", ">", ">="):
            raise FormulaError("compare two things at a time: write a < b and b < c")
        return (op, left, right)

    def sum(self) -> tuple:
        left = self.product()
        while (op := self.op("+", "-")) is not None:
            left = (op, left, self.product())
        return left

    def product(self) -> tuple:
        left = self.unary()
        while (op := self.op("*", "/")) is not None:
            left = (op, left, self.unary())
        return left

    def unary(self) -> tuple:
        if self.op("-"):
            return ("neg", self.unary())
        self.op("+")
        return self.atom()

    def atom(self) -> tuple:
        kind, v = self.take()
        if kind == "num":
            return ("num", float(v))
        if kind == "ref":
            name = " ".join(v[1:-1].split())
            if not name:
                raise FormulaError("[] names nothing")
            known = [r.lower() for r in self.refs]
            if name.lower() not in known:
                if len(self.refs) >= self.max_refs:
                    raise FormulaError(f"a formula names at most {self.max_refs} other points")
                self.refs.append(name)
                known.append(name.lower())
            return ("ref", known.index(name.lower()))
        if kind == "op" and v == "(":
            inner = self.either()
            if not self.op(")"):
                raise FormulaError("a ( is not closed")
            return inner
        if kind == "word":
            low = v.lower()
            if low in _CONSTANTS:
                return ("num", _CONSTANTS[low])
            if low in NAMES:
                if not self.this_point:
                    raise FormulaError(
                        f"{low!r} is for a check, which looks at one point's samples: here, "
                        "name each point the value is made of in [square brackets]"
                    )
                return ("name", low)
            if low == "average":
                if not self.this_point:
                    raise FormulaError("average is for a check, which looks at one point")
                said = "average takes minutes: average(60) is the last hour's"
                if not self.op("("):
                    raise FormulaError(said)
                kind, n = self.take()
                if kind != "num" or not self.op(")"):
                    raise FormulaError(said)
                minutes = float(n)
                if not 1 <= minutes <= MAX_AVERAGE:
                    raise FormulaError(f"an average is over 1 to {MAX_AVERAGE:,} minutes (a day)")
                self.averages.add(minutes)
                if len(self.averages) > MAX_AVERAGES:
                    raise FormulaError(f"a formula has at most {MAX_AVERAGES} averages")
                return ("avg", minutes)
            if low in _FUNCTIONS:
                if not self.op("("):
                    raise FormulaError(f"{low} is a function: {low}(...)")
                args = [self.either()]
                while self.op(","):
                    args.append(self.either())
                if not self.op(")"):
                    raise FormulaError(f"{low}( is not closed")
                if len(args) != _FUNCTIONS[low]:
                    n = _FUNCTIONS[low]
                    raise FormulaError(f"{low} takes {n} value{'' if n == 1 else 's'}")
                return ("call", low, *args)
            if low in ("and", "or", "not"):
                raise FormulaError(f"something is missing before or after {low!r}")
            if not self.this_point:
                raise FormulaError(
                    f"{v!r} is not something a formula can name: put a point's name in "
                    "[square brackets]"
                )
            raise FormulaError(
                f"{v!r} is not something a formula can name: there is {', '.join(NAMES)}, "
                "average(minutes), and another point of the same equipment in [square brackets]"
            )
        if kind == "end":
            raise FormulaError("the formula stops short")
        raise FormulaError(f"{v!r} is not expected there")


def _type(node: tuple) -> str:
    head = node[0]
    if head in ("num", "name", "ref", "avg"):
        return "number"
    if head in ("and", "or", "not"):
        for part in node[1:]:
            if _type(part) != "bool":
                raise FormulaError(
                    f"{head} joins conditions: compare each side with something "
                    "(value = on, not just value)"
                )
        return "bool"
    for part in node[2:] if head == "call" else node[1:]:
        if _type(part) != "number":
            what = "is compared" if head in _COMPARE else "takes arithmetic"
            raise FormulaError(f"a number {what}, not a condition: use ( ) and and / or")
    return "bool" if head in _COMPARE else "number"


def _g(v: float) -> str:
    return f"{v:.12g}"


def _text(node: tuple, refs: list[str], outer: int = 0) -> str:
    head = node[0]
    if head == "num":
        return _g(node[1])
    if head == "name":
        return node[1]
    if head == "avg":
        return f"average({_g(node[1])})"
    if head == "ref":
        return f"[{refs[node[1]]}]"
    if head == "call":
        return f"{node[1]}({', '.join(_text(a, refs) for a in node[2:])})"
    if head == "neg":
        return "-" + _text(node[1], refs, 6)
    if head == "not":
        return "not " + _text(node[1], refs, 3)
    rank = {"or": 1, "and": 2, **dict.fromkeys(_COMPARE, 4), "+": 5, "-": 5, "*": 6, "/": 6}[head]
    # the right side of - and / binds tighter, so a - (b - c) keeps its ( )
    right = rank + 1 if head in ("-", "/") else rank
    out = f"{_text(node[1], refs, rank)} {head} {_text(node[2], refs, right)}"
    return f"({out})" if rank < outer else out


def parse(
    text: str,
    want: str = "bool",
    max_refs: int = MAX_REFS,
    this_point: bool = True,
    max_length: int = MAX_LENGTH,
) -> Formula:
    """A formula a person typed, checked. `want` is `bool` for a condition
    or `number` for a value. Raises FormulaError saying what is wrong.

    A check's formula is about one point's samples (`value`, `previous`,
    `change`, `seconds`). A virtual point's (0.21.0, `ops.virtual`) has no
    such point: `this_point=False` refuses those names, and `max_refs` lets
    it name more points than a check may. `max_length` is checked on the
    text given and on the text written back, so what this returns can be
    parsed again (0.45.1)."""
    text = (text or "").strip()
    if not text:
        raise FormulaError("the formula is empty")
    too_long = f"a formula is at most {max_length:,} characters"
    if len(text) > max_length:
        raise FormulaError(too_long)
    p = _Parser(text, max_refs, this_point)
    tree = p.either()
    if p.peek()[0] != "end":
        raise FormulaError(f"{p.peek()[1]!r} is not expected there")
    got = _type(tree)
    if got != want:
        raise FormulaError(
            "a condition is needed, something that is true or false: value > 80"
            if want == "bool"
            else "a value is needed, not a condition"
        )
    out = _text(tree, p.refs)
    if len(out) > max_length:
        raise FormulaError(too_long)
    return Formula(out, tree, p.refs, got)


def written(f: Formula, refs: list[str]) -> str:
    """A formula written out again with other names for its [points], by
    their place: how a virtual point's formula follows a renamed input."""
    return _text(f.tree, refs)


def uses(node: tuple, name: str) -> bool:
    """Whether a formula's tree names `name` (previous, change, seconds)."""
    if node[0] == "name":
        return node[1] == name
    return any(uses(part, name) for part in node[1:] if isinstance(part, tuple))


def averages(node: tuple) -> list[float]:
    """The minutes of each average(n) a formula's tree has, the shortest first."""
    if node[0] == "avg":
        return [node[1]]
    out: set[float] = set()
    for part in node[1:]:
        if isinstance(part, tuple):
            out.update(averages(part))
    return sorted(out)


def store_sql(node: tuple, columns: dict[str, str], refs: list[str]) -> str:
    """The tree as an expression the store runs. `columns` gives the column
    for each of NAMES and for each `average(n)` (by that spelling, as
    `_text` writes it), `refs` the column for each [name], by its place.
    Every piece of the result is from here: no text a person typed."""
    head = node[0]
    if head == "num":
        return repr(float(node[1]))
    if head == "name":
        return columns[node[1]]
    if head == "avg":
        return columns[f"average({_g(node[1])})"]
    if head == "ref":
        return refs[node[1]]
    if head == "neg":
        return f"(-{store_sql(node[1], columns, refs)})"
    if head == "not":
        return f"(NOT {store_sql(node[1], columns, refs)})"
    if head == "call":
        fn = {"abs": "abs", "min": "least", "max": "greatest"}[node[1]]
        return f"{fn}({', '.join(store_sql(a, columns, refs) for a in node[2:])})"
    a, b = store_sql(node[1], columns, refs), store_sql(node[2], columns, refs)
    if head == "/":
        return f"({a} / nullIf({b}, 0))"  # dividing by zero is no answer, not infinity
    op = {"and": "AND", "or": "OR"}.get(head, head)
    return f"({a} {op} {b})"
