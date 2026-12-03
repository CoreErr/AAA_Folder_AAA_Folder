import sys
from pathlib import Path

# Add parent Project/ directory to Python path
ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from models import K8sResource
from parser import parse_manifest_file
from graph_builder import build_dependency_graph
from rules.service_deployment import check_service_deployment_conflicts


def test_clean_nginx_manifest():
    """Verifies 0 false positives on valid named ports in test-nginx.yaml."""
    manifest_path = ROOT_DIR / "setup_helm" / "rendered_manifests" / "test-nginx.yaml"
    resources = parse_manifest_file(manifest_path)
    graph = build_dependency_graph(resources)

    conflicts = check_service_deployment_conflicts(graph)
    assert len(conflicts) == 0, f"Expected 0 conflicts on valid test-nginx.yaml, got {conflicts}"
    print("[PASS] Clean baseline (test-nginx.yaml): 0 false positives on named ports (http/https).")


def test_dangling_service_selector():
    """Verifies detection when a Service selector matches no Deployment."""
    deployment = K8sResource(
        kind="Deployment",
        name="web-app",
        namespace="default",
        spec={
            "template": {
                "metadata": {"labels": {"app": "web-v1"}},
                "spec": {"containers": [{"name": "web", "ports": [{"containerPort": 8080}]}]}
            }
        }
    )
    broken_service = K8sResource(
        kind="Service",
        name="web-svc",
        namespace="default",
        spec={
            "selector": {"app": "web-v2"},  # Typo: does not match web-v1
            "ports": [{"port": 80, "targetPort": 8080}]
        }
    )

    graph = build_dependency_graph([deployment, broken_service])
    conflicts = check_service_deployment_conflicts(graph)

    assert len(conflicts) == 1, f"Expected 1 conflict, got {len(conflicts)}"
    assert conflicts[0].rule_id == "CR-SVC-DEP-001"
    assert conflicts[0].details["issue_type"] == "DANGLING_SELECTOR"
    print("[PASS] Dangling selector conflict detected properly.")


def test_target_port_mismatch():
    """Verifies detection when Service targetPort does not match containerPort."""
    deployment = K8sResource(
        kind="Deployment",
        name="api-app",
        namespace="default",
        spec={
            "template": {
                "metadata": {"labels": {"app": "api"}},
                "spec": {"containers": [{"name": "api", "ports": [{"containerPort": 8080}]}]}
            }
        }
    )
    mismatched_service = K8sResource(
        kind="Service",
        name="api-svc",
        namespace="default",
        spec={
            "selector": {"app": "api"},
            "ports": [{"port": 80, "targetPort": 9090}]  # Mismatch: container listens on 8080
        }
    )

    graph = build_dependency_graph([deployment, mismatched_service])
    conflicts = check_service_deployment_conflicts(graph)

    assert len(conflicts) == 1, f"Expected 1 conflict, got {len(conflicts)}"
    assert conflicts[0].rule_id == "CR-SVC-DEP-001"
    assert conflicts[0].details["issue_type"] == "TARGET_PORT_MISMATCH"
    assert conflicts[0].details["target_port"] == 9090
    print("[PASS] TargetPort mismatch conflict detected properly.")


if __name__ == "__main__":
    print("=== Testing rules/service_deployment.py ===\n")
    test_clean_nginx_manifest()
    test_dangling_service_selector()
    test_target_port_mismatch()
    print("\nAll Service-Deployment rule tests passed!")