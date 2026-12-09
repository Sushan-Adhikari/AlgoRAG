"""Mathematical notation normalization applied symmetrically to queries and passages.

The goal is that equivalent surface forms of the same notation become the same tokens, so
that both lexical (BM25) and dense retrieval can match them. Examples:

    "Θ(n log n)", "\\Theta(n \\log n)", "theta(nlogn)"  ->  "theta ( n log n )"
    "n²", "n^2", "n^{2}"                                    ->  "n ^ 2"
    "≤", "\\le", "<="                                       ->  "<="

The function is deterministic, has no learned parameters, and is unit-tested.
"""

from __future__ import annotations

import re
import unicodedata

GREEK_AND_SYMBOLS = {
    "Θ": " theta ", "θ": " theta ", "Ω": " omega ", "ω": " littleomega ", "Σ": " sum ",
    "∑": " sum ", "∏": " product ", "π": " pi ", "φ": " phi ", "ϕ": " phi ", "α": " alpha ",
    "β": " beta ", "ε": " epsilon ", "δ": " delta ", "λ": " lambda ", "µ": " mu ", "μ": " mu ",
    "≤": " <= ", "≥": " >= ", "≠": " != ", "≈": " approx ", "∼": " sim ", "→": " -> ",
    "←": " <- ", "⇒": " implies ", "⟹": " implies ", "⇔": " iff ", "∈": " in ", "∉": " notin ",
    "⊆": " subseteq ", "⊂": " subset ", "∪": " union ", "∩": " intersect ", "∅": " emptyset ",
    "∀": " forall ", "∃": " exists ", "¬": " not ", "∧": " and ", "∨": " or ", "∞": " infinity ",
    "√": " sqrt ", "⌊": " floor ( ", "⌋": " ) ", "⌈": " ceil ( ", "⌉": " ) ", "·": " * ",
    "×": " * ", "−": " - ", "–": " - ", "—": " - ", "′": " prime ", "|": " | ",
}
LATEX_COMMANDS = {
    "theta": "theta", "omega": "omega", "Theta": "theta", "Omega": "omega", "log": "log",
    "lg": "log", "ln": "ln", "sum": "sum", "prod": "product", "le": "<=", "leq": "<=",
    "ge": ">=", "geq": ">=", "neq": "!=", "ne": "!=", "in": "in", "infty": "infinity",
    "cdot": "*", "times": "*", "sqrt": "sqrt", "lfloor": "floor (", "rfloor": ")",
    "lceil": "ceil (", "rceil": ")", "rightarrow": "->", "to": "->", "Rightarrow": "implies",
    "forall": "forall", "exists": "exists", "epsilon": "epsilon", "varepsilon": "epsilon",
    "alpha": "alpha", "beta": "beta", "delta": "delta", "lambda": "lambda", "pi": "pi",
    "phi": "phi", "mathcal": "", "mathbf": "", "mathrm": "", "text": "", "operatorname": "",
    "left": "", "right": "", "big": "", "Big": "", "frac": "frac",
}
SUPERSCRIPTS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹ⁿ", "0123456789n")
SUBSCRIPTS = str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")
ASYMPTOTIC_WORDS = (
    (re.compile(r"\bbig[\s-]*o(h)?\b", re.I), " bigo "),
    (re.compile(r"\bbig[\s-]*theta\b", re.I), " theta "),
    (re.compile(r"\bbig[\s-]*omega\b", re.I), " omega "),
    (re.compile(r"\blittle[\s-]*o(h)?\b", re.I), " littleo "),
)
# "O(" at a word boundary is Big-O; a lone "o(" is little-o. Case matters here.
BIG_O = re.compile(r"(?<![A-Za-z])O\s*\(")
LITTLE_O = re.compile(r"(?<![A-Za-z])o\s*\(")
GLUED_LOG = re.compile(r"\b(n|m|k)\s*log\s*(n|m|k)\b", re.I)
GLUED_LOGLOG = re.compile(r"\bloglog\b", re.I)
COEFFICIENT = re.compile(r"\b(\d+)([a-z]+)\b")  # "2t" -> "2 t", "3n" -> "3 n"
LATEX_CMD = re.compile(r"\\([A-Za-z]+)")
TOKEN = re.compile(r"[a-z0-9]+|<=|>=|!=|->|<-|[\^()+\-*/=<>|{}\[\],!]")


def _superscripts(text: str) -> str:
    def repl(match: re.Match) -> str:
        return "^" + match.group(0).translate(SUPERSCRIPTS)
    return re.sub(r"[⁰¹²³⁴⁵⁶⁷⁸⁹ⁿ]+", repl, text)


def normalize(text: str) -> str:
    """Return a canonical, lower-cased, space-separated rendering of `text`."""
    text = unicodedata.normalize("NFC", _superscripts(text)).translate(SUBSCRIPTS)
    text = text.replace("$", " ")
    text = LATEX_CMD.sub(lambda m: " " + LATEX_COMMANDS.get(m.group(1), m.group(1)) + " ", text)
    text = text.replace("{", " ").replace("}", " ")
    for symbol, word in GREEK_AND_SYMBOLS.items():
        text = text.replace(symbol, word)
    text = BIG_O.sub(" bigo ( ", text)
    text = LITTLE_O.sub(" littleo ( ", text)
    for pattern, word in ASYMPTOTIC_WORDS:
        text = pattern.sub(word, text)
    text = GLUED_LOGLOG.sub(" log log ", text)
    text = GLUED_LOG.sub(lambda m: f" {m.group(1)} log {m.group(2)} ", text)
    text = text.lower()
    text = COEFFICIENT.sub(r"\1 \2", text)
    return " ".join(TOKEN.findall(text))


def tokens(text: str) -> list[str]:
    """Tokens for lexical retrieval after normalization."""
    return normalize(text).split()


def plain_tokens(text: str) -> list[str]:
    """Baseline lexical tokenization without any mathematical normalization."""
    return re.findall(r"[a-z0-9]+", unicodedata.normalize("NFC", text).lower())
