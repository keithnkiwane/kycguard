# KYCGuard: real public data benchmark (OFAC SDN list)

Engine commit tested: `3f9bf7277738b1990c398e5095ff3b1d20b9984f`. Thresholds: repo defaults (`Config()`, digest `8a0b9c866dda`, name threshold 0.86). Nothing was tuned.

## Data

| Item | Value |
|---|---|
| Watch list | U.S. Treasury OFAC Specially Designated Nationals (SDN) list |
| Sources | https://www.treasury.gov/ofac/downloads/sdn.csv and https://www.treasury.gov/ofac/downloads/alt.csv (aliases) |
| Downloaded | 2026-12-19 |
| SDN rows | 19,636 |
| SDN individuals with a usable date of birth | 7,304 (6,615 full DOB, 689 year-only) |
| Alias names of those individuals | 8,118 |
| Watch-list entries screened against | 15,422 (primary names + aliases) |
| Clean names | U.S. SEC company tickers, https://www.sec.gov/files/company_tickers.json (downloaded 2026-12-19) |

Individuals without a DOB, or with "circa"/range DOBs, are skipped because KYCGuard never treats a name alone as a hit.

## Command

Run from the repository root:

```bash
bash benchmarks/download_data.sh
python benchmarks/prepare_ofac.py
python benchmarks/benchmark_kycguard_ofac.py
```

`benchmarks/download_data.sh` writes raw downloads to `benchmarks/data/` (gitignored). `benchmarks/prepare_ofac.py` writes the prepared watch list to `benchmarks/data/ofac_sdn_individuals.csv` (gitignored). A fresh benchmark run writes generated files to `benchmarks/results/` (gitignored): `kycguard_ofac_results.json` and `kycguard_ofac_probes.csv`. The committed summary used for this report is `benchmarks/kycguard_ofac_results.json`.

500 applicants: a seeded random sample (seed 20261219) of 100 per group. Every applicant is screened against the full list of 15,422 names.

## Results (from `benchmarks/kycguard_ofac_results.json`)

| Group | Applicants | Sanctions hits on the correct SDN entry | Rate |
|---|---|---|---|
| A. Exact primary name + listed DOB | 100 | 100 | recall 100% |
| B. OFAC alias + listed DOB, with that alias row held out of the list | 100 | 70 | recall 70% |
| C. Primary name with word order reversed + listed DOB | 100 | 100 | recall 100% |
| D. Listed name + DOB moved 7 years (same name, different person) | 100 | 0 hits | false-positive rate 0%; all 100 logged as cleared near-matches |
| E. Real SEC company names (clean) | 100 | 0 hits | false-positive rate 0% |

Overall: 270 of 300 listed probes caught on the correct entry (recall 90.0%); 0 of 200 non-listed probes flagged (false-positive rate 0.0%); precision 100%. Runtime 61.0 s on 8 worker processes (the unchanged `match_list` runs in parallel; results do not depend on worker count).

## What this proves

- On real OFAC names, exact and reordered names are caught, and the date-of-birth rule clears people who share a listed name but have a different DOB.
- Alias screening is the weak spot: 30 of 100 held-out aliases were missed. Many OFAC aliases are genuinely different names (for example alias "Dawood HASSAN" for primary "Dawood IBRAHIM"), which name similarity cannot link. Others are transliteration variants below the 0.86 threshold (alias "Abdulwahhab Mohammed Abdulrahman AL-HUMAIKANI" vs primary "'Abd al-Wahhab Muhammad 'Abd al-Rahman AL-HUMAYQANI"). A deployment should screen aliases as separate list rows, which is how group B was set up before the hold-out.

## Caveats

- The probes are built from the list itself, so this measures matching behaviour, not real onboarding traffic.
- Document fields (ID number, check digit, dates, selfie/OCR scores) are fixed valid placeholders because the public sources have no identity documents. They only keep document checks quiet.
- SEC company names got a fixed placeholder DOB (1980-06-15). Year-only list entries are probed with 15 June of that year.
- 100 applicants per group is a small sample; treat the rates as indicative.
