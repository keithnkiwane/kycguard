"""Parse the real U.S. Treasury OFAC SDN list (sdn.csv + alt.csv) into KYCGuard watch-list entries.

Only SDN *individuals* with a usable date of birth are used, because KYCGuard never treats a name
match alone as a hit: the date of birth (or birth year) must agree too.

Run from the repository root (after bash benchmarks/download_data.sh):
  python benchmarks/prepare_ofac.py

Reads benchmarks/data/sdn.csv and benchmarks/data/alt.csv (gitignored downloads).
Output: benchmarks/data/ofac_sdn_individuals.csv (gitignored; one row per name: primary name or alias)."""
import csv
import re
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

DATA = Path(__file__).resolve().parent / "data"
csv.field_size_limit(10**9)

sdn = pd.read_csv(DATA / "sdn.csv", header=None, encoding="latin-1", dtype=str, keep_default_na=False)
sdn.columns = ["ent_num", "name", "type", "program", "title", "call_sign", "vtype", "tonnage", "grt",
               "vflag", "owner", "remarks"]
alt = pd.read_csv(DATA / "alt.csv", header=None, encoding="latin-1", dtype=str, keep_default_na=False)
alt.columns = ["ent_num", "alt_num", "alt_type", "alt_name", "alt_remarks"]


def reorder(name: str) -> str:
    """OFAC writes individuals as 'SURNAME, Given names'. Turn into 'Given names SURNAME'."""
    name = name.strip()
    if "," in name:
        last, first = name.split(",", 1)
        return f"{first.strip()} {last.strip()}".strip()
    return name


def parse_dob(remarks: str):
    """Return (dob, precision) from the remarks, or None. Uses the first DOB listed."""
    m = re.search(r"DOB ([^;]+)", remarks or "")
    if not m:
        return None
    d = m.group(1).strip().rstrip(".").strip()
    try:
        return datetime.strptime(d, "%d %b %Y").date().isoformat(), "full"
    except ValueError:
        pass
    if re.fullmatch(r"\d{4}", d):
        return d, "year"
    return None  # 'circa 1951', ranges such as '1957 to 1959', etc. are skipped


ind = sdn[sdn.type.str.strip() == "individual"]
rows, skipped_nodob, skipped_other = [], 0, 0
for r in ind.itertuples():
    p = parse_dob(r.remarks)
    if p is None:
        if "DOB" in r.remarks:
            skipped_other += 1
        else:
            skipped_nodob += 1
        continue
    dob, prec = p
    nat = ""
    m = re.search(r"Nationality ([^;]+)", r.remarks)
    if m:
        nat = m.group(1).strip()
    rows.append({"id": f"OFAC-{r.ent_num}", "ent_num": r.ent_num, "name": reorder(r.name), "name_kind": "primary",
                 "dob": dob, "dob_precision": prec, "nationality": nat, "program": r.program.strip(), "list": "OFAC-SDN"})
prim = pd.DataFrame(rows)
keep = set(prim.ent_num)
primary_names = dict(zip(prim.ent_num, prim.name))
arows = []
for a in alt.itertuples():
    if a.ent_num not in keep:
        continue
    nm = reorder(a.alt_name)
    if not nm or nm.lower() == primary_names[a.ent_num].lower():
        continue
    base = prim[prim.ent_num == a.ent_num].iloc[0]
    arows.append({**base.to_dict(), "name": nm, "name_kind": f"alias_{a.alt_type.strip()}"})
ali = pd.DataFrame(arows).drop_duplicates(["ent_num", "name"])
out = pd.concat([prim, ali], ignore_index=True)
out.to_csv(DATA / "ofac_sdn_individuals.csv", index=False)
print(f"SDN rows={len(sdn)} individuals={len(ind)} with_usable_dob={len(prim)} "
      f"(full={int((prim.dob_precision=='full').sum())}, year_only={int((prim.dob_precision=='year').sum())}) "
      f"no_dob={skipped_nodob} unusable_dob={skipped_other} alias_names={len(ali)}")
