import networkx as nx
from typing import Dict, List, Set, Tuple
from models import K8sResource


WORKLOAD_KINDS = {"Deployment", "StatefulSet", "DaemonSet", "ReplicaSet"}


def _labels_match(selector_labels: Dict[str, str], target_labels: Dict[str, str]) -> bool:
    """
    Returns True if every key-value pair in selector_labels exists in target_labels.
    """
    if not selector_labels:
        return False
    return all(target_labels.get(k) == v for k, v in selector_labels.items())


def _get_pod_template_labels(resource: K8sResource) -> Dict[str, str]:
    """
    Extracts Pod template labels from workload resources (Deployment, StatefulSet, etc.).
    """
    template = resource.spec.get("template") or {}
    metadata = template.get("metadata") or {}
    return metadata.get("labels") or {}


def _extract_workload_config_refs(workload: K8sResource) -> Set[Tuple[str, str]]:
    """
    Extracts all (kind, name) pairs of ConfigMaps and Secrets referenced by a workload
    across envFrom, env[].valueFrom, and volumes[].
    """
    refs: Set[Tuple[str, str]] = set()
    pod_spec = (workload.spec.get("template") or {}).get("spec") or {}
    all_containers = (pod_spec.get("containers") or []) + (pod_spec.get("initContainers") or [])

    for container in all_containers:
        # 1. envFrom (configMapRef / secretRef)
        for env_from in container.get("envFrom") or []:
            cm_ref = env_from.get("configMapRef")
            if isinstance(cm_ref, dict) and cm_ref.get("name"):
                refs.add(("ConfigMap", cm_ref["name"]))

            sec_ref = env_from.get("secretRef")
            if isinstance(sec_ref, dict) and sec_ref.get("name"):
                refs.add(("Secret", sec_ref["name"]))

        # 2. env[].valueFrom (configMapKeyRef / secretKeyRef)
        for env_var in container.get("env") or []:
            val_from = env_var.get("valueFrom") or {}

            cm_key_ref = val_from.get("configMapKeyRef")
            if isinstance(cm_key_ref, dict) and cm_key_ref.get("name"):
                refs.add(("ConfigMap", cm_key_ref["name"]))

            sec_key_ref = val_from.get("secretKeyRef")
            if isinstance(sec_key_ref, dict) and sec_key_ref.get("name"):
                refs.add(("Secret", sec_key_ref["name"]))

    # 3. volumes[] (configMap / secret)
    for vol in pod_spec.get("volumes") or []:
        cm_vol = vol.get("configMap")
        if isinstance(cm_vol, dict) and cm_vol.get("name"):
            refs.add(("ConfigMap", cm_vol["name"]))

        sec_vol = vol.get("secret")
        if isinstance(sec_vol, dict) and sec_vol.get("secretName"):
            refs.add(("Secret", sec_vol["secretName"]))

    return refs


def build_dependency_graph(resources: List[K8sResource]) -> nx.DiGraph:
    """
    Constructs a directed relational dependency graph (NetworkX DiGraph)
    from a list of parsed K8sResource objects.

    Nodes:
      - Node ID: resource.uid (e.g., 'Deployment/default/test-nginx')
      - Node attributes: 'resource' (the K8sResource object), 'kind', 'namespace'

    Directed Edges (relationship types):
      1. HPA --(scales)--> Deployment / StatefulSet
      2. PDB --(protects)--> Deployment / StatefulSet / DaemonSet
      3. Service --(selects)--> Deployment / StatefulSet / DaemonSet
      4. Ingress --(routes)--> Service
      5. Workload --(mounts)--> PersistentVolumeClaim
      6. NetworkPolicy --(isolates)--> Deployment / StatefulSet / DaemonSet
      7. Workload --(uses_config)--> ConfigMap / Secret
    """
    graph = nx.DiGraph()

    # 1. Add all Kubernetes resources as nodes
    for res in resources:
        graph.add_node(
            res.uid,
            resource=res,
            kind=res.kind,
            namespace=res.namespace
        )

    # Separate workloads for fast selector matching within the same namespace
    workloads = [r for r in resources if r.kind in WORKLOAD_KINDS]

    # 2. Build directed relationship edges
    for res in resources:
        # --- Relationship 1: HPA -> Target Workload (scaleTargetRef) ---
        if res.kind == "HorizontalPodAutoscaler":
            target_ref = res.spec.get("scaleTargetRef") or {}
            target_kind = target_ref.get("kind")
            target_name = target_ref.get("name")
            if target_kind and target_name:
                target_uid = f"{target_kind}/{res.namespace}/{target_name}"
                if graph.has_node(target_uid):
                    graph.add_edge(res.uid, target_uid, relation="scales")

        # --- Relationship 2: PDB -> Workloads (spec.selector.matchLabels) ---
        elif res.kind == "PodDisruptionBudget":
            selector = (res.spec.get("selector") or {}).get("matchLabels") or {}
            for wl in workloads:
                if wl.namespace == res.namespace and _labels_match(selector, _get_pod_template_labels(wl)):
                    graph.add_edge(res.uid, wl.uid, relation="protects")

        # --- Relationship 3: Service -> Workloads (spec.selector) ---
        elif res.kind == "Service":
            selector = res.spec.get("selector") or {}
            for wl in workloads:
                if wl.namespace == res.namespace and _labels_match(selector, _get_pod_template_labels(wl)):
                    graph.add_edge(res.uid, wl.uid, relation="selects")

        # --- Relationship 4: Ingress -> Service (backend service names) ---
        elif res.kind == "Ingress":
            # Check defaultBackend if present
            default_backend = res.spec.get("defaultBackend") or {}
            default_svc = (default_backend.get("service") or {}).get("name")
            if default_svc:
                svc_uid = f"Service/{res.namespace}/{default_svc}"
                if graph.has_node(svc_uid):
                    graph.add_edge(res.uid, svc_uid, relation="routes")

            # Check rules[].http.paths[].backend.service.name
            for rule in res.spec.get("rules") or []:
                http = rule.get("http") or {}
                for path in http.get("paths") or []:
                    backend = path.get("backend") or {}
                    svc_name = (backend.get("service") or {}).get("name") or backend.get("serviceName")
                    if svc_name:
                        svc_uid = f"Service/{res.namespace}/{svc_name}"
                        if graph.has_node(svc_uid):
                            graph.add_edge(res.uid, svc_uid, relation="routes")

        # --- Relationship 5 & 7: Workload -> PVC (mounts) & ConfigMap/Secret (uses_config) ---
        elif res.kind in WORKLOAD_KINDS:
            pod_spec = (res.spec.get("template") or {}).get("spec") or {}
            for vol in pod_spec.get("volumes") or []:
                pvc = vol.get("persistentVolumeClaim") or {}
                claim_name = pvc.get("claimName")
                if claim_name:
                    pvc_uid = f"PersistentVolumeClaim/{res.namespace}/{claim_name}"
                    if graph.has_node(pvc_uid):
                        graph.add_edge(res.uid, pvc_uid, relation="mounts")

            for ref_kind, ref_name in _extract_workload_config_refs(res):
                cfg_uid = f"{ref_kind}/{res.namespace}/{ref_name}"
                if graph.has_node(cfg_uid):
                    graph.add_edge(res.uid, cfg_uid, relation="uses_config")

        # --- Relationship 6: NetworkPolicy -> Workloads (spec.podSelector.matchLabels) ---
        elif res.kind == "NetworkPolicy":
            selector = (res.spec.get("podSelector") or {}).get("matchLabels") or {}
            for wl in workloads:
                if wl.namespace == res.namespace and _labels_match(selector, _get_pod_template_labels(wl)):
                    graph.add_edge(res.uid, wl.uid, relation="isolates")

    return graph