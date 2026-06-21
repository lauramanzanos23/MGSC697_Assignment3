"""
HumanClinicianAgent (HITL) — simulated human clinical reviewer.

In production this is a human using a dashboard (Slack-style approval UI
or EHR workstation). Here, the "human decision" is simulated with a
deterministic rule that always approves the agent recommendation —
to model the happy path.

The simulation also demonstrates the TIMEOUT scenario (commented out).

Subscribes to: ESCALATION_REQUEST
Emits: CLINICIAN_APPROVAL or CLINICIAN_OVERRIDE
"""

from __future__ import annotations
import time
from agents.base_agent import BaseAgent
from coordination.message_schema import (
    TriageMessage,
    ESCALATION_REQUEST,
    CLINICIAN_APPROVAL,
    CLINICIAN_OVERRIDE,
    PRIORITY_CRITICAL,
)


class HumanClinicianAgent(BaseAgent):
    def __init__(self, bus, simulate_timeout: bool = False):
        super().__init__("HumanClinician", bus)
        self._simulate_timeout = simulate_timeout
        self._reviews: list[dict] = []
        self._review_times: list[float] = []

    def _handle(self, message: TriageMessage) -> None:
        if message.msg_type != ESCALATION_REQUEST:
            return

        payload = message.payload
        risk_data = payload.get("risk_assessment", {})
        esi = risk_data.get("esi_level", payload.get("esi_level", "?"))
        reason = payload.get("reason", "")

        print(f"\n  ╔══════════════════════════════════════════════════════╗")
        print(f"  ║  HUMAN CLINICIAN REVIEW REQUIRED                     ║")
        print(f"  ║  Patient: {message.patient_id:<42}║")
        print(f"  ║  ESI Level: {str(esi):<40}║")
        print(f"  ║  Reason: {reason[:43]:<43}║")
        print(f"  ╚══════════════════════════════════════════════════════╝")

        if self._simulate_timeout:
            # Demonstrate timeout scenario — coordinator handles this
            print(f"  [HumanClinician] SIMULATING TIMEOUT — no response")
            return

        # Simulate review time (4 minutes for ESI-1 in the happy path)
        review_start = time.time()
        time.sleep(0.05)  # Simulated review delay (50ms represents ~4 real minutes)
        review_duration = time.time() - review_start
        self._review_times.append(review_duration)

        # Extract specialist recommendation if present
        specialist = payload.get("specialist_consult", {})
        if not specialist:
            # Escalation from RiskAgent before specialist ran — get data from intake
            specialist_recs = []
            specialty = None
        else:
            specialist_recs = specialist.get("recommendations", [])
            specialty = specialist.get("specialty")

        # Gather all recommendations from the escalation context
        all_recs = (
            risk_data.get("recommendations", []) +
            specialist_recs +
            (payload.get("approved_recommendations", []) or [])
        )
        # Deduplicate
        all_recs = list(dict.fromkeys(all_recs))

        # Simulated clinician decision: APPROVE the agent recommendation
        # (In production: clinician types reason code and clicks approve on dashboard)
        approval_payload = {
            "decision": "APPROVED",
            "clinician_id": "dr_attending_001",
            "approved_recommendations": all_recs or specialist_recs,
            "specialty": specialty,
            "patient_id": message.patient_id,
            "review_time_seconds": round(review_duration * 240, 1),  # scale to real minutes
            "notes": "Agent recommendation concurs with clinical judgment. Proceeding.",
            "esi_level": esi,
        }

        print(f"  [HumanClinician] ✓ APPROVED — Dr. Attending (review time: ~4 min)")
        print(f"  approved_recommendations={all_recs or specialist_recs}")

        self._reviews.append(approval_payload)

        self._emit(
            msg_type=CLINICIAN_APPROVAL,
            patient_id=message.patient_id,
            payload=approval_payload,
            priority=PRIORITY_CRITICAL,
            trace_id=message.trace_id,
            deadline_ms=0,  # immediate
        )

    @property
    def mean_review_time_simulated_minutes(self) -> float:
        if not self._review_times:
            return 0.0
        return sum(self._review_times) / len(self._review_times) * 240  # scale factor

    @property
    def alert_fatigue_risk(self) -> bool:
        """Flag if review time < 60 seconds per ESI-1 (alert fatigue indicator)."""
        return self.mean_review_time_simulated_minutes < 1.0  # 1 min threshold in sim scale
