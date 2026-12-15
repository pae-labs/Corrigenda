"""Typer CLI for the Corrigenda Lean 4 misformalization benchmark."""
from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from pydantic import TypeAdapter

from .html_review import build_human_audit_packet, render_interactive_html
from .mechanical import review_batch, review_single_item
from .models import (
    DenominatorStatus,
    ErrorCategory,
    ListedItem,
    ReviewFormat,
    ReviewScope,
    SandboxMode,
    SplitGroup,
    ToolchainTarget,
    VersionSide,
)
from .store import get_item_detail, list_items, resolve_data_dir, verify_dataset
from .workspace import checkout_item, warmup_caches

app: typer.Typer = typer.Typer(
    name="corrigenda",
    help="Corrigenda: Defects4J-style benchmark of 220 real Lean 4 misformalizations.",
    no_args_is_help=True,
)

DataDirOption = Annotated[
    Path | None,
    typer.Option("--data-dir", help="Override path to Corrigenda dataset directory."),
]


@app.command("list")
def cmd_list(
    group: Annotated[
        SplitGroup | None,
        typer.Option("--group", "-g", help="Split to list (defaults to held-out main + early)."),
    ] = None,
    denominator: Annotated[
        DenominatorStatus | None,
        typer.Option("--denominator", "-d", help="Filter by denominator status."),
    ] = None,
    error: Annotated[
        ErrorCategory | None,
        typer.Option("--error", "-e", help="Filter scored items by error category."),
    ] = None,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Emit JSON array instead of a TSV table."),
    ] = False,
    data_dir: DataDirOption = None,
) -> None:
    """List Corrigenda items, toolchains, denominator statuses, and error categories."""
    rows = list_items(
        resolve_data_dir(data_dir),
        group=group,
        denominator=denominator,
        error=error,
    )
    if as_json:
        adapter: TypeAdapter[list[ListedItem]] = TypeAdapter(list[ListedItem])
        print(adapter.dump_json(rows, indent=2).decode())
        return

    print("number\tsplit\ttoolchain\tdenominator\terror\tfile")
    for row in rows:
        denom = row.denominator or "-"
        err = row.error_category or "-"
        print(f"{row.number}\t{row.split}\t{row.toolchain}\t{denom}\t{err}\t{row.file}")


@app.command("info")
def cmd_info(
    number: Annotated[int, typer.Argument(help="Pull request / item number (e.g. 561).")],
    diff: Annotated[
        bool,
        typer.Option("--diff", help="Include the unified git diff between before and after."),
    ] = False,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Emit structured JSON."),
    ] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Show commits, Lean module, blind label, and optional diff for one item."""
    root = resolve_data_dir(data_dir)
    try:
        detail = get_item_detail(root, number, include_diff=diff)
    except KeyError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc

    if as_json:
        print(detail.model_dump_json(indent=2))
        return

    print(f"Item:        {detail.number} ({detail.split})")
    if detail.pr_title:
        print(f"PR Title:    {detail.pr_title}")
    if detail.pr_url:
        print(f"PR URL:      {detail.pr_url}")
    print(f"Merged:      {detail.merged}")
    print(f"Toolchain:   {detail.toolchain}")
    print(f"File:        {detail.file}")
    print(f"Module:      {detail.module}")
    print(f"Before:      {detail.before}")
    print(f"After:       {detail.after}")
    if detail.label is not None:
        cat = detail.label.error_category() or "-"
        print(f"Denominator: {detail.label.denominator} (category: {cat}, confidence: {detail.label.confidence})")
        for decl in detail.label.declarations:
            print(f"  - {decl.declaration} [{decl.kind}, error={decl.error}, meaning_changes={decl.meaning_changes}]")
            print(f"    {decl.what_is_wrong}")
            if decl.affected_theorems:
                print(f"    affected: {', '.join(decl.affected_theorems)}")
        if detail.label.notes:
            print(f"Notes:       {detail.label.notes}")
    if detail.diff is not None:
        print("\n--- Unified Diff ---")
        print(detail.diff.rstrip("\n"))


@app.command("verify")
def cmd_verify(
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Emit structured JSON verification report."),
    ] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Verify SHA256SUMS, frozen selection hash, all 220 blind labels, and paper counts."""
    report = verify_dataset(resolve_data_dir(data_dir))
    if as_json:
        print(report.model_dump_json(indent=2))
        return

    print(f"Data directory:   {report.data_dir}")
    print(f"selection.json:   {report.selection_sha256} (matches frozen hash: {report.selection_sha256_matches})")
    print(f"SHA256SUMS:       {report.checksums_verified} files verified")
    print(f"Frame PRs:        {report.frame_count}")
    print(f"Held-out items:   {report.heldout_count} (labels: {report.labels_validated}, PR dirs: {report.pr_dirs_present})")
    print(f"Pilot items:      {report.pilot_count}")
    for split, counts in report.denominator_by_group.items():
        print(
            f"Denominator [{split}]: in={counts['in']}, "
            f"out_sorry={counts['out_sorry']}, "
            f"out_no_meaning_change={counts['out_no_meaning_change']}"
        )


@app.command("warmup")
def cmd_warmup(
    toolchain: Annotated[
        ToolchainTarget,
        typer.Option(
            "--toolchain",
            "-t",
            help="Toolchain base(s) to prepare ('heldout' = v4.17.0, v4.22.0, v4.33.1).",
        ),
    ] = "heldout",
    cache_dir: Annotated[
        Path | None,
        typer.Option("--cache-dir", help="Cache directory (default: ~/.cache/corrigenda)."),
    ] = None,
    base_dir: Annotated[
        Path | None,
        typer.Option("--base-dir", help="Directory for shared per-toolchain .lake bases."),
    ] = None,
    upstream_repo: Annotated[
        Path | None,
        typer.Option("--upstream-repo", help="Existing local clone of formal-conjectures."),
    ] = None,
    bundle: Annotated[
        Path | None,
        typer.Option("--bundle", help="Path to formal-conjectures-2026-12-03.bundle."),
    ] = None,
    data_dir: DataDirOption = None,
) -> None:
    """Download upstream git bundle and pre-warm shared Mathlib caches per Lean toolchain."""
    prepared = warmup_caches(
        data_dir=resolve_data_dir(data_dir),
        target=toolchain,
        cache_dir=cache_dir,
        base_dir=base_dir,
        upstream_repo=upstream_repo,
        bundle=bundle,
    )
    print(f"Prepared Corrigenda bases for toolchains: {', '.join(prepared)}")


@app.command("checkout")
def cmd_checkout(
    number: Annotated[int, typer.Argument(help="Item number to check out (e.g. 561).")],
    workdir: Annotated[
        Path,
        typer.Option("--workdir", "-w", help="Destination directory for the Lean workspace."),
    ],
    at: Annotated[
        VersionSide,
        typer.Option("--at", help="Check out faulty ('before') or fixed ('after') commit."),
    ] = "before",
    build: Annotated[
        bool,
        typer.Option("--build/--no-build", help="Compile the item's Lean module via Lake."),
    ] = True,
    sandbox: Annotated[
        SandboxMode,
        typer.Option("--sandbox", help="Offline build isolation ('auto' uses bwrap on Linux when available)."),
    ] = "auto",
    cache_dir: Annotated[
        Path | None,
        typer.Option("--cache-dir", help="Cache directory (default: ~/.cache/corrigenda)."),
    ] = None,
    base_dir: Annotated[
        Path | None,
        typer.Option("--base-dir", help="Directory of pre-warmed per-toolchain .lake bases."),
    ] = None,
    upstream_repo: Annotated[
        Path | None,
        typer.Option("--upstream-repo", help="Existing local clone of formal-conjectures."),
    ] = None,
    bundle: Annotated[
        Path | None,
        typer.Option("--bundle", help="Path to formal-conjectures-2026-12-03.bundle."),
    ] = None,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Emit CheckoutReceipt as JSON."),
    ] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Check out one Corrigenda item at `before` or `after` and optionally compile it."""
    receipt = checkout_item(
        data_dir=resolve_data_dir(data_dir),
        number=number,
        workdir=workdir,
        at=at,
        build=build,
        sandbox=sandbox,
        cache_dir=cache_dir,
        base_dir=base_dir,
        upstream_repo=upstream_repo,
        bundle=bundle,
    )
    if as_json:
        print(receipt.model_dump_json(indent=2))
        return

    status = (
        f"built +{receipt.module} ({receipt.build_seconds}s, sandbox={receipt.sandbox_used})"
        if receipt.built
        else "source exported (--no-build)"
    )
    print(f"Checked out item {receipt.number} ({receipt.at} @ {receipt.commit[:12]}) -> {receipt.workdir} [{status}]")


@app.command("review")
def cmd_review(
    number: Annotated[
        int | None,
        typer.Argument(
            help="Optional item number to render a pure-math review packet (omit for batch check)."
        ),
    ] = None,
    scope: Annotated[
        ReviewScope,
        typer.Option(
            "--scope",
            "-s",
            help="Batch scope when <number> is omitted ('sample' = 42 spot-check items, 'all' = 220).",
        ),
    ] = "sample",
    cache_dir: Annotated[
        Path | None,
        typer.Option("--cache-dir", help="Cache directory (default: ~/.cache/corrigenda)."),
    ] = None,
    upstream_repo: Annotated[
        Path | None,
        typer.Option("--upstream-repo", help="Existing local clone of formal-conjectures."),
    ] = None,
    bundle: Annotated[
        Path | None,
        typer.Option("--bundle", help="Path to formal-conjectures-2026-12-03.bundle."),
    ] = None,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Emit structured JSON output (shorthand for --format json)."),
    ] = False,
    fmt: Annotated[
        ReviewFormat,
        typer.Option("--format", "-f", help="Output format: text, json, or html (interactive audit page)."),
    ] = "text",
    out: Annotated[
        Path | None,
        typer.Option("--out", "-o", help="Write rendered output to a file path instead of stdout."),
    ] = None,
    data_dir: DataDirOption = None,
) -> None:
    """Mechanically discharge `answer(sorry)`/denominator checks and unfold Mathlib conventions."""
    root = resolve_data_dir(data_dir)
    effective_fmt: ReviewFormat = "json" if (as_json and fmt == "text") else fmt

    if effective_fmt == "html":
        try:
            audit_packet = build_human_audit_packet(
                data_dir=root,
                number=number,
                scope=scope,
                cache_dir=cache_dir,
                upstream_repo=upstream_repo,
                bundle=bundle,
            )
        except (KeyError, ValueError, FileNotFoundError) as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(code=1) from exc
        rendered_html = render_interactive_html(audit_packet)
        if out is not None:
            out_path = out.expanduser().resolve()
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(rendered_html, encoding="utf-8")
            print(f"Wrote {out_path} ({audit_packet.card_count} cards, packet={audit_packet.packet_id})")
        else:
            print(rendered_html, end="")
        return

    if number is not None:
        try:
            packet = review_single_item(
                data_dir=root,
                number=number,
                cache_dir=cache_dir,
                upstream_repo=upstream_repo,
                bundle=bundle,
            )
            detail = get_item_detail(root, number, include_diff=False)
        except (KeyError, ValueError, FileNotFoundError) as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(code=1) from exc

        if effective_fmt == "json":
            rendered_json = packet.model_dump_json(indent=2)
            if out is not None:
                out_path = out.expanduser().resolve()
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(rendered_json + "\n", encoding="utf-8")
                print(f"Wrote {out_path}")
            else:
                print(rendered_json)
            return

        print(f"Item:        {packet.number} ({packet.split})")
        if packet.pr_title:
            print(f"PR Title:    {packet.pr_title}")
        print(f"PR URL:      {packet.pr_url}")
        print(f"File:        {packet.file}")
        print("\n[1] Mechanical Checks (discharged automatically)")
        print(
            f"  Denominator: {packet.mechanical_denominator} "
            f"(matches label {packet.labelled_denominator}: {packet.denominator_matches_label})"
        )
        print(
            f"  Declarations found: {packet.all_declarations_found} | "
            f"sorry flags match: {packet.all_sorry_flags_match} | "
            f"affected theorems found: {packet.all_affected_theorems_found}"
        )
        for note in packet.answer_convention_notes:
            print(f"  - {note}")
        for dchk in packet.declarations:
            extra_deps = [
                t
                for t in dchk.syntactic_dependent_theorems
                if t not in dchk.labelled_affected_theorems
            ]
            if extra_deps:
                print(
                    f"  - Syntactic dependents of `{dchk.declaration}` judged unchanged in meaning: "
                    f"{', '.join(extra_deps)}"
                )

        print("\n[2] Lean 4 / Mathlib Semantics (unfolded to pure math)")
        if not packet.mathlib_notes:
            print("  None (standard mathematical notation throughout).")
        else:
            for mnote in packet.mathlib_notes:
                triggers = ", ".join(mnote.triggers)
                print(f"  - [{mnote.convention}] ({triggers}): {mnote.math_meaning}")

        print("\n[3] Pure-Mathematical Claims for Human Review")
        if detail.label is not None and not detail.label.declarations:
            print("  No auditable declaration changed mathematical meaning.")
        elif detail.label is not None:
            chk_by_name = {c.declaration: c for c in packet.declarations}
            for decl in detail.label.declarations:
                c = chk_by_name[decl.declaration]
                print(
                    f"  * {decl.declaration} [{decl.kind}] "
                    f"meaning_changes={decl.meaning_changes}, error={decl.error}"
                )
                print(f"    Claim: {decl.what_is_wrong}")
                if c.before_signature:
                    print(f"    Before: {c.before_signature}")
                if c.after_signature:
                    print(f"    After:  {c.after_signature}")
        return

    summary = review_batch(
        data_dir=root,
        scope=scope,
        cache_dir=cache_dir,
        upstream_repo=upstream_repo,
        bundle=bundle,
    )
    if effective_fmt == "json":
        rendered_summary = summary.model_dump_json(indent=2)
        if out is not None:
            out_path = out.expanduser().resolve()
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(rendered_summary + "\n", encoding="utf-8")
            print(f"Wrote {out_path}")
        else:
            print(rendered_summary)
    else:
        print(f"Scope:                  {summary.scope} ({summary.items_checked} items)")
        print(f"Declarations checked:   {summary.declarations_checked}")
        print(f"All declarations found: {summary.all_declarations_found}")
        print(f"Sorry flag mismatches:  {len(summary.sorry_mismatches)}")
        print(f"Denominator mismatches: {len(summary.denominator_mismatches)}")
        print(f"Affected lookup fails:  {len(summary.affected_theorem_lookup_failures)}")
        print(f"Items w/ answer(sorry): {summary.items_with_answer_slots}")
        print(f"Items w/ Mathlib notes: {summary.items_with_mathlib_notes}")

    if (
        not summary.all_declarations_found
        or summary.sorry_mismatches
        or summary.denominator_mismatches
        or summary.affected_theorem_lookup_failures
    ):
        raise typer.Exit(code=1)


def main() -> None:
    """Console entry point."""
    app()


if __name__ == "__main__":
    main()
