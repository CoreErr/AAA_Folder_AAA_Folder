import sys
from pathlib import Path

# Add parent Project/ directory to Python path
ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from parser import parse_manifest_file


def test_parse_nginx_manifest():
    manifest_path = ROOT_DIR / "setup_helm" / "rendered_manifests" / "test-nginx.yaml"
    print(f"=== Testing parser.py on {manifest_path.name} ===\n")

    resources = parse_manifest_file(manifest_path)

    print(f"Total Kubernetes resources parsed: {len(resources)}\n")
    for res in resources:
        print(f"  - {res.uid}")

    # Verify all 7 expected resources from test-nginx.yaml were extracted
    uids = {res.uid for res in resources}
    expected_uids = {
        "NetworkPolicy/default/test-nginx",
        "PodDisruptionBudget/default/test-nginx",
        "ServiceAccount/default/test-nginx",
        "Secret/default/test-nginx-tls",
        "Service/default/test-nginx",
        "Deployment/default/test-nginx",
        "HorizontalPodAutoscaler/default/test-nginx",
    }

    assert expected_uids.issubset(uids), f"Missing expected resources: {expected_uids - uids}"

    # Spot-check HPA and PDB spec fields needed for our conflict rules
    hpa = next(r for r in resources if r.kind == "HorizontalPodAutoscaler")
    pdb = next(r for r in resources if r.kind == "PodDisruptionBudget")

    assert hpa.spec.get("minReplicas") == 1
    assert pdb.spec.get("minAvailable") == 2

    print("\n[PASS] All 7 resources and HPA/PDB specs parsed accurately!")


if __name__ == "__main__":
    test_parse_nginx_manifest()