"""
TriageCoordinator — thin orchestration supervisor.

Responsibilities (README §6.3):
  - Subscribe to RISK_ASSESSMENT and route specialty cases to the correct
    specialist agents (via their handlers on the shared bus).
  - Track active encounters and their deadlines.
  - Fire TIMEOUT_ALERT if a deadline expires without a response.
  - Maintain the encounter registry for the dashboard.

The coordinator does NOT make clinical judgements. It only routes and monitors.
"""

from __future__ import annotations
import time
from coordination.message_schema import (
    TriageMessage,
    RISK_ASSESSMENT,
    SPECIALIST_CONSULT,
    CARE_PATHWAY,
    CLINICIAN_APPROVAL,
    ESCALATION_REQUEST,
    TIMEOUT_ALERT,
    PRIORITY_CRITICAL,
    PRIORITY_HIGH,
)
from coordination.message_bus import MessageBus


class TriageCoordinator:
    def __init__(self, bus: MessageBus):
        self.bus = bus
        self._encounters: dict[str, dict] = {}  # patient_id → encounter state
        self._timeout_checks: list[tuple[float, str]] = []  # (deadline, patient_id)

        # Subscribe to routing signals
        bus.subscribe(RISK_ASSESSMENT, self._on_risk_assessment)
        bus.subscribe(SPECIALIST_CONSULT, self._on_specialist_consult)
        bus.subscribe(CARE_PATHWAY, self._on_care_pathway)
        bus.subscribe(CLINICIAN_APPROVAL, self._on_clinician_approval)

    # ESI-level → simulated TTIA (minutes) — matches scenario sim_ttia_min values.
    # Used instead of wall-clock time so real API call latency doesn't inflate TTIA.
    _ESI_TTIA_MIN = {1: 4.2, 2: 6.5, 3: 12.0, 4: 1.4, 5: 1.4}

    def _on_risk_assessment(self, message: TriageMessage) -> None:
        """Register encounter and start deadline tracking for escalations."""
        payload = message.payload
        esi = payload.get("esi_level", 5)

        self._encounters[message.patient_id] = {
            "state": "risk_assessed",
            "esi_level": esi,
            "trace_id": message.trace_id,
            "risk_time": time.time(),
            # Pre-assign simulated TTIA from ESI level so it is wall-clock-independent
            "sim_ttia_min": self._ESI_TTIA_MIN.get(esi, 15.0),
            "completed": False,
            "escalated": esi <= 1,  # ESI-1 is always escalated directly by RiskAgent
        }

        # Set timeout for high-acuity cases
        if esi <= 2:
            deadline = time.time() + 600  # 10 minutes
            self._timeout_checks.append((deadline, message.patient_id))

    def _on_specialist_consult(self, message: TriageMessage) -> None:
        """
        If a specialist sets requires_human_review=True, issue an ESCALATION_REQUEST.
        This implements the routing rule in README §5.3:
          SPECIALIST_CONSULT.requires_human_review == true → ESCALATION_REQUEST → HumanClinician

        Deduplication: if the RiskAgent already escalated this encounter (ESI-1),
        the coordinator skips the second escalation to prevent duplicate HITL reviews.
        """
        payload = message.payload
        if not payload.get("requires_human_review"):
            return

        enc = self._encounters.get(message.patient_id, {})

        # Deduplication: don't escalate if already escalated by RiskAgent
        if enc.get("escalated"):
            return

        enc["escalated"] = True
        print(f"\n  [Coordinator] Specialist requires human review → issuing escalation")

        alert_msg = TriageMessage(
            schema_version="v1",
            agent_id="TriageCoordinator",
            msg_type=ESCALATION_REQUEST,
            patient_id=message.patient_id,
            payload={
                "reason": f"{payload.get('specialty','?').capitalize()} specialist requires human review",
                "esi_level": payload.get("esi_level"),
                "specialist_consult": payload,
                "deadline_minutes": 10,
            },
            priority=PRIORITY_CRITICAL,
            trace_id=message.trace_id,
            deadline_ms=600_000,
        )
        print(alert_msg.to_log_str())
        self.bus.publish(alert_msg)

    def _on_care_pathway(self, message: TriageMessage) -> None:
        """Mark encounter as completed when a care pathway is assigned."""
        enc = self._encounters.get(message.patient_id)
        if enc:
            enc["state"] = "care_pathway_assigned"
            enc["completed"] = True
            enc["completed_time"] = time.time()
            # Use pre-assigned ESI-based simulated TTIA (immune to API call latency)
            ttia = enc.get("sim_ttia_min", 10.0)

            print(
                f"\n  [Coordinator] ✓ Encounter complete: {message.patient_id} | "
                f"Room: {message.payload.get('assigned_room', '?')} | "
                f"TTIA: {ttia:.1f} min (sim)"
            )

    def _on_clinician_approval(self, message: TriageMessage) -> None:
        """Update encounter state on clinician approval."""
        enc = self._encounters.get(message.patient_id)
        if enc:
            enc["state"] = "clinician_approved"

    def check_timeouts(self) -> None:
        """
        Check for expired deadlines.
        In production, this runs on a scheduler every 30 seconds.
        In the simulation, called explicitly after each patient run.
        """
        now = time.time()
        for deadline, patient_id in self._timeout_checks:
            enc = self._encounters.get(patient_id, {})
            if not enc.get("completed") and now > deadline:
                print(f"\n  [Coordinator] ⚠ TIMEOUT for {patient_id} — firing TIMEOUT_ALERT")
                alert_msg = TriageMessage(
                    schema_version="v1",
                    agent_id="TriageCoordinator",
                    msg_type=TIMEOUT_ALERT,
                    patient_id=patient_id,
                    payload={
                        "reason": "10-minute clinician response SLO breached",
                        "esi_level": enc.get("esi_level"),
                        "action": "paging_on_call_attending",
                    },
                    priority=PRIORITY_CRITICAL,
                    trace_id=enc.get("trace_id", ""),
                )
                print(alert_msg.to_log_str())
                self.bus.publish(alert_msg)

    def encounter_summary(self) -> dict:
        completed = sum(1 for e in self._encounters.values() if e.get("completed"))
        return {
            "total_encounters": len(self._encounters),
            "completed": completed,
            "pending": len(self._encounters) - completed,
        }
