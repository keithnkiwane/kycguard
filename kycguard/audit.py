"""Append-only, hash-chained audit log. Editing, deleting or reordering any entry
breaks the chain, and verify() reports where. The log stores applicant IDs, check
names and decisions only. Personal data (names, dates of birth, document numbers,
phones, addresses) is refused at write time."""

import hashlib
import json
import time

GENESIS = "0" * 64
FORBIDDEN_KEYS = {"full_name", "name", "dob", "id_number", "phone", "address", "selfie", "email"}


def _hash(entry: dict) -> str:
    body = {k: v for k, v in entry.items() if k != "hash"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _scan(obj, path=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in FORBIDDEN_KEYS:
                raise ValueError(f"personal data field {path + k!r} must not be written to the audit log")
            _scan(v, f"{path}{k}.")
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _scan(v, path)


class AuditLog:
    def __init__(self, path=None, clock=None):
        self.entries = []
        self.path = path
        self.clock = clock or (lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))

    def append(self, event: str, payload: dict) -> dict:
        _scan(payload)
        entry = {"seq": len(self.entries) + 1, "ts": self.clock(), "event": event, "payload": payload,
                 "prev_hash": self.entries[-1]["hash"] if self.entries else GENESIS}
        entry["hash"] = _hash(entry)
        self.entries.append(entry)
        if self.path:
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, sort_keys=True) + "\n")
        return entry

    @property
    def head(self) -> str:
        return self.entries[-1]["hash"] if self.entries else GENESIS

    def verify(self):
        return verify(self.entries)


def verify(entries: list):
    """Returns (True, None) or (False, seq_of_first_bad_entry)."""
    prev = GENESIS
    for i, e in enumerate(entries, start=1):
        if e.get("seq") != i or e.get("prev_hash") != prev or e.get("hash") != _hash(e):
            return False, e.get("seq", i)
        prev = e["hash"]
    return True, None
