# bundesrecht

Python package for parsing, normalising, and resolving German federal law references.

Zero dependencies. Pure Python 3.10+.

## Contents
<!-- no toc -->
- [Installation](#installation)
- [Quick start](#quick-start)
- [Simplified architecture](#simplified-architecture)
- [Parsing references](#parsing-references)
- [Data model](#data-model)
- [Normalising references](#normalising-references)
- [What the normaliser handles](#what-the-normaliser-handles)
- [Resolving references](#resolving-references)
- [Corpus cache](#corpus-cache)
- [QueryResult](#queryresult)
- [LawData](#lawdata)
- [Resolved depth reference](#resolved-depth-reference)
- [Complete example](#complete-example)
- [Citation](#citation)


<a id="installation"></a>
## Installation

```bash
pip install bundesrecht
```


<a id="quick-start"></a>
## Quick start

> 
> [!NOTE]
> 
> The library has three public APIs:
>
> 1. `parse_reference()` extracts the structure of a citation.
> 2. `normalise()` expands a citation into canonical strings.
> 3. `Bundesrecht.query()` looks up the corresponding text.
>
> Parsing and normalisation work offline without a dataset. Only the resolver needs the corpus.
>

```python
from bundesrecht import parse_reference, normalise, Bundesrecht

# No corpus needed.
ref = parse_reference('§§ 433, 434 Abs. 1 BGB')
refs = normalise('§ 2 Abs. 1 Nr. 1, Nr. 7, Abs. 2 UrhG')

# Only create Bundesrecht() when you need the resolver.
lib = Bundesrecht()
results = lib.query('§ 433 Abs. 1 BGB')
```

`Bundesrecht()` loads the corpus version pinned to the installed package. It downloads the corpus on first use, then reuses the local cache.


<a id="simplified-architecture"></a>
## Simplified architecture

The **parser** identifies sections and subreferences. The **normaliser** uses the parser to expand references and produce canonical strings. The **resolver** uses both to look up statutory text in the corpus.

All three layers are exposed as public APIs. Use `parse_reference()` when you only need structured extraction. Use `normalise()` when you need canonical strings without corpus lookup. Use `query()` when you need the actual statutory text.

<p align="center">
  <img src="https://raw.githubusercontent.com/harshildarji/bundesrecht/main/assets/architecture.png" alt="Simplified architecture of the bundesrecht library" width="350">
</p>


<a id="parsing-references"></a>
## Parsing references

The parser returns one `LawReference` with a shared law name. Unsupported
input can give a partial result or an empty paragraph list. For citations
spanning different laws or using ordinal alternatives such as `1. Alt.`,
use `normalise()` before parsing individual targets.

```python
from bundesrecht import parse_reference

ref = parse_reference('§ 2 Abs. 1 Nr. 1 UrhG')

ref.law                   # → 'UrhG'
ref.paragraphs            # → [ParagraphRef(...)]
str(ref)                  # → '§ 2 Abs. 1 Nr. 1 UrhG'

para = ref.paragraphs[0]
para.paragraph            # → '2'
para.sub_refs             # → [SubReference(Abs, '1'), SubReference(Nr, '1')]
str(para.sub_refs[0])     # → 'Abs. 1'
str(para.sub_refs[1])     # → 'Nr. 1'
```


<a id="data-model"></a>
## Data model

Three dataclasses represent a parsed reference at increasing levels of specificity.
These objects are returned by `parse_reference()` and are also exposed through `QueryResult.reference`.

### LawReference

```python
@dataclass
class LawReference:
    paragraphs: list[ParagraphRef]   # empty if no section was parsed
    law: str | None = None           # e.g. 'BGB', 'UrhG'
    raw: str = ""                    # input to the parser
    is_art: bool = False             # Art. or Artikel instead of §
```

### ParagraphRef

```python
@dataclass
class ParagraphRef:
    paragraph: str                   # '312', '312a', '1'
    sub_refs: list[SubReference] = field(default_factory=list)
    range_end: str | None = None     # set for '§ 312 bis 314'
    is_ff: bool = False              # § 312 ff.
    is_f: bool = False               # § 312 f.
    ivm_refs: list[SubReference] = field(default_factory=list)
```

### SubReference

```python
@dataclass
class SubReference:
    level: str      # 'Abs', 'Satz', 'Nr', 'Buchst', 'Alt', 'Halbsatz'
    number: str     # '1', '2', 'a', '1a'
    range_end: str | None = None  # set for 'Abs. 2 bis 4'
```

String representations:

| level    | example output |
| -------- | -------------- |
| Abs      | `Abs. 2`       |
| Satz     | `Satz 1`       |
| Nr       | `Nr. 3`        |
| Buchst   | `Buchst. a`    |
| Alt      | `Alt. 1`       |
| Halbsatz | `Halbsatz 2`   |


<a id="normalising-references"></a>
## Normalising references

Available directly without loading any law data.

```python
from bundesrecht import normalise

normalise('§ 312 i.V.m. § 355 BGB')
# → ['§ 312 BGB', '§ 355 BGB']

normalise('§§ 12-15 BGB')
# → ['§ 12 BGB', '§ 13 BGB', '§ 14 BGB', '§ 15 BGB']

normalise('§ 2 Abs. 1 Nr. 1, Nr. 7, Abs. 2 UrhG')
# → ['§ 2 Abs. 1 Nr. 1 UrhG', '§ 2 Abs. 1 Nr. 7 UrhG', '§ 2 Abs. 2 UrhG']

normalise('§§ 137 S. 2, 398, 903 BGB')
# → ['§ 137 Satz 2 BGB', '§ 398 BGB', '§ 903 BGB']

normalise('§§ 519, 520 Abs. 1 und 3 ZPO')
# → ['§ 519 ZPO', '§ 520 Abs. 1 ZPO', '§ 520 Abs. 3 ZPO']

normalise('§§ 119 Abs. 1, 1. Alt. BGB oder 123 Abs. 1 BGB')
# → ['§ 119 Abs. 1 Alt. 1 BGB', '§ 123 Abs. 1 BGB']

normalise('§§ 119 Abs. 1, 1. Alt. BGB oder 123 Abs. 1 BGB i.V.m. § 142 BGB')
# → ['§ 119 Abs. 1 Alt. 1 BGB', '§ 123 Abs. 1 BGB', '§ 142 BGB']

normalise('§§ 46 Abs. 2 ArbGG, 91 Abs. 1 ZPO')
# → ['§ 46 Abs. 2 ArbGG', '§ 91 Abs. 1 ZPO']

# iVm variants - all recognised
normalise('§ 1 iVm § 2 BGB')
normalise('§ 1 i.V.m. § 2 BGB')
normalise('§ 1 i. V. m. § 2 BGB')
# → ['§ 1 BGB', '§ 2 BGB']  in all cases

# S. expands to Satz
normalise('§ 1 S. 2 BGB')
# → ['§ 1 Satz 2 BGB']

# f. always expands to exactly 2 paragraphs
normalise('§ 312 f. BGB')
# → ['§ 312 BGB', '§ 313 BGB']

# ff. is preserved by default - pass ff_expansion to expand
normalise('§ 312 ff. BGB')
# → ['§ 312 ff. BGB']

normalise('§ 312 ff. BGB', ff_expansion=3)
# → ['§ 312 BGB', '§ 313 BGB', '§ 314 BGB']

normalise('§ 312 ff. BGB', ff_expansion=5)
# → ['§ 312 BGB', '§ 313 BGB', '§ 314 BGB', '§ 315 BGB', '§ 316 BGB']
```


<a id="what-the-normaliser-handles"></a>
## What the normaliser handles

| Input form                        | Output                                     |
| --------------------------------- | ------------------------------------------ |
| `§ 312 i.V.m. § 355 BGB`          | `['§ 312 BGB', '§ 355 BGB']`               |
| `§ 312 iVm § 355 BGB`             | `['§ 312 BGB', '§ 355 BGB']`               |
| `§§ 12-15 BGB`                    | `['§ 12 BGB', ..., '§ 15 BGB']`            |
| `§§ 12 bis 15 BGB`                | same                                       |
| `§§ 137 S. 2, 398 BGB`            | `['§ 137 Satz 2 BGB', '§ 398 BGB']`        |
| `§§ 46 Abs. 2 ArbGG, 91 ZPO`      | `['§ 46 Abs. 2 ArbGG', '§ 91 ZPO']`        |
| `§ 2 Abs. 1 Nr. 1, Nr. 7, Abs. 2` | three separate canonical refs              |
| `§ 1 S. 2 BGB`                    | `['§ 1 Satz 2 BGB']`                       |
| `§ 312 f. BGB`                    | `['§ 312 BGB', '§ 313 BGB']`               |
| `§ 312 ff. BGB`                   | `['§ 312 ff. BGB']` (preserved by default) |
| `§ 312 ff. BGB` (ff_expansion=3)  | `['§ 312 BGB', '§ 313 BGB', '§ 314 BGB']`  |
| `§312 BGB` (no space)             | `['§ 312 BGB']`                            |

Ranges with letter suffixes (`§§ 12a-12c`) are left unchanged because
intermediate values are not predictable.

For supported `§§` lists ending in a law name, `normalise()` treats a comma
before a bare number as a section boundary. An ordinal such as `1. Alt.`
or `2. Alternative` qualifies the preceding provision instead. A bare
number after `und` or `oder` can continue an Absatz, Satz or Nummer.

`normalise()` returns the **full list**. The following table shows only the **last target**.

| Input to `normalise()` | **LAST** target (`normalise(raw)[-1]`) |
| ---------------------- | ------------------------------------- |
| `§§ 519, 520 Abs. 1, 3 ZPO` | `§ 3 ZPO` |
| `§§ 519, 520 Abs. 1 und 3 ZPO` | `§ 520 Abs. 3 ZPO` |
| `§§ 519, 520 Abs. 1 und 3, 1. Alt. ZPO` | `§ 520 Abs. 3 Alt. 1 ZPO` |
| `§§ 708 Nr. 11 und 711 ZPO` | `§ 711 ZPO` |
| `§§ 519, 520 Abs. 1, 3` | `§ 520 Abs. 3` |
| `§§ 708 Nr. 11 und 711` | `§ 708 Nr. 711` |

The normaliser does not look up the corpus. For two complete items in a
law-qualified group, it infers a continuation only when the number increases,
stays below the section number and is closer to the preceding list value
than to the section number. A multi-digit value must be consecutive.
A following qualifier must be deeper, as in `Abs. 1 und 3 Satz 2`.
An ordinal alternative attaches after this decision. When `i.V.m.` joins
citations, the normaliser handles each supported `§§` group separately.
An explicit law stays with its group. A missing law can be supplied by
the last named law. Incomplete groups can still produce partial or
incorrect targets.
With a final law name, repeat the level (`und Abs. 3`) for a continuation
or use a comma to start a section. Direct `parse_reference()` and the
fallback without a final law name can inherit a level even after a comma.
For an unambiguous section boundary in those cases, pass separate citations.


<a id="resolving-references"></a>
## Resolving references

`Bundesrecht` is the dataset-backed entry point for resolving references.
Load once, query as many times as you like.

```python
from bundesrecht import Bundesrecht

lib = Bundesrecht()
```

By default, `Bundesrecht()` uses the corpus version pinned to the installed
package. It loads the compatible cached corpus if present, or downloads the
matching public `gesetze.jsonl` from Hugging Face on first use.

For offline or reproducible work with an explicit corpus file:

```python
lib = Bundesrecht(local_path='data/gesetze.jsonl')
```

### lib.query(raw)

Normalises a raw citation string and resolves each canonical reference.
Returns `list[QueryResult]`. When normalisation recognises an `Alt.` or
`Halbsatz` qualifier, the reference retains it, but the resolver returns
the text of the enclosing provision.
Two alternatives can therefore return the same text.

```python
# Simple paragraph
results = lib.query('§ 242 BGB')

# Paragraph + Absatz
results = lib.query('§ 433 Abs. 1 BGB')

# Paragraph + Absatz + Nummer
results = lib.query('§ 2 Abs. 1 Nr. 1 UrhG')

# Multi-target: expands into 3 separate results
results = lib.query('§ 2 Abs. 1 Nr. 1, Nr. 7, Abs. 2 UrhG')
# → QueryResult for § 2 Abs. 1 Nr. 1 UrhG
# → QueryResult for § 2 Abs. 1 Nr. 7 UrhG
# → QueryResult for § 2 Abs. 2 UrhG

# i.V.m.: expands into 2 separate results
results = lib.query('§ 312 i.V.m. § 355 BGB')
# → QueryResult for § 312 BGB
# → QueryResult for § 355 BGB

# §§ range: expands into one result per paragraph
results = lib.query('§§ 12-14 BGB')
# → § 12, § 13, § 14

# §§ with separate laws per chunk
results = lib.query('§§ 46 Abs. 2 ArbGG, 91 Abs. 1 ZPO')
# → § 46 Abs. 2 ArbGG
# → § 91 Abs. 1 ZPO

# Satz reference
results = lib.query('§ 433 Abs. 1 Satz 2 BGB')

# Buchstabe reference
results = lib.query('§ 81 Abs. 1 Nr. 1 Buchst. a BGB')
```

### lib.query_canonical(canonical)

Skips normalisation and resolves a pre-cleaned reference directly.
Use this when you have already normalised the string yourself.

The compact input `Nr.1a` normalises to `Nr. 1a`. When resolving that
canonical form, the resolver first tries Buchstabe a under Nr. 1. If that
fails, it checks for the exact label `1a.` in the same list. For example,
`lib.query('§ 308 Nr.1a BGB')` and `lib.query_canonical('§ 308 Nr. 1a BGB')`
both return the Zahlungsfrist provision. This lookup also preserves a
trailing alternative such as `Nr. 1a Alt. 1`. In contrast, the raw spaced form
`Nr. 1a` normalises to `Nr. 1 Buchst. a`. An explicit Buchstabe is never
reinterpreted as a numbered label.

```python
results = lib.query_canonical('§ 2 Abs. 1 Nr. 1 UrhG')
```

### lib.normalise(raw)

Normalises a citation string without resolving it.
Returns `list[str]` of canonical strings.

```python
lib.normalise('§ 312 i.V.m. § 355 BGB')
# → ['§ 312 BGB', '§ 355 BGB']

lib.normalise('§§ 12-15 BGB')
# → ['§ 12 BGB', '§ 13 BGB', '§ 14 BGB', '§ 15 BGB']

lib.normalise('§ 2 Abs. 1 Nr. 1, Nr. 7, Abs. 2 UrhG')
# → ['§ 2 Abs. 1 Nr. 1 UrhG', '§ 2 Abs. 1 Nr. 7 UrhG', '§ 2 Abs. 2 UrhG']
```

### lib.get_law(abbreviation)

Returns a `LawData` object for a law by its abbreviation. Case-insensitive.
Returns `None` if not found.

```python
bgb = lib.get_law('BGB')
bgb = lib.get_law('bgb')   # same result
```

### lib.available_laws

Sorted list of all law abbreviations currently loaded.

```python
lib.available_laws[:5]
# → ['1-DM-GOLDMÜNZG', '1. BESVNG', '1. BIMSCHV', '1. BMELDDÜV', '1. DV LUFTBO']
```

### lib.law_count

Number of distinct laws loaded.

```python
lib.law_count   # → 6873
```


<a id="corpus-cache"></a>
## Corpus cache

The PyPI package ships code only. It does not bundle the full corpus and does
not download data during installation.

On first `Bundesrecht()` use, the package checks a commit-keyed cache:

```text
~/.cache/bundesrecht/<pinned-data-commit>/gesetze.jsonl
```

If the compatible file is missing, it downloads the exact Hugging Face dataset
commit pinned by this package version and validates the JSONL structure before
loading it. Later calls reuse the cached file.

To choose a different cache root, set:

```bash
export BUNDESRECHT_CACHE_DIR=/path/to/cache
```

To avoid network access entirely, pass a local file:

```python
lib = Bundesrecht(local_path='data/gesetze.jsonl')
```

Local files are validated before loading. If a local file does not match the
expected corpus shape, use `Bundesrecht()` to load the package-managed corpus.


<a id="queryresult"></a>
## QueryResult

Returned by `query()` and `query_canonical()`. One object per resolved reference.

```python
r = lib.query('§ 433 Abs. 1 BGB')[0]
```

### r.full_text()

Returns the text at the resolved depth - Satz text if a Satz was resolved,
Nummer text if a Nummer was resolved, Absatz text if an Absatz was resolved,
or the full section content if only the paragraph was found.

```python
r.full_text()
# → 'Durch den Kaufvertrag wird der Verkäufer einer Sache verpflichtet...'
```

### r.normkette()

Shows the lead text for this result and its resolved item, joined by ` → `.
For a Buchstabe, the parent Nummer comes from the individual target after
expansion. A label with no lead text adds no step. Without list context,
the method returns `r.full_text()`.

### r.titel()

Returns the section heading (Überschrift), if one exists.

```python
r.titel()
# → 'Vertragstypische Pflichten beim Kaufvertrag'
```

### r.resolved_depth

String indicating how deeply the reference was resolved.
One of: `'section'`, `'absatz'`, `'satz'`, `'nummer'`, `'buchstabe'`, `'unterbuchstabe'`.

```python
r.resolved_depth   # → 'absatz'  (Absatz found, but no Nummer requested)
```

### r.resolution_note

Human-readable explanation when the requested depth was not fully resolved.
Empty string when resolution was complete.

```python
r.resolution_note  # → ''
partial = lib.query('§ 2 Abs. 1 Nr. 1 Buchst. c UrhG')[0]
partial.resolution_note
# → 'Buchst. c not found in § 2 Abs. 1 Nr. 1 - resolved to Nr. 1'
```

### r.reference

The parsed `LawReference` object for this result.

```python
r.reference.law           # → 'BGB'
r.reference.paragraphs    # → [ParagraphRef(paragraph='433', ...)]
str(r.reference)          # → '§ 433 Abs. 1 BGB'
```

### r.law_data

The `LawData` object for the parent statute.

```python
r.law_data.jurabk                            # → 'BGB'
r.law_data.gesetze_id                        # → 'BGB::BJNR001950896'
r.law_data.metadaten.get('langtitel')         # → 'Bürgerliches Gesetzbuch'
r.law_data.metadaten.get('ausfertigung_datum') # → '1896-08-18'
len(r.law_data.sections)                     # → 2543
```

### r.section

Raw dict of the resolved section, or `None` if not found.

```python
r.section.get('titel')    # same as r.titel()
r.section.get('content')  # list of content blocks
```

### r.resolved_para

The specific `ParagraphRef` that was matched (after multi-target expansion).

```python
str(r.resolved_para)   # → '433 Abs. 1'
```


<a id="lawdata"></a>
## LawData

Returned by `lib.get_law()` and available as `result.law_data`.

```python
bgb = lib.get_law('BGB')
```

### Attributes

```python
bgb.jurabk        # → 'BGB'          abbreviation
bgb.gesetze_id    # → 'BGB::BJNR001950896'  internal corpus ID
bgb.metadaten     # → dict            full metadata
bgb.sections      # → list            all section dictionaries in corpus order
bgb.fussnoten     # → list            footnotes at law level
bgb.quelle        # → dict            source metadata
```

### Useful metadaten keys

```python
bgb.metadaten.get('langtitel')                        # → 'Bürgerliches Gesetzbuch'
bgb.metadaten.get('kurztitel')                        # short title if present
bgb.metadaten.get('ausfertigung_datum')               # → '1896-08-18'
bgb.metadaten.get('fundstelle', {}).get('periodikum') # → 'RGBl'
bgb.metadaten.get('fundstelle', {}).get('zitstelle')  # → '1896, 195'

```

### bgb.get_section(paragraph)

Look up a section by paragraph number string.

```python
sec = bgb.get_section('433')
sec['titel']    # → 'Vertragstypische Pflichten beim Kaufvertrag'
sec['content']  # → list of Absatz dicts
```

### bgb.get_absatz(paragraph, absatz)

Look up a specific Absatz within a section.

```python
abs1 = bgb.get_absatz('433', 1)
abs1 = bgb.get_absatz('433', '1')   # string also works
```


<a id="resolved-depth-reference"></a>
## Resolved depth reference

Check `r.section` and `r.resolution_note` as well as the depth. For example,
`lib.query('§ 99999 BGB')[0]` has depth `'section'`, but `section` is `None`
and the note says `§ 99999 not found in BGB`. An unknown law returns no results.

| `resolved_depth`   | Meaning                                                |
| ------------------ | ------------------------------------------------------ |
| `'section'`        | Section found with no deeper match, or section missing |
| `'absatz'`         | Absatz resolved, Nummer was not requested/found        |
| `'satz'`           | Satz resolved, Nummer was not requested/found          |
| `'nummer'`         | Nummer resolved, Buchstabe not requested/found         |
| `'buchstabe'`      | Buchstabe resolved, Unterbuchstabe not requested/found |
| `'unterbuchstabe'` | Fully resolved to Unterbuchstabe level (`aa)`, `bb)`)  |


<a id="complete-example"></a>
## Complete example

```python
from bundesrecht import Bundesrecht, normalise, parse_reference

# Load
lib = Bundesrecht()
print(lib)   # → Bundesrecht(6873 laws loaded)

# Parse only
ref = parse_reference('§ 433 Abs. 1 Satz 1 BGB')
ref.law                          # → 'BGB'
ref.paragraphs[0].paragraph      # → '433'
ref.paragraphs[0].sub_refs       # → [SubReference(Abs,1), SubReference(Satz,1)]

# Normalise only
normalise('§ 2 Abs. 1 Nr. 1, Nr. 7, Abs. 2 UrhG')
# → ['§ 2 Abs. 1 Nr. 1 UrhG', '§ 2 Abs. 1 Nr. 7 UrhG', '§ 2 Abs. 2 UrhG']

# Resolve
results = lib.query('§ 433 Abs. 1 BGB')
r = results[0]

r.titel()          # → 'Vertragstypische Pflichten beim Kaufvertrag'
r.full_text()      # → actual statutory text of Abs. 1
r.resolved_depth   # → 'absatz'  (Absatz found, but no Nummer requested)
str(r.reference)   # → '§ 433 Abs. 1 BGB'

# Inspect a law directly
bgb = lib.get_law('BGB')
bgb.metadaten.get('langtitel')                        # → 'Bürgerliches Gesetzbuch'
bgb.metadaten.get('ausfertigung_datum')  # → '1896-08-18'
len(bgb.sections)                        # → 2543

# List all laws
lib.available_laws[:5]    # → ['1-DM-GOLDMÜNZG', '1. BESVNG', ...]
lib.law_count             # → 6873
```


<a id="citation"></a>
## Citation

Please consider citing our [paper](https://arxiv.org/abs/2605.31338) when using the dataset:

```bibtex
@article{darji2026bundesrecht,
  title={Bundesrecht: An Open Library and Corpus for German Statutory Reference Processing},
  author={Darji, Harshil and Heckelmann, Martin and Kratsch, Christina and de Melo, Gerard},
  journal={arXiv preprint arXiv:2605.31338},
  year={2026}
}

```
