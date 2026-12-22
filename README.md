# Forever-Warrior-Public

Continuous integration and offline review tools for the Forever Warrior project. This repository contains a small synthetic addon for packaging tests. It does not distribute a playable addon, game data, player logs, model conversations or credentials.

## Development pipeline

Pull requests run on GitHub-hosted Ubuntu and Windows runners. Reviews use synthetic packets. Please use fictional data for examples, test cases and issue reports.

## Verification

The GitHub Actions workflow runs on pull requests, merge queues, pushes to main and manual dispatch once the workflow is on the default branch. The read-only workflow checks every Git index path and file, exercises failure cases, runs the Windows broker scenarios, and packages the reviewed tools. A second Windows runner downloads the package, checks the source revision, hashes and exact members, then runs the scenarios from the extracted bytes.

Use **Required checks** as the single required status when configuring branch rules. A workflow definition on its own does not prevent a merge. Seven-day workflow artifacts are for verification. This workflow has no deployment or automatic merge step.

## Local equivalent

Run in a clean Windows checkout with Git and Python 3.11 or later. The hosted jobs select Python 3.13.17. The basic checks below use the Python standard library. The hosted build uses coverage.py for the same tests.

```powershell
python.exe -I -B -X utf8 ci/check.py policy
python.exe -I -B -X utf8 ci/check.py build
python.exe -I -B -X utf8 ci/check.py verify
```

The build writes a deterministic ZIP and receipt under `dist/`. A subsequent build rejects conflicting previous output. Use an empty checkout for another revision. The review suite uses synthetic provider responses. It does not sign in, submit model prompts or require API keys.

For a local, read-only inspection of a flat interface 16001 addon, run `python.exe -I -B -X utf8 ci/check.py addon --folder PATH`. It checks TOC entries, filenames and packaging. It cannot establish Lua behaviour or actual gameplay.

## Local pre-commit checks

On Windows x64 with Python 3.11 or 3.13, review the checkout and run the following once per clone.

```powershell
python.exe -I -B -X utf8 ci/lint.py install
git hook run pre-commit
```

The installer stores a copy of the reviewed validation code and two SHA-256 verified tool archives inside this clone's Git directory. It leaves existing third-party hooks alone. Repeat installation after reviewing changes to the validator or allowlist. The hook checks the actual Git index, including partial commits. It reads the staged text as data and runs Ruff and actionlint on an isolated copy. It does not contact providers, edit staged files or fetch dependencies at commit time. Local hooks can be bypassed. Check every unpublished commit before pushing history.

The Linux policy job runs those linters from independently verified downloads. Ruff checks Pyflakes, selected import and syntax errors, Bugbear and Pylint errors. actionlint checks the workflow definition. Each tool must succeed.

## Coverage and evidence

On a fresh Windows runner, install the hash-pinned wheel with `python -I -m pip --isolated install --no-deps --only-binary=:all: --require-hashes -r ci/coverage.txt`. Run `python -I -B -X utf8 ci/measure.py` in place of the ordinary build. Use an isolated environment for local installation. The job enforces separate minimums of **75% statements** and **65% branches** across the review modules, including diagnostics, and `ci/policy.py`. Tests, CI drivers and the synthetic Lua fixture are outside that denominator. The Windows job summary reports both fractions and the log lists missed lines.

The package receipt records the tested checkout. On a pull request this is normally the prospective merge commit. Compare it with the PR head and base separately. CI neither checks live provider availability nor authorises a release.

## Import boundary

The explicit source list is `ci/files.txt`. Review changes to this list, the ignore file and workflow together. The index check rejects unlisted files even after a forced add. Run it before publication. A hosted check cannot undo a disclosure that has already occurred. The text scanner recognises selected credential and private path patterns and cannot guarantee complete detection.
