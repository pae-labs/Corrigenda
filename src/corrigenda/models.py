"""Pydantic data models and Literal type aliases for Corrigenda."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

SplitGroup = Literal["main", "early", "pilot"]
HeldOutGroup = Literal["main", "early"]
FrameGroup = Literal["pre-2026", "2026-01..08", "2026-09+", "main", "early", "pilot"]
DenominatorStatus = Literal["in", "out_sorry", "out_no_meaning_change"]
ErrorKind = Literal[
    "false",
    "trivial",
    "wrong_definition",
    "too_weak",
    "too_strong",
    "unknown_status",
    "no_error",
]
ErrorCategory = Literal[
    "false",
    "trivial",
    "wrong_definition",
    "too_weak",
    "too_strong",
    "unknown_status",
    "mixed",
]
DeclarationKind = Literal["theorem", "definition", "other"]
ConfidenceLevel = Literal["high", "medium", "low"]
VersionSide = Literal["before", "after"]
SandboxMode = Literal["auto", "bwrap", "none"]
ToolchainName = Literal["v4.17.0", "v4.22.0", "v4.27.0", "v4.33.1"]
ToolchainTarget = Literal["v4.17.0", "v4.22.0", "v4.27.0", "v4.33.1", "heldout", "all"]
ReviewScope = Literal["sample", "all"]
ReviewFormat = Literal["text", "json", "html"]
MathlibConventionId = Literal[
    "real_liminf_limsup",
    "unconditional_tprod_tsum",
    "zmod_zero",
    "empty_fin_or_carrier",
    "nat_truncation_and_div_zero",
    "extremum_and_diam_defaults",
    "fixed_universe_zero",
    "partial_def_opaque",
    "asymptotic_filter_bounds",
]

FROZEN_SELECTION_SHA256: str = "7491e8c0173824ec5e3954650ca9e33a941703c16df42c75de8493bf3929619f"


class MergeCommitRef(BaseModel):
    """Git commit OID on an upstream merge commit."""

    model_config = ConfigDict(frozen=True)

    oid: str


class FrameEntry(BaseModel):
    """One merged pull request labelled misformalization in frame.json."""

    model_config = ConfigDict(frozen=True)

    number: int
    mergedAt: str
    mergeCommit: MergeCommitRef


class ItemRecord(BaseModel):
    """One pull request record in items.json or selection.json."""

    model_config = ConfigDict(frozen=True)

    number: int
    merged: str
    group: FrameGroup
    before: str
    after: str
    file: str | None
    lean_files: int
    toolchain: str
    mentioned: bool
    number_only: bool
    rank: str


class SelectionManifest(BaseModel):
    """The frozen split in selection.json."""

    model_config = ConfigDict(frozen=True)

    main: list[ItemRecord]
    early: list[ItemRecord]
    pilot: list[ItemRecord]
    exposed: list[int]


class DeclarationLabel(BaseModel):
    """Blind error label for one changed Lean declaration."""

    model_config = ConfigDict(frozen=True)

    declaration: str
    kind: DeclarationKind
    old_statement_has_sorry: bool | None
    meaning_changes: bool
    error: ErrorKind
    what_is_wrong: str
    affected_theorems: list[str]


class ItemLabel(BaseModel):
    """Blind label file labels/out/<number>.json."""

    model_config = ConfigDict(frozen=True)

    number: int
    declarations: list[DeclarationLabel]
    denominator: DenominatorStatus
    confidence: ConfidenceLevel
    notes: str

    def error_category(self) -> ErrorCategory | None:
        """Return the item-level error category for denominator=='in' items, or None."""
        if self.denominator != "in":
            return None
        distinct: set[ErrorCategory] = {
            decl.error
            for decl in self.declarations
            if decl.meaning_changes and decl.error != "no_error"
        }
        if len(distinct) == 1:
            return next(iter(distinct))
        return "mixed"


class PullRequestMetadata(BaseModel):
    """Archived GitHub pull request metadata in labels/pr/<number>/pr.json."""

    model_config = ConfigDict(frozen=True)

    number: int
    title: str
    url: str
    mergedAt: str
    files: list[dict[str, Any]]

    # Older archives and locally supplied records may include the discussion.
    body: str | None = None
    comments: list[dict[str, Any]] = Field(default_factory=list)
    reviews: list[dict[str, Any]] = Field(default_factory=list)


class ListedItem(BaseModel):
    """Summary row emitted by `corrigenda list`."""

    model_config = ConfigDict(frozen=True)

    number: int
    split: SplitGroup
    merged: str
    toolchain: str
    file: str
    module: str
    before: str
    after: str
    denominator: DenominatorStatus | None
    error_category: ErrorCategory | None


class ItemDetail(BaseModel):
    """Detailed item view emitted by `corrigenda info`."""

    model_config = ConfigDict(frozen=True)

    number: int
    split: SplitGroup
    merged: str
    toolchain: str
    file: str
    module: str
    before: str
    after: str
    rank: str
    pr_title: str | None = None
    pr_url: str | None = None
    label: ItemLabel | None = None
    diff: str | None = None


class VerifyReport(BaseModel):
    """Dataset integrity and count check emitted by `corrigenda verify`."""

    model_config = ConfigDict(frozen=True)

    data_dir: str
    selection_sha256: str
    selection_sha256_matches: bool
    checksums_verified: int
    frame_count: int
    heldout_count: int
    pilot_count: int
    labels_validated: int
    pr_dirs_present: int
    denominator_by_group: dict[str, dict[str, int]]
    errors_by_group: dict[str, dict[str, int]]


class CheckoutReceipt(BaseModel):
    """Metadata file (.corrigenda.json) written into a checked-out Lean workspace."""

    model_config = ConfigDict(frozen=True)

    number: int
    split: SplitGroup
    at: VersionSide
    commit: str
    toolchain: str
    file: str
    module: str
    workdir: str
    built: bool
    sandbox_used: str
    build_seconds: float | None = None


class AnswerSlotInfo(BaseModel):
    """Syntactic inspection of one `answer(...)` macro occurrence in a statement."""

    model_config = ConfigDict(frozen=True)

    argument: str
    is_sorry: bool
    scoped_under_binders: bool


class MathlibSemanticNote(BaseModel):
    """Pure-mathematics unfolding of a Lean 4 or Mathlib convention in an item."""

    model_config = ConfigDict(frozen=True)

    convention: MathlibConventionId
    triggers: list[str]
    math_meaning: str


class DeclarationMechanicalCheck(BaseModel):
    """Mechanical verification of sorry status, answer slots, and syntactic dependents."""

    model_config = ConfigDict(frozen=True)

    declaration: str
    found_in_before: bool
    found_in_after: bool
    before_kind: DeclarationKind | None
    before_category: str | None = None
    after_category: str | None = None
    before_signature: str | None = None
    after_signature: str | None = None
    mechanical_old_has_sorry: bool | None
    labelled_old_has_sorry: bool | None
    sorry_matches_label: bool
    before_answer_slots: list[AnswerSlotInfo]
    after_answer_slots: list[AnswerSlotInfo]
    syntactic_dependent_theorems: list[str]
    labelled_affected_theorems: list[str]
    affected_theorems_found_in_before: bool


class ItemMechanicalReview(BaseModel):
    """Mechanical pre-check and pure-math review packet for one held-out item."""

    model_config = ConfigDict(frozen=True)

    number: int
    split: SplitGroup
    file: str
    pr_title: str | None = None
    pr_url: str
    labelled_denominator: DenominatorStatus
    mechanical_denominator: DenominatorStatus
    denominator_matches_label: bool
    all_declarations_found: bool
    all_sorry_flags_match: bool
    all_affected_theorems_found: bool
    answer_convention_notes: list[str]
    mathlib_notes: list[MathlibSemanticNote]
    declarations: list[DeclarationMechanicalCheck]


class MechanicalBatchSummary(BaseModel):
    """Aggregated mechanical check report across the 42-item sample or all 220 items."""

    model_config = ConfigDict(frozen=True)

    scope: ReviewScope
    items_checked: int
    declarations_checked: int
    all_declarations_found: bool
    sorry_mismatches: list[int]
    denominator_mismatches: list[int]
    affected_theorem_lookup_failures: list[int]
    items_with_answer_slots: int
    items_with_mathlib_notes: int
    items: list[ItemMechanicalReview]


class HumanAuditDeclaration(BaseModel):
    """One labelled declaration paired with its mechanical signatures and dependents."""

    model_config = ConfigDict(frozen=True)

    declaration: str
    kind: DeclarationKind
    meaning_changes: bool
    error: ErrorKind
    what_is_wrong: str
    old_statement_has_sorry: bool | None
    before_signature: str | None = None
    after_signature: str | None = None
    labelled_affected_theorems: list[str]
    syntactic_dependent_theorems: list[str]
    extra_syntactic_dependents: list[str]


class HumanAuditCard(BaseModel):
    """Self-contained pure-math spot-check card for one Corrigenda PR."""

    model_config = ConfigDict(frozen=True)

    card_id: str
    number: int
    split: SplitGroup
    toolchain: str
    file: str
    pr_title: str
    pr_url: str
    pr_body: str
    pr_comments: list[str]
    labelled_denominator: DenominatorStatus
    mechanical_denominator: DenominatorStatus
    denominator_matches_label: bool
    error_category: ErrorCategory | None
    label_confidence: ConfidenceLevel
    label_notes: str
    all_declarations_found: bool
    all_sorry_flags_match: bool
    all_affected_theorems_found: bool
    answer_convention_notes: list[str]
    mathlib_notes: list[MathlibSemanticNote]
    declarations: list[HumanAuditDeclaration]
    unified_diff: str
    before_source: str
    after_source: str


class HumanAuditPacket(BaseModel):
    """Interactive HTML / JSON spot-check audit packet for Corrigenda."""

    model_config = ConfigDict(frozen=True)

    packet_id: str
    benchmark: str = "Corrigenda"
    scope: str
    card_count: int
    cards: list[HumanAuditCard]
