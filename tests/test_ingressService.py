import sys
from pathlib import Path

# Add parent Project/ directory to Python path
ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from models import K8sResource
from graph_builder import build_dependency_graph
from rules.ingress_service import check_ingress_service_conflicts


def test_valid_ingress_routing():
    """Verifies 0 false positives when Ingress routes to existing Services on valid ports."""
    web_svc = K8sResource(
        kind="Service",
        name="web-svc",
        namespace="default",
        spec={
            "ports": [
                {"name": "http", "port": 80, "targetPort": 8080},
                {"name": "metrics", "port": 9090, "targetPort": 9090},
            ]
        },
    )
    fallback_svc = K8sResource(
        kind="Service",
        name="default-backend-svc",
        namespace="default",
        spec={
            "ports": [{"port": 8080, "targetPort": 8080}]
        },
    )
    ingress = K8sResource(
        kind="Ingress",
        name="main-ingress",
        namespace="default",
        spec={
            "defaultBackend": {
                "service": {"name": "default-backend-svc", "port": {"number": 8080}}
            },
            "rules": [
                {
                    "host": "example.com",
                    "http": {
                        "paths": [
                            {
                                "path": "/",
                                "backend": {
                                    "service": {"name": "web-svc", "port": {"name": "http"}}
                                },
                            },
                            {
                                "path": "/metrics",
                                "backend": {
                                    "service": {"name": "web-svc", "port": {"number": 9090}}
                                },
                            },
                        ]
                    },
                }
            ],
        },
    )

    graph = build_dependency_graph([web_svc, fallback_svc, ingress])
    conflicts = check_ingress_service_conflicts(graph)

    assert len(conflicts) == 0, f"Expected 0 conflicts for valid Ingress routing, got {conflicts}"
    print("[PASS] Valid Ingress routing (numeric, named, and defaultBackend): 0 false positives.")


def test_missing_backend_service():
    """Verifies detection of missing backend Services across rules and defaultBackend."""
    ingress = K8sResource(
        kind="Ingress",
        name="broken-ingress",
        namespace="prod",
        spec={
            "defaultBackend": {
                "service": {"name": "missing-fallback-svc", "port": {"number": 80}}
            },
            "rules": [
                {
                    "host": "api.example.com",
                    "http": {
                        "paths": [
                            {
                                "path": "/v1",
                                "backend": {
                                    "service": {"name": "missing-api-svc", "port": {"number": 8080}}
                                },
                            }
                        ]
                    },
                }
            ],
        },
    )

    graph = build_dependency_graph([ingress])
    conflicts = check_ingress_service_conflicts(graph)

    assert len(conflicts) == 2, f"Expected 2 conflicts, got {len(conflicts)}"
    assert all(c.rule_id == "CR-ING-SVC-001" for c in conflicts)
    assert all(c.severity == "HIGH" for c in conflicts)
    assert all(c.details["issue_type"] == "MISSING_BACKEND_SERVICE" for c in conflicts)
    missing_svcs = {c.details["missing_service"] for c in conflicts}
    assert missing_svcs == {"missing-fallback-svc", "missing-api-svc"}
    print("[PASS] Missing backend Services detected via graph traversal.")


def test_backend_port_mismatch_and_legacy_schema():
    """Verifies numeric/named port mismatches and legacy v1beta1 Ingress backend parsing."""
    api_svc = K8sResource(
        kind="Service",
        name="api-svc",
        namespace="default",
        spec={
            "ports": [{"name": "http", "port": 80, "targetPort": 8000}]
        },
    )
    ingress = K8sResource(
        kind="Ingress",
        name="port-mismatch-ingress",
        namespace="default",
        spec={
            "rules": [
                {
                    "host": "app.example.com",
                    "http": {
                        "paths": [
                            {
                                "path": "/wrong-num",
                                "backend": {
                                    "service": {"name": "api-svc", "port": {"number": 8080}}
                                },
                            },
                            {
                                "path": "/wrong-name",
                                "backend": {
                                    "service": {"name": "api-svc", "port": {"name": "grpc"}}
                                },
                            },
                            {
                                "path": "/legacy-wrong",
                                "backend": {
                                    "serviceName": "api-svc",
                                    "servicePort": 9000,
                                },
                            },
                        ]
                    },
                }
            ]
        },
    )

    graph = build_dependency_graph([api_svc, ingress])
    conflicts = check_ingress_service_conflicts(graph)

    assert len(conflicts) == 3, f"Expected 3 port mismatch conflicts, got {len(conflicts)}"
    assert all(c.details["issue_type"] == "BACKEND_PORT_MISMATCH" for c in conflicts)
    requested_ports = {c.details["requested_port"] for c in conflicts}
    assert requested_ports == {8080, "grpc", 9000}
    print("[PASS] Backend port mismatches (numeric, named, and legacy v1beta1) detected.")


def test_namespace_isolation():
    """Verifies an Ingress cannot route to a Service in a different namespace."""
    other_ns_svc = K8sResource(
        kind="Service",
        name="shared-svc",
        namespace="staging",
        spec={"ports": [{"port": 80, "targetPort": 8080}]},
    )
    ingress = K8sResource(
        kind="Ingress",
        name="prod-ingress",
        namespace="production",
        spec={
            "rules": [
                {
                    "host": "prod.example.com",
                    "http": {
                        "paths": [
                            {
                                "path": "/",
                                "backend": {
                                    "service": {"name": "shared-svc", "port": {"number": 80}}
                                },
                            }
                        ]
                    },
                }
            ]
        },
    )

    graph = build_dependency_graph([other_ns_svc, ingress])
    conflicts = check_ingress_service_conflicts(graph)

    assert len(conflicts) == 1, f"Expected 1 cross-namespace conflict, got {len(conflicts)}"
    assert conflicts[0].details["issue_type"] == "MISSING_BACKEND_SERVICE"
    print("[PASS] Cross-namespace Ingress-to-Service isolation enforced.")


if __name__ == "__main__":
    print("=== Testing rules/ingress_service.py ===\n")
    test_valid_ingress_routing()
    test_missing_backend_service()
    test_backend_port_mismatch_and_legacy_schema()
    test_namespace_isolation()
    print("\nAll Ingress-Service rule tests passed!")