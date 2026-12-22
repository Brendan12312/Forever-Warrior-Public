"""Measure the production review code and file policy during the Windows build."""
import json
import os
from pathlib import Path
import sys
import tempfile

import coverage

ROOT = Path(__file__).resolve().parents[1]
FLOORS = {"statements": 75, "branches": 65}


def gate(totals):
    metrics = {"statements": (totals["covered_lines"], totals["num_statements"]),
               "branches": (totals["covered_branches"], totals["num_branches"])}
    errors = []
    report = ["## Windows coverage", ""]
    for label, (hit, count) in metrics.items():
        minimum = FLOORS[label]
        if count <= 0 or 100 * hit < minimum * count:
            errors.append(label)
        report.append(f"- {label} {hit}/{count} ({100 * hit / max(1, count):.2f}%), minimum {minimum}%")
    text = "\n".join(report) + "\n"
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
            stream.write("\n" + text)
    if errors:
        raise SystemExit("Insufficient coverage for " + ", ".join(errors))


def main():
    names = (ROOT / "ci/files.txt").read_text(encoding="utf-8").splitlines()
    files = [str(ROOT / n) for n in names if n in {"ci/policy.py", "ci/relay.py", "ci/local_pr.py"} or
             (n.startswith("review/") and n.endswith(".py") and not Path(n).name.startswith("test_"))]
    if len(files) < 9:
        raise SystemExit("Missing coverage inputs")
    sys.path.insert(0, str(ROOT / "ci"))
    cov = coverage.Coverage(config_file=False, data_file=None, branch=True, include=files)
    cov.start()
    try:
        import check
        sys.argv = ["ci/check.py", "build"]
        check.main()
    finally:
        cov.stop()
    cov.report(morfs=files, show_missing=True, precision=2)
    with tempfile.TemporaryDirectory(prefix="fw-measure-") as folder:
        dest = Path(folder) / "report.json"
        cov.json_report(morfs=files, outfile=str(dest))
        report = json.loads(dest.read_text(encoding="utf-8"))
    if not report["meta"]["branch_coverage"] or len(report["files"]) != len(files):
        raise SystemExit("Incomplete coverage report")
    gate(report["totals"])


if __name__ == "__main__":
    main()
