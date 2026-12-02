import json
from pathlib import Path
from typing import List

from parser import parse_manifest_file
from graph_builder import build_dependency_graph
from rules.hpa_pdb import check_hpa_pdb_conflicts
from models import AnalysisReport


def analyze_rendered_chart(yaml_file_path: Path) -> AnalysisReport:
    """
    Runs the complete static analysis pipeline on a single rendered Helm YAML file.
    """
    print(f"Analyzing: {yaml_file_path.name}")

    # STEP 1: Parse the rendered multi-document YAML into K8sResource objects
    resources = parse_manifest_file(yaml_file_path)

    # STEP 2: Build the NetworkX relational dependency graph
    graph = build_dependency_graph(resources)

    # STEP 3: Run deterministic cross-resource constraint rules
    conflicts = []
    conflicts.extend(check_hpa_pdb_conflicts(graph))

    # STEP 4: Build report and calculate Cross-Resource Conflict Index (CRCI)
    report = AnalysisReport(
        chart_name=yaml_file_path.stem,
        total_resources=len(resources),
        total_relationships=graph.number_of_edges(),
        conflicts=conflicts
    )
    report.calculate_crci()

    print(
        f"  -> Resources: {report.total_resources} | "
        f"Relationships: {report.total_relationships} | "
        f"Conflicts: {len(report.conflicts)} | "
        f"CRCI Score: {report.crci_score}"
    )
    return report


def main():
    rendered_dir = Path("setup_helm/rendered_manifests")

    if not rendered_dir.exists():
        print(f"Error: Directory not found: {rendered_dir}")
        return

    yaml_files = sorted(rendered_dir.glob("*.yaml"))
    if not yaml_files:
        print(f"No .yaml files found in {rendered_dir}")
        return

    print(f"Found {len(yaml_files)} rendered manifest(s) to analyze.\n")

    all_reports: List[AnalysisReport] = []
    for yaml_file in yaml_files:
        try:
            report = analyze_rendered_chart(yaml_file)
            all_reports.append(report)
        except Exception as e:
            print(f"  -> [ERROR] Failed to analyze {yaml_file.name}: {e}")

    # STEP 5: Compile aggregate empirical statistics & export JSON
    charts_with_conflicts = [r for r in all_reports if len(r.conflicts) > 0]
    total_conflicts = sum(len(r.conflicts) for r in all_reports)
    avg_crci = (
        round(sum(r.crci_score for r in all_reports) / len(all_reports), 2)
        if all_reports else 0.0
    )

    output_payload = {
        "summary": {
            "total_charts_analyzed": len(all_reports),
            "charts_with_conflicts": len(charts_with_conflicts),
            "conflict_prevalence_pct": round(
                (len(charts_with_conflicts) / len(all_reports)) * 100, 2
            ) if all_reports else 0.0,
            "total_conflicts_detected": total_conflicts,
            "average_crci_score": avg_crci
        },
        "reports": [r.to_dict() for r in all_reports]
    }

    output_path = Path("evaluation_results.json")
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(output_payload, f, indent=2)

    print(f"\nAnalysis complete. Exported results to {output_path.resolve()}")


if __name__ == "__main__":
    main()