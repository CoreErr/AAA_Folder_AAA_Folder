from dataclasses import dataclass, field, asdict
from typing import Dict, Any, List


@dataclass
class K8sResource:
    """
    Represents a single parsed Kubernetes object from a rendered YAML file
    (e.g., a Deployment, HPA, PDB, Service, or Ingress).
    """
    kind: str                          # e.g., "Deployment", "HorizontalPodAutoscaler"
    name: str                          # e.g., "nginx-web"
    namespace: str = "default"         # Defaults to "default" if omitted in YAML
    labels: Dict[str, str] = field(default_factory=dict)
    spec: Dict[str, Any] = field(default_factory=dict)
    raw: Dict[str, Any] = field(default_factory=dict)

    @property
    def uid(self) -> str:
        """
        Unique Node ID used inside the NetworkX graph.
        Format: 'Kind/namespace/name' (e.g., 'Deployment/default/nginx-web')
        """
        return f"{self.kind}/{self.namespace}/{self.name}"


@dataclass
class Conflict:
    """
    Represents a single Cross-Resource Operational Conflict detected between
    two or more connected Kubernetes resources.
    """
    rule_id: str                       # e.g., "CR-HPA-PDB-001"
    category: str                      # e.g., "Replica-Availability Conflict"
    severity: str                      # "HIGH", "MEDIUM", or "LOW"
    source_resource: str               # e.g., "HorizontalPodAutoscaler/default/nginx-hpa"
    target_resource: str               # e.g., "PodDisruptionBudget/default/nginx-pdb"
    affected_workload: str             # e.g., "Deployment/default/nginx"
    description: str                   # Human-readable explanation of the conflict
    details: Dict[str, Any] = field(default_factory=dict)  # Exact conflicting values


@dataclass
class AnalysisReport:
    """
    Stores the final analysis output for one Helm chart and computes
    the Cross-Resource Conflict Index (CRCI).
    """
    chart_name: str
    total_resources: int
    total_relationships: int
    conflicts: List[Conflict] = field(default_factory=list)
    crci_score: float = 0.0

    def calculate_crci(self) -> float:
        """
        Computes the Cross-Resource Conflict Index (CRCI) for this chart.
        Formula factors in:
          1. Severity weights of each detected conflict (HIGH=3.0, MEDIUM=2.0, LOW=1.0)
          2. Normalized by the total number of resource relationships (edges) in the chart
        """
        if not self.conflicts:
            self.crci_score = 0.0
            return self.crci_score

        severity_weights = {
            "HIGH": 3.0,
            "MEDIUM": 2.0,
            "LOW": 1.0
        }

        weighted_sum = sum(
            severity_weights.get(c.severity.upper(), 1.0) for c in self.conflicts
        )

        # Normalize against total relationships (avoid division by zero)
        denominator = max(self.total_relationships, 1)
        self.crci_score = round((weighted_sum / denominator) * 10, 2)
        return self.crci_score

    def to_dict(self) -> Dict[str, Any]:
        """Converts the report into a clean dictionary ready for JSON export."""
        self.calculate_crci()
        return asdict(self)