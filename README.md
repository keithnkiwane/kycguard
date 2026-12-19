# KYCGuard

KYC screening for bank and fintech onboarding. It checks each applicant's document, screens them against sanctions and PEP lists, finds duplicate identities and shared-phone fraud rings, and gives analysts a ranked queue where every flag carries its evidence.

**Detection is deterministic code. An LLM only drafts the analyst's case note, and a validator throws the note away if it drops or invents a finding. People make every decline decision.**

All data in this repository is **synthetic**: invented people and invented watch lists. Nothing here is real sanctions, PEP or customer data.

## The problem

A bank onboarding thousands of customers a week needs to catch forged documents, listed people and fraud rings without burying analysts in false alarms. Two common shortcuts both fail:

- **Exact name matching** misses anyone whose name is spelled differently from the list (Mohammed / Muhammad, reordered names, dropped middle names).
- **Fuzzy name matching alone** catches those people but flags thousands of innocent customers who merely share a common name, because it never checks date of birth.

Every false alarm costs analyst time and every miss is a compliance incident. KYCGuard's job is to get both numbers down at once.

## Results

Same four checks for every system (sanctions, PEP, expired document, underage), because the baselines implement only those. The **holdout** was generated from its own seed and scored **once**, after the settings were frozen (`reports/holdout_lock.json`).

| Holdout (2,173 synthetic applicants) | Risky applicants approved | Clean applicants flagged | Analyst queue |
|---|---|---|---|
| **KYCGuard** | **3 / 122 (2.5%)** | **0 / 2,051 (0.0%)** | **119** |
| Exact name match | 64 / 122 (52.5%) | 84 / 2,051 (4.1%) | 142 |
| Fuzzy name only (no DOB check) | 3 / 122 (2.5%) | 251 / 2,051 (12.2%) | 370 |

Read this honestly: fuzzy-name-only catches as many risky people as KYCGuard. What KYCGuard adds is **not drowning analysts**: the date-of-birth agreement rule clears 251 innocent look-alikes, and every cleared near-match is logged with the reason.

With all nine checks on the holdout: 35 of 389 risky applicants approved (9.0%), 15 of 1,784 clean applicants flagged (0.8%). Per-check precision, recall and 95% Wilson intervals are in [`reports/results.md`](reports/results.md).

| Check | Holdout recall | Holdout precision | Note |
|---|---|---|---|
| sanctions_match | 94.4% (17/18) | 100% | 95% CI 74% to 99%: only 18 cases |
| pep_match | 92.9% | 100% | |
| duplicate_identity | 94.3% | 100% | |
| shared_contact_ring | 77.1% | 100% | misses rings that share one address |
| face_mismatch | 92.0% | 73.0% | threshold tradeoff, sweep below |
| low_quality_document | 68.4% | 100% | weakest check |
| expired, underage, mrz_invalid | 100% | 100% | deterministic rules |

Dataset results were consistent across the easy dev set, the hard dev set and the holdout, so there is no sign the settings were overfit to the set I tuned on. Easy dev is perfect (0 missed, 0 false alarms) which is expected and should not be quoted as a headline.

### Face-match threshold (a tradeoff, not a bug)

| face_min | Precision | Recall (holdout) |
|---|---|---|
| 0.55 | 100% | 80.0% |
| **0.60 (chosen)** | 73.0% | 92.0% |
| 0.65 | 46.7% | 100% |
| 0.70 | 33.6% | 100% |

The threshold was chosen on hard_dev. A bank would set it from its own cost of a false alarm versus a missed mismatch.

## How it works

```
applicants ──> document checks ─┐
               (ICAO 9303 check digits, expiry, age, OCR and selfie confidence)
            ──> list screening ─┤   fuzzy name + DOB/nationality agreement, near-misses cleared with a reason
            ──> duplicates ─────┤   same person applying twice
            ──> rings ──────────┘   many unrelated people on one phone (households excluded)
                     │
              policy: hard findings -> REJECT_RECOMMENDED, soft -> REVIEW, none -> APPROVE
                     │
        case note (LLM drafts, validator checks, template fallback) ──> case manager ──> hash-chained audit log
```

Design decisions:

- **The LLM never decides.** It writes a note. The note must cite every finding code, add none, and state the exact recommendation, or it is replaced by a deterministic template and the fallback is logged.
- **A name match alone is never a hit.** Date of birth (or birth year plus nationality for year-only list entries) must agree. Otherwise the near-match is cleared and the reason recorded.
- **Nothing is declined by the system.** A sanctions match can only be escalated to compliance (declining can tip the person off). Overriding a reject recommendation needs a different second reviewer and a written reason.
- **Households are not rings.** Same phone and same address is a family; same phone across different addresses is a ring.
- **The audit log holds no personal data.** Writing a name, date of birth, phone or address to it raises an error. Any edit, deletion or reorder breaks the hash chain, and `verify()` reports the first bad entry.
- **Unreadable input goes to a person, never to approval.** A garbled date or number becomes an `invalid_data` finding.

## What broke along the way

1. First eval showed duplicate-identity false positives: two applicants derived from the same watch-list entry looked like duplicates. They *were* the same person. The generator's ground truth was wrong; fixed.
2. Ring precision was 60.7% because real households (same phone, same address) were flagged. Added the household rule. Recall on rings then dropped, because some rings share one agent-shop address. That limitation is kept and published.
3. The fuzzy baseline compared birth years, not exact ages, and made itself look worse. Fixed with a proper age calculation.
4. The first comparison scored KYCGuard on nine checks against baselines that do four. Unfair. Added the same-scope table above.

## Limits (read before quoting any number)

- **Synthetic data written by the same author as the engine.** The generator injects name variants, swapped date parts and shared-address rings that the engine was built to handle. Real data will be messier. Treat these results as evidence the method works, not as production accuracy.
- **Rings that share an address are missed** (holdout ring recall 77%).
- **Document quality recall is 68%** and was not tuned.
- **Face match and OCR scores are inputs**, not computed here. A real deployment plugs in a vendor.
- **Watch lists are invented.** Real use needs licensed sanctions and PEP data and legal review.
- **The Anthropic and OpenAI-compatible provider classes are not tested against live endpoints.** The mock provider is the tested path. The validator and fallback are tested with hostile outputs.
- **Analyst workload uses an assumed 12 minutes per case.** It is an assumption, labeled as such, not a measurement.
- **The rate limiter is per server instance** (in memory) and therefore best effort on serverless hosting.

## Run it

```bash
python -m pytest tests -q          # 43 tests
python -m kycguard.evals           # reproduces dev and hard_dev (holdout is locked)
python scripts/serve.py            # http://localhost:8000
python scripts/run_pipeline.py     # screen, draft notes, decide cases, verify audit chain
```

Python 3.10+. **No third-party runtime dependencies** (standard library only). `pytest` is needed for tests.

### API

```bash
curl "localhost:8000/api/sample?n=50&seed=1" > sample.json
curl -X POST --data @sample.json "localhost:8000/api/screen?notes=1"
```

Accepts JSON or CSV, up to 500 applicants and 1 MB per request. Uploaded files are processed in memory and not stored by the application; the hosting platform keeps its own standard request logs.

### LLM notes

Set `KYC_LLM_PROVIDER` to `anthropic` or `openai-compatible` (see `.env.example`). Default is the offline mock.

### Deploy to Vercel

```bash
vercel --prod        # vercel.json routes everything to api/index.py
```

Add any API keys as Vercel environment variables, never in the repo. Vercel's Hobby plan is for non-commercial use, so check its terms before real clients use it.

## Layout

```
kycguard/   mrz, names, policy, config, generate, engine, audit, agent, casework, evals, web, server
api/        Vercel entry point
scripts/    serve.py, run_pipeline.py
tests/      43 tests (checks, audit tamper detection, agent validation, case rules, web security)
reports/    results.json, results.md, holdout_lock.json
```

## Real Public Data Benchmark

KYCGuard's unchanged screening (match_list, default thresholds) was run against the real U.S. Treasury OFAC SDN list (https://www.treasury.gov/ofac/downloads/sdn.csv and aliases https://www.treasury.gov/ofac/downloads/alt.csv): 15,422 SDN individual names and aliases. 500 sampled applicants (seed 20261219, 100 per group).

| Group | Result |
|---|---|
| Exact primary name + listed DOB | 100/100 caught |
| Reordered primary name + listed DOB | 100/100 caught |
| OFAC alias + listed DOB, that alias row held out of the list | 70/100 caught |
| Listed name, DOB moved 7 years | 0/100 flagged (all cleared as near-matches) |
| Real SEC company names (clean) | 0/100 flagged |

Overall recall 270/300 (90.0%), false positives 0/200. Held-out aliases are the weak spot, since many OFAC aliases are different names or distant transliterations. Details: [benchmarks/REPORT.md](benchmarks/REPORT.md).
