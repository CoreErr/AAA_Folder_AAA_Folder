import html
import json
import os
import sys
import webbrowser
from pathlib import Path
import yaml


def _is_docker() -> bool:
    return Path("/.dockerenv").exists() or os.environ.get("DOCKER_CONTAINER", "").lower() == "true"


def _extract_target_report(data: dict, chart_name: str | None = None) -> dict:
    if "conflicts" in data and "chart_name" in data:
        return data

    reports = data.get("reports", [])
    if not reports:
        raise ValueError("No manifest reports found in JSON.")

    if chart_name:
        for r in reports:
            if r.get("chart_name") == chart_name:
                return r
        raise ValueError(f"Manifest '{chart_name}' not found in reports.")

    return reports[0]


def _find_manifest_yaml(chart_name: str, explicit_yaml: str | Path | None = None) -> Path | None:
    """Locates the source .yaml file corresponding to chart_name."""
    if explicit_yaml:
        p = Path(explicit_yaml)
        if p.exists():
            return p

    candidates = [
        Path(f"setup_helm/single_manifest/{chart_name}.yaml"),
        Path(f"setup_helm/rendered_manifests/{chart_name}.yaml"),
        Path(f"{chart_name}.yaml"),
    ]
    for c in candidates:
        if c.exists():
            return c

    # Fallback: if single_manifest has only one yaml file, use it
    single_dir = Path("setup_helm/single_manifest")
    if single_dir.exists():
        yamls = list(single_dir.glob("*.yaml"))
        if len(yamls) == 1:
            return yamls[0]
    return None


class YamlLineIndex:
    """
    Parses a multi-document YAML file using PyYAML's AST nodes so every
    Kubernetes resource and nested key/value retains its exact 1-based line number.
    """

    def __init__(self, yaml_path: Path | None):
        self.yaml_path = yaml_path
        self.lines: list[str] = []
        self.resources: dict[str, dict] = {}
        if yaml_path and yaml_path.exists():
            raw_text = yaml_path.read_text(encoding="utf-8", errors="replace")
            self.lines = raw_text.splitlines()
            self._index_documents(raw_text)

    def _scalar_val(self, node) -> str:
        return node.value if isinstance(node, yaml.ScalarNode) else ""

    def _get_mapping_child(self, mapping_node, key_name: str):
        if not isinstance(mapping_node, yaml.MappingNode):
            return None
        for k_node, v_node in mapping_node.value:
            if self._scalar_val(k_node) == key_name:
                return v_node
        return None

    def _index_documents(self, raw_text: str) -> None:
        try:
            docs = list(yaml.compose_all(raw_text))
        except Exception:
            return

        for doc in docs:
            if not isinstance(doc, yaml.MappingNode):
                continue
            kind_node = self._get_mapping_child(doc, "kind")
            meta_node = self._get_mapping_child(doc, "metadata")
            name_node = self._get_mapping_child(meta_node, "name") if meta_node else None
            ns_node = self._get_mapping_child(meta_node, "namespace") if meta_node else None

            kind = self._scalar_val(kind_node)
            name = self._scalar_val(name_node)
            ns = self._scalar_val(ns_node) or "default"
            if not kind or not name:
                continue

            start_line = doc.start_mark.line + 1
            end_line = doc.end_mark.line + 1

            # Store multiple lookup keys (with and without namespace)
            entry = {
                "kind": kind,
                "name": name,
                "namespace": ns,
                "start_line": start_line,
                "end_line": end_line,
                "node": doc,
            }
            self.resources[f"{kind}/{ns}/{name}"] = entry
            self.resources[f"{kind}/{name}"] = entry

    def find_resource(self, resource_ref: str) -> dict | None:
        if not resource_ref or resource_ref == "None":
            return None
        if resource_ref in self.resources:
            return self.resources[resource_ref]
        # Match by Kind and trailing Name if namespace differs
        parts = resource_ref.split("/")
        if len(parts) >= 2:
            short_key = f"{parts[0]}/{parts[-1]}"
            return self.resources.get(short_key)
        return None

    def find_line_for_token(self, res_entry: dict | None, search_tokens: list[str]) -> int | None:
        """Finds the exact line number inside a resource's line range matching a variable/value."""
        if not res_entry or not self.lines:
            return None
        start = max(0, res_entry["start_line"] - 1)
        end = min(len(self.lines), res_entry["end_line"])

        for token in search_tokens:
            if not token:
                continue
            token_str = str(token)
            for idx in range(start, end):
                line = self.lines[idx]
                if line.lstrip().startswith("#"):
                    continue
                if token_str in line:
                    return idx + 1
        return res_entry["start_line"]

    def render_snippet(self, target_line: int | None, context: int = 5) -> str:
        """Renders a numbered YAML code window highlighting the exact buggy line."""
        if not target_line or not self.lines:
            return ""
        start = max(1, target_line - context)
        end = min(len(self.lines), target_line + context)
        out = []
        for ln in range(start, end + 1):
            code = html.escape(self.lines[ln - 1])
            if ln == target_line:
                out.append(
                    f'<div class="code-line err-line"><span class="ln">{ln:>4}</span>'
                    f'<span class="marker">&gt;</span><code>{code}</code></div>'
                )
            else:
                out.append(
                    f'<div class="code-line"><span class="ln">{ln:>4}</span>'
                    f'<span class="marker"> </span><code>{code}</code></div>'
                )
        return "".join(out)


def _diagnose_bug_location(conflict: dict, yaml_idx: YamlLineIndex) -> dict:
    """
    Extracts exact line numbers, offending YAML field paths, responsible variables,
    and a concrete YAML fix snippet for any conflict.
    """
    details = conflict.get("details", {})
    issue_type = details.get("issue_type", "")
    rule_id = conflict.get("rule_id", "")
    src_ref = conflict.get("source_resource", "")
    tgt_ref = conflict.get("target_resource", "")

    src_entry = yaml_idx.find_resource(src_ref)
    tgt_entry = yaml_idx.find_resource(tgt_ref)

    src_line = src_entry["start_line"] if src_entry else None
    tgt_line = tgt_entry["start_line"] if tgt_entry else None
    offending_var = "spec"
    variable_val = ""
    fix_summary = "Align the cross-resource reference fields between both manifests."
    patch_yaml = ""

    if issue_type == "MISSING_SECRET":
        missing_name = details.get("missing_name", "")
        src_line = yaml_idx.find_line_for_token(src_entry, [missing_name, "secretName", "secretRef", "secretKeyRef"])
        offending_var = "spec.template.spec.volumes[*].secret.secretName / envFrom[*].secretRef.name"
        variable_val = f'"{missing_name}" (referenced Secret does not exist in manifest)'
        fix_summary = f"Either define Secret '{missing_name}' in this manifest or mark the reference optional: true."
        patch_yaml = (
            f"# Option A: Define the missing Secret\n"
            f"apiVersion: v1\nkind: Secret\nmetadata:\n  name: {missing_name}\ntype: Opaque\nstringData:\n  REPLACE_KEY: \"REPLACE_VAL\"\n\n"
            f"# Option B: Mark optional in {src_ref} (Line {src_line or '?'})\n"
            f"secretName: {missing_name}\noptional: true"
        )

    elif issue_type == "MISSING_CONFIGMAP":
        missing_name = details.get("missing_name", "")
        src_line = yaml_idx.find_line_for_token(src_entry, [missing_name, "configMapRef", "configMapKeyRef", "configMap"])
        offending_var = "spec.template.spec.volumes[*].configMap.name / envFrom[*].configMapRef.name"
        variable_val = f'"{missing_name}" (referenced ConfigMap does not exist in manifest)'
        fix_summary = f"Define ConfigMap '{missing_name}' or fix the Helm release-name prefix mismatch."
        patch_yaml = (
            f"apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: {missing_name}\ndata:\n  config.yaml: |\n    # your config here"
        )

    elif issue_type == "TARGET_PORT_MISMATCH":
        t_port = str(details.get("target_port", ""))
        exposed = details.get("workload_exposed_ports", [])
        exposed_str = ", ".join(str(p) for p in exposed) or "none"
        src_line = yaml_idx.find_line_for_token(src_entry, [f"targetPort: {t_port}", f"targetPort: \"{t_port}\"", "targetPort"])
        tgt_line = yaml_idx.find_line_for_token(tgt_entry, ["containerPort", "ports:"])
        offending_var = "spec.ports[*].targetPort vs. spec.template.spec.containers[*].ports[*].containerPort"
        variable_val = f"Service targetPort={t_port}, but {tgt_ref} only exposes [{exposed_str}]"
        suggested_port = exposed[0] if exposed else "<valid-container-port>"
        fix_summary = f"Change Service targetPort on Line {src_line or '?'} from {t_port} to {suggested_port}."
        patch_yaml = (
            f"# In {src_ref} (Line {src_line or '?'}):\n"
            f"ports:\n  - port: {t_port}\n    targetPort: {suggested_port}  # <-- must match containerPort in {tgt_ref}"
        )

    elif issue_type == "DANGLING_SELECTOR":
        unmatched = details.get("unmatched_selector", {})
        first_val = next(iter(unmatched.values()), "") if isinstance(unmatched, dict) else ""
        src_line = yaml_idx.find_line_for_token(src_entry, [str(first_val), "selector:"])
        offending_var = "spec.selector"
        variable_val = f"{json.dumps(unmatched)} (matches 0 Pod templates)"
        fix_summary = "Update spec.selector labels to match a workload's spec.template.metadata.labels."
        lbl_lines = "\n".join(f"  {k}: {v}" for k, v in unmatched.items()) if isinstance(unmatched, dict) else "  app: <workload-label>"
        patch_yaml = f"# Ensure target workload pod template includes:\nspec:\n  template:\n    metadata:\n      labels:\n{lbl_lines}"

    elif issue_type in ("MISSING_BACKEND_SERVICE", "BACKEND_PORT_MISMATCH"):
        svc_name = details.get("service_name", details.get("backend_service", ""))
        svc_port = details.get("service_port", details.get("backend_port", ""))
        src_line = yaml_idx.find_line_for_token(src_entry, [str(svc_name), str(svc_port), "backend:"])
        offending_var = "spec.rules[*].http.paths[*].backend.service"
        variable_val = f"service.name={svc_name}, port={svc_port}"
        fix_summary = "Point the Ingress backend to an existing Service name and declared Service port."
        patch_yaml = f"backend:\n  service:\n    name: {svc_name or '<existing-service>'}\n    port:\n      number: {svc_port or 80}"

    elif rule_id == "CR-HPA-PDB-001":
        min_rep = details.get("hpa_min_replicas", "?")
        min_avail = details.get("pdb_min_available", "?")
        src_line = yaml_idx.find_line_for_token(src_entry, [f"minReplicas: {min_rep}", "minReplicas"])
        tgt_line = yaml_idx.find_line_for_token(tgt_entry, [f"minAvailable: {min_avail}", "minAvailable"])
        offending_var = "HPA spec.minReplicas vs. PDB spec.minAvailable"
        variable_val = f"HPA minReplicas={min_rep} <= PDB minAvailable={min_avail} (0 voluntary disruptions allowed)"
        safe_replicas = (int(min_avail) + 1) if str(min_avail).isdigit() else "<minAvailable + 1>"
        fix_summary = f"Set HPA minReplicas >= {safe_replicas} (Line {src_line or '?'}) or lower PDB minAvailable (Line {tgt_line or '?'})."
        patch_yaml = (
            f"# Option A: Increase HPA minReplicas in {src_ref} (Line {src_line or '?'})\n"
            f"spec:\n  minReplicas: {safe_replicas}\n\n"
            f"# Option B: Allow 1 pod disruption in {tgt_ref} (Line {tgt_line or '?'})\n"
            f"spec:\n  maxUnavailable: 1"
        )

    return {
        "src_line": src_line,
        "tgt_line": tgt_line,
        "offending_var": offending_var,
        "variable_val": variable_val,
        "fix_summary": fix_summary,
        "patch_yaml": patch_yaml,
        "src_snippet": yaml_idx.render_snippet(src_line),
        "tgt_snippet": yaml_idx.render_snippet(tgt_line) if tgt_line and tgt_line != src_line else "",
    }

def _classify_node_role(resource_ref: str, side: str, conflict: dict) -> tuple[str, str]:
    """
    Returns (role_badge, clean_display_name) for any Kubernetes resource across all 4 rules.
    """
    rule_id = conflict.get("rule_id", "")
    issue_type = conflict.get("details", {}).get("issue_type", "")

    if resource_ref.startswith("Unmatched") or resource_ref == "None":
        if rule_id == "CR-SVC-DEP-001":
            return "UNMATCHED WORKLOAD", resource_ref
        return "MISSING TARGET RESOURCE", resource_ref

    parts = resource_ref.split("/")
    kind = parts[0] if parts else "Resource"
    short_name = "/".join(parts[1:]) if len(parts) > 1 else resource_ref

    if side == "left":
        role_map = {
            "CR-WL-CFG-001": f"CONSUMER WORKLOAD • {kind.upper()}",
            "CR-SVC-DEP-001": f"ROUTING SERVICE • {kind.upper()}",
            "CR-ING-SVC-001": f"EXTERNAL ENTRYPOINT • {kind.upper()}",
            "CR-HPA-PDB-001": f"AUTOSCALER POLICY • {kind.upper()}",
        }
        return role_map.get(rule_id, f"SOURCE • {kind.upper()}"), short_name

    # Right side (Target resource)
    if "MISSING" in issue_type:
        status_prefix = f"MISSING {kind.upper()}"
    elif rule_id == "CR-WL-CFG-001":
        status_prefix = f"EXTERNAL CONFIG • {kind.upper()}"
    elif rule_id == "CR-SVC-DEP-001":
        status_prefix = f"TARGET WORKLOAD • {kind.upper()}"
    elif rule_id == "CR-ING-SVC-001":
        status_prefix = f"BACKEND SERVICE • {kind.upper()}"
    elif rule_id == "CR-HPA-PDB-001":
        status_prefix = f"DISRUPTION BUDGET • {kind.upper()}"
    else:
        status_prefix = f"TARGET • {kind.upper()}"

    return status_prefix, short_name


def _build_dependency_svg(conflicts: list) -> str:
    """Builds a self-explanatory SVG dependency graph with Kubernetes roles and non-overlapping edges."""
    if not conflicts:
        return ""

    left_nodes: dict[str, tuple[str, str]] = {}
    right_nodes: dict[str, tuple[str, str, bool]] = {}

    for c in conflicts:
        src = c.get("source_resource", "Unknown Source")
        tgt = c.get("target_resource", "Unknown Target")
        if tgt == "None":
            tgt = f"Unmatched ({c.get('affected_workload', 'Zero Workloads')})"

        if src not in left_nodes:
            l_role, l_name = _classify_node_role(src, "left", c)
            left_nodes[src] = (l_role, l_name)

        is_missing = tgt.startswith("Unmatched") or "MISSING" in c.get("details", {}).get("issue_type", "")
        if tgt not in right_nodes:
            r_role, r_name = _classify_node_role(tgt, "right", c)
            right_nodes[tgt] = (r_role, r_name, is_missing)

    node_h = 62
    gap_y = 24
    pad_top = 46
    pad_bottom = 26
    max_nodes = max(len(left_nodes), len(right_nodes))
    svg_h = max(210, pad_top + pad_bottom + max_nodes * node_h + (max_nodes - 1) * gap_y)
    svg_w = 1000
    left_x, right_x, box_w = 24, 596, 380

    left_keys = list(left_nodes.keys())
    right_keys = list(right_nodes.keys())
    left_pos = {k: (left_x, pad_top + i * (node_h + gap_y)) for i, k in enumerate(left_keys)}
    right_pos = {k: (right_x, pad_top + i * (node_h + gap_y)) for i, k in enumerate(right_keys)}

    # Track parallel edges between the exact same (src, tgt) pair so badges never collide
    pair_counts: dict[tuple[str, str], int] = {}
    pair_seen: dict[tuple[str, str], int] = {}
    for c in conflicts:
        src = c.get("source_resource", "Unknown Source")
        tgt = c.get("target_resource", "Unknown Target")
        if tgt == "None":
            tgt = f"Unmatched ({c.get('affected_workload', 'Zero Workloads')})"
        pair_counts[(src, tgt)] = pair_counts.get((src, tgt), 0) + 1

    edges_svg = []
    for idx, c in enumerate(conflicts):
        src = c.get("source_resource", "Unknown Source")
        tgt = c.get("target_resource", "Unknown Target")
        if tgt == "None":
            tgt = f"Unmatched ({c.get('affected_workload', 'Zero Workloads')})"

        pair = (src, tgt)
        seen_idx = pair_seen.get(pair, 0)
        pair_seen[pair] = seen_idx + 1
        total_for_pair = pair_counts[pair]

        # Vertical spread when multiple conflicts link the same two nodes (e.g., Lines 240 & 245)
        spread = (seen_idx - (total_for_pair - 1) / 2.0) * 26 if total_for_pair > 1 else 0.0

        sx, sy = left_pos[src]
        tx, ty = right_pos[tgt]
        x1, y1 = sx + box_w, sy + node_h / 2 + (spread * 0.35)
        x2, y2 = tx - 7, ty + node_h / 2 + (spread * 0.35)
        cx1, cx2 = x1 + 95, x2 - 95

        sev = c.get("severity", "HIGH").upper()
        stroke = "#ef4444" if sev == "HIGH" else "#f59e0b"
        rid = html.escape(c.get("rule_id", ""))
        mid_x = (x1 + x2) / 2
        mid_y = (y1 + y2) / 2 + (spread * 0.55)

        edges_svg.append(f"""
            <g class="svg-edge" onclick="highlightConflict({idx})" style="cursor:pointer;">
                <path d="M {x1} {y1} C {cx1} {y1 + spread}, {cx2} {y2 + spread}, {x2} {y2}"
                      fill="none" stroke="{stroke}" stroke-width="2.4"
                      marker-end="url(#arrow-{sev.lower()})" />
                <rect x="{mid_x - 62}" y="{mid_y - 10}" width="124" height="20" rx="5"
                      fill="#0f172a" stroke="{stroke}" stroke-width="1.2" />
                <text x="{mid_x}" y="{mid_y + 4}" text-anchor="middle"
                      fill="#f8fafc" font-size="11" font-family="monospace" font-weight="bold">{rid}</text>
            </g>
        """)

    nodes_svg = [
        '<text x="24" y="24" fill="#38bdf8" font-size="11.5" font-weight="bold" letter-spacing="0.06em">DEPENDENT / SOURCE K8S RESOURCE</text>',
        '<text x="596" y="24" fill="#fca5a5" font-size="11.5" font-weight="bold" letter-spacing="0.06em">REFERENCED / TARGET K8S RESOURCE</text>',
    ]

    for raw_key, (x, y) in left_pos.items():
        role_lbl, short_name = left_nodes[raw_key]
        disp_name = short_name if len(short_name) <= 44 else short_name[:41] + "..."
        nodes_svg.append(f"""
            <g>
                <rect x="{x}" y="{y}" width="{box_w}" height="{node_h}" rx="8"
                      fill="#1e293b" stroke="#38bdf8" stroke-width="1.6" />
                <title>{html.escape(raw_key)}</title>
                <text x="{x + 14}" y="{y + 22}" fill="#38bdf8" font-size="10.5"
                      font-family="sans-serif" font-weight="bold" letter-spacing="0.04em">{html.escape(role_lbl)}</text>
                <text x="{x + 14}" y="{y + 44}" fill="#f8fafc" font-size="13"
                      font-family="monospace">{html.escape(disp_name)}</text>
            </g>
        """)

    for raw_key, (x, y) in right_pos.items():
        role_lbl, short_name, is_missing = right_nodes[raw_key]
        stroke = "#ef4444" if is_missing else "#94a3b8"
        role_color = "#fca5a5" if is_missing else "#cbd5e1"
        dash = 'stroke-dasharray="6,4"' if is_missing else ""
        disp_name = short_name if len(short_name) <= 44 else short_name[:41] + "..."
        nodes_svg.append(f"""
            <g>
                <rect x="{x}" y="{y}" width="{box_w}" height="{node_h}" rx="8"
                      fill="#1e293b" stroke="{stroke}" stroke-width="1.6" {dash} />
                <title>{html.escape(raw_key)}</title>
                <text x="{x + 14}" y="{y + 22}" fill="{role_color}" font-size="10.5"
                      font-family="sans-serif" font-weight="bold" letter-spacing="0.04em">{html.escape(role_lbl)}</text>
                <text x="{x + 14}" y="{y + 44}" fill="#f8fafc" font-size="13"
                      font-family="monospace">{html.escape(disp_name)}</text>
            </g>
        """)

    return f"""
    <div class="section-card">
        <div class="section-header">
            <h2>Broken Cross-Resource Dependency Graph</h2>
            <span class="hint">Click any rule badge on an edge to jump to its exact line number &amp; patch</span>
        </div>
        <div class="svg-wrapper">
            <svg viewBox="0 0 {svg_w} {svg_h}" width="100%" height="{svg_h}">
                <defs>
                    <marker id="arrow-high" markerWidth="10" markerHeight="10" refX="8" refY="3" orient="auto">
                        <path d="M0,0 L0,6 L9,3 z" fill="#ef4444" />
                    </marker>
                    <marker id="arrow-medium" markerWidth="10" markerHeight="10" refX="8" refY="3" orient="auto">
                        <path d="M0,0 L0,6 L9,3 z" fill="#f59e0b" />
                    </marker>
                </defs>
                {''.join(edges_svg)}
                {''.join(nodes_svg)}
            </svg>
        </div>
    </div>
    """

def visualize_single_manifest(
    results_file: str | Path = "evaluation_results.json",
    chart_name: str | None = None,
    yaml_file: str | Path | None = None,
    output_html: str | Path = "manifest_report.html",
    open_browser: bool = True,
) -> Path | None:
    """Generates a single-manifest diagnostic report with exact YAML line numbers & variable traces."""
    results_path = Path(results_file)
    if not results_path.exists():
        print(f"[ERROR] {results_path} not found.")
        return None

    with open(results_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    report = _extract_target_report(data, chart_name=chart_name)
    raw_chart_name = report.get("chart_name", "Kubernetes Manifest")
    resolved_yaml = _find_manifest_yaml(raw_chart_name, explicit_yaml=yaml_file)
    yaml_idx = YamlLineIndex(resolved_yaml)

    manifest_name = html.escape(raw_chart_name)
    yaml_path_display = html.escape(str(resolved_yaml.resolve())) if resolved_yaml else "Source YAML not located"
    total_resources = report.get("total_resources", 0)
    total_relationships = report.get("total_relationships", 0)
    crci_score = report.get("crci_score", 0.0)
    conflicts = report.get("conflicts", [])

    high_count = sum(1 for c in conflicts if c.get("severity", "").upper() == "HIGH")
    med_count = sum(1 for c in conflicts if c.get("severity", "").upper() == "MEDIUM")

    all_rules = sorted({c.get("rule_id", "") for c in conflicts if c.get("rule_id")})
    all_severities = sorted({c.get("severity", "").upper() for c in conflicts if c.get("severity")})

    graph_section = _build_dependency_svg(conflicts)

    if not conflicts:
        diagnostics_html = """
            <div class="clean-banner">
                <div class="clean-icon">&#10003;</div>
                <div>
                    <h3>No Cross-Resource Deadlocks or Conflicts Detected</h3>
                    <p>All parsed workload references, service selectors, ingress routes, and scaling/disruption budgets are mathematically consistent.</p>
                </div>
            </div>
        """
    else:
        cards = []
        for idx, c in enumerate(conflicts):
            sev = html.escape(c.get("severity", "HIGH").upper())
            rid = html.escape(c.get("rule_id", ""))
            cat = html.escape(c.get("category", ""))
            src = html.escape(c.get("source_resource", ""))
            tgt = html.escape(c.get("target_resource", ""))
            affected = html.escape(c.get("affected_workload", ""))
            desc = html.escape(c.get("description", ""))
            issue_type = html.escape(c.get("details", {}).get("issue_type", ""))

            diag = _diagnose_bug_location(c, yaml_idx)
            src_line_badge = f'<span class="line-badge">Line {diag["src_line"]}</span>' if diag["src_line"] else ""
            tgt_line_badge = f'<span class="line-badge">Line {diag["tgt_line"]}</span>' if diag["tgt_line"] else ""

            src_snippet_block = ""
            if diag["src_snippet"]:
                src_snippet_block = f"""
                <div class="snippet-box">
                    <div class="snippet-header">Source Context &mdash; <code>{src}</code> (Line {diag['src_line']})</div>
                    <div class="code-block">{diag['src_snippet']}</div>
                </div>
                """

            tgt_snippet_block = ""
            if diag["tgt_snippet"]:
                tgt_snippet_block = f"""
                <div class="snippet-box">
                    <div class="snippet-header">Target Context &mdash; <code>{tgt}</code> (Line {diag['tgt_line']})</div>
                    <div class="code-block">{diag['tgt_snippet']}</div>
                </div>
                """

            patch_block = ""
            if diag["patch_yaml"]:
                patch_block = f"""
                <div class="patch-box">
                    <div class="patch-header">Suggested YAML Patch</div>
                    <pre>{html.escape(diag['patch_yaml'])}</pre>
                </div>
                """

            details_pretty = html.escape(json.dumps(c.get("details", {}), indent=2))
            search_blob = html.escape(
                f"{rid} {cat} {src} {tgt} {affected} {desc} {issue_type} {diag['offending_var']} {diag['variable_val']} line {diag['src_line']}".lower()
            )

            cards.append(f"""
                <div class="conflict-card sev-{sev.lower()}" id="conflict-{idx}"
                     data-rule="{rid}" data-severity="{sev}" data-search="{search_blob}">
                    <div class="card-top">
                        <span class="badge badge-{sev.lower()}">{sev}</span>
                        <span class="rule-id">{rid}</span>
                        <span class="category">{cat}</span>
                        {f'<span class="subtype-tag">{issue_type}</span>' if issue_type else ''}
                        {src_line_badge}
                    </div>

                    <div class="edge-bar">
                        <div class="node-pill">
                            <span>Source Resource {src_line_badge}</span>
                            <code>{src}</code>
                        </div>
                        <div class="edge-arrow">&xrarr;</div>
                        <div class="node-pill">
                            <span>Target Resource {tgt_line_badge}</span>
                            <code>{tgt}</code>
                        </div>
                    </div>

                    <div class="trace-grid">
                        <div class="trace-item">
                            <span class="trace-label">Offending YAML Path / Variable</span>
                            <code class="trace-code">{html.escape(diag['offending_var'])}</code>
                        </div>
                        <div class="trace-item">
                            <span class="trace-label">Evaluated Value / Mismatch</span>
                            <code class="trace-val">{html.escape(diag['variable_val'])}</code>
                        </div>
                    </div>

                    <p class="desc">{desc}</p>

                    <div class="snippets-grid">
                        {src_snippet_block}
                        {tgt_snippet_block}
                    </div>

                    <div class="fix-box">
                        <strong>Root-Cause Fix:</strong> {html.escape(diag['fix_summary'])}
                    </div>

                    {patch_block}

                    <details class="raw-details">
                        <summary>Inspect Raw AST / Constraint Metadata</summary>
                        <pre>{details_pretty}</pre>
                    </details>
                </div>
            """)
        diagnostics_html = "".join(cards)

    rule_opts = "".join(f'<option value="{html.escape(r)}">Rule: {html.escape(r)}</option>' for r in all_rules)
    sev_opts = "".join(f'<option value="{html.escape(s)}">Severity: {html.escape(s)}</option>' for s in all_severities)

    filter_bar = ""
    if conflicts:
        filter_bar = f"""
        <div class="filter-bar">
            <input type="text" id="searchBox" oninput="filterCards()" placeholder="Filter by line number, variable name, resource, or keyword...">
            <select id="ruleSelect" onchange="filterCards()">
                <option value="">All Rules ({len(all_rules)})</option>
                {rule_opts}
            </select>
            <select id="sevSelect" onchange="filterCards()">
                <option value="">All Severities</option>
                {sev_opts}
            </select>
            <button class="btn-reset" onclick="resetFilters()">Reset</button>
            <span class="count-label" id="visibleLabel">Showing {len(conflicts)} of {len(conflicts)} issues</span>
        </div>
        """

    status_badge = (
        f'<span class="header-status fail">FAILED &bull; {len(conflicts)} Conflict(s)</span>'
        if conflicts else
        '<span class="header-status pass">PASSED &bull; 0 Conflicts</span>'
    )

    page_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Manifest Debug Audit: {manifest_name}</title>
<style>
    :root {{
        --bg: #0b1120; --surface: #131c31; --card: #1e293b; --border: #334155;
        --text: #f8fafc; --muted: #94a3b8; --accent: #38bdf8;
        --high: #ef4444; --med: #f59e0b; --pass: #10b981;
    }}
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); margin: 0; padding: 28px; }}
    .container {{ max-width: 1180px; margin: 0 auto; }}
    .top-header {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; flex-wrap: wrap; margin-bottom: 24px; }}
    .eyebrow {{ color: var(--accent); font-size: 0.8rem; font-weight: 700; text-transform: uppercase; letter-spacing: 0.08em; margin-bottom: 6px; }}
    h1 {{ margin: 0 0 6px 0; font-size: 1.55rem; word-break: break-all; }}
    .file-path {{ color: var(--muted); font-family: monospace; font-size: 0.83rem; }}
    .header-status {{ padding: 8px 16px; border-radius: 999px; font-weight: 700; font-size: 0.88rem; }}
    .header-status.fail {{ background: rgba(239,68,68,0.18); color: #fca5a5; border: 1px solid rgba(239,68,68,0.4); }}
    .header-status.pass {{ background: rgba(16,185,129,0.18); color: #6ee7b7; border: 1px solid rgba(16,185,129,0.4); }}

    .kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 14px; margin-bottom: 24px; }}
    .kpi {{ background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 16px; }}
    .kpi-label {{ color: var(--muted); font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.05em; }}
    .kpi-val {{ font-size: 1.8rem; font-weight: 700; margin-top: 6px; color: var(--text); }}
    .kpi-val.danger {{ color: var(--high); }}
    .kpi-val.warn {{ color: var(--med); }}
    .kpi-val.good {{ color: var(--pass); }}

    .section-card {{ background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 20px; margin-bottom: 24px; }}
    .section-header {{ display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; margin-bottom: 14px; }}
    .section-header h2 {{ margin: 0; font-size: 1.12rem; }}
    .hint {{ color: var(--muted); font-size: 0.84rem; }}
    .svg-wrapper {{ background: #0f172a; border: 1px solid var(--border); border-radius: 8px; overflow-x: auto; }}

    .filter-bar {{ display: flex; gap: 10px; flex-wrap: wrap; align-items: center; margin-bottom: 16px; }}
    input[type="text"], select {{
        background: var(--surface); border: 1px solid var(--border); color: var(--text);
        padding: 9px 12px; border-radius: 8px; font-size: 0.9rem;
    }}
    input[type="text"] {{ flex: 1; min-width: 240px; }}
    .btn-reset {{ background: rgba(239,68,68,0.15); border: 1px solid rgba(239,68,68,0.4); color: #fca5a5; padding: 9px 14px; border-radius: 8px; cursor: pointer; }}
    .count-label {{ color: var(--muted); font-size: 0.86rem; margin-left: auto; }}

    .conflict-card {{
        background: var(--surface); border: 1px solid var(--border); border-left: 5px solid var(--high);
        border-radius: 10px; padding: 20px; margin-bottom: 18px; transition: box-shadow 0.25s ease;
    }}
    .conflict-card.sev-medium {{ border-left-color: var(--med); }}
    .conflict-card.flash {{ box-shadow: 0 0 0 2px var(--accent); }}
    .card-top {{ display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 12px; }}
    .badge {{ padding: 3px 9px; border-radius: 4px; font-size: 0.75rem; font-weight: 800; }}
    .badge-high {{ background: var(--high); color: #fff; }}
    .badge-medium {{ background: var(--med); color: #0f172a; }}
    .rule-id {{ font-family: monospace; font-weight: 700; color: var(--accent); font-size: 0.95rem; }}
    .category {{ font-weight: 600; color: var(--text); }}
    .subtype-tag {{ background: #1e293b; border: 1px solid var(--border); color: #cbd5e1; padding: 2px 8px; border-radius: 4px; font-family: monospace; font-size: 0.76rem; }}
    .line-badge {{ background: rgba(239,68,68,0.22); border: 1px solid rgba(239,68,68,0.5); color: #fca5a5; padding: 2px 8px; border-radius: 4px; font-family: monospace; font-size: 0.78rem; font-weight: 700; }}

    .edge-bar {{ display: flex; align-items: center; gap: 14px; flex-wrap: wrap; background: #0f172a; padding: 10px 14px; border-radius: 8px; margin-bottom: 12px; }}
    .node-pill {{ display: flex; flex-direction: column; gap: 4px; }}
    .node-pill span {{ font-size: 0.72rem; text-transform: uppercase; color: var(--muted); display: flex; align-items: center; gap: 6px; }}
    .node-pill code {{ font-size: 0.88rem; color: #e2e8f0; }}
    .edge-arrow {{ color: var(--high); font-size: 1.3rem; font-weight: bold; }}

    .trace-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 10px; margin-bottom: 12px; }}
    .trace-item {{ background: #0b1120; border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; display: flex; flex-direction: column; gap: 4px; }}
    .trace-label {{ font-size: 0.72rem; text-transform: uppercase; color: var(--muted); letter-spacing: 0.04em; }}
    .trace-code {{ color: #38bdf8; font-size: 0.84rem; word-break: break-all; }}
    .trace-val {{ color: #fca5a5; font-size: 0.84rem; word-break: break-all; }}

    .desc {{ margin: 0 0 14px 0; color: #cbd5e1; line-height: 1.5; font-size: 0.94rem; }}

    .snippets-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(420px, 1fr)); gap: 12px; margin-bottom: 14px; }}
    .snippet-box {{ background: #090d16; border: 1px solid var(--border); border-radius: 8px; overflow: hidden; }}
    .snippet-header {{ background: #162032; padding: 7px 12px; font-size: 0.8rem; color: var(--muted); border-bottom: 1px solid var(--border); }}
    .code-block {{ padding: 8px 0; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 0.82rem; overflow-x: auto; }}
    .code-line {{ display: flex; padding: 1px 12px; white-space: pre; color: #94a3b8; }}
    .code-line.err-line {{ background: rgba(239,68,68,0.22); color: #ffffff; font-weight: 600; border-left: 3px solid var(--high); }}
    .ln {{ width: 42px; color: #64748b; user-select: none; flex-shrink: 0; }}
    .err-line .ln {{ color: #fca5a5; }}
    .marker {{ width: 16px; color: var(--high); font-weight: bold; flex-shrink: 0; }}

    .fix-box {{ background: rgba(56,189,248,0.08); border: 1px solid rgba(56,189,248,0.25); color: #bae6fd; padding: 10px 14px; border-radius: 6px; font-size: 0.88rem; margin-bottom: 10px; }}
    .patch-box {{ background: #090d16; border: 1px solid rgba(16,185,129,0.35); border-radius: 8px; margin-bottom: 10px; overflow: hidden; }}
    .patch-header {{ background: rgba(16,185,129,0.14); color: #6ee7b7; padding: 6px 12px; font-size: 0.78rem; font-weight: 700; text-transform: uppercase; }}
    .patch-box pre {{ margin: 0; padding: 12px; font-size: 0.83rem; color: #d1fae5; overflow-x: auto; }}

    .raw-details summary {{ cursor: pointer; color: var(--muted); font-size: 0.83rem; user-select: none; }}
    .raw-details pre {{ background: #0b1120; border: 1px solid var(--border); padding: 12px; border-radius: 6px; overflow-x: auto; font-size: 0.82rem; color: #94a3b8; margin-top: 8px; }}

    .clean-banner {{ display: flex; align-items: center; gap: 18px; background: rgba(16,185,129,0.1); border: 1px solid rgba(16,185,129,0.35); border-radius: 12px; padding: 24px; }}
    .clean-icon {{ width: 44px; height: 44px; border-radius: 50%; background: var(--pass); color: #0b1120; display: flex; align-items: center; justify-content: center; font-size: 1.5rem; font-weight: bold; flex-shrink: 0; }}
    .clean-banner h3 {{ margin: 0 0 4px 0; color: #6ee7b7; }}
    .clean-banner p {{ margin: 0; color: #cbd5e1; font-size: 0.93rem; }}
</style>
</head>
<body>
<div class="container">
    <div class="top-header">
        <div>
            <div class="eyebrow">Kubernetes Cross-Resource Static Analyzer &bull; Line-Level Debug Report</div>
            <h1>{manifest_name}</h1>
            <div class="file-path">Source: {yaml_path_display}</div>
        </div>
        {status_badge}
    </div>

    <div class="kpi-grid">
        <div class="kpi"><div class="kpi-label">Parsed Resources</div><div class="kpi-val">{total_resources}</div></div>
        <div class="kpi"><div class="kpi-label">Dependency Edges</div><div class="kpi-val">{total_relationships}</div></div>
        <div class="kpi"><div class="kpi-label">High Severity</div><div class="kpi-val {'danger' if high_count else 'good'}">{high_count}</div></div>
        <div class="kpi"><div class="kpi-label">Medium Severity</div><div class="kpi-val {'warn' if med_count else 'good'}">{med_count}</div></div>
        <div class="kpi"><div class="kpi-label">CRCI Risk Score</div><div class="kpi-val {'danger' if crci_score > 0 else 'good'}">{crci_score:.2f}</div></div>
    </div>

    {graph_section}

    <div class="section-header">
        <h2>Line-by-Line Diagnostic Findings &amp; YAML Patches</h2>
    </div>
    {filter_bar}
    <div id="cardsContainer">
        {diagnostics_html}
    </div>
</div>
<script>
function highlightConflict(idx) {{
    const el = document.getElementById('conflict-' + idx);
    if (!el) return;
    el.style.display = '';
    el.scrollIntoView({{ behavior: 'smooth', block: 'center' }});
    el.classList.add('flash');
    setTimeout(() => el.classList.remove('flash'), 1600);
}}

function filterCards() {{
    const q = (document.getElementById('searchBox')?.value || '').toLowerCase().trim();
    const rule = document.getElementById('ruleSelect')?.value || '';
    const sev = document.getElementById('sevSelect')?.value || '';
    const cards = document.querySelectorAll('.conflict-card');
    let shown = 0;

    cards.forEach(card => {{
        const okText = !q || card.dataset.search.includes(q);
        const okRule = !rule || card.dataset.rule === rule;
        const okSev = !sev || card.dataset.severity === sev;
        const show = okText && okRule && okSev;
        card.style.display = show ? '' : 'none';
        if (show) shown++;
    }});

    const lbl = document.getElementById('visibleLabel');
    if (lbl) lbl.textContent = `Showing ${{shown}} of ${{cards.length}} issues`;
}}

function resetFilters() {{
    if (document.getElementById('searchBox')) document.getElementById('searchBox').value = '';
    if (document.getElementById('ruleSelect')) document.getElementById('ruleSelect').value = '';
    if (document.getElementById('sevSelect')) document.getElementById('sevSelect').value = '';
    filterCards();
}}
</script>
</body>
</html>"""

    out_path = Path(output_html)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(page_html, encoding="utf-8")

    report_uri = out_path.resolve().as_uri()
    print(f"[OK] Single-manifest debug report saved to: {out_path.resolve()}")

    if open_browser:
        if _is_docker():
            print(f"[INFO] Open this report in your browser:\n       {report_uri}")
        else:
            webbrowser.open(report_uri)

    return out_path


if __name__ == "__main__":
    json_arg = sys.argv[1] if len(sys.argv) > 1 else "evaluation_results.json"
    chart_arg = sys.argv[2] if len(sys.argv) > 2 else None
    yaml_arg = sys.argv[3] if len(sys.argv) > 3 else None
    visualize_single_manifest(
        results_file=json_arg,
        chart_name=chart_arg,
        yaml_file=yaml_arg,
        open_browser=True,
    )