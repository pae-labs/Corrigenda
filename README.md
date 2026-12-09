# Corrigenda: Real Lean 4 Misformalizations Fixed in `formal-conjectures`

**Corrigenda** is a Defects4J-style benchmark of **220 real Lean 4 misformalizations** mined from [`google-deepmind/formal-conjectures`](https://github.com/google-deepmind/formal-conjectures). Every item pairs:

- **`before`** — the Lean repository at the parent of a merged `misformalization` pull request, verified to compile cleanly on its pinned Lean toolchain (`v4.17.0`, `v4.22.0`, or `v4.33.1`) with zero git history exposed;
- **`after`** — the merge commit containing the contributor's fix (the answer key);
- **`labels/out/<number>.json`** — a blind declaration-level error label (`false`, `trivial`, `wrong_definition`, `too_weak`, `too_strong`, `unknown_status`, or `no_error`) written from the pull request alone (`labels/pr/<number>/`) before any audit output was opened.

Of the 220 held-out items (`170` in `main`, `50` in `early`), **144 items** form the scored detection denominator (`112 main` + `32 early`), while `65` items whose affected statements contain `sorry` (`out_sorry`) and `11` items whose fix preserves mathematical meaning (`out_no_meaning_change`) were set aside before reading any tool output.

## Quick Start (One-Command CLI)

Requires Python 3.12+ and Lean's toolchain manager [`elan`](https://lean-lang.org/install/).

```bash
# Run directly with uv from a clone (or install with `uv tool install .`)
uv run corrigenda verify
uv run corrigenda list --denominator in
uv run corrigenda info 561 --diff
uv run corrigenda review --scope sample
uv run corrigenda review 5482

# Check out and compile item 561 at its faulty (`before`) or fixed (`after`) version
uv run corrigenda checkout 561 --at before -w /tmp/corrigenda-561-before
uv run corrigenda checkout 561 --at after  -w /tmp/corrigenda-561-after
```

On first build, `corrigenda` downloads the 16 MB upstream git bundle (`formal-conjectures-2026-12-03.bundle` from the `v1.0.0` GitHub Release, or clones upstream if unavailable) into `~/.cache/corrigenda/` and prepares one shared Mathlib `.lake` dependency cache per Lean toolchain via `lake exe cache get`. Subsequent checkouts on the same toolchain reuse that `.lake` cache (using CoW reflinks where supported) and compile only the target module (`lake build +<Module>`), offline inside `bubblewrap` (`--unshare-net`) on Linux when available.

To pre-warm all three held-out toolchains (`v4.17.0`, `v4.22.0`, `v4.33.1`) ahead of an offline batch run:

```bash
uv run corrigenda warmup --toolchain heldout
```

## CLI Reference

| Command | Purpose |
|---|---|
| `corrigenda verify [--json]` | Verify `SHA256SUMS`, the frozen `selection.json` SHA-256 (`7491e8c0…`), all 220 blind labels, PR material, and the denominator table |
| `corrigenda list [-g main\|early\|pilot] [-d in\|out_sorry\|out_no_meaning_change] [-e <error>] [--json]` | List items with toolchain, Lean file, module name, denominator status, and error category |
| `corrigenda info <number> [--diff] [--json]` | Display commits, PR title/URL, declaration-level blind labels, affected theorems, and optional unified diff |
| `corrigenda review [<number>] [-s sample\|all] [--json]` | Mechanically verify `old_statement_has_sorry`, `answer(sorry)` scope, syntactic `affected_theorems`, and `denominator`, and unfold Lean 4 / Mathlib conventions into pure-math review cards |
| `corrigenda warmup [-t heldout\|all\|v4.17.0\|v4.22.0\|v4.33.1]` | Fetch the upstream git bundle and prepare shared per-toolchain Mathlib `.lake` caches |
| `corrigenda checkout <number> -w <dir> [--at before\|after] [--build/--no-build] [--sandbox auto\|bwrap\|none]` | Materialize a history-free Lean workspace at `before` or `after`, compile `+<Module>`, and write `.corrigenda.json` |

Environment overrides:
- `CORRIGENDA_CACHE_DIR` — cache root (default `~/.cache/corrigenda`)
- `CORRIGENDA_BUNDLE` — path to a pre-downloaded `formal-conjectures-2026-12-03.bundle`
- `CORRIGENDA_UPSTREAM_REPO` — path to an existing local git clone of `formal-conjectures`
- `CORRIGENDA_BASE_DIR` — path to pre-warmed `<toolchain>/.lake` directories

## Repository Layout

| Path | Contents |
|---|---|
| `frame.json` | All 516 merged `misformalization` pull requests on 2026-12-03 |
| `items.json` | Per-PR commits, changed Lean path, toolchain, exposure flag, and SHA-256 rank |
| `selection.json` | Frozen split: `main` (170), `early` (50), `pilot` (20), `exposed` (46); SHA-256 `7491e8c0173824ec5e3954650ca9e33a941703c16df42c75de8493bf3929619f` |
| `builds/` | Recorded build exit codes and wall times (`heldout-build.tsv`, `pilot-build.tsv`, `after-build.tsv`) |
| `labels/prompt.md` | Prompt used to write each blind label from its pull request alone |
| `labels/out/<number>.json` | The 220 blind labels |
| `labels/pr/<number>/` | The pull request material each label read (`item.json`, `pr.json`, `full.diff`) |
| `labels/review.md` | Frozen 42-item spot-check sample, mechanical discharge of `answer(sorry)`/Mathlib layers (`corrigenda review`), and three-way blind LLM-judge cross-check + manual adjudication across all 144 scored items |
| `labels/review-relabel.json` | The second model's blind labels of the 42 sampled items, in the format of `labels/out/` |
| `archive/` | Original provenance scripts from the 2026-12-03/06 freeze (`lock.py`, `select.py`, `build.sh`, `build_after.sh`, `run_label.sh`) |
| `src/corrigenda/` | Typed Typer + Pydantic CLI and workspace builder |
| `SHA256SUMS` | SHA-256 checksums of all frozen dataset files and archived scripts |

## Detection Rule Summary

A formalization-auditing tool detects a scored (`denominator == "in"`) item when at least one of its kernel-checked certificates relies on the error described in `labels/out/<number>.json` and the same argument does not settle the fixed (`after`) version:

1. **Machine screen at `after`**: Replaying a certificate's proof term against the rebuilt goal in an `--at after` workspace automatically rules out any certificate that still typechecks after the fix.
2. **Comparison with the label**: Certificates rejected at `after` (or whose target declaration was renamed/removed) are checked against `what_is_wrong` in the blind label. When a fix negates the old claim, refuting the old statement counts; when the same mathematical construction still refutes or proves the fixed statement (an incomplete upstream fix), or exposes an unrelated bug on another declaration, it is reported separately and not counted as a detection.

## License and Attribution

Licensed under the Apache License, Version 2.0 (see [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE)). Upstream pull request diffs, commit identifiers, and quoted Lean statements derive from [`google-deepmind/formal-conjectures`](https://github.com/google-deepmind/formal-conjectures) (`Copyright 2025-2026 The Formal Conjectures Authors`, Apache-2.0).
