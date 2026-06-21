"""
SchedulerAgent — resource allocation and care pathway assignment.

Subscribes to:
  - RISK_ASSESSMENT (for ESI 4-5 direct routing)
  - SPECIALIST_CONSULT (for post-consultation scheduling)
  - CLINICIAN_APPROVAL (to finalise care pathway)

Uses a mini Contract Net Protocol internally to allocate rooms:
  - Announces a patient needing a room of type X
  - Room slots bid with availability scores
  - Highest scorer wins
  - Resource conflict → escalate to HumanClinician
"""

from __future__ import annotations
import random
from agents.base_agent import BaseAgent
from coordination.message_schema import (
    TriageMessage,
    RISK_ASSESSMENT,
    SPECIALIST_CONSULT,
    CLINICIAN_APPROVAL,
    CARE_PATHWAY,
    ESCALATION_REQUEST,
    PRIORITY_HIGH,
    PRIORITY_NORMAL,
    PRIORITY_CRITICAL,
)


# Simulated room inventory (name → (type, available, equipment))
ROOM_INVENTORY = {
    "Resus-1":     ("resuscitation", True,  ["defibrillator", "vent", "12-lead"]),
    "Resus-2":     ("resuscitation", True,  ["defibrillator", "vent", "12-lead"]),
    "Cardiac-1":   ("cardiac",       True,  ["12-lead", "telemetry", "IV"]),
    "Cardiac-2":   ("cardiac",       False, ["12-lead", "telemetry", "IV"]),  # occupied
    "Neuro-1":     ("neuro",         True,  ["telemetry", "CT_priority"]),
    "Minor-1":     ("minor",         True,  ["basic_kit"]),
    "Minor-2":     ("minor",         True,  ["basic_kit"]),
    "Minor-3":     ("minor",         False, ["basic_kit"]),  # occupied
    "Procedure-1": ("procedure",     True,  ["suture_kit", "IV"]),
}


class SchedulerAgent(BaseAgent):
    def __init__(self, bus):
        super().__init__("SchedulerAgent", bus)
        self._rooms = dict(ROOM_INVENTORY)  # mutable copy
        self._scheduled: list[dict] = []

    def _handle(self, message: TriageMessage) -> None:
        if message.msg_type == RISK_ASSESSMENT:
            payload = message.payload
            esi = payload.get("esi_level", 5)
            flags = payload.get("specialty_flags", [])
            # Direct routing for ESI 3-5 with no specialty flags.
            # ESI 1-2 → handled via ESCALATION_REQUEST (RiskAgent) or CLINICIAN_APPROVAL.
            # Any case with flags → specialist agent handles it first.
            if esi <= 2 or flags:
                return
            self._schedule_patient(message, esi, specialty=None, resources_needed=[])

        elif message.msg_type == SPECIALIST_CONSULT:
            payload = message.payload
            specialty = payload.get("specialty")
            esi = payload.get("esi_level", 3)
            recs = payload.get("recommendations", [])
            # Only proceed if NOT requiring human review (that escalation is handled by coordinator)
            if payload.get("requires_human_review"):
                return
            self._schedule_patient(message, esi, specialty=specialty, resources_needed=recs)

        elif message.msg_type == CLINICIAN_APPROVAL:
            # Clinician has approved — finalise the care pathway.
            # Use the actual ESI level from the approval payload so that
            # ESI-2 neuro patients (stroke) route to Neuro rooms, not Resus.
            approved_payload = message.payload
            actual_esi = approved_payload.get("esi_level")
            # Coerce to int in case clinician_agent returned a string fallback ("?")
            if not isinstance(actual_esi, int):
                actual_esi = 2  # safe default for approved escalations
            print(f"  [SchedulerAgent] Clinician approval received — finalising care pathway")
            self._schedule_patient(
                message, esi=actual_esi, specialty=approved_payload.get("specialty"),
                resources_needed=approved_payload.get("approved_recommendations", []),
                clinician_approved=True
            )

    def _schedule_patient(
        self,
        message: TriageMessage,
        esi: int,
        specialty: str | None,
        resources_needed: list[str],
        clinician_approved: bool = False,
    ) -> None:
        """Run mini Contract Net to allocate a room, then emit CARE_PATHWAY."""
        room_type = self._room_type_for(esi, specialty)
        room = self._allocate_room(room_type)

        if room is None:
            # Resource conflict — escalate to HumanClinician
            print(f"  [SchedulerAgent] No {room_type} room available — escalating")
            self._emit(
                msg_type=ESCALATION_REQUEST,
                patient_id=message.patient_id,
                payload={
                    "reason": f"Resource conflict: no {room_type} room available",
                    "esi_level": esi,
                    "specialist_consult": message.payload,
                },
                priority=PRIORITY_CRITICAL if esi <= 2 else PRIORITY_HIGH,
                trace_id=message.trace_id,
            )
            return

        # Simulate tool calls
        self._tool_call("room_availability_query", latency_ms=10)
        self._tool_call("bed_board_write", latency_ms=8)

        room_name, (room_type_str, _, equipment) = room
        print(
            f"  [SchedulerAgent] Allocated room={room_name} "
            f"(type={room_type_str}, equipment={equipment})"
        )

        care_payload = {
            "assigned_room": room_name,
            "room_type": room_type_str,
            "equipment": equipment,
            "resources": resources_needed,
            "esi_level": esi,
            "specialty": specialty,
            "clinician_approved": clinician_approved,
        }

        self._scheduled.append(care_payload)
        priority = PRIORITY_CRITICAL if esi <= 2 else PRIORITY_HIGH if esi == 3 else PRIORITY_NORMAL

        self._emit(
            msg_type=CARE_PATHWAY,
            patient_id=message.patient_id,
            payload=care_payload,
            priority=priority,
            trace_id=message.trace_id,
        )

    def _room_type_for(self, esi: int, specialty: str | None) -> str:
        """Determine what room type is needed (Contract Net task announcement).

        ESI-1 always → resuscitation (life-threatening, maximum resources).
        ESI 2-3 with specialty → dedicated specialty room (close monitoring).
        ESI 4-5 (including low-acuity specialty referrals like tension headache)
            → minor care bay (appropriate for stable, single-resource patients).
        """
        if esi == 1:
            return "resuscitation"
        if esi <= 3 and specialty == "cardiac":
            return "cardiac"
        if esi <= 3 and specialty == "neuro":
            return "neuro"
        return "minor"

    def _allocate_room(self, room_type: str) -> tuple[str, tuple] | None:
        """
        Mini Contract Net: rooms bid by returning availability scores.
        Returns (room_name, room_data) or None if no room available.
        """
        # Task announcement + bid collection
        candidates = [
            (name, data)
            for name, data in self._rooms.items()
            if data[0] == room_type and data[1]  # type matches and available
        ]
        if not candidates:
            return None
        # Award: pick first available (in production: score by proximity, equipment match, etc.)
        winner_name, winner_data = candidates[0]
        # Mark room as occupied (shared state update)
        self._rooms[winner_name] = (winner_data[0], False, winner_data[2])
        return winner_name, winner_data
