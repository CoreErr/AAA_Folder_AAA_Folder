from abc import ABC, abstractmethod
from typing import List
import networkx as nx
from models import Conflict


class BaseRule(ABC):
    """
    Abstract base class for all deterministic cross-resource constraint rules.
    Every rule inspects the NetworkX dependency graph and returns a list of
    detected Conflict objects.
    """
    rule_id: str = "BASE-000"
    category: str = "General Cross-Resource Constraint"

    @abstractmethod
    def evaluate(self, graph: nx.DiGraph) -> List[Conflict]:
        """
        Evaluates the constraint rule against the provided dependency graph.
        """
        pass