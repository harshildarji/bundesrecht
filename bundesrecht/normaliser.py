"""
bundesrecht.normaliser - normalises raw German legal reference strings.

Converts a raw citation into a list of canonical, individually-resolvable
reference strings.

Pipeline:
    1. Recognise ordinal alternatives, including groups joined by i.V.m. or iVm
    2. Split grouped §§ references, keeping subreferences with their section
    3. Expand §§ N-M ranges → one ref per paragraph number
    4. Parse into LawReference
    5. Expand multi-target sub_refs (Nr. 1, Nr. 7, Abs. 2 → 3 targets)
    6. Reconstruct each target as a clean canonical string

Examples:
    >>> normalise("§ 2 Abs. 1 Nr. 1, Nr. 7, Abs. 2 UrhG")
    ['§ 2 Abs. 1 Nr. 1 UrhG', '§ 2 Abs. 1 Nr. 7 UrhG', '§ 2 Abs. 2 UrhG']
    >>> normalise("§ 312 i.V.m. § 355 BGB")
    ['§ 312 BGB', '§ 355 BGB']
    >>> normalise("§§ 12-15 BGB")
    ['§ 12 BGB', '§ 13 BGB', '§ 14 BGB', '§ 15 BGB']
"""

from __future__ import annotations

import re

from bundesrecht.references import (
    _LEVEL_RE,
    _NUM_RE,
    _RANGE_WORDS,
    LawReference,
    ParagraphRef,
    SubReference,
    _expand_multi_target,
    _looks_like_law,
    _parse_paragraph_block,
    _parse_reference,
    _tokenise,
)

_IVM_SPLIT_RE = re.compile(
    r"\s+(?:i\.?\s*V\.?\s*m\.?|iVm\.?)\s+",
    re.IGNORECASE,
)


# §§ multi-law splitter
_MULTI_PAR_RE = re.compile(r"^§§\s*", re.IGNORECASE)
_GROUP_JOIN_RE = re.compile(r"\s(?:und|oder)\s", re.IGNORECASE)
_SECTION_JOIN_RE = re.compile(r"(?<=\w)\s+(?:und|oder)\s+(?=\d)", re.IGNORECASE)
_COMPACT_LEVEL_RE = re.compile(
    r"\b((?:Abs\.?|Absatz|Satz)(?=\d)|(?:Nrn?\.?|Nummer)(?=\d+\b))",
    re.IGNORECASE,
)
_COMPACT_NUMMER_RE = re.compile(r"(?:Nrn?\.?|Nummer)\d+[a-z]", re.IGNORECASE)
_DEEPER_LEVELS = {"Abs": ("Satz", "Nr"), "Satz": ("Nr",), "Nr": ("Buchst",)}
_PARA_WITH_LAW_RE = re.compile(
    r"^(\d+[a-z]?)\s+(.+?)\s+([A-ZÄÖÜ][A-Za-zÄÖÜäöüß0-9]+\.?)\s*$"
)
_PARA_LAW_ONLY_RE = re.compile(r"^(\d+[a-z]?)\s+([A-ZÄÖÜ][A-Za-zÄÖÜäöüß0-9]+\.?)\s*$")


def _extract_trailing_law(s: str) -> tuple[str, str]:
    """Split 'body LAW' into ('body', 'LAW'), or ('body', '') if no law found.

    Handles multi-token abbreviations like 'SGB III', 'SGB V', 'SGB XII'.
    """
    tokens = s.strip().split()
    if not tokens:
        return s, ""
    sub_kw = {
        "abs",
        "absatz",
        "satz",
        "s",
        "nr",
        "nummer",
        "buchst",
        "buchstabe",
        "alt",
        "alternative",
        "halbs",
        "halbsatz",
        "hs",
    }

    def _is_law_token(tok: str) -> bool:
        tok = tok.rstrip(".,;")
        return (
            bool(re.search(r"[A-ZÄÖÜ]", tok))
            and not tok.isdigit()
            and tok.lower().rstrip(".") not in sub_kw
        )

    def _is_roman_or_number(tok: str) -> bool:
        tok = tok.rstrip(".,;")
        return bool(re.match(r"^[IVXivx]+$", tok)) or tok.isdigit()

    law_tokens = []
    i = len(tokens) - 1

    last = tokens[i].rstrip(".,;")
    if _is_roman_or_number(last) and i > 0 and _is_law_token(tokens[i - 1]):
        law_tokens = [tokens[i - 1].rstrip(".,;"), last]
        i -= 2
    elif _is_law_token(last):
        law_tokens = [last]
        i -= 1
    else:
        return s, ""

    law = " ".join(law_tokens)
    return " ".join(tokens[: i + 1]), _normalise_law(law)


def _continues_level(section: ParagraphRef, item: ParagraphRef) -> bool:
    """Distinguish '520 Abs. 1 und 3' from '708 Nr. 11 und 711'.

    Infer a sibling only for ascending numbers below the section and closer
    to the last subreference than to the section. Multi-digit values must
    be adjacent. A new qualifier must be deeper than the inferred level.

    Args:
        section: Current section with any subreferences already attached.
        item: Number after und or oder, initially parsed as a section.

    Returns:
        True when the number should inherit the last subreference level.
    """
    if not section.sub_refs:
        return False
    if item.is_f or item.is_ff or item.range_end:
        return False
    last = section.sub_refs[-1]
    if last.level not in _DEEPER_LEVELS or last.range_end:
        return False
    if item.sub_refs and item.sub_refs[0].level not in _DEEPER_LEVELS[last.level]:
        return False
    try:
        previous, number = int(last.number), int(item.paragraph)
        section_number = int(re.sub(r"[a-z]$", "", section.paragraph.lower()))
    except ValueError:
        # A letter suffix on a list value can denote a different target.
        return False
    gap = number - previous
    return 0 < gap < section_number - number and (number < 10 or gap == 1)


def _complete_qualifiers(tokens: list[str]) -> bool:
    """Reject dangling markers even when the permissive parser consumed them."""
    for index, token in enumerate(tokens):
        if _LEVEL_RE.fullmatch(token) or token.lower() in _RANGE_WORDS:
            if index + 1 == len(tokens) or not _NUM_RE.fullmatch(
                tokens[index + 1].rstrip(".,")
            ):
                return False
    return True


def _group_tokens(part: str) -> list[str]:
    """Space numeric ranges but keep Nr.1a intact, including after a join."""
    tokens = _tokenise(_COMPACT_LEVEL_RE.sub(r"\1 ", part))
    for i in range(len(tokens) - 2, 0, -1):
        if tokens[i].lower() not in ("und", "oder"):
            continue
        # A compact Nummer bypasses the parser's ordinary conjunction handling.
        if _COMPACT_NUMMER_RE.fullmatch(tokens[i + 1]) or (
            _COMPACT_NUMMER_RE.fullmatch(tokens[i - 1])
            and _LEVEL_RE.fullmatch(tokens[i + 1])
        ):
            del tokens[i]
    return tokens


def _grouped_sub_refs(
    groups: list[list[str]], *, ordinals: bool = False
) -> list[LawReference] | None:
    """Restore omitted levels between complete items with a final law.

    Commas start sections. A printed law closes the preceding group, so
    '519, 520 Abs. 1 und 3 ZPO, 66 ArbGG' keeps both first sections in ZPO.

    Args:
        groups: Comma-separated groups split at und or oder before a number.
        ordinals: Require a complete parse of the rewritten citation, even
            when all sections share a single trailing law.

    Returns:
        Parsed sections in source order with their laws, or None for ordinary
        splitting when no scope needs restoring or input is left unparsed.
    """
    sections: list[tuple[ParagraphRef, str]] = []
    restored = ordinals
    for group in groups:
        previous_complete = False
        for part in group:
            tokens = _group_tokens(part)
            item, pos = _parse_paragraph_block(tokens, 0)
            if not item:
                return None
            # Range expansion runs before subreference expansion.
            if item.sub_refs and (item.is_f or item.is_ff or item.range_end):
                return None
            trailing = " ".join(tokens[pos:])
            if ordinals and trailing and not _ORDINAL_LAW_RE.fullmatch(trailing):
                return None
            rest, law = _extract_trailing_law(trailing)
            if rest or (law and not _looks_like_law(law)):
                return None
            if _GROUP_JOIN_RE.search(part) and tokens != _tokenise(part):
                restored = True
            complete = _complete_qualifiers(tokens[:pos])
            if ordinals and not complete:
                return None
            if previous_complete and complete:
                previous, previous_law = sections[-1]
                scope = item
                if ordinals and item.sub_refs and item.sub_refs[0].level == "Alt":
                    # In "Abs. 1 und 3, 1. Alt." decide the scope of 3 first.
                    scope = ParagraphRef(paragraph=item.paragraph)
                if not previous_law and _continues_level(previous, scope):
                    level = previous.sub_refs[-1].level
                    previous.sub_refs.append(SubReference(level, item.paragraph))
                    previous.sub_refs.extend(item.sub_refs)
                    sections[-1] = (previous, law)
                    restored = True
                    continue
            sections.append((item, law))
            previous_complete = complete

    if not sections or not sections[-1][1]:
        return None
    if not restored and not any(law for _, law in sections[:-1]):
        return None
    results = []
    shared_law = ""
    for section, law in reversed(sections):
        shared_law = law or shared_law
        results.append(LawReference(paragraphs=[section], law=shared_law))
    return results[::-1]


_ORDINAL_RE = re.compile(
    r"(?<!\s)(?:\s*,\s*|\s+)"
    r"(?:(\d+)\.\s*(?:Alt(?:ernative)?\.?\s*)?(?:und|oder)\s+)?"
    r"(\d+)\.\s*Alt(?:ernative)?\b\.?(?=\s|[,;]|$)",
    re.IGNORECASE,
)
_ORDINAL_PARENT_RE = re.compile(
    r"(?:^|[\s,§])(?:(?:Abs(?:atz)?|Satz|S|Nr|Nummer)\.?)?\d+[a-z]?\.?$"
    r"|(?:\bBuchst(?:abe)?|\blit)\.?\s*[a-z]{1,2}$",
    re.IGNORECASE,
)
_LEVEL_JOIN_RE = re.compile(
    r"(?:,\s*(?:(?:und|oder)\s+)?|\s+sowie\s+)"
    r"(?=(?:Abs(?:atz)?\.?|Satz|Nr\.?|Nummer)\s*\d)",
    re.IGNORECASE,
)
_ORDINAL_LAW_RE = re.compile(r"[A-ZÄÖÜ][\w-]+(?: (?:\d+|[IVX]+))?\.?")


def _ordinal_groups(prepared: str) -> list[LawReference] | None:
    """Split rewritten ordinal groups only at section boundaries.

    Args:
        prepared: A §§ list with ordinal alternatives rewritten as Alt. N.

    Returns:
        Sections with their own or shared law, or None for an incomplete group.
    """
    prepared = re.sub(r"(?<=\d)S\.(?=\s*\d)", " S.", prepared)
    prepared = re.sub(r",\s*(\d+)\.\s*Halbsatz\b", r" Halbsatz \1", prepared)
    prepared = _LEVEL_JOIN_RE.sub(" ", _expand_abbreviations(prepared))
    prepared = re.sub(r",\s*(?=[A-ZÄÖÜ][\w-]+\.?$)", " ", prepared)
    body = _MULTI_PAR_RE.sub("", prepared)
    groups = [
        re.split(r"(?<=[\w.])\s+(?:und|oder)\s+(?=\d)", part.strip(), flags=re.I)
        for part in re.split(r"[,;]", body)
    ]
    return _grouped_sub_refs(groups, ordinals=True)


def _simple_ordinal_sections(prepared: str) -> list[LawReference] | None:
    """Keep ordinary splitting for simple citations without a grouped comma ordinal.

    Decline ranges, unclear changes of level and partially specified law groups
    where inserting a qualifier could move a target to another parent.
    """
    if re.search(
        r"\b(?:Halbs(?:atz)?|HS|bis|Nrn)\b|;|\b\d+[a-z]?\s+(?:ff?\b|[IVX]+\s+\d+\b)"
        r"|\b(?:Nr\.?|Nummer)\s*\d+[a-z]?\s+(?:Satz|S\.)"
        r"|\bAlt\. \d+(?:\s*,\s*(?:Nr|Abs|und|oder)|\s+(?:Nr|Satz|Abs))\b"
        r"|\b\d+\.\s+(?!Alt\b)[A-Z][A-Za-z]+\b$",
        prepared,
        re.IGNORECASE,
    ):
        return None
    if prepared.startswith("§§"):
        if re.search(r",\s*[^\s\d]|\b(?:und|oder)\s+\d+", prepared, re.I):
            return None
        sections = _parse_sections(_expand_abbreviations(prepared))
        if not all(_ORDINAL_LAW_RE.fullmatch(ref.law or "") for ref in sections):
            return None
        return sections

    # The raw parser can skip unknown tokens while looking for a law. Do
    # not let a partial parse turn into a plausible canonical alternative.
    tokens = _tokenise(_expand_abbreviations(prepared[1:].strip()))
    item, pos = _parse_paragraph_block(tokens, 0)
    if not item or not _complete_qualifiers(tokens[:pos]):
        return None
    if tokens[pos : pos + 1] == [","]:
        pos += 1
    law = " ".join(tokens[pos:]).rstrip(".")
    if law and not (_ORDINAL_LAW_RE.fullmatch(law) and _looks_like_law(law)):
        return None
    return [LawReference(paragraphs=[item], law=law or None)]


def _ordinal_sections(raw: str) -> list[LawReference] | None:
    """Keep '1. Alt.' with its parent instead of treating 1 as a section.

    Args:
        raw: One citation, possibly a §§ list with several law names.

    Returns:
        Parsed sections if every alternative survives in order. Return None
        for connected citations or when the ordinary parser should take over.
    """
    if not raw.startswith("§") or "alt" not in raw.lower():
        return None
    if not _ORDINAL_RE.search(raw) or _IVM_SPLIT_RE.search(raw):
        return None
    if re.search(
        r"\b(Abs(?:atz)?|Satz|S|Nr)\.?\s*\d+[a-z]?\s+\1\.?\s*\d+"
        r"|\bund\s+\d+\s+\d+\.\s*Alt",
        raw,
        re.IGNORECASE,
    ):
        return None

    parts = []
    start = 0
    comma_ordinal = False
    for match in _ORDINAL_RE.finditer(raw):
        parent = raw[start : match.start()]
        # In "Satz 1. Alt. 2" the dotted number belongs to Satz.
        if re.match(r"\s*\d", raw[match.end() :]):
            if re.search(r"\b(?:Satz|S\.)$", parent, re.IGNORECASE):
                continue
            return None
        if parent and not _ORDINAL_PARENT_RE.search(parent):
            return None
        if match[0].lstrip().startswith(","):
            comma_ordinal = True
        parts.append(parent)
        for label in match.groups():
            if label:
                parts.append(f" Alt. {label}")
        start = match.end()
    parts.append(raw[start:])
    prepared = "".join(parts)
    if comma_ordinal and raw.startswith("§§"):
        sections = _ordinal_groups(prepared)
    else:
        if re.search(
            r"\bAlt(?:ernative)?\.?\s*\d|\b(?:Nr\.?|Nummer)\d+[a-z]\b",
            raw,
            re.IGNORECASE,
        ):
            return None
        sections = _simple_ordinal_sections(prepared)
    if not sections:
        return None

    # Include existing Alt. N qualifiers as well as the rewritten ordinals.
    labels = re.findall(r"\bAlt(?:ernative)?\.?\s*(\d+)\b", prepared, re.IGNORECASE)
    found = [
        sr.number
        for section in sections
        for para in section.paragraphs
        for sr in para.sub_refs
        if sr.level == "Alt"
    ]
    return sections if found == labels else None


def _connected_sections(raw: str) -> list[LawReference]:
    """Resolve shared law names without splitting an ordinal into a new section.

    Args:
        raw: A citation with shorthand expanded, possibly joined by i.V.m.

    Returns:
        Sections in source order. Parts without a law inherit the last named
        law. A complete ordinal group keeps its own section and law assignments.
    """
    parts = [part.strip() for part in _IVM_SPLIT_RE.split(raw) if part.strip()]
    if len(parts) < 2:
        return _parse_sections(parts[0]) if parts else []

    # The raw parser can mistake an entire following section for a law name.
    groups = [
        _ordinal_sections(part) if part.startswith("§§") else None for part in parts
    ]
    laws = [
        group[-1].law if group else _parse_reference(part).law
        for part, group in zip(parts, groups)
    ]
    last_law = next((law for law in reversed(laws) if law), None)

    sections = []
    for part, law, group in zip(parts, laws, groups):
        if last_law and not group:
            candidate = part.rstrip(".,; ") + " " + last_law
            if part.startswith("§§"):
                group = _ordinal_sections(candidate)
            if not law:
                part = candidate
        sections.extend(group or _parse_sections(part))
    return sections


def _parse_sections(raw: str) -> list[LawReference]:
    """Keep parsed groups intact so a second parse cannot reinterpret a label.

    Args:
        raw: One citation after shorthand expansion and iVm splitting.

    Returns:
        References in source order, with ordinary section ranges expanded.
    """
    if _MULTI_PAR_RE.match(raw):
        body = _MULTI_PAR_RE.sub("", raw).strip()
        groups = [
            _SECTION_JOIN_RE.split(c.strip()) for c in body.split(",") if c.strip()
        ]
        if _GROUP_JOIN_RE.search(body):
            grouped = _grouped_sub_refs(groups)
            if grouped:
                return grouped
        parts = _split_multi_law(raw, [part for group in groups for part in group])
    else:
        parts = [raw]
    return [_parse_reference(item) for part in parts for item in _expand_range(part)]


def _split_multi_law(raw: str, chunks: list[str]) -> list[str]:
    """Split ordinary §§ lists when no implicit level was restored.

    Examples:
        Per-chunk law:  §§ 46 Abs. 2 ArbGG, 91 Abs. 1 ZPO
                        → ['§ 46 Abs. 2 ArbGG', '§ 91 Abs. 1 ZPO']
        Shared law:     §§ 137 S. 2, 398, 903 BGB
                        → ['§ 137 S. 2 BGB', '§ 398 BGB', '§ 903 BGB']

    Args:
        raw: Citation after shorthand expansion and iVm splitting.
        chunks: Candidate sections split at commas and numeric conjunctions.

    Returns:
        Section strings in source order, or the original input as a
        single item when the pattern is not recognised.
    """
    if len(chunks) < 2:
        return [raw]

    # Case 1: every chunk has its own law abbreviation
    per_chunk_results = []
    all_have_law = True
    for chunk in chunks:
        m = _PARA_WITH_LAW_RE.match(chunk)
        m2 = _PARA_LAW_ONLY_RE.match(chunk)
        if m:
            per_chunk_results.append(
                f'§ {m.group(1)} {m.group(2).strip()} {m.group(3).rstrip(".,")}'
            )
        elif m2:
            per_chunk_results.append(f'§ {m2.group(1)} {m2.group(2).rstrip(".,")}')
        else:
            all_have_law = False
            break
    if all_have_law:
        return per_chunk_results

    # Case 2: shared law at the end of the last chunk
    last_chunk = chunks[-1]
    last_body, shared_law = _extract_trailing_law(last_chunk)
    if not shared_law:
        return [raw]

    results = []
    for i, chunk in enumerate(chunks):
        body_part = last_body if i == len(chunks) - 1 else chunk
        m_para = re.match(r"^(\d+[a-z]?)(.*)", body_part.strip())
        if not m_para:
            return [raw]
        para_num = m_para.group(1)
        sub_part = m_para.group(2).strip()
        if sub_part:
            results.append(f"§ {para_num} {sub_part} {shared_law}")
        else:
            results.append(f"§ {para_num} {shared_law}")

    return results


# §§ range expander
_RANGE_RE = re.compile(
    r"§§\s*(\d+[a-z]?)\s*(?:-|–|—|bis)\s*(\d+[a-z]?)",
    re.IGNORECASE,
)


def _expand_range(raw: str) -> list[str]:
    """Expand '§§ 12-15 BGB' → ['§ 12 BGB', '§ 13 BGB', '§ 14 BGB', '§ 15 BGB'].

    Only expands pure numeric ranges. Ranges with letter suffixes (§§ 12a-12c)
    are left unchanged since intermediate values are not predictable.
    """
    m = _RANGE_RE.search(raw)
    if not m:
        return [raw]

    start_str, end_str = m.group(1), m.group(2)

    if not (start_str.isdigit() and end_str.isdigit()):
        return [raw]

    start, end = int(start_str), int(end_str)
    if end <= start or (end - start) > 50:
        return [raw]

    suffix = raw[m.end() :].strip()
    return [f"§ {n} {suffix}".strip() for n in range(start, end + 1)]


def _expand_f_ff(
    para: ParagraphRef,
    law: str,
    is_art: bool,
    ff_expansion: int | None,
) -> list[LawReference]:
    """Expand f. and ff. continuation markers into individual paragraph refs.

    Legal meaning:
        f.  (und folgende) = that paragraph and the next one -> always exactly 2 paragraphs
        ff. (und fortfolgende) = that paragraph and the following ones -> count set by ff_expansion

    Only applies to pure numeric paragraph numbers.
    If ff_expansion is None, ff. is not expanded (left as-is).
    """
    if not (para.is_f or para.is_ff) or not para.paragraph.isdigit():
        return []
    if para.is_ff and ff_expansion is None:
        return []
    base = int(para.paragraph)
    count = 2 if para.is_f else ff_expansion
    refs = []
    for n in range(base, base + count):
        expanded_para = ParagraphRef(
            paragraph=str(n),
            sub_refs=para.sub_refs,
            ivm_refs=para.ivm_refs,
        )
        refs.append(
            LawReference(paragraphs=[expanded_para], law=law, raw="", is_art=is_art)
        )
    return refs


def _expand_reference(
    ref: LawReference, ff_expansion: int | None
) -> list[LawReference]:
    """Expand a parsed reference without reinterpreting its printed labels."""
    if not ref.paragraphs:
        return [ref]

    expanded_paragraphs: list[ParagraphRef] = []
    for para in ref.paragraphs:
        # expand f./ff. into individual paragraph refs
        ff_expanded = _expand_f_ff(para, ref.law or "", ref.is_art, ff_expansion)
        if ff_expanded:
            return ff_expanded
        expanded_paragraphs.extend(_expand_multi_target(para))

    return [
        LawReference(paragraphs=[para], law=ref.law, raw=ref.raw, is_art=ref.is_art)
        for para in expanded_paragraphs
    ]


# canonical string reconstruction
_ROMAN_RE = re.compile(r"^[IVXivx]+$")


def _roman_to_arabic(tok: str) -> str:
    """Convert a Roman numeral string to its Arabic integer string.

    Examples:
        >>> _roman_to_arabic('III')
        '3'
        >>> _roman_to_arabic('XII')
        '12'
    """
    tok = tok.upper()
    vals = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
    result, prev = 0, 0
    for ch in reversed(tok):
        v = vals.get(ch, 0)
        result += v if v >= prev else -v
        prev = v
    return str(result)


def _normalise_law(law: str) -> str:
    """Normalise a law abbreviation string.

    Converts Roman numeral suffixes to Arabic so the string matches
    the storage format used in gesetze-im-internet.de.

    Examples:
        >>> _normalise_law('SGB III')
        'SGB 3'
        >>> _normalise_law('BGB')
        'BGB'
    """
    tokens = law.strip().split()
    if len(tokens) >= 2 and _ROMAN_RE.match(tokens[-1]):
        tokens[-1] = _roman_to_arabic(tokens[-1])
    return " ".join(tokens)


def _reconstruct(ref: LawReference) -> str:
    """Reconstruct a clean canonical reference string from a LawReference.

    Output format: '§ {para} {sub_refs...} {law}', e.g. '§ 2 Abs. 1 Nr. 1 UrhG'
    For Art.-based refs: 'Art. {para} {sub_refs...} {law}'
    """
    if not ref.paragraphs:
        return ref.raw

    para = ref.paragraphs[0]
    prefix = "Art." if ref.is_art else "§"
    parts = [f"{prefix} {para.paragraph}"]

    if para.range_end:
        parts.append(f"bis {para.range_end}")
    if para.is_ff:
        parts.append("ff.")
    elif para.is_f:
        parts.append("f.")

    for sr in para.sub_refs:
        parts.append(str(sr))

    if para.ivm_refs:
        parts.append("iVm")
        for sr in para.ivm_refs:
            parts.append(str(sr))

    if ref.law:
        parts.append(_normalise_law(ref.law))

    return " ".join(parts)


def _expand_abbreviations(raw: str) -> str:
    """Expand common shorthand and fix encoding issues before parsing.

    - Fixes mojibake sequences (√§→ä, √ü→ü, √ú→ü, √∂→ö) from broken UTF-8
    - Expands plural level keywords: Sätze→Satz, Absätze→Absatz
    - Expands S. N → Satz N (only when followed by a digit)
    - Expands Ab. / Ab  → Abs. (typo shorthand for Absatz)
    - Expands Ziffer / Ziff. → Nr. (synonym for Nummer)
    - Expands Roman numeral Absatz shorthand: § N I N → § N Abs. 1 N
      e.g. § 62 I 2 AufenthG → § 62 Abs. 1 Satz 2 AufenthG
    - Expands word number "eins" → "1" in Satz context
    """
    # fix mojibake
    raw = (
        raw.replace("√§", "ä").replace("√ü", "ü").replace("√ú", "ü").replace("√∂", "ö")
    )
    # plural level keywords → singular so parser recognises them
    raw = re.sub(r"\bSätze\b", "Satz", raw)
    raw = re.sub(r"\bAbsätze\b", "Absatz", raw)
    # Ab. / Ab shorthand for Abs.
    raw = re.sub(r"\bAb\.\s*(?=\d)", "Abs. ", raw)
    raw = re.sub(r"\bAb\s+(?=\d)", "Abs. ", raw)
    # Ziffer / Ziff. → Nr.
    raw = re.sub(r"\bZiff(?:er)?\.?\s*(?=\d)", "Nr. ", raw, flags=re.IGNORECASE)
    # S. N → Satz N
    raw = re.sub(r"(?<![A-Z])S[.]\s*(?=\d)", "Satz ", raw)
    # lit. / lit → Buchst. (latin abbreviation for littera, used in older laws)
    raw = re.sub(r"\blit\.\s*(?=[a-z])", "Buchst. ", raw, flags=re.IGNORECASE)
    raw = re.sub(r"\blit\s+(?=[a-z])", "Buchst. ", raw, flags=re.IGNORECASE)
    # "Satz eins" → "Satz 1"
    raw = re.sub(r"\bSatz\s+eins\b", "Satz 1", raw, flags=re.IGNORECASE)
    # Roman numeral Absatz shorthand: § N {I|II|III|IV|V} N LAW
    # matches a Roman numeral standing alone between the paragraph number and a digit/law
    # e.g. § 62 I 2 AufenthG → § 62 Abs. 1 Satz 2 AufenthG
    _ROMAN = {
        "I": 1,
        "II": 2,
        "III": 3,
        "IV": 4,
        "V": 5,
        "VI": 6,
        "VII": 7,
        "VIII": 8,
        "IX": 9,
    }

    raw = re.sub(
        r"(\b\d+[a-z]?)\s+(I{1,3}|IV|VI{0,3}|VIII|IX)\b"
        r"(\s+\d+)?(?=\s*(?:Nr\.|Nrn\.|Satz|[A-ZÄÖÜ]|$))",
        lambda m: (
            m.group(1)
            + " Abs. "
            + str(_ROMAN.get(m.group(2).upper(), m.group(2)))
            + (" Satz " + m.group(3).strip() if m.group(3) else "")
        ),
        raw,
    )
    return raw


# Public API
def normalise(raw: str, ff_expansion: int | None = None) -> list[str]:
    """Normalise a raw German legal reference string into canonical refs.

    Args:
        raw: Any German legal citation string, e.g.
            '§ 2 Abs. 1 Nr. 1, Nr. 7, Abs. 2 UrhG'
        ff_expansion: Number of paragraphs to expand ff. into. If None (default),
            ff. is preserved as-is. f. always expands to exactly 2 regardless of
            this argument.

    Returns:
        Canonical strings in source order, with duplicates removed.
        A canonical string does not guarantee a match in the corpus.

    Examples:
        >>> normalise('§ 312 i.V.m. § 355 BGB')
        ['§ 312 BGB', '§ 355 BGB']
        >>> normalise('§§ 12-15 BGB')
        ['§ 12 BGB', '§ 13 BGB', '§ 14 BGB', '§ 15 BGB']
        >>> normalise('§ 2 Abs. 1 Nr. 1, Nr. 7, Abs. 2 UrhG')
        ['§ 2 Abs. 1 Nr. 1 UrhG', '§ 2 Abs. 1 Nr. 7 UrhG', '§ 2 Abs. 2 UrhG']
        >>> normalise('§ 312 ff. BGB', ff_expansion=3)
        ['§ 312 BGB', '§ 313 BGB', '§ 314 BGB']
    """
    raw = raw.strip()
    sections = _ordinal_sections(raw)
    if sections is None:
        # Preserve the boundary in "Abs. 1S. 1" before expanding S. to Satz.
        if "§§" in raw and _IVM_SPLIT_RE.search(raw) and _ORDINAL_RE.search(raw):
            raw = re.sub(r"(?<=\d)S\.(?=\s*\d)", " S.", raw)
        sections = _connected_sections(_expand_abbreviations(raw))
    canonical: list[str] = []
    for parsed in sections:
        for ref in _expand_reference(parsed, ff_expansion):
            canon = _reconstruct(ref)
            if canon and canon not in canonical:
                canonical.append(canon)

    return canonical
