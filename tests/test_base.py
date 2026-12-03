import sys
from pathlib import Path
from typing import List
import networkx as nx

# Add parent Project/ directory to Python path
ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from models import K8sResource, Conflict
from rules.base import BaseRule


class DummyRule(BaseRule):
    """Minimal concrete subclass used to test BaseRule helper methods."""
    rule_id = "CR-TEST-001"
    category = "Test Constraint Category"
    default_severity = "HIGH"

    def evaluate(self, graph: nx.DiGraph) -> List[Conflict]:
        return []


def test_base_rule_helpers():
    print("=== Testing rules/base.py (BaseRule) ===\n")

    # 1. Verify BaseRule cannot be instantiated directly without evaluate()
    try:
        BaseRule()
        assert False, "BaseRule should not be instantiable directly"
    except TypeError:
        print("[PASS] BaseRule enforces abstract evaluate() method.")

    rule = DummyRule()

    # 2. Build a small NetworkX dependency graph with 3 connected resources
    deployment = K8sResource(kind="Deployment", name="web", namespace="default")
    service = K8sResource(kind="Service", name="web-svc", namespace="default")
    hpa = K8sResource(kind="HorizontalPodAutoscaler", name="web-hpa", namespace="default")

    graph = nx.DiGraph()
    for res in (deployment, service, hpa):
        graph.add_node(res.uid, resource=res, kind=res.kind, namespace=res.namespace)

    graph.add_edge(service.uid, deployment.uid, relation="selects")
    graph.add_edge(hpa.uid, deployment.uid, relation="scales")

    # 3. Test get_resources() (all, single kind string, and set of kinds)
    all_res = rule.get_resources(graph)
    assert len(all_res) == 3

    services = rule.get_resources(graph, "Service")
    assert len(services) == 1 and services[0].uid == service.uid

    workloads = rule.get_resources(graph, {"Deployment", "StatefulSet"})
    assert len(workloads) == 1 and workloads[0].uid == deployment.uid
    print("[PASS] get_resources() filtering verified.")

    # 4. Test get_incoming() (with and without relation filter, plus missing node)
    incoming_all = rule.get_incoming(graph, deployment.uid)
    assert len(incoming_all) == 2

    incoming_selects = rule.get_incoming(graph, deployment.uid, relation="selects")
    assert len(incoming_selects) == 1 and incoming_selects[0].uid == service.uid

    assert rule.get_incoming(graph, "Deployment/default/non-existent") == []
    print("[PASS] get_incoming() traversal and filtering verified.")

    # 5. Test get_outgoing()
    outgoing_targets = rule.get_outgoing(graph, service.uid, relation="selects")
    assert len(outgoing_targets) == 1 and outgoing_targets[0].uid == deployment.uid

    assert rule.get_outgoing(graph, service.uid, relation="routes") == []
    print("[PASS] get_outgoing() traversal and filtering verified.")

    # 6. Test create_conflict() factory
    conflict = rule.create_conflict(
        source_resource=service.uid,
        target_resource=deployment.uid,
        affected_workload=deployment.uid,
        description="Test conflict description.",
        details={"port": 8080}
    )

    assert conflict.rule_id == "CR-TEST-001"
    assert conflict.category == "Test Constraint Category"
    assert conflict.severity == "HIGH"
    assert conflict.details["port"] == 8080
    print("[PASS] create_conflict() factory verified.")

    print("\nAll BaseRule tests passed successfully!")


if __name__ == "__main__":
    test_base_rule_helpers()