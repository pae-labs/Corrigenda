"""Defects4J-style workspace checkout, Mathlib cache sharing, and Lean builds."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from .models import (
    CheckoutReceipt,
    ItemRecord,
    SandboxMode,
    SelectionManifest,
    ToolchainTarget,
    VersionSide,
)
from .store import find_selected_item, lean_module_name, load_selection, sha256_file

RELEASE_REPO: str = "pae-labs/Corrigenda"
RELEASE_TAG: str = "v1.0.0"
BUNDLE_FILENAME: str = "formal-conjectures-2026-12-03.bundle"
EXPECTED_BUNDLE_SHA256: str = "9cbbd477965fc5d03cd9746a8be2e41ae61edf7af7fe87f9c035113eaa3589cd"
UPSTREAM_GIT_URL: str = "https://github.com/google-deepmind/formal-conjectures.git"


def default_cache_dir() -> Path:
    """Return the user's Corrigenda cache directory."""
    override = os.environ.get("CORRIGENDA_CACHE_DIR")
    if override:
        return Path(override).expanduser().resolve()
    return (Path.home() / ".cache" / "corrigenda").resolve()


def resolve_elan_home() -> Path:
    """Locate ELAN_HOME (from environment or ~/.elan)."""
    env_home = os.environ.get("ELAN_HOME")
    if env_home:
        return Path(env_home).expanduser().resolve()
    return (Path.home() / ".elan").resolve()


def env_with_elan() -> dict[str, str]:
    """Return an environment dictionary ensuring ELAN_HOME/bin is on PATH."""
    env = dict(os.environ)
    elan_bin = resolve_elan_home() / "bin"
    if elan_bin.is_dir():
        current_path = env.get("PATH", "")
        parts = current_path.split(os.pathsep) if current_path else []
        if str(elan_bin) not in parts:
            env["PATH"] = os.pathsep.join([str(elan_bin), *parts])
    return env


def require_command(name: str, env: dict[str, str] | None = None) -> str:
    """Resolve an executable on PATH or raise a clear actionable error."""
    search_path = (env or os.environ).get("PATH")
    found = shutil.which(name, path=search_path)
    if found is None:
        raise RuntimeError(
            f"Required executable {name!r} was not found on PATH. "
            "Install Lean's toolchain manager elan (https://lean-lang.org/install/) first."
        )
    return found


def _commit_exists(repo_dir: Path, commit: str) -> bool:
    result = subprocess.run(
        ["git", "-C", str(repo_dir), "cat-file", "-e", f"{commit}^{{commit}}"],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode == 0


def _download_release_bundle(dest_bundle: Path) -> bool:
    """Attempt to download the 16 MB upstream git bundle via `gh` or HTTPS."""
    dest_bundle.parent.mkdir(parents=True, exist_ok=True)
    gh_bin = shutil.which("gh")
    if gh_bin is not None:
        proc = subprocess.run(
            [
                gh_bin,
                "release",
                "download",
                RELEASE_TAG,
                "-R",
                RELEASE_REPO,
                "-p",
                BUNDLE_FILENAME,
                "-D",
                str(dest_bundle.parent),
                "--clobber",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and dest_bundle.is_file():
            if sha256_file(dest_bundle) == EXPECTED_BUNDLE_SHA256:
                return True
            dest_bundle.unlink(missing_ok=True)

    url = (
        f"https://github.com/{RELEASE_REPO}/releases/download/"
        f"{RELEASE_TAG}/{BUNDLE_FILENAME}"
    )
    tmp_dest = dest_bundle.with_suffix(".bundle.part")
    try:
        with urllib.request.urlopen(url, timeout=60) as resp, tmp_dest.open("wb") as out:
            shutil.copyfileobj(resp, out)
        if sha256_file(tmp_dest) != EXPECTED_BUNDLE_SHA256:
            tmp_dest.unlink(missing_ok=True)
            return False
        tmp_dest.replace(dest_bundle)
        return True
    except (urllib.error.URLError, TimeoutError, OSError):
        tmp_dest.unlink(missing_ok=True)
        return False


def ensure_upstream_repo(
    cache_dir: Path,
    required_commit: str | None = None,
    upstream_repo: Path | None = None,
    bundle: Path | None = None,
) -> Path:
    """Return a local git repository containing all Corrigenda commits."""
    env_repo = os.environ.get("CORRIGENDA_UPSTREAM_REPO")
    explicit_repo = upstream_repo or (Path(env_repo) if env_repo else None)
    if explicit_repo is not None:
        resolved = explicit_repo.expanduser().resolve()
        if not resolved.is_dir():
            raise FileNotFoundError(f"Upstream git repository not found: {resolved}")
        if required_commit is not None and not _commit_exists(resolved, required_commit):
            raise RuntimeError(f"Commit {required_commit} not found in {resolved}")
        return resolved

    repo_dir = cache_dir / "repo"
    if repo_dir.is_dir() and (
        required_commit is None or _commit_exists(repo_dir, required_commit)
    ):
        return repo_dir

    env_bundle = os.environ.get("CORRIGENDA_BUNDLE")
    bundle_path = (
        bundle.expanduser().resolve()
        if bundle is not None
        else Path(env_bundle).expanduser().resolve()
        if env_bundle
        else cache_dir / BUNDLE_FILENAME
    )

    if repo_dir.exists():
        shutil.rmtree(repo_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)

    if not bundle_path.is_file() and bundle is None and not env_bundle:
        _download_release_bundle(bundle_path)

    if bundle_path.is_file():
        subprocess.run(
            ["git", "clone", "--bare", str(bundle_path), str(repo_dir)],
            check=True,
        )
    else:
        subprocess.run(
            ["git", "clone", "--bare", UPSTREAM_GIT_URL, str(repo_dir)],
            check=True,
        )

    if required_commit is not None and not _commit_exists(repo_dir, required_commit):
        raise RuntimeError(
            f"Commit {required_commit} is missing from upstream repository {repo_dir}."
        )
    return repo_dir


def export_git_tree(repo_dir: Path, commit: str, dest_dir: Path) -> None:
    """Materialize a clean snapshot of `commit` into `dest_dir` without `.git` history."""
    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)

    archive_proc = subprocess.Popen(
        ["git", "-C", str(repo_dir), "archive", commit],
        stdout=subprocess.PIPE,
    )
    assert archive_proc.stdout is not None
    tar_proc = subprocess.Popen(
        ["tar", "-x", "-C", str(dest_dir)],
        stdin=archive_proc.stdout,
    )
    archive_proc.stdout.close()
    tar_rc = tar_proc.wait()
    git_rc = archive_proc.wait()
    if git_rc != 0 or tar_rc != 0:
        raise RuntimeError(
            f"Failed to export commit {commit} from {repo_dir} (git={git_rc}, tar={tar_rc})"
        )


def ensure_toolchain_installed(toolchain: str) -> None:
    """Ensure `leanprover/lean4:<toolchain>` is installed in ELAN_HOME before offline builds."""
    env = env_with_elan()
    elan_bin = require_command("elan", env)
    full_tc = toolchain if "/" in toolchain else f"leanprover/lean4:{toolchain}"
    tc_dir_name = full_tc.replace("/", "--").replace(":", "---")
    toolchains_root = resolve_elan_home() / "toolchains"
    if (toolchains_root / tc_dir_name).is_dir():
        return
    subprocess.run([elan_bin, "toolchain", "install", full_tc], env=env, check=True)


def _seed_commit_for_toolchain(selection: SelectionManifest, toolchain: str) -> str:
    for group in ("main", "early", "pilot"):
        records: list[ItemRecord] = getattr(selection, group)
        for record in records:
            if record.toolchain == toolchain:
                return record.before
    raise ValueError(f"No item in selection.json uses toolchain {toolchain!r}")


def ensure_toolchain_base(
    selection: SelectionManifest,
    repo_dir: Path,
    cache_dir: Path,
    toolchain: str,
    base_dir: Path | None = None,
) -> Path:
    """Prepare or reuse a shared `.lake` Mathlib dependency tree for `toolchain`."""
    env_base = os.environ.get("CORRIGENDA_BASE_DIR")
    root = (
        base_dir.expanduser().resolve()
        if base_dir is not None
        else Path(env_base).expanduser().resolve()
        if env_base
        else cache_dir / "base"
    )
    tc_base = root / toolchain
    ready_marker = root / f"{toolchain}.ready"
    if ready_marker.is_file() and (tc_base / ".lake").is_dir():
        return tc_base
    if (tc_base / ".lake" / "build").is_dir() and (tc_base / "lake-manifest.json").is_file():
        return tc_base

    ensure_toolchain_installed(toolchain)
    seed_commit = _seed_commit_for_toolchain(selection, toolchain)
    root.mkdir(parents=True, exist_ok=True)
    export_git_tree(repo_dir, seed_commit, tc_base)

    env = env_with_elan()
    lake_bin = require_command("lake", env)
    mathlib_cache = cache_dir / "mathlib-cache"
    mathlib_cache.mkdir(parents=True, exist_ok=True)
    env["MATHLIB_CACHE_DIR"] = str(mathlib_cache)

    subprocess.run([lake_bin, "exe", "cache", "get"], cwd=tc_base, env=env, check=True)
    ready_marker.touch()
    return tc_base


def copy_lake_tree(src_lake: Path, workdir: Path) -> None:
    """Copy `.lake` preserving timestamps and using CoW reflinks where supported."""
    dst_lake = workdir / ".lake"
    if dst_lake.exists():
        shutil.rmtree(dst_lake)

    if sys.platform == "darwin":
        clone = subprocess.run(
            ["cp", "-cRp", str(src_lake), str(dst_lake)],
            capture_output=True,
            check=False,
        )
        if clone.returncode == 0:
            return
        subprocess.run(["cp", "-Rp", str(src_lake), str(dst_lake)], check=True)
        return

    subprocess.run(
        ["cp", "-a", "--reflink=auto", str(src_lake), str(dst_lake)],
        check=True,
    )


def _bwrap_usable() -> bool:
    if sys.platform != "linux" or shutil.which("bwrap") is None:
        return False
    probe = subprocess.run(
        ["bwrap", "--ro-bind", "/", "/", "--unshare-net", "true"],
        capture_output=True,
        check=False,
    )
    return probe.returncode == 0


def _run_lake_build(
    workdir: Path,
    module: str,
    sandbox: SandboxMode,
    cache_dir: Path,
) -> str:
    """Compile `+<module>` in `workdir`, returning the sandbox mode used."""
    use_bwrap = False
    if sandbox == "bwrap":
        if not _bwrap_usable():
            raise RuntimeError(
                "Requested --sandbox bwrap, but bubblewrap with --unshare-net is unavailable."
            )
        use_bwrap = True
    elif sandbox == "auto":
        use_bwrap = _bwrap_usable()

    if use_bwrap:
        elan_home = resolve_elan_home()
        if not elan_home.is_dir():
            raise FileNotFoundError(f"ELAN_HOME directory does not exist: {elan_home}")
        cmd = [
            "bwrap",
            "--ro-bind",
            "/",
            "/",
            "--tmpfs",
            "/home",
            "--tmpfs",
            "/root",
            "--tmpfs",
            "/tmp",
            "--dev",
            "/dev",
            "--proc",
            "/proc",
            "--dir",
            "/home/w",
            "--dir",
            "/home/b",
            "--dir",
            "/home/elan",
            "--ro-bind",
            str(elan_home),
            "/home/elan",
            "--bind",
            str(workdir),
            "/home/w",
            "--unshare-net",
            "--unshare-pid",
            "--new-session",
            "--die-with-parent",
            "--clearenv",
            "--setenv",
            "HOME",
            "/home/b",
            "--setenv",
            "ELAN_HOME",
            "/home/elan",
            "--setenv",
            "PATH",
            "/home/elan/bin:/usr/bin:/bin",
            "--setenv",
            "LANG",
            "C.UTF-8",
            "--chdir",
            "/home/w",
            "lake",
            "build",
            f"+{module}",
        ]
        subprocess.run(cmd, check=True)
        return "bwrap"

    env = env_with_elan()
    lake_bin = require_command("lake", env)
    env["MATHLIB_CACHE_DIR"] = str(cache_dir / "mathlib-cache")
    subprocess.run([lake_bin, "build", f"+{module}"], cwd=workdir, env=env, check=True)
    return "none"


def warmup_caches(
    data_dir: Path,
    target: ToolchainTarget = "heldout",
    cache_dir: Path | None = None,
    base_dir: Path | None = None,
    upstream_repo: Path | None = None,
    bundle: Path | None = None,
) -> list[str]:
    """Fetch the upstream git bundle/repo and prepare shared Mathlib bases."""
    resolved_cache = (cache_dir or default_cache_dir()).expanduser().resolve()
    selection = load_selection(data_dir)
    repo_dir = ensure_upstream_repo(
        resolved_cache,
        required_commit=selection.main[0].before,
        upstream_repo=upstream_repo,
        bundle=bundle,
    )
    if target == "heldout":
        toolchains = ["v4.17.0", "v4.22.0", "v4.33.1"]
    elif target == "all":
        toolchains = ["v4.17.0", "v4.22.0", "v4.27.0", "v4.33.1"]
    else:
        toolchains = [target]

    for tc in toolchains:
        ensure_toolchain_base(
            selection=selection,
            repo_dir=repo_dir,
            cache_dir=resolved_cache,
            toolchain=tc,
            base_dir=base_dir,
        )
    return toolchains


def checkout_item(
    data_dir: Path,
    number: int,
    workdir: Path,
    at: VersionSide = "before",
    build: bool = True,
    sandbox: SandboxMode = "auto",
    cache_dir: Path | None = None,
    base_dir: Path | None = None,
    upstream_repo: Path | None = None,
    bundle: Path | None = None,
) -> CheckoutReceipt:
    """Export item `number` at `before` or `after` into `workdir` and optionally build it."""
    selection = load_selection(data_dir)
    split, record = find_selected_item(selection, number)
    if record.file is None:
        raise ValueError(f"Item {number} has no Lean file.")
    commit = record.before if at == "before" else record.after
    module = lean_module_name(record.file)
    resolved_workdir = workdir.expanduser().resolve()
    resolved_cache = (cache_dir or default_cache_dir()).expanduser().resolve()

    repo_dir = ensure_upstream_repo(
        resolved_cache,
        required_commit=commit,
        upstream_repo=upstream_repo,
        bundle=bundle,
    )
    export_git_tree(repo_dir, commit, resolved_workdir)

    sandbox_used = "none"
    build_seconds: float | None = None
    if build:
        started = time.monotonic()
        ensure_toolchain_installed(record.toolchain)
        tc_base = ensure_toolchain_base(
            selection=selection,
            repo_dir=repo_dir,
            cache_dir=resolved_cache,
            toolchain=record.toolchain,
            base_dir=base_dir,
        )
        copy_lake_tree(tc_base / ".lake", resolved_workdir)
        base_manifest = (tc_base / "lake-manifest.json").read_bytes()
        item_manifest = (resolved_workdir / "lake-manifest.json").read_bytes()
        if base_manifest != item_manifest:
            env = env_with_elan()
            lake_bin = require_command("lake", env)
            mathlib_cache = resolved_cache / "mathlib-cache"
            mathlib_cache.mkdir(parents=True, exist_ok=True)
            env["MATHLIB_CACHE_DIR"] = str(mathlib_cache)
            subprocess.run(
                [lake_bin, "exe", "cache", "get"],
                cwd=resolved_workdir,
                env=env,
                check=True,
            )
        sandbox_used = _run_lake_build(
            workdir=resolved_workdir,
            module=module,
            sandbox=sandbox,
            cache_dir=resolved_cache,
        )
        build_seconds = round(time.monotonic() - started, 2)

    receipt = CheckoutReceipt(
        number=record.number,
        split=split,
        at=at,
        commit=commit,
        toolchain=record.toolchain,
        file=record.file,
        module=module,
        workdir=str(resolved_workdir),
        built=build,
        sandbox_used=sandbox_used,
        build_seconds=build_seconds,
    )
    (resolved_workdir / ".corrigenda.json").write_text(
        receipt.model_dump_json(indent=2) + "\n"
    )
    return receipt
