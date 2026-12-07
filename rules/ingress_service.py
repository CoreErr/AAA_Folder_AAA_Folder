from typing import Any, Dict, List, Optional, Set, Tuple, Union
import networkx as nx
from models import Conflict, K8sResource
from rules.base import BaseRule


class IngressServiceConflictRule(BaseRule):
    """
    Detects operational routing conflicts between an Ingress and its target
    backend Service(s) by traversing outgoing `routes` edges in the dependency graph.

    Conflict Conditions:
      1. Missing Backend Service: Ingress references a Service name that has no
         matching outgoing `routes` edge in the same namespace.
      2. Backend Port Mismatch: Ingress routes traffic to a Service port
         number or port name that is not defined in `Service.spec.ports[]`.
    """
    rule_id = "CR-ING-SVC-001"
    category = "Ingress-Service Routing Conflict"
    default_severity = "HIGH"

    def evaluate(self, graph: nx.DiGraph) -> List[Conflict]:
        conflicts: List[Conflict] = []

        ingresses = self.get_resources(graph, "Ingress")

        for ingress in ingresses:
            # Traverse outgoing edges: Ingress --(routes)--> Service
            connected_services = self.get_outgoing(graph, ingress.uid, relation="routes")
            routed_services: Dict[str, K8sResource] = {
                svc.name: svc
                for svc in connected_services
                if svc.kind == "Service"
            }

            backend_refs = self._extract_backend_refs(ingress)

            for svc_name, backend_port, route_context in backend_refs:
                target_svc = routed_services.get(svc_name)

                # Check 1: No outgoing `routes` edge connects to this backend Service
                if target_svc is None:
                    target_svc_uid = f"Service/{ingress.namespace}/{svc_name}"
                    conflicts.append(
                        self.create_conflict(
                            source_resource=ingress.uid,
                            target_resource=target_svc_uid,
                            affected_workload=target_svc_uid,
                            description=(
                                f"Ingress '{ingress.name}' ({route_context}) routes traffic to "
                                f"Service '{svc_name}', which does not exist in namespace "
                                f"'{ingress.namespace}'."
                            ),
                            severity="HIGH",
                            details={
                                "issue_type": "MISSING_BACKEND_SERVICE",
                                "route": route_context,
                                "missing_service": svc_name,
                                "requested_port": backend_port
                            }
                        )
                    )
                    continue

                # Check 2: Validate port match against the traversed Service node
                if backend_port is not None:
                    if not self._service_exposes_port(target_svc, backend_port):
                        exposed = self._format_service_ports(target_svc)
                        conflicts.append(
                            self.create_conflict(
                                source_resource=ingress.uid,
                                target_resource=target_svc.uid,
                                affected_workload=target_svc.uid,
                                description=(
                                    f"Ingress '{ingress.name}' ({route_context}) routes to port "
                                    f"'{backend_port}' on Service '{svc_name}', but that Service "
                                    f"only exposes {exposed or 'no ports'}."
                                ),
                                severity="HIGH",
                                details={
                                    "issue_type": "BACKEND_PORT_MISMATCH",
                                    "route": route_context,
                                    "target_service": svc_name,
                                    "requested_port": backend_port,
                                    "service_exposed_ports": exposed
                                }
                            )
                        )

        return conflicts

    @staticmethod
    def _extract_backend_refs(ingress: K8sResource) -> List[Tuple[str, Union[int, str, None], str]]:
        """
        Extracts all (service_name, service_port, route_description) tuples from
        an Ingress spec (both defaultBackend and rules[].http.paths[]).
        """
        refs: List[Tuple[str, Union[int, str, None], str]] = []

        # 1. Check spec.defaultBackend (v1) or spec.backend (v1beta1)
        default_backend = ingress.spec.get("defaultBackend") or ingress.spec.get("backend")
        if isinstance(default_backend, dict):
            parsed = IngressServiceConflictRule._parse_backend_obj(default_backend)
            if parsed:
                refs.append((parsed[0], parsed[1], "defaultBackend"))

        # 2. Check spec.rules[].http.paths[].backend
        for rule in ingress.spec.get("rules") or []:
            host = rule.get("host") or "*"
            http = rule.get("http") or {}
            for path_entry in http.get("paths") or []:
                path_str = path_entry.get("path") or "/"
                backend = path_entry.get("backend") or {}
                parsed = IngressServiceConflictRule._parse_backend_obj(backend)
                if parsed:
                    refs.append((parsed[0], parsed[1], f"{host}{path_str}"))

        return refs

    @staticmethod
    def _parse_backend_obj(backend: Dict[str, Any]) -> Optional[Tuple[str, Union[int, str, None]]]:
        """
        Parses both networking.k8s.io/v1 (`service.name` + `service.port.number/name`)
        and legacy v1beta1 (`serviceName` + `servicePort`) backend formats.
        """
        # Modern networking.k8s.io/v1 schema
        service_block = backend.get("service")
        if isinstance(service_block, dict):
            svc_name = service_block.get("name")
            if not svc_name:
                return None
            port_block = service_block.get("port") or {}
            port_val = port_block.get("number") if port_block.get("number") is not None else port_block.get("name")
            return svc_name, port_val

        # Legacy extensions/v1beta1 schema
        legacy_name = backend.get("serviceName")
        if legacy_name:
            return legacy_name, backend.get("servicePort")

        return None

    @staticmethod
    def _service_exposes_port(service: K8sResource, requested_port: Union[int, str]) -> bool:
        """
        Returns True if the Service defines a port matching `requested_port`
        (by integer `port` number or string `name`).
        """
        svc_ports = service.spec.get("ports") or []
        exposed_numbers: Set[int] = set()
        exposed_names: Set[str] = set()

        for entry in svc_ports:
            p_num = entry.get("port")
            p_name = entry.get("name")
            if isinstance(p_num, int):
                exposed_numbers.add(p_num)
            if isinstance(p_name, str) and p_name:
                exposed_names.add(p_name)

        if isinstance(requested_port, int):
            return requested_port in exposed_numbers
        if isinstance(requested_port, str):
            if requested_port.isdigit():
                return int(requested_port) in exposed_numbers
            return requested_port in exposed_names

        return False

    @staticmethod
    def _format_service_ports(service: K8sResource) -> List[str]:
        formatted: List[str] = []
        for entry in service.spec.get("ports") or []:
            p_num = entry.get("port")
            p_name = entry.get("name")
            if p_name:
                formatted.append(f"{p_num}({p_name})")
            elif p_num is not None:
                formatted.append(str(p_num))
        return formatted


def check_ingress_service_conflicts(graph: nx.DiGraph) -> List[Conflict]:
    """Convenience wrapper function matching main.py."""
    return IngressServiceConflictRule().evaluate(graph)