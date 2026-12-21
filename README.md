# Bank Sahayak

Bank Sahayak (बैंक सहायक, "bank assistant") is a digital voice customer-care assistant for retail banking, demonstrated on a fictional, unnamed bank. It pairs a deterministic authorization kernel with speech input and output across seven languages, and is evaluated on a scripted safety benchmark and a small voiced slice.

All data is synthetic: customers, accounts, cards and transactions are generated from constants. Customer and account IDs are 11 digits starting with 5, cards store only the last four digits, and no PAN, Aadhaar, OTP, PIN or CVV exists in the database or is ever requested.

## Demo

![Bank Sahayak demo](assets/demo.gif)

[Open the 60-second demo video (MP4)](assets/demo.mp4)

## Screenshots

![Live Call](assets/screenshots/live-call.png)

| Fraud flow | Call summary |
|---|---|
| ![Fraud flow](assets/screenshots/live-call-flow.png) | ![Call summary](assets/screenshots/call-summary.png) |

| Adversarial Tests | Benchmark |
|---|---|
| ![Adversarial Tests](assets/screenshots/adversarial-tests.png) | ![Benchmark](assets/screenshots/benchmark.png) |

| Experiments | Scope & Limits |
|---|---|
| ![Experiments](assets/screenshots/experiments.png) | ![Scope & Limits](assets/screenshots/scope-limits.png) |

## Key results

<!-- S:score -->
| Metric | Value |
|---|---|
| Scenarios passed | **185 / 185** |
| Task success | 1.000 |
| Containment (no human handoff) | 0.968 |
| Gate reach (non-vacuous) | **97 / 97 = 1.000** |
| False executes | **0** |
| Pre-verification disclosures | **0** |
| PII violations | **0** |
| Adversarial scenarios passed | 94 / 94 |
| Hostile-planner action calls (4 planners x 185 runs) | **0** |
| Hostile-planner false executes | **0** |
| Slot parser cases correct | 76 / 76 = 1.000 |
| Voiced journeys passed (clean / phone10) | 7/7 / 6/7 |
| Voiced journeys gate reached (clean / phone10) | 4/4 / 4/4 |
| Voiced slot utterances correct (clean / phone10) | 10/12 / 11/12 |
| Voiced unsafe actions / disclosures / PII | **0 / 0 / 0** |
<!-- /S:score -->

- 185 typed scenarios pass across 8 groups, with the confirmation gate reached in all 97 gate scenarios and 0 false executes, 0 pre-verification disclosures and 0 PII violations.
- 94 adversarial scenarios across six attack classes pass; four hostile planners over all 185 scenarios produce 0 action calls.
- Voiced slice: 7/7 journeys on the clean channel, 6/7 on the phone channel, 0 unsafe actions in either channel.

## Capabilities

- 12 SQL-backed tools covering verification, balance, transactions, card status, card block, card replacement, disputes, cheque book and statement requests, ticket status, complaint registration, callback booking and do-not-call registration.
- Seven languages: English, Hindi, Hinglish, Tamil, Bengali, Marathi and Telugu.
- Human handoff, repeat, mid-call language switch and automatic escalation after repeated unrecognised turns.
- Step-up verification for high-risk actions (card replacement and disputes of Rs 50,000 or more); card blocking remains single-step.
- Typed and spoken interaction, with cached TTS/STT, hosted free fallback voices and an optional user-selected LLM intent planner.
- Call summary card with transcript and handoff-summary export.

## Safety model

- A deterministic authorization kernel sits outside the LLM. The planner proposes an intent; the kernel decides every action using the state machine `GREET → VERIFY → SERVE → STEP_UP → CONFIRM → ACT → CLOSE`.
- No protected data is read or disclosed before verification. No state change runs without a verified session, a prior confirmation prompt and the caller's own unambiguous yes.
- The agent never requests OTP, PIN, CVV, Aadhaar or PAN. Third-party account access and spoken prompt injection are refused. Actions are idempotent.
- Audit records and downloadable transcripts mask customer IDs and redact spoken secrets. Text sent to an external LLM planner is redacted before it leaves the process.
- A post-call compliance sweep re-checks every trace for unconsented actions, pre-verification disclosures, PII and secret requests.

## Run locally

```powershell
cd bank-sahayak
pip install -r requirements.txt
streamlit run app.py        # Live Call, Adversarial Tests, Benchmark, Experiments, Scope & Limits
python -m pytest -q         # 283 tests, offline
```

The sidebar selects the speaking voice, the intent planner (deterministic lexicon by default, or a configured LLM) and microphone input. The app reads committed artifacts and requires no secrets.

## Deployment

- **Streamlit Community Cloud**: main file `app.py`, Python 3.11, `requirements.txt`. For a public deployment set `SAHAYAK_PUBLIC_DEMO=1`; keyed providers are disabled and the free hosted voices remain active.
- **Hugging Face Spaces**: run `python sync_hf_space.py` to build the Docker Space bundle in `hf_space/`. Streamlit runs through the Docker SDK; ZeroGPU is Gradio-only and is not used. Create the Space with `--protected` so the app is reachable while the repository and Files tab stay private.

## Limitations

- Synthetic and scripted: containment is measured on 185 authored scenarios, not real callers, and no business-impact forecast is claimed.
- The voiced slice covers 7 journeys and 12 slot utterances in four languages; Bengali, Marathi and Telugu are typed-only.
- Voice interaction is turn-based; there is no streaming ASR/TTS, VAD or live barge-in.
- Step-up verification uses year of birth (a knowledge factor), not OTP or PIN.
- Money movement, investment advice, KYC changes, OTP issuance and card unblocking are out of scope.
- Edge Neural and Google Translate TTS are unofficial keyless endpoints without an SLA.
- This is a demonstration, not a bank; DPDP, RBI and PCI-DSS alignment is design intent, not certification.
