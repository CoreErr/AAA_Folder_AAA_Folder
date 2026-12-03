from abc import ABC, abstractmethod
from typing import List, Dict, Any, Optional, Set, Union
import networkx as nx
from models import Conflict, K8sResource


class BaseRule(ABC):
    """
    Abstract base class for all deterministic cross-resource constraint rules.
    Provides shared graph-traversal and conflict-creation helpers so subclasses
    only focus on constraint logic.
    """
    rule_id: str = "BASE-000"
    category: str = "General Cross-Resource Constraint"
    default_severity: str = "MEDIUM"

    @abstractmethod
    def evaluate(self, graph: nx.DiGraph) -> List[Conflict]:
        """
        Evaluates the constraint rule against the provided dependency graph.
        """
        pass

    # =========================================================================
    # Shared Graph Traversal Helpers
    # =========================================================================

    def get_resources(
        self,
        graph: nx.DiGraph,
        kinds: Optional[Union[str, Set[str]]] = None
    ) -> List[K8sResource]:
        """
        Returns all K8sResource objects in the graph, optionally filtered by
        one kind (e.g., 'Service') or a set of kinds (e.g., {'Deployment', 'StatefulSet'}).
        """
        if isinstance(kinds, str):
            target_kinds = {kinds}
        else:
            target_kinds = kinds

        results: List[K8sResource] = []
        for _, data in graph.nodes(data=True):
            res: Optional[K8sResource] = data.get("resource")
            if not res:
                continue
            if target_kinds is None or res.kind in target_kinds:
                results.append(res)
        return results

    def get_incoming(
        self,
        graph: nx.DiGraph,
        node_id: str,
        relation: Optional[str] = None
    ) -> List[K8sResource]:
        """
        Returns all K8sResource nodes pointing TO `node_id` (e.g., Services
        selecting a Deployment, or Ingresses routing to a Service).
        """
        if not graph.has_node(node_id):
            return []

        results: List[K8sResource] = []
        for pred_id in graph.predecessors(node_id):
            edge_data = graph.get_edge_data(pred_id, node_id) or {}
            if relation and edge_data.get("relation") != relation:
                continue
            res: Optional[K8sResource] = graph.nodes[pred_id].get("resource")
            if res:
                results.append(res)
        return results

    def get_outgoing(
        self,
        graph: nx.DiGraph,
        node_id: str,
        relation: Optional[str] = None
    ) -> List[K8sResource]:
        """
        Returns all K8sResource nodes that `node_id` points TO (e.g., Deployments
        selected by a Service, or Services routed by an Ingress).
        """
        if not graph.has_node(node_id):
            return []

        results: List[K8sResource] = []
        for succ_id in graph.successors(node_id):
            edge_data = graph.get_edge_data(node_id, succ_id) or {}
            if relation and edge_data.get("relation") != relation:
                continue
            res: Optional[K8sResource] = graph.nodes[succ_id].get("resource")
            if res:
                results.append(res)
        return results

    # =========================================================================
    # Standardized Conflict Factory
    # =========================================================================

    def create_conflict(
        self,
        source_resource: str,
        target_resource: str,
        affected_workload: str,
        description: str,
        severity: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None
    ) -> Conflict:
        """
        Builds a Conflict object pre-populated with this rule's rule_id and category.
        """
        return Conflict(
            rule_id=self.rule_id,
            category=self.category,
            severity=severity or self.default_severity,
            source_resource=source_resource,
            target_resource=target_resource,
            affected_workload=affected_workload,
            description=description,
            details=details or {}
        )