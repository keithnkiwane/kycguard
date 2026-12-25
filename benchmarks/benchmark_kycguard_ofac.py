"""KYCGuard on the real public U.S. Treasury OFAC SDN list.

Watch list : OFAC SDN individuals with a usable DOB (primary names + aliases from alt.csv).
Probes     : applicants built from those same public records, in five groups:
  A exact        primary name + the DOB on the list
  B alias        an OFAC alias (a.k.a./f.k.a./n.k.a.) + the DOB on the list, with THAT alias row removed
                 from the watch list, so the hit must come from the primary name or another alias of the
                 same SDN entry (a real spelling/alias generalisation test, not a self-match)
  C reordered    primary name with its word order reversed + the DOB on the list
  D lookalike    primary name + a DOB moved by 7 years (same name, different person)
  E clean        real SEC-registered company names (company_tickers.json), none of which is an SDN name

Sampling: each group is a seeded random sample (seed 20261219) of N_PER_GROUP records, so the run is
lean (a few hundred applicants) and exactly reproducible. Every sampled applicant is screened against
the FULL list of SDN individual names and aliases; the watch list itself is not sampled.
Speed: applicants are independent, so they are screened in parallel worker processes. Each worker runs the
unchanged KYCGuard match_list with default thresholds; results do not depend on the worker count.

Document fields (id number, check digit, issue/expiry, selfie/OCR scores) are filled with fixed VALID
placeholder values, because neither public source has identity documents. They only stop the document
checks from firing; the sanctions decision comes only from name + DOB.
Engine thresholds are the repo defaults (Config()); nothing is tuned.

Run from the repository root (after the download and prepare steps):
  bash benchmarks/download_data.sh
  python benchmarks/prepare_ofac.py
  python benchmarks/benchmark_kycguard_ofac.py

A run writes generated files to benchmarks/results/ (gitignored):
  kycguard_ofac_results.json, kycguard_ofac_probes.csv
The committed summary used by REPORT.md is benchmarks/kycguard_ofac_results.json.
"""
import json
import os
from multiprocessing import Pool
import random
import sys
import time
from datetime import date
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE  # data/ and generated results/ live next to this script
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from kycguard import mrz  # noqa: E402
from kycguard.config import Config  # noqa: E402
from kycguard.engine import match_list  # noqa: E402
from kycguard.names import normalize  # noqa: E402

DATA = ROOT / "data"
CLEAN_DOB = "1980-06-15"   # fixed placeholder DOB for SEC company names (companies have no DOB)
N_PER_GROUP = 100   # 5 groups x 100 = 500 applicants
SEED = 20261219


def doc_fields(i):
    num = f"D{i:08d}"
    return {"id_number": num, "id_check_digit": str(mrz.check_digit(num)), "id_issue_date": "2022-01-01",
            "id_expiry_date": "2031-01-01", "selfie_match": 0.95, "doc_ocr_confidence": 0.95}


def probe_dob(dob, prec):
    return dob if prec == "full" else f"{dob}-06-15"


def shift_years(dob, prec, years=7):
    if prec == "full":
        d = date.fromisoformat(dob)
        try:
            return d.replace(year=d.year + years).isoformat()
        except ValueError:  # 29 Feb
            return d.replace(year=d.year + years, day=28).isoformat()
    return f"{int(dob) + years}-06-15"


_ENTRIES = None
_CFG = None


def _init(entries, cfg):
    global _ENTRIES, _CFG
    _ENTRIES, _CFG = entries, cfg


def _screen(job):
    i, p, docs = job
    a = {"applicant_id": f"P{i:06d}", "full_name": p["full_name"], "dob": p["dob"], "nationality": "", **docs}
    entries = _ENTRIES
    if p["group"] == "B_alias":  # hold out this exact alias row from the watch list
        entries = [e for e in entries if not (e["id"].split("|")[0] == p["truth_ent"] and e["kind"] != "primary"
                                              and e["name"] == p["full_name"])]
    f, c = match_list(a, entries, _CFG, "sanctions_match")
    hit_ents = sorted({x["evidence"]["entry"].split("|")[0] for x in f})
    return {**p, "applicant_id": a["applicant_id"], "sanctions_hit": int(bool(f)),
            "hit_correct_entry": int(p["truth_ent"] in hit_ents) if p["truth_ent"] else 0,
            "hit_entries": ";".join(hit_ents), "cleared_near_matches": len(c),
            "cleared_reasons": ";".join(sorted({x["reason"] for x in c}))}


def main():
    t0 = time.time()
    lst = pd.read_csv(DATA / "ofac_sdn_individuals.csv", dtype=str, keep_default_na=False)
    prim = lst[lst.name_kind == "primary"].reset_index(drop=True)
    ali = lst[lst.name_kind != "primary"].reset_index(drop=True)
    entries = [{"id": f"{r.id}|{r.name_kind}|{k}", "name": r.name, "kind": r.name_kind, "list": "OFAC-SDN", "dob": r.dob,
                "dob_precision": r.dob_precision, "nationality": r.nationality} for k, r in enumerate(lst.itertuples())]
    entry_ent = {e["id"]: e["id"].split("|")[0] for e in entries}
    cfg = Config()

    rng = random.Random(SEED)

    def samp(df):
        idx = sorted(rng.sample(range(len(df)), min(N_PER_GROUP, len(df))))
        return df.iloc[idx]

    s_exact, s_alias, s_re, s_look = samp(prim), samp(ali), samp(prim), samp(prim)
    probes = []
    for r in s_exact.itertuples():
        probes.append(dict(group="A_exact_primary", full_name=r.name, dob=probe_dob(r.dob, r.dob_precision),
                           truth_ent=r.id, prec=r.dob_precision))
    for r in s_alias.itertuples():
        probes.append(dict(group="B_alias", full_name=r.name, dob=probe_dob(r.dob, r.dob_precision),
                           truth_ent=r.id, prec=r.dob_precision))
    for r in s_re.itertuples():
        probes.append(dict(group="C_reordered", full_name=" ".join(r.name.split()[::-1]), dob=probe_dob(r.dob, r.dob_precision),
                           truth_ent=r.id, prec=r.dob_precision))
    for r in s_look.itertuples():
        probes.append(dict(group="D_same_name_other_dob", full_name=r.name, dob=shift_years(r.dob, r.dob_precision),
                           truth_ent=r.id, prec=r.dob_precision))
    sec = json.loads((DATA / "sec_tickers.json").read_text())
    listed_tokens = {tuple(sorted(normalize(n))) for n in lst.name}
    clean, seen = [], set()
    for v in sec.values():
        t = v["title"].strip()
        key = tuple(sorted(normalize(t)))
        if not key or key in seen or key in listed_tokens:
            continue
        seen.add(key)
        clean.append(t)
        if len(clean) >= N_PER_GROUP:
            break
    for t in clean:
        probes.append(dict(group="E_clean_sec_company", full_name=t, dob=CLEAN_DOB, truth_ent="", prec=""))

    jobs = [(i, p, doc_fields(i)) for i, p in enumerate(probes)]
    workers = min(8, os.cpu_count() or 1)
    with Pool(workers, initializer=_init, initargs=(entries, cfg)) as pool:
        rows = pool.map(_screen, jobs, chunksize=4)
    res = pd.DataFrame(rows)
    out = HERE / "results"  # generated; gitignored. Committed summary: HERE / "kycguard_ofac_results.json"
    out.mkdir(exist_ok=True)
    res.to_csv(out / "kycguard_ofac_probes.csv", index=False)

    groups = {}
    for gname, g in res.groupby("group"):
        d = {"probes": int(len(g)), "sanctions_hits": int(g.sanctions_hit.sum())}
        if gname.startswith(("A", "B", "C")):
            d["hit_on_correct_sdn_entry"] = int(g.hit_correct_entry.sum())
            d["recall"] = round(float(g.hit_correct_entry.mean()), 4)
            d["recall_full_dob_entries"] = round(float(g[g.prec == "full"].hit_correct_entry.mean()), 4)
            d["recall_year_only_entries"] = round(float(g[g.prec == "year"].hit_correct_entry.mean()), 4) if (g.prec == "year").any() else None
            d["missed"] = int((g.hit_correct_entry == 0).sum())
        else:
            d["false_positive_rate"] = round(float(g.sanctions_hit.mean()), 4)
            d["probes_with_cleared_near_match"] = int((g.cleared_near_matches > 0).sum())
        groups[gname] = d
    pos = res[res.group.str[0].isin(list("ABC"))]
    neg = res[res.group.str[0].isin(["D", "E"])]
    tp, fn = int(pos.hit_correct_entry.sum()), int((pos.hit_correct_entry == 0).sum())
    fp = int(neg.sanctions_hit.sum())
    summary = {
        "engine": "KYCGuard", "engine_commit": None,
        "watchlist": {"source": "U.S. Treasury OFAC SDN list", "sdn_csv": "https://www.treasury.gov/ofac/downloads/sdn.csv",
                      "alt_csv": "https://www.treasury.gov/ofac/downloads/alt.csv",
                      "sdn_individuals_with_usable_dob": int(len(prim)), "alias_names": int(len(ali)),
                      "list_entries_screened_against": len(entries)},
        "workers": workers,
        "sampling": {"seed": SEED, "per_group": N_PER_GROUP, "note": "seeded random sample of probes; full SDN individual list used as the watch list"},
        "clean_names_source": "U.S. SEC company tickers, https://www.sec.gov/files/company_tickers.json",
        "config": cfg.as_dict(), "config_digest": cfg.digest(),
        "groups": groups,
        "overall": {"listed_probes": int(len(pos)), "caught_on_correct_entry": tp, "missed": fn,
                    "recall": round(tp / len(pos), 4),
                    "non_listed_probes": int(len(neg)), "false_positives": fp,
                    "false_positive_rate": round(fp / len(neg), 4),
                    "precision": round(tp / (tp + fp), 4) if tp + fp else None},
        "runtime_seconds": round(time.time() - t0, 2),
    }
    import subprocess
    summary["engine_commit"] = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    (out / "kycguard_ofac_results.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
