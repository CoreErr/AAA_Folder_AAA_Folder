import sys
from pathlib import Path

# Add parent Project/ directory to Python path
ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from models import K8sResource
from parser import parse_manifest_file
from graph_builder import build_dependency_graph
from rules.workload_config import check_workload_config_conflicts


def test_clean_nginx_manifest():
    """Verifies 0 false positives on test-nginx.yaml (where test-nginx-tls Secret exists)."""
    manifest_path = ROOT_DIR / "setup_helm" / "rendered_manifests" / "test-nginx.yaml"
    resources = parse_manifest_file(manifest_path)
    graph = build_dependency_graph(resources)

    conflicts = check_workload_config_conflicts(graph)
    assert len(conflicts) == 0, f"Expected 0 conflicts on test-nginx.yaml, got {conflicts}"
    print("[PASS] Clean baseline (test-nginx.yaml): 0 false positives.")


def test_missing_envfrom_and_valuefrom():
    """Verifies detection of missing ConfigMaps and Secrets in envFrom and env.valueFrom."""
    deployment = K8sResource(
        kind="Deployment",
        name="backend-api",
        namespace="default",
        spec={
            "template": {
                "metadata": {"labels": {"app": "backend"}},
                "spec": {
                    "containers": [
                        {
                            "name": "api",
                            "envFrom": [
                                {"configMapRef": {"name": "missing-app-config"}},
                                {"secretRef": {"name": "missing-db-secret"}},
                            ],
                            "env": [
                                {
                                    "name": "API_KEY",
                                    "valueFrom": {
                                        "secretKeyRef": {"name": "missing-key-secret", "key": "token"}
                                    },
                                }
                            ],
                        }
                    ]
                },
            }
        },
    )

    graph = build_dependency_graph([deployment])
    conflicts = check_workload_config_conflicts(graph)

    assert len(conflicts) == 3, f"Expected 3 conflicts, got {len(conflicts)}"
    assert all(c.rule_id == "CR-WL-CFG-001" for c in conflicts)
    missing_names = {c.details["missing_name"] for c in conflicts}
    assert missing_names == {"missing-app-config", "missing-db-secret", "missing-key-secret"}
    print("[PASS] Missing envFrom and valueFrom ConfigMap/Secret references detected.")


def test_missing_volume_mount_and_optional_ignored():
    """Verifies missing volume ConfigMap/Secret detection while ignoring optional: true."""
    existing_cm = K8sResource(
        kind="ConfigMap",
        name="present-config",
        namespace="default",
        spec={},
    )
    deployment = K8sResource(
        kind="Deployment",
        name="worker",
        namespace="default",
        spec={
            "template": {
                "metadata": {"labels": {"app": "worker"}},
                "spec": {
                    "containers": [
                        {
                            "name": "worker",
                            "envFrom": [
                                {"configMapRef": {"name": "present-config"}},
                                {"secretRef": {"name": "optional-secret", "optional": True}},
                            ],
                        }
                    ],
                    "volumes": [
                        {"name": "tls-vol", "secret": {"secretName": "missing-tls-secret"}},
                        {"name": "opt-vol", "configMap": {"name": "optional-cm", "optional": True}},
                    ],
                },
            }
        },
    )

    graph = build_dependency_graph([existing_cm, deployment])
    conflicts = check_workload_config_conflicts(graph)

    assert len(conflicts) == 1, f"Expected 1 conflict, got {len(conflicts)}"
    assert conflicts[0].details["missing_name"] == "missing-tls-secret"
    assert conflicts[0].details["issue_type"] == "MISSING_SECRET"
    print("[PASS] Missing volume Secret detected and optional=True references safely ignored.")


if __name__ == "__main__":
    print("=== Testing rules/workload_config.py ===\n")
    test_clean_nginx_manifest()
    test_missing_envfrom_and_valuefrom()
    test_missing_volume_mount_and_optional_ignored()
    print("\nAll Workload-Config rule tests passed!")