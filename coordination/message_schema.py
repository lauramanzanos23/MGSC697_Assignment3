"""
Message schema for the Healthcare Triage MAS.

Every message on the event bus conforms to this schema.
Fields follow the production design described in README §5.1.
"""

from __future__ import annotations
import uuid
import hashlib
import time
from dataclasses import dataclass, field
from typing import Any, Optional

# Message type constants
PATIENT_INTAKE_COMPLETE = "PATIENT_INTAKE_COMPLETE"
RISK_ASSESSMENT = "RISK_ASSESSMENT"
SPECIALIST_CONSULT = "SPECIALIST_CONSULT"
CARE_PATHWAY = "CARE_PATHWAY"
CLINICIAN_APPROVAL = "CLINICIAN_APPROVAL"
CLINICIAN_OVERRIDE = "CLINICIAN_OVERRIDE"
ESCALATION_REQUEST = "ESCALATION_REQUEST"
TIMEOUT_ALERT = "TIMEOUT_ALERT"
GUARDRAIL_VIOLATION = "GUARDRAIL_VIOLATION"

PRIORITY_CRITICAL = "critical"
PRIORITY_HIGH = "high"
PRIORITY_NORMAL = "normal"
PRIORITY_LOW = "low"


def _make_trace_id() -> str:
    return f"tr_{uuid.uuid4().hex[:8]}"


def _make_msg_id() -> str:
    return f"msg_{uuid.uuid4().hex[:8]}"


def _make_idempotency_key(patient_id: str, msg_type: str) -> str:
    raw = f"{patient_id}:{msg_type}:{time.time()}"
    return f"idem_{hashlib.md5(raw.encode()).hexdigest()[:10]}"


@dataclass
class SecurityContext:
    phi_encrypted: bool = True
    auth_token: str = "cap_token_demo"
    tenant_id: str = "hosp_001"


@dataclass
class TriageMessage:
    """Base message schema for all agent communications."""
    schema_version: str
    agent_id: str
    msg_type: str
    patient_id: str
    payload: dict[str, Any]
    priority: str = PRIORITY_NORMAL
    deadline_ms: int = 60_000
    trace_id: str = field(default_factory=_make_trace_id)
    message_id: str = field(default_factory=_make_msg_id)
    correlation_id: str = ""
    idempotency_key: str = ""
    timestamp_utc: float = field(default_factory=time.time)
    security_context: SecurityContext = field(default_factory=SecurityContext)

    def __post_init__(self):
        if not self.idempotency_key:
            self.idempotency_key = _make_idempotency_key(
                self.patient_id, self.msg_type
            )
        if not self.correlation_id:
            self.correlation_id = f"encounter_{self.patient_id}"

    def to_log_str(self) -> str:
        ts = time.strftime("%H:%M:%S", time.localtime(self.timestamp_utc))
        ms = int((self.timestamp_utc % 1) * 1000)
        return (
            f"[{ts}.{ms:03d}] "
            f"{self.agent_id:<28} → {self.msg_type:<30} "
            f"[{self.patient_id} | {self.trace_id}]"
        )
