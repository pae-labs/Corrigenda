"""Mechanical verification of `answer(sorry)` rules, denominators, and Mathlib semantics.

This module discharges two formalization-specific layers mechanically from the
`before` and `after` Lean 4 source files so that human spot-check reviewers
only evaluate pure mathematical equivalence, counterexamples, and strength:

1. `answer(sorry)` and denominator mechanics: statement-level `sorry` detection,
   `answer(...)` binder-scope and answer-fill classification, `@[category ...]`
   tags, syntactic intra-file theorem dependency tracking, and deterministic
   `denominator` (`in` | `out_sorry` | `out_no_meaning_change`) derivation.
2. Lean 4 and Mathlib convention unfolding: token-level detection of partial or
   default-valued Mathlib operators and Lean type conventions (`Real.liminf`,
   `∏'`/`∑'`, `ZMod 0`, `Fin 0`, `ℕ` division/subtraction, `IsLeast`/`diam`,
   fixed `Type 0` universes, `partial def`, and `=O`/`=Θ`/`=o`), rendered into
   explicit piecewise pure-mathematical definitions.
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from .models import (
    AnswerSlotInfo,
    DeclarationKind,
    DeclarationMechanicalCheck,
    DenominatorStatus,
    ItemLabel,
    ItemMechanicalReview,
    ItemRecord,
    MathlibConventionId,
    MathlibSemanticNote,
    MechanicalBatchSummary,
    ReviewScope,
    SplitGroup,
)
from .store import (
    find_selected_item,
    iter_selected_items,
    load_label,
    load_pr_metadata,
    load_selection,
)
from .workspace import default_cache_dir, ensure_upstream_repo

TokenKind = str

DECL_KEYWORDS: dict[str, DeclarationKind] = {
    "theorem": "theorem",
    "lemma": "theorem",
    "proof_wanted": "theorem",
    "def": "definition",
    "abbrev": "definition",
    "structure": "definition",
    "class": "definition",
    "inductive": "definition",
    "instance": "definition",
    "opaque": "definition",
    "irreducible_def": "definition",
}

DECL_MODIFIERS: frozenset[str] = frozenset(
    {
        "private",
        "protected",
        "public",
        "noncomputable",
        "partial",
        "unsafe",
        "scoped",
        "local",
    }
)

TOP_LEVEL_STOP_WORDS: frozenset[str] = frozenset(
    {
        "where",
        "namespace",
        "section",
        "end",
        "open",
        "variable",
        "universe",
        "attribute",
        "notation",
        "macro",
        "syntax",
        "elab",
        "assert_not_exists",
        *DECL_KEYWORDS.keys(),
    }
)

MULTI_CHAR_PUNCT: tuple[str, ...] = (
    ":=",
    "@[",
    "∏'",
    "∑'",
    "=O",
    "=Θ",
    "=o",
)

OPEN_BRACKETS: frozenset[str] = frozenset({"(", "{", "[", "@[", "⦃", "⟨"})
CLOSE_BRACKETS: frozenset[str] = frozenset({")", "}", "]", "⦄", "⟩"})


class RelabelArchive(BaseModel):
    """Schema of `labels/review-relabel.json` holding the 42 sampled item numbers."""

    model_config = ConfigDict(frozen=True)

    labeller: str
    date: str
    instructions: str
    labels: list[ItemLabel]


@dataclass(frozen=True)
class LeanToken:
    """One lexical token from a Lean 4 file with byte/char offsets."""

    kind: TokenKind
    text: str
    start: int
    end: int


@dataclass(frozen=True)
class ParsedLeanDecl:
    """Parsed Lean 4 declaration signature and body tokens."""

    full_name: str
    short_name: str
    keyword: str
    kind: DeclarationKind
    modifiers: tuple[str, ...]
    attributes: tuple[str, ...]
    category: str | None
    signature_text: str
    signature_tokens: tuple[LeanToken, ...]
    body_tokens: tuple[LeanToken, ...]
    statement_has_sorry: bool
    answer_slots: tuple[AnswerSlotInfo, ...]


def split_lean_ident(ident: str) -> list[str]:
    """Split a dotted Lean identifier into segments without splitting inside `«...»`."""
    segments: list[str] = []
    current: list[str] = []
    in_guillemet = False
    for ch in ident:
        if ch == "«":
            in_guillemet = True
            current.append(ch)
        elif ch == "»":
            in_guillemet = False
            current.append(ch)
        elif ch == "." and not in_guillemet:
            if current:
                segments.append("".join(current))
                current = []
        else:
            current.append(ch)
    if current:
        segments.append("".join(current))
    return segments


def format_lean_name(parts: list[str]) -> str:
    """Format hierarchical Lean name segments preserving `«...»` only when non-plain."""
    out: list[str] = []
    for raw in parts:
        for seg in split_lean_ident(raw):
            clean = seg[1:-1] if (seg.startswith("«") and seg.endswith("»")) else seg
            is_plain = (
                bool(clean)
                and "." not in clean
                and not clean[0].isdigit()
                and all(c.isalnum() or c in "_'!?" for c in clean)
            )
            out.append(clean if is_plain else f"«{clean}»")
    return ".".join(out)


def _is_ident_start(ch: str) -> bool:
    return ch == "«" or ch.isalpha() or ch == "_"


def _is_ident_continue(ch: str) -> bool:
    return ch.isalnum() or ch in "_'!?"


def tokenize_lean(source: str) -> list[LeanToken]:
    """Tokenize Lean 4 source code without regular expressions, skipping comments."""
    tokens: list[LeanToken] = []
    i = 0
    n = len(source)
    while i < n:
        ch = source[i]
        if ch.isspace():
            i += 1
            continue
        if source.startswith("--", i):
            nl = source.find("\n", i + 2)
            i = n if nl < 0 else nl + 1
            continue
        if source.startswith("/-", i):
            depth = 1
            i += 2
            while i < n and depth > 0:
                if source.startswith("/-", i):
                    depth += 1
                    i += 2
                elif source.startswith("-/", i):
                    depth -= 1
                    i += 2
                else:
                    i += 1
            continue
        if ch == '"':
            j = i + 1
            escaped = False
            while j < n:
                c = source[j]
                if c == '"' and not escaped:
                    j += 1
                    break
                escaped = (c == "\\") and not escaped
                j += 1
            tokens.append(LeanToken("str", source[i:j], i, j))
            i = j
            continue
        if ch == "'" and i + 2 < n:
            if source[i + 1] != "\\" and source[i + 2] == "'":
                tokens.append(LeanToken("str", source[i : i + 3], i, i + 3))
                i += 3
                continue
            if source[i + 1] == "\\" and i + 3 < n and source[i + 3] == "'":
                tokens.append(LeanToken("str", source[i : i + 4], i, i + 4))
                i += 4
                continue

        matched_punct: str | None = None
        for candidate in MULTI_CHAR_PUNCT:
            if source.startswith(candidate, i):
                matched_punct = candidate
                break
        if matched_punct is not None:
            end = i + len(matched_punct)
            tokens.append(LeanToken("punct", matched_punct, i, end))
            i = end
            continue

        if _is_ident_start(ch):
            j = i
            while j < n:
                if source[j] == "«":
                    close = source.find("»", j + 1)
                    j = n if close < 0 else close + 1
                elif _is_ident_continue(source[j]):
                    j += 1
                elif (
                    source[j] == "."
                    and j + 1 < n
                    and (_is_ident_start(source[j + 1]) or source[j + 1].isdigit())
                ):
                    j += 1
                else:
                    break
            tokens.append(LeanToken("ident", source[i:j], i, j))
            i = j
            continue

        if ch.isdigit():
            j = i + 1
            while j < n and source[j].isdigit():
                j += 1
            tokens.append(LeanToken("num", source[i:j], i, j))
            i = j
            continue

        tokens.append(LeanToken("punct", ch, i, i + 1))
        i += 1
    return tokens


def _extract_category(attributes: list[str]) -> str | None:
    """Extract the `category ...` tag from `@[...]` attribute strings, if any."""
    for attr in attributes:
        for clause in attr.split(","):
            words = clause.strip().split()
            if len(words) >= 2 and words[0] == "category":
                return " ".join(words[1:])
    return None


def _extract_answer_slots(sig_tokens: list[LeanToken]) -> tuple[AnswerSlotInfo, ...]:
    """Locate `answer(...)` occurrences in a declaration signature and check binder scope."""
    slots: list[AnswerSlotInfo] = []
    m = len(sig_tokens)
    depth = 0
    seen_outer_colon = False
    has_value_parameter = False
    has_quantifier_before = False

    i = 0
    while i < m:
        tok = sig_tokens[i]
        if tok.kind == "punct":
            if tok.text in OPEN_BRACKETS:
                if depth == 0 and not seen_outer_colon and tok.text in ("(", "{", "⦃"):
                    has_value_parameter = True
                depth += 1
            elif tok.text in CLOSE_BRACKETS and depth > 0:
                depth -= 1
            elif depth == 0 and tok.text == ":":
                seen_outer_colon = True
            elif seen_outer_colon and tok.text == "∀":
                has_quantifier_before = True
        elif tok.kind == "ident":
            if seen_outer_colon and tok.text in ("forall", "fun"):
                has_quantifier_before = True
            if tok.text == "answer" and i + 1 < m and sig_tokens[i + 1].text == "(":
                arg_depth = 1
                j = i + 2
                arg_parts: list[str] = []
                while j < m and arg_depth > 0:
                    inner = sig_tokens[j]
                    if inner.kind == "punct" and inner.text in OPEN_BRACKETS:
                        arg_depth += 1
                        arg_parts.append(inner.text)
                    elif inner.kind == "punct" and inner.text in CLOSE_BRACKETS:
                        arg_depth -= 1
                        if arg_depth == 0:
                            break
                        arg_parts.append(inner.text)
                    else:
                        arg_parts.append(inner.text)
                    j += 1
                arg_text = " ".join(arg_parts).strip()
                slots.append(
                    AnswerSlotInfo(
                        argument=arg_text,
                        is_sorry=(arg_text == "sorry"),
                        scoped_under_binders=(has_value_parameter or has_quantifier_before),
                    )
                )
        i += 1
    return tuple(slots)


def parse_lean_declarations(source: str) -> dict[str, ParsedLeanDecl]:
    """Parse all named top-level Lean 4 declarations in `source` without regex."""
    tokens = tokenize_lean(source)
    scopes: list[tuple[str, str]] = []
    decls: dict[str, ParsedLeanDecl] = {}
    pending_attrs: list[str] = []
    i = 0
    m = len(tokens)

    while i < m:
        tok = tokens[i]
        if tok.kind == "punct" and tok.text == "@[":
            depth = 1
            j = i + 1
            attr_parts: list[str] = []
            while j < m and depth > 0:
                if tokens[j].kind == "punct" and tokens[j].text in ("[", "@["):
                    depth += 1
                elif tokens[j].kind == "punct" and tokens[j].text == "]":
                    depth -= 1
                    if depth == 0:
                        j += 1
                        break
                attr_parts.append(tokens[j].text)
                j += 1
            pending_attrs.append(" ".join(attr_parts))
            i = j
            continue

        if tok.kind == "ident" and tok.text == "namespace" and i + 1 < m and tokens[i + 1].kind == "ident":
            for seg in split_lean_ident(tokens[i + 1].text):
                scopes.append(("namespace", seg))
            pending_attrs.clear()
            i += 2
            continue

        if tok.kind == "ident" and tok.text == "section":
            if (
                i + 1 < m
                and tokens[i + 1].kind == "ident"
                and tokens[i + 1].text not in TOP_LEVEL_STOP_WORDS
                and tokens[i + 1].text not in DECL_MODIFIERS
            ):
                for seg in split_lean_ident(tokens[i + 1].text):
                    scopes.append(("section", seg))
                i += 2
            else:
                scopes.append(("section", ""))
                i += 1
            pending_attrs.clear()
            continue

        if tok.kind == "ident" and tok.text == "end":
            if i + 1 < m and tokens[i + 1].kind == "ident":
                end_segs = split_lean_ident(tokens[i + 1].text)
                if len(scopes) >= len(end_segs) and [s[1] for s in scopes[-len(end_segs) :]] == end_segs:
                    for _ in end_segs:
                        scopes.pop()
                    pending_attrs.clear()
                    i += 2
                    continue
            if scopes and scopes[-1][1] == "":
                scopes.pop()
                pending_attrs.clear()
                i += 1
                continue

        if tok.kind == "ident" and (tok.text in DECL_MODIFIERS or tok.text in DECL_KEYWORDS):
            j = i
            mods: list[str] = []
            while j < m and tokens[j].kind == "ident" and tokens[j].text in DECL_MODIFIERS:
                mods.append(tokens[j].text)
                j += 1
            if j < m and tokens[j].kind == "ident" and tokens[j].text in DECL_KEYWORDS:
                kw = tokens[j].text
                dkind = DECL_KEYWORDS[kw]
                if kw == "instance" and j + 1 < m and tokens[j + 1].kind != "ident":
                    pending_attrs.clear()
                    i = j + 1
                    continue
                if j + 1 < m and tokens[j + 1].kind == "ident":
                    raw_name = tokens[j + 1].text
                    ns_parts = [s[1] for s in scopes if s[0] == "namespace" and s[1]]
                    if raw_name.startswith("_root_."):
                        full_name = format_lean_name([raw_name.removeprefix("_root_.")])
                    else:
                        full_name = format_lean_name([*ns_parts, raw_name])
                    short_segs = split_lean_ident(full_name)
                    short_name = short_segs[-1] if short_segs else full_name

                    k = j + 2
                    depth = 0
                    pending_let = 0
                    seen_type_colon = False
                    sig_tokens: list[LeanToken] = []
                    while k < m:
                        cur = tokens[k]
                        if cur.kind == "ident" and cur.text in ("let", "have") and depth == 0 and seen_type_colon:
                            pending_let += 1
                        elif cur.kind == "punct":
                            if cur.text in OPEN_BRACKETS:
                                if depth == 0 and cur.text == "@[":
                                    break
                                depth += 1
                            elif cur.text in CLOSE_BRACKETS:
                                if depth > 0:
                                    depth -= 1
                            elif depth == 0 and cur.text == ":":
                                seen_type_colon = True
                            elif depth == 0 and cur.text == ":=":
                                if pending_let > 0:
                                    pending_let -= 1
                                else:
                                    break
                            elif depth == 0 and cur.text == "|":
                                break
                        elif depth == 0 and cur.kind == "ident" and (
                            cur.text in TOP_LEVEL_STOP_WORDS or cur.text in DECL_MODIFIERS
                        ):
                            break
                        sig_tokens.append(cur)
                        k += 1

                    sig_start = tokens[i].start
                    sig_end = sig_tokens[-1].end if sig_tokens else tokens[j + 1].end

                    # Collect body tokens up to the next top-level declaration/scope command
                    b = k
                    body_depth = 0
                    body_tokens: list[LeanToken] = []
                    while b < m:
                        bt = tokens[b]
                        if bt.kind == "punct":
                            if bt.text in OPEN_BRACKETS:
                                if body_depth == 0 and bt.text == "@[":
                                    break
                                body_depth += 1
                            elif bt.text in CLOSE_BRACKETS and body_depth > 0:
                                body_depth -= 1
                        elif body_depth == 0 and bt.kind == "ident" and (
                            bt.text in (TOP_LEVEL_STOP_WORDS - {"where"}) or bt.text in DECL_MODIFIERS
                        ):
                            break
                        body_tokens.append(bt)
                        b += 1

                    if dkind == "definition" and body_tokens:
                        decl_end = body_tokens[-1].end
                    else:
                        decl_end = sig_end
                    signature_text = source[sig_start:decl_end].strip()

                    has_sorry = any(t.kind == "ident" and t.text == "sorry" for t in sig_tokens)
                    answer_slots = _extract_answer_slots(sig_tokens)
                    category = _extract_category(pending_attrs)
                    decls[full_name] = ParsedLeanDecl(
                        full_name=full_name,
                        short_name=short_name,
                        keyword=kw,
                        kind=dkind,
                        modifiers=tuple(mods),
                        attributes=tuple(pending_attrs),
                        category=category,
                        signature_text=signature_text,
                        signature_tokens=tuple(sig_tokens),
                        body_tokens=tuple(body_tokens),
                        statement_has_sorry=has_sorry,
                        answer_slots=answer_slots,
                    )
                    pending_attrs.clear()
                    i = k
                    continue

        if not (tok.kind == "ident" and tok.text in DECL_MODIFIERS):
            pending_attrs.clear()
        i += 1
    return decls


def _referenced_local_decls(
    tokens: tuple[LeanToken, ...],
    by_full: dict[str, ParsedLeanDecl],
    by_short: dict[str, list[str]],
) -> set[str]:
    """Resolve identifiers in `tokens` that refer to declarations in the same file."""
    refs: set[str] = set()
    for tok in tokens:
        if tok.kind != "ident":
            continue
        formatted = format_lean_name([tok.text])
        if formatted in by_full:
            refs.add(formatted)
            continue
        if tok.text in by_short:
            refs.update(by_short[tok.text])
            continue
        segs = split_lean_ident(formatted)
        if len(segs) >= 2:
            tail = segs[-1]
            for cand in by_short.get(tail, []):
                if cand.endswith(f".{formatted}") or cand == formatted:
                    refs.add(cand)
    return refs


def compute_syntactic_dependents(
    decls: dict[str, ParsedLeanDecl], target_decl: str
) -> list[str]:
    """Return all theorems in `decls` whose signature transitively references `target_decl`."""
    if target_decl not in decls:
        return []
    if decls[target_decl].kind == "theorem":
        return [target_decl]

    by_short: dict[str, list[str]] = {}
    for full_name, parsed in decls.items():
        by_short.setdefault(parsed.short_name, []).append(full_name)

    direct_refs: dict[str, set[str]] = {}
    for full_name, parsed in decls.items():
        scan_tokens = (
            parsed.signature_tokens
            if parsed.kind == "theorem"
            else (*parsed.signature_tokens, *parsed.body_tokens)
        )
        direct_refs[full_name] = _referenced_local_decls(scan_tokens, decls, by_short) - {
            full_name
        }

    dependents: list[str] = []
    for full_name, parsed in decls.items():
        if parsed.kind != "theorem":
            continue
        visited: set[str] = set()
        stack: list[str] = list(direct_refs[full_name])
        while stack:
            cur = stack.pop()
            if cur == target_decl:
                dependents.append(full_name)
                break
            if cur in visited or cur not in decls:
                continue
            visited.add(cur)
            if decls[cur].kind == "definition":
                stack.extend(direct_refs.get(cur, set()) - visited)
    return dependents


def detect_mathlib_notes(
    before_relevant: list[ParsedLeanDecl],
    after_relevant: list[ParsedLeanDecl],
) -> list[MathlibSemanticNote]:
    """Scan declaration tokens for Lean 4 / Mathlib semantic conventions and unfold them."""
    before_tokens: list[LeanToken] = []
    modifiers: set[str] = set()
    for decl in before_relevant:
        modifiers.update(decl.modifiers)
        before_tokens.extend(decl.signature_tokens)
        if decl.kind == "definition":
            before_tokens.extend(decl.body_tokens)

    after_tokens: list[LeanToken] = []
    for decl in after_relevant:
        after_tokens.extend(decl.signature_tokens)
        if decl.kind == "definition":
            after_tokens.extend(decl.body_tokens)

    all_tokens = [*before_tokens, *after_tokens]
    notes: list[MathlibSemanticNote] = []

    # 1. Conditionally complete lattice liminf/limsup/sSup/sInf
    lim_triggers: list[str] = []
    extended_types = {"EReal", "ENNReal"}
    has_extended = any(
        t.kind == "ident" and any(seg in extended_types for seg in split_lean_ident(t.text))
        for t in all_tokens
    )
    for t in all_tokens:
        if t.kind == "ident":
            segs = split_lean_ident(t.text)
            for key in ("liminf", "limsup", "sSup", "sInf", "iSup", "iInf"):
                if key in segs and t.text not in lim_triggers:
                    lim_triggers.append(t.text)
    if lim_triggers and not has_extended:
        notes.append(
            MathlibSemanticNote(
                convention="real_liminf_limsup",
                triggers=lim_triggers,
                math_meaning=(
                    "On conditionally complete types (`ℝ`, `ℕ`), Mathlib's "
                    "`liminf`/`limsup`/`sSup`/`sInf` return `0` (not `±∞`) when the set of "
                    "bounds is empty or unbounded (e.g. `atTop.liminf u = 0` in `ℝ` if `uₙ → +∞`)."
                ),
            )
        )

    # 2. Unconditional infinite product / sum (`∏'`, `∑'`, `tprod`, `tsum`)
    prod_triggers: list[str] = []
    for t in all_tokens:
        if t.text in ("∏'", "∑'") and t.text not in prod_triggers:
            prod_triggers.append(t.text)
        elif t.kind == "ident":
            segs = split_lean_ident(t.text)
            for key in ("tprod", "tsum"):
                if key in segs and t.text not in prod_triggers:
                    prod_triggers.append(t.text)
    if prod_triggers:
        notes.append(
            MathlibSemanticNote(
                convention="unconditional_tprod_tsum",
                triggers=prod_triggers,
                math_meaning=(
                    "Mathlib's `∏'` (`tprod`) and `∑'` (`tsum`) are unconditional over the full "
                    "index type and evaluate to `1` (`∏'`) or `0` (`∑'`) whenever the product or "
                    "series diverges or is only conditionally convergent."
                ),
            )
        )

    # 3. `ZMod 0 = ℤ`
    zmod_triggers = [
        t.text
        for t in all_tokens
        if t.kind == "ident" and "ZMod" in split_lean_ident(t.text)
    ]
    if zmod_triggers:
        notes.append(
            MathlibSemanticNote(
                convention="zmod_zero",
                triggers=sorted(set(zmod_triggers)),
                math_meaning=(
                    "Mathlib defines `ZMod 0 = ℤ` (the full ring of integers) at modulus `0`, "
                    "and `ℤ/nℤ` only for `n > 0`."
                ),
            )
        )

    # 4. Empty `Fin 0` or carrier type without `[Nonempty ...]` / `[NeZero ...]` in `before`
    before_has_nonempty = any(
        t.kind == "ident"
        and any(seg in ("Nonempty", "NeZero", "Nontrivial") for seg in split_lean_ident(t.text))
        for t in before_tokens
    )
    after_adds_nonempty = not before_has_nonempty and any(
        t.kind == "ident"
        and any(seg in ("Nonempty", "NeZero", "Nontrivial") for seg in split_lean_ident(t.text))
        for t in after_tokens
    )
    carrier_triggers: list[str] = []
    if after_adds_nonempty:
        carrier_triggers.append("Nonempty added in fix")
    for idx, t in enumerate(before_tokens):
        if t.kind == "ident" and "Fin" in split_lean_ident(t.text):
            nxt = before_tokens[idx + 1] if idx + 1 < len(before_tokens) else None
            is_pos_fin = (
                nxt is not None
                and (
                    (nxt.kind == "num" and nxt.text != "0")
                    or (nxt.kind == "ident" and nxt.text.endswith(".succ"))
                )
            )
            if not is_pos_fin and "Fin" not in carrier_triggers:
                carrier_triggers.append("Fin")
        if t.kind == "ident" and "Fintype" in split_lean_ident(t.text):
            if "Fintype" not in carrier_triggers:
                carrier_triggers.append("Fintype")
    if carrier_triggers and not before_has_nonempty:
        notes.append(
            MathlibSemanticNote(
                convention="empty_fin_or_carrier",
                triggers=carrier_triggers,
                math_meaning=(
                    "`Fin 0` and unconstrained finite carrier types (`[Fintype α]` without "
                    "`[Nonempty α]`) allow the empty set `∅`, making `∀ x : α, …` vacuously true "
                    "and `∃ x : α, …` false."
                ),
            )
        )

    # 5. Natural truncation (`-`, `/`) and field division by zero
    has_div_or_sub = any(t.kind == "punct" and t.text in ("/", "-") for t in all_tokens)
    mentions_nat = any(
        t.kind == "ident" and ("ℕ" in t.text or "Nat" in split_lean_ident(t.text))
        for t in all_tokens
    )
    if has_div_or_sub and mentions_nat:
        used_ops = sorted({t.text for t in all_tokens if t.kind == "punct" and t.text in ("/", "-")})
        notes.append(
            MathlibSemanticNote(
                convention="nat_truncation_and_div_zero",
                triggers=used_ops,
                math_meaning=(
                    "On `ℕ`, `-` is truncated subtraction (`a - b = 0` for `a ≤ b`) and `/` is "
                    "floor division (`1 / 2 = 0` if evaluated in `ℕ` before casting to `ℝ`); "
                    "on fields (`ℝ`, `ℚ`, `ℂ`), `x / 0 = 0`."
                ),
            )
        )

    # 6. `IsLeast` / `IsGreatest` membership vs `diam = 0`
    ext_triggers: list[str] = []
    for t in all_tokens:
        if t.kind == "ident":
            segs = split_lean_ident(t.text)
            for key in ("IsLeast", "IsGreatest", "diam"):
                if key in segs and key not in ext_triggers:
                    ext_triggers.append(key)
    if ext_triggers:
        notes.append(
            MathlibSemanticNote(
                convention="extremum_and_diam_defaults",
                triggers=ext_triggers,
                math_meaning=(
                    "`IsLeast S x` is `x ∈ S ∧ ∀ y ∈ S, x ≤ y` (so it requires `S` to be "
                    "nonempty, unlike `sInf S` which defaults to `0` on `∅`); "
                    "`SimpleGraph.diam G` returns `0` when `G` is disconnected or subsingleton."
                ),
            )
        )

    # 7. Fixed universe `Type` (`Type 0`) vs polymorphic `Type u` / `Type*` in `before`
    fixed_type_zero = False
    for idx, t in enumerate(before_tokens):
        if t.kind == "ident" and t.text == "Type":
            nxt = before_tokens[idx + 1] if idx + 1 < len(before_tokens) else None
            if nxt is None or (nxt.text != "*" and nxt.kind not in ("ident", "num")):
                fixed_type_zero = True
                break
    if fixed_type_zero:
        notes.append(
            MathlibSemanticNote(
                convention="fixed_universe_zero",
                triggers=["Type"],
                math_meaning=(
                    "Binding `(M : Type)` quantifies only over universe `Type 0` rather than an "
                    "arbitrary `Type u`; for structures of bounded cardinality (such as "
                    "manifolds homotopy-equivalent to `𝕊ⁿ`, cardinality `≤ |ℝ|`), every `Type u` "
                    "instance has an isomorphic copy in `Type 0`."
                ),
            )
        )

    # 8. `partial def` kernel opacity
    if "partial" in modifiers:
        notes.append(
            MathlibSemanticNote(
                convention="partial_def_opaque",
                triggers=["partial def"],
                math_meaning=(
                    "In Lean 4's logic, `partial def` introduces an opaque constant with no "
                    "equational reduction lemmas available to proofs."
                ),
            )
        )

    # 9. Asymptotic filter notation `=O`, `=Θ`, `=o`
    asymp_triggers: list[str] = []
    for t in all_tokens:
        if t.text in ("=O", "=Θ", "=o") and t.text not in asymp_triggers:
            asymp_triggers.append(t.text)
        elif t.kind == "ident":
            segs = split_lean_ident(t.text)
            for key in ("IsBigO", "IsTheta", "IsLittleO"):
                if key in segs and key not in asymp_triggers:
                    asymp_triggers.append(key)
    if asymp_triggers:
        notes.append(
            MathlibSemanticNote(
                convention="asymptotic_filter_bounds",
                triggers=asymp_triggers,
                math_meaning=(
                    "`f =O[l] g` means `∃ C, ∀ᶠ x in l, ‖f x‖ ≤ C * ‖g x‖` (comparing norms, "
                    "admitting `f = 0` and negative functions, and leaving constant factors "
                    "unconstrained; `=Θ` fixes growth only up to positive constant factors, "
                    "not asymptotic equivalence `f / g → 1`)."
                ),
            )
        )

    return notes


def derive_mechanical_denominator(
    label: ItemLabel,
    before_decls: dict[str, ParsedLeanDecl],
) -> DenominatorStatus:
    """Deterministically compute `denominator` from `meaning_changes` and `before` statement sorrys."""
    changed = [d for d in label.declarations if d.meaning_changes]
    if not changed:
        return "out_no_meaning_change"
    affected: list[str] = []
    for decl in changed:
        for thm in decl.affected_theorems:
            if thm not in affected:
                affected.append(thm)
    if all(
        (thm in before_decls and before_decls[thm].statement_has_sorry)
        for thm in affected
    ):
        return "out_sorry"
    return "in"


def _read_git_blob(repo_dir: Path, commit: str, rel_path: str) -> str | None:
    proc = subprocess.run(
        ["git", "-C", str(repo_dir), "show", f"{commit}:{rel_path}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    return proc.stdout


def review_item_sources(
    number: int,
    split: SplitGroup,
    file_path: str,
    pr_title: str | None,
    pr_url: str,
    label: ItemLabel,
    before_source: str,
    after_source: str | None,
) -> ItemMechanicalReview:
    """Run mechanical checks and Mathlib unfolding on one item's `before`/`after` Lean sources."""
    before_decls = parse_lean_declarations(before_source)
    after_decls = parse_lean_declarations(after_source) if after_source is not None else {}

    decl_checks: list[DeclarationMechanicalCheck] = []
    answer_notes: list[str] = []
    before_for_mathlib: list[ParsedLeanDecl] = []
    after_for_mathlib: list[ParsedLeanDecl] = []
    seen_relevant: set[str] = set()

    by_short_before: dict[str, list[str]] = {}
    for fname, pdecl in before_decls.items():
        by_short_before.setdefault(pdecl.short_name, []).append(fname)

    for dlabel in label.declarations:
        dname = dlabel.declaration
        bdecl = before_decls.get(dname)
        adecl = after_decls.get(dname)

        if bdecl is not None and bdecl.full_name not in seen_relevant:
            before_for_mathlib.append(bdecl)
            seen_relevant.add(bdecl.full_name)
            for helper_name in _referenced_local_decls(
                bdecl.signature_tokens, before_decls, by_short_before
            ):
                helper = before_decls.get(helper_name)
                if (
                    helper is not None
                    and helper.kind == "definition"
                    and helper.full_name not in seen_relevant
                ):
                    before_for_mathlib.append(helper)
                    seen_relevant.add(helper.full_name)
        if adecl is not None:
            after_for_mathlib.append(adecl)

        mech_sorry: bool | None = (
            bdecl.statement_has_sorry
            if (bdecl is not None and dlabel.kind == "theorem")
            else None
        )
        sorry_ok = mech_sorry == dlabel.old_statement_has_sorry
        syntactic_deps = compute_syntactic_dependents(before_decls, dname)
        aff_found = all(
            thm in before_decls and before_decls[thm].kind == "theorem"
            for thm in dlabel.affected_theorems
        )

        b_slots = list(bdecl.answer_slots) if bdecl is not None else []
        a_slots = list(adecl.answer_slots) if adecl is not None else []

        if b_slots:
            for idx, slot in enumerate(b_slots):
                after_slot = a_slots[idx] if idx < len(a_slots) else None
                if slot.is_sorry:
                    msg = (
                        f"`{dname}` has `answer(sorry)` in its compiled `before` statement "
                        f"(`sorryAx` dependency; category: `{bdecl.category if bdecl else '-'}`)"
                    )
                    if slot.scoped_under_binders:
                        msg += ", inside the scope of value/forall binders"
                    if after_slot is not None and not after_slot.is_sorry:
                        msg += f"; `after` fills `answer({after_slot.argument})`"
                    answer_notes.append(msg + ".")
                else:
                    answer_notes.append(
                        f"`{dname}` carries concrete `answer({slot.argument})` in `before`."
                    )
        elif dlabel.kind == "definition" and dlabel.affected_theorems:
            aff_with_sorry = [
                thm
                for thm in dlabel.affected_theorems
                if thm in before_decls and before_decls[thm].statement_has_sorry
            ]
            if aff_with_sorry:
                answer_notes.append(
                    f"Definition `{dname}` affects theorem(s) whose `before` statements "
                    f"contain `sorry`: {', '.join(aff_with_sorry)}."
                )

        decl_checks.append(
            DeclarationMechanicalCheck(
                declaration=dname,
                found_in_before=(bdecl is not None),
                found_in_after=(adecl is not None),
                before_kind=(bdecl.kind if bdecl is not None else None),
                before_category=(bdecl.category if bdecl is not None else None),
                after_category=(adecl.category if adecl is not None else None),
                before_signature=(bdecl.signature_text if bdecl is not None else None),
                after_signature=(adecl.signature_text if adecl is not None else None),
                mechanical_old_has_sorry=mech_sorry,
                labelled_old_has_sorry=dlabel.old_statement_has_sorry,
                sorry_matches_label=sorry_ok,
                before_answer_slots=b_slots,
                after_answer_slots=a_slots,
                syntactic_dependent_theorems=syntactic_deps,
                labelled_affected_theorems=list(dlabel.affected_theorems),
                affected_theorems_found_in_before=aff_found,
            )
        )

    mech_denom = derive_mechanical_denominator(label, before_decls)
    mathlib_notes = detect_mathlib_notes(before_for_mathlib, after_for_mathlib)

    return ItemMechanicalReview(
        number=number,
        split=split,
        file=file_path,
        pr_title=pr_title,
        pr_url=pr_url,
        labelled_denominator=label.denominator,
        mechanical_denominator=mech_denom,
        denominator_matches_label=(mech_denom == label.denominator),
        all_declarations_found=all(c.found_in_before for c in decl_checks),
        all_sorry_flags_match=all(c.sorry_matches_label for c in decl_checks),
        all_affected_theorems_found=all(c.affected_theorems_found_in_before for c in decl_checks),
        answer_convention_notes=answer_notes,
        mathlib_notes=mathlib_notes,
        declarations=decl_checks,
    )


def load_spot_check_numbers(data_dir: Path) -> list[int]:
    """Load the frozen 42-item spot-check sample numbers from `labels/review-relabel.json`."""
    archive = RelabelArchive.model_validate_json(
        (data_dir / "labels" / "review-relabel.json").read_text()
    )
    return [entry.number for entry in archive.labels]


def review_single_item(
    data_dir: Path,
    number: int,
    cache_dir: Path | None = None,
    upstream_repo: Path | None = None,
    bundle: Path | None = None,
) -> ItemMechanicalReview:
    """Run mechanical checks and prepare the pure-math review packet for `number`."""
    selection = load_selection(data_dir)
    split, record = find_selected_item(selection, number)
    if split == "pilot":
        raise ValueError(f"Item {number} is in the pilot split and has no held-out label.")
    if record.file is None:
        raise ValueError(f"Item {number} has no Lean file path.")
    label = load_label(data_dir, number)
    if label is None:
        raise FileNotFoundError(f"Missing label file labels/out/{number}.json")

    resolved_cache = (cache_dir or default_cache_dir()).expanduser().resolve()
    repo_dir = ensure_upstream_repo(
        resolved_cache,
        required_commit=record.before,
        upstream_repo=upstream_repo,
        bundle=bundle,
    )
    before_src = _read_git_blob(repo_dir, record.before, record.file)
    if before_src is None:
        raise FileNotFoundError(
            f"Could not read {record.file} at before commit {record.before}"
        )
    after_src = _read_git_blob(repo_dir, record.after, record.file)
    pr = load_pr_metadata(data_dir, number)
    pr_url = (
        pr.url
        if pr is not None
        else f"https://github.com/google-deepmind/formal-conjectures/pull/{number}"
    )
    return review_item_sources(
        number=number,
        split=split,
        file_path=record.file,
        pr_title=(pr.title if pr is not None else None),
        pr_url=pr_url,
        label=label,
        before_source=before_src,
        after_source=after_src,
    )


def review_batch(
    data_dir: Path,
    scope: ReviewScope = "sample",
    cache_dir: Path | None = None,
    upstream_repo: Path | None = None,
    bundle: Path | None = None,
) -> MechanicalBatchSummary:
    """Run mechanical verification across the 42-item spot-check sample or all 220 items."""
    selection = load_selection(data_dir)
    by_number: dict[int, tuple[SplitGroup, ItemRecord]] = {
        rec.number: (grp, rec)
        for grp, rec in iter_selected_items(selection, ("main", "early"))
    }
    if scope == "sample":
        target_numbers = load_spot_check_numbers(data_dir)
    else:
        target_numbers = list(by_number.keys())

    first_record = by_number[target_numbers[0]][1]
    resolved_cache = (cache_dir or default_cache_dir()).expanduser().resolve()
    repo_dir = ensure_upstream_repo(
        resolved_cache,
        required_commit=first_record.before,
        upstream_repo=upstream_repo,
        bundle=bundle,
    )

    reviews: list[ItemMechanicalReview] = []
    for num in target_numbers:
        split, rec = by_number[num]
        if rec.file is None:
            raise ValueError(f"Item {num} has no Lean file.")
        label = load_label(data_dir, num)
        if label is None:
            raise FileNotFoundError(f"Missing label for item {num}")
        before_src = _read_git_blob(repo_dir, rec.before, rec.file)
        if before_src is None:
            raise FileNotFoundError(f"Missing {rec.file} at {rec.before}")
        after_src = _read_git_blob(repo_dir, rec.after, rec.file)
        pr = load_pr_metadata(data_dir, num)
        pr_url = (
            pr.url
            if pr is not None
            else f"https://github.com/google-deepmind/formal-conjectures/pull/{num}"
        )
        reviews.append(
            review_item_sources(
                number=num,
                split=split,
                file_path=rec.file,
                pr_title=(pr.title if pr is not None else None),
                pr_url=pr_url,
                label=label,
                before_source=before_src,
                after_source=after_src,
            )
        )

    return MechanicalBatchSummary(
        scope=scope,
        items_checked=len(reviews),
        declarations_checked=sum(len(r.declarations) for r in reviews),
        all_declarations_found=all(r.all_declarations_found for r in reviews),
        sorry_mismatches=[r.number for r in reviews if not r.all_sorry_flags_match],
        denominator_mismatches=[r.number for r in reviews if not r.denominator_matches_label],
        affected_theorem_lookup_failures=[
            r.number for r in reviews if not r.all_affected_theorems_found
        ],
        items_with_answer_slots=sum(1 for r in reviews if r.answer_convention_notes),
        items_with_mathlib_notes=sum(1 for r in reviews if r.mathlib_notes),
        items=reviews,
    )
