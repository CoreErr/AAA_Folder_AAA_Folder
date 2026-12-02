import sys
import json
from pathlib import Path

# Add the parent Project/ directory to Python's import path so we can import models.py
ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from models import K8sResource, Conflict, AnalysisReport


def test_models_with_nginx_data():
    print("=== Testing models.py using real values from test-nginx.yaml ===\n")

    # 1. Test K8sResource creation (mirroring the 3 key resources in test-nginx.yaml)
    deployment = K8sResource(
        kind="Deployment",
        name="test-nginx",
        namespace="default",
        labels={
            "app.kubernetes.io/instance": "test-nginx",
            "app.kubernetes.io/name": "nginx"
        },
        spec={"selector": {"matchLabels": {"app.kubernetes.io/name": "nginx"}}}
    )

    hpa = K8sResource(
        kind="HorizontalPodAutoscaler",
        name="test-nginx",
        namespace="default",
        spec={
            "scaleTargetRef": {"kind": "Deployment", "name": "test-nginx"},
            "minReplicas": 1,
            "maxReplicas": 5
        }
    )

    pdb = K8sResource(
        kind="PodDisruptionBudget",
        name="test-nginx",
        namespace="default",
        spec={
            "minAvailable": 2,
            "selector": {"matchLabels": {"app.kubernetes.io/name": "nginx"}}
        }
    )

    # Verify unique graph node IDs (.uid property)
    assert deployment.uid == "Deployment/default/test-nginx"
    assert hpa.uid == "HorizontalPodAutoscaler/default/test-nginx"
    assert pdb.uid == "PodDisruptionBudget/default/test-nginx"
    print(f"[PASS] Resource UIDs generated cleanly:")
    print(f"       - {deployment.uid}")
    print(f"       - {hpa.uid}")
    print(f"       - {pdb.uid}\n")

    # 2. Test Conflict object creation
    conflict = Conflict(
        rule_id="CR-HPA-PDB-001",
        category="Replica-Availability Conflict",
        severity="HIGH",
        source_resource=hpa.uid,
        target_resource=pdb.uid,
        affected_workload=deployment.uid,
        description="HPA allows scaling down to 1 replica while PDB requires at least 2 available pods.",
        details={
            "hpa_minReplicas": hpa.spec["minReplicas"],
            "pdb_minAvailable": pdb.spec["minAvailable"]
        }
    )
    assert conflict.details["hpa_minReplicas"] == 1
    assert conflict.details["pdb_minAvailable"] == 2
    print("[PASS] Conflict object initialized properly.\n")

    # 3. Test AnalysisReport & CRCI calculation
    # In test-nginx.yaml, there are 6 resources total (NetworkPolicy, PDB, ServiceAccount,
    # Secret, Service, Deployment, HPA -> 7 resources) and ~5 relationship edges.
    report = AnalysisReport(
        chart_name="test-nginx",
        total_resources=7,
        total_relationships=5,
        conflicts=[conflict]
    )

    score = report.calculate_crci()
    # HIGH severity = 3.0 weight; (3.0 / 5 edges) * 10 = 6.0
    assert score == 6.0, f"Expected CRCI 6.0, got {score}"
    print(f"[PASS] CRCI Calculation verified: {score}\n")

    # 4. Test JSON export via .to_dict()
    report_json = json.dumps(report.to_dict(), indent=2)
    print("[PASS] JSON Serialization Output:\n")
    print(report_json)


if __name__ == "__main__":
    test_models_with_nginx_data()