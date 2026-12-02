import math
from typing import List
import networkx as nx
from models import Conflict, K8sResource
from rules.base import BaseRule


class HpaPdbConflictRule(BaseRule):
    """
    Detects operational conflicts between a HorizontalPodAutoscaler (HPA)
    and a PodDisruptionBudget (PDB) targeting the same workload.

    Conflict Condition:
      - HPA allows scaling down to `minReplicas` (default 1 in Kubernetes).
      - PDB requires `minAvailable` pods (or restricts `maxUnavailable`) during
        voluntary disruptions.
      - If `HPA.minReplicas <= PDB.minAvailable` (or effective minimum available
        pods >= HPA.minReplicas), voluntary node drains or maintenance become
        blocked when the workload scales down.
    """
    rule_id = "CR-HPA-PDB-001"
    category = "Replica-Availability Conflict"

    def evaluate(self, graph: nx.DiGraph) -> List[Conflict]:
        conflicts: List[Conflict] = []

        # Inspect every node in the graph
        for node_id, data in graph.nodes(data=True):
            resource: K8sResource = data.get("resource")
            if not resource or resource.kind not in {"Deployment", "StatefulSet", "ReplicaSet"}:
                continue

            # Find all HPAs and PDBs connected to this workload via incoming edges
            hpas: List[K8sResource] = []
            pdbs: List[K8sResource] = []

            for predecessor_id in graph.predecessors(node_id):
                edge_data = graph.get_edge_data(predecessor_id, node_id) or {}
                relation = edge_data.get("relation")
                pred_res: K8sResource = graph.nodes[predecessor_id].get("resource")

                if not pred_res:
                    continue
                if relation == "scales" and pred_res.kind == "HorizontalPodAutoscaler":
                    hpas.append(pred_res)
                elif relation == "protects" and pred_res.kind == "PodDisruptionBudget":
                    pdbs.append(pred_res)

            # Compare every HPA-PDB pair governing this workload
            for hpa in hpas:
                # Kubernetes defaults HPA minReplicas to 1 if omitted
                min_replicas = hpa.spec.get("minReplicas", 1)
                if not isinstance(min_replicas, int):
                    continue

                for pdb in pdbs:
                    conflict = self._check_pair(hpa, pdb, resource, min_replicas)
                    if conflict:
                        conflicts.append(conflict)

        return conflicts

    def _check_pair(
        self,
        hpa: K8sResource,
        pdb: K8sResource,
        workload: K8sResource,
        min_replicas: int
    ) -> Conflict | None:
        min_available = pdb.spec.get("minAvailable")
        max_unavailable = pdb.spec.get("maxUnavailable")

        # Case A: PDB specifies minAvailable (integer or percentage string like "50%")
        if min_available is not None:
            required_pods = self._resolve_pod_count(min_available, min_replicas, round_up=True)
            if required_pods is not None:
                if min_replicas < required_pods:
                    return Conflict(
                        rule_id=self.rule_id,
                        category=self.category,
                        severity="HIGH",
                        source_resource=hpa.uid,
                        target_resource=pdb.uid,
                        affected_workload=workload.uid,
                        description=(
                            f"HPA '{hpa.name}' permits scaling down to minReplicas={min_replicas}, "
                            f"which is strictly less than PDB '{pdb.name}' minAvailable={min_available}. "
                            f"Both constraints cannot be satisfied simultaneously."
                        ),
                        details={
                            "hpa_minReplicas": min_replicas,
                            "pdb_minAvailable": min_available,
                            "effective_required_pods": required_pods,
                        }
                    )
                elif min_replicas == required_pods:
                    return Conflict(
                        rule_id=self.rule_id,
                        category=self.category,
                        severity="MEDIUM",
                        source_resource=hpa.uid,
                        target_resource=pdb.uid,
                        affected_workload=workload.uid,
                        description=(
                            f"HPA '{hpa.name}' minReplicas={min_replicas} equals PDB '{pdb.name}' "
                            f"minAvailable={min_available}, leaving 0 allowed disruptions at minimum scale "
                            f"and blocking voluntary node drains."
                        ),
                        details={
                            "hpa_minReplicas": min_replicas,
                            "pdb_minAvailable": min_available,
                            "effective_required_pods": required_pods,
                        }
                    )

        # Case B: PDB specifies maxUnavailable (e.g., maxUnavailable: 0)
        if max_unavailable is not None:
            allowed_unavailable = self._resolve_pod_count(max_unavailable, min_replicas, round_up=False)
            if allowed_unavailable is not None and allowed_unavailable == 0:
                return Conflict(
                    rule_id=self.rule_id,
                    category=self.category,
                    severity="MEDIUM",
                    source_resource=hpa.uid,
                    target_resource=pdb.uid,
                    affected_workload=workload.uid,
                    description=(
                        f"PDB '{pdb.name}' specifies maxUnavailable={max_unavailable}, allowing 0 pod "
                        f"evictions when HPA '{hpa.name}' scales to minReplicas={min_replicas}."
                    ),
                    details={
                        "hpa_minReplicas": min_replicas,
                        "pdb_maxUnavailable": max_unavailable,
                    }
                )

        return None

    @staticmethod
    def _resolve_pod_count(value, total_replicas: int, round_up: bool) -> int | None:
        """
        Converts an integer or percentage string (e.g., '50%') into an integer pod count
        following Kubernetes PDB rounding semantics.
        """
        if isinstance(value, int):
            return value
        if isinstance(value, str) and value.endswith("%"):
            try:
                pct = float(value.rstrip("%")) / 100.0
                raw = total_replicas * pct
                return math.ceil(raw) if round_up else math.floor(raw)
            except ValueError:
                return None
        return None


def check_hpa_pdb_conflicts(graph: nx.DiGraph) -> List[Conflict]:
    """Convenience wrapper function matching main.py."""
    return HpaPdbConflictRule().evaluate(graph)