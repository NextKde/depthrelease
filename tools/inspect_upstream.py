"""Inspect upstream metadata; never download, execute, or silently upgrade models."""
import json
import os
from pathlib import Path
import re
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
catalog = json.loads((ROOT / "resources.json").read_text())


def api(path):
    request = urllib.request.Request("https://api.github.com/" + path, headers={
        "Accept": "application/vnd.github+json",
        "Authorization": "Bearer " + os.environ["GH_TOKEN"],
        "User-Agent": "NextKDE-resource-provenance",
    })
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


report = []
problems = []
seen = set()
for resource in catalog["resources"]:
    identifier = resource["id"]
    if identifier in seen or not re.fullmatch(r"[0-9a-f]{64}", resource["sha256"]):
        raise ValueError("Duplicate resource ID or invalid SHA-256")
    seen.add(identifier)
    repository = resource["repository"]
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repository):
        raise ValueError("Invalid upstream repository")
    record = {"id": identifier, "pinned_sha256": resource["sha256"],
              "bytes_verified": False, "mirror_url": resource["mirror_url"]}
    try:
        release = api(f"repos/{repository}/releases/tags/{resource['release_tag']}")
        asset = next((asset for asset in release["assets"] if asset["name"] == resource["asset_name"]), None)
        if asset is None:
            record["status"] = "pinned-asset-missing"
            problems.append(f"{identifier}: pinned asset is missing")
        else:
            record["asset"] = {key: asset.get(key) for key in
                ["id", "name", "size", "digest", "created_at", "updated_at", "browser_download_url"]}
            matches = asset["id"] == resource["asset_id"] and asset["size"] == resource["size_bytes"]
            digest = asset.get("digest")
            if digest and digest != "sha256:" + resource["sha256"]:
                matches = False
            record["status"] = "metadata-matches-pinned-baseline" if matches else "upstream-asset-changed"
            if not matches:
                problems.append(f"{identifier}: upstream asset metadata changed; review before changing the pin")
        latest = api(f"repos/{repository}/releases/latest")
        record["latest_repository_release"] = {key: latest.get(key) for key in
            ["tag_name", "published_at", "html_url", "body"]}
        commits = api(f"repos/{repository}/commits?per_page=1")
        record["latest_repository_commit"] = {"sha": commits[0]["sha"],
            "html_url": commits[0]["html_url"], "message": commits[0]["commit"]["message"]}
    except (urllib.error.URLError, TimeoutError, KeyError, IndexError) as error:
        record["error"] = str(error)
        problems.append(f"{identifier}: could not finish upstream inspection")
    report.append(record)

output = ROOT / "reports"
output.mkdir(exist_ok=True)
(output / "upstream-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
summary = ["## Upstream resource inspection", "", "| Resource | Result | Binary mirror |", "|---|---|---|"]
for record in report:
    summary.append(f"| {record['id']} | {record.get('status', 'inspection failed')} | "
                   f"{'available' if record['mirror_url'] else 'not archived yet'} |")
summary += ["", "Metadata comparison only; model bytes were not downloaded or verified.",
            "Repository releases/commits do not necessarily change the pinned model."]
summary += [f"- {problem}" for problem in problems]
text = "\n".join(summary) + "\n"
print(text)
if os.environ.get("GITHUB_STEP_SUMMARY"):
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as stream:
        stream.write(text)
raise SystemExit(bool(problems))
