"""
IntakeAgent — collects patient vitals and chief complaint.

In a production system this agent would:
  - Query the EHR via ehr_lookup(mrn)
  - Read vitals from bedside devices via vitals_reader(device_id)
  - Map chief complaint to ICD-10 via icd10_lookup(symptom_text)

Here, patient data is passed in as a pre-structured dict (mocked source).
"""

from __future__ import annotations
from agents.base_agent import BaseAgent
from coordination.message_schema import (
    TriageMessage,
    PATIENT_INTAKE_COMPLETE,
    PRIORITY_HIGH,
)
from safety.guardrails import validate_intake, GuardrailViolation


class IntakeAgent(BaseAgent):
    def __init__(self, bus):
        super().__init__("IntakeAgent", bus)

    def admit_patient(self, patient_data: dict) -> None:
        """
        Entry point called by the ED registration system (or simulation).
        Validates data, then emits PATIENT_INTAKE_COMPLETE.
        """
        print(f"\n{'─'*70}")
        print(f"[INTAKE] New patient: {patient_data['patient_id']} — {patient_data['chief_complaint']}")

        # Guardrail: validate before emitting anything
        try:
            validate_intake(patient_data)
        except GuardrailViolation as e:
            print(f"  [GUARDRAIL VIOLATION] {e}")
            self._emit_guardrail_violation(patient_data, str(e))
            return

        # Simulate tool calls
        self._tool_call("ehr_lookup", latency_ms=10)
        self._tool_call("vitals_reader", latency_ms=15)
        self._tool_call("icd10_lookup", latency_ms=8)

        vitals = patient_data.get("vitals", {})
        print(
            f"  vitals: HR={vitals.get('hr','?')}, "
            f"BP={vitals.get('sbp','?')}/{vitals.get('dbp','?')}, "
            f"SpO2={vitals.get('spo2','?')}%, "
            f"Temp={vitals.get('temp','?')}°C, "
            f"GCS={vitals.get('gcs','?')}"
        )

        self._emit(
            msg_type=PATIENT_INTAKE_COMPLETE,
            patient_id=patient_data["patient_id"],
            payload=patient_data,
            priority=PRIORITY_HIGH,
            trace_id=patient_data.get("trace_id", ""),
            deadline_ms=120_000,
        )
        # IntakeAgent is triggered externally (not via bus subscription), so
        # we increment the processed counter here rather than in handle().
        self._processed += 1

    def _handle(self, message: TriageMessage) -> None:
        # IntakeAgent doesn't subscribe to bus messages in this design —
        # it is triggered by the registration system directly.
        pass

    def _emit_guardrail_violation(self, patient_data: dict, detail: str) -> None:
        from coordination.message_schema import GUARDRAIL_VIOLATION, PRIORITY_CRITICAL
        self._emit(
            msg_type=GUARDRAIL_VIOLATION,
            patient_id=patient_data.get("patient_id", "unknown"),
            payload={"violation": detail, "source": "IntakeAgent"},
            priority=PRIORITY_CRITICAL,
            trace_id=patient_data.get("trace_id", ""),
        )
