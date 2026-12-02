import yaml
from pathlib import Path
from typing import List, Union
from models import K8sResource


def _read_yaml_text(path: Path) -> str:
    """
    Reads raw bytes and detects UTF-16 (Windows PowerShell '>' output)
    vs standard UTF-8 / UTF-8-SIG so PyYAML never crashes on BOM bytes.
    """
    raw_bytes = path.read_bytes()
    if raw_bytes.startswith(b"\xff\xfe") or raw_bytes.startswith(b"\xfe\xff"):
        return raw_bytes.decode("utf-16")
    return raw_bytes.decode("utf-8-sig")


def parse_manifest_file(file_path: Union[str, Path]) -> List[K8sResource]:
    """
    Reads a multi-document rendered Kubernetes YAML file (separated by '---')
    and converts each valid Kubernetes resource into a K8sResource object.
    """
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"Manifest file not found: {path}")

    resources: List[K8sResource] = []
    content = _read_yaml_text(path)

    # safe_load_all yields one Python dictionary per '---' YAML document
    documents = yaml.safe_load_all(content)

    for doc in documents:
        # Skip empty documents (common when Helm templates have blank comment blocks)
        if not isinstance(doc, dict):
            continue

        kind = doc.get("kind")
        metadata = doc.get("metadata") or {}
        name = metadata.get("name")

        # Every valid Kubernetes resource must have at least a 'kind' and 'metadata.name'
        if not kind or not name:
            continue

        namespace = metadata.get("namespace") or "default"
        labels = metadata.get("labels") or {}
        spec = doc.get("spec") or {}

        resource = K8sResource(
            kind=kind,
            name=name,
            namespace=namespace,
            labels=labels,
            spec=spec,
            raw=doc
        )
        resources.append(resource)

    return resources