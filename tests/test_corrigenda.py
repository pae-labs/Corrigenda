"""Unit and CLI tests for the Corrigenda benchmark package."""
from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from corrigenda.cli import app
from corrigenda.models import FROZEN_SELECTION_SHA256, CheckoutReceipt, VerifyReport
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
