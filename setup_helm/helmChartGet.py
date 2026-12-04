import json
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional

TARGET_CHART_COUNT = 500
PAGE_SIZE = 60  # Artifact Hub API max items per page
MAX_WORKERS = 8  # Concurrent downloads

SEARCH_API_URL = "https://artifacthub.io/api/v1/packages/search"
DETAIL_API_URL = "https://artifacthub.io/api/v1/packages/helm"

# Skip CRD-only or helper library packages that contain 0 operational workloads
SKIP_KEYWORDS = ("-crds", "crds", "common", "library", "helper", "mixin")

HEADERS = {
    "User-Agent": "K8s-CrossResource-Research-Analyzer/1.0",
    "Accept": "application/json",
}


def fetch_json(url: str, retries: int = 3) -> Optional[Dict[str, Any]]:
    """Fetches and parses JSON from Artifact Hub with simple retry/backoff."""
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=20) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(2.0 * (attempt + 1))
                continue
            return None
        except Exception:
            time.sleep(1.0 * (attempt + 1))
    return None


def discover_top_charts(target_count: int) -> List[Dict[str, Any]]:
    """
    Paginates through Artifact Hub's Helm search endpoint (kind=0, sorted by stars)
    until `target_count` valid packages are collected.
    """
    discovered: List[Dict[str, Any]] = []
    seen_ids = set()
    offset = 0

    print(f"=== Step 1: Querying Artifact Hub API for Top {target_count} Helm Charts ===")

    while len(discovered) < target_count:
        params = urllib.parse.urlencode({
            "kind": 0,           # 0 = Helm charts
            "sort": "stars",     # Most popular real-world charts first
            "deprecated": "false",
            "limit": PAGE_SIZE,
            "offset": offset,
        })
        data = fetch_json(f"{SEARCH_API_URL}?{params}")
        if not data:
            print(f"  [WARN] Stopping discovery early at offset={offset} (API unreachable).")
            break

        packages = data.get("packages") or []
        if not packages:
            break

        for pkg in packages:
            if len(discovered) >= target_count:
                break

            pkg_name = pkg.get("name", "")
            repo_info = pkg.get("repository") or {}
            repo_name = repo_info.get("name", "")
            repo_url = repo_info.get("url", "")

            if not pkg_name or not repo_name:
                continue

            uid = f"{repo_name}__{pkg_name}"
            if uid in seen_ids:
                continue

            # Filter out CRD-only or library helper charts
            if any(kw in pkg_name.lower() for kw in SKIP_KEYWORDS):
                continue

            seen_ids.add(uid)
            discovered.append({
                "uid": uid,
                "repo_name": repo_name,
                "repo_url": repo_url,
                "name": pkg_name,
                "version": pkg.get("version", ""),
                "stars": pkg.get("stars", 0),
                "official": repo_info.get("official", False),
                "verified_publisher": repo_info.get("verified_publisher", False),
            })

        print(f"  Discovered {len(discovered)}/{target_count} candidate charts (offset={offset})...")
        offset += PAGE_SIZE
        time.sleep(0.25)

    return discovered


def download_single_chart(pkg: Dict[str, Any], charts_dir: Path) -> Dict[str, Any]:
    """
    Resolves a package's `content_url` via Artifact Hub's detail endpoint and downloads
    its `.tgz` archive (falling back to `helm pull` for OCI registries).
    """
    uid = pkg["uid"]
    repo_name = pkg["repo_name"]
    pkg_name = pkg["name"]
    target_tgz = charts_dir / f"{uid}.tgz"

    if target_tgz.exists() and target_tgz.stat().st_size > 0:
        pkg["status"] = "cached"
        return pkg

    # 1. Fetch package detail to get direct archive content_url
    detail_url = f"{DETAIL_API_URL}/{urllib.parse.quote(repo_name)}/{urllib.parse.quote(pkg_name)}"
    detail = fetch_json(detail_url)
    content_url = (detail or {}).get("content_url", "")

    if content_url and content_url.startswith(("http://", "https://")):
        try:
            req = urllib.request.Request(content_url, headers={"User-Agent": HEADERS["User-Agent"]})
            with urllib.request.urlopen(req, timeout=30) as resp:
                archive_bytes = resp.read()
            if archive_bytes:
                target_tgz.write_bytes(archive_bytes)
                pkg["status"] = "downloaded_http"
                pkg["content_url"] = content_url
                return pkg
        except Exception:
            pass

    # 2. Fallback: Use `helm pull` (handles oci:// URLs or non-standard repo structures)
    repo_url = pkg.get("repo_url", "")
    if repo_url.startswith("oci://"):
        oci_ref = f"{repo_url.rstrip('/')}/{pkg_name}"
        cmd = ["helm", "pull", oci_ref, "--destination", str(charts_dir)]
    elif repo_url:
        cmd = ["helm", "pull", pkg_name, "--repo", repo_url, "--destination", str(charts_dir)]
    else:
        pkg["status"] = "failed_no_url"
        return pkg

    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode == 0:
        matches = sorted(charts_dir.glob(f"{pkg_name}-*.tgz"))
        if matches:
            matches[-1].replace(target_tgz)
            pkg["status"] = "downloaded_helm_pull"
            return pkg

    pkg["status"] = "failed"
    return pkg


def main():
    base_dir = Path(__file__).resolve().parent
    charts_dir = base_dir / "charts"
    charts_dir.mkdir(parents=True, exist_ok=True)

    candidates = discover_top_charts(TARGET_CHART_COUNT)
    print(f"\n=== Step 2: Downloading {len(candidates)} Chart Archives into {charts_dir} ===")

    results: List[Dict[str, Any]] = []
    success_count = 0

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = {
            executor.submit(download_single_chart, pkg, charts_dir): pkg
            for pkg in candidates
        }
        for idx, future in enumerate(as_completed(futures), start=1):
            pkg_result = future.result()
            results.append(pkg_result)
            if pkg_result.get("status", "").startswith(("downloaded", "cached")):
                success_count += 1

            if idx % 25 == 0 or idx == len(candidates):
                print(f"  Progress: {idx}/{len(candidates)} processed | {success_count} .tgz archives ready")

    # Save dataset provenance metadata for your empirical evaluation report
    metadata_path = base_dir / "dataset_metadata.json"
    with open(metadata_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "source": "Artifact Hub API (kind=0, sort=stars)",
                "target_count": TARGET_CHART_COUNT,
                "downloaded_count": success_count,
                "packages": results,
            },
            f,
            indent=2,
        )

    print(f"\n=== Done! {success_count}/{len(candidates)} charts saved to {charts_dir} ===")
    print(f"Dataset metadata exported to {metadata_path}")


if __name__ == "__main__":
    main()