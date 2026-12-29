"""Read-only offline projection check. No network, model, gate or database calls."""
import argparse
from collections import Counter
import json
from pathlib import Path

from spechub_server.services.quality_aggregator import aggregate


def replay(track):
    runs = []
    for p in (track / ".receipts").glob("*.json"):
        data = json.loads(p.read_text())
        if data.get("role") in ("development", "code-review"):
            runs.append(data)
    for d in runs:
        if d["role"] == "development":
            dev_only = aggregate(d, {}, {}, {}, stale=["development"])
            assert dev_only["development"] == d.get("spec_compliance", [])
            print(d["execution_id"], "self-checks", len(dev_only["development"]), "has snapshot", bool(d.get("code_tree_sha")))
    tests = [json.loads(p.read_text()) for p in track.glob("03-test/*/test-result.json")]
    for data in sorted(tests, key=lambda d: d["generated_at"]):
        snap = data["baseline"]["code_tree_sha"]
        def match(role):
            found = [d for d in runs if d["role"] == role and d.get("code_tree_sha") == snap]
            return found[0] if len(found) == 1 else {}
        dev, review = match("development"), match("code-review")
        projection = aggregate(dev, review, data, {})
        assert projection == aggregate(dev, review, data, {})
        counts = Counter(c["status"] for c in data["cases"])
        assert projection["counts"] == counts == Counter(data["counts"])
        sources = [s for g in projection["issues"] for s in g["sources"]]
        for finding in data["findings"]:
            assert any(s["role"] == "test-analysis" and s["id"] == finding["id"] for s in sources)
        assert sum(s["role"] == "code-review" for s in sources) == len(review.get("open_findings", []))
        print(data["story_key"], data["execution_id"], "dev", bool(dev), "review", bool(review),
              "opinions", projection["review_count"], "findings", projection["finding_count"],
              "cases", len(data["cases"]), "mismatch", counts["MISMATCH"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("track", type=Path, nargs="+")
    for path in parser.parse_args().track:
        replay(path)
