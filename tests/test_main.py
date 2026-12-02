import sys
import json
from pathlib import Path

# Add parent Project/ directory to Python path
ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from main import analyze_rendered_chart, main


def test_end_to_end_main():
    manifest_path = ROOT_DIR / "setup_helm" / "rendered_manifests" / "test-nginx.yaml"
    print("=== Testing End-to-End Pipeline (main.py) ===\n")

    # 1. Test single-chart analysis function directly
    report = analyze_rendered_chart(manifest_path)

    assert report.chart_name == "test-nginx"
    assert report.total_resources == 7, f"Expected 7 resources, got {report.total_resources}"
    assert report.total_relationships == 4, f"Expected 4 relationships, got {report.total_relationships}"
    assert len(report.conflicts) == 1, f"Expected 1 conflict, got {len(report.conflicts)}"

    conflict = report.conflicts[0]
    assert conflict.rule_id == "CR-HPA-PDB-001"
    assert conflict.severity == "HIGH"
    assert conflict.details["hpa_minReplicas"] == 1
    assert conflict.details["pdb_minAvailable"] == 2

    # HIGH severity = 3.0 weight; (3.0 / 4 edges) * 10 = 7.5
    assert report.crci_score == 7.5, f"Expected CRCI score 7.5, got {report.crci_score}"
    print("\n[PASS] analyze_rendered_chart() verified on test-nginx.yaml!")

    # 2. Test full main() batch execution and evaluation_results.json generation
    main()

    output_json_path = ROOT_DIR / "evaluation_results.json"
    assert output_json_path.exists(), "evaluation_results.json was not created!"

    with open(output_json_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    assert data["summary"]["total_charts_analyzed"] >= 1
    assert data["summary"]["charts_with_conflicts"] >= 1
    assert data["summary"]["total_conflicts_detected"] >= 1

    print("\n[PASS] Full main() pipeline and evaluation_results.json verified!")
    print("\nGenerated Summary:")
    print(json.dumps(data["summary"], indent=2))


if __name__ == "__main__":
    test_end_to_end_main()