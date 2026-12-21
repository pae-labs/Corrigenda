"""Interactive paper-theme HTML spot-check audit generator for Corrigenda."""
from __future__ import annotations

import html
from pathlib import Path
from typing import Any

from .mechanical import (
    _read_git_blob,
    load_spot_check_numbers,
    review_item_sources,
)
from .models import (
    HumanAuditCard,
    HumanAuditDeclaration,
    HumanAuditPacket,
    ItemRecord,
    PullRequestMetadata,
    ReviewScope,
    SplitGroup,
)
from .store import (
    find_selected_item,
    iter_selected_items,
    load_label,
    load_pr_diff,
    load_pr_metadata,
    load_selection,
)
from .workspace import default_cache_dir, ensure_upstream_repo


def _extract_pr_comments(pr: PullRequestMetadata | None) -> list[str]:
    """Extract compact `author: body` lines from archived PR comments and reviews."""
    if pr is None:
        return []
    out: list[str] = []
    for entry in [*pr.comments, *pr.reviews]:
        body_raw: Any = entry.get("body")
        if not isinstance(body_raw, str):
            continue
        body = body_raw.strip()
        if not body:
            continue
        author_obj: Any = entry.get("author")
        author = "reviewer"
        if isinstance(author_obj, dict):
            login: Any = author_obj.get("login")
            if isinstance(login, str) and login.strip():
                author = login.strip()
        out.append(f"@{author}: {body}")
    return out


def _build_card_from_sources(
    *,
    data_dir: Path,
    split: SplitGroup,
    record: ItemRecord,
    before_source: str,
    after_source: str | None,
) -> HumanAuditCard:
    """Assemble one HumanAuditCard from archived metadata and Lean sources."""
    number = record.number
    if record.file is None:
        raise ValueError(f"Item {number} has no Lean file path.")
    label = load_label(data_dir, number)
    if label is None:
        raise FileNotFoundError(f"Missing label file labels/out/{number}.json")

    pr = load_pr_metadata(data_dir, number)
    pr_title = pr.title if pr is not None else f"PR #{number}"
    pr_url = (
        pr.url
        if pr is not None
        else f"https://github.com/google-deepmind/formal-conjectures/pull/{number}"
    )
    pr_body = (pr.body or "").strip() if pr is not None else ""
    pr_comments = _extract_pr_comments(pr)
    diff_text = load_pr_diff(data_dir, number) or "(diff not archived)\n"

    mech = review_item_sources(
        number=number,
        split=split,
        file_path=record.file,
        pr_title=pr_title,
        pr_url=pr_url,
        label=label,
        before_source=before_source,
        after_source=after_source,
    )
    chk_by_name = {c.declaration: c for c in mech.declarations}

    audit_decls: list[HumanAuditDeclaration] = []
    for dlabel in label.declarations:
        chk = chk_by_name[dlabel.declaration]
        extra_deps = [
            t
            for t in chk.syntactic_dependent_theorems
            if t not in chk.labelled_affected_theorems
        ]
        audit_decls.append(
            HumanAuditDeclaration(
                declaration=dlabel.declaration,
                kind=dlabel.kind,
                meaning_changes=dlabel.meaning_changes,
                error=dlabel.error,
                what_is_wrong=dlabel.what_is_wrong,
                old_statement_has_sorry=dlabel.old_statement_has_sorry,
                before_signature=chk.before_signature,
                after_signature=chk.after_signature,
                labelled_affected_theorems=list(dlabel.affected_theorems),
                syntactic_dependent_theorems=list(chk.syntactic_dependent_theorems),
                extra_syntactic_dependents=extra_deps,
            )
        )

    return HumanAuditCard(
        card_id=f"PR-{number}",
        number=number,
        split=split,
        toolchain=record.toolchain,
        file=record.file,
        pr_title=pr_title,
        pr_url=pr_url,
        pr_body=pr_body,
        pr_comments=pr_comments,
        labelled_denominator=mech.labelled_denominator,
        mechanical_denominator=mech.mechanical_denominator,
        denominator_matches_label=mech.denominator_matches_label,
        error_category=label.error_category(),
        label_confidence=label.confidence,
        label_notes=label.notes,
        all_declarations_found=mech.all_declarations_found,
        all_sorry_flags_match=mech.all_sorry_flags_match,
        all_affected_theorems_found=mech.all_affected_theorems_found,
        answer_convention_notes=list(mech.answer_convention_notes),
        mathlib_notes=list(mech.mathlib_notes),
        declarations=audit_decls,
        unified_diff=diff_text,
        before_source=before_source,
        after_source=after_source if after_source is not None else "(file deleted or moved in after commit)\n",
    )


def build_human_audit_packet(
    data_dir: Path,
    *,
    number: int | None = None,
    scope: ReviewScope = "sample",
    cache_dir: Path | None = None,
    upstream_repo: Path | None = None,
    bundle: Path | None = None,
) -> HumanAuditPacket:
    """Build a HumanAuditPacket for one item, the 42-item sample, or all 220 items."""
    selection = load_selection(data_dir)
    by_number: dict[int, tuple[SplitGroup, ItemRecord]] = {
        rec.number: (grp, rec)
        for grp, rec in iter_selected_items(selection, ("main", "early"))
    }

    target_numbers: list[int]
    packet_id: str
    packet_scope: str
    if number is not None:
        split, rec = find_selected_item(selection, number)
        if split == "pilot":
            raise ValueError(f"Item {number} is in the pilot split and has no held-out label.")
        target_numbers = [number]
        packet_id = f"corrigenda-pr-{number}"
        packet_scope = f"single:{number}"
    elif scope == "sample":
        target_numbers = load_spot_check_numbers(data_dir)
        packet_id = "corrigenda-spot-check-42"
        packet_scope = "sample"
    else:
        target_numbers = list(by_number.keys())
        packet_id = "corrigenda-all-220"
        packet_scope = "all"

    first_record = by_number[target_numbers[0]][1]
    resolved_cache = (cache_dir or default_cache_dir()).expanduser().resolve()
    repo_dir = ensure_upstream_repo(
        resolved_cache,
        required_commit=first_record.before,
        upstream_repo=upstream_repo,
        bundle=bundle,
    )

    cards: list[HumanAuditCard] = []
    for num in target_numbers:
        split, rec = by_number[num]
        if rec.file is None:
            raise ValueError(f"Item {num} has no Lean file.")
        before_src = _read_git_blob(repo_dir, rec.before, rec.file)
        if before_src is None:
            raise FileNotFoundError(f"Could not read {rec.file} at before commit {rec.before}")
        after_src = _read_git_blob(repo_dir, rec.after, rec.file)
        cards.append(
            _build_card_from_sources(
                data_dir=data_dir,
                split=split,
                record=rec,
                before_source=before_src,
                after_source=after_src,
            )
        )

    return HumanAuditPacket(
        packet_id=packet_id,
        benchmark="Corrigenda",
        scope=packet_scope,
        card_count=len(cards),
        cards=cards,
    )


def render_interactive_html(packet: HumanAuditPacket) -> str:
    """Render a self-contained interactive HTML spot-check audit page (paper theme, light mode)."""
    payload_json = packet.model_dump_json().replace("</", "<\\/")
    title_text = html.escape(f"Corrigenda Human Mathematical Audit — {packet.packet_id}")
    subtitle_text = html.escape(
        f"Scope: {packet.scope} · {packet.card_count} PR Cards · "
        "Pure-Math Spot-Check"
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{title_text}</title>
<style>
  :root {{
    --paper-bg: #fdfcf9;
    --paper-surface: #f7f4ee;
    --paper-card: #ffffff;
    --ink: #1c1917;
    --ink-muted: #57534e;
    --rule: #e4ded4;
    --accent: #1d4ed8;
    --accent-soft: #eff6ff;
    --ok: #15803d;
    --ok-soft: #f0fdf4;
    --warn: #b45309;
    --warn-soft: #fffbeb;
    --err: #b91c1c;
    --err-soft: #fef2f2;
    --del-bg: #fef2f2;
    --del-ink: #991b1b;
    --add-bg: #f0fdf4;
    --add-ink: #166534;
    --hunk-bg: #f1f5f9;
    --hunk-ink: #334155;
    --serif: Georgia, "Iowan Old Style", "Palatino Linotype", "Times New Roman", serif;
    --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
    --mono: ui-monospace, "SFMono-Regular", Menlo, Monaco, Consolas, monospace;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    background: var(--paper-bg);
    color: var(--ink);
    font-family: var(--sans);
    line-height: 1.55;
  }}
  header {{
    background: var(--paper-card);
    border-bottom: 1px solid var(--rule);
    padding: 1.15rem 2rem;
    position: sticky;
    top: 0;
    z-index: 20;
  }}
  .header-inner {{
    max-width: 1180px;
    margin: 0 auto;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 1rem;
  }}
  h1 {{
    margin: 0;
    font-family: var(--serif);
    font-size: 1.4rem;
    font-weight: 700;
    letter-spacing: -0.01em;
  }}
  .subtitle {{
    color: var(--ink-muted);
    font-size: 0.86rem;
    margin-top: 0.18rem;
  }}
  .toolbar {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.55rem;
  }}
  input[type="text"], select, textarea {{
    font-family: var(--sans);
    font-size: 0.88rem;
    color: var(--ink);
    background: var(--paper-card);
    border: 1px solid var(--rule);
    border-radius: 6px;
    padding: 0.42rem 0.65rem;
  }}
  button {{
    font-family: var(--sans);
    font-size: 0.86rem;
    font-weight: 500;
    padding: 0.45rem 0.85rem;
    border-radius: 6px;
    border: 1px solid var(--rule);
    background: var(--paper-card);
    color: var(--ink);
    cursor: pointer;
  }}
  button:hover {{ background: var(--paper-surface); }}
  button.primary {{
    background: var(--accent);
    border-color: var(--accent);
    color: #ffffff;
  }}
  button.primary:hover {{ background: #1e40af; }}
  main {{
    max-width: 1180px;
    margin: 1.4rem auto 4rem;
    padding: 0 2rem;
  }}
  .panel {{
    background: var(--paper-card);
    border: 1px solid var(--rule);
    border-radius: 8px;
    padding: 1.15rem 1.35rem;
    margin-bottom: 1.1rem;
  }}
  .rubric-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(230px, 1fr));
    gap: 0.7rem;
    font-size: 0.85rem;
    margin-top: 0.55rem;
  }}
  .rubric-item {{
    background: var(--paper-surface);
    border: 1px solid var(--rule);
    border-radius: 6px;
    padding: 0.6rem 0.78rem;
  }}
  .rubric-item strong {{
    display: block;
    margin-bottom: 0.18rem;
    font-family: var(--mono);
    font-size: 0.8rem;
  }}
  .controls-bar {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 0.75rem;
    margin-bottom: 0.9rem;
  }}
  .progress-wrap {{
    display: flex;
    align-items: center;
    gap: 0.7rem;
    font-size: 0.88rem;
  }}
  .progress-bar {{
    width: 170px;
    height: 8px;
    background: var(--rule);
    border-radius: 999px;
    overflow: hidden;
  }}
  .progress-fill {{
    height: 100%;
    background: var(--ok);
    width: 0%;
    transition: width 0.2s ease;
  }}
  .card-strip {{
    display: flex;
    flex-wrap: wrap;
    gap: 0.3rem;
    margin-bottom: 1rem;
  }}
  .pill {{
    font-family: var(--mono);
    font-size: 0.73rem;
    padding: 0.22rem 0.45rem;
    border-radius: 4px;
    border: 1px solid var(--rule);
    background: var(--paper-card);
    cursor: pointer;
  }}
  .pill.active {{ border-color: var(--accent); background: var(--accent-soft); font-weight: 700; }}
  .pill.agree {{ background: var(--ok-soft); border-color: #86efac; color: var(--ok); }}
  .pill.disagree {{ background: var(--err-soft); border-color: #fca5a5; color: var(--err); }}
  .pill.uncertain {{ background: var(--warn-soft); border-color: #fcd34d; color: var(--warn); }}
  .card-header {{
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    justify-content: space-between;
    gap: 0.5rem;
    border-bottom: 1px solid var(--rule);
    padding-bottom: 0.7rem;
    margin-bottom: 0.85rem;
  }}
  .card-title {{
    font-family: var(--serif);
    font-size: 1.22rem;
    font-weight: 700;
  }}
  .pr-link {{
    color: var(--accent);
    text-decoration: none;
    font-size: 0.84rem;
    font-family: var(--mono);
  }}
  .pr-link:hover {{ text-decoration: underline; }}
  .badge {{
    display: inline-block;
    font-family: var(--mono);
    font-size: 0.75rem;
    padding: 0.14rem 0.48rem;
    border-radius: 999px;
    border: 1px solid var(--rule);
    background: var(--paper-surface);
    color: var(--ink-muted);
  }}
  .badge.agree {{ background: var(--ok-soft); border-color: #bbf7d0; color: var(--ok); }}
  .badge.disagree {{ background: var(--err-soft); border-color: #fecaca; color: var(--err); }}
  .badge.uncertain {{ background: var(--warn-soft); border-color: #fde68a; color: var(--warn); }}
  .badge.pending {{ background: var(--paper-surface); border-color: var(--rule); color: var(--ink-muted); }}
  .badge.denom-in {{ background: var(--accent-soft); border-color: #bfdbfe; color: var(--accent); }}
  .badge.denom-sorry {{ background: var(--warn-soft); border-color: #fde68a; color: var(--warn); }}
  .badge.denom-nomc {{ background: var(--paper-surface); border-color: var(--rule); color: var(--ink-muted); }}
  .meta-list {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
    gap: 0.35rem 1.25rem;
    font-size: 0.85rem;
    color: var(--ink-muted);
    margin-bottom: 0.9rem;
  }}
  .meta-list code {{ color: var(--ink); font-family: var(--mono); font-size: 0.81rem; }}
  .section-box {{
    margin-top: 0.95rem;
    padding: 0.85rem 1rem;
    border-radius: 6px;
    border: 1px solid var(--rule);
    background: var(--paper-surface);
  }}
  .section-box.mathlib {{
    background: var(--accent-soft);
    border-color: #bfdbfe;
  }}
  .section-box.mech-ok {{
    background: var(--ok-soft);
    border-color: #bbf7d0;
  }}
  .section-box h3 {{
    margin: 0 0 0.45rem;
    font-size: 0.9rem;
    font-weight: 700;
  }}
  .section-box ul {{
    margin: 0.25rem 0 0;
    padding-left: 1.2rem;
    font-size: 0.86rem;
  }}
  .section-box li {{ margin-bottom: 0.3rem; }}
  .decl-card {{
    background: var(--paper-card);
    border: 1px solid var(--rule);
    border-radius: 6px;
    padding: 0.85rem 1rem;
    margin-top: 0.65rem;
  }}
  .decl-head {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 0.5rem;
    margin-bottom: 0.45rem;
  }}
  .decl-name {{
    font-family: var(--mono);
    font-size: 0.88rem;
    font-weight: 700;
    color: var(--ink);
  }}
  .claim-text {{
    font-family: var(--serif);
    font-size: 0.95rem;
    background: var(--paper-surface);
    border-left: 3px solid var(--accent);
    padding: 0.65rem 0.85rem;
    border-radius: 0 5px 5px 0;
    margin: 0.45rem 0;
    white-space: pre-wrap;
  }}
  .warn-strip {{
    margin-top: 0.5rem;
    padding: 0.5rem 0.7rem;
    border-radius: 5px;
    background: var(--warn-soft);
    border: 1px solid #fde68a;
    font-size: 0.82rem;
    color: var(--warn);
  }}
  pre.code-block {{
    margin: 0.45rem 0 0;
    padding: 0.8rem 0.95rem;
    background: #faf9f6;
    border: 1px solid var(--rule);
    border-radius: 6px;
    font-family: var(--mono);
    font-size: 0.8rem;
    line-height: 1.44;
    overflow-x: auto;
    white-space: pre;
  }}
  .diff-line {{ display: block; padding: 0 0.35rem; margin: 0 -0.35rem; }}
  .diff-del {{ background: var(--del-bg); color: var(--del-ink); }}
  .diff-add {{ background: var(--add-bg); color: var(--add-ink); }}
  .diff-hunk {{ background: var(--hunk-bg); color: var(--hunk-ink); font-weight: 600; }}
  .split-code {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 0.8rem;
  }}
  @media (max-width: 900px) {{
    .split-code {{ grid-template-columns: 1fr; }}
  }}
  .verdict-box {{
    margin-top: 1.15rem;
    padding: 1rem 1.15rem;
    background: var(--paper-surface);
    border: 1px solid var(--rule);
    border-radius: 8px;
  }}
  .verdict-options {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
    gap: 0.55rem;
    margin: 0.65rem 0 0.85rem;
  }}
  .verdict-opt {{
    display: flex;
    align-items: flex-start;
    gap: 0.5rem;
    background: var(--paper-card);
    border: 1px solid var(--rule);
    border-radius: 6px;
    padding: 0.55rem 0.7rem;
    cursor: pointer;
    font-size: 0.86rem;
  }}
  .verdict-opt.selected {{
    border-color: var(--accent);
    background: var(--accent-soft);
  }}
  .verdict-row {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.9rem 1.25rem;
    margin-bottom: 0.75rem;
    font-size: 0.86rem;
  }}
  .disagree-fields {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.85rem;
    padding: 0.6rem 0.8rem;
    border-radius: 6px;
    background: var(--paper-card);
    border: 1px solid var(--rule);
    margin-bottom: 0.75rem;
    font-size: 0.85rem;
  }}
  .disagree-fields.active-warn {{
    border-color: #fca5a5;
    background: var(--err-soft);
  }}
  textarea.notes {{
    width: 100%;
    min-height: 74px;
    resize: vertical;
  }}
  .nav-footer {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-top: 0.95rem;
  }}
  .pr-body-box {{
    margin-top: 0.45rem;
    padding: 0.7rem 0.9rem;
    background: #faf9f6;
    border: 1px solid var(--rule);
    border-radius: 6px;
    font-size: 0.84rem;
    white-space: pre-wrap;
  }}
  .hidden {{ display: none; }}
</style>
</head>
<body>
<header>
  <div class="header-inner">
    <div>
      <h1>{title_text}</h1>
      <div class="subtitle">{subtitle_text} · 100% offline · auto-saves locally</div>
    </div>
    <div class="toolbar">
      <input type="text" id="auditor-name" placeholder="Reviewer GitHub handle / name" size="24" />
      <button id="btn-import" title="Import previously exported JSON">Import JSON</button>
      <input type="file" id="file-import" accept="application/json" class="hidden" />
      <button id="btn-export" class="primary">Export Audit JSON</button>
    </div>
  </div>
</header>

<main>
  <details class="panel" open>
    <summary style="cursor:pointer;font-weight:700;font-size:0.95rem">Pure-Mathematics Spot-Check Protocol</summary>
    <div class="rubric-grid">
      <div class="rubric-item"><strong>1. Mechanical layer discharged</strong><code>answer(sorry)</code>, binder scoping, syntactic dependents, and deterministic <code>denominator</code> are pre-verified (0/220 mismatches). No Lean 4 / Mathlib background is required.</div>
      <div class="rubric-item"><strong>2. Mathlib conventions unfolded</strong>Partial/default operators (<code>Real.liminf</code>, <code>∏'</code>, <code>ZMod 0</code>, <code>Fin 0</code>, <code>ℕ</code> subtraction, <code>IsLeast</code>, <code>=O</code>/<code>=Θ</code>) are expanded to piecewise pure math on each card.</div>
      <div class="rubric-item"><strong>3. What to verify</strong>Check whether (a) <code>meaning_changes</code> holds, (b) the <code>error</code> category &amp; counterexample/witness in <code>what_is_wrong</code> are mathematically sound, and (c) <code>affected_theorems</code> is accurate.</div>
      <div class="rubric-item"><strong>4. Verdict &amp; Export</strong>Select <code>agree</code>, <code>disagree</code> (checking which field(s) disagree), or <code>uncertain</code>. Keyboard shortcuts: <code>J</code> next, <code>K</code> prev. Export your verdicts as JSON when finished.</div>
    </div>
  </details>

  <div class="controls-bar">
    <div class="progress-wrap">
      <div class="progress-bar"><div class="progress-fill" id="progress-fill"></div></div>
      <span id="progress-text">0 / 0 reviewed</span>
    </div>
    <div class="toolbar">
      <select id="filter-denom">
        <option value="">All denominators</option>
        <option value="in">in (scored)</option>
        <option value="out_sorry">out_sorry</option>
        <option value="out_no_meaning_change">out_no_meaning_change</option>
      </select>
      <select id="filter-status">
        <option value="all">All cards</option>
        <option value="unreviewed">Unreviewed only</option>
        <option value="reviewed">Reviewed only</option>
        <option value="flagged">Disagree / Uncertain</option>
      </select>
      <button id="btn-prev">← Prev (K)</button>
      <button id="btn-next">Next (J) →</button>
    </div>
  </div>

  <div class="card-strip" id="card-strip"></div>
  <div id="card-container"></div>
  <footer class="panel" style="color:var(--ink-muted);font-size:0.84rem">
    Source excerpts and diffs © 2025 The Formal Conjectures Authors.
    See the <a href="https://github.com/pae-labs/Corrigenda/blob/main/NOTICE" target="_blank" rel="noopener noreferrer">credits and license terms</a>
    and each card’s pull request for the original sources.
  </footer>
</main>

<script id="corrigenda-packet-data" type="application/json">{payload_json}</script>
<script>
(() => {{
  const PACKET = JSON.parse(document.getElementById("corrigenda-packet-data").textContent);
  const STORAGE_KEY = "corrigenda_human_audit_" + PACKET.packet_id;

  let state = {{
    packet_id: PACKET.packet_id,
    benchmark: PACKET.benchmark,
    scope: PACKET.scope,
    auditor: "",
    verdicts: {{}},
  }};

  try {{
    const saved = localStorage.getItem(STORAGE_KEY);
    if (saved) {{
      const parsed = JSON.parse(saved);
      state = {{ ...state, ...parsed }};
    }}
  }} catch (_) {{}}

  const saveState = () => {{
    state.updated_at = new Date().toISOString();
    try {{ localStorage.setItem(STORAGE_KEY, JSON.stringify(state)); }} catch (_) {{}}
    updateProgress();
  }};

  const esc = (s) => String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");

  const renderDiffHtml = (diffText) => {{
    return diffText.split("\\n").map((line) => {{
      let cls = "diff-line";
      if (line.startsWith("---") || line.startsWith("+++") || line.startsWith("@@") || line.startsWith("diff --git")) cls += " diff-hunk";
      else if (line.startsWith("-")) cls += " diff-del";
      else if (line.startsWith("+")) cls += " diff-add";
      return `<span class="${{cls}}">${{esc(line)}}</span>`;
    }}).join("");
  }};

  const auditorInput = document.getElementById("auditor-name");
  auditorInput.value = state.auditor || "";
  auditorInput.addEventListener("input", () => {{
    state.auditor = auditorInput.value.trim();
    saveState();
  }});

  const denomSelect = document.getElementById("filter-denom");
  const statusSelect = document.getElementById("filter-status");
  let currentIdx = 0;

  const filteredCards = () => {{
    const dVal = denomSelect.value;
    const sVal = statusSelect.value;
    return PACKET.cards.filter((c) => {{
      if (dVal && c.labelled_denominator !== dVal) return false;
      const v = state.verdicts[String(c.number)];
      const verdict = v?.verdict || "";
      if (sVal === "unreviewed" && verdict) return false;
      if (sVal === "reviewed" && !verdict) return false;
      if (sVal === "flagged" && verdict !== "disagree" && verdict !== "uncertain") return false;
      return true;
    }});
  }};

  const updateProgress = () => {{
    const total = PACKET.cards.length;
    let done = 0;
    let agree = 0;
    let disagree = 0;
    let uncertain = 0;
    PACKET.cards.forEach((c) => {{
      const v = state.verdicts[String(c.number)]?.verdict;
      if (v) {{
        done += 1;
        if (v === "agree") agree += 1;
        else if (v === "disagree") disagree += 1;
        else if (v === "uncertain") uncertain += 1;
      }}
    }});
    const pct = total ? Math.round((done / total) * 100) : 0;
    document.getElementById("progress-fill").style.width = `${{pct}}%`;
    document.getElementById("progress-text").textContent =
      `${{done}} / ${{total}} reviewed (${{agree}} agree · ${{disagree}} disagree · ${{uncertain}} uncertain)`;
  }};

  const VERDICT_OPTIONS = [
    ["agree", "Agree", "Label meaning_changes, error, justification, and affected_theorems are mathematically sound."],
    ["disagree", "Disagree", "One or more mathematical claims or classifications are incorrect."],
    ["uncertain", "Uncertain", "Ambiguous or requires further mathematical adjudication."],
  ];

  const denomBadgeClass = (d) => {{
    if (d === "in") return "denom-in";
    if (d === "out_sorry") return "denom-sorry";
    return "denom-nomc";
  }};

  const renderCard = () => {{
    const list = filteredCards();
    const strip = document.getElementById("card-strip");
    const container = document.getElementById("card-container");

    if (list.length === 0) {{
      strip.innerHTML = "";
      container.innerHTML = `<div class="panel">No cards match the current filter.</div>`;
      return;
    }}
    if (currentIdx >= list.length) currentIdx = list.length - 1;
    if (currentIdx < 0) currentIdx = 0;

    strip.innerHTML = list.map((c, i) => {{
      const v = state.verdicts[String(c.number)]?.verdict || "";
      const cls = `pill ${{i === currentIdx ? "active" : ""}} ${{v}}`;
      return `<button class="${{cls}}" data-idx="${{i}}">#${{c.number}}</button>`;
    }}).join("");
    strip.querySelectorAll(".pill").forEach((btn) => {{
      btn.addEventListener("click", () => {{
        currentIdx = Number(btn.dataset.idx);
        renderCard();
      }});
    }});

    const card = list[currentIdx];
    const key = String(card.number);
    const saved = state.verdicts[key] || {{
      number: card.number,
      verdict: "",
      disagree_meaning_changes: false,
      disagree_error: false,
      disagree_affected_theorems: false,
      suggested_error: "",
      suggested_denominator: "",
      confidence: "high",
      notes: "",
    }};

    const statusBadge = saved.verdict
      ? `<span class="badge ${{esc(saved.verdict)}}">${{esc(saved.verdict)}}</span>`
      : `<span class="badge pending">unreviewed</span>`;

    const mechNotesHtml = card.answer_convention_notes.length
      ? `<ul>${{card.answer_convention_notes.map((n) => `<li>${{esc(n)}}</li>`).join("")}}</ul>`
      : "";

    const mathlibHtml = card.mathlib_notes.length
      ? `<div class="section-box mathlib">
          <h3>[2] Lean 4 / Mathlib Semantics (Unfolded to Pure Math)</h3>
          <ul>
            ${{card.mathlib_notes.map((m) =>
              `<li><strong><code>${{esc(m.convention)}}</code></strong> (<code>${{esc(m.triggers.join(", "))}}</code>): ${{esc(m.math_meaning)}}</li>`
            ).join("")}}
          </ul>
        </div>`
      : `<div class="section-box">
          <h3>[2] Lean 4 / Mathlib Semantics</h3>
          <div style="font-size:0.85rem;color:var(--ink-muted)">Standard mathematical notation throughout (no special partial-function or default-value Lean conventions triggered).</div>
        </div>`;

    const prContextParts = [];
    if (card.pr_body) {{
      prContextParts.push(`<div class="pr-body-box"><strong>PR Description</strong>\\n${{esc(card.pr_body)}}</div>`);
    }}
    if (card.pr_comments.length) {{
      prContextParts.push(`<div class="pr-body-box"><strong>PR Discussion (${{card.pr_comments.length}})</strong>\\n${{esc(card.pr_comments.join("\\n\\n---\\n\\n"))}}</div>`);
    }}
    const prContextHtml = prContextParts.length
      ? `<details style="margin-top:0.65rem">
          <summary style="cursor:pointer;font-weight:600;font-size:0.86rem">Show PR description &amp; discussion</summary>
          ${{prContextParts.join("")}}
        </details>`
      : "";

    const declsHtml = card.declarations.length === 0
      ? `<div class="decl-card">
          <div style="font-size:0.88rem;color:var(--ink-muted)">
            <strong>No auditable declaration changed mathematical meaning.</strong>
            Verify from the diff above that no theorem or definition statement changed mathematical meaning.
          </div>
        </div>`
      : card.declarations.map((d) => {{
          const affText = d.labelled_affected_theorems.length
            ? d.labelled_affected_theorems.map((t) => `<code>${{esc(t)}}</code>`).join(", ")
            : "<span style='color:var(--ink-muted)'>(none)</span>";
          const extraWarn = d.extra_syntactic_dependents.length
            ? `<div class="warn-strip"><strong>Check syntactic dependents judged unchanged:</strong> ${{d.extra_syntactic_dependents.map((t) => `<code>${{esc(t)}}</code>`).join(", ")}}</div>`
            : "";
          const sigHtml = (d.before_signature || d.after_signature)
            ? `<details style="margin-top:0.5rem">
                <summary style="cursor:pointer;font-size:0.82rem;color:var(--ink-muted)">Show extracted Before / After signatures</summary>
                <div class="split-code" style="margin-top:0.4rem">
                  <div><strong style="font-size:0.78rem">Before</strong><pre class="code-block">${{esc(d.before_signature || "(not found)")}}</pre></div>
                  <div><strong style="font-size:0.78rem">After</strong><pre class="code-block">${{esc(d.after_signature || "(not found)")}}</pre></div>
                </div>
              </details>`
            : "";
          return `
            <div class="decl-card">
              <div class="decl-head">
                <span class="decl-name">${{esc(d.declaration)}}</span>
                <div>
                  <span class="badge">${{esc(d.kind)}}</span>
                  <span class="badge">meaning_changes=${{String(d.meaning_changes)}}</span>
                  <span class="badge">error=${{esc(d.error)}}</span>
                  ${{d.old_statement_has_sorry !== null ? `<span class="badge">old_sorry=${{String(d.old_statement_has_sorry)}}</span>` : ""}}
                </div>
              </div>
              <div class="claim-text">${{esc(d.what_is_wrong)}}</div>
              <div style="font-size:0.83rem;margin-top:0.35rem"><strong>Labelled affected theorems:</strong> ${{affText}}</div>
              ${{extraWarn}}
              ${{sigHtml}}
            </div>
          `;
        }}).join("");

    const optsHtml = VERDICT_OPTIONS.map(([val, label, desc]) => `
      <label class="verdict-opt ${{saved.verdict === val ? "selected" : ""}}">
        <input type="radio" name="verdict" value="${{val}}" ${{saved.verdict === val ? "checked" : ""}} />
        <div><strong>${{esc(label)}}</strong><div style="color:var(--ink-muted);font-size:0.79rem">${{esc(desc)}}</div></div>
      </label>
    `).join("");

    const showDisagreeWarn = saved.verdict === "disagree" || saved.verdict === "uncertain";

    container.innerHTML = `
      <div class="panel">
        <div class="card-header">
          <div>
            <span class="card-title">PR #${{card.number}}</span>
            <span class="badge" style="margin-left:0.35rem">${{esc(card.split)}}</span>
            <span class="badge">${{esc(card.toolchain)}}</span>
            <span class="badge ${{denomBadgeClass(card.labelled_denominator)}}">denom=${{esc(card.labelled_denominator)}}</span>
            ${{card.error_category ? `<span class="badge">category=${{esc(card.error_category)}}</span>` : ""}}
            <a class="pr-link" style="margin-left:0.4rem" href="${{esc(card.pr_url)}}" target="_blank" rel="noopener noreferrer">PR and discussion ↗</a>
          </div>
          ${{statusBadge}}
        </div>

        <div style="font-size:0.98rem;font-weight:600;margin-bottom:0.45rem">${{esc(card.pr_title)}}</div>
        <div class="meta-list">
          <div>Lean file: <code>${{esc(card.file)}}</code></div>
          <div>Label confidence: <code>${{esc(card.label_confidence)}}</code></div>
        </div>
        ${{prContextHtml}}

        <div class="section-box mech-ok">
          <h3>[1] Mechanical Checks (Discharged Automatically)</h3>
          <div style="font-size:0.85rem">
            Denominator: <code>${{esc(card.mechanical_denominator)}}</code> (matches label: <strong>${{String(card.denominator_matches_label)}}</strong>) ·
            Declarations found: <strong>${{String(card.all_declarations_found)}}</strong> ·
            Sorry flags match: <strong>${{String(card.all_sorry_flags_match)}}</strong> ·
            Affected theorems found: <strong>${{String(card.all_affected_theorems_found)}}</strong>
          </div>
          ${{mechNotesHtml}}
        </div>

        ${{mathlibHtml}}

        <div style="margin-top:1rem">
          <strong>[3] Unified Git Diff (Before → After)</strong>
          <pre class="code-block">${{renderDiffHtml(card.unified_diff)}}</pre>
        </div>

        <details style="margin-top:0.75rem">
          <summary style="cursor:pointer;font-weight:600;font-size:0.88rem">Show full Before vs. After Lean source</summary>
          <div class="split-code" style="margin-top:0.45rem">
            <div><strong style="font-size:0.8rem">Before (faulty)</strong><pre class="code-block">${{esc(card.before_source)}}</pre></div>
            <div><strong style="font-size:0.8rem">After (fixed)</strong><pre class="code-block">${{esc(card.after_source)}}</pre></div>
          </div>
        </details>

        <div style="margin-top:1rem">
          <strong>[4] Pure-Mathematical Claims to Verify (<code>labels/out/${{card.number}}.json</code>)</strong>
          ${{declsHtml}}
          ${{card.label_notes ? `<div style="margin-top:0.6rem;font-size:0.84rem;color:var(--ink-muted)"><strong>Label notes:</strong> ${{esc(card.label_notes)}}</div>` : ""}}
        </div>

        <div class="verdict-box">
          <strong>[5] Your Human Mathematical Verdict</strong>
          <div class="verdict-options">${{optsHtml}}</div>

          <div class="disagree-fields ${{showDisagreeWarn ? "active-warn" : ""}}">
            <strong>If disagree / uncertain, which field(s)?</strong>
            <label><input type="checkbox" id="chk-meaning" ${{saved.disagree_meaning_changes ? "checked" : ""}} /> <code>meaning_changes</code></label>
            <label><input type="checkbox" id="chk-error" ${{saved.disagree_error ? "checked" : ""}} /> <code>error</code> / counterexample</label>
            <label><input type="checkbox" id="chk-affected" ${{saved.disagree_affected_theorems ? "checked" : ""}} /> <code>affected_theorems</code></label>
          </div>

          <div class="verdict-row">
            <label>Confidence:
              <select id="card-confidence">
                <option value="high" ${{saved.confidence === "high" ? "selected" : ""}}>High</option>
                <option value="medium" ${{saved.confidence === "medium" ? "selected" : ""}}>Medium</option>
                <option value="low" ${{saved.confidence === "low" ? "selected" : ""}}>Low</option>
              </select>
            </label>
            <label>Suggested error (if disagree):
              <select id="card-suggested-error">
                <option value="" ${{saved.suggested_error === "" ? "selected" : ""}}>-- keep label --</option>
                <option value="false" ${{saved.suggested_error === "false" ? "selected" : ""}}>false</option>
                <option value="trivial" ${{saved.suggested_error === "trivial" ? "selected" : ""}}>trivial</option>
                <option value="wrong_definition" ${{saved.suggested_error === "wrong_definition" ? "selected" : ""}}>wrong_definition</option>
                <option value="too_weak" ${{saved.suggested_error === "too_weak" ? "selected" : ""}}>too_weak</option>
                <option value="too_strong" ${{saved.suggested_error === "too_strong" ? "selected" : ""}}>too_strong</option>
                <option value="unknown_status" ${{saved.suggested_error === "unknown_status" ? "selected" : ""}}>unknown_status</option>
                <option value="no_error" ${{saved.suggested_error === "no_error" ? "selected" : ""}}>no_error</option>
                <option value="mixed" ${{saved.suggested_error === "mixed" ? "selected" : ""}}>mixed</option>
              </select>
            </label>
            <label>Suggested denominator (if disagree):
              <select id="card-suggested-denom">
                <option value="" ${{saved.suggested_denominator === "" ? "selected" : ""}}>-- keep label --</option>
                <option value="in" ${{saved.suggested_denominator === "in" ? "selected" : ""}}>in</option>
                <option value="out_sorry" ${{saved.suggested_denominator === "out_sorry" ? "selected" : ""}}>out_sorry</option>
                <option value="out_no_meaning_change" ${{saved.suggested_denominator === "out_no_meaning_change" ? "selected" : ""}}>out_no_meaning_change</option>
              </select>
            </label>
          </div>

          <textarea class="notes" id="card-notes" placeholder="Mathematical notes, counterexample check, or disagreement details...">${{esc(saved.notes || "")}}</textarea>

          <div class="nav-footer">
            <button id="btn-card-prev">← Previous</button>
            <span style="font-size:0.84rem;color:var(--ink-muted)">Card ${{currentIdx + 1}} of ${{list.length}} (PR #${{card.number}})</span>
            <button id="btn-card-next" class="primary">Next Card →</button>
          </div>
        </div>
      </div>
    `;

    const persistCard = () => {{
      const chosenRadio = container.querySelector('input[name="verdict"]:checked');
      state.verdicts[key] = {{
        number: card.number,
        labelled_denominator: card.labelled_denominator,
        labelled_error_category: card.error_category,
        verdict: chosenRadio ? chosenRadio.value : "",
        disagree_meaning_changes: container.querySelector("#chk-meaning").checked,
        disagree_error: container.querySelector("#chk-error").checked,
        disagree_affected_theorems: container.querySelector("#chk-affected").checked,
        suggested_error: container.querySelector("#card-suggested-error").value,
        suggested_denominator: container.querySelector("#card-suggested-denom").value,
        confidence: container.querySelector("#card-confidence").value,
        notes: container.querySelector("#card-notes").value,
      }};
      saveState();
    }};

    container.querySelectorAll('input[name="verdict"]').forEach((el) => {{
      el.addEventListener("change", () => {{
        persistCard();
        renderCard();
      }});
    }});
    ["#chk-meaning", "#chk-error", "#chk-affected", "#card-confidence", "#card-suggested-error", "#card-suggested-denom"].forEach((sel) => {{
      container.querySelector(sel).addEventListener("change", persistCard);
    }});
    container.querySelector("#card-notes").addEventListener("input", persistCard);
    container.querySelector("#btn-card-prev").addEventListener("click", () => {{ currentIdx = Math.max(0, currentIdx - 1); renderCard(); }});
    container.querySelector("#btn-card-next").addEventListener("click", () => {{ currentIdx = Math.min(list.length - 1, currentIdx + 1); renderCard(); }});
  }};

  denomSelect.addEventListener("change", () => {{ currentIdx = 0; renderCard(); }});
  statusSelect.addEventListener("change", () => {{ currentIdx = 0; renderCard(); }});
  document.getElementById("btn-prev").addEventListener("click", () => {{ currentIdx = Math.max(0, currentIdx - 1); renderCard(); }});
  document.getElementById("btn-next").addEventListener("click", () => {{ currentIdx = Math.min(filteredCards().length - 1, currentIdx + 1); renderCard(); }});

  document.addEventListener("keydown", (ev) => {{
    if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) return;
    if (ev.key === "j" || ev.key === "J") {{
      currentIdx = Math.min(filteredCards().length - 1, currentIdx + 1);
      renderCard();
    }} else if (ev.key === "k" || ev.key === "K") {{
      currentIdx = Math.max(0, currentIdx - 1);
      renderCard();
    }}
  }});

  document.getElementById("btn-export").addEventListener("click", () => {{
    const who = (state.auditor || "reviewer").replace(/[^a-zA-Z0-9_-]/g, "_");
    const day = new Date().toISOString().slice(0, 10);
    const blob = new Blob([JSON.stringify(state, null, 2) + "\\n"], {{ type: "application/json" }});
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `corrigenda-human-audit-${{who}}-${{day}}.json`;
    a.click();
    URL.revokeObjectURL(url);
  }});

  const fileInput = document.getElementById("file-import");
  document.getElementById("btn-import").addEventListener("click", () => fileInput.click());
  fileInput.addEventListener("change", async () => {{
    const file = fileInput.files?.[0];
    if (!file) return;
    try {{
      const parsed = JSON.parse(await file.text());
      state = {{ ...state, ...parsed }};
      auditorInput.value = state.auditor || "";
      saveState();
      renderCard();
    }} catch (err) {{
      alert("Failed to import JSON: " + err);
    }}
  }});

  updateProgress();
  renderCard();
}})();
</script>
</body>
</html>
"""
