import sys
from pathlib import Path

# Add parent Project/ directory to Python path
ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from models import K8sResource
from graph_builder import build_dependency_graph
from rules.hpa_pdb import check_hpa_pdb_conflicts


def test_valid_hpa_pdb_configuration():
    """Verifies 0 false positives when HPA minReplicas leaves room for PDB disruptions."""
    deployment = K8sResource(
        kind="Deployment",
        name="web-app",
        namespace="default",
        spec={
            "template": {
                "metadata": {"labels": {"app": "web"}},
                "spec": {"containers": [{"name": "nginx", "image": "nginx:1.25"}]},
            }
        },
    )
    hpa = K8sResource(
        kind="HorizontalPodAutoscaler",
        name="web-hpa",
        namespace="default",
        spec={
            "scaleTargetRef": {"kind": "Deployment", "name": "web-app"},
            "minReplicas": 3,
            "maxReplicas": 10,
        },
    )
    pdb = K8sResource(
        kind="PodDisruptionBudget",
        name="web-pdb",
        namespace="default",
        spec={
            "selector": {"matchLabels": {"app": "web"}},
            "minAvailable": 2,
        },
    )

    graph = build_dependency_graph([deployment, hpa, pdb])
    conflicts = check_hpa_pdb_conflicts(graph)

    assert len(conflicts) == 0, f"Expected 0 conflicts for valid HPA-PDB config, got {conflicts}"
    print("[PASS] Valid HPA-PDB configuration (minReplicas=3, minAvailable=2): 0 false positives.")


def test_high_severity_impossible_constraint():
    """Verifies HIGH severity conflict when HPA minReplicas (default 1) < PDB minAvailable."""
    deployment = K8sResource(
        kind="Deployment",
        name="payment-api",
        namespace="prod",
        spec={
            "template": {
                "metadata": {"labels": {"app": "payment"}},
                "spec": {"containers": [{"name": "api", "image": "api:v1"}]},
            }
        },
    )
    # Omit minReplicas to verify Kubernetes default of 1 is applied
    hpa = K8sResource(
        kind="HorizontalPodAutoscaler",
        name="payment-hpa",
        namespace="prod",
        spec={
            "scaleTargetRef": {"kind": "Deployment", "name": "payment-api"},
            "maxReplicas": 5,
        },
    )
    pdb = K8sResource(
        kind="PodDisruptionBudget",
        name="payment-pdb",
        namespace="prod",
        spec={
            "selector": {"matchLabels": {"app": "payment"}},
            "minAvailable": 2,
        },
    )

    graph = build_dependency_graph([deployment, hpa, pdb])
    conflicts = check_hpa_pdb_conflicts(graph)

    assert len(conflicts) == 1, f"Expected 1 HIGH conflict, got {len(conflicts)}"
    assert conflicts[0].rule_id == "CR-HPA-PDB-001"
    assert conflicts[0].severity == "HIGH"
    assert conflicts[0].details["hpa_minReplicas"] == 1
    assert conflicts[0].details["effective_required_pods"] == 2
    print("[PASS] HIGH severity conflict detected when default minReplicas=1 < minAvailable=2.")


def test_medium_severity_zero_disruption_deadlock():
    """Verifies MEDIUM severity node-drain deadlock for minReplicas == minAvailable and maxUnavailable=0."""
    statefulset = K8sResource(
        kind="StatefulSet",
        name="redis-cluster",
        namespace="default",
        spec={
            "template": {
                "metadata": {"labels": {"app": "redis"}},
                "spec": {"containers": [{"name": "redis", "image": "redis:7"}]},
            }
        },
    )
    hpa = K8sResource(
        kind="HorizontalPodAutoscaler",
        name="redis-hpa",
        namespace="default",
        spec={
            "scaleTargetRef": {"kind": "StatefulSet", "name": "redis-cluster"},
            "minReplicas": 2,
            "maxReplicas": 6,
        },
    )
    pdb_equal = K8sResource(
        kind="PodDisruptionBudget",
        name="redis-pdb-min",
        namespace="default",
        spec={
            "selector": {"matchLabels": {"app": "redis"}},
            "minAvailable": 2,
        },
    )
    pdb_zero_unavail = K8sResource(
        kind="PodDisruptionBudget",
        name="redis-pdb-unavail",
        namespace="default",
        spec={
            "selector": {"matchLabels": {"app": "redis"}},
            "maxUnavailable": 0,
        },
    )

    graph = build_dependency_graph([statefulset, hpa, pdb_equal, pdb_zero_unavail])
    conflicts = check_hpa_pdb_conflicts(graph)

    assert len(conflicts) == 2, f"Expected 2 MEDIUM conflicts, got {len(conflicts)}"
    assert all(c.severity == "MEDIUM" for c in conflicts)
    print("[PASS] MEDIUM severity drain-block conflicts detected for equal minAvailable and maxUnavailable=0.")


def test_percentage_pdb_rounding_semantics():
    """Verifies Kubernetes ceil/floor percentage rounding for PDB pod counts."""
    deployment = K8sResource(
        kind="Deployment",
        name="worker-pool",
        namespace="default",
        spec={
            "template": {
                "metadata": {"labels": {"app": "worker"}},
                "spec": {"containers": [{"name": "worker", "image": "worker:1.0"}]},
            }
        },
    )
    hpa = K8sResource(
        kind="HorizontalPodAutoscaler",
        name="worker-hpa",
        namespace="default",
        spec={
            "scaleTargetRef": {"kind": "Deployment", "name": "worker-pool"},
            "minReplicas": 1,
            "maxReplicas": 4,
        },
    )
    # 50% of 1 replica -> ceil(0.5) = 1 required pod == minReplicas (MEDIUM)
    pdb_pct_min = K8sResource(
        kind="PodDisruptionBudget",
        name="worker-pdb-pct-min",
        namespace="default",
        spec={
            "selector": {"matchLabels": {"app": "worker"}},
            "minAvailable": "50%",
        },
    )
    # 50% of 1 replica -> floor(0.5) = 0 allowed unavailable (MEDIUM)
    pdb_pct_max = K8sResource(
        kind="PodDisruptionBudget",
        name="worker-pdb-pct-max",
        namespace="default",
        spec={
            "selector": {"matchLabels": {"app": "worker"}},
            "maxUnavailable": "50%",
        },
    )

    graph = build_dependency_graph([deployment, hpa, pdb_pct_min, pdb_pct_max])
    conflicts = check_hpa_pdb_conflicts(graph)

    assert len(conflicts) == 2, f"Expected 2 percentage-rounding conflicts, got {len(conflicts)}"
    assert all(c.severity == "MEDIUM" for c in conflicts)
    print("[PASS] Kubernetes PDB percentage rounding (ceil/floor) verified.")


if __name__ == "__main__":
    print("=== Testing rules/hpa_pdb.py ===\n")
    test_valid_hpa_pdb_configuration()
    test_high_severity_impossible_constraint()
    test_medium_severity_zero_disruption_deadlock()
    test_percentage_pdb_rounding_semantics()
    print("\nAll HPA-PDB rule tests passed!")