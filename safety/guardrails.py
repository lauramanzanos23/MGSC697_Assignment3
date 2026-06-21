"""
Guardrails for the Healthcare Triage MAS.

Implements:
  - Input schema validation (intake data completeness and plausibility)
  - Output confidence gating (RiskAgent confidence threshold)
  - PHI detection simulation (no raw names/SSNs in unencrypted fields)
  - Anomaly detection (physiologically implausible vitals)

In production these run as middleware on every message before delivery.
"""

from __future__ import annotations
from typing import Any


class GuardrailViolation(Exception):
    def __init__(self, rule: str, detail: str):
        self.rule = rule
        self.detail = detail
        super().__init__(f"[GUARDRAIL:{rule}] {detail}")


# Plausible vital ranges (adults)
VITAL_RANGES = {
    "hr":   (20, 250),   # bpm
    "sbp":  (50, 250),   # mmHg systolic
    "dbp":  (20, 160),   # mmHg diastolic
    "spo2": (50, 100),   # %
    "rr":   (4, 60),     # breaths/min
    "temp": (30.0, 43.0),# °C
    "gcs":  (3, 15),     # Glasgow Coma Scale
}


def validate_intake(payload: dict[str, Any]) -> None:
    """
    Validate that an intake payload has required fields and plausible values.
    Raises GuardrailViolation if any check fails.
    """
    required = {"patient_id", "chief_complaint", "vitals"}
    missing = required - set(payload.keys())
    if missing:
        raise GuardrailViolation("INCOMPLETE_INTAKE", f"Missing fields: {missing}")

    vitals = payload.get("vitals", {})
    for key, (lo, hi) in VITAL_RANGES.items():
        val = vitals.get(key)
        if val is None:
            continue  # optional vitals allowed; completeness tracked separately
        if not (lo <= val <= hi):
            raise GuardrailViolation(
                "IMPLAUSIBLE_VITAL",
                f"{key}={val} is outside plausible range [{lo},{hi}]"
            )

    # PHI simulation check: patient_id must be an anonymised token, not a name
    pid = payload.get("patient_id", "")
    if " " in pid or any(c.isalpha() and c.isupper() and i > 0 for i, c in enumerate(pid)):
        # Very simple heuristic for demo — in production this is a DLP scan
        raise GuardrailViolation(
            "PHI_LEAKAGE",
            "patient_id appears to contain a name rather than an anonymised token"
        )


def validate_risk_output(payload: dict[str, Any]) -> None:
    """
    Validate that a risk assessment payload has required fields.
    """
    required = {"esi_level", "confidence", "specialty_flags"}
    missing = required - set(payload.keys())
    if missing:
        raise GuardrailViolation("INCOMPLETE_RISK", f"Missing fields: {missing}")

    esi = payload.get("esi_level")
    if esi not in {1, 2, 3, 4, 5}:
        raise GuardrailViolation("INVALID_ESI", f"ESI level must be 1–5, got: {esi}")

    conf = payload.get("confidence")
    if not (0.0 <= conf <= 1.0):
        raise GuardrailViolation("INVALID_CONFIDENCE", f"Confidence must be 0–1, got: {conf}")


def validate_specialist_output(payload: dict[str, Any]) -> None:
    """
    Validate specialist consult output.
    """
    required = {"hypothesis", "recommendations", "requires_human_review", "specialty"}
    missing = required - set(payload.keys())
    if missing:
        raise GuardrailViolation("INCOMPLETE_SPECIALIST", f"Missing fields: {missing}")


def check_lab_queue_depth(queue_depth: int, threshold: int = 20) -> None:
    """
    Alert if lab queue depth exceeds threshold (specialist over-ordering detection).
    """
    if queue_depth > threshold:
        raise GuardrailViolation(
            "LAB_QUEUE_SATURATION",
            f"Lab queue depth={queue_depth} exceeds threshold={threshold}. "
            "Specialist must justify non-urgent orders."
        )
