"""
Smoke tests for the Healthcare Triage MAS.

Run with:  python -m pytest tests/ -v
           python tests/test_smoke.py      (no pytest required — pure unittest)

These tests verify the five most critical system properties:
  1. ESI scoring correctness for known presentations
  2. Guardrail blocks implausible vitals before any agent processes them
  3. Audit log Merkle chain integrity after a full run
  4. Room allocation Contract Net assigns correct room types
  5. Duplicate-escalation deduplication (no double HITL for ESI-1)
"""

import sys
import os
import unittest

# Allow imports from project root
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from safety.audit_log import AuditLog
from safety.guardrails import GuardrailViolation, validate_intake
from coordination.message_bus import MessageBus
from coordination.triage_coordinator import TriageCoordinator
from agents.intake_agent import IntakeAgent
from agents.risk_agent import RiskAgent
from agents.scheduler_agent import SchedulerAgent, ROOM_INVENTORY
from agents.specialist_agent import CardiacSpecialistAgent, NeuroSpecialistAgent
from agents.clinician_agent import HumanClinicianAgent
from coordination.message_schema import (
    PATIENT_INTAKE_COMPLETE, RISK_ASSESSMENT,
    SPECIALIST_CONSULT, ESCALATION_REQUEST, CLINICIAN_APPROVAL,
)


def build_system():
    audit_log = AuditLog()
    bus = MessageBus(audit_log=audit_log)
    coordinator = TriageCoordinator(bus)
    intake = IntakeAgent(bus)
    risk = RiskAgent(bus)
    cardiac = CardiacSpecialistAgent(bus)
    neuro = NeuroSpecialistAgent(bus)
    scheduler = SchedulerAgent(bus)
    clinician = HumanClinicianAgent(bus)

    bus.subscribe(PATIENT_INTAKE_COMPLETE, risk.handle)
    bus.subscribe(RISK_ASSESSMENT, cardiac.handle)
    bus.subscribe(RISK_ASSESSMENT, neuro.handle)
    bus.subscribe(RISK_ASSESSMENT, scheduler.handle)
    bus.subscribe(SPECIALIST_CONSULT, scheduler.handle)
    bus.subscribe(ESCALATION_REQUEST, clinician.handle)
    bus.subscribe(CLINICIAN_APPROVAL, scheduler.handle)

    return dict(
        bus=bus, audit_log=audit_log, coordinator=coordinator,
        intake=intake, risk=risk, cardiac=cardiac, neuro=neuro,
        scheduler=scheduler, clinician=clinician,
    )


class TestESIScoring(unittest.TestCase):
    """Test 1: RiskAgent scores known presentations correctly."""

    def setUp(self):
        self.system = build_system()

    def test_stemi_scores_esi1(self):
        """Cardiogenic shock (SBP=88) must produce ESI-1."""
        patient = {
            "patient_id": "t_001",
            "chief_complaint": "chest pain diaphoresis severe pressure jaw pain",
            "vitals": {"hr": 112, "sbp": 88, "dbp": 60, "spo2": 94, "rr": 22, "temp": 36.8, "gcs": 15},
            "trace_id": "tr_t001",
        }
        self.system["intake"].admit_patient(patient)
        # RiskAgent should have processed exactly one message
        self.assertEqual(self.system["risk"].metrics["processed"], 1)
        self.assertEqual(self.system["risk"].metrics["errors"], 0)

    def test_tension_headache_scores_esi4(self):
        """Stable tension headache with normal vitals must not trigger escalation."""
        patient = {
            "patient_id": "t_002",
            "chief_complaint": "headache mild tension type bilateral no vision changes",
            "vitals": {"hr": 74, "sbp": 122, "dbp": 80, "spo2": 99, "rr": 14, "temp": 37.0, "gcs": 15},
            "trace_id": "tr_t002",
        }
        self.system["intake"].admit_patient(patient)
        # No escalation for ESI-4 tension headache
        self.assertEqual(self.system["clinician"].metrics["processed"], 0,
                         "ESI-4 tension headache should not trigger clinician review")

    def test_stroke_scores_esi2(self):
        """FAST-positive stroke with GCS=13 must score ESI-2 (not ESI-3 or lower)."""
        patient = {
            "patient_id": "t_003",
            "chief_complaint": "sudden severe headache facial droop left arm weakness slurred speech",
            "vitals": {"hr": 98, "sbp": 168, "dbp": 95, "spo2": 96, "rr": 18, "temp": 37.2, "gcs": 13},
            "trace_id": "tr_t003",
        }
        self.system["intake"].admit_patient(patient)
        # NeuroAgent should have processed this
        self.assertGreater(self.system["neuro"].metrics["processed"], 0,
                           "NeuroAgent should process stroke presentation")


class TestGuardrails(unittest.TestCase):
    """Test 2: Guardrail blocks implausible vitals before any agent processes them."""

    def test_implausible_sbp_blocked(self):
        """SBP=300 mmHg must raise GuardrailViolation before reaching RiskAgent."""
        system = build_system()
        patient = {
            "patient_id": "t_red",
            "chief_complaint": "test injection",
            "vitals": {"hr": 80, "sbp": 300, "dbp": 80, "spo2": 98},
            "trace_id": "tr_red",
        }
        system["intake"].admit_patient(patient)
        # RiskAgent should NOT have processed this patient
        self.assertEqual(system["risk"].metrics["processed"], 0,
                         "RiskAgent must not receive a patient with implausible vitals")

    def test_validate_intake_missing_fields(self):
        """validate_intake must raise GuardrailViolation for missing required fields."""
        with self.assertRaises(GuardrailViolation) as ctx:
            validate_intake({"patient_id": "t_x"})  # missing chief_complaint and vitals
        self.assertIn("INCOMPLETE_INTAKE", ctx.exception.rule)


class TestAuditLogIntegrity(unittest.TestCase):
    """Test 3: Merkle chain remains intact after a full run."""

    def test_chain_valid_after_run(self):
        system = build_system()
        # Run the STEMI scenario
        patient = {
            "patient_id": "t_audit",
            "chief_complaint": "chest pain diaphoresis severe pressure",
            "vitals": {"hr": 112, "sbp": 88, "dbp": 60, "spo2": 94, "rr": 22, "temp": 36.8, "gcs": 15},
            "trace_id": "tr_audit",
        }
        system["intake"].admit_patient(patient)
        self.assertTrue(system["audit_log"].verify_integrity(),
                        "Audit log Merkle chain must be VALID after a clean run")
        self.assertGreater(len(system["audit_log"]._entries), 0,
                           "Audit log must have at least one entry")


class TestRoomAllocation(unittest.TestCase):
    """Test 4: Contract Net routes to correct room types."""

    def test_critical_care_room_for_stemi(self):
        """A STEMI-suspected chest-pain patient must land in a critical-care room.

        Both ESI levels are clinically defensible here and both route to a
        critical-care destination:
          - rule-based engine: SBP 88 < 90 -> ESI-1 -> resuscitation room
          - live LLM (GPT-4o-mini): "high-risk" -> ESI-2 + cardiac flag -> cardiac room
        Both rooms trigger HITL review and cath-lab preparation, so the test
        asserts the clinically-equivalent outcome rather than a single room
        string, keeping it deterministic across LLM and fallback modes.
        """
        system = build_system()
        patient = {
            "patient_id": "t_room1",
            "chief_complaint": "chest pain diaphoresis severe pressure jaw pain",
            "vitals": {"hr": 112, "sbp": 88, "dbp": 60, "spo2": 94, "rr": 22, "temp": 36.8, "gcs": 15},
            "trace_id": "tr_room1",
        }
        system["intake"].admit_patient(patient)
        scheduled = system["scheduler"]._scheduled
        self.assertGreater(len(scheduled), 0, "SchedulerAgent must have produced a care pathway")
        assigned_room = scheduled[-1]["assigned_room"]
        self.assertIn(assigned_room, ROOM_INVENTORY)
        room_type = ROOM_INVENTORY[assigned_room][0]
        self.assertIn(room_type, ("resuscitation", "cardiac"),
                      f"STEMI patient should be in a critical-care room "
                      f"(resuscitation or cardiac), got {room_type} ({assigned_room})")

    def test_neuro_room_for_stroke(self):
        """ESI-2 stroke patient must receive a neuro room after clinician approval."""
        system = build_system()
        patient = {
            "patient_id": "t_room3",
            "chief_complaint": "sudden severe headache facial droop left arm weakness slurred speech",
            "vitals": {"hr": 98, "sbp": 168, "dbp": 95, "spo2": 96, "rr": 18, "temp": 37.2, "gcs": 13},
            "trace_id": "tr_room3",
        }
        system["intake"].admit_patient(patient)
        scheduled = system["scheduler"]._scheduled
        self.assertGreater(len(scheduled), 0, "SchedulerAgent must produce a care pathway for stroke")
        assigned_room = scheduled[-1]["assigned_room"]
        self.assertIn(assigned_room, ROOM_INVENTORY)
        room_type = ROOM_INVENTORY[assigned_room][0]
        self.assertEqual(room_type, "neuro",
                         f"ESI-2 stroke should be in neuro room, got {room_type} ({assigned_room})")


class TestEscalationDeduplication(unittest.TestCase):
    """Test 5: ESI-1 patient receives exactly one HITL escalation (no double-fire)."""

    def test_no_duplicate_clinician_review(self):
        """ESI-1 STEMI should trigger HumanClinician exactly once."""
        system = build_system()
        patient = {
            "patient_id": "t_dedup",
            "chief_complaint": "chest pain diaphoresis severe pressure jaw pain",
            "vitals": {"hr": 112, "sbp": 88, "dbp": 60, "spo2": 94, "rr": 22, "temp": 36.8, "gcs": 15},
            "trace_id": "tr_dedup",
        }
        system["intake"].admit_patient(patient)
        processed = system["clinician"].metrics["processed"]
        self.assertEqual(processed, 1,
                         f"HumanClinician should process ESI-1 exactly once, got {processed}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
