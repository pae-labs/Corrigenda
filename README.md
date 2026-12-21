# Corrigenda: Real Lean 4 Misformalizations Fixed in `formal-conjectures`

**Corrigenda** is a Defects4J-style benchmark of **220 real Lean 4 misformalizations** mined from [`google-deepmind/formal-conjectures`](https://github.com/google-deepmind/formal-conjectures). Every item pairs:

- **`before`** — the Lean repository at the parent of a merged `misformalization` pull request, verified to compile cleanly on its pinned Lean toolchain (`v4.17.0`, `v4.22.0`, or `v4.33.1`) with zero git history exposed;
- **`after`** — the merge commit containing the contributor's fix (the answer key);
- **`labels/out/<number>.json`** — a blind declaration-level error label (`false`, `trivial`, `wrong_definition`, `too_weak`, `too_strong`, `unknown_status`, or `no_error`) written from the pull request and its source changes before any audit output was opened.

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

On first build, `corrigenda` downloads the 13.84 MiB [upstream Git bundle](https://github.com/pae-labs/Corrigenda/releases/tag/v1.0.0) (`formal-conjectures-2026-12-03.bundle` from the `v1.0.0` GitHub Release, or clones upstream if unavailable) into `~/.cache/corrigenda/` and prepares one shared Mathlib `.lake` dependency cache per Lean toolchain via `lake exe cache get`. Subsequent checkouts on the same toolchain reuse that `.lake` cache (using CoW reflinks where supported) and compile only the target module (`lake build +<Module>`), offline inside `bubblewrap` (`--unshare-net`) on Linux when available.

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
| `labels/pr/<number>/` | Commit pair and file path (`item.json`), PR metadata and source link (`pr.json`), and the upstream code change (`full.diff`) |
| `labels/review.md` | Frozen 42-item spot-check sample, mechanical discharge of `answer(sorry)`/Mathlib layers (`corrigenda review`), and three-way blind LLM-judge cross-check + manual adjudication across all 144 scored items |
| `labels/review-relabel.json` | The second model's blind labels of the 42 sampled items, in the format of `labels/out/` |
| `archive/` | Provenance scripts with local paths made configurable (`lock.py`, `select.py`, `build.sh`, `build_after.sh`, `run_label.sh`) |
| `src/corrigenda/` | Typed Typer + Pydantic CLI and workspace builder |
| `SHA256SUMS` | SHA-256 checksums of the data, labels, PR records, diffs and archived scripts |

## Inspect the source of a label

`uv run corrigenda info 561 --diff` shows the original file change and a link to [PR 561](https://github.com/google-deepmind/formal-conjectures/pull/561). The label authors also saw the PR description and discussion. The distributed metadata links to the upstream discussion, which may change over time. To read the current discussion, open the PR link or run

```bash
gh pr view 561 --repo google-deepmind/formal-conjectures --json body,comments,reviews
```

To inspect the source references and copyright headers for either version, use the commit and path in `labels/pr/561/item.json`. After the first checkout or review with the default cache, you can inspect the sources offline.

```bash
git -C ~/.cache/corrigenda/repo show 79f765b54634ee966218bf5bdd4b5d789e3eb722:FormalConjectures/Wikipedia/UnionClosed.lean
```

The scripts in `archive/` document how the dataset was built. They assume the original workspace layout under `CORRIGENDA_ARCHIVE_ROOT`, including a `refuto-fc/` working directory with an upstream clone in `repo/`. Selection used separate research notes in `refuto-research/`. The labelling script used the full PR discussion and a pinned agent installation. The public CLI reads the frozen records directly and requires none of these inputs.

## Detection Rule Summary

A formalization-auditing tool detects a scored (`denominator == "in"`) item when at least one of its kernel-checked certificates relies on the error described in `labels/out/<number>.json` and the same argument does not settle the fixed (`after`) version:

1. **Machine screen at `after`**: Replaying a certificate's proof term against the rebuilt goal in an `--at after` workspace automatically rules out any certificate that still typechecks after the fix.
2. **Comparison with the label**: Certificates rejected at `after` (or whose target declaration was renamed/removed) are checked against `what_is_wrong` in the blind label. When a fix negates the old claim, refuting the old statement counts; when the same mathematical construction still refutes or proves the fixed statement (an incomplete upstream fix), or exposes an unrelated bug on another declaration, it is reported separately and not counted as a detection.

## Citation

If you find this work useful, please cite us as:

```bibtex
@misc{he2026refutotestingformalizedmathematics,
      title={Refuto: Testing Formalized Mathematics by Interpretation},
      author={Yifeng He and Xiaoyun Gong and Yinzhe Zhao and Jicheng Wang and Wenbo Chen and Hao Chen},
      year={2026},
      eprint={2612.29792},
      archivePrefix={arXiv},
      primaryClass={cs.PL},
      url={https://arxiv.org/abs/2612.29792},
}
```

## License and Attribution

Corrigenda's software, original annotations and documentation are covered by [Apache-2.0](LICENSE).

The [Formal Conjectures licensing statement](https://github.com/google-deepmind/formal-conjectures/blob/bb87df1a4a333c53c2bca4ea3dd638a713bb3329/README.md#licensing) distinguishes software (Apache-2.0) from other material ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)). Third-party sources can carry different terms, including [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) for Wikipedia, MathOverflow and OEIS material. These terms follow upstream content in the diffs, quoted statements and release bundle. See [NOTICE](NOTICE) for credits and instructions for finding the original sources.
