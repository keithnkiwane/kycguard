"""Synthetic applicant generator with labeled ground truth.

ALL DATA IS FICTIONAL. Names are random combinations of common first and last
names, so any match with a real person is coincidence. Watch lists are invented.

The generator is written by the same author as the engine, so scores on this data
are optimistic by construction. The "hard" profile adds ambiguity (swapped date
parts, heavy name distortion, overlapping score ranges) so that recall below 100%
is expected and visible.
"""

import random
from datetime import date, timedelta

from . import mrz, policy
from .names import ALT_GROUPS, CANON, normalize

AS_OF = date(2026, 12, 1)

FIRST = ["Kofi", "Ama", "Kwame", "Abena", "Yaw", "Adwoa", "Tendai", "Rudo", "Tafara", "Chipo",
         "Farai", "Nyasha", "Thabo", "Lerato", "Sipho", "Zanele", "Themba", "Nomsa", "Musa", "Aisha",
         "Ibrahim", "Fatima", "Mohamed", "Hassan", "Yusuf", "Amina", "Abdul", "Mariam", "Emeka",
         "Chioma", "Ngozi", "Obinna", "Wanjiru", "Kamau", "Njeri", "Otieno", "Josephine", "Samuel",
         "Grace", "Moses", "Comfort", "Prince", "Alpha", "Mamie", "Joseph", "Fatu", "Ousmane", "Kadiatu"]
LAST = ["Mensah", "Boateng", "Owusu", "Chikwanha", "Moyo", "Ncube", "Dube", "Sibanda", "Ndlovu",
        "Nkosi", "Khumalo", "Dlamini", "Mokoena", "Okafor", "Adeyemi", "Balogun", "Eze", "Kamara",
        "Sesay", "Conteh", "Koroma", "Bangura", "Johnson", "Toure", "Diallo", "Sow", "Barry", "Jalloh",
        "Kollie", "Gbowee", "Tubman", "Weah", "Karanja", "Mwangi", "Odhiambo", "Kiprop", "Banda",
        "Phiri", "Mutasa", "Chigumba", "Mahlangu", "Zulu", "Abdullahi", "Suleiman", "Bello"]
NATS = ["LBR", "ZWE", "ZAF", "GHA", "NGA", "KEN", "SLE", "UGA", "TZA", "ZMB"]
DIAL = {"LBR": "231", "ZWE": "263", "ZAF": "27", "GHA": "233", "NGA": "234", "KEN": "254",
        "SLE": "232", "UGA": "256", "TZA": "255", "ZMB": "260"}
CITIES = {"LBR": "Monrovia", "ZWE": "Harare", "ZAF": "Johannesburg", "GHA": "Accra", "NGA": "Lagos",
          "KEN": "Nairobi", "SLE": "Freetown", "UGA": "Kampala", "TZA": "Dar es Salaam", "ZMB": "Lusaka"}
STREETS = ["Main St", "Market Rd", "Church Ave", "Station Rd", "School Ln", "River Rd", "Hill St"]
OCCUPATIONS = ["trader", "teacher", "driver", "farmer", "nurse", "clerk", "mechanic", "student",
               "civil servant", "shop owner", "tailor", "engineer"]
ID_TYPES = ["national_id", "passport", "drivers_license"]

# Per-record probabilities (applied to the base population).
RATES = dict(expired=0.02, mrz=0.02, face=0.03, lowq=0.03, underage=0.015, sanctions=0.01, pep=0.015,
             sanc_look=0.02, pep_look=0.03, near_expiry=0.03, border_face=0.04, duplicate=0.025,
             ring=0.02, household=0.04)

PROFILES = {
    "easy": dict(variant_w=[0.5, 0.2, 0.2, 0.1, 0.0], dob_swap=0.0, face_mis=(0.25, 0.55),
                 ocr_low=(0.35, 0.55), border_face=(0.62, 0.70), id_reuse=0.6, dup_dob_swap=0.0,
                 hh_big=0.0, ring_same_addr=0.0),
    "hard": dict(variant_w=[0.15, 0.2, 0.2, 0.25, 0.2], dob_swap=0.15, face_mis=(0.30, 0.64),
                 ocr_low=(0.40, 0.66), border_face=(0.56, 0.70), id_reuse=0.35, dup_dob_swap=0.10,
                 hh_big=0.15, ring_same_addr=0.25),
}


# ---------------------------------------------------------------- names

def _rand_name(rng):
    first, last = rng.choice(FIRST), rng.choice(LAST)
    if rng.random() < 0.4:
        mid = rng.choice(FIRST)
        while mid == first:
            mid = rng.choice(FIRST)
        return f"{first} {mid} {last}"
    return f"{first} {last}"


def _typo(rng, token):
    if len(token) < 4:
        return token
    kind = rng.choice(["delete", "swap", "double"])
    i = rng.randrange(1, len(token) - 1)
    if kind == "delete":
        return token[:i] + token[i + 1:]
    if kind == "swap":
        return token[:i] + token[i + 1] + token[i] + token[i + 2:]
    return token[:i] + token[i] + token[i:]


def _heavy(rng, token):
    """Two substitutions in one token: designed to fall below the matcher's token threshold."""
    if len(token) < 4:
        return token
    chars = list(token)
    for i in rng.sample(range(1, len(chars)), min(2, len(chars) - 1)):
        chars[i] = rng.choice("aeioutnrs")
    return "".join(chars)


def variant(rng, name, level):
    """0 exact, 1 reorder/drop middle, 2 alternate spelling, 3 single typo, 4 heavy distortion."""
    toks = name.split()
    if level == 0:
        return name
    if level == 1:
        if len(toks) == 3 and rng.random() < 0.6:
            return f"{toks[0]} {toks[2]}"
        return f"{toks[-1]} {' '.join(toks[:-1])}"
    if level == 2:
        for i, t in enumerate(toks):
            group = CANON.get(t.lower())
            if group:
                alts = [a for a in ALT_GROUPS[group] if a != t.lower()]
                toks[i] = rng.choice(alts).capitalize()
                return " ".join(toks)
        level = 3
    longest = max(range(len(toks)), key=lambda i: len(toks[i]))
    toks[longest] = (_typo if level == 3 else _heavy)(rng, toks[longest]).capitalize()
    return " ".join(toks)


def _pick_variant_level(rng, weights):
    return rng.choices(range(5), weights=weights)[0]


# ---------------------------------------------------------------- dates, ids

def _rand_dob(rng, lo=19, hi=70):
    days = rng.randint(lo * 365, hi * 365)
    return AS_OF - timedelta(days=days)


def _swap_dob(d):
    if d.day <= 12 and d.day != d.month:
        return date(d.year, d.day, d.month)
    return d


def _rand_id_number(rng):
    letters = "ABCDEFGHJKLMNPRSTUVWXYZ"
    return rng.choice(letters) + rng.choice(letters) + "".join(rng.choice("0123456789") for _ in range(7))


def _phone(rng, nat):
    return f"+{DIAL[nat]}{rng.randint(10_000_000, 999_999_999)}"


def _address(rng, nat):
    return f"{rng.randint(1, 400)} {rng.choice(STREETS)}, {CITIES[nat]}"


# ---------------------------------------------------------------- watch lists

def make_lists(seed=7):
    """Invented watch lists. Fixed seed: the lists are the same across all datasets."""
    rng = random.Random(seed)

    def entries(prefix, n, list_name):
        out = []
        for i in range(n):
            full = rng.random() < 0.75
            d = _rand_dob(rng, 30, 75)
            out.append({
                "id": f"{prefix}{i + 1:03d}", "name": _rand_name(rng), "list": list_name,
                "dob": d.isoformat() if full else str(d.year),
                "dob_precision": "full" if full else "year",
                "nationality": rng.choice(NATS),
            })
        return out

    return entries("S", 60, "SANCTIONS-SYNTHETIC"), entries("P", 80, "PEP-SYNTHETIC")


def _dob_collides(dob, entry):
    if entry["dob_precision"] == "full":
        e = date.fromisoformat(entry["dob"])
        return dob == e or dob == _swap_dob(e)
    return str(dob.year) == entry["dob"]


def _collides(name, dob, lists):
    toks = sorted(normalize(name))
    return any(sorted(normalize(e["name"])) == toks and _dob_collides(dob, e)
               for lst in lists for e in lst)


# ---------------------------------------------------------------- records

def _document(rng, prof, issues, *, force_expired=False, near_expiry=False):
    if force_expired:
        exp = AS_OF - timedelta(days=rng.randint(5, 400))
        issues.add("expired_document")
    elif near_expiry:
        exp = AS_OF + timedelta(days=rng.randint(10, 90))
    else:
        exp = AS_OF + timedelta(days=rng.randint(120, 3300))
    issue = exp - timedelta(days=365 * rng.choice([5, 10]))
    number = _rand_id_number(rng)
    digit = mrz.check_digit(number)
    if rng.random() < RATES["mrz"]:
        issues.add("mrz_invalid")
        if rng.random() < 0.5:
            digit = (digit + rng.randint(1, 9)) % 10
        else:
            pos = rng.randrange(len(number))
            repl = rng.choice("0123456789") if number[pos].isdigit() else rng.choice("ABCDEFGH")
            if repl == number[pos]:
                repl = "X" if number[pos] != "X" else "Y"
            number = number[:pos] + repl + number[pos + 1:]
            if mrz.check_digit(number) == digit:       # keep it genuinely invalid
                digit = (digit + 1) % 10
    return number, digit, issue, exp


def _scores(rng, prof, issues):
    selfie = min(0.99, max(0.55, rng.gauss(0.86, 0.06)))
    ocr = min(0.99, max(0.7, rng.gauss(0.92, 0.04)))
    if rng.random() < RATES["face"]:
        issues.add("face_mismatch")
        selfie = rng.uniform(*prof["face_mis"])
    elif rng.random() < RATES["border_face"]:
        selfie = rng.uniform(*prof["border_face"])      # legitimate but borderline
    if rng.random() < RATES["lowq"]:
        issues.add("low_quality_document")
        ocr = rng.uniform(*prof["ocr_low"])
    return round(selfie, 3), round(ocr, 3)


def _base_record(rng, prof, sanctions, peps, *, clean_identity=False):
    issues = set()
    entry_id = None
    nat = rng.choice(NATS)
    res = nat if rng.random() < 0.85 else rng.choice(NATS)
    name, dob = _rand_name(rng), _rand_dob(rng)

    kind = None
    if not clean_identity:
        r, cum = rng.random(), 0.0
        for key in ("underage", "sanctions", "pep", "sanc_look", "pep_look"):
            cum += RATES[key]
            if r < cum:
                kind = key
                break

    if kind == "underage":
        dob = AS_OF - timedelta(days=rng.randint(15 * 365, 18 * 365 - 5))
        issues.add("underage")
    elif kind in ("sanctions", "pep"):
        e = rng.choice(sanctions if kind == "sanctions" else peps)
        name = variant(rng, e["name"], _pick_variant_level(rng, prof["variant_w"]))
        nat = e["nationality"]
        if e["dob_precision"] == "full":
            dob = date.fromisoformat(e["dob"])
            if rng.random() < prof["dob_swap"]:
                dob = _swap_dob(dob)
        else:
            dob = date(int(e["dob"]), rng.randint(1, 12), rng.randint(1, 28))
        issues.add("sanctions_match" if kind == "sanctions" else "pep_match")
        if e["dob_precision"] == "full":
            entry_id = e["id"]      # two applicants who are the same listed person are duplicates
    elif kind in ("sanc_look", "pep_look"):
        e = rng.choice(sanctions if kind == "sanc_look" else peps)
        name = variant(rng, e["name"], rng.choice([0, 1]))
        if e["dob_precision"] == "full":
            base = date.fromisoformat(e["dob"])
            dob = base + timedelta(days=rng.choice([-1, 1]) * rng.randint(400, 3000))
        else:
            dob = date(int(e["dob"]), rng.randint(1, 12), rng.randint(1, 28))
            while nat == e["nationality"]:
                nat = rng.choice(NATS)
        if _dob_collides(dob, e):
            dob = dob + timedelta(days=997)
    if kind in (None, "underage"):
        tries = 0
        while _collides(name, dob, (sanctions, peps)) and tries < 20:
            dob = _rand_dob(rng) if kind is None else dob
            name = _rand_name(rng) if kind is None else name
            tries += 1

    near = rng.random() < RATES["near_expiry"]
    expired = (not near) and rng.random() < RATES["expired"]
    number, digit, issue, exp = _document(rng, prof, issues, force_expired=expired, near_expiry=near)
    selfie, ocr = _scores(rng, prof, issues)
    channel = "agent" if rng.random() < 0.6 else "app"
    rec = {
        "applicant_id": None, "full_name": name, "dob": dob.isoformat(), "nationality": nat,
        "country_of_residence": res, "id_type": rng.choice(ID_TYPES), "id_number": number,
        "id_check_digit": digit, "id_issue_date": issue.isoformat(), "id_expiry_date": exp.isoformat(),
        "phone": _phone(rng, res), "address": _address(rng, res), "occupation": rng.choice(OCCUPATIONS),
        "declared_monthly_income_usd": round(rng.lognormvariate(5.8, 0.7), 2), "channel": channel,
        "agent_id": f"AG-{rng.randint(1, 30):02d}" if channel == "agent" else "",
        "selfie_match": selfie, "doc_ocr_confidence": ocr, "_entry": entry_id,
    }
    return rec, issues


def _clean_member(rng, prof, sanctions, peps):
    """A record with no identity-bound or document-bound issue (used in rings, households, duplicates)."""
    while True:
        rec, issues = _base_record(rng, prof, sanctions, peps, clean_identity=True)
        if not issues:
            return rec


def generate(seed: int, n: int = 2000, profile: str = "easy") -> dict:
    """Returns {"applicants": [...], "truth": {id: {...}}, "sanctions": [...], "peps": [...], "meta": {...}}."""
    rng = random.Random(seed)
    prof = PROFILES[profile]
    sanctions, peps = make_lists()
    items = []                                           # [record, issues:set]
    for _ in range(n):
        rec, issues = _base_record(rng, prof, sanctions, peps)
        items.append([rec, issues])

    # duplicates: a second application by the same person (name variant, same DOB)
    clean_idx = [i for i, (_, iss) in enumerate(items) if not iss]
    for _ in range(int(n * RATES["duplicate"])):
        src = items[rng.choice(clean_idx)]
        rec = dict(src[0])
        level = rng.choices(range(4), weights=[0.35, 0.3, 0.25, 0.1])[0]
        rec["full_name"] = variant(rng, src[0]["full_name"], level)
        if rng.random() < prof["dup_dob_swap"]:
            rec["dob"] = _swap_dob(date.fromisoformat(rec["dob"])).isoformat()
        if rng.random() >= prof["id_reuse"]:
            number = _rand_id_number(rng)
            rec["id_number"], rec["id_check_digit"] = number, mrz.check_digit(number)
        rec["phone"] = _phone(rng, rec["country_of_residence"])
        rec["selfie_match"] = round(min(0.99, max(0.62, rng.gauss(0.86, 0.06))), 3)
        rec["doc_ocr_confidence"] = round(min(0.99, max(0.7, rng.gauss(0.92, 0.04))), 3)
        src[1].add("duplicate_identity")
        items.append([rec, {"duplicate_identity"}])

    # rings: 4-8 unrelated applicants onboarded with one shared phone number
    for _ in range(int(n * RATES["ring"] / 6)):
        size = rng.randint(4, 8)
        nat = rng.choice(NATS)
        phone, agent = _phone(rng, nat), f"AG-{rng.randint(1, 30):02d}"
        shop = _address(rng, nat) if rng.random() < prof["ring_same_addr"] else None   # evasion: one agent-shop address
        for _ in range(size):
            rec = _clean_member(rng, prof, sanctions, peps)
            rec.update(phone=phone, agent_id=agent, channel="agent")
            if shop:
                rec["address"] = shop
            items.append([rec, {"shared_contact_ring"}])

    # households: legitimate sharing of a phone and address (2-3 people; sometimes 4 in the hard profile)
    for _ in range(int(n * RATES["household"] / 2.5)):
        size = 4 if rng.random() < prof["hh_big"] else rng.randint(2, 3)
        nat = rng.choice(NATS)
        phone, addr, surname = _phone(rng, nat), _address(rng, nat), rng.choice(LAST)
        for _ in range(size):
            rec = _clean_member(rng, prof, sanctions, peps)
            first = rec["full_name"].split()[0]
            rec.update(phone=phone, address=addr, full_name=f"{first} {surname}")
            items.append([rec, set()])   # legitimate: a household shares a phone AND an address

    by_entry = {}
    for rec, _ in items:
        if rec.get("_entry"):
            by_entry.setdefault(rec["_entry"], []).append(rec)
    for rec, issues in items:
        if rec.get("_entry") and len(by_entry[rec["_entry"]]) > 1:
            issues.add("duplicate_identity")

    rng.shuffle(items)
    applicants, truth = [], {}
    for i, (rec, issues) in enumerate(items, start=1):
        rec.pop("_entry", None)
        rec["applicant_id"] = f"A{i:06d}"
        applicants.append(rec)
        issues = sorted(issues)
        truth[rec["applicant_id"]] = {"issues": issues, "decision": policy.decide(issues)}

    return {"applicants": applicants, "truth": truth, "sanctions": sanctions, "peps": peps,
            "meta": {"seed": seed, "profile": profile, "n": len(applicants), "synthetic": True}}
