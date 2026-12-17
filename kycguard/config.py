"""All thresholds in one place. They are printed in every result and hashed into the
eval report so a metric can always be traced to the settings that produced it."""

import hashlib
import json
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Config:
    as_of: str = "2026-12-01"          # "today" for age and expiry checks (explicit, never the clock)
    min_age: int = 18
    name_match_threshold: float = 0.86  # name similarity needed before DOB/nationality is consulted
    token_threshold: float = 0.80       # per-token similarity inside the name matcher
    face_min: float = 0.60              # selfie-to-document similarity below this goes to review
    ocr_min: float = 0.60               # OCR confidence below this goes to review
    ring_min_applicants: int = 4        # applicants sharing one phone number before it is a ring
    review_minutes: float = 12.0        # ASSUMPTION used only for workload estimates

    def digest(self) -> str:
        return hashlib.sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()[:12]

    def as_dict(self) -> dict:
        return asdict(self)
