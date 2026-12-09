import sys
from pathlib import Path
from visualize import visualize_single_manifest
from visualize_all_manifests import generate_visualizations

import json
from collections import Counter
from pathlib import Path
from typing import List

from parser import parse_manifest_file
from graph_builder import build_dependency_graph
from rules.hpa_pdb import check_hpa_pdb_conflicts
from rules.service_deployment import check_service_deployment_conflicts
from rules.ingress_service import check_ingress_service_conflicts
from rules.workload_config import check_workload_config_conflicts
from models import AnalysisReport

import importlib
import subprocess

REQUIRED_LIBS = {"yaml": "PyYAML", "networkx": "networkx", "matplotlib": "matplotlib"}

for module_name, pip_name in REQUIRED_LIBS.items():
    try:
        importlib.import_module(module_name)
    except ImportError:
        print(f"[SETUP] Installing missing dependency: {pip_name}...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", pip_name])

def analyze_rendered_chart(yaml_file_path: Path) -> AnalysisReport:
    """
    Runs the complete static analysis pipeline on a single rendered Helm YAML file.
    """
    print(f"Analyzing: {yaml_file_path.name}")

    # STEP 1: Parse the rendered multi-document YAML into K8sResource objects
    resources = parse_manifest_file(yaml_file_path)

    # STEP 2: Build the NetworkX relational dependency graph
    graph = build_dependency_graph(resources)

    # STEP 3: Run all deterministic cross-resource constraint rules
    conflicts = []
    conflicts.extend(check_hpa_pdb_conflicts(graph))
    conflicts.extend(check_service_deployment_conflicts(graph))
    conflicts.extend(check_ingress_service_conflicts(graph))
    conflicts.extend(check_workload_config_conflicts(graph))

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
    # 1. Default to 'setup_helm/single_manifest' for end-users, or accept a custom folder via CLI
    rendered_dir = (
        Path(sys.argv[1])
        if len(sys.argv) > 1
        else Path("setup_helm/single_manifest")
    )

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

    # Count frequency of each rule_id and severity across the dataset
    conflicts_by_rule = Counter(
        c.rule_id for r in all_reports for c in r.conflicts
    )
    conflicts_by_severity = Counter(
        c.severity for r in all_reports for c in r.conflicts
    )

    output_payload = {
        "summary": {
            "total_charts_analyzed": len(all_reports),
            "charts_with_conflicts": len(charts_with_conflicts),
            "conflict_prevalence_pct": round(
                (len(charts_with_conflicts) / len(all_reports)) * 100, 2
            ) if all_reports else 0.0,
            "total_conflicts_detected": total_conflicts,
            "average_crci_score": avg_crci,
            "conflicts_by_rule": dict(conflicts_by_rule),
            "conflicts_by_severity": dict(conflicts_by_severity)
        },
        "reports": [r.to_dict() for r in all_reports]
    }

    output_dir = Path("output")
    output_dir.mkdir(parents=True, exist_ok=True)

    output_path = output_dir / "evaluation_results.json"
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(output_payload, f, indent=2)

    print(f"\nAnalysis complete. Exported results to {output_path.resolve()}")

    if not all_reports:
        return

    if len(all_reports) == 1:
        visualize_single_manifest(
            results_file=output_path,
            yaml_file=yaml_files[0],
            output_html=output_dir / "manifest_report.html",
            open_browser=True,
        )
    else:
        generate_visualizations(
            results_file=output_path,
            output_dir=output_dir / "presentation_assets",
            open_browser=True,
        )

if __name__ == "__main__":
    main()