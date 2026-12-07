from typing import Dict, List, Set, Tuple
import networkx as nx
from models import Conflict, K8sResource
from rules.base import BaseRule


WORKLOAD_KINDS = {"Deployment", "StatefulSet", "DaemonSet", "ReplicaSet"}
CONFIG_KINDS = {"ConfigMap", "Secret"}


class WorkloadConfigConflictRule(BaseRule):
    """
    Detects broken cross-resource configuration dependencies by traversing
    outgoing dependency edges from each workload node in the graph and
    verifying that all required ConfigMap and Secret references resolve
    to existing resource nodes.

    Checked Reference Locations:
      1. containers[].envFrom / initContainers[].envFrom (configMapRef, secretRef)
      2. containers[].env[].valueFrom / initContainers[].env[].valueFrom
      3. spec.template.spec.volumes[] (configMap, secret)
    """
    rule_id = "CR-WL-CFG-001"
    category = "Workload-Configuration Dependency Conflict"
    default_severity = "HIGH"

    def evaluate(self, graph: nx.DiGraph) -> List[Conflict]:
        conflicts: List[Conflict] = []

        workloads = self.get_resources(graph, WORKLOAD_KINDS)

        for wl in workloads:
            # Traverse outgoing edges from the workload to find resolved ConfigMaps/Secrets
            connected_resources = self.get_outgoing(graph, wl.uid)
            resolved_configs: Set[Tuple[str, str]] = {
                (res.kind, res.name)
                for res in connected_resources
                if res.kind in CONFIG_KINDS
            }

            references = self._extract_config_references(wl)

            # Deduplicate identical (kind, name, source_type) findings per workload
            seen: Set[Tuple[str, str, str]] = set()

            for ref_kind, ref_name, ref_location in references:
                key = (ref_kind, ref_name, ref_location)
                if key in seen:
                    continue
                seen.add(key)

                # If no outgoing edge connects this workload to the target resource node
                if (ref_kind, ref_name) not in resolved_configs:
                    target_uid = f"{ref_kind}/{wl.namespace}/{ref_name}"
                    conflicts.append(
                        self.create_conflict(
                            source_resource=wl.uid,
                            target_resource=target_uid,
                            affected_workload=wl.uid,
                            description=(
                                f"{wl.kind} '{wl.name}' references {ref_kind} '{ref_name}' "
                                f"via {ref_location}, which does not exist in namespace "
                                f"'{wl.namespace}'. Pod startup will fail with CreateContainerConfigError."
                            ),
                            severity="HIGH",
                            details={
                                "issue_type": f"MISSING_{ref_kind.upper()}",
                                "missing_kind": ref_kind,
                                "missing_name": ref_name,
                                "reference_location": ref_location
                            }
                        )
                    )

        return conflicts

    @staticmethod
    def _extract_config_references(workload: K8sResource) -> List[Tuple[str, str, str]]:
        """
        Returns a list of (target_kind, target_name, reference_location) tuples
        for all required (non-optional) ConfigMap and Secret references in a workload.
        """
        refs: List[Tuple[str, str, str]] = []
        pod_spec: Dict = (workload.spec.get("template") or {}).get("spec") or {}

        all_containers = (pod_spec.get("containers") or []) + (pod_spec.get("initContainers") or [])

        for container in all_containers:
            c_name = container.get("name") or "container"

            # 1. Check envFrom (configMapRef / secretRef)
            for env_from in container.get("envFrom") or []:
                cm_ref = env_from.get("configMapRef")
                if isinstance(cm_ref, dict) and cm_ref.get("name") and not cm_ref.get("optional", False):
                    refs.append(("ConfigMap", cm_ref["name"], f"containers[{c_name}].envFrom.configMapRef"))

                sec_ref = env_from.get("secretRef")
                if isinstance(sec_ref, dict) and sec_ref.get("name") and not sec_ref.get("optional", False):
                    refs.append(("Secret", sec_ref["name"], f"containers[{c_name}].envFrom.secretRef"))

            # 2. Check env[].valueFrom (configMapKeyRef / secretKeyRef)
            for env_var in container.get("env") or []:
                val_from = env_var.get("valueFrom") or {}

                cm_key_ref = val_from.get("configMapKeyRef")
                if isinstance(cm_key_ref, dict) and cm_key_ref.get("name") and not cm_key_ref.get("optional", False):
                    refs.append(("ConfigMap", cm_key_ref["name"], f"containers[{c_name}].env[{env_var.get('name')}].configMapKeyRef"))

                sec_key_ref = val_from.get("secretKeyRef")
                if isinstance(sec_key_ref, dict) and sec_key_ref.get("name") and not sec_key_ref.get("optional", False):
                    refs.append(("Secret", sec_key_ref["name"], f"containers[{c_name}].env[{env_var.get('name')}].secretKeyRef"))

        # 3. Check volumes[] (configMap / secret)
        for vol in pod_spec.get("volumes") or []:
            vol_name = vol.get("name") or "volume"

            cm_vol = vol.get("configMap")
            if isinstance(cm_vol, dict) and cm_vol.get("name") and not cm_vol.get("optional", False):
                refs.append(("ConfigMap", cm_vol["name"], f"volumes[{vol_name}].configMap"))

            sec_vol = vol.get("secret")
            if isinstance(sec_vol, dict) and sec_vol.get("secretName") and not sec_vol.get("optional", False):
                refs.append(("Secret", sec_vol["secretName"], f"volumes[{vol_name}].secret"))

        return refs


def check_workload_config_conflicts(graph: nx.DiGraph) -> List[Conflict]:
    """Convenience wrapper function matching main.py."""
    return WorkloadConfigConflictRule().evaluate(graph)