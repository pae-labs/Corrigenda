"""Dataset discovery, loading, Lean module naming, and integrity verification."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import get_args

from pydantic import TypeAdapter

from .models import (
    FROZEN_SELECTION_SHA256,
    DenominatorStatus,
    ErrorCategory,
    FrameEntry,
    HeldOutGroup,
    ItemDetail,
    ItemLabel,
    ItemRecord,
    ListedItem,
    PullRequestMetadata,
    SelectionManifest,
    SplitGroup,
    VerifyReport,
)

EXPECTED_DENOMINATOR: dict[str, dict[str, int]] = {
    "main": {"in": 112, "out_sorry": 49, "out_no_meaning_change": 9},
    "early": {"in": 32, "out_sorry": 16, "out_no_meaning_change": 2},
}


def resolve_data_dir(explicit: Path | None = None) -> Path:
    """Locate the Corrigenda dataset directory from an option, repo checkout, or wheel."""
    if explicit is not None:
        resolved = explicit.expanduser().resolve()
        if not (resolved / "selection.json").is_file():
            raise FileNotFoundError(f"selection.json not found in {resolved}")
        return resolved

    here = Path(__file__).resolve()
    bundled = here.parent / "_bundled_data"
    repo_root = here.parents[2]
    for candidate in (repo_root, bundled):
        if (candidate / "selection.json").is_file():
            return candidate
    raise FileNotFoundError(
        "Could not locate Corrigenda dataset files (selection.json). Pass --data-dir explicitly."
    )


def lean_module_name(lean_path: str) -> str:
    """Convert a relative `.lean` file path into its Lean 4 module identifier without regex."""
    if not lean_path.endswith(".lean"):
        raise ValueError(f"Expected a .lean file path, got {lean_path!r}")
    stem = lean_path.removesuffix(".lean")
    parts = stem.split("/")
    if not parts or any(not part for part in parts):
        raise ValueError(f"Invalid Lean path {lean_path!r}")
    rendered: list[str] = []
    for part in parts:
        normalized = part.replace("_", "a").replace("'", "a")
        is_plain = normalized.isalnum() and not part[0].isdigit() and part.isascii()
        rendered.append(part if is_plain else f"«{part}»")
    return ".".join(rendered)


def sha256_file(path: Path) -> str:
    """Compute the lowercase hex SHA-256 digest of a file."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_selection(data_dir: Path) -> SelectionManifest:
    """Parse and validate selection.json."""
    return SelectionManifest.model_validate_json((data_dir / "selection.json").read_text())


def load_frame(data_dir: Path) -> list[FrameEntry]:
    """Parse and validate frame.json."""
    adapter: TypeAdapter[list[FrameEntry]] = TypeAdapter(list[FrameEntry])
    return adapter.validate_json((data_dir / "frame.json").read_text())


def load_label(data_dir: Path, number: int) -> ItemLabel | None:
    """Load labels/out/<number>.json if present (held-out items have labels; pilot items do not)."""
    path = data_dir / "labels" / "out" / f"{number}.json"
    if not path.is_file():
        return None
    return ItemLabel.model_validate_json(path.read_text())


def load_pr_metadata(data_dir: Path, number: int) -> PullRequestMetadata | None:
    """Load labels/pr/<number>/pr.json if present."""
    path = data_dir / "labels" / "pr" / str(number) / "pr.json"
    if not path.is_file():
        return None
    return PullRequestMetadata.model_validate_json(path.read_text())


def load_pr_diff(data_dir: Path, number: int) -> str | None:
    """Load labels/pr/<number>/full.diff if present."""
    path = data_dir / "labels" / "pr" / str(number) / "full.diff"
    if not path.is_file():
        return None
    return path.read_text()


def iter_selected_items(
    selection: SelectionManifest,
    groups: tuple[SplitGroup, ...] = ("main", "early", "pilot"),
) -> list[tuple[SplitGroup, ItemRecord]]:
    """Return `(split_group, item_record)` pairs in frozen rank order."""
    pairs: list[tuple[SplitGroup, ItemRecord]] = []
    for group in groups:
        records: list[ItemRecord] = getattr(selection, group)
        for record in records:
            pairs.append((group, record))
    return pairs


def find_selected_item(
    selection: SelectionManifest, number: int
) -> tuple[SplitGroup, ItemRecord]:
    """Look up an item number across main, early, and pilot splits."""
    for split, record in iter_selected_items(selection):
        if record.number == number:
            return split, record
    raise KeyError(
        f"Item {number} is not in Corrigenda's selected splits (main, early, pilot)."
    )


def list_items(
    data_dir: Path,
    group: SplitGroup | None = None,
    denominator: DenominatorStatus | None = None,
    error: ErrorCategory | None = None,
) -> list[ListedItem]:
    """Filter and return summary rows across Corrigenda splits."""
    selection = load_selection(data_dir)
    groups: tuple[SplitGroup, ...] = (group,) if group is not None else ("main", "early")
    rows: list[ListedItem] = []
    for split, record in iter_selected_items(selection, groups):
        if record.file is None:
            raise ValueError(f"Selected item {record.number} is missing a Lean file path.")
        label = load_label(data_dir, record.number)
        denom = label.denominator if label is not None else None
        category = label.error_category() if label is not None else None
        if denominator is not None and denom != denominator:
            continue
        if error is not None and category != error:
            continue
        rows.append(
            ListedItem(
                number=record.number,
                split=split,
                merged=record.merged,
                toolchain=record.toolchain,
                file=record.file,
                module=lean_module_name(record.file),
                before=record.before,
                after=record.after,
                denominator=denom,
                error_category=category,
            )
        )
    return rows


def get_item_detail(data_dir: Path, number: int, include_diff: bool = False) -> ItemDetail:
    """Assemble full item details, blind label, PR metadata, and optional unified diff."""
    selection = load_selection(data_dir)
    split, record = find_selected_item(selection, number)
    if record.file is None:
        raise ValueError(f"Selected item {number} has no Lean file.")
    label = load_label(data_dir, number)
    pr = load_pr_metadata(data_dir, number)
    diff = load_pr_diff(data_dir, number) if include_diff else None
    return ItemDetail(
        number=record.number,
        split=split,
        merged=record.merged,
        toolchain=record.toolchain,
        file=record.file,
        module=lean_module_name(record.file),
        before=record.before,
        after=record.after,
        rank=record.rank,
        pr_title=pr.title if pr is not None else None,
        pr_url=pr.url if pr is not None else f"https://github.com/google-deepmind/formal-conjectures/pull/{number}",
        label=label,
        diff=diff,
    )


def verify_checksums_file(data_dir: Path) -> int:
    """Verify every line in SHA256SUMS without invoking external sha256sum."""
    sums_path = data_dir / "SHA256SUMS"
    if not sums_path.is_file():
        raise FileNotFoundError(f"Missing SHA256SUMS in {data_dir}")
    checked = 0
    for raw_line in sums_path.read_text().splitlines():
        line = raw_line.strip()
        if not line:
            continue
        expected, sep, rel_path = line.partition("  ")
        if not sep or not rel_path:
            raise ValueError(f"Malformed line in SHA256SUMS: {raw_line!r}")
        target = data_dir / rel_path
        if not target.is_file():
            raise FileNotFoundError(f"File listed in SHA256SUMS does not exist: {target}")
        actual = sha256_file(target)
        if actual != expected:
            raise ValueError(
                f"SHA-256 mismatch for {rel_path}: expected {expected}, got {actual}"
            )
        checked += 1
    return checked


def verify_dataset(data_dir: Path) -> VerifyReport:
    """Verify SHA256SUMS, frozen selection hash, all 220 labels, PR material, and paper counts."""
    checked = verify_checksums_file(data_dir)
    selection_hash = sha256_file(data_dir / "selection.json")
    hash_ok = selection_hash == FROZEN_SELECTION_SHA256
    if not hash_ok:
        raise ValueError(
            f"selection.json SHA-256 {selection_hash} != frozen {FROZEN_SELECTION_SHA256}"
        )

    frame = load_frame(data_dir)
    selection = load_selection(data_dir)
    heldout_groups: tuple[HeldOutGroup, ...] = get_args(HeldOutGroup)

    denom_by_group: dict[str, dict[str, int]] = {
        g: {"in": 0, "out_sorry": 0, "out_no_meaning_change": 0} for g in heldout_groups
    }
    errors_by_group: dict[str, dict[str, int]] = {g: {} for g in heldout_groups}
    labels_validated = 0
    pr_dirs_present = 0

    for group in heldout_groups:
        records: list[ItemRecord] = getattr(selection, group)
        for record in records:
            label = load_label(data_dir, record.number)
            if label is None:
                raise FileNotFoundError(f"Missing label for held-out item {record.number}")
            if label.number != record.number:
                raise ValueError(
                    f"Label number mismatch: file {record.number}.json has {label.number}"
                )
            labels_validated += 1
            denom_by_group[group][label.denominator] += 1
            cat = label.error_category()
            if cat is not None:
                errors_by_group[group][cat] = errors_by_group[group].get(cat, 0) + 1

            pr_dir = data_dir / "labels" / "pr" / str(record.number)
            pr = load_pr_metadata(data_dir, record.number)
            if pr is None:
                raise FileNotFoundError(f"Missing PR metadata for item {record.number}")
            expected_url = f"https://github.com/google-deepmind/formal-conjectures/pull/{record.number}"
            if pr.number != record.number or pr.url != expected_url:
                raise ValueError(f"Incorrect upstream PR link for item {record.number}")
            for req in ("item.json", "full.diff"):
                if not (pr_dir / req).is_file():
                    raise FileNotFoundError(f"Missing PR material {pr_dir / req}")
            pr_dirs_present += 1

    if denom_by_group != EXPECTED_DENOMINATOR:
        raise ValueError(
            f"Denominator table mismatch: got {denom_by_group}, expected {EXPECTED_DENOMINATOR}"
        )

    return VerifyReport(
        data_dir=str(data_dir),
        selection_sha256=selection_hash,
        selection_sha256_matches=hash_ok,
        checksums_verified=checked,
        frame_count=len(frame),
        heldout_count=len(selection.main) + len(selection.early),
        pilot_count=len(selection.pilot),
        labels_validated=labels_validated,
        pr_dirs_present=pr_dirs_present,
        denominator_by_group=denom_by_group,
        errors_by_group={g: dict(sorted(errors_by_group[g].items())) for g in heldout_groups},
    )
