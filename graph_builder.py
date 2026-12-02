import networkx as nx
from typing import Dict, List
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

        # --- Relationship 5: Workload -> PersistentVolumeClaim (volumes) ---
        elif res.kind in WORKLOAD_KINDS:
            pod_spec = (res.spec.get("template") or {}).get("spec") or {}
            for vol in pod_spec.get("volumes") or []:
                pvc = vol.get("persistentVolumeClaim") or {}
                claim_name = pvc.get("claimName")
                if claim_name:
                    pvc_uid = f"PersistentVolumeClaim/{res.namespace}/{claim_name}"
                    if graph.has_node(pvc_uid):
                        graph.add_edge(res.uid, pvc_uid, relation="mounts")

        # --- Relationship 6: NetworkPolicy -> Workloads (spec.podSelector.matchLabels) ---
        elif res.kind == "NetworkPolicy":
            selector = (res.spec.get("podSelector") or {}).get("matchLabels") or {}
            for wl in workloads:
                if wl.namespace == res.namespace and _labels_match(selector, _get_pod_template_labels(wl)):
                    graph.add_edge(res.uid, wl.uid, relation="isolates")

    return graph