"""Recognise intact crystallographic literals, independent of model or language.

These are conservative lexical guards, not a space-group assignment algorithm.
Whitespace often comes from a separate raised/lowered PDF span.
"""

import re
import unicodedata

# H-M notation. Bound every repetition and exclude ordinary words and quantities.
_SPACE = r"[ \t\u00a0\u2009\u202f]*"
_PLANE = r"[mabcned]"
_AXIS = r"(?:[−\-]?[12346][\u0304\u0305]?|[2346](?:_?[1-5]|[₁-₅]))"
_OP = rf"(?:{_AXIS}(?:{_SPACE}/{_SPACE}{_PLANE})?|{_PLANE})"
_BOUNDARY = r"(?<![a-zA-Z0-9])"
_END = r"(?![a-zA-Z0-9₀-₉_/\u0304\u0305])"
_GROUP = (
    rf"(?!(?:A|I)\s+[a-z]{{3}}(?![a-zA-Z0-9]))"
    rf"(?!Band\s+(?i:system|positions?|intensit(?:y|ies)|assignments?|gap|width|shifts?)\b)"
    rf"(?:[PIFCRAB]{_SPACE}(?:"
    rf"{_AXIS}{_SPACE}/{_SPACE}{_PLANE}(?:{_SPACE}{_OP}){{0,2}}"
    rf"|{_AXIS}(?:{_SPACE}{_OP}){{1,2}}"
    rf"|{_PLANE}{_SPACE}(?:{_AXIS}{_SPACE}{_OP}?|{_PLANE}{_SPACE}{_PLANE}))"
    rf"|[PRICF][−\-]?[12346](?:_?[1-5]|[₁-₅]|[\u0304\u0305])?"
    rf"|[PRIC]{_SPACE}[−\-][1346]|P{_SPACE}[12346](?:_?[1-5]|[₁-₅]|[\u0304\u0305])?"
    rf"(?!{_SPACE}(?:[mμnuckM]?m|[mk]?g|[kM]?Pa|[mk]?V|s|K|Hz|%)(?![a-zA-Z])))"
)
# Bracketed complexes with organic ligands, e.g. [Gd(hfpd)3(Me2CO)(H2O)].
_COMPLEX = (
    r"\[(?=[A-Z])(?=[A-Za-z0-9₀-₉()·]{1,100}\])(?=[^]\s]{0,95}\()[A-Za-z0-9₀-₉()·]{3,100}\][0-9₀-₉⁰-⁹⁺⁻]*"
)
LITERAL = rf"{_BOUNDARY}(?:{_GROUP}|[346]{_SPACE}/{_SPACE}m{_SPACE}m{_SPACE}m|{_COMPLEX}){_END}"
PATTERN = re.compile(LITERAL)
CELL_CODE = re.compile(
    r"(?:[A-Z]{2,6}[-_]?[0-9]{1,4}[a-z]?|[dDFI](?:calc|obs|meas|exp)|[a-zA-Z]_(?:obs|calc|iso|eq))"
)


def literals(text):
    return [
        re.sub(r"\s+", "", m[0])
        for m in PATTERN.finditer(unicodedata.normalize("NFC", text).replace("−", "-"))
    ]
