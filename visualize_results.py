import csv
import json
from collections import Counter
from pathlib import Path
import matplotlib.pyplot as plt


def main():
    results_path = Path("evaluation_results.json")
    if not results_path.exists():
        print("Error: evaluation_results.json not found.")
        return

    with open(results_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    summary = data["summary"]
    reports = data["reports"]

    out_dir = Path("presentation_assets")
    out_dir.mkdir(exist_ok=True)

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
                base, variant = name, "Default"

            c_count = len(r["conflicts"])
            writer.writerow([
                name, base, variant,
                r["total_resources"], r["total_relationships"],
                c_count, 1 if c_count > 0 else 0, r["crci_score"]
            ])

    conflicts_csv = out_dir / "conflicts_detailed.csv"
    with open(conflicts_csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([
            "chart_name", "variant", "rule_id", "category",
            "severity", "issue_type", "source_resource", "target_resource"
        ])
        for r in reports:
            variant = "HA" if r["chart_name"].endswith("__ha") else "Default"
            for c in r["conflicts"]:
                writer.writerow([
                    r["chart_name"], variant, c["rule_id"], c["category"],
                    c["severity"], c.get("details", {}).get("issue_type", ""),
                    c["source_resource"], c["target_resource"]
                ])

    print(f"[OK] Exported flat CSVs to {out_dir}/")

    # ---------------------------------------------------------
    # 2. GENERATE PRESENTATION CHARTS (300 DPI PNGs)
    # ---------------------------------------------------------
    plt.rcParams.update({"font.size": 11, "axes.titlesize": 13, "axes.titleweight": "bold"})

    # Chart 1: Dataset Evaluation Funnel
    fig, ax = plt.subplots(figsize=(8, 4.5))
    stages = [
        "Artifact Hub\nQueried",
        "Archives\nDownloaded",
        "Usable Manifests\nRendered",
        "Manifests with\nConflicts"
    ]
    counts = [500, 414, summary["total_charts_analyzed"], summary["charts_with_conflicts"]]
    colors = ["#4A6FE3", "#5C8AE6", "#2E9E7B", "#D9534F"]
    bars = ax.bar(stages, counts, color=colors, width=0.55)
    ax.set_ylabel("Number of Charts / Manifests")
    ax.set_title("Empirical Evaluation Dataset Funnel")
    ax.set_ylim(0, 570)
    ax.grid(axis="y", linestyle="--", alpha=0.4)
    for bar, val in zip(bars, counts):
        ax.text(bar.get_x() + bar.get_width() / 2, val + 12, f"{val}", ha="center", fontweight="bold")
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
    sorted_rules = sorted(summary["conflicts_by_rule"].items(), key=lambda x: x[1], reverse=True)
    labels = [rule_map.get(k, k) for k, _ in sorted_rules]
    values = [v for _, v in sorted_rules]
    bars = ax.bar(labels, values, color=["#2B5C8F", "#3B7EA1", "#E69F00", "#D55E00"], width=0.5)
    ax.set_ylabel("Total Conflicts Detected")
    ax.set_title("Cross-Resource Conflicts by Rule Category (N = 221)")
    ax.set_ylim(0, max(values) + 20)
    ax.grid(axis="y", linestyle="--", alpha=0.4)
    for bar, val in zip(bars, values):
        pct = (val / summary["total_conflicts_detected"]) * 100
        ax.text(bar.get_x() + bar.get_width() / 2, val + 3, f"{val} ({pct:.1f}%)", ha="center", fontweight="bold")
    plt.tight_layout()
    plt.savefig(out_dir / "chart2_conflicts_by_rule.png", dpi=300)
    plt.close()

    # Chart 3: Root-Cause Subtype Breakdown
    subtypes = Counter(
        c.get("details", {}).get("issue_type", "OTHER")
        for r in reports for c in r["conflicts"]
    )
    fig, ax = plt.subplots(figsize=(8.5, 4.5))
    sub_items = subtypes.most_common()
    sub_labels = [k.replace("_", " ").title() for k, _ in sub_items]
    sub_vals = [v for _, v in sub_items]
    bars = ax.barh(sub_labels[::-1], sub_vals[::-1], color="#386CB0", height=0.55)
    ax.set_xlabel("Number of Occurrences")
    ax.set_title("Granular Root-Cause Breakdown of Detected Conflicts")
    ax.set_xlim(0, max(sub_vals) + 18)
    ax.grid(axis="x", linestyle="--", alpha=0.4)
    for bar, val in zip(bars, sub_vals[::-1]):
        ax.text(val + 2, bar.get_y() + bar.get_height() / 2, f"{val}", va="center", fontweight="bold")
    plt.tight_layout()
    plt.savefig(out_dir / "chart3_root_causes.png", dpi=300)
    plt.close()

    # Chart 4: Default vs. HA Variant Prevalence
    default_reports = [r for r in reports if not r["chart_name"].endswith("__ha")]
    ha_reports = [r for r in reports if r["chart_name"].endswith("__ha")]

    def_pct = (sum(1 for r in default_reports if r["conflicts"]) / len(default_reports)) * 100
    ha_pct = (sum(1 for r in ha_reports if r["conflicts"]) / len(ha_reports)) * 100

    fig, ax = plt.subplots(figsize=(6.5, 4.5))
    variants = [f"Default Values\n(n = {len(default_reports)})", f"HA / Production Flags\n(n = {len(ha_reports)})"]
    pcts = [def_pct, ha_pct]
    bars = ax.bar(variants, pcts, color=["#5B84B1", "#FC766A"], width=0.45)
    ax.set_ylabel("Manifests with ≥1 Conflict (%)")
    ax.set_title("Conflict Prevalence: Default vs. HA Configuration")
    ax.set_ylim(0, max(pcts) + 8)
    ax.grid(axis="y", linestyle="--", alpha=0.4)
    for bar, val in zip(bars, pcts):
        ax.text(bar.get_x() + bar.get_width() / 2, val + 0.8, f"{val:.2f}%", ha="center", fontweight="bold")
    plt.tight_layout()
    plt.savefig(out_dir / "chart4_default_vs_ha.png", dpi=300)
    plt.close()

    print(f"[OK] Saved 4 presentation charts to {out_dir}/")


if __name__ == "__main__":
    main()