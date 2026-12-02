import sys
from pathlib import Path

# Add parent Project/ directory to Python path
ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from parser import parse_manifest_file
from graph_builder import build_dependency_graph


def test_build_nginx_dependency_graph():
    manifest_path = ROOT_DIR / "setup_helm" / "rendered_manifests" / "test-nginx.yaml"
    print(f"=== Testing graph_builder.py on {manifest_path.name} ===\n")

    # Step 1: Parse resources
    resources = parse_manifest_file(manifest_path)

    # Step 2: Build NetworkX dependency graph
    graph = build_dependency_graph(resources)

    print(f"Total Nodes: {graph.number_of_nodes()}")
    print(f"Total Edges: {graph.number_of_edges()}\n")

    print("Directed Relationships Found:")
    for source, target, data in graph.edges(data=True):
        print(f"  {source}  --[{data.get('relation')}]-->  {target}")

    # Verify expected nodes and edges from test-nginx.yaml
    deployment_uid = "Deployment/default/test-nginx"
    hpa_uid = "HorizontalPodAutoscaler/default/test-nginx"
    pdb_uid = "PodDisruptionBudget/default/test-nginx"
    svc_uid = "Service/default/test-nginx"
    netpol_uid = "NetworkPolicy/default/test-nginx"

    assert graph.number_of_nodes() == 7, f"Expected 7 nodes, got {graph.number_of_nodes()}"

    # Check the 4 expected edges targeting Deployment/default/test-nginx
    assert graph.has_edge(hpa_uid, deployment_uid), "Missing HPA -> Deployment edge"
    assert graph[hpa_uid][deployment_uid]["relation"] == "scales"

    assert graph.has_edge(pdb_uid, deployment_uid), "Missing PDB -> Deployment edge"
    assert graph[pdb_uid][deployment_uid]["relation"] == "protects"

    assert graph.has_edge(svc_uid, deployment_uid), "Missing Service -> Deployment edge"
    assert graph[svc_uid][deployment_uid]["relation"] == "selects"

    assert graph.has_edge(netpol_uid, deployment_uid), "Missing NetworkPolicy -> Deployment edge"
    assert graph[netpol_uid][deployment_uid]["relation"] == "isolates"

    # Verify neighbor lookup (how our rules will find HPA + PDB on the same Deployment)
    incoming_nodes = list(graph.predecessors(deployment_uid))
    print(f"\nIncoming neighbors pointing to {deployment_uid}:")
    for neighbor in incoming_nodes:
        print(f"  - {neighbor}")

    assert hpa_uid in incoming_nodes and pdb_uid in incoming_nodes
    print("\n[PASS] Dependency graph and all 4 cross-resource relationships verified!")


if __name__ == "__main__":
    test_build_nginx_dependency_graph()