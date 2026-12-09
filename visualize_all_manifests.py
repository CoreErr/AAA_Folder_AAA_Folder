import csv
import html
import json
import os
import webbrowser
from collections import Counter
from pathlib import Path

import matplotlib
matplotlib.use("Agg")  # Headless backend for Docker / CI environments
import matplotlib.pyplot as plt


def _is_docker() -> bool:
    """Detects if running inside a Docker container where no host GUI browser exists."""
    return Path("/.dockerenv").exists() or os.environ.get("DOCKER_CONTAINER", "").lower() == "true"


def generate_html_dashboard(summary: dict, reports: list, out_path: Path) -> None:
    """Generates a standalone, interactive HTML report with multi-criteria filtering."""
    total_analyzed = summary.get("total_charts_analyzed", len(reports))
    with_conflicts = summary.get("charts_with_conflicts", 0)
    prevalence = summary.get("conflict_prevalence_pct", 0.0)
    total_conflicts = summary.get("total_conflicts_detected", 0)
    avg_crci = summary.get("average_crci_score", 0.0)

    # Collect unique filter values dynamically from the dataset
    all_rules = sorted({
        c.get("rule_id", "")
        for r in reports for c in r.get("conflicts", [])
        if c.get("rule_id")
    })
    all_subtypes = sorted({
        c.get("details", {}).get("issue_type", "")
        for r in reports for c in r.get("conflicts", [])
        if c.get("details", {}).get("issue_type")
    })
    all_severities = sorted({
        c.get("severity", "")
        for r in reports for c in r.get("conflicts", [])
        if c.get("severity")
    })

    # Sort default order: highest CRCI score first, then by conflict count
    sorted_reports = sorted(
        reports,
        key=lambda r: (r.get("crci_score", 0.0), len(r.get("conflicts", []))),
        reverse=True,
    )

    rows_html = []
    for idx, r in enumerate(sorted_reports):
        raw_name = r.get("chart_name", "unknown")
        chart = html.escape(raw_name)
        variant = "HA" if raw_name.endswith("__ha") else ("Default" if raw_name.endswith("__default") else "Custom")
        res_cnt = r.get("total_resources", 0)
        rel_cnt = r.get("total_relationships", 0)
        crci = r.get("crci_score", 0.0)
        conflicts = r.get("conflicts", [])
        status_cls = "status-fail" if conflicts else "status-pass"
        status_txt = f"{len(conflicts)} Conflict(s)" if conflicts else "Clean"

        row_rules = sorted({c.get("rule_id", "") for c in conflicts if c.get("rule_id")})
        row_subtypes = sorted({c.get("details", {}).get("issue_type", "") for c in conflicts if c.get("details", {}).get("issue_type")})
        row_severities = sorted({c.get("severity", "") for c in conflicts if c.get("severity")})

        # Build searchable text including resource names & descriptions inside conflicts
        searchable_blob = " ".join([
            raw_name,
            variant,
            " ".join(row_rules),
            " ".join(row_subtypes),
            " ".join(c.get("source_resource", "") for c in conflicts),
            " ".join(c.get("target_resource", "") for c in conflicts),
            " ".join(c.get("description", "") for c in conflicts),
        ]).lower()

        conflict_items = []
        for c in conflicts:
            sev = html.escape(c.get("severity", "INFO"))
            rid = html.escape(c.get("rule_id", ""))
            cat = html.escape(c.get("category", ""))
            src = html.escape(c.get("source_resource", ""))
            tgt = html.escape(c.get("target_resource", ""))
            desc = html.escape(c.get("description", ""))
            issue_type = html.escape(c.get("details", {}).get("issue_type", ""))

            conflict_items.append(f"""
                <div class="conflict-card sev-{sev.lower()}" data-rule="{rid}" data-subtype="{issue_type}" data-severity="{sev}">
                    <div class="conflict-header">
                        <span class="badge sev-badge-{sev.lower()}">{sev}</span>
                        <strong>{rid}</strong> &mdash; {cat}
                        {f'<span class="tag">{issue_type}</span>' if issue_type else ''}
                    </div>
                    <div class="graph-edge">
                        <code>{src}</code> <span class="arrow">&xrarr;</span> <code>{tgt}</code>
                    </div>
                    <p class="conflict-desc">{desc}</p>
                </div>
            """)

        details_block = (
            f'<tr id="details-{idx}" class="details-row hidden"><td colspan="7">{"".join(conflict_items)}</td></tr>'
            if conflicts else ""
        )
        toggle_btn = (
            f'<button class="btn-inspect" onclick="toggleDetails({idx})">Inspect ({len(conflicts)})</button>'
            if conflicts else '<span class="muted">&mdash;</span>'
        )

        rows_html.append(f"""
            <tr class="main-row {'has-conflict' if conflicts else 'clean-row'}"
                data-idx="{idx}"
                data-name="{html.escape(raw_name.lower())}"
                data-search="{html.escape(searchable_blob)}"
                data-variant="{variant}"
                data-rules="{','.join(row_rules)}"
                data-subtypes="{','.join(row_subtypes)}"
                data-severities="{','.join(row_severities)}"
                data-crci="{crci}"
                data-conflicts="{len(conflicts)}"
                data-resources="{res_cnt}">
                <td><strong>{chart}</strong></td>
                <td><span class="variant-tag variant-{variant.lower()}">{variant}</span></td>
                <td>{res_cnt}</td>
                <td>{rel_cnt}</td>
                <td><span class="pill {status_cls}">{status_txt}</span></td>
                <td><strong>{crci:.2f}</strong></td>
                <td>{toggle_btn}</td>
            </tr>
            {details_block}
        """)

    rule_options = "".join(f'<option value="{html.escape(r)}">{html.escape(r)}</option>' for r in all_rules)
    subtype_options = "".join(
        f'<option value="{html.escape(s)}">{html.escape(s.replace("_", " ").title())}</option>'
        for s in all_subtypes
    )
    severity_options = "".join(f'<option value="{html.escape(s)}">{html.escape(s)}</option>' for s in all_severities)

    html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Cross-Resource Kubernetes Static Analysis Report</title>
<style>
    :root {{
        --bg: #0f172a; --card: #1e293b; --border: #334155;
        --text: #f8fafc; --muted: #94a3b8; --accent: #38bdf8;
        --high: #ef4444; --med: #f59e0b; --pass: #10b981;
    }}
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); margin: 0; padding: 24px; }}
    .container {{ max-width: 1360px; margin: 0 auto; }}
    h1 {{ font-size: 1.6rem; margin-bottom: 4px; }}
    .subtitle {{ color: var(--muted); margin-bottom: 24px; font-size: 0.95rem; }}
    .kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 16px; margin-bottom: 28px; }}
    .kpi {{ background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 18px; }}
    .kpi-label {{ color: var(--muted); font-size: 0.8rem; text-transform: uppercase; letter-spacing: 0.05em; }}
    .kpi-val {{ font-size: 1.9rem; font-weight: 700; margin-top: 6px; color: var(--accent); }}
    .kpi-val.danger {{ color: var(--high); }}
    .charts-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(460px, 1fr)); gap: 18px; margin-bottom: 28px; }}
    .chart-box {{ background: #ffffff; border-radius: 10px; padding: 12px; text-align: center; }}
    .chart-box img {{ max-width: 100%; height: auto; border-radius: 6px; }}

    /* Filter Panel */
    .filter-panel {{ background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 16px; margin-bottom: 16px; }}
    .filter-row {{ display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }}
    .filter-row + .filter-row {{ margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--border); }}
    input[type="text"], select {{
        background: #0f172a; border: 1px solid var(--border); color: var(--text);
        padding: 9px 12px; border-radius: 8px; font-size: 0.9rem;
    }}
    input[type="text"] {{ flex: 1; min-width: 240px; }}
    select {{ min-width: 165px; cursor: pointer; }}
    .btn {{ background: #0f172a; border: 1px solid var(--border); color: var(--text); padding: 9px 14px; border-radius: 8px; cursor: pointer; font-size: 0.88rem; }}
    .btn:hover {{ border-color: var(--accent); }}
    .btn.active {{ background: var(--accent); color: #0f172a; font-weight: 600; border-color: var(--accent); }}
    .btn-reset {{ background: rgba(239,68,68,0.15); border-color: rgba(239,68,68,0.4); color: #fca5a5; }}
    .btn-reset:hover {{ background: rgba(239,68,68,0.28); }}
    .result-counter {{ margin-left: auto; color: var(--muted); font-size: 0.88rem; }}

    /* Table */
    table {{ width: 100%; border-collapse: collapse; background: var(--card); border-radius: 10px; overflow: hidden; }}
    th, td {{ padding: 12px 14px; text-align: left; border-bottom: 1px solid var(--border); font-size: 0.91rem; }}
    th {{ background: #162032; color: var(--muted); font-weight: 600; }}
    .pill {{ padding: 3px 10px; border-radius: 999px; font-size: 0.8rem; font-weight: 600; }}
    .status-fail {{ background: rgba(239,68,68,0.18); color: #fca5a5; }}
    .status-pass {{ background: rgba(16,185,129,0.18); color: #6ee7b7; }}
    .variant-tag {{ padding: 2px 8px; border-radius: 5px; font-size: 0.78rem; font-weight: 600; background: #334155; color: #cbd5e1; }}
    .variant-ha {{ background: rgba(245,158,11,0.2); color: #fcd34d; }}
    .btn-inspect {{ background: #334155; color: var(--text); border: none; padding: 6px 12px; border-radius: 6px; cursor: pointer; font-size: 0.82rem; }}
    .btn-inspect:hover {{ background: var(--accent); color: #0f172a; }}
    .hidden {{ display: none; }}
    .details-row td {{ background: #131c2e; padding: 16px 24px; }}
    .conflict-card {{ background: var(--card); border-left: 4px solid var(--high); padding: 12px 16px; border-radius: 6px; margin-bottom: 10px; }}
    .conflict-card.sev-medium {{ border-left-color: var(--med); }}
    .conflict-header {{ display: flex; align-items: center; gap: 8px; margin-bottom: 8px; flex-wrap: wrap; }}
    .badge {{ padding: 2px 8px; border-radius: 4px; font-size: 0.75rem; font-weight: 700; }}
    .sev-badge-high {{ background: var(--high); color: white; }}
    .sev-badge-medium {{ background: var(--med); color: #0f172a; }}
    .tag {{ background: #334155; color: var(--accent); padding: 2px 8px; border-radius: 4px; font-size: 0.75rem; font-family: monospace; }}
    .graph-edge {{ background: #0f172a; padding: 8px 12px; border-radius: 6px; font-size: 0.85rem; margin-bottom: 8px; overflow-x: auto; }}
    .arrow {{ color: var(--accent); font-weight: bold; margin: 0 8px; }}
    .conflict-desc {{ margin: 0; color: #cbd5e1; font-size: 0.9rem; line-height: 1.45; }}
    .muted {{ color: var(--muted); }}
</style>
</head>
<body>
<div class="container">
    <h1>Kubernetes Cross-Resource Static Analysis Report</h1>
    <div class="subtitle">Deterministic Dependency Graph &amp; Cross-Resource Conflict Index (CRCI) Evaluation</div>

    <div class="kpi-grid">
        <div class="kpi"><div class="kpi-label">Manifests Analyzed</div><div class="kpi-val">{total_analyzed}</div></div>
        <div class="kpi"><div class="kpi-label">Manifests w/ Conflicts</div><div class="kpi-val danger">{with_conflicts} ({prevalence:.1f}%)</div></div>
        <div class="kpi"><div class="kpi-label">Total Deadlocks / Conflicts</div><div class="kpi-val danger">{total_conflicts}</div></div>
        <div class="kpi"><div class="kpi-label">Mean CRCI Risk Score</div><div class="kpi-val">{avg_crci:.2f}</div></div>
    </div>

    <div class="charts-grid">
        <div class="chart-box"><img src="chart1_dataset_funnel.png" alt="Evaluation Summary"></div>
        <div class="chart-box"><img src="chart2_conflicts_by_rule.png" alt="Conflicts by Rule"></div>
        <div class="chart-box"><img src="chart3_root_causes.png" alt="Root Causes"></div>
        <div class="chart-box"><img src="chart4_default_vs_ha.png" alt="Variant Comparison"></div>
    </div>

    <div class="filter-panel">
        <div class="filter-row">
            <input type="text" id="searchInput" oninput="applyFilters()" placeholder="Search chart, resource (Deployment/Service/Secret), or error...">
            <button class="btn active" id="btnAll" onclick="setStatusMode('all')">All ({len(sorted_reports)})</button>
            <button class="btn" id="btnConflicts" onclick="setStatusMode('conflicts')">With Conflicts ({with_conflicts})</button>
            <button class="btn" id="btnClean" onclick="setStatusMode('clean')">Clean ({len(sorted_reports) - with_conflicts})</button>
            <span class="result-counter" id="resultCounter">Showing {len(sorted_reports)} of {len(sorted_reports)}</span>
        </div>
        <div class="filter-row">
            <select id="ruleFilter" onchange="applyFilters()">
                <option value="">Rule ID: All</option>
                {rule_options}
            </select>
            <select id="subtypeFilter" onchange="applyFilters()">
                <option value="">Root Cause: All</option>
                {subtype_options}
            </select>
            <select id="severityFilter" onchange="applyFilters()">
                <option value="">Severity: All</option>
                {severity_options}
            </select>
            <select id="variantFilter" onchange="applyFilters()">
                <option value="">Profile: All</option>
                <option value="Default">Default</option>
                <option value="HA">HA</option>
                <option value="Custom">Custom</option>
            </select>
            <select id="sortSelect" onchange="sortTable()">
                <option value="crci-desc">Sort: CRCI Score (High &rarr; Low)</option>
                <option value="conflicts-desc">Sort: Conflict Count (High &rarr; Low)</option>
                <option value="resources-desc">Sort: Resources (High &rarr; Low)</option>
                <option value="name-asc">Sort: Chart Name (A &rarr; Z)</option>
            </select>
            <button class="btn" onclick="expandAllVisible(true)">Expand Visible</button>
            <button class="btn" onclick="expandAllVisible(false)">Collapse All</button>
            <button class="btn btn-reset" onclick="resetFilters()">Reset</button>
        </div>
    </div>

    <table id="resultsTable">
        <thead>
            <tr>
                <th>Manifest / Chart</th>
                <th>Profile</th>
                <th>Resources</th>
                <th>Graph Edges</th>
                <th>Status</th>
                <th>CRCI Score</th>
                <th>Dependency Details</th>
            </tr>
        </thead>
        <tbody id="tableBody">
            {''.join(rows_html)}
        </tbody>
    </table>
</div>
<script>
let statusMode = 'all';

function toggleDetails(idx) {{
    const row = document.getElementById('details-' + idx);
    if (row) row.classList.toggle('hidden');
}}

function setStatusMode(mode) {{
    statusMode = mode;
    document.getElementById('btnAll').classList.toggle('active', mode === 'all');
    document.getElementById('btnConflicts').classList.toggle('active', mode === 'conflicts');
    document.getElementById('btnClean').classList.toggle('active', mode === 'clean');
    applyFilters();
}}

function applyFilters() {{
    const q = document.getElementById('searchInput').value.toLowerCase().trim();
    const rule = document.getElementById('ruleFilter').value;
    const subtype = document.getElementById('subtypeFilter').value;
    const severity = document.getElementById('severityFilter').value;
    const variant = document.getElementById('variantFilter').value;

    const mainRows = document.querySelectorAll('.main-row');
    let visibleCount = 0;

    mainRows.forEach(row => {{
        const hasConflict = row.classList.contains('has-conflict');
        const matchesStatus =
            statusMode === 'all' ||
            (statusMode === 'conflicts' && hasConflict) ||
            (statusMode === 'clean' && !hasConflict);

        const matchesSearch = !q || row.dataset.search.includes(q);
        const matchesVariant = !variant || row.dataset.variant === variant;
        const matchesRule = !rule || row.dataset.rules.split(',').includes(rule);
        const matchesSubtype = !subtype || row.dataset.subtypes.split(',').includes(subtype);
        const matchesSeverity = !severity || row.dataset.severities.split(',').includes(severity);

        const show = matchesStatus && matchesSearch && matchesVariant && matchesRule && matchesSubtype && matchesSeverity;
        row.style.display = show ? '' : 'none';
        if (show) visibleCount++;

        const detailsRow = document.getElementById('details-' + row.dataset.idx);
        if (detailsRow) {{
            if (!show) {{
                detailsRow.classList.add('hidden');
            }} else {{
                // Highlight/filter individual conflict cards inside expanded rows when rule/subtype/severity is active
                detailsRow.querySelectorAll('.conflict-card').forEach(card => {{
                    const cRuleOk = !rule || card.dataset.rule === rule;
                    const cSubOk = !subtype || card.dataset.subtype === subtype;
                    const cSevOk = !severity || card.dataset.severity === severity;
                    card.style.display = (cRuleOk && cSubOk && cSevOk) ? '' : 'none';
                }});
            }}
        }}
    }});

    document.getElementById('resultCounter').textContent = `Showing ${{visibleCount}} of ${{mainRows.length}}`;
}}

function sortTable() {{
    const mode = document.getElementById('sortSelect').value;
    const tbody = document.getElementById('tableBody');
    const pairs = [];

    document.querySelectorAll('.main-row').forEach(mainRow => {{
        const detailsRow = document.getElementById('details-' + mainRow.dataset.idx);
        pairs.push({{ main: mainRow, details: detailsRow }});
    }});

    pairs.sort((a, b) => {{
        if (mode === 'crci-desc') return parseFloat(b.main.dataset.crci) - parseFloat(a.main.dataset.crci);
        if (mode === 'conflicts-desc') return parseInt(b.main.dataset.conflicts) - parseInt(a.main.dataset.conflicts);
        if (mode === 'resources-desc') return parseInt(b.main.dataset.resources) - parseInt(a.main.dataset.resources);
        return a.main.dataset.name.localeCompare(b.main.dataset.name);
    }});

    pairs.forEach(p => {{
        tbody.appendChild(p.main);
        if (p.details) tbody.appendChild(p.details);
    }});
}}

function expandAllVisible(expand) {{
    document.querySelectorAll('.main-row').forEach(row => {{
        if (row.style.display !== 'none') {{
            const detailsRow = document.getElementById('details-' + row.dataset.idx);
            if (detailsRow) detailsRow.classList.toggle('hidden', !expand);
        }}
    }});
}}

function resetFilters() {{
    document.getElementById('searchInput').value = '';
    document.getElementById('ruleFilter').value = '';
    document.getElementById('subtypeFilter').value = '';
    document.getElementById('severityFilter').value = '';
    document.getElementById('variantFilter').value = '';
    document.getElementById('sortSelect').value = 'crci-desc';
    setStatusMode('all');
    sortTable();
}}
</script>
</body>
</html>"""

    out_path.write_text(html_doc, encoding="utf-8")


def generate_visualizations(
    results_file: str | Path = "evaluation_results.json",
    output_dir: str | Path = "presentation_assets",
    open_browser: bool = True,
) -> Path | None:
    """Entry point callable directly from main.py after evaluation finishes."""
    results_path = Path(results_file)
    if not results_path.exists():
        print(f"[ERROR] {results_path} not found.")
        return None

    with open(results_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    summary = data.get("summary", {})
    reports = data.get("reports", [])

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # ---------------------------------------------------------
    # 1. EXPORT FLAT CSVs (Ready for Excel / Power BI)
    # ---------------------------------------------------------
    charts_csv = out_dir / "charts_summary.csv"
    with open(charts_csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([
            "chart_name", "base_chart", "variant",
            "total_resources", "total_relationships",
            "conflict_count", "has_conflict", "crci_score"
        ])
        for r in reports:
            name = r["chart_name"]
            if name.endswith("__ha"):
                base, variant = name[:-4], "HA"
            elif name.endswith("__default"):
                base, variant = name[:-9], "Default"
            else:
                base, variant = name, "Custom"

            c_count = len(r.get("conflicts", []))
            writer.writerow([
                name, base, variant,
                r.get("total_resources", 0), r.get("total_relationships", 0),
                c_count, 1 if c_count > 0 else 0, r.get("crci_score", 0.0)
            ])

    conflicts_csv = out_dir / "conflicts_detailed.csv"
    with open(conflicts_csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([
            "chart_name", "variant", "rule_id", "category",
            "severity", "issue_type", "source_resource", "target_resource", "description"
        ])
        for r in reports:
            variant = "HA" if r["chart_name"].endswith("__ha") else (
                "Default" if r["chart_name"].endswith("__default") else "Custom"
            )
            for c in r.get("conflicts", []):
                writer.writerow([
                    r["chart_name"], variant, c.get("rule_id", ""), c.get("category", ""),
                    c.get("severity", ""), c.get("details", {}).get("issue_type", ""),
                    c.get("source_resource", ""), c.get("target_resource", ""),
                    c.get("description", "")
                ])

    # ---------------------------------------------------------
    # 2. GENERATE STATIC CHARTS (300 DPI PNGs)
    # ---------------------------------------------------------
    plt.rcParams.update({"font.size": 11, "axes.titlesize": 13, "axes.titleweight": "bold"})

    total_analyzed = summary.get("total_charts_analyzed", len(reports))
    with_conflicts = summary.get("charts_with_conflicts", sum(1 for r in reports if r.get("conflicts")))
    clean_count = max(0, total_analyzed - with_conflicts)
    total_conflicts = summary.get("total_conflicts_detected", 0)

    # Chart 1: Dynamic Evaluation Breakdown
    fig, ax = plt.subplots(figsize=(8, 4.5))
    stages = ["Total Manifests\nAnalyzed", "Clean Manifests\n(0 Conflicts)", "Manifests with\nConflicts"]
    counts = [total_analyzed, clean_count, with_conflicts]
    colors = ["#4A6FE3", "#2E9E7B", "#D9534F"]
    bars = ax.bar(stages, counts, color=colors, width=0.5)
    ax.set_ylabel("Number of Manifests")
    ax.set_title("Static Analysis Evaluation Overview")
    ax.set_ylim(0, max(counts + [1]) * 1.18)
    ax.grid(axis="y", linestyle="--", alpha=0.4)
    for bar, val in zip(bars, counts):
        ax.text(bar.get_x() + bar.get_width() / 2, val + (max(counts + [1]) * 0.02), f"{val}", ha="center", fontweight="bold")
    plt.tight_layout()
    plt.savefig(out_dir / "chart1_dataset_funnel.png", dpi=300)
    plt.close()

    # Chart 2: Conflicts Detected by Rule ID
    fig, ax = plt.subplots(figsize=(8, 4.5))
    rule_map = {
        "CR-SVC-DEP-001": "Service ↔ Workload\n(Routing)",
        "CR-WL-CFG-001": "Workload ↔ Secret/CM\n(Configuration)",
        "CR-ING-SVC-001": "Ingress ↔ Service\n(External Routing)",
        "CR-HPA-PDB-001": "HPA ↔ PDB\n(Availability)",
    }
    conflicts_by_rule = summary.get("conflicts_by_rule", {})
    if conflicts_by_rule:
        sorted_rules = sorted(conflicts_by_rule.items(), key=lambda x: x[1], reverse=True)
        labels = [rule_map.get(k, k) for k, _ in sorted_rules]
        values = [v for _, v in sorted_rules]
        bars = ax.bar(labels, values, color=["#2B5C8F", "#3B7EA1", "#E69F00", "#D55E00"][:len(values)], width=0.5)
        ax.set_ylim(0, max(values) * 1.18)
        for bar, val in zip(bars, values):
            pct = (val / total_conflicts * 100) if total_conflicts > 0 else 0.0
            ax.text(bar.get_x() + bar.get_width() / 2, val + (max(values) * 0.02), f"{val} ({pct:.1f}%)", ha="center", fontweight="bold")
    else:
        ax.text(0.5, 0.5, "No Cross-Resource Conflicts Detected", ha="center", va="center", transform=ax.transAxes)
    ax.set_ylabel("Total Conflicts Detected")
    ax.set_title(f"Cross-Resource Conflicts by Rule Category (N = {total_conflicts})")
    ax.grid(axis="y", linestyle="--", alpha=0.4)
    plt.tight_layout()
    plt.savefig(out_dir / "chart2_conflicts_by_rule.png", dpi=300)
    plt.close()

    # Chart 3: Root-Cause Subtype Breakdown
    subtypes = Counter(
        c.get("details", {}).get("issue_type", "OTHER")
        for r in reports for c in r.get("conflicts", [])
    )
    fig, ax = plt.subplots(figsize=(8.5, 4.5))
    if subtypes:
        sub_items = subtypes.most_common()
        sub_labels = [k.replace("_", " ").title() for k, _ in sub_items]
        sub_vals = [v for _, v in sub_items]
        bars = ax.barh(sub_labels[::-1], sub_vals[::-1], color="#386CB0", height=0.55)
        ax.set_xlim(0, max(sub_vals) * 1.18)
        for bar, val in zip(bars, sub_vals[::-1]):
            ax.text(val + (max(sub_vals) * 0.02), bar.get_y() + bar.get_height() / 2, f"{val}", va="center", fontweight="bold")
    else:
        ax.text(0.5, 0.5, "No Root-Cause Subtypes Recorded", ha="center", va="center", transform=ax.transAxes)
    ax.set_xlabel("Number of Occurrences")
    ax.set_title("Granular Root-Cause Breakdown of Detected Conflicts")
    ax.grid(axis="x", linestyle="--", alpha=0.4)
    plt.tight_layout()
    plt.savefig(out_dir / "chart3_root_causes.png", dpi=300)
    plt.close()

    # Chart 4: Variant / Configuration Prevalence
    default_reports = [r for r in reports if not r["chart_name"].endswith("__ha")]
    ha_reports = [r for r in reports if r["chart_name"].endswith("__ha")]

    variants, pcts, bar_colors = [], [], []
    if default_reports:
        def_pct = (sum(1 for r in default_reports if r.get("conflicts")) / len(default_reports)) * 100
        variants.append(f"Standard / Default\n(n = {len(default_reports)})")
        pcts.append(def_pct)
        bar_colors.append("#5B84B1")
    if ha_reports:
        ha_pct = (sum(1 for r in ha_reports if r.get("conflicts")) / len(ha_reports)) * 100
        variants.append(f"HA / Production Flags\n(n = {len(ha_reports)})")
        pcts.append(ha_pct)
        bar_colors.append("#FC766A")

    fig, ax = plt.subplots(figsize=(6.5, 4.5))
    if variants:
        bars = ax.bar(variants, pcts, color=bar_colors, width=0.45)
        ax.set_ylim(0, max(pcts + [10]) * 1.2)
        for bar, val in zip(bars, pcts):
            ax.text(bar.get_x() + bar.get_width() / 2, val + 1.0, f"{val:.2f}%", ha="center", fontweight="bold")
    ax.set_ylabel("Manifests with ≥1 Conflict (%)")
    ax.set_title("Conflict Prevalence by Configuration Profile")
    ax.grid(axis="y", linestyle="--", alpha=0.4)
    plt.tight_layout()
    plt.savefig(out_dir / "chart4_default_vs_ha.png", dpi=300)
    plt.close()

    # ---------------------------------------------------------
    # 3. GENERATE INTERACTIVE HTML REPORT & OPEN IN BROWSER
    # ---------------------------------------------------------
    html_report = out_dir / "report.html"
    generate_html_dashboard(summary, reports, html_report)

    report_uri = html_report.resolve().as_uri()
    print(f"[OK] Visuals & interactive report saved to: {html_report.resolve()}")

    if open_browser:
        if _is_docker():
            print(f"[INFO] Docker environment detected. Open this file in your host browser:\n       {report_uri}")
        else:
            webbrowser.open(report_uri)

    return html_report


def main():
    generate_visualizations(open_browser=True)


if __name__ == "__main__":
    main()