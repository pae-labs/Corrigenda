"""Unit and CLI tests for the Corrigenda benchmark package."""
from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from corrigenda.cli import app
from corrigenda.mechanical import parse_lean_declarations, review_item_sources
from corrigenda.models import (
    FROZEN_SELECTION_SHA256,
    CheckoutReceipt,
    ItemLabel,
    ItemMechanicalReview,
    MechanicalBatchSummary,
    PullRequestMetadata,
    VerifyReport,
)
from corrigenda.store import lean_module_name, resolve_data_dir, verify_dataset

RUNNER: CliRunner = CliRunner()
PACKAGE_ROOT: Path = Path(__file__).resolve().parents[1]


def test_no_regex_imports_in_package_or_tests() -> None:
    """Project code and tests do not import `re`."""
    checked = 0
    for directory in (PACKAGE_ROOT / "src", PACKAGE_ROOT / "tests"):
        for py_file in directory.rglob("*.py"):
            tree = ast.parse(py_file.read_text(), str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    assert all(alias.name != "re" for alias in node.names), str(py_file)
                elif isinstance(node, ast.ImportFrom):
                    assert node.module != "re", str(py_file)
            checked += 1
    assert checked >= 5


@pytest.mark.parametrize(
    ("lean_path", "expected"),
    [
        (
            "FormalConjectures/Wikipedia/UnionClosed.lean",
            "FormalConjectures.Wikipedia.UnionClosed",
        ),
        (
            "FormalConjectures/ErdosProblems/561.lean",
            "FormalConjectures.ErdosProblems.«561»",
        ),
        (
            "FormalConjectures/Arxiv/0911.2077/Conjecture6_3.lean",
            "FormalConjectures.Arxiv.«0911.2077».Conjecture6_3",
        ),
        (
            "FormalConjectures/Util/Foo'.lean",
            "FormalConjectures.Util.Foo'",
        ),
    ],
)
def test_lean_module_name(lean_path: str, expected: str) -> None:
    assert lean_module_name(lean_path) == expected


def test_lean_module_name_rejects_non_lean_path() -> None:
    with pytest.raises(ValueError, match="Expected a .lean file path"):
        lean_module_name("FormalConjectures/README.md")


def test_verify_dataset_and_cli() -> None:
    report = verify_dataset(resolve_data_dir())
    assert report.selection_sha256 == FROZEN_SELECTION_SHA256
    assert report.selection_sha256_matches is True
    assert report.frame_count == 516
    assert report.heldout_count == 220
    assert report.pilot_count == 20
    assert report.labels_validated == 220
    assert report.pr_dirs_present == 220

    res = RUNNER.invoke(app, ["verify", "--json"])
    assert res.exit_code == 0, res.output
    parsed = VerifyReport.model_validate_json(res.stdout)
    assert parsed == report
    assert report.errors_by_group == {
        "main": {
            "false": 30,
            "mixed": 17,
            "too_strong": 18,
            "too_weak": 18,
            "trivial": 11,
            "unknown_status": 6,
            "wrong_definition": 12,
        },
        "early": {
            "false": 20,
            "mixed": 4,
            "too_weak": 1,
            "trivial": 6,
            "wrong_definition": 1,
        },
    }


def test_public_records_link_to_upstream_without_discussion() -> None:
    data_dir = resolve_data_dir()
    checksummed = {
        row.partition("  ")[2] for row in (data_dir / "SHA256SUMS").read_text().splitlines()
    }
    for path in (data_dir / "labels" / "pr").glob("*/pr.json"):
        raw = json.loads(path.read_text())
        assert set(raw) == {"number", "title", "url", "mergedAt", "files"}
        pr = PullRequestMetadata.model_validate(raw)
        assert pr.body is None and not pr.comments and not pr.reviews
        assert all(set(file) == {"path", "additions", "deletions"} for file in pr.files)
        assert pr.url == f"https://github.com/google-deepmind/formal-conjectures/pull/{path.parent.name}"
        assert f"labels/out/{pr.number}.json" in checksummed
        for name in ("item.json", "pr.json", "full.diff"):
            assert f"labels/pr/{pr.number}/{name}" in checksummed


def test_legacy_pr_discussion_remains_readable() -> None:
    path = resolve_data_dir() / "labels" / "pr" / "561" / "pr.json"
    record = json.loads(path.read_text())
    record.update(body="Description", comments=[{"body": "Question"}], reviews=[{"body": "Answer"}])
    pr = PullRequestMetadata.model_validate(record)
    assert pr.body == "Description"
    assert pr.comments == [{"body": "Question"}]
    assert pr.reviews == [{"body": "Answer"}]


def test_list_and_info_commands() -> None:
    res_all = RUNNER.invoke(app, ["list", "--denominator", "in", "--json"])
    assert res_all.exit_code == 0, res_all.output
    rows = json.loads(res_all.stdout)
    assert len(rows) == 144

    res_false_early = RUNNER.invoke(
        app, ["list", "--group", "early", "--denominator", "in", "--error", "false", "--json"]
    )
    assert res_false_early.exit_code == 0
    assert len(json.loads(res_false_early.stdout)) == 20

    res_pilot = RUNNER.invoke(app, ["list", "--group", "pilot"])
    assert res_pilot.exit_code == 0
    # Header + 20 pilot items
    assert len(res_pilot.stdout.strip().splitlines()) == 21

    info_res = RUNNER.invoke(app, ["info", "561", "--diff", "--json"])
    assert info_res.exit_code == 0
    detail = json.loads(info_res.stdout)
    assert detail["number"] == 561
    assert detail["module"] == "FormalConjectures.Wikipedia.UnionClosed"
    assert detail["label"]["denominator"] == "in"
    assert "[Nonempty n]" in detail["diff"]

    # Accompanying `no_error` declarations do not turn a single-category item into `mixed`.
    for pr_num, expected_cat in ((5837, "wrong_definition"), (5445, "trivial"), (5797, "too_weak"), (5813, "false")):
        adjudicated_res = RUNNER.invoke(app, ["info", str(pr_num), "--json"])
        assert adjudicated_res.exit_code == 0
        adjudicated_label = ItemLabel.model_validate(json.loads(adjudicated_res.stdout)["label"])
        assert adjudicated_label.error_category() == expected_cat

    missing_res = RUNNER.invoke(app, ["info", "999999"])
    assert missing_res.exit_code == 1


def test_checkout_no_build_from_git_bundle(tmp_path: Path) -> None:
    """Simulate checking out before and after commits from an offline git bundle."""
    origin_repo = tmp_path / "origin"
    origin_repo.mkdir()
    subprocess.run(["git", "-C", str(origin_repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(origin_repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(origin_repo), "config", "user.name", "Test"], check=True)

    target_rel = Path("FormalConjectures/Wikipedia/UnionClosed.lean")
    (origin_repo / target_rel.parent).mkdir(parents=True)
    (origin_repo / "lean-toolchain").write_text("leanprover/lean4:v4.17.0\n")
    (origin_repo / target_rel).write_text("theorem union_closed : False := sorry\n")
    subprocess.run(["git", "-C", str(origin_repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(origin_repo), "commit", "-q", "-m", "before"], check=True)
    before_sha = subprocess.run(
        ["git", "-C", str(origin_repo), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()

    (origin_repo / target_rel).write_text("theorem union_closed [Nonempty α] : True := trivial\n")
    subprocess.run(["git", "-C", str(origin_repo), "commit", "-qa", "-m", "after"], check=True)
    after_sha = subprocess.run(
        ["git", "-C", str(origin_repo), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()

    bundle_path = tmp_path / "upstream.bundle"
    subprocess.run(
        ["git", "-C", str(origin_repo), "bundle", "create", str(bundle_path), "--all"],
        capture_output=True,
        check=True,
    )

    fake_data = tmp_path / "data"
    fake_data.mkdir()
    selection_payload = {
        "main": [],
        "early": [
            {
                "number": 561,
                "merged": "2025-08-13",
                "group": "pre-2026",
                "before": before_sha,
                "after": after_sha,
                "file": str(target_rel),
                "lean_files": 1,
                "toolchain": "v4.17.0",
                "mentioned": False,
                "number_only": False,
                "rank": "04edd1",
            }
        ],
        "pilot": [],
        "exposed": [],
    }
    (fake_data / "selection.json").write_text(json.dumps(selection_payload))

    cache_dir = tmp_path / "cache"
    before_work = tmp_path / "w-before"
    after_work = tmp_path / "w-after"

    for side, work, expected_snippet in (
        ("before", before_work, "False"),
        ("after", after_work, "[Nonempty α]"),
    ):
        res = RUNNER.invoke(
            app,
            [
                "checkout",
                "561",
                "--at",
                side,
                "-w",
                str(work),
                "--no-build",
                "--bundle",
                str(bundle_path),
                "--cache-dir",
                str(cache_dir),
                "--data-dir",
                str(fake_data),
                "--json",
            ],
        )
        assert res.exit_code == 0, res.output
        receipt = CheckoutReceipt.model_validate_json(res.stdout)
        assert receipt.at == side
        assert receipt.built is False
        assert expected_snippet in (work / target_rel).read_text()
        assert not (work / ".git").exists()
        assert (work / ".corrigenda.json").is_file()


def test_mechanical_parser_and_mathlib_unfolding() -> None:
    """Verify regex-free Lean parsing, `answer(sorry)` rules, and Mathlib notes."""
    before_lean = """
    /- Nested /- comment with theorem fake : sorry := sorry -/ -/
    namespace Arxiv.«1308.0994»

    def helperPred (m : Fin k → ℕ) : Prop :=
      0 < atTop.liminf (fun n ↦ ∏' q : ZMod n, (m 0 : ℝ))

    @[category research open, AMS 11]
    theorem main_open (x : ℕ) :
        let ans := (answer(sorry) : Prop)
        ans ↔ helperPred (fun _ ↦ x) := by
      sorry

    @[category research solved]
    theorem pure_thm [Fintype α] (S : Set ℕ) :
        IsLeast S 0 ∧ (fun n : ℕ ↦ (n : ℝ)) =O[atTop] (fun n : ℕ ↦ (n : ℝ)) := by
      sorry

    proof_wanted wanted_claim (M : Type) : True

    end Arxiv.«1308.0994»
    """
    after_lean = """
    namespace Arxiv.«1308.0994»

    def helperPred (m : Fin k → ℕ) : Prop :=
      ∃ C > 0, C ≤ 1

    @[category research solved, AMS 11]
    theorem main_open (x : ℕ) :
        let ans := (answer(True) : Prop)
        ans ↔ helperPred (fun _ ↦ x) := by
      sorry

    @[category research solved]
    theorem pure_thm [Fintype α] [Nonempty α] (S : Set ℕ) :
        IsLeast S 0 ∧ (fun n : ℕ ↦ (n : ℝ)) =O[atTop] (fun n : ℕ ↦ (n : ℝ)) := by
      sorry

    proof_wanted wanted_claim (M : Type u) : True

    end Arxiv.«1308.0994»
    """
    decls = parse_lean_declarations(before_lean)
    assert "Arxiv.«1308.0994».helperPred" in decls
    assert "Arxiv.«1308.0994».main_open" in decls
    assert "Arxiv.«1308.0994».pure_thm" in decls
    assert "Arxiv.«1308.0994».wanted_claim" in decls

    open_decl = decls["Arxiv.«1308.0994».main_open"]
    assert open_decl.statement_has_sorry is True
    assert open_decl.category == "research open"
    assert len(open_decl.answer_slots) == 1
    assert open_decl.answer_slots[0].is_sorry is True
    assert open_decl.answer_slots[0].scoped_under_binders is True
    assert decls["Arxiv.«1308.0994».pure_thm"].statement_has_sorry is False

    label_out_sorry = ItemLabel.model_validate(
        {
            "number": 9001,
            "declarations": [
                {
                    "declaration": "Arxiv.«1308.0994».helperPred",
                    "kind": "definition",
                    "old_statement_has_sorry": None,
                    "meaning_changes": True,
                    "error": "wrong_definition",
                    "what_is_wrong": "Uses real liminf and unconditional tprod.",
                    "affected_theorems": ["Arxiv.«1308.0994».main_open"],
                },
                {
                    "declaration": "Arxiv.«1308.0994».main_open",
                    "kind": "theorem",
                    "old_statement_has_sorry": True,
                    "meaning_changes": True,
                    "error": "no_error",
                    "what_is_wrong": "Fills answer(True).",
                    "affected_theorems": ["Arxiv.«1308.0994».main_open"],
                },
            ],
            "denominator": "out_sorry",
            "confidence": "high",
            "notes": "",
        }
    )
    pkt = review_item_sources(
        number=9001,
        split="main",
        file_path="FormalConjectures/Test.lean",
        pr_title="test",
        pr_url="https://example.com/pr/9001",
        label=label_out_sorry,
        before_source=before_lean,
        after_source=after_lean,
    )
    assert pkt.mechanical_denominator == "out_sorry"
    assert pkt.denominator_matches_label is True
    assert pkt.all_sorry_flags_match is True
    assert pkt.all_declarations_found is True
    conventions = {n.convention for n in pkt.mathlib_notes}
    assert "real_liminf_limsup" in conventions
    assert "unconditional_tprod_tsum" in conventions
    assert "zmod_zero" in conventions

    label_in = ItemLabel.model_validate(
        {
            "number": 9002,
            "declarations": [
                {
                    "declaration": "Arxiv.«1308.0994».pure_thm",
                    "kind": "theorem",
                    "old_statement_has_sorry": False,
                    "meaning_changes": True,
                    "error": "false",
                    "what_is_wrong": "Empty carrier.",
                    "affected_theorems": ["Arxiv.«1308.0994».pure_thm"],
                },
                {
                    "declaration": "Arxiv.«1308.0994».wanted_claim",
                    "kind": "theorem",
                    "old_statement_has_sorry": False,
                    "meaning_changes": False,
                    "error": "no_error",
                    "what_is_wrong": "Universe generalization.",
                    "affected_theorems": [],
                },
            ],
            "denominator": "in",
            "confidence": "high",
            "notes": "",
        }
    )
    pkt_in = review_item_sources(
        number=9002,
        split="main",
        file_path="FormalConjectures/Test.lean",
        pr_title="test",
        pr_url="https://example.com/pr/9002",
        label=label_in,
        before_source=before_lean,
        after_source=after_lean,
    )
    assert pkt_in.mechanical_denominator == "in"
    assert pkt_in.denominator_matches_label is True
    in_convs = {n.convention for n in pkt_in.mathlib_notes}
    assert "empty_fin_or_carrier" in in_convs
    assert "extremum_and_diam_defaults" in in_convs
    assert "asymptotic_filter_bounds" in in_convs
    assert "fixed_universe_zero" in in_convs


def test_review_cli_on_offline_bundle(tmp_path: Path) -> None:
    """Exercise `corrigenda review` single-item and batch JSON modes against a local bundle."""
    origin_repo = tmp_path / "origin"
    origin_repo.mkdir()
    subprocess.run(["git", "-C", str(origin_repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(origin_repo), "config", "user.email", "t@example.com"], check=True)
    subprocess.run(["git", "-C", str(origin_repo), "config", "user.name", "Test"], check=True)

    target_rel = Path("FormalConjectures/Wikipedia/UnionClosed.lean")
    (origin_repo / target_rel.parent).mkdir(parents=True)
    (origin_repo / "lean-toolchain").write_text("leanprover/lean4:v4.17.0\n")
    (origin_repo / target_rel).write_text(
        "theorem union_closed [Fintype n] : ∃ i : n, True := by sorry\n"
    )
    subprocess.run(["git", "-C", str(origin_repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(origin_repo), "commit", "-q", "-m", "before"], check=True)
    before_sha = subprocess.run(
        ["git", "-C", str(origin_repo), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()

    (origin_repo / target_rel).write_text(
        "theorem union_closed [Fintype n] [Nonempty n] : ∃ i : n, True := by sorry\n"
    )
    subprocess.run(["git", "-C", str(origin_repo), "commit", "-qa", "-m", "after"], check=True)
    after_sha = subprocess.run(
        ["git", "-C", str(origin_repo), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()

    bundle_path = tmp_path / "upstream.bundle"
    subprocess.run(
        ["git", "-C", str(origin_repo), "bundle", "create", str(bundle_path), "--all"],
        capture_output=True,
        check=True,
    )

    fake_data = tmp_path / "data"
    (fake_data / "labels" / "out").mkdir(parents=True)
    (fake_data / "labels" / "pr" / "561").mkdir(parents=True)
    (fake_data / "selection.json").write_text(
        json.dumps(
            {
                "main": [],
                "early": [
                    {
                        "number": 561,
                        "merged": "2025-08-13",
                        "group": "pre-2026",
                        "before": before_sha,
                        "after": after_sha,
                        "file": str(target_rel),
                        "lean_files": 1,
                        "toolchain": "v4.17.0",
                        "mentioned": False,
                        "number_only": False,
                        "rank": "04edd1",
                    }
                ],
                "pilot": [],
                "exposed": [],
            }
        )
    )
    item_label = {
        "number": 561,
        "declarations": [
            {
                "declaration": "union_closed",
                "kind": "theorem",
                "old_statement_has_sorry": False,
                "meaning_changes": True,
                "error": "false",
                "what_is_wrong": "Empty carrier n = Fin 0.",
                "affected_theorems": ["union_closed"],
            }
        ],
        "denominator": "in",
        "confidence": "high",
        "notes": "",
    }
    (fake_data / "labels" / "out" / "561.json").write_text(json.dumps(item_label))
    (fake_data / "labels" / "review-relabel.json").write_text(
        json.dumps(
            {
                "labeller": "test",
                "date": "2026-12-07",
                "instructions": "test",
                "labels": [item_label],
            }
        )
    )

    cache_dir = tmp_path / "cache"
    single = RUNNER.invoke(
        app,
        [
            "review",
            "561",
            "--bundle",
            str(bundle_path),
            "--cache-dir",
            str(cache_dir),
            "--data-dir",
            str(fake_data),
            "--json",
        ],
    )
    assert single.exit_code == 0, single.output
    parsed_single = ItemMechanicalReview.model_validate_json(single.stdout)
    assert parsed_single.denominator_matches_label is True
    assert any(n.convention == "empty_fin_or_carrier" for n in parsed_single.mathlib_notes)

    batch = RUNNER.invoke(
        app,
        [
            "review",
            "--scope",
            "sample",
            "--bundle",
            str(bundle_path),
            "--cache-dir",
            str(cache_dir),
            "--data-dir",
            str(fake_data),
            "--json",
        ],
    )
    assert batch.exit_code == 0, batch.output
    parsed_batch = MechanicalBatchSummary.model_validate_json(batch.stdout)
    assert parsed_batch.items_checked == 1
    assert parsed_batch.denominator_mismatches == []

    html_out = tmp_path / "audit.html"
    html_res = RUNNER.invoke(
        app,
        [
            "review",
            "--scope",
            "sample",
            "--bundle",
            str(bundle_path),
            "--cache-dir",
            str(cache_dir),
            "--data-dir",
            str(fake_data),
            "--format",
            "html",
            "--out",
            str(html_out),
        ],
    )
    assert html_res.exit_code == 0, html_res.output
    html_text = html_out.read_text(encoding="utf-8")
    assert "Corrigenda Human Mathematical Audit" in html_text
    assert 'id="corrigenda-packet-data"' in html_text
    assert "empty_fin_or_carrier" in html_text
    assert "Export Audit JSON" in html_text
    assert "Empty carrier n = Fin 0." in html_text
    assert "https://github.com/pae-labs/Corrigenda/blob/main/NOTICE" in html_text
