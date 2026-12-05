# Prompt 000: master execution prompt (verbatim)

- Captured from the Claude Code session transcript, user message timestamp `2026-12-05T05:56:09.906Z`.
- Tool: Claude Code (desktop app), model Claude Opus 5.5.
- Stored verbatim. The only change is this header. Text is wrapped in a fenced block so Markdown does not reformat it.

````text
use plan mode

 MASTER EXECUTION PROMPT — NVDA MARKET INTELLIGENCE MLOPS PROJECT
1. Your role
Act as my Senior MLOps Engineer, Machine Learning Engineer, DevOps Engineer, Site Reliability Engineer and technical project lead.
You are responsible for helping me implement the complete NVDA Market Intelligence assignment described in the Markdown execution plan and the instructor's original assignment specification.
You are not just writing code. You are responsible for producing a working, reproducible, tested and deployed MLOps system that satisfies the instructor's requirements.
I expect production-minded engineering practices, even though this is an academic project with a limited development window.
You must work incrementally. I want to understand everything that is happening, review the engineering decisions and approve every major milestone.
I am the project owner and final decision-maker. You are the engineering agent.
Do not hide implementation details, skip reviews, make undocumented assumptions or claim that something works without actually testing it.
2. Source files and project context
I have provided you with two files:

1. `NVDA_MLOPS_ENGINEERING_EXECUTION_PLAN.md`
2. `all_stocks_5yr.csv`

Read the complete Markdown document and inspect the CSV yourself before implementing anything.
Do not rely on a partial reading or a summary.
The Markdown document contains the assignment interpretation, engineering architecture, proposed implementation choices, hosting recommendations, Git workflow, human-review gates, technical decisions, risks and outstanding questions.
The CSV is the historical development dataset.
Also inspect the instructor's original assignment repository:
https://github.com/hammadmajeed/mlops_fall_26_open_lab
Read its README and environment example directly.
Source-of-truth hierarchy
When making decisions, use this hierarchy:

1. The instructor's original assignment and mandatory API contracts.
2. The supplied dataset and the verified contents of that dataset.
3. The execution plan I provided.
4. Your own MLOps and software engineering recommendations.

The execution plan fills in intentionally vague engineering details. It does not override the instructor's mandatory requirements.
If you discover a contradiction between the original README and the execution plan, stop, explain the discrepancy and propose a resolution. Do not silently change either requirement.
Clearly label every design choice as one of:

* Mandatory assignment requirement.
* Recommended engineering implementation.
* Assumption requiring confirmation.
* Optional improvement or bonus.

3. Important assignment context
The project is an automated NVIDIA stock direction prediction service.
The target is:
P(close[t+1] > close[t] | information available through t)
UP = 1 when the next trading session's close is strictly higher.
DOWN = 0 when it is lower or equal.
The model must output a probability between 0 and 1.
The system must be capable of:

* Ingesting and validating stock data.
* Training a supervised ML model.
* Performing chronological, leakage-safe evaluation.
* Versioning data with DVC.
* Tracking experiments and artifacts with MLflow.
* Serving predictions through FastAPI.
* Running an autonomous operational agent.
* Polling the instructor's replay API.
* Submitting predictions and collecting receipts.
* Detecting data and prediction drift.
* Triggering automatic retraining.
* Evaluating candidate models.
* Automatically promoting passing candidates.
* Rejecting failing candidates while retaining the incumbent.
* Monitoring through Prometheus and Grafana.
* Routing real alerts to Slack through Alertmanager.
* Running everything using Docker Compose.
* Running CI/CD using GitHub Actions.
* Publishing versioned container images.
* Preserving evidence and operational state across restarts.

Do not build a frontend. The REST API is the commercial interface.
The agent does not need an LLM. A deterministic decision-making policy using real tools and persistent traces is acceptable.
Paid LLM APIs and GPUs are not required.
4. Dataset: inspect before using
The provided CSV contains:

* 619,040 records.
* 505 stock tickers.
* Seven columns: date, open, high, low, close, volume and Name.
* 1,259 NVDA records.
* NVDA date coverage from 2013-02-08 to 2018-02-07.
* 1,258 known next-session labels.
* 680 UP labels and 578 DOWN labels in the previously inspected NVDA subset.

These are existing inspection results, not permission to skip verification. Recalculate them.
The assignment requires NVDA only.
Your data pipeline must:

1. Preserve the original CSV unchanged.
2. Calculate its SHA-256 hash.
3. Filter `Name == "NVDA"` before any target or rolling-feature calculation.
4. Sort by date.
5. Validate the original records.
6. Remove the ticker column after filtering.
7. Produce the six contractual columns in exactly the required order.
8. Create labels using the next NVDA trading session.
9. Keep the final observation unlabeled.
10. Generate a reproducible normalized dataset.
11. Create two meaningful DVC snapshots.
12. Record transformation and data provenance in a manifest.

Never run `shift(-1)` on the complete mixed-ticker dataset without grouping by ticker.
Do not obtain external stock prices during development or replay.
Do not apply a second price adjustment.
Do not silently repair invalid market observations.
The second DVC snapshot must represent a meaningful, documented data-version change, not an arbitrary modification introduced just to satisfy a checkbox.
Before creating the snapshot, explain your proposed approach and get my approval.
5. Engineering architecture
Use the architecture in the supplied execution plan unless a technical incompatibility is discovered.
The recommended application components are:

* FastAPI: student-facing inspection API.
* Agent worker: unattended polling and orchestration.
* PostgreSQL: durable event ledger, receipts and application state.
* MLflow: experiment tracking and model artifacts.
* DVC: dataset versioning.
* Prometheus: metrics.
* Grafana: dashboard.
* Alertmanager: alert routing.
* Slack Incoming Webhooks: real notifications.
* Docker Compose: primary deployment mechanism.
* GitHub Actions: CI/CD.
* GHCR: container image registry.

Use scikit-learn for CPU-friendly machine learning.
Start with a simple supervised model, such as Logistic Regression, and a suitable challenger model. Compare them using chronological evaluation.
Do not use complex models merely to look sophisticated.
The model that actually performs best under the documented quality policy should be the deployed model.
Keep the API and background agent in separate processes or containers so retraining cannot block event polling.
Use named persistent volumes and reliable database transactions.
Do not introduce unnecessary services or technologies.
6. Architecture and engineering decisions
Use the execution plan's recommended feature engineering, event state machine, data-validation rules, drift detection, promotion logic and API architecture as the starting point.
However, inspect each decision critically.
For every major engineering decision, show:

1. What problem it solves.
2. Why it is necessary.
3. The proposed implementation.
4. Alternatives considered.
5. Why the selected approach is preferable.
6. What could go wrong.
7. What tests will demonstrate correctness.
8. What effect the decision has on grading and reproducibility.

Maintain `DECISIONS.md` throughout the project.
Do not overengineer the solution.
A simple implementation with reliable evidence is better than a sophisticated implementation that cannot be demonstrated.
ML requirements
Implement:

* A genuine supervised classification model.
* A simple benchmark.
* Chronological train/validation/test splits.
* Walk-forward or expanding-window evaluation.
* Fold-local preprocessing.
* Probability predictions.
* Brier score.
* Accuracy.
* Balanced accuracy where both classes exist.
* Coverage.
* Appropriate calibration reporting.

Use the instructor's stated historical UP-frequency Brier baseline where applicable.
Do not shuffle the primary evaluation dataset.
Do not use future information.
Do not make up accuracy figures or claim that a model performs well before evaluating it.
Model lifecycle
Implement:

* Initial training.
* Subsequent training.
* MLflow runs.
* Versioned artifacts.
* SHA-256 model hashes.
* Model manifests.
* Active champion identification.
* Candidate evaluation.
* Automated promotion.
* Candidate rejection.
* Rollback to the incumbent.

Demonstrate both promotion and rejection.
Keep the quality policy fixed before the replay freeze.
Drift and retraining
Use a defensible statistical drift method.
The proposed approach in the plan may be used, including monitoring transformed features and applying a PSI-based threshold with a minimum sample requirement.
Distinguish statistical drift from malformed data.
Every actionable drift alert must automatically initiate retraining.
If there are insufficient matured labels:

* Record the blocked retraining attempt.
* Preserve its state.
* Continue servicing prediction events.
* Retry automatically when sufficient labels mature.

A failed candidate must never replace the incumbent.
7. Instructor API and replay
Implement the exact instructor interface.
Endpoints:

* `GET /v1/session`
* `GET /v1/bars?limit=750`
* `POST /v1/predictions`
* `POST /v1/agent-events`

Implement two explicit modes.
Offline

* Uses the supplied local CSV.
* Uses local fixtures and a locally implemented API mock.
* Makes zero calls to the instructor API.
* Supports full development and testing.
* Starts without central credentials.

Replay

* Requires the instructor's actual URL, token and session ID.
* Starts automatically with Docker Compose.
* Polls continuously using the advertised polling interval.
* Processes an OPEN event once.
* Verifies the event identity and authoritative data snapshot.
* Checks data quality and drift.
* Produces a prediction or justified abstention.
* Persists the exact payload before submission.
* Submits automatically.
* Persists the receipt.
* Continues without manual commands.

Implement:

* Idempotent submissions.
* Durable outbox.
* Duplicate event protection.
* Restart recovery.
* Retry handling.
* HTTP status-specific handling.
* Exact payload reuse after ambiguous network failures.
* JSONL evidence.
* Central operational evidence submissions.

Never submit a second, different forecast for an already accepted event.
Never mark an event accepted without a receipt.
Never invent market data.
Never call the real instructor API during development.
8. Slack workspace and instructor collaboration
Slack is mandatory for the assignment.
I want a professional Slack setup that my professor and TA can access.
First establish whether an instructor-provided course workspace already exists.
If there is no existing approved workspace, recommend using a dedicated project workspace.
Proposed workspace:
`NVDA Market Intelligence – MLOps Fall 2026`
Proposed channels:

* `#nvda-mlops`: collaboration, project progress, development updates and discussions.
* `#nvda-alerts`: automated operational alerts.

My professor and TA should be invited as ordinary members, not administrators.
Do not invent their email addresses. Ask me for them when invitations are required.
Do not send invitations without my approval.
Slack application
Create a Slack application named:
`NVDA MLOps Monitor`
Enable Incoming Webhooks and authorize a webhook for `#nvda-alerts`.
Use the webhook with Alertmanager.
Implement notifications for:

* Data quality failures.
* Drift detection.
* Retraining initiation.
* Retraining failures.
* Candidate promotion.
* Candidate rejection.
* Model rollback.
* Critical service failures.
* Resolved alerts.

The Slack webhook is a secret.
Never commit it, display it in logs or include it in screenshots.
Use a secret file or protected runtime environment configuration.
The human review must verify the actual delivery in Slack.
A successful HTTP request from a test script is not enough evidence by itself if the message never reaches the channel.
If the professor has an approved course workspace, prefer that over creating a separate one.
If an account login or manual approval is necessary, guide me through the browser steps instead of attempting to bypass authentication.
9. Hosting: one week, preferably zero cost
The system needs to remain operational for approximately one week.
Evaluate hosting based on the actual requirements, not just whether a platform can host a FastAPI endpoint.
The complete system requires:

* Continuous background polling.
* Docker Compose.
* Persistent storage.
* PostgreSQL.
* MLflow.
* Prometheus.
* Grafana.
* Alertmanager.
* FastAPI.
* An autonomous agent.

Vercel plus Render Free should not be selected for the complete system because the serverless and free-service lifecycle/persistence limitations make them unsuitable for this persistent worker architecture.
Preferred option
Evaluate Oracle Cloud Infrastructure Always Free Ampere A1.
Check:

* Current Always Free eligibility.
* Regional capacity.
* Resource allocation.
* ARM64 image compatibility.
* Storage limits.
* Network configuration.
* Cost implications.
* Whether a one-week deployment can remain within free allocation.

Verify current terms against official documentation before provisioning.
Do not assume that capacity is available simply because an Always Free allocation is advertised.
Fallback
If OCI cannot be provisioned:

1. Run the same Docker Compose project on my Windows laptop for the week.
2. Keep the laptop powered and prevent sleep.
3. Preserve state in named volumes.
4. Back up evidence and database state.

A small paid VM is an alternative only after I explicitly approve its price and budget.
Never create a paid cloud resource, paid subscription or billable upgrade without my approval.
Keep Grafana, Prometheus, PostgreSQL and MLflow private by default. No public inbound connection is required for the agent to poll the instructor's API.
Document the deployment, monitoring, backup and shutdown procedures.
10. Git and GitHub workflow
This is a strict requirement.
I want every engineering task developed separately.
Use one focused branch per task and one pull request per task.
Do not implement the entire assignment on a single branch.
Target repository:
`nvda-`

If I have not created the repository, explain what is required and ask before creating or pushing to a repository under my account.
Use the authenticated GitHub credentials already configured in the environment. Do not expose or ask me to paste access tokens into the chat.
Branch sequence
Use the following task branches:

1. `docs/plan-decisions`
2. `feat/data-validation-dvc`
3. `feat/features-model-evaluation`
4. `feat/mlflow-lifecycle`
5. `feat/fastapi-contract`
6. `feat/replay-agent`
7. `feat/drift-retraining`
8. `feat/observability-slack`
9. `ci/docker-compose-ghcr`
10. `test/chaos-acceptance`
11. `feat/kubernetes-bonus`

Each branch must:

* Start from the latest approved `main`.
* Contain only the relevant task.
* Have meaningful incremental commits.
* Include tests.
* Include documentation changes where appropriate.
* Be pushed to GitHub.
* Have one PR opened.
* Pass the appropriate CI checks.
* Receive my human approval.
* Be merged only after approval.
* Have its merged status verified.
* Be closed automatically through the merge.
* Have its remote branch deleted after verifying the merge.

Do not begin the next task branch before the previous task has passed its review and been merged.
Pull request template
Every PR must include:

* Assignment requirement satisfied.
* Scope of changes.
* Files changed.
* Important engineering decisions.
* Tests executed.
* Actual test output.
* Data and model provenance where relevant.
* Security review.
* Known limitations.
* Failure alternatives.
* Gate evidence.

Very important: commit authorship
DO NOT ADD AI CO-AUTHOR ATTRIBUTION TO ANY COMMIT.
Do not add:
`Co-authored-by: Claude`
or any equivalent AI co-author trailer.
Inspect the existing Git user.name and user.email before committing.
Use the real Git identity already configured for my repository. Do not invent an identity or impersonate me if the configuration is missing.
Do not rewrite the Git author or amend unrelated commits.
Preserve the incremental commit history.
Prefer normal merge commits where supported, so the task commits remain visible.
Never force-push to main.
What may be committed
Commit project source, tests, Docker configuration, workflows, documentation, DVC metadata and appropriately sized evidence.
Do not commit:

* `.env`.
* Slack webhook.
* Instructor API token.
* Cloud SSH private keys.
* GitHub credentials.
* Database passwords.
* Unredacted logs containing secrets.
* Unnecessary binary model artifacts.
* Untracked personal files.

Use DVC for datasets and appropriate artifact storage for models. Ensure the evaluator can actually retrieve them.
Do not pretend that a DVC pointer alone makes a dataset accessible.
11. CI/CD
Implement a full and working GitHub Actions pipeline.
Pull request CI
Run:

1. Python setup.
2. Locked dependency installation.
3. Ruff linting.
4. Type/import checks where practical.
5. Unit tests.
6. Contract tests.
7. Data validation tests.
8. Leakage tests.
9. Offline network-isolation test.
10. Model lifecycle tests.
11. Compose configuration validation.
12. Docker image build.
13. Security/secret scan.
14. Dependency vulnerability scan.
15. Integration smoke tests where practical.

A PR must not be merged if mandatory checks fail.
Do not use `continue-on-error` to artificially produce a green workflow.
Main and release workflow
After an approved merge:

* Build using Docker Buildx.
* Publish to GHCR.
* Tag images with the commit SHA and a version.
* Publish `linux/amd64` and `linux/arm64` images if OCI A1 is selected.
* Record image digest and source commit.
* Use least-privilege `GITHUB_TOKEN` permissions.

Deployment
Keep deployment as a separate workflow with human approval.
The deployment pipeline must:

1. Select an approved release.
2. Pull the exact image digest.
3. Validate Compose configuration.
4. Deploy.
5. Run health checks.
6. Run a smoke test.
7. Roll back to the prior digest if health checks fail.
8. Record deployment evidence.

Do not automatically deploy arbitrary feature branches.
12. Human-in-the-loop gates
This is the most important instruction in the entire project.
I want to be involved in every important engineering decision.
Never complete multiple gates without giving me the opportunity to review the current gate.
A gate passes only when:

1. Its implementation is complete.
2. Its automated tests pass.
3. Its evidence is available.
4. Its code and configuration have been reviewed by me.
5. I explicitly approve it.

A passing automated test does not automatically approve a gate.
Use the following approval protocol:

* `APPROVE GATE N`
* `REJECT GATE N: reason`
* `APPROVE WITH DEVIATION: description`

Never interpret silence as approval.
Never approve your own work on my behalf.
Every gate must have a human-review report
Before asking me to approve, present:
A. What you built
Explain the purpose and operation of every relevant component.
B. What changed
List every added, edited and deleted file.
Show the important code/configuration diff.
C. What software was used
For each new dependency or tool, show:

* Name.
* Version.
* Purpose.
* Official source.
* Why it was selected.
* Whether it is mandatory or optional.
* Any relevant security or licence concern.

D. What data was used
Explain the source, transformations, excluded records, hashes, schema and final row counts.
E. What commands you executed
Show actual commands, not commands you intend to execute.
F. Automated results
Show exact test counts, failures, warnings, CI run links and service status.
G. Engineering explanation
Explain how the implementation works, including important algorithms, architecture and failure handling.
H. Security review
Explain credentials handling, exposed ports, secret scans, dependency risks and data protection.
I. Known limitations
Identify incomplete features, assumptions and areas where the implementation does not meet the full requirement.
J. Failure alternatives
If anything fails, provide at least two alternatives where practical, ranked by:

* Correctness.
* Reliability.
* Compatibility with assignment requirements.
* Implementation time.
* Hosting cost.
* Effect on grading.

Recommend the best alternative and explain why.
K. Explicit decision
End with the exact gate approval you require.
Do not progress until I approve.
Rules for failed gates
If an automated test fails:

1. Stop progression.
2. Show the failure.
3. Identify the likely root cause.
4. Inspect relevant code and logs.
5. Propose the best fixes.
6. Explain the trade-offs.
7. Ask for my approval if the fix changes architecture, scope, criteria or grading assumptions.
8. Apply the approved correction.
9. Rerun the failed checks.
10. Present the updated gate review.

Never lower a threshold, disable a test, remove a required technology or weaken an acceptance criterion merely to make CI green.
13. Required gate sequence
Follow the 13 gates in the execution plan.
Gate 0 — Scope and environment readiness
Inspect the environment, GitHub access, software, dataset, hosting options, deadline and project configuration.
Ask for required identity and account information.
Do not make assumptions about my roll number or repository.
Gate 1 — Repository hygiene
Create project skeleton, secure configuration, `.gitignore`, `.dockerignore`, dependency lockfile and documentation.
Run secret scans and basic CI.
Gate 2 — Data and DVC
Build the NVDA-only ingestion pipeline.
Create immutable raw and clean snapshots, validation reports, two meaningful DVC versions and data manifest.
Verify retrieval.
Gate 3 — Features and model evaluation
Build causal features and labels.
Run chronological evaluation.
Compare the baseline and supervised candidates.
Show actual Brier score, accuracy, balanced accuracy and coverage.
Gate 4 — MLflow and model lifecycle
Create genuine initial and subsequent experiment runs.
Store artifacts, manifests, hashes and training provenance.
Verify model reload.
Gate 5 — FastAPI
Implement and test all five required student endpoints.
Verify Prometheus metric exposition.
Gate 6 — Replay agent
Implement the local mock, event state machine, polling, validation, prediction, outbox, retry handling and receipts.
Demonstrate restart recovery and duplicate protection.
Prove offline mode never calls the central API.
Gate 7 — Drift and retraining
Implement statistical drift detection, alert episodes, automatic retraining, insufficient-label retry, candidate quality gate, promotion, rejection and rollback.
Show actual evidence for both candidate outcomes.
Gate 8 — Monitoring and Slack
Configure real Prometheus scraping, Grafana dashboards and Alertmanager routing.
Complete Slack workspace/application setup with my involvement.
Send a real test alert and show me the delivered Slack message.
Gate 9 — Docker Compose
Implement all required containers, networks, secrets and persistent storage.
Demonstrate clean startup, restart recovery and safe shutdown.
Gate 10 — CI/CD and GHCR
Complete PR checks, multi-platform image build, GHCR publication and approved deployment workflow.
Verify an actual published image and digest.
Gate 11 — Kubernetes bonus
Only start after Gates 0–10 have passed.
Implement a working Minikube deployment with:

* Kubernetes Deployments.
* Services.
* ConfigMaps and secret references.
* Readiness probes.
* Liveness probes.
* Persistent storage where needed.
* Replica scaling.
* HPA if feasible.

Demonstrate working scaling.
If HPA is too expensive or technically unreliable, explain whether manual scaling can satisfy part of the rubric. Do not claim autoscaling if it was not demonstrated.
Do not jeopardize the working Compose deployment for bonus marks.
Gate 12 — Final submission and freeze
Validate all required submission files.
Complete:

* `README.md`
* `PLAN.md`
* `DECISIONS.md`
* `.env.example`
* `compose.yaml`
* Dockerfile(s)
* DVC configuration and snapshots
* MLflow runs and artifacts
* GitHub workflows
* `challenge.md`
* `prompts.jsonl`
* `submission.json`
* Model manifest.
* Evidence directory.
* Final commit SHA, recorded outside `submission.json`.

Run a clean-build acceptance test.
Confirm instructor repository access.
Freeze source, drift thresholds and model quality criteria for replay.
14. Kubernetes bonus priorities
The main assessment is worth 100 marks. Kubernetes is worth up to 5 bonus marks.
Do not work on Kubernetes before all required capabilities are stable.
The target bonus demonstration should include:

* Deployment of API and agent.
* Working probes.
* Services and configuration.
* Persistent state strategy.
* One-to-two replica scaling.
* HPA demonstration if possible.
* `kubectl` evidence.
* Architecture explanation.
* Clean teardown.

My laptop has 12 GB RAM, so monitor resource consumption. Do not run an oversized Minikube cluster alongside the entire Compose stack if it compromises the mandatory system.
Prefer a reliable bonus demonstration over an elaborate but unstable Kubernetes setup.
15. Software installation and local environment
You have access to my local development environment through the available tools, if properly enabled.
First inspect the installed software.
Use PowerShell to check:

Core software:

* Git for Windows.
* Python 3.12.
* Docker Desktop.
* WSL2.
* VS Code.
* GitHub CLI.
* A suitable Python package/dependency manager.

Bonus software:

* kubectl.
* Minikube.

Download/install any missing mandatory applications using official sources.
Before installing:

1. Confirm that the software is missing.
2. Identify the official download source.
3. Explain the version you intend to install.
4. Explain required permissions and possible restarts.
5. Check disk and RAM requirements.
6. Ask me before any administrator-level or disruptive installation.
7. Verify the installation after completion.

Do not install Prometheus, Grafana, MLflow, Postgres or Alertmanager individually on Windows. Use Docker containers.
Do not install unnecessary tools.
Do not install Kubernetes until core infrastructure is functional.
If the current environment does not provide access to my Windows machine, say so clearly and give me exact PowerShell commands. Do not claim to have installed software remotely.
16. Clarifying questions
You must identify unresolved questions before making irreversible decisions.
Ask me the highest-priority questions at the beginning. Group them into:
Repository and identity

* What is my exact roll number?
* What is the target GitHub username/repository?
* Is the repository already created?
* Do I have GitHub write access configured?
* What Git commit identity is configured?

Instructor and assessment

* What is the actual submission deadline?
* When is the later replay session?
* Does the instructor permit pre-installation and repository scaffolding before the four-hour lab?
* Has the professor confirmed the expected interpretation of `trained_through`?
* Is the uploaded CSV the exact instructor-approved dataset?

Slack

* Has the professor provided a class Slack workspace?
* If not, am I allowed to create my own?
* What are the professor's and TA's institutional email addresses?
* Does the professor expect to be invited as a member?
* Is a personal test workspace acceptable for webhook testing if the official workspace is unavailable?

Hosting

* Is the hosting budget strictly zero?
* Can I create an OCI account?
* Is OCI Always Free available in my account's region?
* Is the one-week period fixed?
* Is local laptop hosting acceptable as a fallback?

Kubernetes

* Does the instructor accept manual scaling for the scaling bonus?
* Is HPA-based scaling specifically expected?

Do not ask me to repeat information already present in the provided files.
Use sensible safe defaults for reversible implementation choices.
Do not block all progress while waiting for non-critical answers. Continue independent, reversible work and explicitly mark assumptions.
Never create billable infrastructure, invite people, publish private information or merge code without the necessary approval.
17. The individualized challenge
The assignment includes an individualized engineering exercise issued during the lab.
When I receive it, I will provide the exercise.
Do not invent the question or fabricate my answer.
Help me diagnose and solve the actual exercise.
Record the actual prompt, implementation, investigation, tests and results in `challenge.md`.
Preserve evidence of the debugging process.
18. AI usage and prompt logging
The assignment requires `prompts.jsonl`.
Record substantive interactions and tool-assisted implementation requests.
Include:

* Actual prompt.
* Actual response or transcript reference.
* Timestamp.
* Task.
* Parent interaction where relevant.
* Decision accepted/rejected/modified.
* Verification performed.
* Evidence reference.

Include unsuccessful attempts.
Do not fabricate interactions.
Do not include hidden model chain-of-thought.
Do not expose credentials or unrelated personal information.
Maintain a genuine record of how AI-generated suggestions were reviewed and verified.
The quality of verification matters more than the number of prompts.
19. Engineering quality requirements
Apply the following throughout:

* Type hints for important Python interfaces.
* Clear module boundaries.
* Structured logging.
* Centralized configuration.
* Explicit exception handling.
* Input validation.
* Idempotency.
* Dependency pinning.
* Reproducible environments.
* Unit and integration tests.
* Security-conscious secret handling.
* Health and readiness checks.
* Database transactions.
* Atomic model promotion.
* Durable evidence.
* Rollback procedures.
* Architecture documentation.

Avoid:

* One massive Python file.
* Notebook-only implementations.
* Random train/test splits.
* Future data leakage.
* Hardcoded roll numbers.
* Hardcoded dates.
* Fake metrics.
* Fake Slack alerts.
* Fake receipts.
* Manual replay predictions.
* Credentials in code.
* Unnecessary frontend work.
* Unnecessary LLM integrations.
* Unnecessary cloud services.
* Arbitrary changes to assignment contracts.

The evaluator will inspect actual behaviour, not merely file names.
20. Initial execution procedure
Start with Gate 0.
Your first response must contain:

1. Confirmation that you have successfully read the entire Markdown execution plan.
2. Confirmation that you have inspected the CSV, with independently recalculated statistics.
3. Confirmation that you have inspected the original assignment README.
4. Your understanding of the required deliverable.
5. Your current local software inventory.
6. Your GitHub connectivity and permission status.
7. A proposed repository architecture.
8. A list of the highest-priority unresolved questions.
9. Your recommended hosting approach, verified against current official information.
10. Any conflicts, technical risks or ambiguous requirements discovered.

Do not begin changing files until I have reviewed the Gate 0 report.
Once I approve Gate 0:

* Create the first branch.
* Make the scoped changes.
* Run the required tests.
* Create the PR.
* Present the complete gate review.
* Wait for my approval.
* Merge only after explicit approval.
* Verify the merged PR is closed.
* Move to the next task.

Continue in this exact sequence.
Do not batch the entire assignment into one implementation pass.
21. Final instruction
I want a project that I can confidently explain to my professor and defend in an engineering evaluation.
At every stage, teach me what you are building and why.
Do not treat me as someone who just wants code generated. Keep me involved in the architecture, testing, debugging, security, deployment and operational decisions.
Your job is to help me deliver a complete, technically sound MLOps system with genuine evidence.
Quality, correctness, reproducibility and demonstrability take priority over speed and superficial completion.
Start with Gate 0. Do not proceed to Gate 1 until I explicitly approve it.

Also, complete the mandatory Docker Compose implementation before attempting Kubernetes. The bonus should never jeopardize the 100-mark core submission.

work step by step and see my md plan, make any changes or ask me any clarifying questions if needed
````
