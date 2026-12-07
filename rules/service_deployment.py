from typing import List, Set, Tuple, Union
import networkx as nx
from models import Conflict, K8sResource
from rules.base import BaseRule


class ServiceDeploymentConflictRule(BaseRule):
    """
    Detects operational routing conflicts between a Service and its target
    workload(s) by traversing outgoing `selects` edges and incoming `routes`
    edges in the dependency graph.

    Conflict Conditions:
      1. Dangling Selector: Service has no outgoing `selects` edges to any
         workload in the same namespace.
      2. TargetPort Mismatch: Service `targetPort` (numeric or named) does not
         match any `containerPort` or port `name` on a connected workload node.
    """
    rule_id = "CR-SVC-DEP-001"
    category = "Service-Workload Routing Conflict"
    default_severity = "HIGH"

    def evaluate(self, graph: nx.DiGraph) -> List[Conflict]:
        conflicts: List[Conflict] = []

        services = self.get_resources(graph, "Service")

        for svc in services:
            # Skip selector-less Services (e.g., ExternalName or custom Endpoints)
            if svc.spec.get("type") == "ExternalName":
                continue

            selector = svc.spec.get("selector") or {}
            if not selector:
                continue

            # Traverse outgoing edges: Service --(selects)--> Workload
            matched_workloads = self.get_outgoing(graph, svc.uid, relation="selects")

            # Traverse incoming edges: Ingress --(routes)--> Service (multi-hop context)
            upstream_ingresses = self.get_incoming(graph, svc.uid, relation="routes")
            ingress_uids = [ing.uid for ing in upstream_ingresses]

            # Check 1: Dangling Service Selector (0 outgoing `selects` edges)
            if not matched_workloads:
                exposure_note = (
                    f" Also exposed externally via Ingress: {', '.join(ingress_uids)}."
                    if ingress_uids else ""
                )
                conflicts.append(
                    self.create_conflict(
                        source_resource=svc.uid,
                        target_resource="None",
                        affected_workload="Unmatched Selector",
                        description=(
                            f"Service '{svc.name}' defines selector {selector}, which matches "
                            f"zero workloads in namespace '{svc.namespace}'. Traffic routed to "
                            f"this Service will fail with no available endpoints.{exposure_note}"
                        ),
                        severity="HIGH",
                        details={
                            "issue_type": "DANGLING_SELECTOR",
                            "service_selector": selector,
                            "exposed_via_ingresses": ingress_uids,
                        }
                    )
                )
                continue

            # Check 2: TargetPort consistency across every traversed workload node
            svc_ports = svc.spec.get("ports") or []
            for workload in matched_workloads:
                port_conflicts = self._check_ports(svc, workload, svc_ports, ingress_uids)
                conflicts.extend(port_conflicts)

        return conflicts

    def _check_ports(
        self,
        svc: K8sResource,
        workload: K8sResource,
        svc_ports: List[dict],
        ingress_uids: List[str]
    ) -> List[Conflict]:
        """
        Verifies that every Service port's `targetPort` maps to a valid
        `containerPort` number or port `name` on the target workload.
        """
        conflicts: List[Conflict] = []
        exposed_numbers, exposed_names = self._get_workload_ports(workload)

        # Skip strict port matching if the workload declares no containerPorts
        if not exposed_numbers and not exposed_names:
            return conflicts

        for port_entry in svc_ports:
            svc_port = port_entry.get("port")
            target_port: Union[int, str, None] = port_entry.get("targetPort", svc_port)
            protocol = (port_entry.get("protocol") or "TCP").upper()

            if target_port is None:
                continue

            matched = False
            if isinstance(target_port, int):
                matched = (target_port, protocol) in exposed_numbers
            elif isinstance(target_port, str):
                if target_port.isdigit():
                    matched = (int(target_port), protocol) in exposed_numbers
                else:
                    matched = (target_port, protocol) in exposed_names

            if not matched:
                exposure_note = (
                    f" External traffic from {', '.join(ingress_uids)} is affected."
                    if ingress_uids else ""
                )
                conflicts.append(
                    self.create_conflict(
                        source_resource=svc.uid,
                        target_resource=workload.uid,
                        affected_workload=workload.uid,
                        description=(
                            f"Service '{svc.name}' routes port {svc_port}/{protocol} to "
                            f"targetPort='{target_port}', which is not exposed by any container "
                            f"in {workload.kind} '{workload.name}'.{exposure_note}"
                        ),
                        severity="HIGH",
                        details={
                            "issue_type": "TARGET_PORT_MISMATCH",
                            "service_port": svc_port,
                            "target_port": target_port,
                            "protocol": protocol,
                            "exposed_via_ingresses": ingress_uids,
                            "workload_exposed_ports": sorted(
                                [f"{p}/{proto}" for p, proto in exposed_numbers]
                                + [f"{n}/{proto}" for n, proto in exposed_names]
                            )
                        }
                    )
                )

        return conflicts

    @staticmethod
    def _get_workload_ports(
        workload: K8sResource
    ) -> Tuple[Set[Tuple[int, str]], Set[Tuple[str, str]]]:
        """
        Extracts all (containerPort, protocol) and (port_name, protocol) pairs
        from the workload's main containers.
        """
        exposed_numbers: Set[Tuple[int, str]] = set()
        exposed_names: Set[Tuple[str, str]] = set()

        pod_spec = (workload.spec.get("template") or {}).get("spec") or {}
        containers = pod_spec.get("containers") or []

        for container in containers:
            for c_port in container.get("ports") or []:
                protocol = (c_port.get("protocol") or "TCP").upper()
                port_num = c_port.get("containerPort")
                port_name = c_port.get("name")

                if isinstance(port_num, int):
                    exposed_numbers.add((port_num, protocol))
                if isinstance(port_name, str) and port_name:
                    exposed_names.add((port_name, protocol))

        return exposed_numbers, exposed_names


def check_service_deployment_conflicts(graph: nx.DiGraph) -> List[Conflict]:
    """Convenience wrapper function matching main.py."""
    return ServiceDeploymentConflictRule().evaluate(graph)