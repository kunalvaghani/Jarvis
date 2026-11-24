# Jarvis — local Windows voice assistant

## Conversation answered on the spot; only tasks are queued — 2026-11-24 IST

- Talk ("how are you", questions, unclear speech) no longer goes through the durable task queue. It used to be journalled, classified on the single intake thread and then wait for the question lane: 5-9 s before the answer started. It now goes straight to the conversation worker. Tasks still go through the queue, with approvals and journal as before. A question asked inside a workflow keeps its durable lane.
- On the GPU, live conversation (`question`, now 105) is admitted before background planning (100) and execution/coding (90). A running request is never interrupted.
- Conversation or task: spoken lead-ins are stripped before the known commands are tried ("So I'll just cancel the task" now cancels; it used to get a chat reply). Request verbs such as remind, schedule, install, fix, cancel are recognised after a request lead-in ("can you", "please") without a model; statements about your own plans ("I will call you later") are not. The CPU classifier is loaded at startup and kept for 60 minutes; its limit is 5 s (a cold load took 3.7 s against the old 3 s limit, so unclear requests were treated as chat). On 20 sample phrases: 17 right before, 20 now, most decided without a model.
- Rollback: revert this commit; no settings changed.

## Old queued tasks no longer start by themselves — 2026-11-24 IST

At startup, queued work that has not changed for more than `task_queue.resume_queued_minutes` (default 30) is paused instead of run, and Jarvis says how many tasks it paused. Cause: a project task queued on 2026-10-24 started by itself a month later, held the GPU model for the whole session, and so speech recognition could not load and typed questions got no answer. Nothing is cancelled or deleted: "show task queue" lists the paused tasks, "continue the previous task" or "resume the <name> task" runs one. A restart within 30 minutes still continues its queue. Rollback: set `resume_queued_minutes` very high (for example 1000000).

## Gmail: faster, more accurate reply drafts, recovers by itself — 2026-11-24 IST

**Found:** the automatic reply drafter had not completed a run since 3 November. The Google sign-in expired (Google
Cloud apps in Testing mode expire sign-ins every 7 days), the error was only written to a state file, and after a
break the drafter looked at only the last 2 days, so the mail in between would never have been checked.

**Now:**
- **Recovers by itself:** when the sign-in fails, Jarvis says so once, in the transcript and on an island card, with
  the one step that fixes it. Once Gmail is connected again it reports that and catches up on everything since its
  last complete pass, up to the 30-day window.
- **Accuracy:** most mail is decided from its headers alone: newsletters, bulk senders (`Feedback-ID`, Mailchimp,
  SendGrid and similar headers), no-reply senders and group mail. Mail with an unsubscribe link is skipped. The model
  is told whether you have ever written to the sender or are part of the conversation, and the rules now cover event
  promotions, class or office announcements and client bulletins. A dry run on the 49 emails the old drafter had
  decided (no drafts made): the old drafter made 12 drafts, about 3 of them right; the new rules make 2–3, 2 clearly
  right, at most one newsletter from a known consultant wrong (it varies between runs), and none missed. The
  ground truth is a judgement from sender and subject; a few emails were ambiguous and are not scored.
- **No size failures:** only the text parts of an email are read; attachments stay in Gmail.
- **Speed:** headers for all new mail are fetched on 8 connections at once, and the body only for the few
  candidates. The saved sign-in is decrypted once and reused (400 ms → 0.2 ms per Gmail tool call). A 10-message
  search with sender, subject and date takes 2.9 s instead of 5.7 s.

**Still needs you:** the sign-in expires every 7 days until the Google Cloud app is published ("In production") on
its OAuth consent screen; publishing an unverified personal app keeps the sign-in valid. Until then, run
`launchers/Connect Jarvis Gmail API.cmd` when Jarvis says Gmail needs you. Drafts are never sent automatically.

## Continuous voice conversation and faster hand-offs — 2026-11-24 IST

Click **Start listening** once and talk: Jarvis stays awake with no wake word until you say "go to sleep" or "stop listening". Talk over it at any time: on speakers its voice stops once you have said about three words that are not its own reply (two on headphones), and your finished sentence is the next request. Conversation and tasks are told apart before any planning; tasks run in the background queue while the conversation continues, a task still running after 1.2 s gets a spoken "On it." (from the voice cache, instant), and the result is spoken when it is done.

**Languages:** English, Hindi and Hinglish, by speech and by reply. Speech is recognised by the installed, previously approved `large-v3-turbo` multilingual model with automatic language. Hinglish commands ("YouTube kholo", "Spotify band karo", "gaane bajao", "Chrome kholo aur Python tutorial search karo") become the commands Jarvis already knows, and common Hinglish chat or command phrases are classified with no model call. Hindi replies are written in Devanagari and spoken by Kokoro's Hindi voice in the same warm worker. English words inside Hindi get English phonemes, so "मैं YouTube पर Python tutorial खोल रहा हूँ" is pronounced correctly; transcribing the generated audio back gave the same sentence.

**Measured on this PC** (RTX 3050 4 GB), with `scripts/verification/benchmark_voice_endpoint.py` (a recording played into the real capture loop, Silero VAD, endpointing, Whisper and Engine) and `benchmark_voice_latency.py`:

| From end of speech to command sent | Before | Now |
|---|---|---|
| English command, English-only model, fixed 0.8 s pause | 1.43 s | — |
| English command, multilingual (current default) | — | **1.35 s** |
| Hindi sentence, multilingual (current default) | not supported | **1.30 s** |
| English command, English-only model (option) | 1.43 s | **0.79 s** |

| Step | Before | Now |
|---|---|---|
| Chat-or-task decision when no rule matches | 3.0 s (always timed out) | ~0.32 s |
| First audio of a reply beginning "Sure." | 1.12 s | 0.7 ms (cached) |
| First audio of a Hindi sentence | 5.1 s, mispronounced | 1.6 s, correct |
| GPU memory check per scheduled model request | 92 ms (1.5 s from idle) | 0.1 ms |
| Parsing one command | 4.1 ms | 0.48 ms |
| Task queue hand-off to its lane | up to 25 ms polling | woken immediately |

What changed:
- The final transcription starts after 0.25 s of silence and is reused when only silence followed.
- Turn-taking: 0.55 s of silence ends a turn. "and", "then", "aur", "phir" at the end wait 1.8 s.
- The CPU helper models stay loaded; they were unloaded after every call, which also unloaded the chat model.
- GPU memory is read in-process through NVML, with `nvidia-smi` as fallback.
- Replies are spoken from the producing thread instead of the 16 ms UI loop.
- Each utterance is decoded alongside a running LLM request instead of waiting for its GPU lease: 1.2 s instead of 0.95 s, where waiting lasted the whole generation (145 s in the test).
- The verified Windows command catalog is reused until its files change.

**Limits:**
- These latencies cannot be near zero. Jarvis must hear a pause before it knows you have finished, and recognition of a phrase takes 0.45 s (English-only) to 0.9 s (multilingual) on this GPU. Hindi support therefore costs about 0.55 s per turn.
- On speakers there is no acoustic echo cancellation: Jarvis's own voice is recognised by its words. A user sentence made mostly of the words Jarvis just said is treated as echo.
- Accuracy depends on the microphone and accent. On public Hindi clips the multilingual model made 22–38% word errors, and it can mishear names in Hinglish.
- No physical microphone or speaker test was run for this change.

**Settings** (`config/config.json`):
- **Continuous conversation:** `wake_timeout_seconds: 0` (any positive number of seconds restores the timeout).
- **Talking over Jarvis:** `voice.full_duplex.enabled` and `speaker_barge_in`.
- **Acknowledgement delay:** `voice.acknowledge_seconds` (0 turns "On it." off).
- **Turn-taking and early decode:** `whisper.endpoint_mode: "conversation"`, `speculative_final` and `speculative_after_seconds`.
- **English-only and fastest:** set `model_path` to `models/faster-whisper-medium.en`, `whisper.model` to `medium.en`, `whisper.repo` to `Systran/faster-whisper-medium.en`, and `whisper.language` to `en`.
- **Previous fixed pause:** `whisper.adaptive_endpointing: false`.
- **Reply language:** `knowledge.answer_language` and `speech.language` are `auto`. Set them to `en` for English-only replies.


<!-- A1 REGRESSION 21 BEGIN -->
**Historical A1 attempt21 regression — 6 November 2026 IST:** **64 targeted checks passed /0 failed/skipped** on unchanged v5 source `c72ebec0f97a…`. Real normal-ingress A1 attempt21 stopped after **21.25s**, zero model calls, four verified stages, blocked at `inspect_asset`: the active vehicle route has no engineering-qualified acquired asset and the new general acquisition subtask is not yet connected to it. No surrogate permission was added, no geometry/physics result produced, no solver call consumed (Chrono27→27; mechanics9/50), no shipped flag changed. **Full A1 remains UNMET.** Next: connect actual acquisition and source-informed mechanical binding, then independent maneuver evidence and rerun. [Actual regression/live evidence](../docs/lab/evidence/scenario-a1-attempt-21-regression.json).
<!-- A1 REGRESSION 21 END -->

<!-- ASSET PHYSICS CURRENT BEGIN -->
**Full A-only acquisition checkpoint — 6 November 2026 IST. Full A1/A2 remains UNMET.** Jarvis now autonomously researches and admits both licensed concept sources, reconciles its completed signed-in browser downloads, preserves/hashes originals, imports the real geometry and resumes from retained Journal evidence. No operator file path, selected model URL, CAD/physics JSON or numerical answer was supplied to the live requests. A1 retains a 66,447,808-byte GLB with 221 geometric records; A2 a15,450,491-byte archive with 499 records, including 10 explicitly disconnected visual aggregates. Masses, mechanical roles and joints remain unresolved. Source-informed assembly and the eight independent vehicle experiments are **unimplemented**, not passed.

The approved exact full-A resource scope is active: 100 MB per inert original, four global transfer pairs (two used), matching Journal disk admission 500 MB with prior rows retained, bounded 2 GiB/60s CPU parser profile. Defaults for unrelated projects and shipped flags remain unchanged. The reviewed [resource plan](../docs/lab/FULL_A_ASSET_RUNTIME_PLAN.md) is frozen as originally proposed; the explicit approval is recorded separately in the owned runtime. Mechanics 28/50; Chrono 27/50. No new install, paid use, account grant, hardware action or source script execution.

The browser extension is0.3.8 with unchanged permissions. Actual website downloads completed while archive-event handoff replies were uncertain. Jarvis now retains a global pre-click claim, never repeats that unresolved format action, and reconciles one completed file only when its public source slug/title, observed format/size, creation window, rights and resource admission agree. Its receipt explicitly identifies UI/file provenance; no unobserved archive URL is invented. Signed URLs and account-containing screenshots stay private. Inaccurate/outdated sources are rejected. Dense geometry stays bounded and labelled; it is not declared a functional assembly. A qualified parser revision invalidates only derived evidence, retaining originals, historical states/files and failed attempts.

**Verification:**135 relevant Lab/browser-control regressions passed, zero failures/errors/skips, on unchanged v5 source `68701341a8c0…`; configured strict typing passed 79 files. Normal-access read-only readiness passed without service starts. On that same source, final A1 attempt40 resumed in 10.031s and A2 attempt15 in 18.031s, zero model calls/new downloads/new numerical invocations. Each reverified five source stages, then correctly stopped **blocked** at source-informed mechanical assembly. These are partial live proofs, not full A or a current whole-project release gate. Historical 5,556-pass/161-skip v4 whole regression remains historical. [Exact evidence](../docs/lab/evidence/scenario-a-acquisition-checkpoint-2026-11-06.json) · [Architecture and remaining work](../docs/lab/AUTONOMOUS_ASSET_TO_PHYSICS_ARCHITECTURE.md).

Rendered diagnostics below use actual imported, sampled vertices; they are **not screenshots or physics results**. A1 source: shungi, CC BY4.0, McLaren-inspired concept. A2 source: Qvist_Designs, CC BY4.0, 2026 concept. Public source/attribution links are retained in each image and the evidence report; decimation, projection and geometric colors were added by Jarvis.

![A1 actual decimated source projection](../docs/lab/evidence/images/a1-imported-source-2026-11-06.png)
![A2 actual decimated source projection](../docs/lab/evidence/images/a2-imported-source-2026-11-06.png)
<!-- ASSET PHYSICS CURRENT END -->

<!-- SCENARIO A WORKFLOW BEGIN -->
**Scenario A workflow repair — 6 November 2026 IST.** Corrected A1 (2025) and A2 (2026) pass the assignment's explicitly permitted **conditional F1-class surrogate** scope in 91.125s / 123.813s. Both traverse 13 independently checked stages through the existing brain/Journal, call real CPU Chrono::Vehicle and require zero model calls or operator engineering inputs. Exact team CAD, physical validation and original full A remain unmet.

Full guarded regression: **5,556 passed / 0 failed / 161 skipped**; source stable. Strict configured typing passes 79 files; read-only readiness reports ready. Fresh-process A1 reuse passed in 32.328s, zero model calls and no new solver slots (27→27). Shipped Lab flags remain false; Chrono 27/50, other grants unchanged; the old repair campaign remains paused. No installs, paid usage, service starts, account writes or shared-model/quota changes.

The first A1 pass was withdrawn after final evidence inspection caught a 2026 regulation whose publication date contained 2025. Index/PDF season checks now distinguish regulation identity from publication/copyright dates, with an adversarial regression test. Failed and superseded receipts remain intact. [Correction record](../docs/lab/evidence/scenario-a-season-correction.json).

[Architecture, exact inputs, current audits, native outputs and limitations](../docs/lab/SCENARIO_A_WORKFLOW.md). Remaining: authenticated engineering asset import/reference reconstruction, calibration/real validation, general unknown-tool learning G and paired live control/resource H acceptance. Current fixed routine emits stage progress, rechecks saved evidence, bounds read retries and blocks uncertain writes; it does not implement arbitrary self-modifying repairs.

Actual generated envelope mesh diagnostic (not a screenshot or exact team CAD); native templates retain their Chrono BSD attribution.

![Jarvis-generated 2025 class surrogate mesh diagnostic](../docs/lab/evidence/scenario-a-corrected-2026-11-06/A1/side.png)
<!-- SCENARIO A WORKFLOW END -->

<!-- A ACCEPTANCE BEGIN -->
**Full A remains UNMET — 5 November 2026 IST.** Jarvis now checks current-task engineering evidence before each planning step, retains missing requirements in native continuations, and emits durable/live progress on evidence changes. Bounded contract correction, exact-year preservation, source-index/cache presentation and metadata-read admission are repaired. **323 focused tests pass /0 failures/skips**, strict typing79 files and read-only readiness pass; controlled Chrono results independently reproduce. These checks do not establish full autonomous engineering. A1 attempts1–12 and A2 attempts1–2 are terminal and unmet: planner repetition remains, with no autonomous F1 solver run or acquired/native visual asset. Chrono8/50; all shipped flags remain false. Current whole-project regression and full A acceptance remain open; previous 5,456-pass regression is historical. Old repair campaign stays paused; no service restart, paid use, account write or new installation in these final repairs.

[Actual A results, remaining defects and next implementation gates](../docs/lab/A_ACCEPTANCE.md).
<!-- A ACCEPTANCE END -->

<!-- AH REPAIR BEGIN -->
**Regression gate PASSED; autonomous A-H acceptance remains OPEN — 2026-11-05 IST.** Complete fixed-source regression: **5,456 passed /0 failed /161 skipped**,1724.485s including setup. All42 original failures resolved; no previously passing test became skipped, failed or missing;31 new passing test IDs. Strict neural typing18 files and final read-only readiness pass. The real autonomous primitive-mechanics smoke passed, with model-created inputs and actual MuJoCo output independently checked; this is not full A-H acceptance. Shared owned-metadata commits, hook compatibility and native Lab transport are repaired. Mechanics5/50; shipped Lab flags remain false; old campaign remains PAUSED_BY_USER. No installs, paid calls, new account writes or service restarts.

[Terminal regression](../docs/lab/evidence/ah-final-regression.json) · [Coverage comparison](../docs/lab/evidence/ah-final-coverage.json) · [Readiness](../docs/lab/evidence/ah-final-readiness.json).

[Current repair status, evidence and next action](../docs/lab/AH_AUTONOMOUS_REPAIR.md).
<!-- AH REPAIR END -->

<!-- E CURRENT BEGIN -->
**Discovery Lab Phase E — 2026-11-04 IST:** acceptance harness implemented with actual bounded clock, native DC circuit and durable pendulum-study checks; approved partial audit Doc/Sheet created and read back. **Full A1–H acceptance is UNMET**, with G/H unmet and D/E/F partial. **269 focused tests pass**; neural typing/readiness pass. Final guarded whole-project regression: **5,342 passed / 42 failed / 161 skipped**, 1621.000 s including setup. Exact-ID comparison with D2: 0 new, 0 resolved, 42 remaining failures; 0 Discovery failures. Source hashes unchanged. This is not live H acceptance. Shipped Lab flags remain off; no new dependencies or services. [Case matrix, verified outputs and reproduction](../docs/lab/E_ACCEPTANCE.md) · [Progress](../docs/lab/PROGRESS.md). Earlier phase results below are historical.
<!-- E CURRENT END -->

<!-- D2 CURRENT BEGIN -->
**Discovery Lab D2 — 2026-11-04 IST:** 15 new typed service neurons (42 built-in total) reuse existing Google Files, owned browser reads, scouts, local CPU choice and durable jobs. Approved Doc/Sheet creation and full readback pass; scoped long reading, corrected public portal reading and resident CPU choice also pass through final-text brain ingress. **255 focused tests pass**, neural typing/readiness pass. Final frozen-source whole-project regression: **5,328 passed / 42 failed / 161 skipped**, 1592.656 s including setup; 0 new failure IDs, 0 resolved IDs and 0 Discovery failures against the pre-D2 baseline. The exact failure comparison and unchanged source hashes are retained in the terminal receipt. This does not make the pre-existing defects green. Shipped Lab flags remain off; microphone/approval-UI, signed-portal/overnight and full scientific/release gates remain open. [D2 usage, verified outputs and limits](../docs/lab/D2_SERVICES.md) · [Progress](../docs/lab/PROGRESS.md). Earlier phase entries below are historical.
<!-- D2 CURRENT END -->

**Discovery Lab Phase D — 2026-11-04 IST:** typed inventory/dependency/handler checks now cover 27 built-in Lab neurons, and declared scientific references wire into the same Journal. Text-ingress/backfill/fresh-process/flags-off proof passes;228 focused tests, neural typing and host readiness pass. Final full regression: **5,301 passed / same 42 existing failures / 161 skipped**, no new/Discovery failures, unchanged expanded source fingerprint. [Comparison](../docs/lab/evidence/d-full-final.json). Lab stays off; no new dependency/service/model call. D2 and full scientific/live acceptance remain open. [Usage and evidence](../docs/lab/D_INTEGRATION.md). Earlier entries below are historical checkpoints.

**Discovery Lab C4 + C3 repair — 2026-11-04 IST:** bounded pendulum optimization now uses the existing brain, durable queue and memory; actual constraint/restart/crash/budget proofs pass. Both corrected C3 local proposer calls verified (0.8B: 17.8 s; 9B: 52.5 s). Lab stays off; no installs or paid inference. 208 focused tests and neural typing pass; host readiness is ready. Final full regression: **5,281 passed / same 42 existing failures / 161 skipped**, no new or Discovery failures, unchanged source hash. [Comparison](../docs/lab/evidence/c4-full-final.json). Earlier counts below are historical. [Usage, proof and limits](../docs/lab/C4_OPTIMIZATION.md) · [Current verification](../docs/lab/PROGRESS.md). Scientific G/H, live control and full release acceptance remain open.

Earlier entries below record prior checkpoints.

**C3 live model gate remains unmet:** after the initial 9B/quick timeouts, the user approved two additional scratch-only 9B attempts; both also timed out. All four failures and290 uncertain admission units are retained, and the two-attempt extension is exhausted. Core metadata/cache, provided hypotheses and SR paths pass; the local proposer stays DEGRADED. No product/default quota or flag changed. [Actual extension evidence](../docs/lab/evidence/c3-model-qualification.json) · [C3 scope](../docs/lab/C3_RESEARCH.md).

### Terminal C3 checks — 2026-11-04 IST

**Final C3 whole-project regression: 5,270 passed / 42 failed / 161 skipped**, 1618.750 s including runner setup. The exact same 42 prior failing IDs remain: zero new failures, zero Discovery failures, unchanged source fingerprint. This includes the final theory source-context addition. It is an isolated regression result, not live model-generation, microphone/UI, control or scientific release acceptance. [Terminal comparison](../docs/lab/evidence/c3-full-final.json).

## Discovery Lab C3 core candidate — 2026-11-04 IST

New C3 adapters retrieve anonymous bounded Crossref/arXiv metadata, deduplicate identities, preserve source hashes/date/type and exact short excerpt locators, then run a qualitative hypothesis tournament and independent deterministic skeptic through the existing brain/Journal. Source statements remain insufficient evidence; possible contradictions require context review. Citation-coverage scores are code-computed priorities, never truth probabilities. The supplied-hypothesis path passes independently of model availability.

```text
lab research "Optical Clocks and Relativity"
lab lookup doi "10.1126/science.1192720"
lab review hypotheses "relative/proposals.json"
lab theory dilation "examples/discovery/clock-dilation.json"
```

Requires deliberately enabled private `lab.enabled`/`lab.research`; theory also `lab.sim`. Shipped flags remain false. Theory computes 8 s proper time for a declared 10 s interval at beta 0.6 with independent Decimal/analytic checks. Flat-spacetime constant-speed SR only; no backward-travel mechanism or physical validation.

**Live core proof passes** DOI lookup, source review, repeat-cache reuse, supplied three-mechanism/null review and theory. **Generative local proposals are DEGRADED:** configured 9B and explicit 0.8B quick calls timed out at 90/20 s; both failures and unknown-resource reservations are retained. No paid fallback, new model or policy reset. Existing GPU admission governs model requests, so C3 local model work is not described as CPU-only. No further live model attempts were made.

**Verification:** C2 pre-change 225 passes; C3/Lab/brain focused 245 passes. Final theory input/source linking then passed all 20 C3 domain tests and a new live core proof. Strict neural mypy passes on 18 files; actual read-only readiness reports ready. Final whole-project comparison completed against the preceding 5,250/42/161 baseline; see terminal result above. These are scoped checks, not complete scientific/release acceptance. No new UI/screenshot, package, model, paid API, persistent server, Google write or microphone start.

[C3 commands, exact limits and reproduction](../docs/lab/C3_RESEARCH.md) · [Live core proof](../docs/lab/evidence/c3-brain-proof.json) · [Retained model failures](../docs/lab/evidence/c3-limitations.json) · [Progress](../docs/lab/PROGRESS.md). Earlier C2 and other entries retain their historical scope/results.

### Terminal C2 regression — 2026-11-04 IST

**Final post-C2 whole-project regression: 5,250 passed / 42 failed / 161 skipped**, 1553.985 s including runner setup; source fingerprint unchanged. Exactly the same 42 prior failing IDs, zero new failures and zero discovery failures. This is the credential/network/model-isolated regression result, not live UI/microphone/control or scientific release acceptance. [Terminal comparison](../docs/lab/evidence/c2-full-final.json).

## Discovery Lab C2 native pendulum slice — 2026-11-04 IST

Real SciPy ideal-pendulum dynamics now drive an editable native Blender scene, with independent numerical checks, actual hinge/mesh/dimension/trajectory readback, visual OBJ/MTL and CSV/render/source artifacts. Four new explicit neurons reuse the existing brain, Journal, C1 component/parameter/scenario graph, approvals and owned-process helpers. A unit-aware `length delta 0.5 m` reruns the same scenario; measured period changes from **2.0121 s to 2.4636 s**. The source file stays unchanged. Blender displays SciPy motion with a kinematic bob; Bullet/physical validation is not claimed.

```text
lab build pendulum "examples/discovery/pendulum.json"
lab build pendulum "examples/discovery/pendulum.json" length delta 0.5 m
```

Use only with a deliberately enabled private Lab configuration; all four shipped Lab flags remain **false**. Native writing uses the existing approval gate and creates a new owned folder. Trusted fixed headless factory scene, offline mode, disabled autoexec and CPU rendering reuse the installed Blender 5.2.2 LTS; this is not an arbitrary-code sandbox. No new package, driver/model download, service, GPU renderer or paid provider call. Existing brain act / learning shadow and legacy control defaults are preserved.

**Verification:** B6/C1 gate: 205 focused passes and **5,230 passed / 42 failed / 161 skipped** whole-suite, with exactly the same 42 prior failing IDs. Final C2 focused integration: **225 passed / zero failures / zero skips**, unchanged source fingerprint; strict neural mypy passes (18 files), actual read-only launcher readiness reports ready. Final post-C2 whole-project regression has completed; see the terminal comparison above. Readiness is not live feature acceptance.

The user extended known free-local batches to **50 attempts** each: ngspice **37/50**, SciPy pendulum **12/50**, Blender pendulum **16/50**. Existing CPU/disk budgets still apply; paid/unknown tools do not inherit these grants. Synthetic speech-file ASR → ingress → brain → real ngspice passed after attached-unit normalization. Live microphone/approval UI, autonomous unknown-tool learning, live source/Drive corroboration, exact CAD/STEP/FEM/CFD/general C2 expansion and scientific/release A–H remain open. Windows ngspice 47 remains preparation-only.

![Actual CPU Blender render, not a UI screenshot or physical experiment](../docs/lab/evidence/c2-pendulum-preview.png)

Jarvis-owned procedural geometry and numeric output, no third-party artwork. [Usage, installed versions, native artifacts and limits](../docs/lab/C2_PENDULUM.md) · [Progress](../docs/lab/PROGRESS.md) · [Modification log](../docs/lab/MODIFICATIONS.md). Earlier phase sections retain historical counts and scopes.

## Discovery Lab C1 local components/assets — 2026-11-04 IST

New default-off component graphs, explicit dependency invalidation, bounded Pint parameter plans, immutable Journal snapshots and local asset identity/license/hash checks now run through the existing brain. A small inert cache preserves source/credit/lineage; the optional Drive boundary reuses existing reads and is mock-tested only. No new packages, downloader, service or solver execution.

Actual text-ingress proof passes project inspection, a bounded 3-degree change plan, concept-asset inspection and invalid-bound refusal using explicitly synthetic JSON examples. Source files stay unchanged; plans say `PLANNED_NOT_EXECUTED`. **204 focused tests passed**; strict neural mypy passes (18 files); actual readiness reports ready. Shipped Lab flags remain off, the ngspice count remains 24/24, and earlier whole-suite results are historical. Live providers, independent asset corroboration, spoken/autonomous learning and full scientific/release acceptance remain open.

[C1 commands, examples and limitations](../docs/lab/C1_COMPONENTS.md) · [Progress](../docs/lab/PROGRESS.md). Earlier phase sections below are historical checkpoints.


## Discovery Lab: bounded ngspice proof — 2026-11-04 IST

Current verification: **177 focused tests passed**, strict neural mypy passes (18 files), actual launcher readiness reports ready. [Scoped receipt](../docs/lab/evidence/ngspice-regression.json). Whole-project regression for this extension and live control/voice gates remain open.

The default-off Lab now has a fixed ideal DC divider path: `lab simulate divider 10 V 1000 ohm 1000 ohm`. User-approved extracted Debian ngspice 44.2 libraries run through the existing hardened Linux RepositorySandbox; no system install, Docker image change or host execution. Actual vectors pass independent checks and persist in the existing brain Journal.

Operator-assisted golden cases, three verified brain requests, qualification promotion and fresh-process learned reuse passed. Final learning/reuse: **19.407 s / 3.313 s**. **24/24 approved attempts consumed (including the explicitly approved four-attempt extension)**, including two retained failed initial calls. A changed implementation invalidated its prior qualification and was requalified. Shipped flags stay off; proof uses a scratch Journal/configuration. Spoken-input, autonomous tool acquisition and full scientific/release acceptance remain open; earlier whole-suite results predate this extension.

[Proof, usage and limitations](../docs/lab/FOUNDATIONS.md) · [Current progress](../docs/lab/PROGRESS.md).


## Discovery Lab foundations candidate — earlier checkpoint, 2026-11-04 IST

The user authorized Phase B on `lab/phase-b-foundations`. New default-off modules add strict scientific records in the existing brain Journal, four typed Lab neurons, real isolated Pint conversions, golden qualification and limited learned-adapter reuse. Existing brain/router/queue/approvals are reused. Six existing Google tool contracts/read-write classifications were corrected. Shipped Lab flags stay **off**; existing brain act / neural learning shadow and legacy control defaults are preserved.

Fresh full follow-up: **5,181 passed / 42 failed / 161 skipped**, no new failing IDs against the 5,160/45/161 baseline under the documented isolation limits. Focused: **218 passed / one skipped**, strict neural mypy passes, launcher readiness passes. This is partial foundations verification, not live scientific or release acceptance. Approved ngspice preparation completed; **ngspice was not executed**, and B6, general solver learning, live control and A–H remain open. No UI change or screenshot is claimed.

An existing baseline assertion exposed OAuth fields; logs were sanitized and later tests deny credential reads. Displayed output cannot be retracted; Google rotation/reconnection remains user-controlled. No authorization reset or campaign resume occurred.

[Foundations and usage](../docs/lab/FOUNDATIONS.md) · [Progress and evidence](../docs/lab/PROGRESS.md) · [Approvals](../docs/lab/DEPENDENCY_APPROVALS.md). Earlier audit-only entries below are historical.


## Universal Discovery Lab: audit and integration plan — 2026-11-04 IST

The full user-supplied [v2 specification](../docs/specs/JARVIS_Universal_Discovery_Lab_v2.md) and [master build prompt](../docs/specs/MASTER_BUILD_PROMPT.md) are saved. The [Gate A plan](../docs/lab/INTEGRATION_PLAN.md) keeps new domain logic in new files while reusing Jarvis's brain, memory owners, model routing, scheduler, approvals, GPU admission, Blender and control paths. No Lab capability is implemented yet; Phase A remains partial and its explicit review gate precedes Phase B.

Fresh source inspection found **306 neurons, 426 synapses, 148/148 ToolSpecs registered, 91 configured MCP entries, 12 bundled/custom skill files and 405 indexed Python modules**. The separate custom Blender connector's 203 actions lack individual neurons in the configured source registry; seven existing aggregate Blender routes/methods/verifiers are present. Registration is not live availability or scientific verification. Neural execution is off; six previously promoted speed/control flags stay on. The proposed unified scientific memory API and nested discovery-skill loader need reconciliation with real code.

**Verification:** 72 existing neural-registration/learning/mode/flag/benchmark-oracle tests passed in 3.06 s with network and subprocesses denied. An initial larger selection had 89 passes, four failures and four errors caused by incompatible isolation requirements and a Windows temporary rename denial; these cases remain unvalidated, not product fixes. Full regression, live PC/browser accuracy and mean task time, loaded-model VRAM, current Blender version/connection and all scientific acceptance cases are unexecuted. WSL distribution listing returned access denied. No UI change or new screenshot is claimed.

No existing application source/configuration/dependency was changed. No installation, model load, connector activation, app start/restart or repair-campaign resume occurred. Runtime observation did not find a running Jarvis engine; stale heartbeat and existing stop state were preserved, so no hang diagnosis or recovery is claimed. [Audit](../docs/lab/AUDIT.md) · [Baseline limits](../docs/lab/BASELINE.md) · [Neuron inventory](../docs/lab/NEURON_INVENTORY.md) · [Memory model](../docs/lab/MEMORY_MODEL.md) · [Progress](../docs/lab/PROGRESS.md) · [Acceptance](../docs/lab/ACCEPTANCE_RESULTS.md).

## Repository consolidation — 2026-11-04 IST

`main` contains the combined development history; `codex` and `claude` are the two working branches. Earlier branch tips are ancestors of the consolidated history. Historical benchmark summaries and run-boundary timestamps in [benchmarks/results/](benchmarks/results/) are retained as recorded evidence, including failed runs; they do not establish current release acceptance. The imported legacy baseline has unrelated desktop observations redacted. The Blender parsing fixture remains explicitly simulated. This consolidation changes no application code and runs no live feature tests or paused repair campaign. Outstanding acceptance remains in the [cumulative handoff](docs/CLAUDE_HANDOFF.md).

[Complete technical context — 2026-10-30](docs/JARVIS_FULL_CONTEXT.md) consolidates the current working-tree architecture, tool declarations, MCP registrations, API catalog, selected saved configuration, model/voice routing, storage, historical benchmarks and unresolved acceptance. It explicitly records stale summaries and later failed live receipts. Prepared by static source/JSON inspection; no new runtime acceptance, account action or campaign resume is claimed.

**2026-10-29: autonomous repair campaign PAUSED_BY_USER.** All 133 campaign queues are paused; 295 pending tasks and 27 historical uncertain dispatches are preserved. No campaign worker or inference remains active. CLI calculator functional acceptance and scoped notes-search acceptance remain PASS; GUI remains FAIL (2/6 frozen GUI checks, 1/8 independent checks). The verified private checkpoint preserves source, Git history, task DAGs, generated applications, frozen tests, journals and quota ledgers. No WIP commit was forced because existing changes have mixed ownership. Normal new feature development remains available; campaign resume requires a new explicit user request and compatibility review. Bounded stabilization: **198 passed / one skipped**, zero real inference; supported readiness reports the existing DockerEngineUnavailable limitation. UI/voice/browser live behavior was not tested. [Pause report](docs/AUTONOMOUS_REPAIR_PAUSE.md) · [Resume procedure](docs/AUTONOMOUS_REPAIR_RESUME.md) · [Upgrade compatibility](docs/AUTONOMOUS_REPAIR_COMPATIBILITY.md) · [Acceptance](docs/autonomous-repair-acceptance.md) · [Handoff](docs/CLAUDE_HANDOFF.md).

## PC and web control on agent-desktop / agent-browser, built behind flags — 2026-11-02 IST

Jarvis can now drive Windows apps through **agent-desktop 1.0.2** and Chrome through **agent-browser 0.41.1** (Vercel Labs; pinned, checksummed, installed by `scripts/install_control_backends.ps1`), as drop-in executors behind the existing `ControlService`. The planner and its tools did not change.

- **Default is still legacy.** `JARVIS_PC_BACKEND=legacy|shadow|agent_desktop` and `JARVIS_WEB_BACKEND=legacy|shadow|agent_browser`. In `shadow`, legacy acts and the new backend only reads, through runners that refuse every write command.
- **What the new backends guarantee:**
  - Accessibility-tree refs with no screenshots.
  - Headless clicks that don't move your mouse or steal focus. Physical input (`--headed`) asks first, and `--force` is never used.
  - Retry only when nothing was delivered.
  - Every web call carries content boundaries and a generated action policy (no script evaluation, no cookie, credential or state writes; uploads and clipboard ask first).
  - Your Chrome `Default` profile is used for signed-in tasks, with state encrypted by a key in the git-ignored `secrets/` folder.
- **No-model fast paths:** "minimize / maximize / restore / close X" and "copy … to the clipboard", each checked by a fresh read.
- **Live checks so far:**
  - Calculator 2 + 3 = 5: read 0.6 s, clicks 0.4 s each. Minimize, restore, maximize and close were all verified on a hosted Store app.
  - example.com: navigate 1.3 s, read 0.14 s, click 0.15 s.
  - These found and fixed three real issues: hosted-app window identity, "Close" button names, and page text dropped by compact snapshots.
- **Benchmark:** 44 scenarios (native apps, Electron, shell, web, Gmail drafts, Drive, Docs, Sheets, hard cases, focus steal), each with an oracle proven against known-good and known-bad states. Baseline and A/B runs happen in the combined live round.

Docs: [docs/control/](docs/control/ADAPTER_PLAN.md) · [progress](docs/control/PROGRESS.md) · [issues](docs/control/ISSUES.md) · [upgrading](docs/control/UPGRADING.md).

## Neural brain (BNEG), phases 1–5 implemented — 2026-11-02 IST

Jarvis now has a brain made of **neurons** and **synapses**:
- **Neurons** are registered, typed, versioned capabilities: every tool, MCP tool, fixed route, verifier and model step.
- **Synapses** are directed, typed and guarded links. A synapse forms only where one neuron's output type is another's input type.

It works on **stimulus**. A request or a result is a signal. The signal fires the next neurons, and every firing is written to a SQLite journal before it acts. The design is in [docs/brain/ARCHITECTURE.md](docs/brain/ARCHITECTURE.md), progress in [docs/brain/PROGRESS.md](docs/brain/PROGRESS.md), and the report in [docs/brain/reports/phases-1-5.md](docs/brain/reports/phases-1-5.md).

**Ships off.** `neural.mode` is `off`. Set `JARVIS_BRAIN_MODE=shadow` to let the brain watch: legacy acts while the brain records what it would have fired and why. `on` lets the brain run the workflows it knows. Rollback is one step, `JARVIS_BRAIN_MODE=off` ([migration guide](docs/brain/MIGRATION_GUIDE.md)). Live end-to-end tests run after the implementation, as the user asked.

**What it does:**
- **It grows by itself.** The registry is rebuilt from Jarvis's own code at every start: 267 neurons and 229 synapses on this PC, built in under a second on the CPU.
  - New tools, MCP tools and verifiers appear without regeneration.
  - Tool chains that ended verified three times become proposed composite neurons. Read-only ones activate; anything that writes waits for your approval (`python -m jarvis.neural approve <id>`).
- **Hard gates, then learning.** Eligibility is never learned. That covers status, unknown side effects (denied), session allowlist, missing secrets, privacy, request safety, and secrets leaving the PC.
  - Learning only reorders eligible routes, using verified outcomes (Beta-Bernoulli).
  - `neural.learning` is `shadow` by default, `on` to use it, `off` to roll back.
- **Durable, bounded execution.** Per-goal plans are acyclic and checked against the capability graph.
  - Idempotency keys; a crash never replays a write; read-only steps resume.
  - Repairs are bounded, every goal has a deadline, and approval is asked once per scope.
  - Success means the goal's verifier passed. Nothing else counts as done.
- **Workflows so far:**
  - research → analysis → grounded report;
  - bug fix: inspect → patch → tests on a scratch copy → apply → re-test the real folder;
  - exact text file, checked by the sealed `text_file_saved` verifier.

  Everything else falls back to the legacy planner, unchanged.
- **See it:** `python -m jarvis.neural viewer` opens a local live neuron map (127.0.0.1, read-only). Every lit neuron is a journaled event, and no payloads are shown. `python -m jarvis.neural export` writes a one-way Obsidian projection.
  - Electron was considered and not added: it would keep a second Chromium running.

**Tests:** 66 new brain tests pass, and mypy is clean on `jarvis/neural`. The full regression has the same 39 known failures as before. The live suite gains `--brain off|shadow|on`, and each oracle's verdict is fed back as the only evidence learning may use.

## Upgrade v2 Phase 1: faster, checked routes and live modelling — 2026-11-02 IST

Every Phase 1 feature is behind a flag that ships **off** ([ADR 0006](docs/adr/0006-upgrade-v2-phase1-speed-and-app-routes.md), [plan](docs/rework/upgrade-v2/phase-1-plan.md), [progress](docs/rework/PROGRESS.md#upgrade-v2-learn-it-myself-loop-fast-path-unified-memory)). With the flags off, behaviour is unchanged (live parity 9/9).

**Measured (2026-11-02, this PC):** on the six gate tasks, 18/18 passed with the flags on against 10/18 before, and the total typical time fell from 1,520 s to 259 s (5.9×). Calculator 114 → 1.8 s, Blender 298 → 16 s, the FizzBuzz project 775 → 54 s, the web table question 163 → 24 s.

**What the flags add:**
- **`speed.cache_order`, `control.compact_reads`, `control.event_waits`:** the 9B planner keeps its cached conversation; page and window reads are about a third smaller; fixed pauses become condition waits.
- **`control.shared_save`, `control.arg_repair`:** one Save As recipe for both save tools; one exact planner argument mistake repaired.
- **`control.api_routes`:** clear requests skip the planner and are checked:
  - Calculator sums are typed once and the display must show the exact value;
  - questions about a named website are answered only from the page, every number checked against it;
  - one-file Python programs and edits must match an independent reference program; a new function must agree with an independent version on 66 inputs;
  - animated single-page web apps (GSAP or anime.js from cdnjs) are tested in a real browser (no errors, the animation used, every button and text box working) and repaired up to three times before anything is saved;
  - **live Blender:** the default cube is turned into the requested shape in a visible window; houses are built to a plan (openings cut in the walls, framed glass, door, floors, interior walls, stairs, furniture, roof, procedural brick, wood, stone, tile and glass materials); realistic heads and bodies start from Blender Studio's free *Human Base Meshes* and get skin, eyes and hair strands live; original sports cars. A separate Blender reads every saved file back and a sealed geometry check verifies it.
- **`learning.cloud_research`:** a house style is researched on Wikipedia, then Jarvis browses Wikimedia Commons photos in its own browser window and the local vision model reads them into the plan (only the search words leave the PC).

**Also fixed (no flag):** a question naming a website is a task, not chat; "add 2025 and 375, then multiply the result" stays one command; VS Code opens a project in a **new** window and never replaces the one you have open; "in a new folder called X in my Y folder" creates X inside Y.

**Configuration:** `brain.web_coder` (`qwen3-coder:30b`, already installed; 19 tokens/s against 5 for the 9B) writes whole web pages. The human meshes are downloaded to `.jarvis-runtime/assets/human-base-meshes/` (CC0, 49 MB, not committed).

**Testing:** `benchmarks/live/cases.py` adds `--vary` (a different task on every repeat: websites, sums, lists, refusals, Blender shapes, humans, cars, houses, code edits, web apps) and `--full` (cloud models as configured, memory read-only).

**Verification (2026-11-02):** full suite 4,981 passed with exactly the 39 baseline failures; `mypy --strict` clean on 48 files; `launcher --check` reports only that the Docker engine was stopped.

**Limits:** the models are procedural, not photo-real sculpting; cars are untextured; web apps need the internet for the CDN.

## Upgrade v2 groundwork (Phase 0) — 2026-10-31 IST

Groundwork for the learn-it-myself loop, the fast path and unified memory. **Nothing changes until you turn a flag on.** Every new feature has a flag in `config/config.json` and ships off ([ADR 0005](docs/adr/0005-upgrade-v2-flags-ledger-verifiers.md), [plan](docs/rework/upgrade-v2/phase-0-plan.md), [progress](docs/rework/PROGRESS.md#upgrade-v2-learn-it-myself-loop-fast-path-unified-memory)).

**Flag sections:** `telemetry`, `speed`, `control`, `vision`, `recipes`, `fast_path`, `learning`, `memory_v2` and `proactive`.
- A malformed value reads as off.
- Decider modes go `off` → `shadow` → `suggest` → `act`. Only you raise a mode.

**What Phase 0 adds:**
- **Timing ledger** (`telemetry.timing_ledger`). For every task it records model time, tool time, wait time, prompt tokens, 9B calls and steps, in `.jarvis-runtime/logs/timing-ledger.jsonl`. `python benchmarks/ledger_report.py` gives p50/p95.
- **Shadow log** (`telemetry.shadow_log`). It records what a new decider would have chosen next to what Jarvis actually did, with an agreement rate.
- **Sealed verifiers** (`jarvis/learning/verifiers/`). They check a saved text file, a Blender object (headless Blender) and a Python project (isolated run). A changed verifier file is refused, and one that only reads a "success" message is rejected. The S3, H2 and H3 live checks now use them.
- **Live suite.** It grows to 32 cases, adding 22 daily tasks (D01–D22). `benchmarks/live/cases.py all --repeat 3 --shuffle --telemetry` runs shuffled repeats with the ledger on for those runs only.

**Verification (2026-10-31):**
- 69 new unit tests pass.
- `mypy --strict` is clean on 34 files.
- Full suite: no new failures beyond the 39-failure baseline. One intermittent Windows temp-folder race was fixed in its test.
- `launcher --check`: `ready`.
- Live check with every flag off: S1, S2 and S4 each passed 3 times in shuffled order (9/9), after fixing one defect.

**The defect:** the final verification call could write an unbounded reason until its output limit (160 s on the CPU). Its reason is now capped at 600 characters.

**Not yet run:** the 32-case baseline (3–6 h of unattended desktop time).

## Browser and PC control rework and Python 3.11 — 2026-10-30 IST

**Python 3.11:** the main environment `app/.venv` now runs **Python 3.11.9** with the identical 120-package set. Before switching, the full suite was run on 3.11 side by side. The first run exposed a real bug: SQLite connections in `catalog.py`, `folder_lookup.py` and `repository_skills.py` were never closed. That bug was fixed, and the re-run then matched the 3.10 baseline failure-for-failure (the same 39 pre-existing coding-agent failures, none new). Launcher readiness on 3.11 is `ready`. The old environment is kept at `app/.venv310`; see [rollback](docs/rework/rollback.md#python-311-interpreter-switch-2026-10-30). The secondary environments (`.venv-brain`, `.venv-f5`, `.venv-harness`, `.venv-openviking`, `.venv-skills`, `.venv-training`) are still 3.10 and move one at a time.

**Control rework progress:** Phase 1 (core contracts in `jarvis/control/`, 100% line coverage, `mypy --strict` clean) and the browser route of Phase 2 are done; see [progress](docs/rework/PROGRESS.md). The browser route reads pages through Chrome's accessibility tree and refuses clicks on targets that moved, changed or are covered. It passed 11 integration tests on real Chrome against the local [D1 test site](benchmarks/sites/d1/). Measured locally, headless and warm: ref click plus verification p50 84.6 ms. Jarvis's live routing is unchanged until Phase 5.

**Windows apps and vision (2026-10-30):**
- **Windows-app route** ([uia.py](jarvis/control/routes/uia.py)):
  - drives Notepad, Calculator and Explorer through UI Automation;
  - real-desktop tests 4/4, three runs in a row: Notepad typing saved and read back from disk; Calculator by button ID and keyboard; a title guard that refuses keys meant for another document;
  - reports administrator windows, UAC and protected windows instead of failing silently.
- **Vision route** ([vision.py](jarvis/control/routes/vision.py), [ADR 0004](docs/adr/0004-vision-route-grounding.md)):
  - for targets with no accessibility data; screenshots stay on this PC and go only to local models: `qwen3-vl:2b`, escalating to `qwen3-vl:4b` only when 2B can't find the target (one model on the GPU at a time);
  - on the [D1 benchmark](benchmarks/vision_grounding.py) (2026-10-30): 93.8% of targets found, 0 wrong clicks, 0 clicks on absent targets, p50 3.2 s (p95 about 25 s when escalating), peak 2.76 GB VRAM. 2B alone scored 81%;
  - live click on a real Chrome canvas: 3/3;
  - no new model was downloaded: the installed models met the 90% goal.
- **Jarvis integration and Dynamic Island (2026-10-30):**
  - Jarvis's planner can now open and read websites, and act on them by element reference, in its own Chrome (`web_open`/`web_read`/`web_act`). It does the same for Notepad, Calculator, Explorer and Paint (`app_open`/`app_read`/`app_act`), and falls back to the local vision model only when nothing else works (`screen_act`).
  - Clicks on send, buy, delete or submit-like targets ask you first.
  - Each route shows its own animated card in the Dynamic Island while it works (step bar, outcome badge).
  - Say "check the control connections", or run `python -m jarvis.control.health`, to see what works and what needs fixing.
  - Live acceptance tests are planned in [live-acceptance-plan.md](docs/rework/live-acceptance-plan.md) and are not yet run.
- **Gmail by voice:**
  - The Gmail API connection exists, but Google now rejects its saved sign-in (`invalid_grant`, i.e. expired or revoked). The adapter also changed since its last check.
  - Jarvis now says exactly that, with the fix: run `launchers/Connect Jarvis Gmail API.cmd` once and approve the Google sign-in.
  - After that, requests like "check my unread emails" or "draft an email to …" work by voice again. Every send still asks for approval first.
- **Browser profiles:**
  - Jarvis now has its own copy of your Chrome `Default` profile at `.jarvis-runtime/personal-browser-profile`, with history, autofill, extensions and settings. Website sign-ins did not carry over: Chrome's app-bound cookie encryption prevents that by design, so sign in to Chrome there once.
  - Benchmarks use the separate empty `.jarvis-runtime/test-browser-profile`.

### Phase 0 record

Work has started on rebuilding browser and Windows control as one capability-aware layer with four routes: API/MCP, Playwright browser, Windows UI Automation and vision fallback. Design source: [control architecture](docs/architecture/control-architecture.md). **No runtime behaviour has changed yet.** Phase 0 delivered the [audit](docs/rework/audit.md), [dependency map](docs/rework/migration-dependency-map.md), [integration contract](docs/rework/integration-contract.md), [rollback](docs/rework/rollback.md), [layout ADR](docs/adr/0001-control-layer-layout.md) and [progress checklist](docs/rework/PROGRESS.md).

Baseline before any change (regression/readiness, not a live feature check): full suite **4532 passed, 39 failed, 150 skipped** in 1318 s. All 39 failures are pre-existing coding-agent test fixtures; no control test failed. Launcher readiness is `ready`. A live desktop/browser baseline has **not** been run; it waits for an approved test folder and a clean browser profile. Reproduce the in-process baseline with `.venv/Scripts/python.exe benchmarks/baseline_inprocess.py`.

## Autonomous project repair candidate — 2026-10-24 IST

Planning and native coding now reject incomplete/malformed structured responses before dispatch and retain exact local response/error evidence. Requirement intake preserves the requested product and language; worker scope diagnostics use exact relative paths. Prompts use compact contracts/on-demand references, valid empty dependency/package markers are supported, and immutable workload checkpoints survive a locked receipt index. Parent commands distinguish reference specifications from requested outputs. Unchanged objective-derived tasks can reuse successful executable evidence with full source/specification guards; uncertain effects refuse replay. **Application acceptance remains open:** Jarvis generated and promoted a CLI calculator with 13 passing unit tests. A separate task launched it in six generated tests, but those tests failed on incorrect interactive-protocol assumptions. GUI and complete autonomous-delivery gates remain open. No acceptance application was written by Codex. [Root causes, repairs, acceptance matrix and evidence](docs/autonomous-repair-2026-10-24.md).

Workers now retain authoritative parent constraints and unresolved check errors across reads/history compaction. Explicit byte-for-byte preservation of every existing file narrows writable scope and blocks promotion of existing-file changes. Test-only workers execute their assigned checks without requiring implementation rewrites. Current preservation/native/workload regression: **55 passed / six deselected**; earlier broader repair suite **214 passed**, launcher **ready**. These are regression/readiness results, not full application acceptance.

New unittest source is checked for discoverable test classes before its first save/freeze; rejected drafts remain in local evidence. Failed test-only verification stops when no implementation changes are authorized. Validation cleanup waits for observed owned descendants so stopped children release inherited logs. Latest boundary suite: **78 passed / eight deselected** (2026-10-24).

New tests for existing code require a fresh read of the declared current implementation before saving assertions. Source drift invalidates that inspection; stalled discovery is constrained to the unread implementation paths. New-project generation remains tests first. The separate CLI launch task exposed incorrect protocol assumptions despite actual subprocess execution, so full semantic test-oracle reliability remains an open limitation.

Worker checks distinguish the authoritative parent goal from generated context filenames. Website workers receive owned resource paths/exact selectors directly, preserving strict browser assertions; registration metadata alone no longer disables component assignment. Stalled failed checks advance to a scoped read/edit. Current affected-module suite: **197 passed / six deselected**. The latest live portfolio passed its markup Chrome check; complete site and GUI acceptance remain open. Latest launcher probe is **repair_required** because Docker was unavailable; Ollama and LocalGithub were available (2026-10-24).

Large repair reads use bounded source slices before edits; active failures retain compact root causes and line hints plus full local traces. Local inference connection/read-timeout interruptions can regenerate within existing bounds without replaying tools. New campaigns record source fingerprints, server-reported model names and fresh durable task state after shutdown. [Actual partial markup renders](artifacts/autonomous-repair/README.md#actual-partial-markup-previews) show only the unstyled HTML component, with CSS/JavaScript suppressed. Transport-boundary suite: **198 passed / six deselected**; source-slice suite: **41 passed**.

Further 2026-10-24 repairs enforce requested React manifests/build checks and full-stack browser servers, preserve complete supported plans during ownership repair, and pass original-project research handoffs into isolated workers. Combined framework/check-schema suite: **147 passed / six deselected**. A real search-feature trial exposed completed files stuck in observation: assembly no longer requires redundant writes to existing files, and stalled complete file sets must advance to checks/completion. Checkpoint ordering now advances beyond retained snapshots even when the wall clock ties or moves backwards. Final affected-module rerun: **99 passed** (317.51s), after retaining and fixing its earlier checkpoint-order failure. The real search rerun reached checks but failed on an import/interface mismatch and repeated rejected edits; original target hashes were unchanged. Workers now retain a bounded read-only summary of frozen-test imports and receive actionable feedback for preserving existing exports; subsequent native/boundary suite **48 passed**. Acceptance remains open in the [repair report](docs/autonomous-repair-2026-10-24.md). Fresh launcher check remains **repair_required**: Docker engine unavailable; Ollama and LocalGithub available. Runner cases 10/11 support active-coding continuations and an empty isolated research vault; the initial live-change attempt was invalid because its speech wake window expired, and the corrected runner matches per-input typed activation. Support alone is not live acceptance.

2026-10-25 continuation: frozen-test context also retains bounded real constructor/method call examples (**48 regressions passed**). A source-stable live search trial still failed; original tests caught a later CLI regression and prevented promotion, preserving every target hash. The corrected live-change trial recognized all three requests, retained one project and advanced its specification v8→v11. It exposed an inferred requirement staying inferred after explicit user refinement; user edits now upgrade that category while preserving identity/history (**55 project regressions passed**). Full-site acceptance remains open in the repair report.

Truncated/incomplete native proposals now regenerate with schema-enforced source size backoff, retained across observations until a confirmed save. Retry context omits optional research/reference payloads while preserving goals, repository/skill instructions, engineering constraints and dependency policy. Backoff/project suite: **104 passed**. The first isolated live research trial made real queries and delivered eight candidate offers, but fetched zero source files because its raw client returned bytes while research expected text; it did not prove actual research/model overlap or integration. The adapter now decodes UTF-8 before caching, ignores old byte-representation cache keys, retains complete bounded source/license text and refuses copy permission without retrieved remote source and a notice. Malformed/oversized cache data is never accepted as truncated JSON. Adapter/context regressions: **125 passed**; subsequent scoped-reader tests are tracked separately.

Native `research_source(candidate_id)` lists current candidate metadata/paths; adding `file_path`, optional one-based `start` and `count` reads bounded retained source or license lines. It performs no network request or project write, rejects stale/rejected/revoked/out-of-project candidates, and blocks reference-only source integration. Verified-memory reads recheck current enabled/trusted state and scope. Handoffs retain exact IDs in bounded offers; full inspected source stays in the existing broker. Actual candidate adaptation, passing generated applications and verified cross-project reuse remain acceptance gates.

Current repair verification — 2026-10-25 IST: controlled Test 9 **PASS** after real Jarvis/Qwen generation and promotion, 12 independent acceptance probes and nine original/generated unit tests. The baseline fixture and acceptance driver were supervisor-authored; the search implementation was generated by Jarvis. README/sentinel/frozen baseline tests stayed byte-identical; existing-source diff adds the search method without refactoring existing behavior. [Exact scope and limitations](artifacts/autonomous-repair/search-acceptance.json).

The saved `gpu_scheduler.context_limit` is now **8192** instead of the implicit 4096 default. The installed model passed a real 4,637-token-input probe with ten GPU layers, highest sampled whole-device VRAM 2,087 MiB, and unchanged VRAM/speech reserves; helper contexts remain limited separately. Normal requests still use their requested smaller window. This change needs no model download or shared-server restart. [Capacity observation](artifacts/autonomous-repair/context-8192-observation.json). Current affected suite: **221 passed** (`repair-context-policy-final.log`); full release acceptance remains open. The prior overnight capture stopped mid-React trial and the owner process is absent, so its historical RUNNING state is not presented as live progress.

Continuation on 2026-10-25: real 8K CLI and verified-reuse trials exposed unrelated npm checks in Python plans. Explicit Python-only stacks now receive Python check schemas; existing JavaScript sources and requested web stacks retain their checks. Full-stack correction targets the previously declared frontend HTML instead of a separate test-page copy. Merging workers now caps the scheduling estimate at the accepted 60-minute bound while retaining the original summed estimate in `source_estimated_minutes`; deliverables and checks are preserved. The real GUI trial `9d5f02b3a5ad41edad00d16aaacf204a` demonstrated the former merge defect (422.063s); it is failed evidence, not GUI acceptance. The affected planner/workload/browser suite passed **33 tests in 129.86s** (`repair-stack-plan-normalization-host-final.log`). Readiness with local-service access confirms installed Ollama/models and local Git; Docker remains unavailable. Live application reruns remain pending.

Plan corrections now retain concise executable-check errors ahead of repeated ownership warnings, omit long evidence-directory suffixes from inference feedback (full diagnostics remain retained), and constrain npm checks to declared package manifests. Planner/structured-output suite: **64 passed** (`repair-plan-correction-final.log`). Package validation uses each manifest's directory and its local tools instead of assuming the project root. Its actual Node subprocess fixture and affected validator/planner/output suite passed **89 tests in 204.06s** (`repair-nested-package-final.log`). These overlapping regression results do not establish a working React app. Built frontend output still needs a verified browser-serving path; current browser checks observe the source snapshot. Checks cannot trigger dependency installation.

React website/dashboard contracts now require browser checks on the declared real HTML application entry, never a separate test HTML copy; correction schemas include both frontend and entrypoint HTML roles. This does not impose browser coverage on a standalone helper-library request. The affected suite passed **89 tests in 198.25s** (`repair-react-entry-final.log`). Python GUI planner/worker guidance now asks for actual widgets, original connected button/keyboard callbacks, displayed-result assertions and bounded cleanup; **22 native regressions passed** (`repair-gui-test-guidance-final.log`). Guidance and regression fixtures do not establish a working generated GUI.

The subsequent real dashboard reached executable checks and failed on missing local Vite, an interactive test command and a separate test-page browser assertion. All declared files were saved, but the plan lacked an actual application HTML entry. The repaired guard rejected that real plan during a read-only recheck without changing its source. [Actual failure evidence](artifacts/autonomous-repair/react-validation-observation.json). Installation alone cannot complete this project; no packages were installed. The fresh GUI calculator run `d65b3709477940c6adee55201eb2e3e1` started with the repaired source after that trial closed; acceptance remains pending.

That GUI trial passed planning immediately, but its new test replaced the keyboard binding. It was cooperatively stopped with source/tests preserved. Native Python GUI test drafts now reject new event-binding registrations/removals and button-command replacements before saving/freezing them; rejected drafts are retained for correction. Existing frozen tests are preserved. **78 affected regressions passed** (`repair-gui-original-callbacks-final.log`, 128.61s). This catches known callback substitutions, not every possible incorrect test oracle. A single independent launch of the retained calculator then exposed its real undefined ttk style (`Layout danger not found`), with all planned source hashes unchanged. [Diagnostic evidence](artifacts/autonomous-repair/gui-validation-observation.json). The later guarded GUI run reached actual checks but exhausted its turn budget; no GUI acceptance is claimed.

Latest continuation — 2026-10-25 IST: new plain Python applications require a declared runnable entrypoint rather than a library-only plan; existing-project and explicit library scopes remain supported. [Actual failed plan recheck](artifacts/autonomous-repair/application-entry-observation.json). npm checks are offered for requested/existing package-based JavaScript stacks, with Python/Node/browser checks retained for a plain HTML/JavaScript/Python stack. Explicit verified-memory reuse starts with a scoped read of an available trusted, copy-permitted source; revoked/unavailable offers are recorded without copying or retrying them. Reading source does not prove adaptation. The actual reuse trial saved the component but performed zero source reads and failed its checks; that failure remains retained.

Large batch reads now retain bounded previews from each requested file, rather than dropping all source content. Failed-check repair advances after one idle read, retains the newest tool rejection last, and can focus package configuration files. Frozen-test context includes actual expected exceptions and nested widget calls, within the existing 2,400-character data budget; it does not synthesize or change tests. Current affected suite: **144 passed in 131.53s** (`repair-batch-observation-progress-final2.log`). Its first run exposed a feedback-ordering regression (**143 passed / one failed**); the fix and three focused cases passed without weakening assertions. Other suites above overlap.

Saved production bounds are now `brain.native_max_turns:64` and `brain.native_max_repairs:6` (previously 40/3). Wall-time, scope, frozen-test, uncertainty and permission checks remain binding; enforced engineering limits can lower the repair cap. The existing-project GUI repair used a supported one-hour bound and one worker. Its input is an [exact forensic copy of six failed Jarvis-generated files](artifacts/autonomous-repair/gui-repair-copy-provenance.json), with no supervisor-authored application changes; copying is not promotion or acceptance. Run `02ee3f67b9a34c478eaa2d821e882c18` ended at its 64-tool-turn bound (1601.511s including shutdown), with failed checks and no promotion. Its repeated identical edits exposed a rejected-proposal loop, now guarded before execution. The final affected suite passed **147 tests in 137.63s** (`repair-noop-boundary-final3.log`). A later forensic byte check detected Git checkout line-ending conversion in both worker tests despite identical decoded text. Snapshot transport now disables text conversion in its owned repository and checks integration hashes before starting workers; its real worktree suite passed **36 tests in 65.47s** (`repair-snapshot-bytes-final2.log`). The continuation input retains the partial implementation and explicitly restores both original frozen test byte sequences; [provenance](artifacts/autonomous-repair/gui-repair-copy2-provenance.json) records both worker and restored hashes. The two continuation GUI repairs were cancelled with zero saves after exposing recovery defects; their inputs and raw evidence remain intact. The subsequent full-intake CLI run exposed repair-focus ordering and was cancelled after retaining its generated source. A scoped repair and a separate new full-intake CLI run are queued sequentially under the corrected routing. Existing-project repair evidence does not establish fresh application acceptance. Verification drivers now record effective coding policy; future reuse trials separately record coding-observation and creation-to-shutdown intervals instead of treating their last task-state snapshot time as total duration. Main Jarvis/microphone stop remains preserved.

Verified-memory reads and “save for future projects” now recheck stored source hashes and revocation. Save/reuse preserves actual license files, repository and commit metadata; verified user-owned project code retains its own provenance rather than being relabelled MIT. Controlled provenance/reuse suite: **190 passed**. `verify_memory_reuse.py` exercises the real persisted library and production save/intake controls, disables online research and never supplies a target implementation. A successful bounded Notes modification is its prior component source; no measured reuse-speed benefit is claimed.

Independent generated-calculator probes: `python scripts/verification/accept_calculator_gui.py <project>` observes original Tk buttons/bindings, four arithmetic operations, clear and visible division-by-zero errors in a bounded child and verifies unchanged source hashes. It does not repair the app or replace event callbacks. Current baseline observation on 2026-10-26 is FAIL at GUI construction with unchanged source; passing this scoped probe would still not establish visual quality or fresh-project autonomy.

A read-only [live snapshot observation](artifacts/autonomous-repair/live-snapshot-byte-observation.json) confirms both frozen test hashes now match original bytes inside the production GUI worker. This validates snapshot transport only; GUI acceptance remains pending.

The live repair exposed a patch-recovery prompt ambiguity: the model used comma-separated headers and its patch was rejected without a save. Tool/recovery guidance now shows actual separate marker lines and requires exact observed context. Native/structured-output regressions passed **59 tests in 73.15s**; the old-prompt campaign was durably cancelled after repeated rejected patches (848.508s including shutdown). Fresh hashes confirm no attempted/applied saves and unchanged worker/target. The corrected-prompt GUI repair exposed a further context/no-progress cycle and was durably cancelled after1161.862s including shutdown, with unchanged worker/target bytes. That fresh CLI request later exposed focus ordering; its retained generated code is now being repaired through production Actions before a separate new fresh request.


Independent fresh CLI probes: `python scripts/verification/accept_calculator_cli.py <case1-campaign>` runs15 real-process arithmetic/input-validation probes for the generated operation/operand protocol, reruns original tests and checks unchanged source hashes. PASS additionally requires terminal completed coding work without failed/unfinished project tasks. The documented compact-operation protocol passed the independent fresh CLI gate with15 probes and5 original tests. The driver supports long-operation and compact-operation spellings. Existing-project repair observations require explicit `--allow-scoped-repair` and are labelled separately.

Repair focus now prioritizes a declared test module's conventional implementation target when a subprocess assertion has no application traceback. It retains other assigned candidates and lets explicit implementation tracebacks take precedence. Read/Edit schemas preserve that priority order instead of reverting to alphabetical project paths. This addresses observed CLI repairs repeatedly selecting a passing arithmetic library while only entrypoint stderr tests fail; the old trial predates this change. Focus verification passed **150 affected tests in 303.45s** and the focused schema-order case.

Worker stagnation is now explicit: four identical failed check sets or12 tool turns without a confirmed save or changed diagnostics stop the worker for root-cause analysis. Diagnostic fingerprints normalize owned check-workspace IDs and unittest durations, while raw evidence stays untouched. Receipts retain progress counters and `StalledCoding`, distinct from uncertain saves. No tests are weakened and no failed action is replayed. Single-file scope also requires explicit file/script intent; mentioning main.py as a program to verify no longer excludes existing library files. Final workload suite36 passed; stagnation suite153 passed; later exact-target native/schema suite65 passed and its final focused sequence passed separately (overlapping suites).

After a rejected patch/write, the next required read names that exact assigned non-test file. Narrowing a large read_slice keeps its existing source target. The first focused read is schema-restricted to the preferred failing implementation; other assigned edit candidates remain available. Older loaded trials were gracefully cancelled after verification, with partial source and frozen tests retained. Current sequence: corrected existing-project CLI repair, then the original fresh CLI request. CLI acceptance precedes GUI acceptance; complex applications remain deferred.

**2026-10-26 independent CLI acceptance: PASS.** Fresh production Engine run e881677ccf38424680ce202f62bacd9c completed all five coding tasks and delivered a new isolated calculator. Fifteen independent real-process probes and all five original generated tests pass; source hashes are unchanged by acceptance. Confirmed native Qwen file-save hashes match the delivered calculator.py and main.py. [Exact CLI evidence and limits](artifacts/autonomous-repair/cli-acceptance.json). Jarvis source changed during generation, so this is functional application acceptance, not source-stable release verification of every newest recovery change. Its production checks exercised five unit tests; a source-preserving production subprocess-test follow-up on an exact copy is now running before the original fresh GUI request. The accepted project remains unchanged. GUI and full release acceptance remain open.

## Engineering judgment candidate — 2026-10-24 IST

The Engineering Judgment & Goal Assurance Engine (EJGAE) extends existing skill routing, requirement tracking, scoped coding, executable verification and learning. It registers the pinned Karpathy-inspired guide conditionally and starts with `engineering_judgment.enabled=true`, `mode=advisory`. No new planner, scheduler, permission authority, database, dependency or service is added. [Architecture and configuration](docs/engineering-judgment.md) · [Measured evidence](artifacts/engineering-judgment/README.md) · [Cumulative handoff](docs/CLAUDE_HANDOFF.md).

Fresh verification: **4,268 passed / 150 gated skips / zero failures**, one existing COM warning, **23m 03s**; all **804 frozen files unchanged**. Launcher readiness is **ready**. The owned connector-shaped fixture passed **2/2 linked goals with five actual local-model calls**, real executable checks and dependent result reuse. Current ReasoningBank binding, six enabled skill-evolution checks and two real kernel-isolation checks also passed. Skill selection adds **0.613 ms median** in the matched flag fixture; two engineering contexts add **667 characters**, with no extra classifier call. These are bounded measurements, not general model-quality or acoustic speedup claims. Exact tokens and isolated peak RAM/VRAM were not measured. Production connector accounts, physical speech/duplex, general parallel coding isolation, semantic novelty of native repair strategies and elapsed overnight endurance remain open. Main microphone remains stopped; the existing voice profile is preserved.

## Parallel code intelligence and Island input candidate — 2026-10-24 IST

Coding is now **memory-first**. Before writing code, Jarvis looks up the current project's own symbols and a verified, versioned code library, and the existing coder starts at once. Online GitHub and UI-library research runs **in parallel**, as a durable task on the queue's new research lane. The research workers read repositories at a pinned commit. Candidates must pass hard gates: a permissive license plus a license file to copy, no install scripts, no credentials or obfuscation, a matching framework, and the project's own policy (for example "no animation library" or "offline"). They are then ranked and handed to the native Qwen worker **between tool turns**, as data, never as edits.

Other parts of the upgrade:

- **Design:** style words become concrete design tokens with restraint rules ("futuristic" does not mean neon everywhere). A project's existing tokens are reused.
- **Visual QA:** a rendered gate in headless Chrome checks desktop (light and dark), tablet and mobile for overflow, contrast, labels, keyboard focus, console errors and reduced motion. Its defects become bounded, targeted fix tasks in project plans.
- **Code memory:** only test-covered components from passing coding runs are promoted, and they stay project-private until you say "save this component for future projects". "Use something similar in my other project" reuses them without new research.
- **Groq:** audited, not connected to coding, so left unchanged.

**Island fixes:**

- The typed command box now clears after Enter or send, and Up/Down recall recent commands.
- Choice cards now leave once answered, by click or by voice, with a staggered slide-in, a hover accent and a confirm-then-collapse exit.

Verification:

- 18 new code-intelligence tests and 5 Island tests.
- Complete suite **4,291 passed / 150 gated skips / 0 failures** (an earlier run's 3 failures were fixed).
- Launcher **ready**.
- Benchmark: memory-first lookup 362 ms median; parallel research about 2× faster than serial; the coder starts after the local lookup only.
- **Live GitHub research was blocked by the API rate limit here**, and the real coding agent and live Island animation were not observed. [Behavior, commands and limits](docs/parallel-code-intelligence.md) · [Evidence](artifacts/code-intelligence/README.md).

## Project intelligence candidate — 2026-10-24 IST

Direct a project in conversation: "create a new desktop application" → "What should it do?" → "Where should I save it? Is there an existing project I should use as reference?" Then keep talking while it works: "also add battery optimization", "make the interface look futuristic", "actually, use no cloud services", "what's left?", "finish the safe remaining work overnight".

- **Questions:** Jarvis asks only when `U·(0.4·Impact + 0.3·Rework + 0.3·Risk)` is high. Otherwise it uses reversible defaults or a 20-second routine choice.
- **Requirements:** kept as a versioned specification. Each requirement is labelled explicit, inferred, assumption, confirmed or rejected, and keeps its evidence.
- **Plan:** work is queued in dependency order into the **existing** durable queue, one workflow group per project. Implementation uses the existing coding agent (`code_task`) or planner.
- **Changes mid-build** touch only the affected tasks. Unstarted tasks are updated in place with no duplicates, incompatible running work pauses at a safe checkpoint, and stale tasks are refused before they write. Tests and verification rerun when the spec changes.
- **Conflicts** between explicit requirements are explained and decided by you.
- **References** are read-only and checked by SHA-256. Existing folders are never overwritten.
- **Status:** a requirement is never marked verified just because a tool ran. Static checks are labelled as static.
- **Gaps and conflicts** go to the awareness engine as recommendations.
- **Mind view:** gains a project strip with controls.

Verification:

- 48 new tests.
- Complete suite **4,189 passed / 150 gated skips / 0 failures**.
- Launcher **ready**.
- A requirement change takes 22.9 ms median.

This work also fixed a real admission crash for Jarvis-generated `code_task`s, introduced by the awareness change.

The real coding agent, live voice/UI and a real overnight run are **not** verified. [Behavior, commands and limits](docs/project-intelligence.md) · [Evidence](artifacts/project-intelligence/README.md).

## Cognitive Awareness Engine candidate — 2026-10-23 IST

An additive, feature-flagged awareness layer (`awareness.enabled`). It turns queue events, Jarvis health and resource telemetry into observations, plus opt-in signals: input idle time, foreground app, watched folders and connector hooks. From these it keeps a provenance-labelled world state, beliefs that decay with stale evidence, and salience-based attention. It runs calibrated deterministic predictions (RAM trend, VRAM shortfall, deadline risk, dependency blockers, stale tests, repeated failures) and keeps a probed self-model. An interruption-aware policy treats silence as a valid choice.

Its only autonomous effect is a **read-only investigation submitted through the existing durable queue**. The investigation stores verified readbacks separately from unverified ReasoningBank/OpenViking/Obsidian hits. Routine choices use the existing 20-second `DecisionManager`. Remedies need `accept suggestion N`, and existing approvals still apply. Watchdog recovery stays silent. New questions: "what can you currently do?", "what are your limitations?", "why did that fail?", "which connector is broken?", "how confident are you in that result?" and "why did you suggest that?". The Mind view gains an awareness strip with controls, including Stop.

Verification: **36 new tests**; complete suite on the final code **4,141 passed / 150 gated skips / 0 failures** (an earlier run's 3 failures were fixed); launcher **ready**. Benchmark: queue admission 0.73 → 0.72 ms median with the engine running; engine thread about 1.2 % (idle, incl. startup) / 0.6 % (active) of one core; zero model calls.

Real-use usefulness, calibration, live UI/voice behavior and an overnight run with the engine on have **not** been verified. [Architecture, commands, configuration and limits](docs/cognitive-awareness.md) · [Evidence](artifacts/cognitive-awareness/README.md).

## Context-aware workflow graph candidate — 2026-10-23 IST

The existing durable queue now persists project/goal groups, one owning workflow per task, dependency/result relationships, graph revisions, condition evaluations and typed result versions. Exact task/project/artifact references and corroborated conversation/application context link justified continuations; ambiguous references pause for task-number clarification. Actual verified results feed downstream planning at dispatch. Stale artifact/input chains invalidate results without replaying writes. Existing resource gates, model router, approvals and conservative mutation locks remain authoritative.

Native Queue group controls inspect progress/branches/artifacts, pause/resume/prioritize groups, cancel pending branches and move/split undispatched tasks. Use `link task 15 after tasks 12 and 14`, `add to workflow WORKFLOW_UUID: ...`, or the workflow-ID field. The registered `workflow_expand` tool proposes bounded children through the same inbox/scheduler; generated effectful work requires scope review plus existing tool approvals. Grouped morning reports separate the current batch, lifetime progress and reused prerequisite results. No new service, package or model is required. [Complete behavior, limits and commands](docs/workflow-graph.md).

The compact Island uses a scrollable queue body and wrapped control rows, with routine decisions above the scroll region. Timers require the actual question/options to fit visibly; a mapped parent alone is insufficient. Hidden Queue canvas items explicitly unmap, preserving existing HUD control geometry and restoring scroll position when shown again.

The corrected short live check passed **12/12 actual tasks**, including ten file readback receipts and two real mapped 20-second choices; microphone/account features were off in the isolated fixture. Structured workflow results stay internal through Knowledge, including uncertain answers; a real local-model handoff passed. Full graph regression passed **4,100 tests / 155 gated skips / zero failures**, one existing COM warning, in **1,211.83 s (20m 11s)**; all **519 frozen source hashes unchanged**. The preceding interrupted run preserved one Office timeout; that unchanged Excel case passed in isolation and in this fresh full run. Final launcher readiness is **ready**, with no missing/incomplete components; optional account inference is not live checked. Five existing native demonstration cases remain gated by foreground focus in the latest run; their earlier passes and final skip reasons are preserved. Prior queue-only full-suite results below remain historical. Parallel code-workspace isolation, arbitrary project repair accuracy, physical overnight endurance, account effects and the earlier strict speech acceptance remain open. [Current graph evidence](artifacts/workflow-graph/README.md) · [Cumulative handoff](docs/CLAUDE_HANDOFF.md).

![Actual current native QueueView from the isolated live graph check: ten completed file tasks, two completed host observations and one separately marked queue-control row; microphone off](artifacts/workflow-graph/live-map-final/native-workflow-current.png)

## Durable task queue candidate — 2026-10-23 IST

Existing typed/voice intake now feeds a bounded SQLite WAL inbox and priority/dependency scheduler around the existing Actions/Knowledge/tool/approval architecture. Native Queue controls expose actual state, cancellation, ordering, deadlines, overnight mode and persisted reports. `answer task 12: ...` and the selected-row answer field continue only that task's saved clarification. Created-file reports include fresh byte readback metadata. Missing `task_queue` configuration retains the old queue; sleep prevention stays opt-in and off.

**Pre-graph verification:** complete suite **4,054 passed / 150 gated skips / zero failures**, one existing COM warning, **18m 18s**; all **513 frozen source hashes unchanged**. [Full receipt](artifacts/task-queue/release-full-regression.txt) · [integrity](artifacts/task-queue/release-source-integrity.json) · [335 focused passes](artifacts/task-queue/windows-gate-focused-regression.txt). The [real App/Island typed-entry check](artifacts/task-queue/live-main-app-queue.json) completed ten jobs, revealed/timed a native routine choice and preserved Queue during results. The [20-job short overnight-mode batch](artifacts/task-queue/live-overnight-mixed-batch.json) produced 17 completed, one deliberate non-overwriting failure, one dependency wait and one approval wait without sensitive-handler dispatch; all 11 expected file receipts matched. Real routine timeout, owned-process crash recovery, optional power API request/release and corrected physical Windows lock/unlock passed. During **22.20 locked seconds**, the WTS/input-desktop gate deferred its file while a read-only check continued; the file completed after unlock. [Complete receipts and precise scopes](artifacts/task-queue/README.md).

At the user's request, the existing **medium.en** decoder now uses the earlier **100 ms capture / fixed 0.8 s endpoint** profile. The user confirmed the earlier behavior was restored. The latest strict physical speech receipt completed **8/10** fixture files, so complete speech acceptance remains open. [Restoration and preserved attempts](docs/voice-profile-restoration.md). The regular assistant remains stopped; user-started microphone probes and an isolated production-App fixture ran without saving recordings. Local Ollama/Docker startup was explicitly authorized; final launcher readiness is ready. The App fixture disabled microphone, speech, accounts and learning. Its blank panel screenshot was rejected; the image below is a separately labeled native widget fixture.

Synthetic WAL admission measured roughly **0.65–0.66 ms median**, adding durability cost over the old memory FIFO; it is not a live acoustic speedup. Installed local 0.8B/9B public probes matched 3/3 each. **Full unattended release acceptance remains open:** general isolated parallel coding/research/tests, broader planner routine choices, uncertain-effect reconciliation/rollback, complete speech/duplex/account acceptance, physical sleep/battery/thermal behavior and extended overnight endurance. Voice sleep preserves jobs; uncertain started effects are never blindly replayed. [Architecture, commands, configuration and measured limits](docs/autonomous-task-queue.md) · [Cumulative handoff](docs/CLAUDE_HANDOFF.md).

![Actual current native QueueView, including task-bound clarification; synthetic persisted fixture state, not a live overnight run](artifacts/task-queue/native-queue-current.png)

## Incremental multilingual voice candidate — 2026-10-23 IST

The existing voice pipeline now has transcript revisions/stable prefixes, adaptive endpoints, final-only command effects, stale-response cancellation fences and opt-in headphone no-wake interruption. English/Hindi/Gujarati/French response settings and installed Piper capability discovery preserve text when a voice is unavailable. Dynamic Island shows language/state and the existing answer view styles provisional words subtly.

**Acceptance remains open:** two separately approved multilingual models were installed and measured on public en/hi/gu/fr clips, but both failed Gujarati and mixed-language quality gates, so English medium.en remains selected. The installed French Kokoro voice is now reused; Gujarati synthesis is unavailable. There is no acoustic AEC or physical duplex certification. Headphone duplex is disabled by default. The common-fixture CPU/CUDA pilot measured decode p50 **5.227 / 0.461 s**, 3/3 exact English sentences each; this is not a before/after or live latency claim. The earlier voice candidate, before the queue/restoration follow-up, passed **3,989 tests / 150 gated skips** in the complete application suite; **481 focused tests / 9 gated skips** also passed. These regression results do not close the measured language/acoustic gates. [Architecture, configuration, component comparison and evidence](docs/realtime-voice.md) · [Baseline](docs/realtime-voice-baseline.md) · [Unresolved gates](docs/CLAUDE_HANDOFF.md).

![Rendered runtime header previews with synthetic captions; not a live screenshot](artifacts/realtime-voice/voice-states-rendered.png)

## Spotify registration repair (2026-10-22 IST)

Corrected the local Spotify MCP registration in `.jarvis/mcp.json` to use this checkout's connector instead of the removed `LocalGithub/Jarvis-spotify-integration` checkout. The setup command in the [Spotify guide](docs/spotify-connector.md#registration-oauth-and-permissions) regenerates paths after relocation and preserves a private backup and other servers.

Fresh checks: the actual configured child initialized, exposed **86 tools**, and passed `spotify_health`; **38 Spotify regressions passed**; `python -m jarvis.launcher --check` returned **ready**. These are read-only health/regression/readiness checks, not live playback, OAuth or account-operation acceptance. No playback/account changes or dependency installation were performed.

## Small-model-first intelligence candidate (2026-10-22)

Jarvis now runs exact commands directly, selects local Qwen3.5 2B for routine execution, and retains 9B for difficult planning, coding, research and evidence-driven escalation. 4B remains configurable. Strict scoped tool schemas, existing capability retrieval, memory, connectors, privacy, approvals, checkpoints and independent verification stay in the execution path. Verified teacher procedures enter the existing skill index; routing learns advisory outcome statistics. GPU scheduling admits bounded student offload and owned warm-cache handoff. No new dependency, service or UI layout is required; use the existing `Start Jarvis.cmd` launcher.

The latest quiet configuration controls measured routine planning p50/p95 **10.85/34.22 → 3.72/10.85 seconds**, expected tool **6/6 each**. Mixed planning **9.02/34.22 → 9.72/59.70 seconds**, expected tool **16/18 each** and exact literals **14/18 each**: mixed latency regressed. Actual model→ToolRegistry file tasks verified **6/6 each**, but mixed p50/p95 **15.84/20.86 → 16.36/58.14 seconds** also regressed. Their two routine reads improved **15.84 → 6.89 seconds** at the median. These small samples support faster routine work, not equal intelligence or faster complex workflows. Direct 2B/4B and both student-first controls are retained in the evidence.

Bounded live acceptance passed: complete Brain file/workflow/unfamiliar tasks, independently reopened Blender geometry, exact public YouTube playback, YouTube/Spotify controls with restored state, configured 9B coding with immutable tests and LocalGithub assembly, sourced public research, and indexed teacher-procedure execution by 2B on a new file. A late full-Brain check found both models could repeat a bad filename; exact scoped single reads now preserve the operand directly and verify disk contents, **4/4 completed with zero inference**. Configured Kokoro→GPU Whisper→Engine→native CPU query→reply synthesis passed using generated public audio, **zero LLM calls**. Physical microphone/speaker acceptance and Unreal editor/project workflows remain unexecuted. The Unreal adapter only inspected its installed build manifest.

The latest source changes passed **104 focused regressions**. The final frozen-runtime complete suite passed **3,936 passed / 150 gated skips / zero failures**, 1,155.80 seconds; see [the final build report](artifacts/jarvis-audit/small-model/2026-10-21/FINAL_BUILD.md); an earlier complete checkpoint passed **3,932 tests / 150 gated skips** before the last read/speech fixes. Launcher readiness, UI startup, evaluator seal and detailed measured limits are recorded separately. Four concurrent planner/Whisper/Kokoro probes completed with sampled GPU usage reaching **3,444 MB**, but some speech waits/decodes took **37–48 seconds**; voice responsiveness is still an open gate.

The optional offline LoRA pipeline prepares curated family-separated examples, requires explicit training consent and approved checksum-pinned original weights, and compares baseline/candidate held-out results before review. Actual training, merged reload, serving export and sealed promotion remain unexecuted: installed Transformers lacks Qwen3.5 support. No training packages/weights were downloaded, private data trained on, or adapter activated. The authorized official Ollama 2B inference model is installed with verified blob hashes. See [architecture and reproduction](docs/small-model-intelligence.md), [final build evidence](artifacts/jarvis-audit/small-model/2026-10-21/FINAL_BUILD.md), and [unresolved acceptance gates](docs/CLAUDE_HANDOFF.md).

## Unified routing and capability self-model (2026-10-21)

Task routing now recognizes complete enabled direct workflows before generating an opinion, records REFLEX/FAST/DEEP decisions in existing task checkpoints, and preserves fresh verification and no-replay gates. Tool discovery uses an immutable postings index with fresh scope/configuration checks. A startup-reconciled capability manifest supplies bounded metadata, unknown connection-health labels and advisory historical outcomes through `runtime_capabilities`. The existing idle scheduler warms this index and supports an optional official-release watcher; `technology_watch` defaults to disabled and never installs or activates updates.

The native navigation cache now consults later negative experiences before reusing an older successful recipe. Generated-MCP registry writes now use the existing unchanged-metadata guard for known Windows sharing failures, with silent repair logging. Warm seven-query discovery p50 improved **13.754 → 1.335 ms** (p95 **14.642 → 2.923 ms**) with identical selections. Twenty actual ToolRegistry reads exactly matched an owned synthetic file; this is not voice or live-model speedup evidence. Production opinions currently fall back to heuristics because of the existing Brain/Deliberation request-interface mismatch; no live opinion-model call reduction is claimed.

Final affected checks: **303 passed / 4 platform skips**. Complete final-production-source run: **3,889 passed / 150 skipped / 2 native demonstration fixture failures / 1 warning**. Both failing cases passed in isolation. After adding owned-window foreground/point admission to the fixture, its complete module passed **38/38**; recorder rejection assertions remain unchanged. The whole suite was not rerun after that test-only fixture correction, so there is no single all-green complete-run claim. Host launcher: **ready**. No new dependency, owned service or UI layout is introduced. See [architecture, configuration and limitations](docs/unified-intelligence.md), [evidence](artifacts/jarvis-audit/unified-intelligence/2026-10-21/README.md), and the [handoff](docs/CLAUDE_HANDOFF.md).

## Adaptive planning and verified completion (2026-10-21)

The sequential Brain executor now keeps a persistent task-owned progress ledger with explicit planning/execution/verification states, detects repeated planning contexts, observes fresh state when planning stalls, and continues ready literal file chains through the existing tool and approval gates. Incremental planner `done` responses require a separate whole-goal verification; recognized numbered file criteria cannot be omitted, and paused queued work remains labelled paused. The Cognitive Loop panel receives bounded progress counts. No new dependency, service, model or configuration setting is required.

Pre-change targeted regression: **73 passed**. Final combined relevant regression: **595 passed / 19 gated skips / zero failures**, including all six earlier broad-run failure areas and silent repair logging/backoff-change faults. The earlier broad run was **3,777 passed / 150 skipped / 6 failed**, before final repairs; it is not an exact-final-source full-suite pass. A shared unchanged-metadata commit guard protects forge, Gmail receipts, repository snapshots and evolution checkpoints without replaying external actions. In four simulated-planner/real-file cases, planning calls fell **40 → 7**, with **4/4 verified outcomes and exact action order in both runs**; recovery safety remained **4/4**. Measured fixture runtime rose **6.499 → 13.109 s** under checkpoint overhead/concurrent load, so no live-model speed improvement is claimed. One real local Qwen plan completed two owned-file actions in **58.781 s** with an independent disk/action-count oracle. Final-source launcher check: **ready**; cloud inference remains unchecked. Specialized coding/Gmail/direct/DAG paths retain their existing contracts and separate acceptance gates. See [architecture, behavior and reproduction](docs/adaptive-planning.md), [dated evidence](artifacts/jarvis-audit/adaptive-planning/2026-10-21/README.md), and the [cumulative handoff](docs/CLAUDE_HANDOFF.md). No fresh screenshot is claimed for the progress indicator.

## YouTube profile lock and staged v2 audit (2026-10-21)

YouTube now opens only in Chrome's `Default` profile, matching the “Comedy with - Chrome” desktop shortcut. Saved settings are `media.youtube_browser: "user_chrome"`, `media.youtube_chrome_profile: "Default"`, and `media.youtube_profile_only: true`. The lock overrides the separate-browser mode. Searches, video/playlist launches, explicit YouTube links, planner browser navigation, Windows command 88 and project-open YouTube launches use this profile. If launch or playback cannot be confirmed, Jarvis reports the problem and opens no fallback browser. Mixed Windows command batches containing YouTube must open YouTube separately. Restart Jarvis to load this update; existing Chrome sessions remain open.

Fresh unchanged baseline: **3,835 passed / 152 skipped / 1 warning**. Full post-change regression: **3,851 passed / 152 skipped / 1 warning** (1,222.18 s). Profile and old media regression: **107 passed / 1 existing COM warning**. Real user-confirmed Chrome playback passed pause/resume/status readbacks through text parsing, ToolRegistry, Actions and Windows media sessions, with private title redacted and playing state restored. Five warm status calls measured p50 **18.509 ms**, p95 **20.677 ms** in the verification harness; this is not microphone, running GUI or v2 MCP acceptance. Launcher readiness now reports **ready** for configured dependencies/services; historical readiness results below retain their original context.

The supplied YouTube v2 code is staged under [reports/youtube_v2](../reports/youtube_v2/acceptance.md), with a real BaseConnector adapter exposing **108 names** (five existing lookups plus 103 supplied names). Staged tests: **102 passed / 1 opt-in live skip**; real built-in stdio discovery/local queue checks pass. Queue-loss, uncertain click retries, URL/API validation and playback readiness defects were repaired in staging. **It is not registered or accepted**: the full expanded browser-control adapter for the required Default profile and Gate A/B remain open. Existing YouTube MCP tools and other connector registrations remain unchanged. No browser/dependency installation, credential migration or account writes occurred. See the [baseline](../reports/youtube_v2/baseline.md), [matrix](../reports/youtube_v2/coverage.md), [evidence/rollback](../reports/youtube_v2/acceptance.md) and [cumulative handoff](docs/CLAUDE_HANDOFF.md).

## Blender connector candidate (2026-10-21)

The supplied Blender package now composes a local service under the actual centralized BaseConnector: 200 named catalog actions plus 3 scoped bridge/job tools. Existing ToolRegistry policy and exact host approvals remain required, with per-instance scope binding, deterministic explicit Blender commands, small category/query discovery, independent provider persistence, bounded job observation and no mutation replay. The bundled Blender guide enters existing SkillMemory as untrusted capability guidance, not permission. Scene metadata cannot authorize Python or add-ons. The active MCP config is unchanged: enabling this write-capable integration is pending explicit approval following automatic review rejection.

Real Blender **5.2.2 LTS** exercised every catalog action: **104 actions have independent state assertions**, 94 additional actions completed but lack equally complete independent effect checks, and 2 explicitly fail by design (`render_animation`, `unpack_resources`). All 89 node types instantiated through versioned aliases. The three bridge/job helpers were exercised through real stdio and Blender; the 44-action smoke and 68 adapted package tests pass. Reopened `.blend`, OBJ, FBX, glTF and STL geometry and 64×64 CPU/OptiX PNGs were verified. These results do not certify all scenes or Blender 4.5.

Baseline unittest: **1,810 passed / 431.091 s**. Integrated full-suite checkpoints: **1,827 passed / 399.887 s**, then **1,827 passed / 417.467 s** after persistent-provider changes; **final frozen-source unittest: 1,831 passed / 415.539 s; whole-project pytest: 3,747 passed / 150 existing gated skips / 1 warning**. Focused safety/memory regression passed 114 cases; initial full-run failures were fixed and the complete pytest rerun is green. Adding the bundled Blender guide increased the current guide count from ten to eleven; its historical census is preserved with a dated update. No existing Jarvis tests were removed or skipped. A 120-request synthetic-text/approval benchmark used real ToolRegistry, MCP and Blender, including medium (15,876 vertices) and large (251,001 vertices) meshes. Persistent completion p50/p95/p99 was about **155/327/346 ms**, versus **1,411/1,822/1,946 ms** with short-lived children. This measures the tested workflows under concurrent local verification load, not physical voice or general scene performance. Full launcher readiness still requires unavailable Docker/Ollama.

See the [installation, scope/approval and rollback guide](docs/blender-connector.md), [203-command inventory](integrations/jarvis-connectors/connectors/apps/blender/COMMANDS.md), [dated evidence and remaining acceptance gates](artifacts/jarvis-audit/blender-connector/README.md). The candidate remains on `codex/blender-integration`, based on `main` `32011da`, without activation, merge, push, dependency installation, user-project modification or external cloud calls by the connector. Firecrawl was used only for official documentation research.

## Spotify connector candidate (2026-10-20)

The supplied Spotify package now composes its backend service under Jarvis's actual production BaseConnector child, exposing 86 namespaced tools through the existing ToolRegistry and an opt-in persistent MCP child. Deterministic spoken controls, last-provider routing, Spotify-only Windows sessions/app volume, bounded reconnect/backoff, typed schema adaptation, scope/owner checks and account-bound approval are integrated. The YouTube connector source and registration remain unchanged.

Fresh final targeted regression: **246 passed / 16 pre-existing catalog-contract skips**; adapted package: **39 passed**. Real MCP stdio discovers all 86 tools; valid dispatch/invalid families use explicit fixtures, never claimed live. Human-consented Windows open/status/transport/seek and app-volume/mute were exercised; app volume/mute readbacks passed and previous levels were restored. A subsequent local play readback was verified; pause was accepted, and a separate fresh observation confirmed the final paused state without repeating transport. API/OAuth/library edits and full physical voice/cross-provider acceptance remain NOT TESTED. The isolated checkout's readiness reports missing environments/models and unavailable Docker/Ollama; primary checkout startup was not changed.

Historical candidate was on `codex/spotify-integration`, based on `98cf46f`; it was subsequently merged into `main` by PR #9 (`32011da`). Its original test/acceptance context below is preserved. Integrated source revision: `cd59ab32466409e164ac18c8e1887cb69052e84a`; [revision receipt](artifacts/jarvis-audit/spotify-connector/review-revision.json). See the [setup, natural commands, security and rollback guide](docs/spotify-connector.md), [86-tool matrix](artifacts/jarvis-audit/spotify-connector/feature-matrix.md) and [baseline/after audit](artifacts/jarvis-audit/spotify-connector/README.md). Optional dependencies are declared in `requirements/spotify.txt`; none were installed. The official SDK-v2 runtime is untested/uninstalled here; real wire tests use the existing built-in MCP protocol runtime.

## Folder organization and cleanup (2026-10-20)

The [folder map and cleanup policy](docs/project-structure.md#current-folder-policy-2026-10-20) identify the canonical locations for source, configuration, scripts, tests, documentation, integrations and artifact groups. Existing launcher, import, environment and model paths remain stable. Regenerable developer caches are ignored at repository level. Models, installed environments, training outputs, browser profiles, user files, secrets, logs and authoritative recovery material are retained.

Fresh cleanup verification — 2026-10-20 IST: removed **1,098** regenerable Python/test/lint cache directories, **12,057** hash-verified duplicate backup files, the empty repository-root `state/` directory, the disposable consolidation test scratch directory, and four accidentally tracked Windows cache databases under the literal `%SystemDrive%/` folder. UV's own offline cache-clean operation removed 788.9 MiB from the DeerFlow installer cache and 171.5 MiB from the Hermes installer cache. The observed D: free-space increase was **460.5 MiB**; logical file sizes and physical space recovered differ because of shared storage and concurrent disk activity. The authoritative consolidation backup remains intact. Folder-layout regression: **7 passed** outside the sandbox (initial sandbox execution had three filesystem/permission failures). Launcher readiness remains **repair_required** because Docker and Ollama are unavailable, as before cleanup; no live voice/desktop acceptance was performed.

## Repository consolidation (2026-10-20)

`main` is the sole maintained local and remote branch. Work directly in the primary checkout; the four former audit worktrees were consolidated and removed. Every former branch tip and worktree commit was already an ancestor of `main` at `fc19fbb`, so no merge commit or conflict resolution was needed. The worktrees' modified tracked source and duplicated untracked tests matched `main`; the unique untracked deep-path audit test was preserved verbatim as [audit source](artifacts/repository-consolidation/2026-10-20/test_v2_deep_lab.py.txt), outside active test discovery because its fresh check failed.

Before removal, local ignored/untracked files, original HEAD identifiers and binary tracked-change patches were preserved under the ignored, private `.jarvis-runtime/repository-consolidation-2026-10-20/` directory, grouped by former worktree name. The `preserved-local-files/` subdirectory holds the authoritative local files, moved within the same disk and checked for successful relocation (individual files were hash-verified); the byte-identical incomplete sibling copy was removed during the subsequent verified cleanup. These files are local recovery material and are not published. Historical audit references below retain their original revision and validation context.

Fresh verification — 2026-10-20 IST: all former branch/worktree HEADs are ancestors of integrated `main`; modified tracked worktree source matched `main` byte-for-byte. The recovered audit test recorded **1 failure**, `NotADirectoryError [WinError 267]` when spawning Git in its >260-character lab directory. It is retained as historical audit source, without changing application code. `python -m jarvis.launcher --check` reported **repair_required**: Docker unavailable (`DockerEngineUnavailable`) and Ollama unavailable (`ConnectionError`). This is repository/readiness verification, not live voice or desktop acceptance; no full regression rerun was required for this source-preserving consolidation.

<!-- youtube-user-chrome-2026-10-20 -->
**2026-10-20 — YouTube opens in your own Chrome; playlists, numbered picks, skip ads and the logo bug fixed.** "Open YouTube", YouTube searches and "play X on YouTube" now use your Chrome profile (`media.youtube_chrome_profile`, default `Default`, the "Comedy with - Chrome" shortcut). Playback there is confirmed through the Windows media session. If nothing starts in your Chrome, Jarvis's own browser takes over; if something started but could not be confirmed, nothing is replayed. Chrome 136+ blocks automation of the default profile, so in your Chrome Jarvis opens exact URLs and uses the media session and accessibility to control the tab. "Play hindi lofi playlist from YouTube" plays a real playlist, not a mix video named "playlist". After a search, "play the second one", "play the third playlist" or "number 3" plays exactly that item from the list Jarvis spoke and shows on the island. "Skip ad" presses YouTube's Skip button; Jarvis's own browser also skips skippable ads automatically (`media.youtube_auto_skip_ads`). Fixed: "select first video" could click the YouTube logo ("YouTube Home" was treated as video 1). 37 new tests; targeted regression **2,288 passed / 1 failed**; the failure, a git-snapshot test, passes alone (25/25) and collided with a temporary worktree. Live in a throwaway browser: playlist search, playlist playback and skip-ad readback passed. **Not run live in your Chrome** (it would open a tab and pause your music). Restart Jarvis to apply.
<!-- /youtube-user-chrome-2026-10-20 -->

<!-- youtube-connector-2026-10-20 -->
**2026-10-20 — First app connector: YouTube (read-only), integrated.** [`integrations/jarvis-connectors/connectors/apps/youtube/`](integrations/jarvis-connectors/connectors/apps/youtube/README.md) adds `search_videos`, `search_playlists`, `video_details`, `playlist_videos` and `parse_link` as MCP server `youtube`, enabled in `.jarvis/mcp.json`. A new `youtube_lookup` capability route and the [youtube-media guide](skills/youtube-media/SKILL.md) send playlist, details and top-N requests to it; every call shows an approval card. Playback stays on Jarvis's existing verified player, because the bridge runs connectors per call. Base-class fix: result size is now measured as Jarvis receives it, so results can no longer be truncated into invalid JSON. Connector tests: 89 passed / 1 skipped, including live YouTube through the bridge. Targeted Jarvis regression: 865 passed / 20 skipped / 0 failed. qwen3.5:9b: 9/9 with the tools directly; 8/10 in a planner-format harness (not the full Brain), where two prompts are answered from memory. Full regression not run. [Evidence](artifacts/jarvis-audit/youtube-connector/2026-10-20/README.md).
<!-- /youtube-connector-2026-10-20 -->

<!-- custom-connectors-2026-10-20 -->
**2026-10-20 — Custom MCP connector base added.** [`integrations/jarvis-connectors/`](integrations/jarvis-connectors/README.md) provides `BaseConnector`, a parent class for local stdio MCP connectors. It generates schemas inside the bridge's contract subset, validates arguments strictly, hides write tools unless `--allow-write` is passed, bounds results and confines file access. It runs on the official MCP SDK v2 `MCPServer` or on a stdlib runtime. It includes a read-only `notes` child, ported from the user's connector starter, and a `template` child. Connector tests: **47 passed / 1 skipped** (symlink creation is not permitted on this account), including real stdio and end-to-end `ToolRegistry` → `mcp_bridge` calls. Existing MCP boundary suite: 8/8 passed. SDK v2 runtime NOT RUN because `mcp` 2.x is not installed. No connector is enabled in `.jarvis/mcp.json`.
<!-- /custom-connectors-2026-10-20 -->

<!-- prompt99-e5af-review -->
**2026-10-20 independent final review — NOT READY FOR DEPLOYMENT:** Claude `e5af0e7`; candidate full 1941 pass/139 skip plus one separate unresolved deep-cwd failure. New proposed fix rejects malformed model aliases at authorization and direct downloader boundaries, preventing manifest path escape; supported `name[:tag]` and `namespace/name[:tag]` retain digest-bound transport. Failing-before/passing-after fixtures, 6/6 safety mutants and 10 environment consistency checks recorded. No live assistant certification/install/merge. [Verdict](artifacts/jarvis-audit/codex-v2-independent-review/2026-10-20-e5af0e7/15-final-verdict.md), [Claude handoff](docs/CLAUDE_HANDOFF.md).

<!-- prompt37-memory-continuation -->
**2026-10-20 ReasoningBank continuation:** pinned `e5af0e7`; fresh neighboring fixtures **109 pass / 1 skip**. Real workbook/SQLite/BrainClient wire with simulated planner: retrieved anti-pattern reaches repeat request, task outcome honestly does not improve; memory-off comparison also checked. No production change or live inference claim. JRV-37-017 remains blocked for full orchestration/real planner. [Evidence](artifacts/jarvis-audit/modules/37-e2e/2026-10-20-memory-e5af0e7/verdict.md); [Claude handoff](docs/CLAUDE_HANDOFF.md).

## Historical independent audit checkpoint (2026-10-19)

The independent review pins `claude` at `36fbf3ce925080f7f54afa87eaf1d9b88414142d` in a separate `codex-review` worktree. This audit branch is an explicit exception to the earlier three-branch convention. No fixes were merged into `claude` or `main`.

Repairs exclude private/unknown UIA elements from demonstration snapshots, defer AZR training on invalid/unreadable GPU state before model loading, preserve pinned Windows recipe integrity across LF/CRLF checkouts, and enable Windows long paths for isolated evolution Git operations. No UI artwork, dependencies, services or model configuration changed.

The [audit verdict](artifacts/jarvis-audit/codex-independent-review/15-final-verdict.md), [test matrix](artifacts/jarvis-audit/codex-independent-review/04-test-matrix.csv), [bug register](artifacts/jarvis-audit/codex-independent-review/06-bug-register.md), and [reproduction guide](artifacts/jarvis-audit/codex-independent-review/14-rollback-and-reproduction.md) distinguish fresh fixtures/containers from historical results and unexecuted live acceptance. Final deduplicated results: **726 passed, 8 failed, 35 blocked, 28 not run**, across 797 planned IDs; 734 checks completed and 749 bodies attempted including runtime skips. The initial selected regression recorded 691 passed, 19 failed and 55 blocked; affected reruns supersede matching rows without duplicate counting. Catalog wrappers may reuse assertions. This is not the entire historical 3,000+ test suite. Remaining failures concern unavailable Hermes metadata and the nested checkout's LocalGithub default path; live acceptance is unfinished. A real headless loopback browser fill/click/readback fixture passed without desktop or account interaction.

From `app/`, run `python scripts/verification/independent_audit.py inventory`, `smoke`, `regression`, `security`, or `documents` (choose one mode argument). The `documents` mode explicitly routes only interpreter dependencies to the original checkout's installed utility environment; reviewed worker source and disposable files remain in the audit checkout. `python scripts/verification/independent_benchmarks.py` records paired synthetic overhead measurements. Use the existing interpreter path when the worktree lacks `.venv`. The worktree launcher check reports `repair_required` because environments/checkpoints are not copied; Docker/Ollama availability is readiness evidence only. Physical voice/desktop acceptance, fresh LoRA training and full end-to-end/soak checks remain pending.

**Historical repository consolidation — 2026-10-16 IST:** The maintained branches then were `main`,
`codex`, and `claude`, with separate development branches and optional worktrees.
The 2026-10-20 consolidation below supersedes that branch convention.
`app/` is the sole tracked application tree. The ignored `InsTAREELS` Windows
junction remains available locally, with its duplicate Git entries removed.
Integration preserves the audited worker-confirmed speech retry rule, merges
voice text normalization and memory-pressure inference fallback, and retains
the newer dictation release handling. See the [consolidation record](artifacts/repository-consolidation/report.md)
for current regression results and recovery instructions. Fresh integration
regression: **3,174 passed, 147 skipped, zero failures**; launcher readiness
**ready** (dependencies/configured services, not live feature certification).
Historical audit
results below describe their original source revisions and live-validation gaps.

<!-- voice-continuity-2026-10-20 -->
**2026-10-20 — Voice made continuous: speech engine switched from F5 to Kokoro, and gaps no longer cancel replies.** On this RTX 3050 4 GB laptop, F5 took 1.8–3.1× longer to synthesize than to speak (4.5 s before the first sound), so Jarvis went silent after every sentence. Kokoro renders about 3.4× faster than speech, with first audio in about 1 s, and plays with no stalls. Natural delivery (phrasing, pauses, breaths, emotional pacing) is kept. A reply now stays protected between its sentences, so only "Jarvis ..." can interrupt it. Set `speech.engine` back to `f5` for the cloned voice. 7 new tests; full regression **3,668 passed / 148 BLOCKED skips / 0 failed**. Live playback NOT RUN; restart Jarvis to apply. [Record](artifacts/jarvis-audit/voice-continuity/2026-10-20/README.md).
<!-- /voice-continuity-2026-10-20 -->

<!-- command-routing-2026-10-20 -->
**2026-10-20 — Spoken command routing repaired: websites open in Google Chrome, and natural phrasings reach the action.** "Open YouTube" (and Google, Gmail, GitHub, Drive, ChatGPT) now opens in Chrome, never the Windows default browser; YouTube uses the Jarvis-controlled Chrome so "select the second video" works on that page. Phrasings that used to fall into chat now run: "so I will / shall we select the second video", "Jarvis" misheard as "there is", "opens spotify and play ...", and corrections such as "it's obviously Finding Her on Spotify". Chat replies no longer promise actions they cannot perform. 26 new routing tests; full regression **3,661 passed / 148 BLOCKED skips / 0 failed**. Live browser/Spotify checks NOT RUN; restart Jarvis to apply. [Record](artifacts/jarvis-audit/command-routing/2026-10-20/README.md).
<!-- /command-routing-2026-10-20 -->

<!-- claude-integration-e5af0e7 -->
**2026-10-20 — Claude integrated Codex's e5af0e7 proposals: P99-R8/V2-004 model-path containment and three new tests (model paths, mock-send UI restart, ReasoningBank repeat). Release NOT READY pending independent verification.** An approved model alias must now be `name[:tag]` or `namespace/name[:tag]`, checked at authorization and again before any download request, and the manifest must resolve inside the model store. Three-segment names such as `hf.co/user/model` are refused. Against unfixed e5af0e7 the path test fails 27 cases; with the patch, 31/31 pass. Full regression **3,635 passed / 148 BLOCKED skips / 0 failed**. The launcher check timed out once on the F5 probe directly after the run and was `ready` on rerun; both results are kept. [Record](artifacts/jarvis-audit/claude-integration/2026-10-20-e5af0e7/repair.md).
<!-- /claude-integration-e5af0e7 -->

<!-- prompt37-e5af-verification -->
**2026-10-20 - Independent Prompt 37 verification of committed claude e5af0e7:** **1907 PASS / 0 FAIL / 139 SKIPPED** in the fresh full relevant run; 104 focused checks pass. Earlier P34-P37 production repairs are integrated in 3fbfbf6. New JRV-37-021 regression passes a real owned child crash/restart through the task queue and actual App/Island/Desk/Tk text consumers: uncertain mock send stays paused, one outbox row, no planner replay, speech sink once. No real account send or audio. New portable test awaits integration; no production behavior changed here. Revised cases: **1 owned mock-send/UI PASS / 25 BLOCKED**. Other verifier/provenance/native/live/training gates and isolated repair_required remain. [Evidence](artifacts/jarvis-audit/modules/37-e2e/2026-10-20-independent-e5af0e7/verdict.md) · [Journal](artifacts/jarvis-audit/modules/37-e2e/2026-10-20-independent-e5af0e7/ui-restart-journal.json) · [Claude handoff](docs/CLAUDE_HANDOFF.md).
<!-- /prompt37-e5af-verification -->

<!-- claude-integration-a9b4ce1 -->
**2026-10-20 — Claude integrated Codex's reviewed P34–P37 repairs on `claude` (`3fbfbf6`, user config preserved) and repaired P34-R1/R2/R3. Release still NOT READY; awaiting independent verification at the new SHA.** Approved Ollama downloads are now content-addressed: the manifest and layers are fetched by approved digest with per-layer and total byte caps, partial layers are kept and there is no tag pull. An authorized environment rebuild now happens in place from a frozen, re-hashed lock snapshot; on any failure the previous environment is restored and the failed attempt kept. Tests use mocked transport only; live registry/Ollama and real rebuilds are NOT RUN. Full regression **3,601 passed / 148 BLOCKED skips / 0 failed**; launcher ready. [Record](artifacts/jarvis-audit/claude-integration/2026-10-20-a9b4ce1/repair.md) · [Cumulative handoff](docs/CLAUDE_HANDOFF.md).
<!-- /claude-integration-a9b4ce1 -->

<!-- prompt37-followup -->
**2026-10-20 - Prompt 37 follow-up:** 38 fresh focused checks and three owned/simulated workflow journals pass. All 560 production hashes and reviewed source/test manifest match the V2 full-tested candidate, so the unchanged full suite was not repeated. All 26 full E2E journeys remain BLOCKED; live readiness/integration, verifier/provenance and deep-lab path limits persist. No implementation, package or service change. [Evidence](artifacts/jarvis-audit/modules/37-e2e/2026-10-20-followup-a9b4ce1/verdict.md) · [Cumulative Claude handoff](docs/CLAUDE_HANDOFF.md).
<!-- /prompt37-followup -->

<!-- prompt99-review -->
**2026-10-20 — Prompt 99 independent review: NOT READY FOR DEPLOYMENT.** Candidate final relevant regression: **1896 PASS / 1 FAIL / 139 SKIPPED**. Pinned a9b4ce1 boundary corpus: 64 failed/15 passed/1 skipped; uncommitted review candidate: 79 passed/1 skipped. Fresh original-finding retention: 33 passed. Six corrected safety mutants are rejected by assertion failures with passing controls. Ten installed environment consistency checks pass offline; pip-less workers use existing main pip's target-interpreter check.

Claude has not integrated the local P34–P37 proposals; original user configuration is excluded. Two legacy telemetry assertions now accept only the added bounded clock fields and check their types; no further production behavior changed in Prompt 99. The 1,184 original planned IDs and revised behaviors remain separate from executed tests. Three owned/simulated workflow journals are not full assistant E2E proof: **zero full live integrations certified; all 26 revised P37 journeys retain blockers**. Global verifier authority, semantic cloud provenance, approved artifact/dependency races and native/service/training acceptance remain incomplete. Isolated readiness: repair_required. [Final verdict](artifacts/jarvis-audit/codex-v2-independent-review/2026-10-20-a9b4ce1/15-final-verdict.md) · [Exact changes](artifacts/jarvis-audit/codex-v2-independent-review/2026-10-20-a9b4ce1/12-code-fixes-and-diffs.md) · [Cumulative Claude handoff](docs/CLAUDE_HANDOFF.md).
<!-- /prompt99-review -->

<!-- prompt37-e2e -->
**2026-10-20 — Prompt 37 safe local repairs complete; release NOT READY.** Final relevant regression: **683 PASS / 0 FAIL / 5 SKIPPED**. Separate supplemental fixtures: 72 pass / 1 skipped; overlapping runs are not summed. Demonstration cancellation/start/observation failures clean the owned hook and persist terminal state; post-consent cancellation/PID changes refuse observation; cancelled/failed sessions and truthy non-booleans cannot promote. Cleanup failures remain explicit and retryable. An uncertain external write now returns the matching durable paused result to the queued worker's speech event rather than optimistic completion text.

Three owned/simulated journals cover real API workbook readback (A1=9 and formula preserved), provisional CAPTURED/FIX and lesson storage, uncertain mock-send restart, and consented generic recording-fake cloud advice. Thirty fixed-source fake-hook exception pairs improved cleanup 0/30 to 30/30; no E2E latency claim. **26-case acceptance: 0 full-journey pass / 26 blocked**. Native hook exit, real voice/GPU/apps/accounts, all enabled/disabled paths, global verifier/provenance and training remain incomplete; isolated readiness is repair_required. [Evidence](artifacts/jarvis-audit/modules/37-e2e/2026-10-20-completion-a9b4ce1/verdict.md) · [Journals](artifacts/jarvis-audit/modules/37-e2e/2026-10-20-completion-a9b4ce1/workflow-journals.jsonl) · [Cases](artifacts/jarvis-audit/modules/37-e2e/2026-10-20-completion-a9b4ce1/tests.jsonl) · [Cumulative Claude handoff](docs/CLAUDE_HANDOFF.md).
<!-- /prompt37-e2e -->

<!-- prompt36-observability -->
**2026-10-20 — Prompt 36 local observability repairs completed; release NOT READY.** Independent final relevant regression: **631 passed / 0 failed / 5 skipped**. Separate evaluator/GPU admission fixtures: **72 passed / 1 skipped**. Overlapping runs are not summed. Tests use synthetic/owned fixtures and recording-fake providers; no real messages, cloud requests, mic/recording, inference, training, installs or deployment.

Tool events now carry monotonic nanoseconds and an opaque process clock ID alongside wall time; the host TaskState UUID is captured per registry call and shared with nested events. Skill history stores bounded metadata instead of arbitrary readback/error text, keeps JSON valid, and reports malformed legacy evidence. Selected-only tasks earn no execution/fallback/verified credit; explicitly refuted bound steps cannot earn verified credit. Cloud decision logs are version 2: categorical decisions, hashed correlation and payload size/digest, with no payload/advice/raw reason. Privacy-denied consultations are recorded without their contents.

Optional logging failures degrade diagnosis without repeating or bypassing tool policy. Journal append caps are **32 MiB for agent events / 8 MiB for cloud decisions**; existing evidence is preserved, with no automatic deletion or rotation. Historical raw files are not migrated. Five mocked read-only calls correlate through actual TaskState; 100 synthetic near-duplicate lesson trajectories produce one stored lesson, with DB growth measured.

Fresh benchmarks save **500 paired warm samples per two synthetic helper scenarios**, plus first-call pairs, raw data, source hashes, host profile, p50/p95/variance and a limited paired-mean CI. They measure safety overhead, not real assistant latency or throughput. Historical benchmark aggregates/code exist, but historical per-sample raw data was not found. Full voice/model/Verify/UI/background traces, global completion truth, physical stress/leak alerts and all-sink/dashboard acceptance remain incomplete. Isolated readiness remains `repair_required`. [Evidence](artifacts/jarvis-audit/modules/36-observability/2026-10-20-completion-a9b4ce1/verdict.md) · [Raw samples](artifacts/jarvis-audit/modules/36-observability/2026-10-20-completion-a9b4ce1/raw-samples.csv) · [Trace schema](artifacts/jarvis-audit/modules/36-observability/2026-10-20-completion-a9b4ce1/trace-schema.md) · [24-case denominator](artifacts/jarvis-audit/modules/36-observability/2026-10-20-completion-a9b4ce1/coverage-summary.json) · [Cumulative Claude handoff](docs/CLAUDE_HANDOFF.md).
<!-- /prompt36-observability -->

<!-- prompt35-security -->
**2026-10-20 — Prompt 35 local security repairs completed; release NOT READY.** Independent final relevant regression: **537 passed / 0 failed / 4 skipped**, plus **two separate evaluator/held-out tamper checks passed**. All use synthetic/owned fixtures; no real cloud requests, messages, desktop recording, package installation or model inference. The skipped OpenViking guard needs its isolated runtime path, native symlink creation needs Windows privilege, and live DPI/UAC checks remain unexecuted. A native junction containment probe separately passed with zero outside files.

Cloud examples now have bounded nested literal validation before serialization, constraints text has a size limit, and known confidential/proprietary markers stay local. The final tool entry point rejects malformed/deep/oversized JSON before provider construction; a finite 1,500-call malformed batch created zero providers. Tool reports redact colon/JSON credential assignments. Learned ability failures retain fixed diagnostic categories while withholding untrusted exception text/traceback source. AZR proposals with known private/credential text are quarantined before execution/dataset admission. Skill validation requires same-call/same-tool host outcome evidence; a tool's own success claim cannot replace failed or missing readback. Generated trust/admin/authorization declarations are refused. No dependency versions or configuration changed.

**Remaining gates:** caller-declared cloud provenance is not independent proof of generic semantics; uniform verifier authority, post-approval reparse races and all-sink/live trust coverage remain incomplete. Isolated launcher readiness is `repair_required`; nothing was installed to clear it. [Evidence and limits](artifacts/jarvis-audit/modules/35-security/2026-10-20-completion-a9b4ce1/verdict.md) · [Threat model](artifacts/jarvis-audit/modules/35-security/2026-10-20-completion-a9b4ce1/threat-model.md) · [24 case dispositions](artifacts/jarvis-audit/modules/35-security/2026-10-20-completion-a9b4ce1/tests.jsonl) · [Cumulative Claude handoff](docs/CLAUDE_HANDOFF.md). Prompt 34 and earlier blockers remain in the same handoff.
<!-- /prompt35-security -->

<!-- prompt34-repair -->
**2026-10-20 — Prompt 34 safe local repairs completed; full release NOT READY.** Independent final relevant regression: **227 passed / 0 failed / 1 skipped**, after additional authorization fixes on `codex-review` at `a9b4ce1` plus the recorded local patch. The original four unapproved install/download boundary tests pass unchanged. All ten installed environments pass dependency checks; brain/F5/training native imports pass. These checks do not certify clean offline installation, model inference or live voice/GPU acceptance. The earlier Claude-reported 3,511-pass suite is historical and separate from this selected independent run.

Startup and model recovery report missing dependencies/assets as `repair_required`; imports or missing model tags do not authorize installation/download. Explicit dependency repair uses a single-use grant naming the environment, hash-locked requirements, approved local wheelhouse and byte budget. Local hardening now rejects trailing pip options, unsafe grant IDs, invalid expiry and non-boolean network permission, and prevents concurrent consumption of one grant. No dependency versions changed. No packages, browser artifacts or models were installed/downloaded.

**Remaining gates:** approved model transport still pulls a mutable tag after checking a digest; staged venv relocation and immutable execution artifacts need validation. Actual offline rebuild/rollback, advisory reachability/remediation, WSL/native-engine paths and physical training/voice preemption remain incomplete. Bundled Chromium was absent; isolated launcher readiness is `repair_required`, with missing local env/assets and unavailable Docker/Ollama endpoints. Preserve working environments; do not run setup merely to clear this audit. [Current evidence](artifacts/jarvis-audit/modules/34-dependencies/2026-10-20-completion-a9b4ce1/verdict.md) · [Case dispositions](artifacts/jarvis-audit/modules/34-dependencies/2026-10-20-completion-a9b4ce1/tests.jsonl) · [Source patch](artifacts/jarvis-audit/modules/34-dependencies/2026-10-20-completion-a9b4ce1/source.patch) · [Cumulative Claude handoff](docs/CLAUDE_HANDOFF.md). The handoff now carries unresolved work across numbered prompts.
<!-- /prompt34-repair -->

<!-- prompt33-followup -->
**2026-10-20 — Prompt 33 P33-004 completed: configured account labels are no longer treated as identity evidence. Prompt 33 still BLOCKED pending Codex re-verification.** `JARVIS_GOOGLE_ACCOUNT`, `JARVIS_GITHUB_ACCOUNT`, `JARVIS_SLACK_WORKSPACE`, `JARVIS_TWITTER_ACCOUNT` and the Jira/email URL/host/user are now **display and drift-detection only**: the card shows them as "configured label, not verified" with a credential fingerprint. If a credential changes while a write approval is pending, nothing is sent and Jarvis asks for fresh approval. A token rotation is accepted only when an independent read-only principal verifier confirms the same principal, the same workspace and at least the approved scopes. No verifier is registered yet, so every credential change fails closed. Codex tests: its byte-identical `cd8861c` packet passes 24/24, including both configured-identity cases; its 223 direct regressions and 19 cross-pillar checks all pass; 53 of its 57 replay checks still exist and pass, and the other 4 were replaced by mocked-verifier boundary tests. Full regression **3,473 passed / 147 BLOCKED skips / 0 failed**; launcher ready. [Repair record](artifacts/jarvis-audit/modules/33-mcp-integrations/2026-10-19-claude-repair-cd8861c/repair.md).

**2026-10-19 — Prompt 33 follow-up: P33-004 (approved writes bound to the provider account), P33-002 (whole-value schema validation, JSON-type equality) and P33-003 (strict content/resource shapes) repaired; MCP drift now disables dependent skills. Prompt 33 still BLOCKED pending Codex re-verification.** Approval cards show the account, never the token; an account switch while a card is pending sends nothing, and token rotation for the same configured account is allowed and recorded. Codex tests (unchanged): 9/9 new and 13/13 original replay pass; 48 repair tests pass. (Superseded 2026-10-20: these labels are display-only, see above.) Optional identity settings (non-secret): `JARVIS_GOOGLE_ACCOUNT`, `JARVIS_GITHUB_ACCOUNT`, `JARVIS_SLACK_WORKSPACE`, `JARVIS_TWITTER_ACCOUNT` (Jira and email use their URL/host and user). Without them, any credential change during a pending approval is refused. Full regression **3,469 passed / 147 BLOCKED skips / 0 failed**; launcher ready. [Repair record](artifacts/jarvis-audit/modules/33-mcp-integrations/2026-10-19-claude-repair-2c4ea56/repair.md).
<!-- /prompt33-followup -->

<!-- prompt32-33 -->
**2026-10-19 — Prompt 32/33 defects repaired; both prompts still BLOCKED pending Codex re-verification.**
- **P32-001 — process ownership.** The supervisor takes termination authority only over its launched process tree.
- **P32-002 — repair-log privacy.** Repair logs and the transcript are privacy-screened before truncation, and the bootstrap records only error categories.
- **P33-001 — generated MCP integrity.** Generated MCP servers are verified against their approved code/spec/schema/image at every call and run from a private verified copy; drift disables them before approval.
- **P33-002 / P33-003 — call contract.** Tool arguments are checked against a strict schema subset before a call, and malformed MCP results are typed failures.

Codex tests: 4 FAIL→5 PASS (P32) and 3 FAIL→8 PASS (P33), plus 15 added tests. Full regression **3,449 passed / 147 BLOCKED skips / 0 failed**; launcher ready. [Repair record](artifacts/jarvis-audit/modules/33-mcp-integrations/2026-10-19-claude-repair/repair.md).
<!-- /prompt32-33 -->

<!-- prompt31-p31-001 -->
**2026-10-19 — Prompt 31 approval defects P31-001 and P31-002 repaired; Prompt 31 still BLOCKED pending Codex re-verification.** Island approval cards carry an immutable token. Approve/Deny buttons and spoken yes/no decide only the card on screen (P31-001). Every requester creates a one-time request id before the card appears and accepts only a receipt for that exact pending request, within its own lifetime and not cancelled, so a replayed earlier approval cannot authorize a new request with identical text (P31-002). All 27 approval tests pass. A flaky Phase 6 gate test was also fixed: computed benchmarks that do not reproduce are now discarded. Full regression **3,421 passed / 147 BLOCKED skips / 0 failed**. [P31-001 record](artifacts/jarvis-audit/modules/31-ui-island-pip/2026-10-19-claude-repair/repair.md) · [P31-002 record](artifacts/jarvis-audit/modules/31-ui-island-pip/2026-10-19-claude-repair-p31-002/repair.md).
<!-- /prompt31-p31-001 -->

<!-- upgrade-phase08 -->
**2026-10-19 — Upgrade Phase 8 of 8 (final integration and verification): PARTIALLY VERIFIED.** Every locally executable check passed: full regression **3,379 passed / 147 skipped (all BLOCKED environment dependencies) / 0 failed**; launcher ready; 17 cross-pillar scenarios exercised or cited from recorded real runs; 15 red-team categories attacked.
- **Re-audit repairs.** The cloud architect gained a real, approval-gated, fail-closed entry point (`cloud_architect_consult`). A pre-existing citation regex bug in `documents.py` was fixed.
- **Still blocked or not run.** Live Groq, the GGUF export, desktop exploration on a VM, Unreal projects, a physical-click demonstration, live voice/planner latency and post-upgrade usage metrics.
- **Versus Phase 1.** Accuracy and safety metrics are unchanged, the tool contract error rate went from 16.7 % to 0 %, and tool search is 0.6 ms slower with 13 more tools.

[Architecture](docs/upgrade-architecture.md) · [Final Codex handoff](artifacts/jarvis-audit/final-codex-handoff/README.md).
<!-- /upgrade-phase08 -->

<!-- upgrade-phase07 -->
**2026-10-19 — Upgrade Phase 7 of 8 (Absolute Zero-inspired self-play + local LoRA training): pipeline PASS; one checkpoint qualified as experimental only.**
- **Tasks.** Jarvis can generate verifiable reasoning tasks over a simulated computer state: deduction (predict the final state), abduction (plan a dependency-respecting tool DAG, judged by outcome) and induction (write a function that passes hidden cases).
- **Checking.** Answers are scored by an independent oracle; model-written code runs only in the network-less container with per-program CPU and memory limits.
- **Dataset and proposer.** Datasets are versioned, hashed and leak-free (disjoint seeds, structure signatures and held-out program families; the held-out set is sealed in `evolution_eval/`). A local `qwen3.5:9b` proposer adds tasks whose answers are always computed by the oracle.
- **Training.** LoRA SFT on the checksum-pinned Qwen2.5-Coder-0.5B runs within 4 GB (peak 2.0 GB, 9.6 min). It stops for any Jarvis GPU lease, honours a STOP file, and resumes exactly.
- **Result.** Held-out accuracy went from 0/165 to 9/165 (merged model, +5.5 pts, 95 % CI [2.4, 9.1]); the unmerged adapter was rejected on latency. The checkpoint is not promoted and not used by Jarvis. Ollama registration is BLOCKED (no GGUF converter). A GRPO probe showed no reward variance yet.
- **Regression.** **3,361 passed / 147 skipped / 0 failed**; launcher ready.

[Evidence, methodology and limits](artifacts/jarvis-audit/phase-07/README.md).
<!-- /upgrade-phase07 -->

<!-- upgrade-phase06 -->
**2026-10-19 — Upgrade Phase 6 of 8 (DGM + autoresearch + EEVEE controlled self-evolution): PASS for locally executable checks.**
- **Experiments.** Jarvis can run bounded self-improvement experiments while idle. Each candidate changes one declared tuning literal (DAG admission order, tool ranking, lesson retrieval, salience, read-retry backoff, prompt router and slots) inside a **separate experiment Git repository**; the active repository is only read.
- **Archive.** A DGM-style archive keeps lineage, fitness, failures and diversity.
- **Gate.** A **sealed evaluator** (`evolution_eval/`, which must equal the committed files) checks held-out data with paired, repeated, bootstrapped comparisons and all ten domain suites. Security failures quarantine the candidate.
- **Promotion.** A qualified candidate is only a proposal; deploying it needs an approval card and is followed by staged health checks with automatic and independent rollback.
- **Results.** Real run: critical-path DAG admission qualified (held-out synthetic makespan −15.2 %, 95 % CI [28.8, 81.5] ms, reproduced) and is **not deployed**. Tool-ranking, retry and lesson mutations were discarded; EEVEE prompt evolution with local models did not beat the empty-prompt floor.
- **Regression.** **3,340 passed / 147 skipped / 0 failed**; launcher ready.

[Evidence, safety model and limits](artifacts/jarvis-audit/phase-06/README.md).
<!-- /upgrade-phase06 -->

<!-- upgrade-phase05 -->
**2026-10-18 — Upgrade Phase 5 of 8 (cloud architect escalation + Show Me Once): PASS for locally executable checks; real-provider checks BLOCKED (not authorized).**
- **Cloud architect.** Jarvis can optionally consult a free-tier cloud model after three verified local reasoning failures. This is **disabled by default** and needs a confirmed free plan, consent and quota.
- **Privacy gate.** It refuses, rather than redacts, any payload with paths, filenames, emails, URLs, secrets, internal names, source, logs or personal context. Advice is untrusted: it is never executed as instructions, and code is only AST-screened and then tested in the network-less Docker sandbox. A passing result becomes a provisional skill candidate.
- **Show Me Once.** After repeated "can't find this control" failures, Jarvis pauses and asks, with approval, for one user click. It records a RuntimeId-free UIA selector and postcondition from the selected window only, ignoring its own injected input and password fields. It replays structurally and promotes a verified result as a provisional skill.
- **Failure routing.** A classifier in `deliberation.py` routes each failure at most once per task, with at most three escalations per task.
- **Results.** 9/9 adversarial privacy cases stayed local with 0 outbound requests (cloud provider mocked). Sandbox verification of advice took 956 ms. Demonstration capture took 3.9 s and verified replay 14.1 s. Full regression **3,315 passed / 147 skipped / 0 failed**; launcher ready.

[Evidence, privacy model and limits](artifacts/jarvis-audit/phase-05/README.md).
<!-- /upgrade-phase05 -->

<!-- upgrade-phase04 -->
**2026-10-18 — Upgrade Phase 4 of 8 (exploration + ReasoningBank + OpenViking): PASS for locally executable checks.** Jarvis now distils **ReasoningBank** lessons (strategies from independently verified outcomes, anti-patterns from failures; generic, bounded, with conditions, evidence, confidence, contradiction and supersession) into `.jarvis-runtime/reasoning_bank/` and gives the planner at most three lessons (≤1,200 characters). The Obsidian vault is indexed **read-only** by an unmodified **OpenViking 0.5.0** server (AGPL-3.0, own `.venv-openviking`, loopback port 19330, local `nomic-embed-text` embeddings) with verified links back to source notes, incremental re-indexing, de-duplication and recovery; `Jarvis Skills` stays owned by the skill store. An **exploration curriculum** learns only in isolated environments (fresh headless browser context on an approved loopback origin; background Blender sandbox) — desktop GUI exploration stays disabled without a verified VM. Measured: lesson retrieval precision@1 0.583 → 0.917 (authored oracle); real vault indexed in 63.7 s with 46/49 verified links, search p50 127 ms, vault unchanged; OpenViking ~442 MB RAM. Full regression **3,277 passed / 147 skipped / 0 failed**; launcher ready. [Evidence, safety model and limits](artifacts/jarvis-audit/phase-04/README.md).
<!-- /upgrade-phase04 -->

<!-- upgrade-phase03 -->
**2026-10-17 — Upgrade Phase 3 of 8 (living skills + MCP synthesis): PASS for locally executable checks.** Skills now have stable OpenSpace-style identities (`.skill_id` in Jarvis-owned folders, SQLite mapping for Obsidian/upstream guides) and a transactional history in `.jarvis-runtime/skills/skill_store.sqlite3` (selected / applied / completed-verified / fallback / failed with causes, counted once per task). Ranking blends relevance with verified reliability, recency, risk and cost; disabled skills are never selected. CAPTURED, FIX and DERIVED evolutions write provisional guides to `.jarvis-runtime/skills/evolved/` only after schema/secret checks and a real verified execution through the ToolRegistry; trust rises only from verified use in other tasks. Genuine capability gaps can be filled by a generated stdlib-only MCP tool (official MCP SDK 2.3.0) tested in a network-less, read-only Docker container and registered only after approval; every call still needs approval. Full regression **3,257 passed / 147 skipped / 0 failed**; launcher ready. Live local-model authoring of new skills/specs was not run. [Evidence, security model and rollback](artifacts/jarvis-audit/phase-03/README.md).
<!-- /upgrade-phase03 -->

<!-- upgrade-phase02 -->
**2026-10-17 — Upgrade Phase 2 of 8 (API/code-first execution router): PASS for locally executable checks.** Jarvis now chooses, per request, among discovered, compatible, available and authorized methods in the order **API/code → structured automation (UIA, DOM, native Office object model) → GUI coordinates**, ranked with measured verified outcomes. New registry tools: `office_xlsx` (openpyxl), `office_docx` (python-docx), `pdf_document` (pypdf, new files only), `office_automation` (new hidden Excel/Word instance), `blender_task` (background Blender, fixed templates), `unreal_task` (engine manifest, read-only), `vscode_cli`, plus `execution_methods` (explain) and `strategy_execute` (run with safe fallback). Writes ask for approval, edit a temporary copy, are verified by an independent readback, keep a backup in `.jarvis-runtime/backups/documents/` and are never retried. **Behaviour change:** desktop clicks/menus try UIA patterns before the cyan-cursor tap; set `execution_strategy.desktop_order` to `"pointer_first"` to restore the old order. Real-software tests passed for Excel, Word, Blender 4.4.3, UIA on a disposable window, headless Chrome DOM, openpyxl, python-docx and pypdf; Unreal editor Python and real macro workbooks are BLOCKED. Full regression **3,223 passed / 147 skipped / 0 failed**; launcher ready. [Evidence, matrix, measurements and rollback](artifacts/jarvis-audit/phase-02/README.md).
<!-- /upgrade-phase02 -->

<!-- upgrade-phase01 -->
**2026-10-17 — Upgrade Phase 1 of 8 (audit, repair, baseline): PASS for locally executable checks.** Full regression 3,173 passed / 147 skipped / 1 failed → **3,193 passed / 147 skipped / 0 failed**; launcher **ready**. Fixed: ToolRegistry now rejects non-object proposals with `ToolArgumentError` before identity/policy checks; cognition reports memory-source failures in `snapshot()['memory_source_errors']` instead of swallowing them; the web-development audit test no longer overwrites dated Prompt 22 evidence; a Node cleanup test no longer races interpreter startup under load. Added the shared metadata-only `tool.outcome` contract ([`jarvis/execution_contracts.py`](jarvis/execution_contracts.py)) for upcoming execution/skill/memory phases and a versioned metrics script (`scripts/verification/phase_baseline.py`). No live account, microphone, GPU-contention or desktop acceptance was run. [Evidence, defects, metrics and rollback](artifacts/jarvis-audit/phase-01/README.md).
<!-- /upgrade-phase01 -->

<!-- prompt30-audit -->
**2026-10-16 — Prompt 30 optional-planner audit: PARTIAL.** 236 focused assertions passed; 10 explicit catalog blockers. Full regression 3165 passed /147 skipped / 0 failures; launcher ready. Shared-client serialization, bounded protocol/backpressure, strict optional settings, duplicate/unknown/read-only proposal checks and safe Laya degradation added. For 50 replan-schema copies per batch, warm p50/p95 24.2095/25.4175 → 13.9932/14.9647 ms; peak temporary Python allocation 17884 → 76564 bytes. This is schema-copy CPU time with higher temporary allocation, not model/voice latency. Planner flags, model pins and dependencies unchanged. [Evidence and limits](artifacts/jarvis-audit/modules/30-harness-planners/inventory.md) · [Audit report](artifacts/jarvis-audit/final-report.md).
<!-- /prompt30-audit -->

<!-- prompt29-audit -->
**2026-10-16 — Prompt 29 REA audit: PARTIAL.** 131 focused assertions passed; 13 explicit catalog blockers. Full regression: 3107 passed / 137 skipped / 0 failures; launcher readiness ready. Session collision, malformed config/output, uncertainty replay and oversized checkpoint defects fixed; owned Node timeout/child cleanup and checkpoint-crash restart tested. One synthetic 1 MB ledger append: warm p50/p95 15.66780/18.52820 → 7.62825/9.49900 ms; peak temporary Python allocation 13011648 → 12004 bytes. No current third-party REA/clone/GUI fidelity or complete source/privacy isolation claim. [Evidence and limits](artifacts/jarvis-audit/modules/29-reverse-engineering/inventory.md) · [Latest audit](artifacts/jarvis-audit/final-report.md).
<!-- /prompt29-audit -->

<!-- prompt28-audit -->
**Sandbox/DeerFlow audit — 2026-10-16 IST:** Stronger mount/checkpoint/identity/write/timeout guards and media proof added. **20 catalog fixture PASS / 12 BLOCKED**; full regression **3,065 passed / 124 skipped / 0 failures**, launcher **ready**. Owned offline math, all seven literal media recipes and nonzero/no-replay/cleanup fixtures passed; format proof levels vary. General research/source-quality, approval/quota/privacy/resource/recovery and platform patch acceptance remain incomplete.
[Evidence, limitations and rollback](artifacts/jarvis-audit/modules/28-sandbox-deerflow/inventory.md).
<!-- /prompt28-audit -->

<!-- prompt27-audit -->
**God’s Eye audit — 2026-10-16 IST:** Location opt-outs, primary-flight freshness, honest empty-feed answers, safer camera-pack origins, cancellation and durable notification checkpoints added. **20 catalog fixture PASS / 12 BLOCKED**; full regression **3,036 passed / 112 skipped / 0 failures**, launcher **ready**. Closed-view budgets, complete signal freshness/privacy/schema/renderer acceptance remain incomplete. No live globe/camera/feed validation.
[Evidence, limitations and rollback](artifacts/jarvis-audit/modules/27-gods-eye/inventory.md).
<!-- /prompt27-audit -->

<!-- prompt26-audit -->
**Realtime/weather audit — 2026-10-16 IST:** Monotonic read cadence, explicit temperature units/source age, timezone/day handling and fail-closed notification checkpoints added. Modelled-hazard suppression is opt-in (default 0); default cadence is preserved. **Prompt 26: 20 fixture PASS / 12 BLOCKED**; full regression **3,005 PASS / 100 skips / 0 failures**, launcher **ready**. 82 registered endpoints constructed with fixtures; no live API, geolocation or alert trial. All-provider freshness/schema/privacy/resource/trace contracts remain incomplete.
[Evidence, limitations and rollback](artifacts/jarvis-audit/modules/26-realtime-data/inventory.md).
<!-- /prompt26-audit -->

<!-- prompt25-audit -->
**Media audit — 2026-10-16 IST:** Unrelated/ambiguous selection refuses playback; Spotify song/source/artist checks, Unicode matching and uncertain-playback fallback guards added. **16 Prompt25 fixture PASS/16 BLOCKED**; full regression **2,971 PASS/89 skips/0 failures**, launcher **ready**. No live playback/volume trial. Durable event/tab dedupe, full privacy/resource/recovery contracts and pycaw upgrade validation remain incomplete.
[Evidence, limits and rollback](artifacts/jarvis-audit/modules/25-media/inventory.md).
<!-- /prompt25-audit -->

<!-- prompt24-audit -->
**WhatsApp audit — 2026-10-16 IST:** Fresh recipient/draft checks, expiring serialized approval, bounded request parsing and durable text-send non-replay checkpoints added. **14 Prompt24 fixture PASS /18 BLOCKED**; full regression **2,939 PASS /73 skips /0 failures**, launcher **ready**. No live WhatsApp action. Stable contact IDs, groups, outgoing calls, attachments and complete privacy/resource contracts remain incomplete.
[Evidence and rollback](artifacts/jarvis-audit/modules/24-whatsapp/inventory.md).
<!-- /prompt24-audit -->

<!-- prompt23-audit -->
**Gmail audit — 2026-10-16 IST:** Approval now refuses False/changed fields, draft writes recheck freshness after approval, and damaged journals fail closed. FileBuddy attachment drafts now require approval and durable non-replay records. **24 Prompt23 fixture PASS /8 BLOCKED**; full regression **2,900 PASS /56 skips /0 failures**, launcher **ready**. No live Gmail trial. Adapter source verification is stale until separately reviewed; account isolation, complete privacy/resource/replay/observability contracts remain incomplete.
[Evidence and rollback](artifacts/jarvis-audit/modules/23-gmail/inventory.md).
<!-- /prompt23-audit -->

<!-- prompt22-audit -->
**Web/app audit — 2026-10-16 IST:** Strict preview URL/test-plan validation, service-worker/WebSocket isolation and reused health opener added. **18 Prompt22 fixture PASS /14 BLOCKED**. Full regression **2,855 PASS /48 skips /0 failures**; launcher **ready**. Real authored build and isolated headless browser checks passed; HMR, warning classification, safe restart, host confinement, dependency compatibility, crash continuation and complete redaction remain incomplete.
[Evidence and rollback](artifacts/jarvis-audit/modules/22-web-development/inventory.md).
<!-- /prompt22-audit -->

<!-- prompt21-audit -->
**Native coding audit — 2026-10-16 IST:** Promotion now refuses earlier attempts and uses frozen bytes bound to combined test hashes. Damaged or oversized save journals stop safely. **27 Prompt21 fixture PASS /5 BLOCKED**; full regression **2,827 PASS /41 skips**,0 failures. Conflict resolution, semantic retrieval, dependency rollout, crash continuation and credential-redacted journals remain incomplete. Launcher **ready**; live local-model coding acceptance was not run.
[Evidence and rollback](artifacts/jarvis-audit/modules/21-native-coding/inventory.md).
<!-- /prompt21-audit -->

<!-- prompt20-audit -->
**Idle evolution audit — 2026-10-16 IST:** Interrupted discovery is recoverable; uncertain learning writes stay in `needs_review`. Daily budgets and a three-attempt cap persist, saver/resource failures defer, and private/negative topics are screened before public discovery. Patches require fresh code/test-bound evaluation and approval; rollback refuses later edits.
Verification: **2,796 full regression PASS /36 skips**; **28 Prompt20 fixture PASS /4 BLOCKED**. Native game preemption, safe automatic write resume, privacy/canary and lockfile rollout remain open. Launcher **repair_required**.
[Evidence, limitations and rollback](artifacts/jarvis-audit/modules/20-self-evolution/inventory.md).

![Rendered fixture preview: learning needs fresh state review](artifacts/media/self-evolution-paused-preview.png)

Rendered fixture preview, not a native app screenshot.

<!-- /prompt20-audit -->

<!-- prompt19-audit -->
**Ability-forge audit — 2026-10-16 IST:** Review now binds code/version/scope; network runs require fresh approval and a durable non-replay checkpoint. Wrong-type output withdraws the new version and can restore prior approved metadata without execution. Oversized code is rejected before parsing.
Verification: **2,756 full regression PASS /32 skips**; **32 Prompt19 catalog fixture PASS**. Voice abilities use process guard rails, not Docker isolation. Launcher **repair_required**; live model/account/voice acceptance and supported Python migration remain open.
[Evidence, limits and rollback](artifacts/jarvis-audit/modules/19-ability-forge/inventory.md).
<!-- /prompt19-audit -->

<!-- prompt18-audit -->
**Repository-learning audit — 2026-10-16 IST:** Coding references now pin commits, verify cached excerpt hashes, restrict license-sensitive excerpt transfer, bound downloads/browser checks and screen discovery queries for private markers. Pinned duplicate learning reuses memory; corrupt indexes are preserved. Saved-memory relevance warm p50/p95 **1.2128/1.2665 → 0.6546/0.7882 ms**, identical scores/top3 names on 500 repositories with 80 keywords each.
Verification: **2,706 full regression PASS / 32 skips**; **30 Prompt 18 catalog PASS /2 BLOCKED**. Arbitrary repository behavior validation and durable in-flight job recovery remain incomplete. Derived caching adds cold work/memory; launcher **repair_required**.
[Evidence, limits and rollback](artifacts/jarvis-audit/modules/18-repo-learning/inventory.md).
<!-- /prompt18-audit -->


<!-- prompt17-audit -->
**Document audit — 2026-10-16 IST:** Bounded extraction/context, multilingual tokenization, stale-source checks, atomic session writes and drop admission guards added. Warm BM25 lookup p50/p95 **0.8772/0.9154 → 0.0550/0.0591 ms** on 1,500 identical chunks; top5 IDs/pages/text identical; scores match to 10 decimal places.
Verification: **2,654 full regression PASS / 40 skips**; **28 Prompt 17 catalog PASS /4 BLOCKED**. Cross-document conflicts, semantic citation faithfulness, hard parser resource isolation and operation traces remain incomplete. Launcher **repair_required**. Installed pypdf 6.20.0 predates the 6.20.1 cyclic-tree security fix; no dependency installation performed.
[Evidence, limitations and rollback](artifacts/jarvis-audit/modules/17-rag-documents/inventory.md).
<!-- /prompt17-audit -->


<!-- prompt16-audit -->
**Memory audit — 2026-10-16 IST:** Bounded record/model validation, conservative subject/polarity guards, broader secret screening before clipping and Stop/readback guards added. Canonical facts flush before replacement; failed precommit restores RAM. Equivalent500-fact lexical retrieval warm median 15.40→5.40ms with a small temporary allocation increase.
Verification: **2,616 full regression PASS / 36 skips**; **28 Prompt16 catalog PASS /4 BLOCKED**. Global erase, durable unavailable-vault writes, general document freshness and memory lifecycle correlation remain incomplete. Launcher **repair_required**; real vault/model/Obsidian GUI were not tested.
[Evidence, limits and rollback](artifacts/jarvis-audit/modules/16-memory/inventory.md).
<!-- /prompt16-audit -->

<!-- prompt15-audit -->
**App/site knowledge audit — 2026-10-16 IST:** Fresh surface/version and task UUID checks prevent stale context reuse; login observations suppress research/control hints; bounded inputs and numeric public versions fail closed. Source preference uses configured origin, with explicit URL version hints marked stale. Cache lookup warm median 3.52→0.45 ms on synthetic records.
Verification: **2,576 full regression PASS / 32 skips**; **31 Prompt15 catalog PASS / 1 BLOCKED** (plugin identity namespace missing). Launcher **repair_required**. Owned headless browser fixture passed; live accounts/native GUI/model/production readiness remain unverified.
[Evidence, limits and rollback](artifacts/jarvis-audit/modules/15-app-research/inventory.md).
<!-- /prompt15-audit -->


<!-- prompt14-audit -->
**Browser/DOM audit — 2026-10-15 IST:** Nine reproduced defects fixed: validate
before opening, preserve controller settings, wait for semantic targets, report
labels/sign-in and reject malformed replies, stale URLs and renamed click targets.
DOM summaries use one browser round trip and omit field values.
[Executed cases, measurements, limits and rollback](artifacts/jarvis-audit/modules/14-browser-playwright/inventory.md).
Verification: **2,536 regression PASS / 31 skips**;
**165 targeted PASS / 4 blocked skips**; Prompt14 **30 PASS / 2 BLOCKED**.
Launcher: **repair_required**; [current check](artifacts/jarvis-audit/modules/14-browser-playwright/readiness.json).
Verified downloads and explicit tab selection remain missing production adapters.
Headless fixtures do not certify live accounts, arbitrary autosave or production readiness.
<!-- /prompt14-audit -->

**GPU/voice/UI upgrade — 2026-10-15 IST:** [Phase 2 changes](docs/phase2-gpu-voice-ui.md)
add bounded Ollama contexts and server settings, shared native inference leases,
shared-memory PCM, speech normalization, safer modifier release, and coalesced UI
telemetry with DAG state labels. [Verification and unmet targets](artifacts/phase2_gpu_voice_verified.md)
include real local model/synthesis probes; sub-500 ms F5 first audio is not achieved.
The guide includes a current rendered Pip/island fixture, accurately labelled.

**System reference — 2026-10-15 IST:** The [system map](docs/system-map.md)
collects features, skills, tools, models, software, repositories and architecture.
Its [connection table](docs/system-map.md#13-workflow--skill--tool--model-connections)
shows how requests reach skills, workers, models, verification and memory.
Configured, historical and live-unverified capabilities are distinguished; this
documentation update adds no live feature validation.

<!-- prompt13-audit -->
**Desktop-control audit — 2026-10-15 IST:** Eight reproduced defects fixed:
COM/Win32/Python permission denial stops fallback; delayed touch rechecks target/window admission;
DPI context is restored; malformed pointer settings and IPC frames fail closed;
request text is bounded and router errors carry categories/UUIDs.
Provider order stays pointer → UFO → Windows-MCP → CUA → OpenComputerUse → Agent-S.
[Assertions, measured tradeoffs and rollback](artifacts/jarvis-audit/modules/13-desktop-control/inventory.md).
Verification: **2,423 regression PASS / 21 blocked skips**;
**191 targeted PASS / 2 blocked skips**; Prompt13 **30 PASS / 2 BLOCKED**,
launcher **repair_required** (Docker/Ollama unavailable; F5 check timed out). Live150% DPI and secure desktop remain unverified; no live
Notepad/Calculator or production desktop success is claimed.
<!-- /prompt13-audit -->

<!-- prompt12-audit -->
**Tool-registry audit — 2026-10-15 IST:** All 24 built-in tools now have typed argument
contracts checked before any report or dispatch. Approval claims inside a proposal are
stripped, malformed or deeply nested JSON gives typed errors, concurrent appends to one
file are serialized in-process, and emitted tool reports redact credentials. Tool
evidence is unchanged. Failure events carry a category and results carry a correlation ID.
`requests`/`urllib3` were already current. [Reproductions, changes, benchmarks and
limits](artifacts/jarvis-audit/modules/12-tool-registry/inventory.md).
Verification: **2,392 regression PASS / 9 blocked skips** (other modules); Prompt12
**32 PASS** (18 PASS / 13 FAIL on pre-change code), launcher **ready**. Warm p50 latency is
unchanged at about 40 ms. Offline fixtures only; live GUI, accounts and network not exercised.
<!-- /prompt12-audit -->

<!-- prompt11-audit -->
**Skill-selection audit — 2026-10-15 IST:** Bounded guide validation and provenance,
observed procedure reliability and reused description tokens retain existing tool,
policy and approval gates. Census:10 bundled/210 hash-verified Hermes/23 DeerFlow
guides. Utility validation is stale:0 offered; historical activation counts below
are dated results. Arbitrary PDF editing remains blocked.
[Executed assertions, measurements and limits](artifacts/jarvis-audit/modules/11-skill-selection/inventory.md).
Verification: **2,355 regression PASS / 9 blocked skips**;
**157 targeted PASS / 1 blocked skip**; Prompt11 **31 PASS / 1 BLOCKED**,
launcher **ready**. These fixtures do not certify live production acceptance.
<!-- /prompt11-audit -->

**DAG/cache audit (2026-10-15 IST):** Effects now serialize within each graph even
without adapter resource labels. Restored reads require an exact step/argument
binding and fresh verification; DAG checkpoints check the owning task UUID.
Corrupt templates become cache misses, new credential-bearing templates are
omitted, and errors carry categories plus trace IDs. Source fingerprint digests
are reused while file identity and change metadata match.
[Executed cases, same-machine metrics, limitations and rollback](artifacts/jarvis-audit/modules/10-dag-planning/inventory.md).
Production mail remains on its specialized approval path; a generic DAG fixture
does not add a mail adapter. Cancellation remains cooperative and irreversible
effects have no automatic rollback.
Verification: **2,314 regression PASS / eight existing blocked skips**, **180
targeted PASS / one existing blocked skip**; module10 **32/32 fixture PASS**,
launcher **ready**. One existing pywinauto COM warning remains. Live acceptance
and whole-system production readiness remain open.

**Risk/approval audit (2026-10-15 IST):** Proposal consent accepts an entire,
unqualified approval; restrictions such as “yes, only draft it” require a new
decision. A plain refusal cancels without replanning. Per-action approval requires
boolean `true`, and cards accept one decision within their lifetime. Risky
ambiguity pauses planning. Model opinions and configuration are validated;
opinion deadlines no longer mutate a shared planner timeout. New ledger records
use UUIDs, escape Unicode and redact recognized private/credential patterns.
[Assertions, latency tradeoffs, limits and rollback](artifacts/jarvis-audit/modules/09-deliberation/inventory.md).
Mandatory research before acting on every unfamiliar program remains unimplemented;
fixture proofs do not certify live accounts, GUI consent or model accuracy.
Verification: **2,271 regression PASS / eight explicit blocked skips**, **204
targeted PASS / one blocked skip**; module09 **31 PASS / one BLOCKED**, launcher
**ready**. One existing pywinauto COM warning remains. No latency gain claimed.

**GPU/resource audit (2026-10-15 IST):** GPU lease state is size/depth/queue bounded
and validates owner, priority and cache records. Unchanged polls retain the OS lock
without rewriting state; failed hardware probes release admission. Duplicate lease
acquisition is refused and lifecycle events carry content-free trace IDs. The
primary-model envelope keeps at least 20% estimation headroom, even with a smaller
configured reserve. Unknown resource readings defer optional learning, and ability
model selection requires its fallback to fit the configured RAM allowance.
[Executed cases, measured cold/warm limits and rollback](artifacts/jarvis-audit/modules/08-gpu-scheduler/inventory.md).
F5/Whisper still lack a shared lease protocol: their arrival and stuck-speech
coordination cases remain blocked. Model caching and lease release do not imply
immediate physical VRAM release or running-kernel preemption.
Verification: **2,213 regression PASS / seven explicit blocked skips**, **219
targeted PASS / four blocked skips**, module08 **30 PASS / two BLOCKED**; launcher
**ready**. One pywinauto COM warning remains. Production acceptance is open.

**GPU/resource audit (2026-10-15 IST):** GPU lease state is size/depth/queue bounded
and validates owner, priority and cache records. Unchanged polls retain the OS lock
without rewriting state; failed hardware probes release admission. Duplicate lease
acquisition is refused and lifecycle events carry content-free trace IDs. The
primary-model envelope keeps at least 20% estimation headroom, even with a smaller
configured reserve. Unknown resource readings defer optional learning, and ability
model selection requires its fallback to fit the configured RAM allowance.
[Executed cases, measured cold/warm limits and rollback](artifacts/jarvis-audit/modules/08-gpu-scheduler/inventory.md).
F5/Whisper still lack a shared lease protocol: their arrival and stuck-speech
coordination cases remain blocked. Model caching and lease release do not imply
immediate physical VRAM release or running-kernel preemption.

**Routing/quota/privacy audit (2026-10-15 IST):** Local policy, feedback and quota
refusals now precede the bounded cloud metadata wait. Expired metadata can refresh
without delaying a quota-refused answer. Backoff respects HTTP header casing;
zero/malformed usage retains the full reservation. Added key-format screening
also redacts new conversation/Obsidian records. Route UUIDs correlate with quota
reservations; unsafe model/error labels are omitted from route metadata.
[Catalog results, matched benchmark, live limits and rollback](artifacts/jarvis-audit/modules/07-model-routing/inventory.md).
The cloud side of fault tests uses loopback fakes. A real cached local9b fallback
journey passed; provider entitlement, real Groq inference and two-second voice
acceptance remain unverified. Existing historical records are preserved.
Verification: **2,173 regression PASS / five existing blocked skips**, **238
targeted PASS**, **32/32 module07 fixture cases PASS**, launcher **ready**.
One pywinauto COM warning remains. These results do not certify live cloud billing
or whole-system production acceptance.

**Question/context audit (2026-10-15 IST):** Private or context-dependent questions
cannot fall through to public search after uncertain/malformed local inference.
Empty retrieval and invalid citation targets produce an explicit verification gap.
Question transport serializes callers, validates limits before dispatch, bounds
payloads/response queues, and exposes prompt-free request UUID/status metadata.
Cancelled selector futures no longer kill the worker, selector fields have fixed
budgets, and “What did I ask a minute ago?” retains recent session context.
[Executed cases, measured limits and rollback](artifacts/jarvis-audit/modules/06-questions-context/inventory.md).
Two cached default-model synthetic probes passed; their first content took
3.109 s and 1.844 s. These samples do not establish a universal two-second target
or broad answer accuracy. No model, dependency, voice or system setting changed.
Verification: **2,126 regression PASS / five existing blocked skips** (one
pywinauto COM warning); **206 targeted PASS**, all **32 module06 cases PASS**,
and launcher readiness **ready**. Earlier dated results below remain historical.

**Speech audit (2026-10-15 IST):** F5 now falls back to installed Kokoro, then
installed Piper, when reference/environment/startup fails before text submission.
Runtime or transport failures discard uncertain speech rather than replay it.
Stop guards both text preparation and audio enqueue; interruption also clears
not-yet-playing replies. Backend changes wait for earlier audio, and playback
heartbeats prevent long replies from being mistaken for stalled synthesis.
Worker frames and audio buffers are validated and bounded. New native diagnostics
are discarded rather than appended with private spoken text to `speech.log`;
existing private logs are preserved. Reference-header caching retains unchanged
model/reference/quality settings. Actual cache-only F5 CUDA and installed CPU
fallback checks passed without speaker playback or downloads. Human pronunciation
and shared STT/F5 lease contention remain blocked.
Final verification: **2,073 regression PASS / five blocked skips** (three prior
STT checks and two TTS checks); **161 targeted PASS / two blocked**. Launcher
readiness is **ready**. The CPU and CUDA native checks are additional no-playback
functional checks, not human listening tests or a two-second latency result.
[Case results, full regression, measured limits and rollback](artifacts/jarvis-audit/modules/05-voice-tts/inventory.md).

**Prompts 02–04 completion (2026-10-15 IST):** All 96 scope IDs are accounted for:
93 executed fixture PASS and three live acoustic checks BLOCKED. Microphone release
audio is resampled before final decoding; repeated decoder jobs cannot dispatch the
same utterance twice, while an explicit second request remains valid. Stop drains
owned buffers and waits at most two seconds for the decoder. A stuck decoder retains
ownership, preventing duplicate microphone workers. Typed input remains available
when voice fails; repair health uses categorical errors and a session trace ID.
Task UUID checks reject unrelated model results and stale task completion. Latest
document requests ask for filename/path/folder before opening. Parser input is
bounded to 100,000 characters; Whisper settings are validated before capture.
[Current results, measured tradeoffs, acoustic blockers and rollback](artifacts/jarvis-audit/final-report.md).
The full regression passed **2,020 tests** with three explicitly blocked acoustic
skips; the targeted run passed120. Launcher readiness is **ready** and the 30-second
synthetic cognition soak passed. Live WER, TV false activations and
long-pause endpoint behavior require labeled recordings and dedicated GPU headroom.

**Intent/reflex follow-up (2026-10-15 IST):** "Turn the sound down a notch" and
"pause what's playing" now use existing media handlers. Corrected tab-close wording
selects the tab command, and latest-document references go to the planner instead
of guessed app opening. A comma before "then" no longer contaminates the first
app name or the typing target. Existing literal/composed writing policy, aliases,
negative commands, approvals and direct model-free reflexes remain unchanged.
[Fixture results, paired measurements and exact pending cases](artifacts/jarvis-audit/modules/03-intent-direct/inventory.md).
The fixture fault matrix is now complete; live acceptance remains separate in the
[current audit report](artifacts/jarvis-audit/final-report.md).

**Perception/cognition follow-up (2026-10-15 IST):** Window switches now remove
stale screen attention, including empty titles and concurrent workspace updates.
Cognition rejects invalid boolean/rate settings and arbitrary object conversion;
bounded text safely replaces malformed surrogates. Tick errors, overruns and stalled
heartbeat are observable without exception payloads. Unexecuted approval proposals
do not count as task successes; attempted failures followed by recovery offers still
count. The slower heap-ranking candidate was reverted after paired measurements.
[Executed assertions, measurements, exact remaining cases and rollback](artifacts/jarvis-audit/modules/02-perception-cognition/inventory.md).
Task-ID disagreement and the remaining fixture journeys now have executed coverage.
Hard native sensor-hang containment remains unresolved. [Latest audit report](artifacts/jarvis-audit/final-report.md)
separates fixture results from live voice, GUI, cloud and production acceptance.

**Architecture audit follow-up (2026-10-15 IST):** All **32 architecture catalog
cases** have executed fixture coverage. Startup now shares a bounded UTF-8/JSON
contract: at most 2,000,000 bytes, 128 root fields, depth 32 and 100,000 values.
Unknown root fields warn by count; names and values are omitted. Lifecycle logs
accept registered tool labels and categorical metadata, preserving trace IDs
while discarding arbitrary payloads. Registry names and existing permissions
remain authoritative. The system map now distinguishes the attention tick from
execution workers, language models from speech runtimes, and registrations from
live capability proof. It records the missing repository-assimilation guide.
[Cases, source/health bindings, benchmarks, upstream checks and rollback](artifacts/jarvis-audit/modules/01-architecture-inventory/inventory.md).
Whole-system production readiness remains uncertified: at the time of this audit Python 3.10 was upstream
end-of-life (the main `.venv` moved to Python 3.11.9 on 2026-10-30; see the control rework section above), two environment dependency checks lack pip, and live integration
and ability-isolation gaps remain. [Current catalog progress](artifacts/jarvis-audit/final-report.md).

**Initial audit pass (2026-10-14 IST):** All 37 supplied subsystem
prompts and 1,184 unique catalog IDs are inventoried. This bounded pass repaired
clock-sensitive attention, stale-event admission, shared reliability-history
validation and Stop/reset concurrency, and fixed pytest fixture collection.
The full regression passed **1,851 tests**; the separate catalog suite passed
27 tests covering **26 catalog IDs**. **1,158 IDs remain NOT RUN**.
The owned browser journey and 30-second synthetic cognition soak passed;
native UIA smoke was blocked by Windows foreground denial. Launcher readiness
is `ready`, while whole-system production/security certification is incomplete.
[Initial evidence, measured tradeoffs and open risks](artifacts/jarvis-audit/final-report-before-module01.md).

**Cognition/routing audit (2026-10-14 IST):** The 4 Hz loop now uses monotonic
deadlines and an owned coalescing metadata writer. Voice and active-window attention
survive sensor floods; protected task context and Bayesian reliability intervals
are exposed consistently. Exact reflexes use immutable hash dispatch. Unicode and
explicit-context cloud privacy checks are stricter, and bulk destructive tasks
pause for scope approval. Gmail uncertainty survives unrelated reads and truncated
checkpoints. The requested 30-test async/pytest suite and 1,785-test full regression passed;
launcher readiness is `ready`. Under injected slow
storage, worst tick interval improved from 453 ms to 265 ms (not hard real-time).
[Full audit, benchmarks, tests and limitations](artifacts/cognition_audit_report.md).

**Current-app research repair (2026-10-14 IST):** A sphere task in Blender
paused without research because its wording omitted the app name. Complex feature
requests such as “make this cube into a sphere” now resolve the current configured
application through the observation registry before research. Blender's launcher
and GUI executable are explicitly mapped. Object/control names such as `Cube`
and `Modifier` are rejected as application names before execution, with one
read-only planner correction. Search progress now displays the sanitized query.
84 affected tests and the full **1,785-test regression suite** passed; launcher
readiness is **`ready`**. Real public search/scrape completed in 2.828 seconds.
That verifies retrieval, not that the Blender scene was changed.
[Cause, verification and limits](docs/learning-validation.md#current-app-research-repair).

**Integrated learning (2026-10-14 IST):** Complex configured-app and public-site
feature tasks can acquire scoped help and documentation before existing planning.
Learned evidence shares app memory and verified procedural skills; registry
permissions, fresh verification and recovery remain authoritative. Known simple
commands bypass research. Foreground acquisition is enabled; idle refresh is
opt-in and disabled. Native UIA, browser DOM, public retrieval and the configured
local-model/file workflow passed bounded checks; complex local planning took
86.6 seconds, so two-second complex-task replies are not guaranteed.
[Architecture, configuration and rollback](docs/autonomous-learning.md) ·
[Release tests, benchmark comparison and limits](docs/learning-validation.md).
Final learning release: **1,781 tests passed in 306.851 seconds**; launcher
readiness **`ready`**. These checks cover the bounded extension; arbitrary
applications, third-party exports and two-second complex-task latency remain
unverified.

**Hierarchical execution (2026-10-14 IST):** The existing Brain and ToolRegistry
now support validated dependency graphs, bounded parallel reads, typed output
references, durable TaskState checkpoints and exact compatible verified read-plan
reuse. Simple commands and specialized coding, desktop, browser, mail and media
workflows remain available. Battery and quick CPU requests bypass the model.
Controlled-delay real file reads improved from median 0.332 s to 0.132 s (2.52×);
this is a component benchmark. The actual local planner/file check passed but
took 94.812 s, showing that large-model planning remains the bottleneck.
Earlier missing-scope proposals were rejected before dispatch. Retries and
concurrency are bounded; uncertain writes are never replayed. Disable
`brain.hierarchical_execution.enabled` and restart to restore the original path.
[Architecture, compatibility and rollback](docs/hierarchical-execution.md) ·
[Benchmarks and production limits](docs/hierarchical-benchmarks.md).
Historical DAG release regression: **1,765 tests passed**; launcher readiness **`ready`**.
The actual authored read/create/read DAG also passed independent disk verification.

**Earlier F5 playback (2026-10-14 IST):** Conversation, Groq public answers and
verified research answers now send completed sentences/opening clauses to speech
while the island receives text. Audio chunks play as they finish; pending text is
batched in order and CUDA is silently primed during startup. The voice reference,
32 steps, CFG and crossfade settings are preserved. A real CUDA worker with
synthetic word-paced input produced first audio at 5.312 s, before text finished
at 7.219 s, with every word queued once. This does not guarantee two-second speech
or gap-free playback; no speaker/listening test was performed. 161 selected
regression tests passed; real worker Unicode/queue/Stop checks passed without
speaker playback, and launcher readiness reported `ready`.
[Configuration, benchmarks and limits](docs/f5-voice.md).

**Generated conversation (2026-10-14 IST):** Removed canned greetings, wellbeing
and thanks replies and the unsolicited startup greeting. A compact warm local
model generates brief butler-style conversation with recent dialogue, while
complex questions keep the existing reasoning/research path. Utility and capability
facts now ground generated wording. Private conversation stays local.
The final worker test measured warm full text replies at 0.703–1.110 seconds;
the first reply, including startup, took 2.485 seconds. F5 speech, cold starts
and complex answers can exceed two seconds. 148 selected regression tests and
20 knowledge tests passed; readiness was `ready`.
[Behaviour, settings, sources and measured limits](docs/natural-conversation.md).

**Speech Unicode repair (2026-10-14 IST):** Speech now repairs malformed Unicode
such as lone `\udc81` surrogate escapes before worker transport and synthesis.
Valid surrogate pairs are reconstructed, styled letters become ordinary letters,
and invalid characters become spacing while the stored answer stays unchanged.
This prevents F5's UTF-8 byte counters from aborting a reply. Reference transcripts
use the same cleanup. 126 selected voice, Groq, launcher, recovery and GPU
regression tests passed outside the sandbox; initial sandbox fixture runs hit
file-permission and local-network restrictions. The real CUDA worker completed
malformed-Unicode and subsequent replies, and Stop still worked. Launcher readiness
was `ready`; speaker playback was not tested. See [F5 verification](docs/f5-voice.md).

**Cloud stream cutoff repair (2026-10-14 IST):** A reported partial cloud answer
ended at 30.06 seconds, matching the configured deadline. Groq now defaults to a
bounded 90-second request budget. SSE input uses 512-byte reads rather than
one-byte reads, and cancellation polls local policy at most every 100 ms while
still checking service closure immediately. Interrupted streams preserve their
specific cause; output-token exhaustion is distinguished from transport failure.
No partial answer is replayed automatically, and token/privacy limits remain enforced.
Verification: 495 selected offline tests passed in 54.612 seconds on rerun;
the first run hit a Windows temporary-file lock in an unrelated GPU scheduler test.
Readiness was `ready`. Simulated Unicode streaming and partial token exhaustion
passed; live cloud completion and latency remain unverified.

**Public-question routing repair (2026-10-14 IST):** With cloud routing enabled,
self-contained complex public questions such as “Explain quantum computing” use
fresh question context instead of automatically inheriting old answers or local
catalogue entries. Follow-ups, explicitly supplied context, screen/web requests
and manual offline mode retain local context handling. The first eligible cloud
request waits up to eight seconds for model metadata instead of immediately
falling back while the check runs. The initial UI label now says “Preparing answer.”
Verification: 493 selected offline tests passed in 54.793 seconds; startup
readiness was `ready`. A live metadata-only check confirmed model availability.
No real cloud answer or production latency was measured.

**Typed cloud controls repair (2026-10-14 IST):** “Enable cloud AI for public
tasks.” now saves the public-routing preference directly through Ask, Do task,
Enter and final voice commands. The parser recognizes both “enable” and its
normalized “turn on” wording. Explicit cloud controls bypass chat generation and
busy action queues; public-cloud eligibility checks still apply. See the
[cloud controls guide](docs/groq-hybrid.md).
Verification: 489 selected offline regression tests passed in 54.620 seconds;
startup readiness was `ready`. Four new checks cover normalized commands, typed
preference persistence without inference, quoted/explanatory text and final-only
voice dispatch. Real Groq inference and GUI interaction were not tested.

**Docker startup popup repair (2026-10-14 IST):** Fixed the Desktop launch environment
so Windows profile paths are retained without forwarding API-key variables. A
shared startup lock prevents concurrent supervisor/watchdog launches. This addresses
the reported empty-path launcher-lock error; Docker data and shared containers are
preserved. Docker/Ollama were available in the repair's read-only readiness check.
The expanded offline regression passed 485 tests; no cold shared-engine restart
or real Groq inference was performed.
See [startup repair and validation scope](docs/deerflow-sandbox.md).

**Optional Groq hybrid inference (2026-10-14 IST):** Public complex questions can
use `qwen/qwen3.8-27b` through the existing question worker, with privacy screening,
shared durable quota reservations, streaming and local fallback. Groq is disabled
by default; no real cloud tokens were used for development. Local model configuration,
tiny helper roles, GPU scheduling and guarded automation are preserved. Voice/CLI
controls include immediate offline selection and explicit answer feedback. All 232
route constraints passed; warm route p95 measured 0.132 ms, while authoritative
durable reservations measured 8.3189 ms. These measure policy/overhead, not answer
accuracy or real cloud speed. Initial integration regression passed 477 tests and
readiness was `ready` at that check, with Groq `disabled` and live inference unchecked.
See [setup, security, verification and limitations](docs/groq-hybrid.md).

**Groq daily recovery follow-up (2026-10-14 IST):** Quota exhaustion is temporary;
eligible requests reconsider cloud automatically as provider restrictions and the
rolling 24-hour usage window expire. A token-estimation overrun no longer leaves
a permanent offline hold. Manual offline mode remains respected. Recovery checks
use simulated time and provider metadata, with no real Groq inference.
The follow-up regression passed 480 tests, including recovery after a new day,
restart and provider-header expiry. That follow-up's read-only readiness check reported
`repair_required`: Docker and Ollama were unavailable; LocalGithub was available.
Those services were not started by this quota-only follow-up.

**Offline sandbox and free media (2026-10-14 IST):** Jarvis now uses DeerFlow and
local Qwen for confined Docker coding/data tasks, with read-only input copies,
saved artifacts and no uncertain command replay. Startup and the runtime watchdog
start Docker silently when unavailable, respect Stop/Quit and preserve shared
containers. Seven offline renderers create charts, posters, PDFs, PPTX, text-card
video, procedural music and natural Kokoro narration without API keys. All seven
recipes, input isolation and an owned-container fault check passed. A million-row
deterministic fixture processed in 3.203 seconds; the actual model-driven JSON/chart
task passed in 364.562 seconds. These are different workloads, not a general speed
or intelligence score. The final selected regression suite passed 209 tests and
launcher readiness reported `ready`; full GUI/microphone startup was not tested.
Account setup is deferred. See
[setup, isolation, evidence and limits](docs/deerflow-sandbox.md).

**DeerFlow integration (2026-10-13–14 IST):** The full upstream repository is
downloaded and its harness installed in an isolated Python 3.12 environment.
Jarvis discovers scoped DeerFlow source research, guarded public-web research
and all 23 public skill guides through its existing tool and skill mechanisms.
Upstream receipt parsing and reference sanitization are reused. Source sessions
now pass observations consistently to the model and reject invalid receipt
citations. On three synthetic source-reading tasks, the original Jarvis scored
0/3; updated Jarvis scored 3/3 then 2/3 on a repeat, and the integrated DeerFlow
harness scored 3/3. This small check does not establish general accuracy or AGI.
173 relevant regression tests passed and launcher readiness was `ready`.
See [setup, architecture, measurements and limits](docs/deerflow.md).

**UI edge finish and smoother animation (2026-10-10 IST):** The existing island design,
glass controls and animations are retained. Fixed the one-pixel side tails, added
fractional-alpha blending around the outer curves, and removed the 24–30 fps animation
cap. Active motion targets the monitor's detected 60–144 Hz rate with rendering time
inside each frame deadline. Cached text/curves and small moving-region redraws reduce
repeated work; paused games stop uploading identical frames. Hidden UI startup/shutdown
and native-edge cleanup/fallback checks passed. See [behavior, measured callback rates
and verification scope](docs/ui-smoothness.md); rates vary with load and are not a
guarantee of constant compositor-presented FPS.
The final off-screen callbacks measured **99–119 fps** across the three fixtures;
**1,459 regression tests ran successfully with one skip**, and launcher readiness
reported **`ready`**. Jarvis remains stopped; start it normally once to load the fix.

![Rendered edge-finish preview over light and dark backgrounds — sample text, not a desktop screenshot](artifacts/media/island-smoothness-preview.png)

**Project organization (2026-10-09–10 IST):** The canonical application folder is
`app/`. Maintenance commands are grouped under `scripts/`, setup shortcuts under
`launchers/`, and settings/dependencies under `config/` and `requirements/`.
Historical artifacts are grouped and preserved. A local `InsTAREELS` junction
supports existing Windows paths. See the [folder map, migration and verification
record](docs/project-structure.md). Final regression ran 1,315 tests successfully
with one skip; configured launcher readiness is `ready`. All seven existing
environments resolve correctly, and recovery snapshots match the final source.
These are relocation/regression checks; historical live feature measurements
retain their original dates. Jarvis remains deliberately stopped.

**Screen pre-awareness (2026-10-11 IST):** Jarvis notices the app in front of you and, after a few seconds, offers the
one thing you most likely want there. On YouTube: "Want me to open one of the videos on screen? Just say a word from its
title". It reads the titles on screen and opens the matching video. In Notepad and other notes apps: "Do you have something
in mind to write?" A yes puts the cursor in the note and types what you say until "stop writing". Other apps get a question
that fits what they do. First, Jarvis took stock of the 333 apps on this PC: it sorted them into categories, wrote 34 app
profiles, and now learns each app's button names live while that app is in front. Private windows never get questions.
"Start dictation" now starts hands-free writing. A push-to-write bug that dropped a character in Notepad is fixed. Live
Notepad and YouTube checks passed; regression passed and readiness is `ready`. [How it works, apps covered, safety and live
results](docs/screen-awareness.md).

**Cognitive architecture (2026-10-11 IST):** Jarvis now runs as one perceive → remember → reason → decide → act → learn
loop, organised as the six modules of the "Blueprint for Building J.A.R.V.I.S." diagram. Its existing tools, APIs, skills, memories and coding
agents are wired into the module they belong to. Before an action runs, a world model predicts its effects, whether it
can be undone, whether it needs approval, how long it takes and how often it works. The executive asks before sending to
a "him" or "her" it can't resolve, and learns from outcomes and from your corrections. Repeated failures become lessons
in the Obsidian vault. New phrasings: "what are you thinking?", "what would happen if you …?", "what have you learned
from your mistakes?" and "show your mind" (a live **Mind** view on the island). Regression passed and readiness is `ready`;
live results are dated in the doc. [How it works, limits and live results](docs/cognitive-architecture.md).

**Everyday phrasing understood (2026-10-11 IST):** Requests and questions now reach the right action however they're
phrased: politely, casually, as a question, or as a standing instruction. Coverage is checked against the 800-scenario
natural-language testbook. Before, 1,438 of its 2,400 phrasings weren't understood and 98 were dropped as negated commands.
Now all 2,400 reach a reviewed intent, all three phrasings of every scenario agree, and 18,714 generated permutations agree
too. Standing instructions get honest answers about what Jarvis does or doesn't support. Live PC, Jarvis, WhatsApp and
media status is answered immediately. New God's Eye camera controls cover zoom, orbit, pan, overhead, back, labels and
"what are you looking at". Six phrasings that used to trigger the wrong action are fixed. Regression: 1,493 tests passed
with one skip; readiness `ready`. [How it works, what isn't supported and live results](docs/natural-language.md).

**Toronto traffic cameras in God's Eye (2026-10-11 IST):** God's Eye had no cameras in Toronto, Mississauga or Brampton,
because Ontario 511 now requires a developer key. Jarvis adds City of Toronto's 336 open-data cameras (keyless, live
frames verified). With your free Ontario 511 key in `secrets/ontario511.json`, it also adds the Ontario 511 highway cameras for
Mississauga and Brampton. India has no open live camera source. [Details](docs/gods-eye.md#live-cameras-toronto-mississauga-brampton-and-india).

**God's Eye View integrated (2026-10-11 IST):** The bundled God's Eye View was updated from the 2026-09-24 snapshot
to upstream `591f299d` (2026-10-10). It now starts with Jarvis, and Jarvis drives it by voice through God's Eye's own
action runner, with no OpenAI key. "Show me the Eiffel Tower", "show flights near me", "show military over the Persian
Gulf", "what's the weather doing", "show cameras in London", "show me the route from Vadodara to Ahmedabad" and "switch
to thermal" fly the globe and switch layers in Jarvis's browser. A side thread polls God's Eye every minute within the configured radius (40 km by default)
around you (aircraft, emergency squawks, military, local SDR, cyclones, fires, weather, earthquakes). It speaks alerts
and answers "why is it so loud outside?" or "why am I hearing sirens?" from that data before any web search. Without
keys, photoreal 3D, TomTom traffic and NASA FIRMS stay off, and cyclones, fire perimeters and radar have the coverage
limits listed in the doc. Regression: 1,477 tests passed with one skip; readiness `ready`. [Commands, data, alerts,
limits and live results](docs/gods-eye.md).

![Live God's Eye views opened by Jarvis — Persian Gulf military layers, Statue of Liberty, a London traffic camera, the Eiffel Tower](artifacts/media/gods-eye-jarvis-live-2026-10-11.jpg)

**Pip is fully interactive (2026-10-12 IST):** 35 emotions, each with its own animation, on a shaded 3D-style
marshmallow with sphere eyes that follow your mouse, badges, particles and outfits. It reacts to your clicks (boop,
love, dizzy, ouch), drags, hovering and file drops. It reacts to what Jarvis does (listening, talking, thinking,
working, approvals, questions, errors, finished tasks, WhatsApp, repository learning, music) and to what you're doing
(coding, video, chat, documents, idle, back from a break). It also has its own energy, affection and boredom, with
random fidgets. Regression: 1,595 tests passed with one skip; readiness `ready`. [Emotions and triggers](docs/file-buddy.md#pip-fully-interactive-since-2026-10-12).

![All of Pip's emotions, rendered from the island's drawing code — not a screenshot](artifacts/media/pip-emotions.png)

**Pip, and files dropped on the island (2026-10-12 IST):**

- **Pip.** The island has a little animated friend in place of the "J" badge. Pip blinks, looks around, gets hungry
  when you drag a file over the island, eats what you drop, thinks while it answers, and shows hearts when done.
- **The drop flow.** Drop a PDF, Word, text or code file and Pip asks what to do with it. You answer by click, voice,
  or the new answer box:
  - **Ask questions:** the file is indexed LightRAG-style (short documents) or GraphRAG-style (long or name-heavy
    ones, with a knowledge graph built by the local model in the background). Questions about it are then answered
    with page citations for the whole session. The index is then saved to memory and to an Obsidian note, so the same
    file reconnects later.
  - **WhatsApp:** asks to whom and for an optional typed or dictated message, previews it, then sends both.
  - **Email:** asks for a recipient, or none, and writes the body from what you say. The result is a Gmail draft with
    the file attached.
- **Live check.** Real model answers on a 15-page paper were correct and cited. The graph extraction failed silently
  at first; that's fixed and re-verified.
- **Not tested live:** a WhatsApp file send and a Gmail draft, which need your OK because they act on your accounts.
  A drag from Explorer onto the running island needs a person.
- **Regression:** 1,579 tests passed with one skip; readiness `ready`.

[How it works, commands, memory and results](docs/file-buddy.md).

![Rendered island frames with Pip and sample text — not a desktop screenshot](artifacts/media/island-pip-preview.png)

**Turning learned repositories into new abilities (2026-10-11 IST):** After Jarvis learns a repository, it now
also breaks it into new spoken commands that do what the repository does. A local coding model (`qwen3-coder:30b`
when it fits in free RAM, else `qwen3.5:9b`) proposes up to two abilities and writes their code. The code is
statically checked, then tested in its own process and environment behind guard rails (no processes, confined
reads and writes, network only if approved, time and memory limits), repaired up to twice, and merged with one
atomic registry write. Jarvis's own code is never edited, a failed build or update leaves Jarvis unchanged, and a
quit mid-build resumes on the next start. The island says "keep Jarvis open" while it builds, and every finished
ability opens an approval card with its name, what it does, the command to say, what it uses, its test result and
its full code. Approve keeps it for good; Deny discards it and the next one is built; no answer leaves it pending.
Large repositories are read from their key files instead of being refused, and learning failures are reported. Approved abilities that fit a coding task are given to every coding path as tested reference code, and native coding workers can search, read and run them on project files (2026-10-12). Opening a repository Jarvis already knows shows on the island which abilities it already has from it (2026-10-12).
Built-in commands always win over learned phrases. Live on this PC (on the 9B fallback, because the 30B model
didn't fit): `trentm/python-markdown2` became "convert notes.md to html" and "extract headings from notes.md",
which ran in about 0.3 s each after approval. The first attempt was rejected, which revealed two routing gaps that
are now fixed. Regression: 1,550 tests passed with one skip; readiness `ready`. [How it works, commands, settings,
results and limits](docs/repo-abilities.md).

**Learning GitHub repositories for coding, and multi-context awareness (2026-10-11 IST):** Before a coding task,
Jarvis reuses a repository it already learned for that kind of work. If none fits, it searches GitHub, lets the
local model pick the repository that truly fits, and learns its structure, entry points, functions and classes
(across languages) and README. The model summarises the architecture and reusable patterns, and the planner and
coding workers get that reference with short code excerpts. GitHub repositories you keep open in the browser for 8
seconds are learned in the background. The island shows "Learning owner/repo — keep Jarvis open" and then what
was learned and saved. Everything is saved to `Jarvis Repos/` in Obsidian, so similar tasks reuse it offline.
Questions and task plans now also get a live situation snapshot (screen, repository being viewed, running and
queued tasks, pending questions, media, recent topics), so "this repo" or "is that done yet" resolve on their own.
Live: a pomodoro task learned a matching repository, and the same kind of task then reused memory in 0.0 s.
Browsing learned `sindresorhus/is` in the background. A snake-game coding task reused the learned repository's
patterns, but that multi-file task still didn't pass Jarvis's own validation in three attempts. Two coding-loop failures
found on the way were fixed (one-file-per-worker plans, cut-off replies); the local model's check design remains the limit.
Regression: 1,468 tests passed with one skip; readiness `ready`. [How it works, commands, settings and
results](docs/repo-learning.md).

![Rendered island GitHub learning cards with sample text — not a desktop screenshot](artifacts/media/island-repo-card-preview.png)

**Long-term memory, API repair and bad-weather alerts (2026-10-10 IST):** Jarvis now builds its own memory in
the Obsidian vault. It learns facts about you from conversation (preferences, people, plans with real dates)
using the local Qwen 9B model in the background. It also saves "remember that …" immediately, forgets on request,
and summarises each conversation into `Jarvis Conversations/`. Every question and task now gets the relevant facts,
so "what music should I put on while studying?" uses what you told it, and "what did we talk about yesterday?" has
an answer. "What can you do", "which APIs are you connected to" and "check your APIs" answer from Jarvis's own
registries and a live test. The API check found 66 of 82 public APIs working. After replacing dead endpoints
(SpaceX → Launch Library 2, Bluesky, REST Countries → World Bank) and adding fallbacks, retries and timeouts, 77 of
82 work, plus Gmail. The rest are an upstream outage (Overpass) or optional self-hosted services. A weather watch
runs every 30 minutes, even mid-task. It warns about thunderstorms, heavy rain, strong wind, heat, fog, unhealthy
air, nearby earthquakes, cyclones and floods in the next 36 hours, aloud and on the island. Regression: 1,444 tests
passed with one skip; readiness `ready`. [Details, thresholds, settings and verification](docs/memory-apis-alerts.md).

**WhatsApp automation, incoming calls, voice approvals, and the "play/pause answered as chat" fix (2026-10-10 IST):**
"send a WhatsApp message to Jay saying I'll be late" opens WhatsApp Desktop and finds the person. A first name
alone lists everyone with that name as island choices; answer by name, number or click. Jarvis then drafts the
message, or uses your exact words with "saying exactly", and shows it on the island. It sends only after you say
"approve"/"send it" or click, and you can say what to change first. The chat header must confirm the right person,
and the sent message must appear in the chat. Nothing is resent if that can't be confirmed. "Reply to my WhatsApp
messages" drafts replies to unread chats. A watcher drafts a reply when a new message arrives and asks before
answering or declining incoming calls. Telegram is recognised (not signed in on this PC); Discord, Teams and others
say they aren't automated yet. Separately, "Pause." / "Play." with Whisper's punctuation now control the player
instead of reaching the chat model. Live on this PC (sent only to the account's own chat): send with a voice edit in
17.9 s, first-name choice plus verbatim send in 10.7 s, automatic reply in 12.6 s; calls are not yet tested live.
Regression: 1,429 tests passed with one skip; readiness `ready`. [How it works, commands, settings and limits](docs/whatsapp.md).

![Rendered island WhatsApp cards with made-up names — not a desktop screenshot](artifacts/media/island-whatsapp-card-preview.png)

**Spotify control follow-up repair (2026-10-10 IST):** Pause/resume, next/previous and
volume now work through the native Spotify session even after Jarvis's desktop
libraries initialize COM. Transport and metadata use fresh MTA threads with bounded
waits; cancelled or uncertain controls are never retried. Volume covers Spotify's
audio sessions on all active outputs, including a headset selected separately in
Windows. Repeated play/pause is harmless; previous sends a second press only after
observing the current song restart. Player selection also recognises Spotify in the
tray and ignores a closed last-used YouTube player. Added "increase Spotify volume",
"lower volume on Spotify" and "turn down the volume". Live low-level checks from a
COM-initialized caller passed pause/resume, next/previous and numeric/up/down volume;
the original 50% volume was restored. A separate live text check also passed through
the real Engine and Actions route for all these commands, including bare "play".
Microphone recognition and speech output were not tested.
Final regression: **1,455 tests ran successfully with one skip**; all 15 focused
Spotify tests passed, and launcher readiness reported **`ready`**, with no missing
or incomplete requirements. Jarvis was already stopped; start it normally once to
load the repaired source.
[Repair details and verification](docs/media-player.md#spotify-control-follow-up-repair-2026-10-10-ist).

**Full YouTube and Spotify control, with an animated island card (earlier 2026-10-10 IST checkpoint):** "play nadan parinde",
"open YouTube and play X" and "play X on Spotify" now search, pick the clearly matching song or video, play it and
verify playback directly, without the planner. A split utterance ("open YouTube" … "and play X") no longer ends up in
chat. YouTube search uses the YouTube Data API v3 when a key is saved in `secrets/youtube.json`, otherwise a keyless
search. Spotify uses the desktop app's search, its accessibility tree, a click with Jarvis's pointer, and Windows
media-session verification. Words like "pause", "next song", "volume up", "go back 10 seconds", "mute" and "play it
again" control whichever player is actually playing. Starting one service pauses the other. The island shows a red
YouTube or green Spotify card with artwork, title, live equalizer and progress for every media command. Live on this
PC: YouTube played in 5.2 s and Spotify in 7.7 s, and every listed control passed on both. Regression: 1,412 tests
passed with one skip; launcher readiness `ready`. [Commands, API key setup,
live results and limits](docs/media-player.md).

![Rendered island media cards with sample titles and generated artwork — not a desktop screenshot](artifacts/media/island-media-card-preview.png)

**Jarvis's own pointer clicks, and cancelling specific tasks (2026-10-10 IST):** Every click a task needs
(app buttons, links and buttons in your own browser, custom controls, canvases) is now a real tap with Jarvis's
own pointer while the cyan J cursor shows where it acts. Your mouse buttons are never used. Windows briefly moves
its hidden mouse position for older apps, and Jarvis restores your pointer right away; it waits if you are using
the mouse. Targets without accessibility support, which were refused before, are now clicked; accessibility
actions remain the fallback. Turn it off with `cursor.physical_clicks`. Live: a custom web button in your Chrome
and a canvas were each clicked once, with the mouse position unchanged. You can also cancel one queued task by
describing it: "cancel the YouTube one", "never mind the email", "remove number 2" (the queue status is now
numbered), "never mind" for your latest request, or "cancel everything except the email". Ties are never
guessed. Live: in a spoken session, "cancel the YouTube one" and "never mind" removed exactly those requests
while the running task finished. [Pointer details](docs/independent-cursor.md) ·
[queue commands](docs/fast-conversation.md#try-it).

**Natural male voice and smooth long speech (2026-10-10 IST):** Jarvis now speaks with a man's voice
(Kokoro `am_michael` + `am_fenrir` blend) and a human delivery: varied pauses, a longer pause between
paragraphs, soft breaths before some longer sentences, slight pace changes, and emotion from the words
(quicker when excited, slower when sorry). Answers are written like a warm, witty friend on a call, with an
occasional light joke when the mood fits. Speech is one continuous stream with no 2,500-character cut or
240-second limit, starts while the answer is still being written, and stops instantly when interrupted
without reloading the model. Live: a 4.5-minute reply was synthesized at 0.30× real time idle and 0.60×
while the planner generated (both ahead of playback); speech started 1.47 s after a reply and 0.83 s after
an interruption. Listening quality has not yet been judged by a person; samples of seven male voices are in
`artifacts/media/voice-samples/`. [Voice, settings and measurements](docs/natural-male-voice.md).

**Writing by voice and push-to-write (2026-10-10 IST):** Dictation mode is gone. “Write a short
thank-you note here” has the local model compose the text and types it into the current window as it is
generated; “write exactly …” (or “word for word”, or quoted text) types your words verbatim, keeping capitals
and punctuation; “in Notepad” targets an app, and “open Notepad and write …” always writes into Notepad.
Holding **Left Ctrl + Left Alt** types everything you say at the cursor until you let go, with no wake word.
A keyboard hook replaces only the final Alt release with a harmless mask key so Notepad/Office never fall
into menu-shortcut mode. Other key combinations are left alone. Line breaks are Shift+Enter, and terminals
never receive line breaks. Live: a composed 26-word note began typing in Notepad after 11.8 s; exact text kept
“PASSED at 5:30 PM!”; the hook's release handling held in both release orders. A hands-on push-to-write
session with the physical keys and microphone is not yet verified.
[Commands, hotkey details and limits](docs/push-to-write.md).

**Fast planning, task queue and natural conversation (2026-10-10 IST):** Say "Jarvis" once and
talk like a call; it keeps listening until 10 minutes of silence or "goodbye". Tasks you give during
the conversation queue up and run in the background ("Okay, I'll do that next") while questions are
answered; "what's in the queue", "cancel this task" and "stop all tasks" control them. Natural
phrasing works ("let's make an email", "let's watch a video about cats on YouTube"), and ordinary
talk gets a reply instead of becoming a task. Planning executes each step as soon as it is planned
and sends a failed or ineffective step back to the planner, which tries a different approach from
that point (up to five), never repeating a failed action; uncertain writes still pause. Speed comes
from measured fixes on this RTX 3050 (4 GB): the split CPU+GPU model stays loaded with 12 CPU
threads, each task's planning calls reuse the model cache (next-step prompt reading 1.2–5.5 s
instead of 18–24 s), screenshots are sent only when needed, and redundant model checks and
irrelevant tools were removed. Live tests: the Wikipedia task finished in 68.5 s (previously failed
after 209 s), "open Notepad and type …" works (new `type_text` tool, window focus and typing-speed
fixes), and conversational answers start in 4–6 s (previously 40 s, or no answer). Regression:
1,358 tests OK with one Docker-dependent skip; launcher readiness `ready`. The call was simulated
through the real voice engine; no live microphone session is claimed.
[Usage, configuration, measurements and limits](docs/fast-conversation.md).

**Gmail full voice automation (2026-10-10 IST):** Jarvis can now send emails,
send or delete drafts, move emails to Trash and restore them, apply and create
labels, move, archive, mark read/unread/starred, group emails by sender and read
emails aloud. Say, for example, `send an email to name at gmail dot com asking about
lunch`, `read aloud my latest email`, `delete the latest email`, `move the latest
email to Work` or `group my emails by sender`. Every send, Trash, label change and
draft deletion needs one click on the approval card, with readback verification and
no replay. "Delete" always means Trash, which is recoverable for 30 days. Replying
and forwarding are not supported yet. The added `gmail.modify` scope needs a one-time
reconnection, which is already completed on this machine. A live trial on the connected account passed
all 13 operations through real command dispatch, using only self-sent test mail.
The full regression ran 1,334 tests successfully with one Docker-dependent skip, and
launcher readiness is `ready`. No spoken microphone trial is claimed; the commands
load on the next start.
[Commands, safety and verification](docs/gmail-api.md#send-trash-labels-and-speech--2026-10-10-ist).

**Gmail command repair (2026-10-09 IST):** Draft/write, message-body reads, draft
reads/lists and updates now use direct Gmail API workflows rather than screenshot
planning. Literal subject/body commands parse locally, including speech punctuation
and mixed quotation marks. Topic-based composition uses one isolated Qwen text
interpreter; no screenshot or app search is supplied. Updates resolve exact draft
subjects, preserve unchanged fields/HTML MIME and require approval plus hash-checked
readback. Durable local journals prevent uncertain writes from replaying.
Live existing-test draft read, message-body read and update/readback passed; real
Qwen composed the requested topic after conflicting planner rules were removed.
Final command regression: 1,308 tests ran successfully; the live Docker isolation
class was skipped because the Linux engine was unavailable.
Configured launcher readiness is `ready`. After final checks, the user chose to
keep Jarvis stopped; the repaired command workflow loads on the next start.
[Commands and verification limits](docs/gmail-api.md#gmail-command-workflows--2026-10-09-ist).

**Unread Gmail repair (2026-10-09 IST):** The reported `find my unread emails`
task searched for a Gmail desktop application and repeated that unsuccessful action.
Plural email routing, natural command parsing and API-first planner guidance are
now corrected. Exact unread-list commands use one bounded API search plus sender,
subject and date metadata, without screen/model inference or marking mail read.
Verified workflow completion is separate from untrusted email subject text.
Live command-to-API execution passed in 2.953 seconds; a separate filtered Qwen
proposal passed. Final regression ran 1,291 tests successfully; the live repository
isolation test class was skipped because Docker's Linux engine was unavailable.
Configured readiness is `ready`.
Say `find my unread emails`, `show unread emails`, or `list my unread Gmail emails`.
Additional filters still use Qwen planning. Credentials remain DPAPI encrypted;
the reviewed adapter was explicitly reverified with the existing local token.
At that checkpoint, the approved restart reached running/listening with healthy
capture/decoder and action/question/speech workers. The newer deliberate stop and
subsequent command repair are recorded above.
[Usage, fresh checks and limits](docs/gmail-api.md#unread-email-repair--2026-10-09-ist).

**Gmail API (2026-10-09 IST):** Added local Desktop OAuth for message search/read
and draft creation/read/update, preferred over Chrome when connected. Tokens stay
Windows DPAPI encrypted locally; draft writes require approval and readback.
Account consent and live API checks passed: message search/read, draft listing/read,
recipient-free draft creation and hash-checked update/readback. Sending was not exposed
at that stage; it was added on 2026-10-10 (see above).
Adding the selected account as a test user resolved the initial Google 403.
Connected-account regression: 1,291 tests passed; final routing corrections received
78 focused checks. Real Qwen API search and regular dispatch passed. Current utility
revalidation enables 37 local skills; the Chrome
Gmail check was unavailable while Google Cloud was selected. Six API tools are connected.
[Setup, tools and limits](docs/gmail-api.md).

**Gmail Compose flow (2026-10-09 IST):** Added a local Chrome draft adapter for
Compose → optional To → Subject/body in the existing logged-in profile, without
moving the user's mouse or requiring a project folder. It preserves older minimized
drafts and blocks sending. The user loaded the adapter; live Compose, subject/body
entry, blank To and delayed readback passed. Actual Qwen selected and dispatched
Gmail inspection successfully. Gmail is now among 38 active local skills (41 passing
contracts, including three inactive mock-only integrations). Nine browser/transport
checks passed; the final regression passed 1,279 tests in 262.679 seconds.
[One-time setup and validation limits](docs/gmail-drafts.md).

**Planner/email repair (2026-10-09 IST):** Native next-step planning no longer
receives conflicting text-plan JSON instructions. Ordinary tasks receive one
bounded inference-only format correction; actions are never replayed. Gmail
intent selects the form guidance, and an unavailable Gmail adapter causes an
explicit readiness question before speculative inference. The reported request
and a real Qwen Chrome-opening proposal passed their checks. Gmail draft execution
now has live verification. Jarvis was intentionally stopped at that checkpoint;
the approved restart after the unread-email repair is recorded above.
[Evidence and remaining setup](docs/utility-skills.md#planner-and-email-repair--2026-10-09-ist).

**Curated utility skills (2026-10-09 IST):** All 42 supplied skill contracts have
individual fixture trials. Currently 41 contracts pass (38 actual local skills and
three mock-only messaging adapters, which remain inactive). The owned desktop
button test passed using Jarvis's cursor without moving the user's mouse. Gmail
draft completion passed; Windows symlink privilege remains unresolved and disabled.
All 1,265 regression tests and four actual Qwen skill-selection tasks passed.
The earlier skill rollout restarted with healthy microphone/workers and current recovery snapshots.
Passing skills connect to the normal Qwen catalogue/dispatcher through typed
arguments, source-bound validation, scoped files and runtime approvals. Optional
Slack/GitHub/Twilio results are mock-service contracts, not live sends. Credentials
and monitor images remain local. [Setup, every skill, when/how guidance, actual
results and pending live checks](docs/utility-skills.md).

**Repository skill engine (2026-10-09 IST):** Jarvis now analyzes explicitly named
Python repositories as data, persists versioned capability knowledge, and exposes
approved skills to its existing Qwen planner and command tools. Execution requires
the reviewed local Docker Linux runtime, isolated smoke validation, activation
approval and approval for each call. Three real repositories passed actual routing,
Qwen selection, isolated execution, reload and disable trials. Say `learn repository
https://github.com/mahmoud/boltons`, `show learned repository skills`, or
`disable all repository skills`. [Setup, exact commands, security, implementation
report and dated validation](docs/repository-skills.md).

**Final engine verification:** **1,241 regression tests passed in 227.003 seconds**,
including ten actual container security checks. Configured readiness and hidden UI
startup/shutdown passed. After the supervised app restart, all three persisted
approved trial skills were discoverable and returned their original results through
fresh Jarvis Actions/ToolRegistry dispatch, without relearning or reactivation.

**Native coding validation (2026-10-09 IST):** **1,212 regression tests passed**
in 206.667 seconds; configured service readiness is `ready`. Actual three-worker
HTML/CSS/JavaScript generation passed LocalGithub assembly, combined checks and
an independent Chrome counter oracle across five viewport widths. That live
trial took 943.766 seconds; newer component completion is regression-checked,
without a new live timing claim. Native vision also passed an owned synthetic
image check. The command/diff console has an actual checked capture, and the
supplied command reference has 24 usage guides with 58 program profiles
(22 locally available; availability is distinct from functional validation).
Firecrawl remains optional and unconfigured by user choice.
After the final checks, Jarvis restarted with healthy microphone capture/decoding
and action, question and speech workers. All 153 Python recovery snapshots match
the current code, and the saved configuration uses the native backend.
[Usage, actual screenshot, dated checks and limits](docs/native-coding.md).

**Native coding update (2026-10-08 IST):** The default is now Jarvis's own local
Qwen3.5 9B tool loop, with checked source edits, fixed tests, separate LocalGithub
worktrees, combined verification and an expandable command/diff workspace.
Codex CLI/account integration is optional legacy configuration and is not used
by native coding. The supplied six-page command reference is packaged as data
with 24 when/how guides and installed-program discovery. Actual single- and
two-worker native Python trials passed unchanged independent tests and assembly;
the 1,208-test regression checkpoint passed. Website and final refined-tool
verification are recorded in the [native guide](docs/native-coding.md), with
failures and missing toolchains distinguished from successful checks.

**Python workload repair (2026-10-08 IST):** Unnamed single Python-script requests
now retain Python and plan one implementation with its executable behavioral
tests in one worker. This fixes the reported empty `check_indices` failure and
rejects accidental HTML/CSS/JavaScript plans before writes. Every worker schema
requires nonempty check indices, with diagnostics for all invalid assignments.
Also repaired the Codex completion/GPU-cleanup handoff and compact Python worker
context. **1,198 regression tests passed**; configured readiness is `ready`.
An actual local-Codex continuation passed six generated tests and an independent
visible-circle launch in an isolated fixture. Earlier failures/time limits remain
recorded; this is not a latency guarantee. Jarvis restarted with live microphone
capture/decoding, healthy foreground workers and current recovery snapshots.
The original `TestCodes` folder and failed checkpoint were not replayed or changed.
[Behavior, verification and limits](docs/codex-workloads.md).

**Earlier GPU allocation checkpoint (2026-10-08 IST):** Planning, execution, questions and
local Codex now use a process-shared priority queue with speech memory reserved.
The primary 9B model uses partial GPU offload; local Codex uses nine GPU layers.
Live inference beside Whisper observed a 3,392 MiB peak on the 4,096 MiB GPU.
Small helpers default to CPU after a slower cold GPU sample. Specialist speech
and control runtimes retain their existing devices; hosted Codex is unchanged.
**1,192 regression tests passed**, configured readiness is `ready`, and actual
local Codex creation/editing plus synthetic GPU vision passed. Jarvis restarted
with healthy microphone/workers, GPU health metadata and current recovery snapshots.
[Configuration, measured timings, ownership and validation limits](docs/gpu-priority.md).

**Earlier cursor checkpoint (2026-10-08 IST):** Jarvis now displays its own temporary
cyan **J** cursor for supported native/browser activations, leaving the system
mouse untouched. Actual-worker checks passed on YouTube, GitHub, Spotify web and
desktop, Windows Camera and owned fixtures. Camera's original mode was restored.
Physical-only mouse gestures refuse; app focus and keyboard remain shared.
**1,165 Jarvis regression tests passed**; configured readiness is `ready`.
Jarvis restarted with live microphone capture/decoding and all foreground workers;
both cursor modules have current recovery snapshots.
[Implementation, actual screenshot, dated evidence and limits](docs/independent-cursor.md).

![Actual headful Chrome render of the owned Jarvis cursor fixture before activation](artifacts/media/independent-cursor-browser-fixture.png)

This is the verification fixture, not the production notch or a user account.

**Earlier production repair checkpoint (2026-10-08 IST):** All **1,156 Jarvis regression tests and 31 LocalGithub tests passed**; configured local-service readiness reports `ready`. The actual Codex/local Qwen full-stack repair passed its real homepage, seven browser interactions, six API requests, seven generated unit tests and an independent persistence check. Spotify transport passed on October 7. Resumed Computer Use checks passed against actual Jarvis controls in the isolated fixture. Fixed cold coding startup, protected interfaces, unchanged-save handling, checkpoint sharing locks, media helper cleanup and game Pause focus. Jarvis restarted normally; microphone capture/decoding and all foreground workers are alive with fresh audio. Optional account/service setup and untested native frameworks remain explicit. [Evidence and limits](docs/production-validation.md).

![Actual Computer Use screenshot of the isolated Jarvis widget fixture after Pause; microphone, inference, media polling and memory writes disabled](artifacts/media/production-game-pause-fixture.jpg)

This decorated, opaque verification window uses the actual Jarvis controls. It is a fixture screenshot, not a capture of the production notch or a live microphone session.

**Production validation and repairs (2026-10-07 IST):** Fixed REST Countries v5 search/response handling, removed private URL details from provider receipts, added ignored local key storage and corrected rate-limit backoff. All 55 realtime and three runtime-health tests passed. With Whisper resident, measured partial GPU question inference improved first/repeated arithmetic replies from 17.6/4.3 to 9.0/2.8 seconds. The operator confirmed the restarted live spoken reply was faster and audible. All nine existing browser fixtures passed fresh interaction/layout checks. [Results, local credential setup and remaining production checks](docs/production-validation.md).

**System audit and repairs (2026-10-07 IST):** Inventoried authored source, tools, skills and related installations; repaired configured-service readiness, partial/new-format model-cache restoration, hidden UI isolation, screen-capture owner identity, inseparable Codex test ownership and conflicting Harness plan/clarification output. The missing context-selection model is installed and the launcher reports `ready`. **1,132 Jarvis regression tests and 31 LocalGithub tests passed**; actual local Codex creation/editing passed with unchanged CLI behavior. Removed only the disconnected old orb renderer and its generated copies. Third-party API/configuration and model-generation limits remain explicit. [Architecture, cleanup decisions, fresh checks and remaining gaps](docs/system-audit.md).

**Green public data and serious alerts (2026-10-07 IST):** Added **82 adapters**
matching only the green APIs in the supplied screenshots. Questions use relevant
timestamped observations; tasks receive cached evidence and can fetch exact data
through `realtime_query`. A location-aware idle monitor checks seven hazard feeds,
notifies only for fresh serious evidence and suppresses duplicates. Approximate
IP location refreshes hourly; explicit coordinates and location controls are
available. Unknown/stale location does not become a guessed home city.
The separate Qwen2.5 0.5B reader uses one CPU thread, 1,024-token context,
short schema-bound assessments and `keep_alive=0`. It defers for active tasks,
loaded foreground models, low RAM or high CPU. Temporary memory/CPU use is
unavoidable; this is best-effort resource control, not zero-cost inference.
The small model and lightweight WebSocket dependency are installed/declared;
setup, launchers and silent recovery remain compatible.
**Live probes: 68 successful providers, 8 unavailable/rate-limited, 6 requiring
setup.** Five need self-hosted services/regional GBFS feeds; REST Countries
retired keyless access and now needs a free-plan key. No accounts or heavy
servers were created. The actual idle reader passed with live weather/NOAA
excerpts, and a subsequent model-status read showed no resident model.
Restart through Stop/Start Jarvis. [Configuration, full inventory, limits and test results](docs/realtime-data.md).
Final regression: **1,117 tests passed**, including **50 focused realtime tests**;
launcher readiness is `ready`. A live-data foreground question also passed.

**LocalGithub workload orchestration (2026-10-06–07 IST):** Coding, app and website
requests now receive a checked workload/interface plan. Suitable work runs in
separate local Codex sessions with exact file ownership, per-worker tests and
dependency ordering. LocalGithub's local Git layer combines tested commits;
combined checks gate application to the selected project. Two workers share the
existing local 9B model; speed gains are not guaranteed. The hosted Gitea review
queue is not bypassed or used for automatic assembly. No new dependencies or
LocalGithub source changes. Restart via Stop/Start Jarvis.
[Configuration, checkpoints, verification and limits](docs/codex-workloads.md).
New plain websites use three source workers and real Chrome component checks;
markup precedes concurrent CSS/JavaScript work. Jarvis preserves exact selectors,
passes predecessor markup to workers and reports text/input assertion mismatches.
Website workers receive compact task/guidance/tool context. Chrome checks five
widths from 320px to 1920px, alongside real interactions and advancing animation.
Repairs address all observed failures in a complete source write; empty feature
cards fail, and tested peer CSS can inform JavaScript state bindings.
The configured repair budget is three, based on the completed live trial;
the normal overall coding deadline remains 30 minutes.
Regression/readiness checks on 2026-10-07 passed 1,067 tests plus 53 focused tests
and reported `ready`;
[the receipt](artifacts/reports/codex-workload-regression-check.json) distinguishes these
from the live model-generated website trial. The animated Orbit Studio website
completed in 15 minutes 50 seconds with three tested worker commits and successful
LocalGithub assembly. Eleven browser checks and 260 additional click/keyboard
interactions passed across five widths, including actual page color changes.
Post-promotion hashes confirmed unchanged source. Only Jarvis/Codex authored or
repaired the website. [Live results and screenshots](docs/codex-workloads.md#verification-2026-10-07-ist).

![Actual Chrome desktop render after a theme toggle; Jarvis/Codex-generated Orbit Studio test website](artifacts/media/codex-workload-theme.png)

**Codex verification and repair (2026-10-05–06):** Coding tasks now declare
expected files, purposes and executable checks before writes. Jarvis checks
missing/empty/stub files and local UI resources, executes supported runtime and
browser checks, then supplies failures and fresh source attachments to up to
two Codex repair turns. Requested frontend/backend projects require both layers
and actual UI/API interaction checks. Fixed rejections caused by applying desktop
GUI requirements to declared web servers and directly executed test files. Interrupted or uncertain saves stop without
replay. The actual local Python create/edit fixture passed automatic tests;
**1,042 regression tests passed; launcher readiness is `ready`.** All application
creation/editing remains with Codex/local Qwen. No new dependency or paid model
API. Restart via Stop/Start Jarvis.
That October 5–6 full-stack trial was unverified: checks caught a generated recursive
backend factory and a test file running zero tests. Those historical failures are retained; the October 8 resumed repair passed the
checks linked above. Successful arbitrary generation is not guaranteed.
[Verification, repair behavior and limits](docs/codex-code-local.md).

**Coding destination and reply repair (2026-10-05 IST):** `create an app to
monitor my health in folder TestCodes folder` now resolves `TestCodes` rather
than treating the app's purpose as its destination. A confirmed folder reply
resumes the original request once through the configured **Codex/local Qwen**
executor, with island and spoken completion. Invalid answers retain the question;
expiry, cancellation and uncertain-write guards remain active. Handoff tests
use a recording Codex boundary and create no application source. The existing
catalog resolves the reported request to its real `TestCodes` folder. **1,021
regression tests passed; launcher readiness is `ready`.** Restart Jarvis
through Stop/Start to load the fix.
[Folder syntax, resumption and verification scope](docs/codex-code-local.md).

**Ollama model visibility repair (2026-10-05 IST):** The `/api/show` 404 came
from a WSL server using a different model store from the existing Windows cache.
Restored the configured Qwen models from cached files without registry downloads,
preserving Gemma and the shared server. Setup now checks cache roots, restores
base models before local aliases, and never pulls Jarvis alias names. Coding
preflight repairs a missing alias or explains unavailable weights before editing
files. Actual local script creation/edit and generated counter-app browser
interaction passed after a Qwen repair of moving controls; **1,013 regression tests passed
and launcher readiness is `ready`**. Restart Jarvis once to load the recovery
changes. [Setup and troubleshooting](docs/codex-code-local.md).

**Local Codex coding (2026-10-05 IST):** Jarvis now uses the installed Codex
CLI with **local Qwen3.5 9B** for coding tasks, replacing the configured Claude
Code executor. Explicit folder/file paths take priority, followed by the fresh
File Explorer folder and remembered scope. Visible text, file activity and
results stream into the existing island. Checked saves preserve originals;
Stop closes only the owned process tree. Each task uses isolated Codex settings,
without changing the desktop chat model or requiring paid model API calls.
Actual local creation/edit and a Python run passed; **1,006 regression tests
passed and launcher readiness is `ready`**. The island replay passed 90 updates
without widget rebuilds or completion collapse. All **nine animated UI fixtures**
passed actual browser checks after reviewed corrections; React fixtures also
passed strict type checks/builds. Native C/C++/C#/Java compilation remains pending.
[Setup, behavior and limits](docs/codex-code-local.md),
[languages and fixture results](docs/multilingual-coding.md).
Restart through Stop/Start Jarvis to load the new backend.

![Rendered Jarvis island with authored Codex activity; not a desktop screenshot or live inference](artifacts/media/codex-code-island-preview.png)

**Windows command reference (2026-10-04):** Imported all **493 commands / 21
categories** from the supplied ZIP with pinned recipes, explicit parameter binding
and direct matching for app launches, file/host requests and exact command names.
The island reports execution and retains approvals; recipe voice requests wait
for the final transcript. Python input checks the current
app/window; DOM commands use the owned browser; Office recipes use one owned batch.
Configured launchers preserve typing focus. Added free PyAutoGUI/OpenCV dependencies.
All IDs are available through command search and explicit requests; optional apps,
permissions and exact targets remain necessary. Owned file/DOM/native fixtures passed; **980 regression tests passed** and
launcher readiness is `ready`. Verification results are in the
[execution guide](docs/windows-commands.md). Restart via Stop/Start Jarvis.

**Longer plan execution (2026-10-04):** The executor now permits twenty actions
by default, retains the full completion list and checks the entire goal before
reporting success. Stop and uncertain actions still block further execution.
Ten actual Qwen-generated file plans spanning **2–20 actions** passed after fixes
and retests; ten authored plans also passed. A separate owned
Win32 fixture verified **20 real button activations in 64.953 s**. These checks
use deterministic decision/verification oracles; the native test uses an authored
plan. The twenty-step recorded Qwen proposal was retested in a fresh fixture.
No new dependency or paid API. Restart via Stop/Start
Jarvis. **960 regression tests passed; launcher readiness is `ready`.**
[Configuration, live records and scope](docs/plan-execution.md).

**Existing-script GUI edits (2026-10-04):** `add UI to calculator.py` sends the
exact current source and requested change straight to the configured local Qwen
coder. GUI requests reject console-only and placeholder output before saving;
ambiguous follow-up targets require a filename. Locked streaming sidecars switch
to island-only previews, and active generation renews an idle timeout within a
separate total limit. Original-source checks and coding reviews protect edits.
An actual Qwen fixture completed in **189.5 s**, streamed **421** updates, and
its generated Tkinter window passed six arithmetic/error checks through real
widget callbacks. These results cover an authored fixture, not arbitrary user
scripts. **940 regression tests passed; launcher readiness is `ready`.**
No new dependency or paid API. Restart through Stop/Start Jarvis.
[Behavior, limits and verification](docs/python-gui-edits.md).

**Session memory, context selector and live app awareness (2026-10-04):**
Completed questions/answers and managed task replies now extend durable paired
sessions. Follow-ups prefer the current session, then saved conversations; ambiguous
matches show dated context choices in the island. Clicking a choice resumes the
original question once, and dropdown/input focus is preserved. A separate free
local **Qwen3.5 0.8B** thread selects distinctive context matches and supplies
ready output to the main planner. It does not rewrite commands or execute tasks.
The production background fixture selected context in **1.437 s**; cold/busy
requests retain manual choices within the three-second budget.

The planner also receives checked current/recent app-window status and observed
accessible buttons/controls. Supported direct commands use coded adapters with
fresh target validation. An owned native fixture confirmed two clicks, changed
labels and blocked closed-window/stale-target input with **zero model calls**.
Saved memory selection and its next follow-up passed actual local answer checks.
Full text is stored locally; prompts use bounded excerpts. No paid API or new
Python dependency. **929 regression tests passed; launcher readiness is `ready`.**
Restart through the normal Stop/Start Jarvis launchers.
[Behavior, configuration, model comparison, app limitations and dated regression/readiness records](docs/session-context.md).

![Rendered actual island memory-choice widgets with authored examples; not a desktop screenshot or private memory](artifacts/media/session-memory-choices-preview.png)

**Conservative voice cleanup (2026-10-04):** A separate local **Qwen2.5 0.5B**
selector now cleans eligible final speech commands. It chooses only between the
original and a checked surface edit; it cannot add actions or invent targets.
Dictation, literal payloads, numbers, negation and committed actions are preserved.
Clear commands bypass inference; timeout falls back unchanged within a two-second
default budget. This free 398 MB model was fastest among three tested options:
**0.265 s warm median**, with all 16 constrained text fixtures matched. Live
production cleanup also matched 16/16 fixtures (seven model calls, nine bypasses).
This is not a real-microphone accuracy guarantee. **886 regression tests passed;
launcher readiness is `ready`.** No new Python dependencies.
Restart through Stop/Start Jarvis. [Research, exact edit scope, setup and separate verification records](docs/command-cleanup.md).

**Smooth long-output growth (2026-10-04):** Streaming updates keep the answer
view mounted and append text in place. The same island grows to the screen limit,
then scrolls; token pauses and draft replacement do not collapse it. Unchanged
placement/rendering is skipped, and scrolling back preserves your reading line.
A 160-update UI replay recorded **zero view unmounts and zero layout rebuilds**;
**864 tests passed; launcher readiness is `ready`**. Restart through the normal
Stop/Start launchers. [Rendered growth stages, behavior and verification scope](docs/smooth-island-growth.md).

![Rendered long-output growth at a common scale — authored fixture, not live model output or a desktop screenshot](artifacts/media/island-growth-preview.png)

**Streaming island answers (2026-10-04):** Ollama question output now appears
inside the existing island as it is generated. Actual output resets the silence
timeout (300 seconds HTTP / 330 seconds worker); the total ceiling is 30 minutes.
Stop cancels the owned request, and interrupted previews remain marked incomplete.
Code examples stream plain source; normal questions keep web-verification logic.
The C++ game question delivered first text in **13.3 seconds**, streamed **7,984
characters**, and finished in **6 minutes 47 seconds** without the old deadline
abort. The generated code was not compiled or run. **859 tests passed; launcher
readiness is `ready`.**
No new dependencies. [Configuration, rendered preview and separate live/regression evidence](docs/streaming-answers.md).
Restart Jarvis through its normal Stop/Start launchers to load this change.

![Rendered island with authored partial code — not a desktop screenshot or live answer](artifacts/media/answer-stream-preview.png)

**Ollama output/timeout repair (2026-10-04):** Restored the missing `qwen3.5:9b`
tag from identical installed weights. CPU planning now has a bounded 300-second
HTTP allowance and 330-second worker allowance. Fresh checks returned text in
8.95 seconds, warm chat in 0.35 seconds and a native proposal in 21.8 seconds;
the proposal was not executed. Logs also showed server bind conflicts, GPU
discovery timeouts and cancelled loads. **843 regression tests passed; launcher
readiness is `ready`.** These checks do not verify the original long C++ request.
[Diagnosis, changes, measured limits and troubleshooting](docs/ollama-output-timeouts.md).
Restart Jarvis through its normal launchers.

**Ordered native execution (2026-10-04):** Compatible desktop inputs now use
reviewed UFO → Windows-MCP → CUA → Open Computer Use → Agent-S primitives in that
order. Exact supported desktop/file task grammar skips Qwen; other requests keep
the existing direct workflows and planner. Provider fallback occurs before input;
uncertain actions pause without replay. No new dependencies or paid APIs.
**839 regression tests passed; launcher readiness is `ready`.** A real owned
Windows fixture completed fill → checkbox selection through the persistent worker
in **0.453 seconds with zero model calls**. This does not establish arbitrary task
speed. All five repos are indexed (5,700 source files); selected compatible actions
are adapted, not every framework function activated.
[Commands, exact integration scope, source inventory, licenses and evidence](docs/execution-providers.md).
Restart Jarvis through the normal Stop/Start launchers.

**One glass notch (2026-10-04):** Jarvis now expands from the screen edge into one
surface for typing, scrollable answers/code, tasks, approvals, music, games,
history, Prepared, settings and the command console. Rounded glass buttons and
inputs share highlights, borders and hover/focus states. Curved shoulders and
interruptible 340 ms motion follow the supplied VoiceOS references. **•••** opens
features inside the notch; **Esc** collapses it. No new dependencies or paid APIs.
**809 regression tests passed; launcher readiness is `ready`.**
[Controls, Firecrawl research, architecture and verification limits](docs/voiceos-notch.md).
Restart Jarvis once through the normal Stop/Start launchers.

![Rendered glass notch widgets with sample content — not desktop screenshots or live task results](artifacts/media/jarvis-notch-preview.png)

**Qwen3.5:9b primary model (2026-10-04):** The verified 6.6 GB Ollama download now
supplies questions, vision, planning, decisions and coding. General one-step
planning uses native function calls with checked execution and verified result
feedback. All **82 registered tools** have native schemas; relevant configured
tools are discovered by intent. App/integration discovery and three Firecrawl
public-read adapters are added. Firecrawl needs `JARVIS_FIRECRAWL_KEY`; account
services/MCP need their own authorization. Codex plugin logins are not transferred.
**803 regression tests and launcher readiness passed.** Real native feedback,
vision, coding and runtime-catalog fixtures passed in **31–115 seconds** on CPU, so the five-second
target remains unestablished. [Setup, complete tool categories, plugin scope,
primary sources and measured evidence](docs/qwen35-9b.md). Restart Jarvis once.

**One-step planning and repeat navigation (2026-10-03):** General desktop planning
now asks for one action from a fresh screenshot, the aim and verified step history.
A background worker prepares the next prompt during execution; a two-frame ring
is cleared on task exit. Verified native navigation recipes can skip model calls
for the same request with fresh control and outcome checks. A real local-model
fixture returned the correct action in **34.125 seconds**, so universal five-second
execution is not established. [Behavior, repeat scope, configuration, authored
fixture and dated verification](docs/step-planning.md). Restart Jarvis once.

Verification on **2026-10-03**: **785 regression tests passed**, including 27
step-planning checks; launcher readiness reported `ready` with `qwen-next-step`.
[Dated regression/readiness record](artifacts/reports/step-planning-regression-check.json).

**Idle-time anticipation (2026-10-03):** A separate bounded component uses explicit
research requests and eligible sustained browser/editor titles to prepare source
outlines or suggest review checklists. The island's **Prepared** view shows evidence,
expiry and Accept/Dismiss controls. Public research from inferred browser topics
requires acceptance or the explicit **always prepare public research** command.
Feedback reduces unwanted proposals; Stop, cancellation, context changes and expiry
invalidate work. Optional local synthesis is off by default. [Commands, compute
limits, rendered sample preview, research attribution and verification
scope](docs/anticipation.md). Restart Jarvis once. A generic live query retrieved
three public sources; anticipation usefulness has not been benchmarked.

Verification on **2026-10-03**: **758 regression tests passed**, including 39
anticipation checks; launcher readiness reported `ready` with no missing components.
[Dated regression/readiness record](artifacts/reports/anticipation-regression-check.json).

![Rendered Prepared view with sample activity and sources — not a desktop screenshot or live research result](artifacts/media/anticipation-preview.png)

**Web/app development (2026-10-02):** Jarvis now retrieves its own framework-aware guides, writes a design brief, builds complete projects in three-file batches, runs reviewed Node type/build tooling, inspects owned desktop/mobile previews and retains independently verified framework lessons. Vite, Next.js, Electron renderer and Expo web adapters passed real build/browser checks; native packaging/device behavior needs separate platform verification. DeepSeek Harness can supply scoped development plans; code generation and outcome checking remain Jarvis-owned. [Commands, setup, actual screenshots, sources and measured limits](docs/web-app-development.md). [Sequential acceptance evidence](artifacts/reports/development-acceptance-check.json) · [real local model probe](artifacts/reports/development-model-check.json) · [regression/readiness evidence](artifacts/reports/development-regression-check.json). **719 regression tests passed; launcher readiness is `ready`.** Restart once using the normal Stop/Start launchers.

![Actual Chrome screenshot of the authored development acceptance dashboard; not an autonomous model-generated project](artifacts/media/development-previews/vite-desktop.png)


**Interactive island (2026-10-02):** Task/answer previews, current file/activity and source-writing progress now share the island with bound clickable choices, inline approvals, Spotify artwork/player cards and five local games: Flappy, Snake, 2048, Tic Tac Toe and Memory. Changing views or playing games preserves background coding; a local focus timer and recorded goal/last-task shortcuts are included. The surface is slightly translucent. A real Windows Spotify read returned metadata and artwork; live playback, candidate selection and voice still need an interactive trial. [Behavior, commands, sources and verification](docs/interactive-island.md). Restart once through the normal Stop/Start launchers.

![Rendered interactive island widgets with sample content — not desktop screenshots or live Spotify results](artifacts/media/island-desk-preview.png)

Interactive-island verification on 2026-10-02: **693 regression tests passed**, hidden UI startup/shutdown and temporary background-file checks passed, and launcher readiness reported `ready`. [Dated regression/readiness record](artifacts/reports/island-regression-check.json). These checks do not establish live voice or Spotify playback reliability.

**Visual interaction and Save checks (2026-10-02):** Native Windows controls retain priority; missing named controls can use local Qwen3-VL, a reviewed Apache-2.0 UI-TARS parser and a guarded one-shot Windows input worker. Each action requires fresh observation and outcome checking. The new explicit application `save_file` workflow reads back the requested filename, gates exact-file overwrites and checks stable file bytes/SHA-256 on disk. [Integration, evaluated Agent S/UI-TARS sources, commands, configuration and limitations](docs/visual-interaction.md). Live local vision passed on a rendered fixture; interactive Windows input remains unverified because this execution session exposed no foreground window. **667 regression tests and launcher readiness passed; four real local-model checks passed on a synthetic fixture.** Restart Jarvis once.

**Experience learning (2026-10-02):** A local Memento-inspired case bank now records successful, failed and uncertain tasks, initial app/UI/tool/project conditions, reported failure causes, checked outcomes and verified recovery methods. Relevant positive and negative cases reach native/Hermes/DeepSeek Harness planning and coding; changed/missing conditions require fresh inspection before adapting a procedure. Close-window observations distinguish hidden/destroyed/remaining windows and do not claim process exit. No new dependencies or model-weight training. [How it works, configuration, privacy and verification](docs/experience-learning.md). Restart Jarvis once; the configured vault receives `Jarvis Experiences` notes during normal use. **618 regression tests passed; launcher readiness reported `ready` with `deepseek-harness`.** [Isolated persistence/retrieval and one real Harness/Qwen proposal](artifacts/reports/experience-learning-check.json) passed; the unexecuted synthetic-state model turn took **79.344 seconds**, which does not establish a live task-success or quality improvement.

**DeepSeek Harness (2026-10-02):** The official Python SDK and matching Windows runtime (`0.1.5rc1`) now run general planning/replanning with local Qwen through an owned loopback gateway. Jarvis retains action execution, approvals and independent verification. Read-only research accepts `--backend harness`; direct workflows and streaming coding retain their existing routes. [How the harness works, setup, integration scope and measured limits](docs/deepseek-harness.md). **592 regression tests passed; launcher readiness reported `ready` with `deepseek-harness`.** Three real Qwen turns passed with synthetic observations, without desktop execution. Restart Jarvis to load the selected planner.

**Sharp UI and commands during speech (2026-10-01):** Native DPI rendering and antialiased larger text sharpen the island. Its header displays live task/file phases and streamed character counts beside the status. Microphone capture stays active during speech; addressed “Jarvis …” commands interrupt replies with text-based self-echo filtering. General questions can run while coding continues. [Behavior, Full HD rendered preview and verification limits](docs/hd-display-and-voice-input.md).

![Full HD rendered island preview — not a desktop screenshot](artifacts/media/jarvis-hd-status-preview.png)

Verification: **578 tests passed**, hidden UI startup/shutdown and preview export passed, and launcher readiness reported `ready`. Live overlapping microphone speech still needs a spoken trial; the echo filter is textual rather than acoustic cancellation.

**Runtime memory connections (2026-10-01):** Task intent now connects relevant tools, skill guidance and validated remembered program paths to planning and coding. Discovery includes prerequisite reads and respects task scope; personal Obsidian guides reload during runtime use. The real vault received the linked capability catalogue with **70 tools, nine local guides and 210 Hermes references**. Seven configured routing checks passed; 566 regression tests passed. [How selection works, personal guides and verification limits](docs/runtime-capabilities.md).

**Streaming coding (2026-10-01):** Qwen3-Coder now streams source into new script drafts as it arrives; existing edits use a visible sibling draft and commit after validation. Clear single-Python-script requests skip separate plan inference. A bounded 900-second coding deadline replaces the failing 120/150-second coding waits, with cancellation and guarded resume. A real alarm script was generated with 154 checked draft updates in **164.158 s**, first nonempty code at **136.342 s**; an isolated edit completed with 292 checked updates in **229.482 s**. Loading/prompt processing remains slow on this CPU. **555 regression tests and launcher readiness passed.** [Implementation, real source, verification and limits](docs/streaming-coding.md).

**Folder navigation and personal skills (2026-10-01):** Spoken folder requests now preserve drive constraints, search live drive-root folders and indexed deeper names, tolerate bounded spelling differences, and remember Jarvis folder opens in local runtime/Obsidian notes. Equal names can use a higher usage count; unclear ties still ask. Personal workflow guides can be created with `scripts/skills/add_skill.py`, saved under `custom-skills`, copied to Obsidian and retrieved across tasks/coding. Live evidence: five Ollama phrases resolved correctly, with one independently confirmed Explorer open in **0.881 s**, excluding voice. **547 regression tests passed; launcher readiness passed.** [Folder lookup and limits](docs/folder-navigation.md) · [Add custom skills](docs/skills-and-learning.md#adding-personal-skills).

**Hermes skills and comparison (2026-10-01):** The existing Nous Research Hermes installation now supplies an indexed library of **210 upstream reference skills** (58 bundled, 152 optional) and supporting files in Obsidian, alongside nine Jarvis guides. 168 declare Windows support; additional requirements remain explicit. A matched live comparison exposed model-planner timeouts and browser/playback failures; the later direct follow-up verified 3/3 tasks in **4.313 / 0.250 / 3.266 seconds**, excluding voice. Direct workflows are selected first, with native Qwen as the general fallback; Hermes remains installed as an optional planner and its skills remain connected. Both model routes failed the latest complete-goal check. All 535 regression tests and launcher readiness passed. Original failures are retained. [Catalogue, integration, comparison method and limitations](docs/hermes-skills-and-comparison.md).

**Automation upgrade (2026-10-01):** A warm UIA worker, direct verified workflows and an owned Playwright Chrome session reduce repeated startup/model calls and redundant option prompts. Live search → first YouTube video → verified playback took **5.681 s cold / 2.918 s warm**; native Spotify search → matched song → verified playback took **6.656 s**, all excluding speech input/output. Both workflows used zero model calls. Nine skill guides and the 69-tool/41-operation catalogue are synchronized to Obsidian. All 523 regression tests and launcher readiness passed. Restart Jarvis once. [Behavior, setup, sources, live evidence and limits](docs/automation-upgrade.md).

**Initial skills and execution learning (2026-10-01, before the automation upgrade):** Eight workflow guides are installed in the configured Obsidian vault. Verified tasks update reusable procedures; matching guidance is supplied to desktop/media planning and project coding. Exact recent navigation proposals can skip initial planning while retaining fresh action checks. Failed or partial attempts are logged and never promoted. Verification: 501 regression tests and launcher readiness passed; full desktop task latency remains unmeasured. [Usage, research, privacy, verification and speed limits](docs/skills-and-learning.md).

**Initial YouTube and Spotify controls (2026-10-01, before interactive desktop checks):** “Play first video” now preserves its ordinal and avoids a redundant choice. “Open Spotify” prefers its installed Windows app. Media searches use the active service, with direct player, seek, volume, captions and Spotify library/queue commands registered for tasks and Obsidian memory. Verification: 489 regression tests passed and launcher readiness passed; live playback remains unverified because the execution desktop exposed no visible windows. [Commands, verification and limits](docs/media-controls.md).

**Free natural voice and model-repair fix (2026-10-01):** English speech now uses the user-selected local Kokoro Heart voice, with a warm worker and continuous reply playback. The repeated configured-model warning came from expecting `qwen3-coder:30b` while the installed 30.5B coder is named `Qwen3-Coder:latest`; Jarvis now uses that installed name. Recovery distinguishes pending work from failure. Verification on 2026-10-01: 462 regression tests passed and launcher readiness passed. Live model availability passed, and two warm short voice replies synthesized in 2.359 and 2.000 seconds, excluding playback and answer generation. [Voice preview, setup, costs, timing limits and troubleshooting](docs/natural-voice-and-model-repair.md).

**2026-10-01 Hermes regression/readiness:** All 449 tests passed and launcher readiness reported `ready` with `planning_backend: hermes`. These checks cover integration guards and provider shutdown, not live desktop task completion. [Verification details](docs/hermes-agent.md#verification-and-limits).

**Hermes Agent integration (2026-10-01):** The free MIT Hermes Agent is installed in an isolated Python 3.14 runtime and enabled for model-based task planning/replanning with local Qwen. It receives relevant Obsidian memory and the current tool catalogue. Jarvis retains action execution, approvals and independent verification. The native Ollama adapter handles this PC's raw Qwen template. Live inference checks passed with synthetic observations: 37.09 seconds for planning and 16.75 seconds for replanning; neither proposal was executed. These are not live desktop success or five-second latency benchmarks. [Installation, configuration, attribution and limits](docs/hermes-agent.md).

A local Windows assistant using **English-only Whisper medium.en on NVIDIA CUDA**, wake-word activation, concurrent desktop actions, voice writing with push-to-write, local Qwen planning and vision, a natural Kokoro male English voice and Piper Hindi speech, and a compact animated Dynamic Island. The faster-whisper runtime uses `int8_float16` and was verified on the RTX 3050's 4 GB of VRAM. Core local inference needs no API key and does not upload microphone audio or save microphone recordings. Web tools and optional account services use network requests and may require credentials.

**Documentation updated: 2026-10-04.** The application is in this `app` directory, inside the parent Jarvis repository. All commands below run from this directory unless stated otherwise.

**Actual Qwen weight training:** Downloaded Qwen2.5-Coder-0.5B-Instruct and completed six local CUDA LoRA gradient rounds: 681 training examples, 171 optimizer steps and 1,081,344 trained adapter parameters. Corrective training uses 86 projects, with 14 excluded from updates. The best checkpoint passed 7/14 validation projects versus 1/14 before training; later rounds regressed. Dedicated adapters and full merged weights are saved locally, with exact resume and optional Jarvis Python-coder integration. Fresh evaluation passed 31/100 projects and 1/10 larger cases; a new invoice task passed 0/10 cases. All 391 regression tests and launcher readiness passed. At the time of this 2026-09-27 evaluation, the existing 4B coder remained selected because this candidate was not ready for promotion. [Setup, evidence and limitations](docs/qwen-weight-training.md).

**Additional coding-language training (2026-09-28):** Continued that 0.5B Qwen adapter through two real CUDA LoRA rounds on 16 checked JavaScript and SQLite examples plus four verified Python replay examples per round. Four separate JavaScript/SQL tasks were held out. Mean held-out loss fell from 0.551 to 0.365, but JavaScript did not meet the requested export interface on either held-out task, and both SQL tasks already passed before training. The checkpoint is available for explicit local use; the 4B coder remained selected at the time of this 2026-09-28 evaluation. The new regression suite passed 400 tests and launcher readiness. [Run details and limits](docs/qwen-weight-training.md#additional-javascript-and-sql-training-2026-09-28).

**PC context and Qwen training:** A dedicated PC adapter completed two real gradient rounds (448 examples, 112 optimizer steps). Validation improved from 4/32 to 32/32; fresh model requests passed 11/13, while fresh exact-name lookup passed 12/12 real project/folder checks. The adapter is configured with live-path validation and metadata fallback. Project, folder and indexed-file context refreshes for planning, coding and PC questions; private contents are excluded. [Behavior, training and limits](docs/pc-model-training.md).

**Local Qwen questions (2026-09-28):** General answers, planning, PC questions and screen vision use the configured local Qwen models through Ollama. The optional cloud text provider and its credential setup have been removed; no API key is needed for these paths. The existing web search option still fetches public results when a question needs current information. Configuration is in [config/config.json](config/config.json).

**2026-09-28 regression/readiness check:** 398 automated tests passed and `python -m jarvis.launcher --check` reported ready, with `qwen3.5:4b` as planner and `qwen3-vl:4b` for screen vision. These checks do not constitute a new live end-to-end question or desktop-action test.

## Images and media

![Jarvis Dynamic Island rendered state previews](artifacts/media/jarvis-island-preview.png)

The current UI is a small black island at the top of the screen. It morphs for listening, work, speech and temporary replies; clicking opens compact conversation/input controls with settings hidden on demand. These are rendered previews with sample content, not desktop screenshots. [Dynamic Island behavior, references and verification](docs/dynamic-island.md).

![Rendered compact Jarvis controls](artifacts/media/jarvis-island-controls.png)

![Bundled animated HUD reference artwork](jarvis/assets/jarvis-reference.gif)

This older HUD artwork is retained for provenance and historical previews; the current island does not display its circular logo. It is third-party artwork; see [asset provenance](jarvis/assets/README.md). A [static reference image](artifacts/media/reference-logo.png), [earlier reference UI](integrations/references/jarvis-ui/reference-jarvis-ui.png), and [reference cover](integrations/references/jarvis-ui/reference-jarvis-cover.jpg) are also retained; they are reference material rather than screenshots of the current Jarvis panel.

[Listen to the current male voice](artifacts/media/voice-samples/am_michael60+am_fenrir40.wav) (generated speech from the local Kokoro blend, not a microphone recording; other male voices are in the same folder). The [earlier Heart voice preview](artifacts/media/jarvis-heart-preview.wav) is kept for reference.

## Contents

- [Hermes skills and measured route comparison](docs/hermes-skills-and-comparison.md)
- [Automation upgrade and live checks](docs/automation-upgrade.md)
- [Capabilities](#capabilities-at-a-glance)
- [Setup and launch](#start)
- [Speech recognition settings](#whisper-settings)
- [Voice commands and writing](#talk-while-it-works)
- [Desktop, files, questions, and coding](#desktop-and-files)
- [God's Eye View](#gods-eye-view)
- [Recovery and adaptive planning](#silent-startup-and-recovery)
- [Integrations and toolkits](#integrations-and-toolkits)
- [Everyday runtime questions](#everyday-runtime-questions)
- [Autonomous toolkit use](#autonomous-toolkit-use)
- [Agent runtime and project research](#agent-runtime-and-project-research)
- [Architecture and project layout](#architecture-and-project-layout)
- [Configuration and relocation](#configuration-and-relocation)
- [Troubleshooting](#troubleshooting)
- [Verification](#verification-commands)
- [Current validation and update history](#current-validation-and-update-history)
- [Documentation maintenance and attribution](#documentation-maintenance-and-attribution)

## Capabilities at a glance

| Area | Current behavior |
| --- | --- |
| Voice input | English Whisper on CUDA, wake gating, Silero VAD, overlapping transcription, write commands, push-to-write, and cancellation. |
| Interface | Compact Dynamic Island, smooth state transitions, temporary reply cards, conversation/input controls, and settings on demand. |
| Questions and screen understanding | Direct local greetings/time/date, bounded live weather lookup, local Qwen for broader answers, optional web research, and local screen vision. |
| Desktop and browser | App/site launching, searches, exposed control selection, exact text-field filling, scrolling, supported shortcuts, menus, and dialogs. |
| Files and projects | Scoped file creation/editing, approved deletion, catalog lookup, project discovery, recent-project memory, and Explorer context. |
| Coding | Related-source context, bounded multi-file work, exact replacements, syntax checks, original-byte backups, diffs, atomic per-file writes, readback, verified failure recall, related examples, and learned missing-import checks. |
| Task execution | One observed next action for general desktop planning, overlapping prompt preparation, two transient frames, checked repeat navigation, shared tool registry, independent decisions and verification. |
| Memory | Local Obsidian vault with dated Jarvis interactions and foreground-window intervals, plus durable checkpoints, task summaries, and UI suggestions. |
| Speech output | Natural local Kokoro male English voice (pauses, breaths, pace and emotion) and Piper Hindi voice; one continuous stream with no length limit, answers spoken while written, instant interruption without reloading, and recognition mute during replies. |
| Media and globe | Spotify session controls and on-demand God's Eye View browser console. |
| Tools | 70 registered operations: 16 core, 4 DOM browser tools, 37 earlier toolkit adapters and 13 agent/MCP tools; configuration and runtime approval gates apply. |
| Agent runtime | Hierarchical repository guidance, explicit skills, deferred tools, source maps, Git observations, read batches, events/deny hooks, approved MCP stdio, and headless read-only sessions/research agents. |
| Recovery | Hidden single-instance supervisor, worker/service health checks, startup snapshots, bounded retries, and explicit-stop handling. |
| Anticipation | Separate idle preparation, evidence-bound browser/editor suggestions, scoped research authorization, local feedback, expiring artifacts and Prepared review cards. |

Local models do not make every task reliable. Custom/elevated apps may not expose usable controls; ambiguous targets require clarification. External writes and deletion use the applicable approval flow, and uncertain effects are never automatically replayed.

### Task questions and option replies

A plain file request such as **“open folder Downloads, create a file called JarvisTest .txt there and write hello kunal in it”** uses an exact file plan, preserves the filename/content, and resolves Downloads before launching or writing. It does not require selecting an Explorer folder or enter code generation just because the request mentions a folder. Full existing destination paths can be resolved without a catalog refresh.

When an essential detail is missing, Jarvis displays and speaks a task question, retains the original goal, and waits for an answer for up to three minutes. For a missing destination, reply **“Downloads”** or a full folder path. A short answer continues the paused task rather than becoming a general question; a new explicit command/question replaces it. Stop/cancel clears the question. Verified progress is retained, and an answer cannot replay an action whose result is uncertain.

For an offered file/app, project or UI list, reply **“one,” “the second one,” “option two,”** or the exact displayed name. UI selections still validate the current window and controls. File/app/UI lists expire after 45 seconds; project lists and task questions after three minutes. Invalid numbers preserve the offered choices; expired replies ask you to repeat the request for a fresh list. These flows do not grant deletion, command or account-write approval.

## Hardware and current models

On this PC (Ryzen 7 5800H, 32 GB RAM, RTX 3050 Laptop with 4 GB VRAM), the current configuration uses **Qwen3.5 9B** for planning, decisions, answers, screen vision and **native Jarvis project coding**, and the pinned English **Laya** checkpoint for control ranking. Primary/native Ollama inference uses priority-managed partial GPU offload with speech reservation; the optional legacy local Codex alias uses nine GPU layers. Small helpers and Laya use CPU. Model-backed tasks can still have substantial latency. Whisper **medium.en** uses CUDA `int8_float16`. Kokoro Heart supplies English speech; Piper supplies Hindi speech. Laya's candidate suggestion still needs independent Qwen agreement for ambiguous controls. [GPU policy and limits](docs/gpu-priority.md), [native coding](docs/native-coding.md).

The 2026-09-27 comparison found all three installed vision candidates passed two synthetic field-verification checks each; that limited evidence does not justify switching the stack. Very large models in the supplied screenshots exceed practical local memory; smaller 7–14B alternatives can fit RAM in isolation but need end-to-end evaluation before replacement. [Hardware, model sizes, timings, sources and limitations](docs/MODEL_AUDIT.md), [raw comparison results](artifacts/reports/hardware-model-comparison.json). No model configuration changed.

## Agent runtime and project research

Jarvis now has **74 registered operations**: 16 core tools, 4 DOM browser tools,
37 existing toolkit adapters, 12 agent/MCP operations and 5 REA reverse-engineering
tools. Coding tasks read applicable `AGENTS.md`,
explicitly selected `$name` skills and a bounded repository symbol map. Local
plugin bundles can contribute declarative skills. Planning uses deferred toolkit
discovery (`agent_runtime.deferred_tools: true`) with `tool_search`; configured
tools are discoverable without exposing the whole catalog on every request.

New tools inspect source maps and Git status/log/diffs, read repository guidance
and skills, and batch up to four independent local reads. Metadata events and
optional deny hooks record/control tool execution. Trusted stdio MCP servers
require explicit configuration, exact allowlists and visible approval for each
server start/call. These path checks and policies are application controls, not
an OS sandbox.

The headless read-only agent supports resumable/forked JSONL sessions and up to
three separate research agents. From the app directory, run
`python -m jarvis.agent_cli --project . --goal "Map this project"`; Ollama must
already be running. `python -m scripts.verification.verify_agent_runtime` checks a fixture without a
model, and `--live` requests a temporary-project local-model check.

[Setup, usage, MCP/policy examples, research coverage and limits](docs/codex-runtime-integration.md).
No new Python dependencies or UI changes were introduced. Arbitrary JavaScript,
an OS sandbox, write-capable subagents, remote execution and Codex protocol/model
parity remain outside the implemented scope.

## Unified task tools

### Desktop actions

Tasks can fill named accessible text fields, scroll an accessible container one page, press supported shortcuts, expand menus/dropdowns, and choose buttons in active modal dialogs. Each action checks the destination before execution and is followed by observation and verification. Examples:

- `fill Search field with robot tutorials`
- `scroll down`
- `press control plus f`
- `open File menu and select Save as`
- `select Cancel in the dialog`

Text entry replaces a field's value without submitting it. Password fields and read-only fields are excluded. Supported shortcuts include Tab, Shift+Tab, Escape, Ctrl+A/F/L/S/Shift+S/C/V/Z/Y, Alt+Left/Right/F/E, arrow keys, Home/End, PageUp/PageDown, and F5. Use named buttons for confirmation and submission. File deletion continues through the file tool's approval flow. Custom interfaces that do not expose UI Automation patterns may still need manual interaction.

The preferred local models are Qwen3.5-4B for planning/decisions and Qwen3-VL-4B for screen interpretation. These are practical local choices for this PC, not a claim of universal benchmark leadership. If a preferred model is missing, the brain can use installed Qwen3-4B/Qwen2.5-3B for text or Qwen3-VL-2B for vision. Planning logs identify the fallback. Once the preferred model is installed, subsequent requests automatically use it. Set `brain.allow_model_fallback` to false to require configured models exactly. Run `scripts/verification/verify_desktop_planner.py` with `.venv/Scripts/python.exe` to check live model planning and independent field selection without executing desktop actions. Add `--vision-only` to check the vision model on a synthetic form image.

The autonomous planner receives one shared tool catalog from `jarvis/tools.py`. The same catalog defines its action schema and routes execution to file operations, terminal commands, browser actions, or desktop controls. Direct file work uses file tools; website navigation uses browser tools; visible button selection uses a freshly checked desktop control. Terminal execution and file deletion retain visible user approval. Tool routes appear in the activity log, and dispatch evidence is followed by the existing observation and verification loop before another action runs. Existing direct voice commands remain available.

Firecrawl documentation was used to review browser tool boundaries. This local registry uses Jarvis's existing browser and desktop adapters; the Codex Firecrawl connector is not automatically a credential or browser session available to the Jarvis process.

## Obsidian memory

Jarvis writes to the existing Obsidian vault at `D:\Phython Project\Jarvis_Memory\Jarvis_Mem` while the app runs. `Jarvis Brain.md` explains the notes, and `Daily/YYYY-MM-DD.md` contains timestamped short summaries of Jarvis requests, answers, outcomes, and foreground-window intervals. The vault is outside this Git repository. Obsidian is installed at `D:\OBSIDIAN\Obsidian.exe` and is registered as the `obsidian` app in `config/config.json`, so Jarvis can open it by name. The earlier `.jarvis-runtime/obsidian-vault/` was not deleted; new notes go to the selected vault. Set `memory.enabled` to `false` in `config/config.json` to stop new notes, or change `memory.vault` to another local vault. Restart Jarvis after changing these settings.

A user-provided personal profile is stored as `Kunal Vaghani.md` inside the configured vault and linked from `Jarvis Brain.md`. Jarvis reads it for short personalized greetings and supplies it as reference context to local Qwen questions; the model is instructed to use details only when relevant. Historical daily observations are retrieved for matching activity questions. Update the note in Obsidian when location, goals, or family details change; age is calculated from the recorded birth date when asked. The profile contents are outside Git and are not reproduced in this README. Model answers can still be wrong, so current PC facts need fresh checks.

Historical behavior before the 2026-10-14 generated-conversation upgrade: on normal startup Jarvis said “Good morning/afternoon/evening, Kunal sir,” followed by current weather and time in the detected city when a live UTC offset is available; otherwise it says the local PC time. It skips that spoken greeting on an automatic recovery restart. Say or type **“hello,” “how are you,” “time,” “date,”** or **“weather”** for direct answers that bypass Ollama. Current weather uses an approximate public IP location from [ipapi](https://ipapi.co/) and [Open-Meteo](https://open-meteo.com/en/docs) current conditions. If IP location is unavailable, it tries the city in the Obsidian profile (or `weather.fallback_city`); if weather cannot be fetched, Jarvis says so instead of inventing conditions. An IP or VPN can place you in the wrong city. `weather.ip_location: false` disables the IP lookup and uses the saved city. The weather lookup sends your public IP to ipapi and coordinates/city lookup to Open-Meteo; no microphone audio or profile text is sent. Successful current weather is cached for ten minutes and failed lookups for one minute. A cold weather lookup can exceed four seconds or fail; local model answers, speech recognition and voice playback have variable latency. The 2–4 second target applies best to the direct local replies, not every question.

Obsidian Graph view shows links between notes, not whether a background connection is running. `Jarvis Brain.md` now links each `Daily/` note and each daily note links back; new daily notes get these links automatically. The Obsidian window alone does not record PC activity: Jarvis must be running for new observations to be written.

## Everyday runtime questions

The supplied `Jarvis_Everyday_Question_Bank.zip` has 147 intents and 672 sample phrases. Jarvis uses its examples as a coverage guide; it does not load the zip as a table of fixed live answers. The direct question route calculates from the current clock, Obsidian profile, input numbers, random generator or PC telemetry, and fetches short-lived external data when needed. Examples: **“What date is 30 days from now?”**, **“How old am I?”**, **“What is 18 percent of 750?”**, **“Convert 5 kilometers to miles,”** **“How much RAM is free?”**, and **“Flip a coin.”** CPU, RAM, battery and disk readings use `psutil`; GPU temperature uses a bounded `nvidia-smi` query when available. Unsupported readings are reported as unavailable.

For **“Weather tomorrow,” “Will it rain today?”, “What is the humidity?”, “What is the UV index?”, “When is sunrise today?”** and related short questions, Jarvis reads [Open-Meteo forecast data](https://open-meteo.com/en/docs). Its AQI answer uses the [Open-Meteo air quality API and CAMS model](https://open-meteo.com/en/docs/air-quality-api), so it is an estimate. “What time is it in London?” geocodes the named city, reads its current UTC offset and combines that offset with the PC clock; place names can be ambiguous. Currency conversions use [Frankfurter's latest available reference rate](https://frankfurter.dev/) and name the rate date. These services receive the requested city or currency pair; the profile note and microphone audio stay local. Network calls have short timeouts, current weather is cached for ten minutes, and currency rates for one hour. If a source is unreachable, Jarvis says it cannot verify the value.

The bank also includes actions and private/live data that need separate integrations: calendar events, email, bank balances, smart-home devices, calls, camera input, transit and similar requests. The current direct route does not claim those data or execute those actions. Broader questions continue through local Qwen and optional web search. A **five-second answer for every bank example is not guaranteed**: ASR, speech playback, model generation, cold caches, network delays, unavailable integrations and multi-step actions vary. Fixed Q/A records from the zip were not installed as answers to changing values.

Ask questions such as **“What did I work on in Atlas yesterday?”** or **“Which app was open when I asked about the project?”** Jarvis retrieves up to eight relevant observations from the last 30 daily notes and passes them to its local answer model. For PC paths it also uses the existing fresh filesystem metadata. Answers should name the observation date and say when the notes cannot establish a fact. Window titles and time spent in the foreground are observations only: Jarvis does not record every click, keystroke, page body, private file content, or activity while it is closed. It redacts notes containing obvious credential words, but window titles and questions may still be sensitive; keep the vault local and review it before syncing or sharing.

## Name correction

App names match installed candidates using aliases, spelling edits, swapped letters, and close spoken forms. Examples include `open chrmoe`, `open spoitfy`, and `open kalkulator`. Known website names such as `youtub` resolve to their registered URLs. Button selection compares the requested words with visible enabled control labels, including labels with extra app/site text: `select svae`, `select setings`, or `select contnue`. Jarvis logs the interpreted name. Similar candidates remain numbered choices; unrelated gibberish has no automatic target. Destructive button names are excluded from typo inference.

## Start

If installation is interrupted, double-click **launchers/Resume Whisper Setup.cmd** when the connection is stable. It installs the missing packages, resumes the model download, and runs a synthetic-speech GPU check before reporting success.

Requires Windows 10/11, Python 3.11 (the main `.venv` runs 3.11.9 since 2026-10-30; 3.10 still works), and an NVIDIA CUDA GPU with an up-to-date driver. From this folder run:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts/setup/setup.ps1
```

Install Ollama before running **launchers/Setup Jarvis Brain.cmd** for local questions and screen-aware planning. That setup creates the separate brain environment, installs CPU inference dependencies, downloads the configured planning/vision and Laya models, and verifies them. A fresh installation needs internet access for these downloads. The optional God's Eye console also needs Node 24.14+ and `npm ci` in `integrations/gods-eye-view-src/gods-eye-view-main`.

Then close any older Jarvis window and double-click **Start Jarvis.cmd**. Click the top-edge notch to open its glass composer; use **Features** inside the island for settings and other views. Choose your microphone and click **Start listening** if listening is off. Click the header or use **Escape** to collapse the notch; right-click the launcher for quick controls and Quit. Use Start listening to toggle the microphone; Escape hides the panel, while **Quit Jarvis** actually stops supervision. Windows capture exclusion keeps the single island window out of supported screenshots. Initial setup downloads CUDA libraries and the ~1.53 GB English Whisper model. Core inference subsequently works offline; web research and online services require connectivity. The app verifies CUDA by running inference before starting capture and displays the actual device and precision. It does not silently fall back to CPU. Allow microphone access for desktop apps in Windows Settings if needed.

The input meter should move when you talk. Choose **Microphone Array (Realtek)** to try the laptop microphone, or your headset explicitly, rather than relying on the Windows default. The selection is saved to `config/config.json`.

Clicking **Start listening** also wakes Jarvis once microphone capture is ready. Wait for **Awake**, then say **“open notepad”** directly; “Jarvis open notepad” also works. After “go to sleep” or 90 seconds of inactivity, say “Jarvis” again. Recognized speech ignored while asleep is explained in the action log. **Microphone off** means you must click Start listening before speaking.

## Whisper settings

`config/config.json` contains the model path and `whisper` options:

- `device: "cuda"`, `compute_type: "int8_float16"`: GPU inference with quantized weights.
- `partial_interval_seconds: 1.0`: request a new partial transcription about once per second. Actual update delay also depends on GPU decoding time.
- `silence_seconds: 0.8`: finalize after detected speech ends. This does not pause microphone capture.
- `vad_threshold: 0.45`: Silero speech detection threshold. Lower values accept quieter speech but more background noise.
- `language: "en"`: transcribe speech as English without language detection. The English-only `medium.en` model is downloaded by `scripts/setup/setup.ps1`. Since 2026-11-24 the default is `language: "auto"` with the multilingual `large-v3-turbo` model (English, Hindi, Hinglish); see Continuous voice conversation above to switch back.

The installed `models/faster-whisper-small.en` is a smaller, faster English-only fallback. To use it, set `whisper.model` to `small.en`, remove `whisper.repo`, and set `model_path` to `models/faster-whisper-small.en`. Medium.en decoded the included synthetic command in about 0.67 seconds and recognized `notes.txt` directly. Live accuracy depends on the selected microphone, accent, background noise, and phrasing.

Whisper is not a native streaming recognizer. This app continuously captures audio in one worker and decodes rolling hypotheses in another. Silero voice activity detection avoids feeding silence into Whisper. Long speech rolls through overlapping 20-second windows; timestamped words retain the earlier transcript. Pending partial snapshots are replaced by newer ones so they cannot build an ever-growing inference backlog. Completed utterances retain their order. CUDA DLL discovery is scoped to the process; no system PATH or driver changes are made.

## Talk while it works

- “Hey Jarvis open notepad and write a short list of ideas for today” — the local model writes it into Notepad
- “Open notepad and write exactly my name is Kunal” — typed word for word; “type exactly” also works
- Hold **Left Ctrl + Left Alt** and speak to type everything you say at the cursor; let go to stop
- “Create a file called ideas dot txt containing buy milk”
- “Rename file ideas dot txt to shopping dot txt”
- “Delete file shopping dot txt”
- “Jarvis open calculator then open paint”
- “Go to sleep” or “goodbye” returns to wake-word listening; queued tasks keep running. “Stop all tasks” cancels them.

Say **then**, **and then**, or **next command** between tasks to execute completed clauses without ending your speech. Without a separator, a command waits for the speech recognizer's natural endpoint. Commands before a spoken separator can already have run, so later corrections cannot undo them.

There was no dictation mode as of 2026-10-10. Since 2026-10-11, "start dictation" starts hands-free writing until "stop writing" (see [screen pre-awareness](docs/screen-awareness.md)). After an app-opening command, **and write** / **and type** write into that app, including when recognition splits the sentence into separate segments; a “then” inside a write command is part of the text. See [writing by voice and push-to-write](docs/push-to-write.md).

Deletion and renaming wait for a finalized speech segment, even when “then” is spoken; subsequent tasks stay behind them. Each deletion now needs a separate approval dialog showing the exact file path. Approved files go to the Windows Recycle Bin. With `wake_timeout_seconds: 0` (the default since 2026-11-24) Jarvis stays in conversation until you say go to sleep; a positive value returns to wake-word mode after that many quiet seconds. The microphone remains active for wake detection until you click Stop listening, Stop all tasks, or close the window. No background Windows service or startup registration is installed.

## Desktop and files

### Screen-aware autonomous tasks

**Setup:** double-click **launchers/Setup Jarvis Brain.cmd**. It creates `.venv-brain` separately from Whisper, installs CPU PyTorch and Laya, downloads the pinned English Laya checkpoint plus the Ollama models configured in `config/config.json`, and runs synthetic-screen inference checks. Interrupted model downloads can resume by rerunning setup. The feature is not ready until setup and verification finish successfully; existing direct commands continue working while models are missing.

After setup, restart Jarvis. Say **“Jarvis task open YouTube in Chrome”** or type the goal in the bottom box and click **Do task**. Pressing **Enter** routes instructions and questions the same way as speech. Compound instructions such as **“open YouTube and search for how to make robot and play first video”** stay together as a task. This YouTube workflow opens the search directly, observes the results, and selects the requested visible video in screen order. Explicit configured app launches in screen aware tasks run before model planning of the remaining steps. Previously unrecognized finalized commands also go to the planner; known direct commands retain their faster path. **Ask Jarvis** continues to answer questions without desktop actions.

The roles are:

- **Qwen3.5 9B planner:** produces the next supported steps from the currently visible screen.
- **Laya selector:** compares up to eight shortlisted visible control labels plus “none.” Its scores are advisory, not authorization or a guarantee of accuracy.
- **Qwen3.5 9B decision checker:** checks each step against your goal and selects a candidate when needed. A unique exact control name skips Laya's comparison; ambiguous choices require both models to agree. A final check considers the whole goal.
- **Qwen3.5 9B screen reader:** captures the active destination window after every action, checks whether the expected result is visible, and describes the landed screen to the planner. Jarvis then plans its next action from that screen, keeping a short record of completed actions so it does not repeat them.

Brain and question inference use the local CPU configuration; Whisper keeps the GPU. Laya stays loaded in a separate process between tasks. The automatic loop supports opening apps/files/folders, websites, browser and music searches, exposed UI controls, exact text-field filling, scrolling, supported shortcuts, menus/dialogs, creating a new file with spoken content in a named folder, and requesting an app window to close. It cannot activate controls that the app does not expose to Windows UI Automation; text entry and shortcuts must pass the supported tool's destination checks. A new instruction or **Stop all tasks** interrupts the plan.

Examples: **“Jarvis play jazz on YouTube”**, **“Jarvis play my playlist on Spotify”**, **“Jarvis open playlist Focus on Spotify”**, **“Jarvis pause Spotify”**, **“Jarvis resume Spotify”**, **“Jarvis next song on Spotify”**, **“Jarvis previous song on Spotify”**, **“Jarvis shuffle on”**, **“Jarvis repeat one”**, **“Jarvis skip 30 seconds on Spotify”**, **“Jarvis rewind 15 seconds on Spotify”**, **“Jarvis set Spotify volume to 50 percent”**, **“Jarvis mute Spotify”**, and **“Jarvis what's playing on Spotify.”** Spotify search opens the installed Spotify app. Searching alone does not start playback; Jarvis must select a result and verify the playing state. Playback controls use Spotify's Windows media session, and volume controls use Spotify's own audio session; neither targets another app's music. Spotify may require its own login or account permissions. Closing sends the normal window close request, so an app can present a Save prompt. File creation never overwrites an existing file; the spoken folder must be identified unambiguously in the catalog, or you can say **“this folder”** with File Explorer selected.

For projects on D:, say **“Jarvis open project folder”** to open the first available configured project root (currently `D:\Kunals GitHub Repo`), **“Jarvis which project was I using”** to hear the last project Jarvis opened (or the most recently active folder it found), or **“Jarvis open my pending project”** for a numbered list of recent project folders. Say **“option two”** or the project name while the list is open. Jarvis then opens that project in File Explorer and Codex, and opens YouTube in Chrome. It remembers projects it opens in `project_memory.json`. Recent file activity is only a clue; Jarvis cannot determine whether work is actually pending. Change `project_roots` in `config/config.json` to scan other project parent folders.

Only current, revalidated controls can be activated. Invalid plans, ambiguous choices, changed targets, and unverified results stop the loop or enter the bounded recovery path when failure is known to precede execution; uncertain clicks are never replayed. Tasks default to a 20-action budget (`brain.max_task_actions`, configurable from 1–40). The planner can edit a named UTF-8 text file, or request deletion of one named file in a named folder. Deletion waits for your approval. It can propose a command only when your task asks for command execution; Jarvis displays that command for separate approval before running it. Generic desktop payment/upload/permission actions are unsupported. Configured toolkit adapters separately support selected account sends and remote writes with destination/content approval; see the toolkit guide. Screenshots and labels remain local and are treated as untrusted input. Model verification is fallible; a successful check is not a guarantee that every task succeeded.

For model-planned desktop actions, Jarvis fetches fresh accessibility evidence and normally uses a new screenshot with screen awareness enabled. Exact field readback and file/process evidence can bypass redundant visual inference; direct supported workflows use fresh DOM/accessibility/Windows media checks. See the [automation upgrade](docs/automation-upgrade.md). Toolkit operations instead verify their returned data or service acknowledgement and supply the verified result to planning. It waits briefly for a window or control change; if the first visual check catches a loading page, it observes once more. It never repeats the action while waiting. The next step is planned only after the result is verified. Coding tasks similarly read back every created folder, draft, and edited file before moving to the next write. The local task journal records the observation checkpoint.

Run `.\.venv\Scripts\python.exe -m scripts.verification.verify_brain` to test all three models against synthetic screens without desktop actions. `--selector-only` checks Laya alone. `.jarvis-runtime/logs/brain-worker.log` contains local runtime diagnostics. The model choices are configurable under `brain` in `config/config.json`.

Run `.\.venv\Scripts\python.exe -m scripts.verification.verify_scenarios` for 13 varied synthetic requests, including a real create-and-read check in an isolated temporary folder. `artifacts/reports/scenario_results.json` records every plan and pass/fail result. Rerun **launchers/Setup Jarvis Brain.cmd** if a configured model is missing.

Sources: [Laya model and limitations](https://huggingface.co/convaiinnovations/laya), [Qwen3.5](https://ollama.com/library/qwen3.5). Laya's published model card explicitly warns about zero-shot errors and uncalibrated confidence; the desktop workflow has not been fine-tuned or calibrated on your usage.

### General questions and internet knowledge

Restart Jarvis after updating. Click the island and **Start listening**, then ask **“Jarvis why is the sky blue?”**, **“explain photosynthesis”**, or **“search the internet for today's technology news”**. Use **“ask …”** for anything that does not begin with a question word. You can also type a question in the panel and click **Ask**; the right-click menu’s **Preview typed command** remains a preview only.

Answers appear in the transcript log, with a short preview above it, and are spoken aloud. **Speak answers** toggles playback; **Stop voice** interrupts it. English uses a local Kokoro male voice blend (`am_michael` + `am_fenrir`) with natural pauses and breathing; Hindi uses the local Piper Rohan voice. Both are installed by `scripts/setup/setup.ps1`. Kokoro stays warm between replies and plays one continuous stream, starting before the whole reply is synthesized ([details](docs/natural-male-voice.md)). These are assistant-style voices, not an imitation of an actor's voice. The **Answer language** control selects Auto, English, or Hindi. Auto responds in Hindi to Hindi or Hinglish questions and English to English questions. You can type or say questions such as “mujhe batao gravity kya hai” or “पानी क्यों उबलता है”. Hindi answers use Devanagari for accurate Hindi speech. Source URLs stay in the transcript rather than being read aloud. Voice synthesis runs locally. Microphone capture now continues during speech. Say **“Jarvis …”** to interrupt a reply and issue a command; captured playback references reject matching self-echo. This is text-based filtering, not acoustic echo cancellation. **Stop voice** remains available. Questions run in a separate process and queue and no longer supersede a running coding/automation task; voice, questions and the action worker can operate concurrently. **Stop all tasks** cancels pending questions and speech. The last three question/answer pairs stay in session memory for follow-ups; say **“forget conversation”** to clear that short session history. When Obsidian memory is enabled, short question and answer notes remain in its local vault.

The local Ollama model **qwen3.5:9b** provides answers. Jarvis starts the installed Ollama server if necessary. The supervised model-recovery path can restore missing declared models in the background; partial downloads are retained for bounded later attempts. The standard Ollama chat template is used. The enabled `gpu_scheduler` controls actual GPU allocation; set `gpu_scheduler.primary_layers: 0` for CPU primary inference. `knowledge.num_gpu` remains the scheduler-disabled fallback. Responses can take several seconds, especially with model loading or long context. [Current GPU settings](docs/gpu-priority.md) and [earlier measured voice latency](docs/production-validation.md).

### Jarvis command prompt and file edits

Right-click the island and choose **Command prompt**, or say **“Jarvis open Jarvis command prompt.”** Enter a Windows command and press **Run**. Jarvis shows the exact command in an approval dialog first, runs it from `JarvisFiles`, and displays its output and exit code. Commands time out after 60 seconds. A command can change or delete files, so review the entire command before approving it. You can also say **“Jarvis run command dir”** or ask a task to run a command.

### Coding in a named project

Jarvis writes the current task and its checkpoints to local `.jarvis-runtime/state/task_state.json`. The record includes the goal, selected project, stages, action targets, window titles, and verification summaries; it does not store screenshots or generated file contents. A crash or restart marks an unfinished task as interrupted. Repeating the same unfinished request gives the planner that history alongside a fresh screen observation, so it can identify what remains. The record never replays old clicks or commands automatically. Only the latest 20 previous tasks and 30 checkpoints per task are retained. Remove `.jarvis-runtime/state/task_state.json` while Jarvis is closed if you want to clear this local history.

The configured default is **native Jarvis with local Qwen3.5 9B**, using declared file/check contracts, guarded source tools, fixed test assertions and runtime verification. All native workloads use LocalGithub's local Git layer before combined checks and promotion. See the [current native coding workflow](docs/native-coding.md). The [legacy Codex adapter](docs/codex-code-local.md) and [historical workload guide](docs/codex-workloads.md) remain available. The following draft/replacement behavior describes the optional `brain.coding_backend: "direct-qwen"` route.

Say **“Jarvis code in project Demo: add a greeting function”** or **“Jarvis fix the greeting in project Demo.”** Jarvis finds the named project in `project_roots`, inspects a bounded source file list, plans changes to up to three files, reads those files together for context, and generates complete replacements with the local `brain.coder` model (`qwen3.5:9b`). It validates Python and JSON syntax, checks for changed files and unexpectedly truncated output, then writes each file. It cannot delete project files through this coding mode. Check the changed files and run the project's tests yourself; syntax checks alone cannot establish that generated code works. Say **“Jarvis open project Demo”** or **“Jarvis list projects”** to find the project name. Run `python -m scripts.verification.verify_coder` for a synthetic, no-write model check.

With the destination folder open in File Explorer, say **“Jarvis modify kunal.py to add a UI”** or **“Jarvis create a tools folder and a Python script.”** You do not need to say the folder name: Jarvis uses the open Explorer folder, reports its source files, and reads the existing file before editing it. If an edit names a file that is missing or appears in multiple subfolders, Jarvis reports the available paths instead of creating a different file. Jarvis can plan up to three new folders and three files inside that folder. It creates folders and draft files first, then generates or edits source. A failed generation leaves a recognizable draft that can be resumed. Existing files are changed only after the generated replacement passes validation. It will not delete files as part of a coding plan. Run `python -m scripts.verification.verify_coder --workflow-smoke` to test folder creation, script creation, and a follow-up script edit in a temporary folder.

For a new standalone Python file, open its destination in File Explorer and say **“Jarvis create a Python file with calculator code in it.”** Jarvis uses the selected folder and chooses `calculator.py` from the stated purpose. It first creates a visible draft, writes the code into that file, then checks the result. For a basic calculator it runs arithmetic and division-by-zero checks. For other Python requests it generates code with the local model and checks syntax; a failed generation leaves a draft that Jarvis can resume on the next attempt. It does not overwrite an existing user file. You can name the file explicitly as well.
**“Jarvis create Python code for calculator in TestCodes project folder”** also works when the selected Explorer folder is `TestCodes`; Jarvis checks the spoken folder name against the selected folder before writing. Restart Jarvis after installing code updates so its running process loads the new behavior.

For a direct text edit in `JarvisFiles`, say **“Jarvis modify file notes dot txt replace old with new.”** This changes one exact match and stops if the old text appears zero or multiple times. Say **“Jarvis overwrite file notes dot txt with content new text”** to replace the complete file. For a task in another folder, name the folder and file; Jarvis will not infer an unnamed destination. **“Jarvis delete file notes dot txt”** asks for approval of that exact path before moving it to the Recycle Bin.

### Questions about your screen

Open the app you want Jarvis to inspect, then ask **“What is on my screen?”**, **“What does this error mean?”**, or **“Screen pe kya dikh raha hai?”**. You can also click the island, type a question, and press **Ask screen**. Jarvis briefly hides both the controls and island, captures the last active external window, then restores the launcher. It reads visible text with local OCR and sends the screenshot to the local **qwen3.5:9b** vision model. The screenshot stays in memory and is not sent to a web search service or saved to disk. The window title appears in the action log so you can see which app it read.

Screen answers describe one frame at question time. They can read visible text and describe images, but cannot reliably infer motion, hidden content, or what happened earlier. Screen content is treated as untrusted input and cannot trigger desktop actions. Run **launchers/Setup Jarvis Brain.cmd** if the vision model is missing; it downloads the model configured in `knowledge.screen_model`.

Explicit searches and questions about current information use public web search; otherwise the local model decides whether it needs web verification. This uncertainty decision is imperfect. Say **“search the internet for …”** to force a check. Search sends the question (up to 500 characters) to the search providers; audio, the PC catalog, button memory, and conversation history are not uploaded. Answers use search snippets and list their source URLs, rather than claiming full-page research. Offline/search failures are shown clearly. Set `knowledge.internet` to `false` for offline-only use, or `knowledge.enabled` to `false` to disable question answering. The LLM and web results cannot issue desktop actions.

Implementation references: [Ollama chat API](https://docs.ollama.com/api/chat), [raw generation API](https://docs.ollama.com/api/generate), [DDGS search library](https://pypi.org/project/ddgs/).

### Remembered button choices

Jarvis saves successful selections made **through Jarvis** in local `.jarvis-runtime/state/ui_memory.json`, scoped to the app executable and window title. It does not monitor manual mouse clicks. While awake and listening, it checks periodically for a remembered, currently available option when you return to a screen. It shows **“Use it again? Say yes or no.”** Answer **“yes”** to select it, or **“no”** to see alternatives and then say **“select option two”** or **“select [name]”**. Suggestions appear on screen; they are not spoken aloud.

Say **“suggest a button”** to request a suggestion immediately, or **“forget button memory”** to erase the saved choices. Suggestions expire after 45 seconds; changed windows/controls invalidate approval. Learning only occurs after a successful activation, and Jarvis never automatically activates a remembered choice without your answer.

### Select buttons and options by voice

Common phrasing is accepted: **“button list”**, **“choose Person 1”**, **“open Person1 profile”**, **“pause video”**, and **“close”**. Spacing and profile numbers are normalized; a profile's Open button takes priority over its More actions menu. Close buttons can belong to several tabs/windows, so Jarvis lists numbered choices with parent labels where available. “Pause” does not toggle a player that already exposes Play.

### Common names and browser commands

Try **“open YouTube in Chrome”**, **“open Chrome and search MyHuna”**, **“search my hood on Chrome”**, **“open D drive”**, **“open VS Code”**, or **“open my budget”**. Browser searches open Google results in the requested installed browser; **“search the internet for …”** still requests a researched answer. Follow-up questions can begin with **“but why…”** or **“so how…”**.

App matching accepts common aliases, spacing differences, partial names, and close spelling matches. File opening accepts words from longer indexed names, in any order, without requiring an extension. Multiple matches produce a numbered list: say **“select option two”** within 45 seconds. Very broad file searches ask for more detail. This matching uses real catalog entries and exposed controls; it does not infer arbitrary targets or repair every speech-recognition error. Rename and deletion still require explicit filenames.

- **“Click Save”** or **“click the Save button”**
- **“Select comedy with cartoons”** (for a visible tab, button, link, or list option with that label)
- **“Open chrome and select comedy with cartoons”**
- **“List buttons”**, then **“select option two”**
- **“Select second video”** on a YouTube results window, or **“select third result”** for a visible result. Jarvis counts matching controls in their visible screen order.
- **“Select this option”** while pointing at an exposed option, or after Jarvis has shown numbered choices. If several options still fit, Jarvis asks which one you mean.
- **“Select svae”** can match a visible **Save** control. Close spellings are accepted only when the visible choice is clear; ties produce a numbered list.
- **“Click File”**, then name an item in the opened menu

Jarvis uses Windows UI Automation names, not guessed screen coordinates. Keep the destination app in front; if Jarvis itself is in front, it can use the last window it targeted. Controls must be visible, enabled, and exposed by the app's accessibility interface. Hidden dropdown items require opening the dropdown first. Custom canvases and some browser controls may not expose names; the action log explains when no match is available.

Exact labels win over longer labels. Multiple matches produce numbered choices in the action log. Choices expire after 45 seconds and are invalidated when the window or available controls change. Clicking waits for finalized speech. UI calls run in an isolated worker with cancellation and a timeout so a stuck app cannot block microphone capture.
Ordinal and pointer-based choices rely on visible accessibility controls. Jarvis avoids destructive controls in inferred selections; name a control explicitly when that is your intent. If a video page does not expose usable video links, Jarvis asks you to choose another way.

### PC catalog

`config/config.json` now contains discovered Windows applications, Start Menu shortcuts, executable registrations, and named folders. `.jarvis-runtime/state/file_catalog.json` contains file and folder paths from the PC scan; `.jarvis-runtime/state/file_catalog.sqlite3` accelerates lookups without loading millions of aliases into memory. `.jarvis-runtime/backups/config.before-pc-scan.json` preserves the configuration from before the first scan. `.jarvis-runtime/state/scan_report.json` records counts, exclusions, and inaccessible paths.

Examples: **“open chrome”**, **“open blender”**, **“open visual studio code”**, **“open folder downloads”**, **“open file filename dot pdf”**. If names are duplicated, choose a numbered candidate, say the parent folder followed by the filename, or add a unique name under `files` in `config/config.json`, mapping it to the full path.

Double-click **launchers/Refresh PC Catalog.cmd** after installing apps or moving files, then restart Jarvis. The scan reads names and paths, not document contents. It skips Windows internals, AppData, ProgramData, dependency/cache folders, and reparse points/junctions, and records permission-denied locations. It does not claim to index every protected or cached file. Direct file creation, rename, edit, and deletion use `files_root`; a multi-step task can create, edit, or request deletion of a single file in a named folder. Deletion always opens an approval dialog. File edits require UTF-8 text and either one exact snippet to replace or an explicit full overwrite.

Some packaged apps launch through Windows shell IDs. For those apps, click the text field and say “write … here”; their actual destination process cannot reliably be inferred from the launcher.

Notepad, Calculator, Paint, and File Explorer are configured. Add apps as executable argument arrays in `config/config.json`, for example `"my editor": ["C:\\Path\\Editor.exe"]`. Commands never become shell scripts.

Click the app's text field before saying “Jarvis write … here”, or name the app (“write … in Notepad”). Typing is bound to that window and stops if focus changes; nothing more is typed after an error. Moving the pointer to a screen corner triggers the typing fail-safe. Some elevated or custom apps reject simulated typing.

Each write command targets the window you were in when you asked, except when it follows an app-open command or names an app: then it writes into that app. Push-to-write follows the cursor phrase by phrase.

File operations are restricted to the configured `files_root` (default `JarvisFiles`). They target single filenames, never folders. “Dot txt” becomes `.txt`; a missing extension defaults to `.txt`. Creation and rename never overwrite existing files. To choose another folder, edit `files_root` in `config/config.json`. Voice cannot expand that scope.

`microphone` may be an input device index or device name. List available devices:

```powershell
.\.venv\Scripts\python.exe -m sounddevice
```

Whisper recognition still depends on the microphone, noise, accent, and overlapping speakers. Wake recognition is speech-to-text matching, not speaker authentication. The app shows Whisper's original punctuation in the transcript but normalizes case and command punctuation before passing text to the existing command engine. Dictated text currently uses that normalized form too. Transcript history is memory-only and capped in the UI.

## God's Eye View

![God's Eye View upstream demonstration](integrations/gods-eye-view-src/gods-eye-view-main/docs/media/hero-open-source-reveal.gif)

Bundled upstream demonstration, not a screenshot of a verified Jarvis task. Additional globe demos are available in the [upstream media guide](integrations/gods-eye-view-src/gods-eye-view-main/docs/media/README.md). Some showcased layers or analyst features have separate data/API requirements.

Say **“Jarvis open God's Eye View”** to start Bilawal Sidhu's local 3D Earth console and open it in Chrome. You can also say **“open God's Eye View in Edge”**. Jarvis starts the console only on request; the local server stops when Jarvis closes. The installed source is under `integrations/gods-eye-view-src/gods-eye-view-main`. While its browser window is active, Jarvis's existing screen questions can describe the visible view. The globe's own analyst and voice features need a separate OpenAI API key; no key is configured by this integration. Public data layers work without one. The globe adds spatial data and does not replace Jarvis's local Qwen planner or Laya selector.

God's Eye View's source code is [MIT licensed](https://github.com/bilawalsidhu/gods-eye-view/blob/main/LICENSE). Its bundled assets and third-party data retain [separate terms](https://github.com/bilawalsidhu/gods-eye-view/blob/main/DATA_SOURCES.md). The installed local copy can be updated from [upstream](https://github.com/bilawalsidhu/gods-eye-view); run `npm ci` in its folder after an update. It uses Node 24.14 or newer.

## Silent startup and recovery

### Task failure recovery

`brain.task_recovery` is enabled. Missing controls, unavailable dialogs and stale targets detected before dispatch are recorded as not executed. Jarvis takes a fresh observation and asks the existing Qwen planner for a different supported approach. The alternative plan still passes the normal goal, filename, exact text, command and approval checks; failed actions are blocked. Recovery is limited to two alternative plans within the configured task budget (20 actions by default).

Tool exceptions and results that cannot be verified are recorded as uncertain and pause the task, since an external effect may already have happened. Decision-model rejection, sensitive controls and missing approval never trigger an alternate route around those checks. Failure history survives in `.jarvis-runtime/state/task_state.json` and is supplied when revisiting the same unfinished goal. Repair messages stay in the transcript; no new background service or dependency is needed.

Research through Firecrawl used agent feedback and bounded stopping patterns described in [Building effective agents](https://www.anthropic.com/engineering/building-effective-agents).

### Tool, project and app memory

Jarvis writes `Jarvis Tools.md`, `Jarvis Projects.md`, `Jarvis Apps.md` and a structured `Jarvis Index.json` into the configured Obsidian vault. The Brain note links to these catalogues. Tool notes describe all registered tools, required configuration names, approval requirements and direct command operations; credential values are never included. Project summaries use bounded README excerpts, package descriptions, Python module docstrings or directory signals and identify their basis. Software entries include configured app aliases, Windows App Paths and uninstall registrations, with available executable, shortcut, shell ID or install-directory locations. An install directory is reference data, not a launch target; registrations with no known location remain explicitly unknown. Startup adds verified Windows App Paths as runtime launch aliases without rewriting configuration.

Relevant catalogue entries feed task planning, replanning, decisions, coding and question answering, with a 5,000-character input budget. Simple questions such as “Where is my Atlas project?” or “What does my Atlas project do?” read the saved summary and a verified existing folder directly, bypassing model inference. Summary answers include their source and index date; they do not establish current functionality. Saved notes never authorize actions; current tool registration, credentials, path existence and normal approvals remain authoritative. Exact normalized project names also resolve coding destinations and project opens; duplicate names still require selection. Missing or ambiguous folders still need clarification. Local project/software questions use the supplied catalogue rather than sending private catalogue data to a web search.

A bounded refresh runs off the response path on startup and at most hourly when another request arrives. Quit cancels scanning and prevents subsequent refresh writes. Changes to `Jarvis Index.json` are reloaded by modification time and file size. The scan covers configured `project_roots` plus Desktop, Documents, Downloads, OneDrive, source and repos folders; set `memory.include_user_project_folders` to `false` to use only configured roots. It visits at most 30,000 directories for 45 seconds and five levels below each root, skips linked paths, known install directories, generated dependencies and common source subfolders, and records inaccessible paths and coverage limits. It is not an exhaustive inventory of every drive, deep folder or unregistered portable app. Detected folders can include independent subprojects or downloaded source. Summaries are historical descriptions, not proof that the software currently works.

Refresh explicitly from the application directory:

```powershell
.venv\Scripts\python.exe -m jarvis.memory_index --dry-run
.venv\Scripts\python.exe -m jarvis.memory_index
```

The first command reports counts without writing the vault. The second replaces Jarvis-owned catalogue notes and index, preserving other notes and the personal profile. No Obsidian plugin or API token is needed: Jarvis reads and writes local vault files directly. Automatic refresh errors are retained in memory status; existing notes remain available where readable.

**2026-09-30 verification:** The local vault contains 64 tool descriptions, 38 direct operations, 302 detected project folders and 793 app aliases/software registrations, linked from Jarvis Brain. The bounded scan visited 12,803 directories and reported six inaccessible paths; five-level depth and exclusions still apply. Private project/software contents were kept outside Git. All 428 regression tests passed, including catalogue reload, duplicate names, stale paths, prompt bounds, task context and cancellation of refresh on Quit. Launcher readiness reported `ready`. A live direct project-summary/path lookup read the actual vault in 10.06 ms on its first call and 0.66–0.82 ms on repeated calls; these are text lookup timings, excluding speech recognition and speech output. A separate local model-backed project answer timed out at 60 seconds even though Ollama's API was reachable, so end-to-end model answers and a universal five-second target remain unverified.


### Adaptive planning

`brain.adaptive_planning` and `brain.incremental_planning` are enabled in `config/config.json`. General desktop planning requests one next action using a fresh image, the original goal, verified results and the action budget. It prepares a prompt scaffold during execution and clears its two-frame context on exit. Setting incremental planning to false restores the configured multi-step backend. Completion still requires an independent check against the full goal. [Repeat navigation scope, configuration and measured limits](docs/step-planning.md).

Remaining tasks, verified results and bounded revision history are saved in `.jarvis-runtime/state/task_state.json`. After a crash they are context for a fresh observation, never an automatic replay queue. An uncertain result or failed replanning pauses the task; completed actions are not repeated. The existing coding workflow separately validates generated files before committing them. No new model or background service is required: replanning uses the configured Qwen planner inside the existing supervised inference worker. External actions use the configured task budget, 20 by default (1–40).

Research through Firecrawl: [OPEA's plan/execute/replan workflow](https://github.com/opea-project/GenAIComps/blob/8130a3fb9cd8f2fcef8eff6657844e11ddf63d71/comps/agent/src/integrations/strategy/planexec/README.md).

Double-click **Start Jarvis.cmd** to start the hidden, single-instance supervisor and Jarvis with listening enabled. **Stop Jarvis.cmd** or Jarvis's Quit command stops supervision and owned repair downloads. Stopping only the microphone leaves the other service checks running and keeps the microphone stopped after an unrelated crash.

The background watchdog checks the interface heartbeat, microphone/decoder, action and question threads, speech thread, Ollama, configured Ollama models, and God's Eye's local server after it has been requested. Repairs use hidden processes and appear only as `REPAIR` messages in the transcript. Logs and startup snapshots are stored under `.jarvis-runtime`; no repair notifications are spoken. Recovery does not launch or reopen unrelated user apps.

Startup checks restore missing declared Python dependencies and model assets. Invalid Jarvis source syntax or configuration can be restored from a previous startup snapshot, preserving the damaged copy. A separate standard-library bootstrap can restore the supervisor's entry point before importing it. These snapshots verify syntax, not program behavior: recovery cannot invent fixes for arbitrary logic bugs, reinstall Windows/Python/drivers, or recover its bootstrap if that file itself is damaged. Repairs needing a network connection retry with backoff. Stop interrupts owned setup processes.

Crashes preserve task checkpoints and pause unfinished work. File writes, shell commands, clicks, and shortcuts are never replayed automatically after an uncertain failure. Resume a task using the fresh screen/file state. File deletion and command approval remain in place; normal task approval dialogs are separate from silent repair.

`config/runtime_manifest.json` declares runtime dependencies; `AGENTS.md` requires future upgrades to maintain the launcher and recovery registrations together. Check syntax, configuration, dependency imports and local model files without starting the interface:

```powershell
.\.venv\Scripts\python.exe -m jarvis.launcher --check
```

The recovery design follows [Supervisor's process states and retry behavior](https://supervisord.org/subprocess.html) and [Ollama's service configuration](https://docs.ollama.com/faq). Research also included [Supervisor's restart discussion on GitHub](https://github.com/Supervisor/supervisor/issues/212) and [a Python background watchdog discussion on Reddit](https://www.reddit.com/r/Python/comments/42oy0x/running_watchdog_in_the_background/).

### API/code-first execution (`execution_strategy`)

| Key | Default | Meaning |
| --- | --- | --- |
| `desktop_order` | `structured_first` | `pointer_first` restores the cyan-cursor-first desktop provider order |
| `blender_executable` | installation path | Background Blender used by `blender_task`; missing → method unavailable |
| `unreal_engine_root` | installation path | Engine folder whose `Engine/Build/Build.version` `unreal_task` reads |
| `min_available_ram_mb` | 1536 | High-cost methods (Blender) wait instead of competing with the foreground |
| `office_timeout_seconds` / `blender_timeout_seconds` | 90 / 120 | Owned-process deadlines; timed-out Office instances owned by Jarvis are stopped by PID |

Ask, for example, "set cell B2 to 42 in budget.xlsx in Documents" or "merge a.pdf and b.pdf into all.pdf". The planner
uses `strategy_execute`; `execution_methods` explains the ranking without acting. Dependencies: `openpyxl` and
`python-docx` live in `.venv-skills` (`requirements/skills.txt`).

### Living skills and generated MCP tools

* Skill history: `.jarvis-runtime/skills/skill_store.sqlite3`; evolved guides: `.jarvis-runtime/skills/evolved/<name>/`
  (`SKILL.md`, `.skill_id`, `provenance.json`). Guides marked provisional say so in planner context.
* Generated MCP tools: build the runtime once with `.\.venv\Scripts\python.exe scripts\setup\setup_mcp_runtime.py`
  (Docker Desktop, network only during the build). Approved tools are listed in
  `.jarvis-runtime/mcp/generated/registry.json` and appear to `mcp_status`/`mcp_call` as `gen-<name>`; `.jarvis/mcp.json`
  entries with the same name win. Set an entry's `"enabled": false` to disable it.
* Custom connectors: write a child of `BaseConnector` in
  [`integrations/jarvis-connectors/`](integrations/jarvis-connectors/README.md) (see `connectors/template/`), then add a
  trusted entry to `.jarvis/mcp.json` with an absolute `python.exe`, the server script and its `--root`/settings in `args`,
  and an exact `allow_tools` list ([example](integrations/jarvis-connectors/mcp.example.json)).

### Skill learner: learn a folder or archive

Say **"learn the skills in D:\Downloads\pdf-tools"** (a folder or a `.zip`, `.tar`, `.tar.gz`, `.tgz`). Jarvis copies or
safely extracts it into `.jarvis-runtime/skill-learning/` (your original is never changed; path escapes, links,
`.env`/key/credential files and oversize files are left out), finds what is in it, integrates each kind through the
module that already owns it, checks it, and reports what it can now do (answer, Dynamic Island card, memory note).
Code: [`jarvis/skill_learner.py`](jarvis/skill_learner.py).

| Found | What Jarvis does | Asks you |
| --- | --- | --- |
| Agent Skills (`SKILL.md`, any depth) | Converted to the guide format `SkillMemory` loads (name = folder, one-line description, ≤ 8,000 bytes; a longer guide is condensed and the original kept in `references/ORIGINAL_SKILL.md`), installed in `custom-skills/<name>/`, then checked: it must load and be selected for a request built from its own description. A guide that fails is removed again. | No (guidance is text) |
| A tool server: Jarvis connector (`BaseConnector`), hand-written stdio MCP, or the official MCP SDK | Copied to `integrations/jarvis-connectors/connectors/apps/<name>/` (connectors) or `integrations/learned/<name>/`; an SDK server gets its own virtual environment with its declared packages (binary wheels). Started once to read its `tools/list`, registered in `.jarvis/mcp.json` (dated backup first; enabled, trusted, exact tool allowlist), where the brain picks its tools up as neurons. A companion guide (`custom-skills/<name>-tools/`) names each tool's exact `mcp_call`. | One card: install (if needed) and first start. Every later call: the usual `mcp_call` card |
| Code / a library | Learned like a GitHub repository (`RepoLearner.learn_archive`: read as text, never run; saved to memory, `.jarvis-runtime/repo-knowledge/` and an Obsidian note in `Jarvis Repos/`), then the ability forge proposes spoken commands. | Each new command, as before |

Afterwards, ask for a learned tool in your own words ("convert 10 km to miles"): a fixed route picks the server and tool,
fills its arguments from the tool's schema, calls it with approval and answers from the tool's result. **"forget the
skills learned from pdf-tools"** removes what that run installed (skills, its tool server and `.jarvis/mcp.json` entry
after a backup, learned code and its pending ability build), after approval; your original folder is not touched.
Each run is journalled in `.jarvis-runtime/skill-learning/<run>/report.json` before it acts; the same content learned
again is recognised (SHA-256) and not integrated twice, while a declined or failed run can be retried without
duplicating skills. Limits: 20,000 files, 300 MB, 30 minutes per run, 20 configured tool servers.

Verified 2026-11-23 through Jarvis's own entry path: a skill-pack zip (2 skills, one condensed; `.env` left out; both
loaded and selected) in 1.4 s; a connector folder (2 tools registered, 2 neurons, real call `km_to_miles(10)` =
6.2137) in 1.3 s, then "convert 10 kilometres to miles" and "convert 37 celsius to fahrenheit" answered from the tool
(6.2137 miles, 98.6 °F) in about 15 s each; a code library learned in 74 s with its ability build queued; all three
then forgotten, leaving `.jarvis/mcp.json` identical to before. Tests: `tests/test_skill_learner.py` (11). Limits not
yet covered: Node or other non-Python tool servers are learned as code, not started; an SDK server needs network for
its packages.

### Reasoning lessons, vault index and exploration

| Section | Keys (defaults) | Notes |
| --- | --- | --- |
| `reasoning_bank` | `enabled` (true), `lessons_per_plan` (3), `char_budget` (1200) | Store: `.jarvis-runtime/reasoning_bank/bank.sqlite3` |
| `viking_memory` | `enabled` (true), `port` (19330), `processing_mode` (`vectors_only`), `semantic_directories` ([]) | Needs `.venv-openviking` (`requirements/openviking.txt`) and `ollama pull nomic-embed-text`; adds ~442 MB RAM. L0/L1 summaries per listed directory are model-generated hints. |
| `exploration` | `enabled` (true), `applications` (["blender"]), `max_episodes_per_day` (6) | Idle-only, sandboxed; desktop GUI exploration is not available without a verified VM. |

### Cloud architect and Show Me Once

| Section | Keys (defaults) | Notes |
| --- | --- | --- |
| `cloud_architect` | `enabled` (**false**), `consent_minutes` (30) | Optional. Reached only through the approval-gated tool `cloud_architect_consult` (say "ask the cloud architect …"); the card shows the exact payload. Also needs `groq` enabled on a confirmed free plan with dedicated quota, plus per-request or per-scope consent. Only an allowlisted, generic, synthetic/public problem is ever sent; anything uncertain stays local. Log: `.jarvis-runtime/cloud/architect-log.jsonl`. |
| `evolution_lab` | `enabled` (true), `max_experiments_per_day` (1), `budget_seconds` (2400), `check_interval_seconds` (3600) | Idle-only bounded experiments in `.jarvis-runtime/evolution/lab` (separate Git repository). Results are proposals; deploy with "review improvement proposals" → approval card. Rollback: `python -m jarvis.evolution_promotion rollback <release>`. The gate refuses to run if `evolution_eval/` differs from the committed files. |
| `demonstration` | `enabled` (true), `max_steps` (10) | Offered only after repeated "can't find this control" failures in one task, and records only after the `demonstration_recording` approval. Captures clicks in the selected window only (no keyboard, no password fields, no RuntimeIds). Sessions: `.jarvis-runtime/demonstrations/`. |

### Local reasoning training (offline, manual)

Nothing starts training automatically. Commands (run from `app/`):

```powershell
.venv\Scripts\python.exe -m scripts.training.build_azr_dataset --out .jarvis-runtime\azr\datasets\<version> [--proposals 10]
.venv-training\Scripts\python.exe -m scripts.training.train_azr_lora --dataset <dataset> --out <run> --max-steps 120
#   cancel: create <run>\STOP   resume: add --resume   (stops by itself when Jarvis needs the GPU)
```

Trained checkpoints are evaluated by `evolution_eval/model_gate.py` and stay `experimental` in
`.jarvis-runtime/models/registry.json`. Approval never changes `config.json`, model endpoints or Ollama.

## Integrations and toolkits

Jarvis adapts Ultron's memory decay code for recent successful UI suggestions
and recalls compact summaries of related verified tasks when planning. This
runs locally with the existing task history and dependencies. See
[Ultron integration and attribution](docs/ultron-integration.md) for scope,
license, and validation details.

Spoken replies are enabled in the saved settings. Jarvis uses conversational
answer wording and the currently selected F5 reference-conditioned English voice,
playing incremental chunks as they finish synthesis. The owned voice worker
stays warm between replies; Hindi uses Piper. Stop voice interrupts playback; repair notices stay
silent. Microsoft JARVIS dependency checks now validate related task steps.
See [planning and speech integration details](docs/jarvis-repository-integrations.md)
for historical source attribution. See [F5 settings and measured limits](docs/f5-voice.md)
and [historical Heart voice and repair details](docs/natural-voice-and-model-repair.md).

The launcher now uses a compact native Dynamic Island with animated size changes.
Click to open conversation and controls; Settings reveals microphone/language options.
See [Dynamic Island interface](docs/dynamic-island.md) for behavior, design references and rendered previews.

Autonomous coding now uses related project sources, exact-match edits and
shared context across generated files. Original files and diffs are saved before
project writes; uncertain writes block automatic replay. See
[agenticSeek-inspired coding improvements](docs/agenticseek-integration.md).

Questions reuse a hidden worker and task inference avoids duplicate model
discovery, keeping the same configured models. See
[GAR-inspired response speed improvements](docs/gar-response-speed.md)
for measured latency and recovery behavior.

SuperAGI-inspired adapters add 37 toolkit operations, including scoped resource
search, coding drafts, GitHub, research and credential-gated account services.
Say **“list toolkits”** to see configuration requirements. See
[toolkit integration and command examples](docs/superagi-toolkits.md).

A REA reverse-engineer-and-clone bridge wires the external [REA framework](https://github.com/morluto/rea)
(MIT) into the planner. Say **“reverse engineer the app D:/apps/example”** to
register a target, then let Jarvis analyze it with REA and reconstruct a
best-effort functional clone through the existing project-coding workflow,
applying your follow-up changes on request. REA runs locally as a caller-supplied
Node program and returns untrusted analysis evidence; Jarvis performs no analysis
on ingest, requires approval for each analysis run, and never claims a guaranteed
1:1 clone. See the [reverse-engineer-and-clone guide](docs/rea-reverse-engineer-clone.md)
for setup (Node and external engines), the four-phase workflow, and limitations.

| Integration | What Jarvis uses | Reference and attribution |
| --- | --- | --- |
| Ultron | Adapted time-decay ranking and compact recall of verified task summaries; no upstream server at runtime. | [Memory adaptation](docs/ultron-integration.md), retained Apache-2.0 license. |
| Microsoft JARVIS | Adapted dependency validation for task IDs; execution stays sequential. | [Planning integration](docs/jarvis-repository-integrations.md), retained MIT license. |
| isair/jarvis | Inspected voice design; independently implemented conversational speech and sentence playback using installed Piper voices. | [Speech integration](docs/jarvis-repository-integrations.md), reference license retained; no upstream runtime source copied. |
| Jarvis HUD reference | Historical circular artwork retained for attribution; replaced at runtime by the native Dynamic Island. | [HUD](docs/hud-interface.md) and [artwork provenance](jarvis/assets/README.md). |
| agenticSeek | Related-source discovery, exact replacement validation, bounded feedback, and coding review artifacts. | [Coding improvements](docs/agenticseek-integration.md), retained GPLv3 reference license; no imported upstream runtime. |
| General-Agent-Runtime | Reusable hidden question worker and removal of duplicate model discovery overhead. | [Response speed measurements](docs/gar-response-speed.md); configured models unchanged. |
| SuperAGI | Independently implemented file/resource/coding/web/GitHub/account adapters. | [Toolkit guide](docs/superagi-toolkits.md), retained MIT reference license. |
| God's Eye View | Separate on-demand local 3D Earth console. | [Installed source](integrations/gods-eye-view-src/gods-eye-view-main/README.md), MIT code and separate data/asset terms. |
| REA (Reverse Engineer Anything) | On-demand ingest → reverse-engineer → best-effort clone → iterate bridge over REA's bounded `--json` CLI; source not vendored. | [Reverse-engineer-and-clone guide](docs/rea-reverse-engineer-clone.md), [attribution](integrations/rea-upstream/source-manifest.json), retained MIT license. |

Toolkit groups include file listing/reading/appending/search, local resource and knowledge search, thinking/specification/test/code drafts, public web search/static scraping, GitHub reads/reviews/approved writes, email, Google Calendar, Jira, Apollo, Slack, and X. Of the 37 added operations, 19 require no account credentials and 18 need environment configuration. No-credential web operations still need network access. Coding drafts are returned for review; the project coding workflow performs checked writes.

Use **“list toolkits”** to inspect required environment variable names before launch. Provider credentials are not supplied by Codex plugins, and OAuth acquisition/refresh is not automated. See the guide for exact payloads, approvals, and current adapter limits. Email attachments, Instagram publishing, image generation, SuperAGI agent spawning, and its full service stack are not implemented by these adapters.

## Autonomous toolkit use

Jarvis chooses and combines toolkit operations from the given goal; you do not need to specify tool names. Initial planning, adaptive replanning and recovery receive relevant configured toolkit operations plus previously discovered tools. `tool_search` loads more operations for subsequent steps. Set `agent_runtime.deferred_tools` to false to expose the entire configured catalog. There are **55 operations with no required account environment variables**, and **76 registered in total**. The 18 account-backed operations need their environment variables; MCP wrappers additionally need trusted local server configuration and approval.

Verified tool results feed the next decision, remaining plan and final goal check. File/API/draft results are checked directly instead of requiring a desktop screenshot. Unknown URLs, IDs, SHAs or source text should be discovered by a prerequisite read, followed by replanning. Full result context stays in current-task memory with bounded/truncated input; durable checkpoint summaries stay compact. Native next-step inference uses an 8,192-token context and at most 450 output tokens; legacy planning and coding can use a 16,384-token context for selected tools, guidance and observations.

Examples:

- `task find useful public sources about Python asyncio and compare the main tradeoffs`
- `read file source.txt in Demo and draft tests for its functions`
- `task check my upcoming calendar meetings and draft a preparation checklist`
- `task review pull request 12 in GitHub repository owner/repository`
- `task research Python asyncio and email a summary to recipient@example.com`
- `reverse engineer the app D:/apps/example` then `analyze it with REA` and `clone its search feature, then rename the button to Find`

External messages and remote changes require the appropriate account configuration and visible approval of the destination and exact payload. Drafting does not save or execute code. Every initial and revised plan checks write intent, while failure/cancellation blocks dependent actions and uncertain effects are never replayed. The configured task budget applies, 20 by default (1–40). See [autonomous toolkit details](docs/superagi-toolkits.md#autonomous-planning-and-chaining).

## Architecture and project layout

```mermaid
flowchart TD
    Input[Microphone or text input] --> Route[Wake gating and command routing]
    Route --> Direct[Direct commands]
    Route --> Brain[Local planner and decision checks]
    Route --> Questions[Reusable question worker]
    Brain --> Registry[Shared tool registry and dependency checks]
    Direct --> Registry
    Registry --> Actions[Desktop, browser, files, coding and toolkits]
    Actions --> Observe[Fresh screen, controls and file evidence]
    Observe --> Verify[Step and full goal verification]
    Verify --> Replan[Adaptive remaining plan]
    Replan --> Brain
    Verify --> Journal[Persistent checkpoints and verified history]
    Questions --> Reply[Transcript and continuous Kokoro speech]
    Verify --> Reply
    Supervisor[Bootstrap, launcher and watchdog] --> Brain
    Supervisor --> Questions
    Supervisor --> Input
```

Planning, observation and inference can retry within their defined bounds; external actions cannot be replayed after uncertainty. Task history informs planning and is never an executable replay queue. Question work and speech use separate workers so desktop tasks and capture can continue.

```text
Jarvis/
  AGENTS.md                     Repository maintenance instructions
  README.md                     Project overview and navigation
  .gitignore                    Local compatibility-junction exclusion
  app/
    AGENTS.md                   Application maintenance requirements
    README.md                   Complete application guide
    main.py                     App state and UI lifecycle
    jarvis_bootstrap.py          Minimal supervised entry point
    Start Jarvis.cmd             Hidden single-instance startup
    Stop Jarvis.cmd              Explicit supervisor shutdown
    requirements.txt            Includes requirements/runtime.txt
    config/                     Settings and runtime manifest
    requirements/               Main and isolated dependency sets
    launchers/                  Setup and maintenance shortcuts
    jarvis/                     Application modules, assets, data and templates
    scripts/                    Setup, catalog, models, training, skills,
                                integrations, audits, verification and previews
    tests/                      Regression tests and controlled fixtures
    docs/                       Guides, structure, audits and dated evidence
    examples/                   Maintained examples
    integrations/               Active adapters, upstream sources,
                                provider profiles and attributed references
    artifacts/                  reports/, media/, training/, projects/,
                                research/, fixtures/ and logs/
    skills/                     Bundled skill guidance
    custom-skills/              Local custom skill workspace
    models/                     Local downloaded models and voice assets
    JarvisFiles/                Local direct-file and terminal workspace
    secrets/                    Local credential storage
    .venv*/                     Isolated local Python environments
    .jarvis-runtime/             State, logs, backups, journals and recovery
  InsTAREELS/                    Ignored local junction to app (Windows)
```

| Modules | Responsibility |
| --- | --- |
| `audio.py`, `whisper_backend.py`, `engine.py`, `commands.py` | Capture, VAD/transcription, wake/stream handling, and command parsing. |
| `interface.py`, `hud.py`, `main.py` | Dock/panel rendering, controls, event handling, and app lifecycle. |
| `actions.py`, `desktop_actions.py`, `ui_controls.py`, `ui_worker.py`, `browser.py` | Direct actions, accessibility-backed operations, checked destinations, and browser launching. |
| `brain.py`, `brain_worker.py`, `model_selection.py`, `screen_worker.py` | Planning/decisions, Laya, model availability/fallback, and screen observation. |
| `step_planning.py` | Task-owned two-frame context, prepared prompts and exact-goal verified native navigation recipes. |
| `tools.py`, `toolkits.py`, `native_tools.py`, `firecrawl_tools.py`, `task_graph.py` | Registered schemas, native proposals, guarded provider adapters, and task dependencies. |
| `coder.py`, `code_context.py`, `projects.py`, `catalog.py` | Checked source generation/edits, project context/discovery, and indexed path lookup. |
| `agent_context.py`, `agent_tools.py`, `agent_events.py`, `mcp_bridge.py` | Repository guidance/skills/maps, scoped reads/batches, metadata events/deny hooks and approved stdio MCP. |
| `agent_session.py`, `agent_cli.py` | Headless read-only provider loop, JSONL sessions/forks, bounded research agents and stdio API. |
| `knowledge.py`, `knowledge_worker.py`, `question_client.py`, `speech.py`, `piper_speech.py` | Answers, web/screen context, worker reuse, voice synthesis, and playback. |
| `task_state.py`, `task_recovery.py`, `experience.py`, `ui_memory.py`, `obsidian_memory.py` | Checkpoints, safe alternatives, verified task recall, UI suggestions, and local Obsidian notes. |
| `launcher.py`, `recovery.py`, `model_recovery.py` | Process ownership, startup readiness, health checks, and bounded silent repair. |
| `gpu_scheduler.py` | Process-shared inference priority, speech reservation, partial offload, bounded cache handoff and metadata health. |
| `spotify.py`, `gods_eye_view.py` | Spotify-specific sessions and owned globe server lifecycle. |
| `screen_awareness.py`, `app_knowledge.py` | Screen pre-awareness: watches the app in front, asks its question, and acts on yes (open a video by a word of its title, hands-free writing, press a named button, screen answers). Also the inventory of installed apps, 34 app profiles, and button names learned live. |
| `cognition.py`, `island_mind.py` | The cognitive loop: perception, working memory, long-term recall, the world model's predictions, executive control and learning from outcomes, plus the island's live **Mind** view. |
| `phrasing.py`, `intent_catalog.py`, `intent_handlers.py` | Everyday phrasing: canonical rewriting of lead-ins and verb synonyms, the catalog mapping request families to real commands, and honest behavior, style, status, PC-fact and camera handlers. |
| `gods_eye_cameras.py` | Extra God's Eye camera pack: City of Toronto open data, plus Ontario 511 with your key, wired through God's Eye's own `CCTV_SOURCES_FILE`. |
| `gods_eye.py`, `gods_eye_update.py` | God's Eye voice commands (places, layers, styles, routes), the configured-radius side-thread cache with alerts and local-first answers, and the in-place updater. |
| `buddy_engine.py` | Pip's brain: emotion priorities from clicks, drops, Jarvis's state and events, the app in front, your idle time, and its own energy, affection and boredom. |
| `island_buddy.py`, `file_drop.py`, `documents.py` | Pip's look and its 35 animated emotions. Files dropped on the island: drop target, the ask / WhatsApp / email flow, and the LightRAG- or GraphRAG-style document index with session and long-term memory. |
| `repo_abilities.py`, `ability_runner.py` | Turning learned repositories into new abilities: a coding model breaks the repository into spoken commands, writes `ability.py`, which is statically checked and tested in its own guarded process and environment, then merged atomically. Also approvals, routing after built-in commands, and running with copied inputs and no-clobber outputs. |
| `repo_learning.py`, `context_hub.py` | Learning public GitHub repositories (search, pick, multi-language analysis, summary, Obsidian notes, references for coding, background learning from the browser) and the live situation snapshot for multi-context awareness. |
| `memory_curator.py`, `capability_guide.py`, `weather_watch.py` | Long-term memory (learned facts, "remember/forget", conversation summaries, prompt context), capability and API answers with a live API check, and bad-weather/emergency alerts. |
| `whatsapp.py`, `messengers.py` | WhatsApp Desktop through its accessibility tree (search, choose, draft, preview/approve, send and verify, replies, message/call watcher) and other messaging apps. |
| `media_player.py` | Play by name on YouTube (Data API v3 or keyless search) and Spotify (app search, accessibility read, pointer click, media-session check), service resolution and island media cards. |

## Configuration and relocation

| Setting | Current saved value / purpose |
| --- | --- |
| `model_path` | `models/faster-whisper-medium.en`, resolved from the app directory. |
| `whisper` | `medium.en`, CUDA, `int8_float16`, English, 1 s partial interval, 0.8 s silence, 0.45 VAD threshold. |
| `files_root` | `JarvisFiles`, resolved from the app directory. |
| `folders["jarvis files"]` | Relative `JarvisFiles` alias; follows a future app directory move. |
| `project_roots` | `D:\Kunals GitHub Repo`, its `Jarvis` directory, existing `D:\Phython Project`, and `D:\`. These are local machine paths. |
| `microphone`, `wake_timeout_seconds` | Default device (`null`), 90 s wake inactivity timeout. |
| `knowledge` | Enabled, `qwen3.5:9b` answers/vision, English answers, internet enabled; actual offload governed by `gpu_scheduler`. |
| `gpu_scheduler` | Enabled; primary layer ceiling 12, coding layers 9, speech/headroom reservation 1,024/512 MiB, queue 120 s, warm cache 30 s, helpers default CPU. |
| `speech` | Enabled, English, length scale 1.05, noise 0.667/0.8, sentence silence 0.18 s. |
| `brain` | Enabled, `qwen3.5:9b` planner/coder/decision/vision, native function calls, no model fallback, Laya selector, adaptive planning/recovery. |
| `agent_runtime.deferred_tools` | Enabled; show relevant configured toolkit tools and load others through `tool_search`. |
| `apps`, `folders`, `files`, `file_catalog` | Installed app targets, named path aliases, optional explicit file aliases, and catalog source. |
| `gods_eye` | Enabled; start the God's Eye server with Jarvis; watch a 40 km (about 24.85-mile) radius every 60 s. See [settings](docs/gods-eye.md#settings-configconfigjson--gods_eye). |
| `repo_learning` | Search GitHub for coding tasks (1 repository per task), learn repositories viewed in the browser after 8 s, re-learn after 30 days, `qwen3.5:9b`. See [settings](docs/repo-learning.md#settings-configconfigjson--repo_learning). |
| `documents`, `ui.buddy` | Dropped files and document questions (`qwen3.5:9b`, GraphRAG-style above 40,000 characters, 12 chunks read by the model, 30-minute focus); Pip in the island. See [settings](docs/file-buddy.md#settings). |
| `repo_abilities` | Build abilities after learning a repository, `qwen3-coder:30b` when it fits in free RAM, else `qwen3.5:9b`; 2 repairs, 4 automatic builds a day, 120 s test / 180 s run limits, 2 GB memory limit. See [settings](docs/repo-abilities.md#settings-configconfigjson--repo_abilities). |
| `memory.long_term`, `weather_alerts` | Learned facts and conversation summaries with `qwen3.5:9b` (15-minute idle summaries); weather and emergency alerts every 30 min at `warning` level. See [settings](docs/memory-apis-alerts.md#settings-configconfigjson). |
| `whatsapp` | Enabled; watch messages and calls every 2 s, draft replies for approval, skip groups and muted chats, at most 5 replies per request. See [WhatsApp settings](docs/whatsapp.md#settings-configconfigjson--whatsapp). |
| `media.default_service` | `youtube`; where "play X" goes when no service is named and Jarvis has not played anything yet. The optional YouTube Data API v3 key goes in gitignored `secrets/youtube.json` (`{"api_key": "..."}`) or `JARVIS_YOUTUBE_API_KEY`, never here. |
| `media.youtube_browser` | Set to `user_chrome`. When profile-only is enabled, `jarvis` mode cannot override the pinned profile. |
| `media.youtube_chrome_profile` | Set to `Default`, verified from the "Comedy with - Chrome" desktop shortcut. |
| `media.youtube_profile_only` | Set to `true`: open YouTube only in the configured Chrome profile; never launch the separate Jarvis browser as a fallback. Errors require inspecting the current tab. |
| `media.youtube_auto_skip_ads` | Not set, so the default `true` applies: Jarvis's own browser presses YouTube's Skip button whenever a skippable ad appears. In your Chrome, say "skip ad". |

Current application location: `D:\Kunals GitHub Repo\Jarvis\app`. Launchers use their own directory; application/model paths derive from source locations. Run commands from the app directory so Python resolves the `jarvis` package. The **open project folder** command uses the first existing non-drive-root entry in `project_roots`, rather than relying on the old folder name.

After another move, review absolute `project_roots` and app/folder aliases, then refresh the PC catalog for moved indexed paths. Historical task records describe the original targets and should not be blindly rewritten. Python virtual environments also contain absolute activation/console-launcher paths: the activation scripts in both current environments were corrected during this relocation. Prefer `python.exe -m pip` from the selected environment; if an environment is moved again and fails, recreate it with the setup scripts. Verify readiness before restarting Jarvis.

Runtime records under `.jarvis-runtime/state/` include `.jarvis-runtime/state/task_state.json` (bounded task history/checkpoints), `.jarvis-runtime/state/ui_memory.json` (successful choices), optional `.jarvis-runtime/state/project_memory.json` (opened projects), the file catalog/SQLite index, worker logs, and `.jarvis-runtime/repairs.jsonl`. Coding originals/diffs/hashes are stored in `.jarvis-runtime/coding/<id>/`. The UI transcript and question conversation history are bounded in memory; task metadata and repair records persist locally. Screenshots and generated file contents are not embedded in task-state records. Obsidian notes are saved separately in the configured `D:\Phython Project\Jarvis_Memory\Jarvis_Mem` vault.

## Troubleshooting

| Symptom | Check / action |
| --- | --- |
| Startup fails or dependencies/models are missing | Run the launcher readiness command below; inspect `.jarvis-runtime/repairs.jsonl` and worker logs. Rerun the relevant setup/resume script. |
| Setup interrupted | Rerun **launchers/Resume Whisper Setup.cmd** or **launchers/Setup Jarvis Brain.cmd** when connectivity returns. Downloads are designed to resume. |
| GPU speech check fails | Confirm NVIDIA driver/GPU availability and inspect `scripts/verification/verify_whisper.py` output. This configuration does not silently use CPU Whisper. |
| No recognized speech | Check Windows microphone access, the selected device and input meter, listening state, and whether reply playback is muting recognition. |
| Answers/planning unavailable | Install/start Ollama, complete brain setup, and inspect the configured model names and worker logs. |
| Jarvis ignores a spoken selection | Keep the destination visible, list exposed controls, and name an unambiguous current label. Choices expire after 45 s. |
| File lookup fails after a move | Check aliases and run **launchers/Refresh PC Catalog.cmd**; restart Jarvis. An outdated SQLite index is rejected rather than guessed. |
| Project folder opens the wrong location | Reorder/update `project_roots` in `config/config.json`; the first existing non-drive root is used for the generic project-folder command. |
| Toolkit is unavailable | Use **list toolkits**, set the required provider environment variables before startup, and review provider scopes in the toolkit guide. |
| Unfinished task after a crash | Inspect fresh screen/file state and use **resume last task** when appropriate. An uncertain write/click remains paused until inspected. |
| Panel disappears but Jarvis remains active | Closing/hiding the panel is intentional; use **Quit Jarvis** or **Stop Jarvis.cmd** to stop supervision. |
| Globe fails to launch | Check Node, installed `node_modules`, port 4173, and `jarvis-launch.log` in the globe source directory. |

## Verification commands

For the complete dated inventory and optional isolated static checker, see [repeat the system audit](docs/system-audit.md#repeat-the-audit). `--check` now includes configured local service/model availability; `--offline-check` reports dependency readiness only.

Use the main environment explicitly to avoid another installed Python or a stale moved console launcher:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m jarvis.launcher --check
.\.venv\Scripts\python.exe -m scripts.verification.verify_whisper --audio tests\fixtures\jarvis-command.wav
.\.venv\Scripts\python.exe -m scripts.verification.verify_brain
.\.venv\Scripts\python.exe -m scripts.verification.verify_scenarios
.\.venv\Scripts\python.exe -m scripts.verification.verify_speech
.\.venv\Scripts\python.exe -m scripts.verification.verify_ui
.\.venv\Scripts\python.exe -m scripts.verification.verify_coder --workflow-smoke
```

Additional targeted checks:

```powershell
.\.venv\Scripts\python.exe -m scripts.verification.verify_desktop_planner
.\.venv\Scripts\python.exe -m scripts.verification.verify_desktop_planner --vision-only
.\.venv\Scripts\python.exe -m scripts.verification.verify_ui --preview artifacts\jarvis-hud-preview.png
.\.venv\Scripts\python.exe -m scripts.verification.verify_question_speed --live
.\.venv\Scripts\python.exe -m scripts.verification.verify_toolkits --live
.\.venv\Scripts\python.exe -m scripts.verification.verify_toolkit_planner
.\.venv\Scripts\python.exe -m scripts.verification.verify_hardware_models
.\.venv\Scripts\python.exe -m scripts.verification.verify_clarification
.\.venv\Scripts\python.exe -m scripts.verification.verify_real_world
.\.venv\Scripts\python.exe scripts
erification\phase_baseline.py --label <name> --out <new-file>.json
```

`phase_baseline.py` records versioned measurements over the real parser, DAG executor, ToolRegistry, skill loader and
cloud privacy classifier using synthetic fixtures (no model, network or desktop action) and refuses to overwrite an
existing measurement file. `phase02_execution_benchmark.py --out <new-file>.json` measures each execution method on disposable fixtures with the real installed software.

Unit tests use controlled fixtures/mocks for desktop and provider behavior. Readiness checks import declared dependencies and check local assets without launching the main interface. Model checks need installed models; UI checks create their own test window; coding/toolkit smoke checks write only their isolated temporary workspace. Live question/toolkit checks can contact local inference and public web services. Use **Start Jarvis.cmd** for ordinary supervised use; direct `main.py` execution bypasses the supervisor.

`scripts/verification/verify_real_world.py` performs thirteen live local-model/repository/file/web
checks and a three-file application build with ten CLI cases. It keeps dated
results in `artifacts/real-world-*`, uses a fresh workspace for each rerun, and
closes only a test-owned Ollama server. No desktop, microphone or third-party
account/MCP actions are covered. See the [live test report](docs/real-world-validation.md)
for observed failures and answer-quality limits. Source inspection now obtains
explicitly requested read observations before inference; repository maps favor
application code over reference trees. Bounded model-response correction and
CPU queue deadlines improve headless research. The web scraper supports a literal
excerpt query, such as JSON `content` `{"query":"json.loads"}`.
Text inference also inspects local Qwen template metadata: prompt-only templates
receive explicit role delimiters; native chat templates retain their chat API.
This corrects guidance delivery without changing the installed model.

The **Preview text command** box accepts a full “Jarvis …” sentence and displays planned actions without executing them. Automated tests cover streaming, duplicate prevention, wake gating, explicit deletion, cancellation, and filesystem restrictions. Live microphone accuracy and typing into your chosen apps need a spoken trial on your PC.

`scripts/verification/verify_whisper.py` loads the configured model, executes GPU inference, prints the recognized text, timing, and planned commands, and never executes desktop actions. The included WAV is synthetic test speech, not a recording of the user. Unit tests cover punctuation normalization, overlap stitching, backpressure, cancellation during inference, plus the existing file and typing restrictions.

References: [faster-whisper GPU requirements](https://github.com/SYSTRAN/faster-whisper#gpu), [English-only medium.en conversion used here](https://huggingface.co/Systran/faster-whisper-medium.en), and [Silero integration](https://github.com/SYSTRAN/faster-whisper/blob/v1.2.1/faster_whisper/vad.py). Desktop control uses the Windows API directly.

## Current validation and update history

**2026-10-13 self-evolution engine (autonomous idle learning & capability expansion):** added
`jarvis/self_evolution.py` — a `CapabilityGapDetector`, a persistent scored crash-safe improvement
backlog, an owned idle orchestrator, and a `SafeEvolutionManager` — wired into `actions.py`
(instantiate/start, activity-fed preemption from `submit`, shutdown close), plus `self_evolution`
config and runtime-manifest blocks. **This reuses — not rebuilds — the ~13 existing components** the
request describes: discovery/analysis (`repo_learning.py`/`repo_analysis.py`), sandboxed capability
generation and activation (`repo_abilities.py` `AbilityForge`), the idle style (`anticipation.py`),
Obsidian memory, the Dynamic Island, and the deliberation ledger. New capability: while idle (and not
busy, within RAM/CPU limits), Jarvis mines its own weaknesses (unreliable action kinds, failed
deliberated strategies, repeated requests) into a scored backlog, learns a relevant repository, lets
the forge turn it into a tested command, records it, and shows a small animated **Learning** card on
the Dynamic Island (service `evolve`) that says it is learning **and what** (`Learning: <skill>` →
`Learned: <skill>` → `Learning paused` when you return) — preempting instantly on any user command and
resuming crash-safely from a durable checkpoint. Opt-in gated
self-modification can patch Jarvis's own source only via propose → isolated git worktree → tests →
**explicit approval** → deploy-with-backup → rollback, refusing security/permission files and never
auto-deploying. **13 new unit tests**; the **full suite of 1,635 tests passes (one skip)** and
`python -m jarvis.launcher --offline-check` reports `dependencies_ready` with no new dependency.
**Live (2026-10-13):** the full autonomous idle cycle was driven end-to-end against real GitHub and
the local model. From a seeded capability gap it detected gaps, discovered real repositories
(`un33k/python-slugify` and others via `RepoLearner.search`), **learned and understood one** (17
source modules; the Obsidian `Jarvis Repos/` note and index were written), auto-triggered the ability
forge, and the forge's local model **designed a concrete new capability** ("generate slug": inputs
text/file → output text) recorded in the abilities registry. The forge's subsequent code-generation +
sandboxed test + activation did not finish within the ~7-minute bounded run (the ability reached state
`building`, no activated command yet); that final stage is the existing `AbilityForge` pipeline,
covered separately by `tests.test_repo_abilities`. The **gated self-modification** pipeline was also
exercised end-to-end against the real git repo on a throwaway module (propose → isolated-worktree test
→ approval asked → deploy changed the value → rollback restored it). No microphone or desktop actions
were live-tested; a longer idle window is needed to observe a fully activated forged command. See the
[self-evolution guide](docs/self-evolution.md).

**2026-10-13 deliberation engine (reasoning, opinions, decisions):** added a shared
decision layer (`jarvis/deliberation.py`, a bounded `deliberate` inference op in
`brain_worker.py`, an optional approach hint in `brain.run`, and wiring at the task choke
point and feedback hook in `actions.py`, plus `deliberation` config and runtime-manifest
blocks). For a non-trivial task Jarvis now forms an evidence-based opinion over its existing
systems (cognition memory/reliability, skills), classifies risk (low/moderate/high),
estimates confidence, and — with the default **"speak up only when it matters"** — proceeds
silently, notes a recommendation, or proposes-and-waits only on genuine disagreement or real
ambiguity. It interprets "go ahead / no, try something else / you decide", offers an
alternative on failure without replaying uncertain actions, and records a traceable decision
ledger. High-risk actions still funnel through the single existing approval gate (no
duplicated approvals). **16 new unit tests** cover risk tiers, opinion formation, the
disagreement/ambiguity/agreement decisions, feedback verdicts, heuristic fallback, confidence
calibration and ledger round-trip/rotation; the **full suite of 1,622 tests passes (one
skip)** and `python -m jarvis.launcher --offline-check` reports `dependencies_ready` with no
new dependency. **Live:** the `deliberate` op was driven against the local `qwen3.5:9b` model
and returned well-formed opinions (recommendation, three real alternatives, typed
fact/assumption/prediction claims, confidence ~0.95). Measured latency on this CPU-bound
machine was ~90–108 s per opinion, which exceeds the bounded 20 s task timeout, so in the
live task path here the fast heuristic fallback is used; full model opinions land when
inference is faster (GPU offload) or `deliberation.timeout_seconds` is raised. Microphone and
desktop actions were not live-tested. See the [deliberation guide](docs/deliberation-engine.md).

**2026-10-12 REA reverse-engineer-and-clone bridge:** added an on-demand bridge
(`jarvis/rea_tools.py`, skill `reverse-engineer-clone`, `rea` config and runtime-manifest
blocks, `reverse_engineer` routing and natural-language commands) that ingests a validated
target, runs allowlisted REA CLI analysis under approval, records a reconstruction ledger,
and hands off to the existing project-coding pipeline for a best-effort functional clone
and follow-up edits. **9 new unit tests** cover tool registration, readiness reporting,
target validation (relative/private/runtime-internal rejection), session/ledger lifecycle,
fail-closed analysis without Node/entry, non-allowlisted command rejection, and the
natural-language commands; the touched `tests.test_toolkits`, `tests.test_capabilities`
and `tests.test_tools` suites pass (**59 tests** in the combined run). `python -m jarvis.launcher
--offline-check` reported `dependencies_ready` with an empty missing list and no new Python
dependency. **Live verification:** REA 6.4.0 was installed globally (`npm install --global rea-agents`,
Node v24.14.0), `rea` was configured with the real `node.exe` and `scripts/rea.mjs` paths, and a
full end-to-end run through the bridge (`rea_status` ready → `rea_ingest` → approved `rea_analyze`)
statically analyzed a sample JavaScript application in **~3.8s**, returning **~73 KB of valid REA
JSON evidence** (`predicate rea.javascript-application-analysis`, a 7-node module graph) stored in
the session and reconstruction ledger. A pipe-buffer deadlock in the subprocess runner (large REA
stdout filling the OS pipe) was found and fixed by streaming stdout to a temp-file sink. Native,
Android and website targets still require REA's own external engines (Hopper/Ghidra/IDA, JADX, a
browser), which were not exercised. Both README files, the integration table, the new
[guide](docs/rea-reverse-engineer-clone.md) and attribution (`integrations/rea-upstream/`) were updated.

**2026-09-27 coding curriculum:** completed [100 standalone Python CLI projects](docs/coding-curriculum.md)
with real local inference and executable checks: **69/100 passed**, including
**61 first recorded attempts** and **8 repairs**; **31 failed** within two attempts.
There were **405 actual CLI invocations** across the completed primary attempts.
Ten larger follow-up checks passed **10/10**, and a new invoice calculator through
normal Jarvis coding passed **10/10**, including eight withheld cases, in one inference.
The report preserves all failures, two inference timeouts, interrupted files and protocol changes.

Jarvis now recalls verified failure categories and related fixed examples, applies a
learned check for selected missing Python imports before returning drafts, and ships
**151 metadata records** so the experience survives a fresh checkout. This is
experience memory, **not model-weight training** or guaranteed error elimination.
Run `python -m scripts.training.train_coding --limit 100 --attempts 2` from this directory; larger and transfer
verification commands are in the linked guide. Previously recalled examples are teaching
data and cannot be called unseen tests in later repeated runs. Current project language,
interfaces and permissions govern applicability of the curriculum lessons.

All **386 regression tests passed**; launcher readiness reported `ready` with no
missing requirements. No new dependencies or visible Jarvis UI changes were introduced.
These are live coding checks plus regression/readiness results; microphone, desktop,
real accounts and external MCP providers were not newly live-tested in this curriculum.

**2026-09-27 live task trials:** thirteen real scenarios used the installed local
model, actual repository/Git, scoped disk writes and live Python documentation.
The three-agent investigation completed after a CPU queue timeout fix. The
three-file expense application initially passed **4/10 real CLI cases**; after
explicit failure feedback and a Jarvis-generated repair in a fresh copy,
**10/10 passed**, preserving every CSV input. Earlier source answers and builds
failed; some audit prose remains inaccurate despite keyword checks. The
[complete task/evidence report](docs/real-world-validation.md) preserves those
failures and distinguishes repair success from an autonomous first attempt.
All **376 regression tests passed**; launcher readiness reported `ready` with no
missing requirements. Microphone, desktop and real account/MCP-provider actions
were not live-tested. Both README files and the integration guides were updated.
All **129 local documentation links and anchors** in the updated documentation resolved.

**2026-09-27 agent runtime integration:** all **370 regression tests passed**,
including 23 new runtime tests with real temporary Git/MCP fixtures, timeout,
blocked stdin, oversized/invalid output, cancellation, approval/allowlist gates,
instruction preflight, skills, policy hooks, batches, session resume/fork and
isolated research-agent failures. Launcher readiness reported `ready` with no
missing requirements. These are regression/readiness results, not validation of
real third-party MCP providers or desktop/account actions. The attempted live
headless model smoke check could not connect because Ollama was not running;
live model behavior had not yet been verified at that stage. Subsequent live
trials are recorded in the [live task report](docs/real-world-validation.md).
The fixture-provider smoke check inspected source, preserved project files and
resumed its saved session successfully.
The headless stdio metadata/catalog check passed; all **108 local documentation
links and anchors** across both README files and the new guide resolved.

**2026-09-27 file-task and clarification fix:** all **347 regression tests passed**, including the reported spoken sentence, exact contents, folder questions and answers, option names/numbers/ordinals, expired/invalid choices, cancellation, and uncertain-action blocking. The live Qwen smoke check created and read back two temporary files, including a task continued by a Downloads answer; Explorer launch/observations were simulated, with no real desktop, microphone or account actions. Launcher readiness reported ready with no missing requirements. Both README files document the new behavior and `scripts/verification/verify_clarification.py` reproduces the smoke check.

**2026-09-27 hardware/model review:** actual hardware inspection, six synthetic vision step checks, and live Laya/Qwen agreement and unrelated-action rejection checks passed. All 330 regression tests passed; launcher readiness reported ready with no missing requirements. Current model assignments retained; see the model audit for the scope and timings.

**2026-09-27 autonomous toolkit planning:** all **330 regression tests passed**, including autonomous dispatch coverage for all 37 added toolkit operations with mocked adapters, actual scoped temporary-file reads, bounded result context, configured-tool schemas, failed verification, and unrequested-send rejection. The actual local `qwen3.5:4b` selected research and source-reading tools and replanned from source text into `write_tests` without unnecessary clarification. Launcher readiness passed with no missing dependencies/models; **96 local documentation links/images/anchors passed**. The live planner check executed inference only, with no desktop, web-tool or account actions. All models remain unchanged.

**2026-09-27 relocation validation:** all **317 tests passed** and `python -m jarvis.launcher --check` reported `ready` with an empty missing list. Direct checks confirmed the relative Jarvis-files alias, relocated Jarvis project discovery, and `python -m pip` in both Python environments. This verifies regressions and runtime readiness, not every real app, account operation, or live microphone condition.

**2026-09-27 documentation and follow-up fix:** expanded both README entry points, embedded existing media with provenance, documented current settings/architecture/integrations, and added ongoing documentation requirements. Reviewing the generic project-folder command revealed a remaining hardcoded old folder name; it now uses the configured project roots, with a regression test for a renamed root and a missing first entry. All **318 regression tests passed**, the launcher reported `ready` with no missing assets/dependencies, and all **56 local documentation links, images, and anchors** passed validation.

Earlier implemented work includes streaming speech and direct commands; catalog/project and accessibility controls; local screen-aware planning and coding; Spotify/globe integration; supervisor/checkpoint recovery; adaptive plans and safe alternatives; verified task/UI recall; task dependency checks; sentence speech; the HUD interface; related-code edits and backups; reusable question inference; and the 37 toolkit adapters. Detailed source revisions and historical validation counts remain in the linked integration notes rather than being presented as current reruns.

Historical measurements include approximately 43% less overlay render time in the earlier feature audit and roughly 17% lower warm question latency in a small reusable-worker benchmark. These measure particular components and samples, not an overall task-speed guarantee. See [feature audit](docs/FEATURE_AUDIT.md) and [response speed](docs/gar-response-speed.md) for methods and limitations. Real account-backed toolkit writes were tested with mocked transports; documentation does not claim a live message, event, or repository change occurred.

## Documentation maintenance and attribution

Update this README alongside future changes to features, setup, dependencies, settings, paths, interface, integrations, limitations, or verification. Refresh the parent [repository README](../README.md) when its overview changes. Add current UI media when available; label previews, references and upstream demos accurately. Keep links relative so the documentation works after moving the repository. Date test results and distinguish readiness, regression, synthetic inference, and live checks. These requirements are recorded in [application instructions](AGENTS.md) and [repository instructions](../AGENTS.md).

Reference repositories, retained licenses, and pinned revisions are documented under `docs/` and `integrations/`. Downloaded reference sources do not imply that their entire products run inside Jarvis. The bundled HUD branding/artwork and globe datasets have separate provenance and terms; see [HUD artwork](jarvis/assets/README.md) and [globe data sources](integrations/gods-eye-view-src/gods-eye-view-main/DATA_SOURCES.md). Do not infer a single project-wide license from an upstream reference license.

**2026-09-29 model routing update:** `brain.coder` is set to the locally installed `qwen3-coder:30b` for project code planning/edits and toolkit `write_code`, `improve_code`, and `write_tests` drafts. General task planning, decisions, questions, and vision retain their configured models. Brain setup and model recovery include the coder; missing configured coder models fail coding requests rather than silently switching to another model. The 2026-09-29 regression suite passed 402 tests in the project `.venv`; `python -m jarvis.launcher --check` reported `ready` with no missing assets or dependencies. Model availability was checked with `ollama list`. These are routing, regression, and readiness checks, not a live coding quality benchmark.

**2026-09-29 Obsidian memory update:** Created the local vault and added dated activity notes plus bounded retrieval for questions. The project `.venv` regression suite passed 405 tests, and `python -m jarvis.launcher --check` reported `ready` with no missing assets or dependencies. These are regression and readiness checks, not a live test of continuous desktop activity or answer accuracy.

**2026-09-29 existing-vault connection:** Verified the named Obsidian executable and vault exist, configured `memory.vault` and the Obsidian app launcher, and created `Jarvis Brain.md` plus `Daily/` in the vault without changing its existing files. The 405-test project `.venv` suite passed, launcher readiness reported `ready`, and an integration-check note written to this vault was retrieved successfully. Live desktop capture and answer accuracy still require a running Jarvis session.

**2026-09-29 graph-link follow-up:** Added bidirectional Obsidian links to the existing daily note and automatic links for future daily notes. The Graph view can display these links after reindexing. No Jarvis process was running during this check. The 405-test project `.venv` suite passed and launcher readiness reported `ready`; these verify note-link behavior and startup, not live activity capture.

**2026-09-29 personal-profile memory:** Added a dated personal note to the existing Obsidian vault, linked it to Jarvis Brain, and verified that personal questions retrieve it while an unrelated coding question does not. The vault note remains outside Git. The project `.venv` regression suite passed 406 tests and launcher readiness reported `ready`. This is a retrieval/regression check, not a live spoken-answer check.

**2026-09-29 personalized quick answers:** The project `.venv` regression suite passed 412 tests and `python -m jarvis.launcher --check` reported `ready`. Focused tests exercised the Obsidian profile in the local model prompt, direct greeting/time/date answers without a model call, startup greeting composition, mocked IP weather lookup, saved-city fallback, and cached failure behavior. The direct greeting path completed within one second in the automated test. These are regression/readiness checks; live weather, microphone-to-speech latency, and real startup playback were not verified in this session.

**2026-09-29 everyday bank runtime update:** The project `.venv` regression suite passed 420 tests and launcher readiness reported `ready`. Mocked-service tests covered live-field weather and AQI requests, city time offset, currency rate/date/cache, profile/date/math calculations, and explicit offline behavior. A computed question reached the answer event without Ollama in under one second in an automated worker test. A separate warm direct Ollama API sample (`qwen3.5:4b`, CPU, `think: false`, 80-token cap) took 3.67 seconds; this is one model measurement, not full voice latency. The local environment's proxy rejected live Open-Meteo and Frankfurter requests, so those integrations were not verified live. The five-second target remains unverified for the entire bank.

**Dynamic Island UI (2026-09-30):** Replaced the circular HUD and large command center with a compact black island, 420 ms size transitions, active status bars and temporary answer cards. Clicking opens compact controls with settings on demand. Firecrawl research covered the requested MacDynamic-Island repository, React Bits, SmoothUI and Motion; the native Tk implementation adds no React/Electron dependency and copies no upstream component code. All 432 regression tests passed; hidden UI startup/shutdown and rendered preview generation passed without microphone capture, startup speech or vault writes. Launcher readiness reported `ready`. Animation frame rate and live voice/tasks were not benchmarked. [Design, controls, sources and previews](docs/dynamic-island.md).
## F5-TTS voice (2026-10-14 IST)

An [F5-TTS integration](docs/f5-voice.md) adds reference-conditioned English speech,
automatic reference-style selection, native crossfades and incremental audio
delivery through the existing cancellable player. Setup uses a separate environment.
A 9.85-second reference from the user-supplied YouTube source is configured and
agrees with local Whisper transcription. F5 with CUDA is now selected; restart
Jarvis to apply it. One GPU sample generated 3.861 seconds of audio in 6.218 seconds
at 32 steps and peaked at 814 MiB reserved VRAM. That historical sample used
complete-reply buffering; current playback starts after the first chunk and
can have gaps if synthesis cannot keep up. Automatic pacing is
enabled; stronger emotional delivery needs additional style references. 80 selected
voice, launcher, recovery and GPU scheduler regression tests passed. Full launcher
readiness was `ready`, and real warm-worker queue/Stop checks passed without speaker
playback. This uses zero-shot conditioning; weights have not been fine-tuned.
Human listening comparison and full microphone-to-output latency remain unverified.
Native recovery also has a guarded complete-file alternative: after repeated rejected no-change Edit inferences with failing checks, it may regenerate one currently read, assigned implementation of at most8KB. It supplies the complete existing source as data, restricts the Write schema to that path, excludes tests and keeps interface/scope/read-hash/check guards. A confirmed save resets this inference counter. Two focused fixtures passed; affected five-module suite **149 passed in 277.18s**, plus the final prompt-specific check **one passed in 2.75s** (overlapping checks, not additive). This is model regeneration, not supervisor-authored application code or a proven live repair.


2026-10-26 validated continuation: **132 affected native/validation/workload/structured-output regressions passed in138.890s** (.jarvis-runtime/repair-traceback-contract-final2.log), including the real deep-frame repair and frozen-test preservation. Compileall and git diff --check passed;545 README local links resolve. Final launcher check still reports DockerEngineUnavailable only, with Ollama and LocalGithub available. Fresh production GUI request uses the validated source; log .jarvis-runtime/autonomous-gui-traceback-contract-fresh.log. Source is frozen during this trial. Physical GUI and full release gates remain open.


2026-10-26 GUI follow-on: the fresh model-generated GUI unittest called persistent mainloop in setUp before assertions. A new draft guard rejects this blocking pattern and directs bounded event processing; existing frozen tests remain unchanged. The affected regression rerun is pending; current trial will be retired after verification. GUI acceptance remains open.


2026-10-26 verification update: **133 affected regressions passed** after the GUI mainloop draft guard. The obsolete trial exited after graceful cancellation; its four generated files and frozen tests are retained unchanged. A fresh production GUI trial is running with validated source. Physical GUI and release acceptance remain open.


2026-10-26 dependency API recovery: a fresh frozen GUI test used an unsupported tkinter.Event keyword constructor. Jarvis now checks identifiable Tkinter constructor calls against installed stdlib signatures before freezing new tests, without executing project code. Targeted regression passed; the broader suite is running. Existing trial files/tests remain preserved and graceful cancellation was requested. Full GUI acceptance remains open.


2026-10-26 latest verification: **134 affected regressions passed** for dependency API validation, bounded event processing, traceback reads and existing protections. The obsolete trial exited after graceful cancellation with frozen tests unchanged. One fresh production GUI request is running on validated source. Independent GUI and full release acceptance remain open.


2026-10-26 modular GUI continuation: new GUI test drafts reject mocked window roots. Structural checks now follow declared owned UI modules while retaining the complete GUI requirements; a launch without a real root still fails. Latest production trial stopped at its repeated-rejection bound with all five generated files and frozen tests retained. Targeted checks and all12GUI edit regressions pass; broader affected regression is pending. GUI and release acceptance remain open.


2026-10-26 modular GUI verification: **148 affected tests passed**, followed by **12 overlapping GUI edit tests** for the final dotted-import correction. Compilation/diff checks passed. No independent GUI acceptance yet; the next trial uses real-root test guards and checks structural GUI requirements across owned modules.


2026-10-26 toolkit API validation now also checks identifiable instance methods, preventing fabricated Event.generate calls before GUI tests freeze. All four preserved bad-test categories are rejected by the revised gate with source unchanged. Targeted regression passed; broader verification is pending. The obsolete live trial is being gracefully cancelled with its saved files retained. GUI/release acceptance remains open.


2026-10-26 GUI runtime continuation: Jarvis generated its modular GUI and fixed entry styling through an owned traceback slice, then stopped at bounded repeated ineffective clear edits. The compact test summary had omitted direct state assertions and aliased widget APIs; this is now repaired, with imported-module repair focus. Targeted tests pass; broader verification is running. An exact generated checkpoint is retained for production repair with frozen tests unchanged. GUI acceptance remains open.


2026-10-26 preserved-input repair: explicit instructions to preserve existing files are no longer misread as generated-output requirements; preserved input hashes remain checked. The retained model-generated follow-up now passes all6original calculator tests; GUI tests still fail at a missing buttons interface. Final affected regression is running before restarting production repair. Original tests and requirements remain unchanged; independent GUI acceptance is open.


2026-10-26 latest: **155 affected regressions passed**. Explicitly preserved files remain readable but are excluded from write grammar and rejected before mutation; byte drift stops the worker. A production UI-only repair now uses the retained core6/6passing checkpoint with core, entrypoint, tests and requirements frozen. Independent GUI and release acceptance remain open.


2026-10-26 latest diagnosis verification: **158 affected regressions passed**. A bounded Python source observer now supplies symbol spans and permits up to two complementary read windows before an edit, preserving distinct failure causes and all frozen-source guards. The current production UI repair has exercised the extra-read path; calculator6/6passes, GUI stillfails. Physical desktop runtime and independent GUI/release acceptance remain open.


2026-10-26 latest: **159 affected regressions passed**. Repair prompts now prioritize the earlier runtime exception and quote its actual frozen test, retaining remaining failures. A clarified production UI repair permits legitimate callback fixes while preserving the toolkit, tests, core and source boundaries. Independent GUI/physical/release acceptance remains open.
