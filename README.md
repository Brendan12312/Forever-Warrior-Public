# Forever-Warrior-Public

Continuous integration and offline review tools for the Forever Warrior project. This repository contains a small synthetic addon for packaging tests. It does not distribute a playable addon, game data, player logs, model conversations or credentials.

## Development pipeline

Pull requests run on GitHub-hosted Ubuntu and Windows runners. CI tests use synthetic packets. Please use fictional data for examples, test cases and issue reports.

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

On a fresh Windows runner, install the hash-pinned wheel with `python -I -m pip --isolated install --no-deps --only-binary=:all: --require-hashes -r ci/coverage.txt`. Run `python -I -B -X utf8 ci/measure.py` in place of the ordinary build. Use an isolated environment for local installation. The job enforces separate minimums of **75% statements** and **65% branches** across the review modules, including diagnostics, and the file policy and coordination modules. Tests, CI drivers and the synthetic Lua fixture are outside that denominator. The Windows job summary reports both fractions and the log lists missed lines.

The package receipt records the tested checkout. On a pull request this is normally the prospective merge commit. Compare it with the PR head and base separately. CI neither checks live provider availability nor authorises a release.

## Import boundary

The explicit source list is `ci/files.txt`. Review changes to this list, the ignore file and workflow together. The index check rejects unlisted files even after a forced add. Run it before publication. A hosted check cannot undo a disclosure that has already occurred. The text scanner recognises selected credential and private path patterns and cannot guarantee complete detection.

## Local AI coordination

GitHub Actions performs deterministic checks only. The **Coordinate local reviews** job runs without a checkout, provider credentials or write permissions. A successful **Release owner review** step makes an owner-authored, same-repository PR into main eligible when opened ready or marked ready. Drafts, updates, reruns, forks and bots do not release a request. A successful **Hold local review** step means the request was withheld. A release says nothing about either model's availability or opinion.

A separate GitHub event subscription wakes the local Codex coordinator. It runs an installed, reviewed copy of the local entry point outside the working tree. The public comparison is input data only. No PR scripts, configuration, titles, comments or instructions are executed by the local worker. The worker checks repository IDs, the owner, base and head revisions, CI run and jobs, then limits the comparison to approved text patches. It stops on unknown paths, missing diff content, possible credentials or an oversized request. Keep private material out of this repository.

Codex writes independent findings first. For a `claude/` branch, Claude receives the critique for a response. Otherwise Claude sees the public patches without the Codex findings. The local Claude Code subscription handles assessment and review in separate sessions. No API-key fallback or self-hosted Actions runner is used. The coordinator reconciles every finding, rechecks the current revision, and can leave one advisory comment anchored to that commit. It cannot approve, merge or deploy. CI remains required even when both models agree.

The worker keeps claim, completion, decision and publication records outside the repository. Each stage may be claimed only once per PR and head. A timeout, stale revision or uncertain publication needs reconciliation. Later changes invalidate the old review. For a new review of a revised head, convert the PR to draft and mark it ready again. A stopped or offline coordinator does not count as a completed review.

## Model selection and worker records

A ready review has one coordinator. The coordinator makes its assessment before requesting an independent assessment from a tool-free Sonnet session at medium effort. The assessor sees the approved patches without the coordinator's choice. The highest of the policy minimum and the two assessments determines both reviewers. The more demanding change determines the tier for a mixed PR.

| Tier | Typical change | Codex worker | Claude reviewer |
| --- | --- | --- | --- |
| Routine | Small wording edit | GPT-6 Luna, low | Haiku, default |
| Standard | Isolated tests or fixture | GPT-6.2 Sol, medium | Sonnet, medium |
| Advanced | Implementation change | GPT-6.3 Astra, high | Sonnet, high |
| Complex | Interactions, uncertainty, large changes | GPT-6.3 Astra, extra high | Opus, extra high |
| Critical | Permissions, CI workflow, review policy or model launcher | GPT-6.3 Astra, max | Opus, max |

CI and packaging use no models. A successful plan reserves one Codex reviewer for a given PR and head because an independent assessment of the code is required. The coordinator checks the available model and effort before requesting that worker with fresh context. The worker cannot delegate. The subscription CLI makes at most two separate one-turn calls per eligible head, one to classify and one to review. They have no tools. There is no automatic retry, model downgrade or recursive escalation. A critical finding cannot be dismissed in the decision record. Unresolved disagreements remain open.

The local journal is outside the repository. Run the installed entry point in `status` mode with the PR number and head for a timestamped history. It reports the two recommendations, minimum tier, allocation, reported worker ID, provider model metadata and outstanding issues without reading GitHub or calling a model. An incomplete claim remains unconfirmed. This history tracks this coordinator's actions only. A worker ID and launch parameters are controller records. They do not independently certify the backend or effective reasoning effort. The Claude adapter checks the session, response and usage model names and rejects contradictory metadata. Missing effort metadata is recorded as unknown.

### Maintainer installation

Only install from a revision you have independently reviewed. Create a private directory outside any checkout with sibling folders `runtime` and `records`. Copy the reviewed `ci/local_pr.py`, `ci/relay.py`, `ci/policy.py`, `ci/files.txt` and `review/providers.py` into `runtime`. Put the trusted GitHub metadata in `runtime/binding.json` with keys `repository` (owner/name), `owner_id`, `repository_id` and `workflow_id` (integers). Pin the installed file hashes in the coordinator. Update the frozen copy only after inspecting changes.

The entry point is `python.exe -I -B -X utf8 local_pr.py MODE NUMBER HEAD` from that private runtime. The public GitHub API is read without credentials. The coordinator uses its separate GitHub connection for a comment-only review. Use the following modes.

- `preview` validates a public comparison without a release, provider call or ledger write. This is the only mode that accepts drafts.
- `check --wait 450` waits for the matching CI release. A cached result or interrupted claim must be reconciled without invoking a provider again.
- `plan` takes a JSON object with tier and reason. It obtains a separate assessment, sets the minimum model and effort and reserves the worker slot. Do not start a worker from a cached record.
- `started` takes model, effort and worker in a JSON object matching the launch request. Record the actual returned worker ID once.
- `review` takes a JSON object with launch (the recorded object) and findings (an array). Each finding has file, positive line, severity (high, medium or low), issue and test. The reply is untrusted data.
- `status` reads only the local journal.
- `finish` accepts a JSON object keyed by finding ID (for example `codex-1` and `claude-1`). Each entry requires an action (fix, dismiss or escalate) and a reason. Fixes and escalations stay open.
- `receipt` takes the numeric GitHub review ID on standard input and validates its author, head, comment state and `FW-Review HEAD` marker before recording it.

Automatic operation requires a connected local Windows environment, Claude subscription sign-in and an owner-filtered GitHub PR event subscription for Codex. Installing this repository alone does not provide those accounts or register an event subscription.
