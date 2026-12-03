import sys
import json
import tempfile
from pathlib import Path

# Add parent Project/ directory to Python path
ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from main import analyze_rendered_chart, main


MULTI_CONFLICT_YAML = """
apiVersion: apps/v1
kind: Deployment
metadata:
  name: web-app
  namespace: default
spec:
  template:
    metadata:
      labels:
        app: web
    spec:
      containers:
        - name: web
          image: nginx:1.25
          ports:
            - containerPort: 8080
          envFrom:
            - configMapRef:
                name: missing-config
---
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: web-hpa
  namespace: default
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: web-app
  minReplicas: 1
  maxReplicas: 5
---
apiVersion: policy/v1
kind: PodDisruptionBudget
metadata:
  name: web-pdb
  namespace: default
spec:
  minAvailable: 2
  selector:
    matchLabels:
      app: web
---
apiVersion: v1
kind: Service
metadata:
  name: web-svc
  namespace: default
spec:
  selector:
    app: web
  ports:
    - port: 80
      targetPort: 9090
---
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: web-ing
  namespace: default
spec:
  rules:
    - host: example.com
      http:
        paths:
          - path: /
            pathType: Prefix
            backend:
              service:
                name: missing-svc
                port:
                  number: 80
"""


def test_nginx_baseline():
    """Verifies test-nginx.yaml triggers only CR-HPA-PDB-001 with 0 false positives from the 3 new rules."""
    manifest_path = ROOT_DIR / "setup_helm" / "rendered_manifests" / "test-nginx.yaml"
    report = analyze_rendered_chart(manifest_path)

    assert report.chart_name == "test-nginx"
    assert report.total_resources == 7, f"Expected 7 resources, got {report.total_resources}"
    assert report.total_relationships == 4, f"Expected 4 relationships, got {report.total_relationships}"
    assert len(report.conflicts) == 1, f"Expected 1 conflict, got {len(report.conflicts)}"

    conflict = report.conflicts[0]
    assert conflict.rule_id == "CR-HPA-PDB-001"
    assert conflict.severity == "HIGH"
    assert report.crci_score == 7.5, f"Expected CRCI score 7.5, got {report.crci_score}"
    print("[PASS] test-nginx.yaml baseline verified across all 4 rules (1 true positive, 0 false positives)!\n")


def test_all_four_rules_integration():
    """Verifies main.py executes and aggregates all 4 cross-resource rules end-to-end."""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False, encoding="utf-8") as tmp:
        tmp.write(MULTI_CONFLICT_YAML)
        tmp_path = Path(tmp.name)

    try:
        report = analyze_rendered_chart(tmp_path)
        detected_rule_ids = {c.rule_id for c in report.conflicts}

        expected_rules = {
            "CR-HPA-PDB-001",
            "CR-SVC-DEP-001",
            "CR-ING-SVC-001",
            "CR-WL-CFG-001",
        }
        assert detected_rule_ids == expected_rules, (
            f"Expected all 4 rules {expected_rules}, but got {detected_rule_ids}"
        )
        print("[PASS] Multi-rule integration verified: all 4 rules triggered properly!\n")
    finally:
        if tmp_path.exists():
            tmp_path.unlink()


def test_full_batch_execution():
    """Verifies full main() execution and new summary breakdown fields in evaluation_results.json."""
    main()

    output_json_path = ROOT_DIR / "evaluation_results.json"
    assert output_json_path.exists(), "evaluation_results.json was not created!"

    with open(output_json_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    summary = data["summary"]
    assert summary["total_charts_analyzed"] >= 1
    assert summary["charts_with_conflicts"] >= 1
    assert summary["total_conflicts_detected"] >= 1
    assert "conflicts_by_rule" in summary, "Missing 'conflicts_by_rule' in summary!"
    assert "conflicts_by_severity" in summary, "Missing 'conflicts_by_severity' in summary!"
    assert summary["conflicts_by_rule"].get("CR-HPA-PDB-001", 0) >= 1

    print("\n[PASS] Full main() pipeline and evaluation_results.json schema verified!")
    print("\nGenerated Summary:")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    print("=== Testing End-to-End Pipeline (main.py) ===\n")
    test_nginx_baseline()
    test_all_four_rules_integration()
    test_full_batch_execution()