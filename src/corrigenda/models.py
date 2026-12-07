"""Pydantic data models and Literal type aliases for Corrigenda."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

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
        distinct: set[ErrorKind] = {
            decl.error for decl in self.declarations if decl.meaning_changes
        }
        if len(distinct) == 1:
            only = next(iter(distinct))
            if only != "no_error":
                return only
        return "mixed"


class PullRequestMetadata(BaseModel):
    """Archived GitHub pull request metadata in labels/pr/<number>/pr.json."""

    model_config = ConfigDict(frozen=True)

    number: int
    title: str
    body: str | None = None
    url: str
    mergedAt: str
    comments: list[dict[str, Any]]
    reviews: list[dict[str, Any]]
    files: list[dict[str, Any]]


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
