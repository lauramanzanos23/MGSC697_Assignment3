"""
RiskAgent — Emergency Severity Index (ESI) scoring and routing.

PRIMARY PATH  : GPT-4o-mini evaluates vitals + chief complaint and returns
                a structured JSON with esi_level, confidence, specialty_flags,
                and clinical reasoning.

FALLBACK PATH : If the OpenAI API is unavailable, a rule-based engine mirrors
                the published ESI v4 triage handbook criteria (Gilboy et al. 2012).

Escalation rules:
  - ESI 1         → always escalate to HumanClinician
  - ESI 2 + conf < 0.75 → escalate to HumanClinician
  - ESI 2-3 + cardiac flags → CardiacSpecialistAgent
  - ESI 2-3 + neuro flags   → NeuroSpecialistAgent
  - ESI 3-5, no flags       → SchedulerAgent directly
"""

from __future__ import annotations
import json
from agents.base_agent import BaseAgent
from agents.llm_client import llm_call
from coordination.message_schema import (
    TriageMessage,
    PATIENT_INTAKE_COMPLETE,
    RISK_ASSESSMENT,
    ESCALATION_REQUEST,
    PRIORITY_CRITICAL,
    PRIORITY_HIGH,
    PRIORITY_NORMAL,
)
from safety.guardrails import validate_risk_output, GuardrailViolation

# ── System prompt for GPT-4o-mini ─────────────────────────────────────────────
_ESI_SYSTEM_PROMPT = """\
You are an Emergency Severity Index (ESI v4) triage algorithm embedded in an urban \
Emergency Department information system.

Your task: given patient vitals and chief complaint, assign an ESI triage level and \
detect specialty routing flags.

━━━━ ESI Level Criteria (Gilboy et al. 2012) ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
ESI-1  Requires IMMEDIATE life-saving intervention. Examples: cardiac arrest, respiratory \
failure, unresponsive, severe haemorrhagic shock, SpO₂ < 85 with distress.
ESI-2  High risk situation OR confused/lethargic OR severe pain/distress. Cannot wait \
safely. Examples: STEMI-suspected chest pain, acute stroke symptoms, anaphylaxis, \
severe sepsis, ectopic pregnancy.
ESI-3  Stable but will require 2+ resources (labs, imaging, IV meds, IV fluids, specialty \
consult). May wait briefly.
ESI-4  Stable, requires exactly 1 resource (simple X-ray, simple lab, suturing, etc.).
ESI-5  Stable, requires NO resources (prescription refill, minor rash, suture removal).

━━━━ Vital Sign Danger Zone (move ESI one level lower / higher urgency) ━━━━━━━━━━━
HR > 100 or < 50 | SBP < 90 or > 180 | RR > 20 or < 10 | SpO₂ < 95% | GCS < 15

━━━━ Specialty Flags ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
"cardiac" → chest pain, palpitations, diaphoresis, syncope, STEMI symptoms, jaw/arm pain
"neuro"   → facial droop, arm/leg weakness, slurred speech, sudden severe headache, \
altered consciousness, seizure, positive FAST screen

━━━━ Output Format ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Return ONLY valid JSON — no extra text, no markdown:
{
  "esi_level": <integer 1-5>,
  "confidence": <float 0.00-1.00>,
  "specialty_flags": [<zero or more of: "cardiac", "neuro">],
  "reasoning": "<concise clinical reasoning, 1-2 sentences>",
  "immediate_concern": "<primary urgent finding, or null>"
}
"""

# ── Rule-based fallback keywords ───────────────────────────────────────────────
_CARDIAC_FLAGS = {
    "chest pain", "chest pressure", "chest tightness",
    "diaphoresis", "arm pain", "jaw pain", "palpitations",
    "syncope", "heart", "cardiac"
}
_NEURO_FLAGS = {
    "headache", "head pain", "facial droop", "arm weakness",
    "leg weakness", "slurred speech", "vision loss",
    "confusion", "altered consciousness", "seizure", "stroke", "fast"
}


class RiskAgent(BaseAgent):
    def __init__(self, bus):
        super().__init__("RiskAgent", bus)
        self._scored_cases: list[dict] = []
        self._escalation_count = 0

    def _handle(self, message: TriageMessage) -> None:
        if message.msg_type != PATIENT_INTAKE_COMPLETE:
            return

        payload = message.payload
        vitals = payload.get("vitals", {})
        complaint = payload.get("chief_complaint", "").lower()

        # ── LLM scoring (primary path) ──────────────────────────────────────
        user_content = json.dumps({
            "chief_complaint": payload.get("chief_complaint", ""),
            "vitals": vitals,
            "age": payload.get("age", "unknown"),
            "medical_history": payload.get("medical_history", []),
            "symptom_duration_minutes": payload.get("symptom_duration_minutes", 0),
        }, indent=2)

        # Fallback values computed by rule-based engine
        fb_esi, fb_conf, fb_reason = self._rule_based_esi(vitals, complaint)
        fb_flags = self._detect_specialty_flags(complaint)
        fallback = {
            "esi_level": fb_esi,
            "confidence": fb_conf,
            "specialty_flags": fb_flags,
            "reasoning": fb_reason,
            "immediate_concern": None,
        }

        result = llm_call(
            agent_id="RiskAgent",
            system_prompt=_ESI_SYSTEM_PROMPT,
            user_content=user_content,
            fallback=fallback,
        )

        esi_level  = int(result.get("esi_level", fb_esi))
        confidence = float(result.get("confidence", fb_conf))
        reasoning  = result.get("reasoning", fb_reason)
        specialty_flags = result.get("specialty_flags", fb_flags)

        # Clamp to valid range
        esi_level  = max(1, min(5, esi_level))
        confidence = max(0.0, min(1.0, confidence))

        # ── Build RISK_ASSESSMENT payload ───────────────────────────────────
        risk_payload = {
            "esi_level": esi_level,
            "confidence": confidence,
            "reasoning": reasoning,
            "specialty_flags": specialty_flags,
            "source_patient_id": payload.get("patient_id"),
            # Pass full intake data so specialist agents can use it for LLM calls
            "intake_data": payload,
        }

        # ── Guardrail validation ────────────────────────────────────────────
        try:
            validate_risk_output(risk_payload)
        except GuardrailViolation as e:
            print(f"  [GUARDRAIL] {e}")
            return

        # ── Determine priority ──────────────────────────────────────────────
        if esi_level == 1:
            priority = PRIORITY_CRITICAL
        elif esi_level == 2:
            priority = PRIORITY_HIGH
        else:
            priority = PRIORITY_NORMAL

        print(
            f"  ESI={esi_level}, confidence={confidence:.2f}, "
            f"flags={specialty_flags}, reason='{reasoning}'"
        )

        self._emit(
            msg_type=RISK_ASSESSMENT,
            patient_id=message.patient_id,
            payload=risk_payload,
            priority=priority,
            trace_id=message.trace_id,
            deadline_ms=30_000,
        )

        self._scored_cases.append({"esi": esi_level, "confidence": confidence})

        # ── Escalation ──────────────────────────────────────────────────────
        if esi_level == 1 or (esi_level == 2 and confidence < 0.75):
            self._escalation_count += 1
            self._emit(
                msg_type=ESCALATION_REQUEST,
                patient_id=message.patient_id,
                payload={
                    "reason": f"ESI {esi_level} — immediate clinician review required",
                    "risk_assessment": risk_payload,
                    "intake_data": payload,
                    "deadline_minutes": 10,
                },
                priority=PRIORITY_CRITICAL,
                trace_id=message.trace_id,
                deadline_ms=600_000,
            )

    # ── Rule-based fallback ────────────────────────────────────────────────────
    def _rule_based_esi(
        self, vitals: dict, complaint: str
    ) -> tuple[int, float, str]:
        """ESI v4 rule-based scoring — used when OpenAI API is unavailable."""
        self._tool_call("esi_scorer_local", latency_ms=5)

        hr   = vitals.get("hr", 80)
        sbp  = vitals.get("sbp", 120)
        spo2 = vitals.get("spo2", 98)
        gcs  = vitals.get("gcs", 15)
        rr   = vitals.get("rr", 16)

        # ESI 1
        if gcs <= 8 or sbp < 90 or spo2 < 85 or hr > 180 or rr > 40 or rr < 6:
            return 1, 0.95, "Life-threatening vital sign abnormality"
        if any(p in complaint for p in {
            "unresponsive", "no pulse", "not breathing", "cardiac arrest",
            "severe respiratory distress", "major trauma"
        }):
            return 1, 0.92, "Life-threatening chief complaint"

        # ESI 2
        high_risk_vitals = sbp < 90 or hr > 150 or spo2 < 92 or gcs < 14
        if any(p in complaint for p in {
            "chest pain", "stemi", "stroke", "facial droop", "arm weakness",
            "severe headache", "worst headache", "sudden vision loss",
            "diaphoresis", "severe dyspnea", "anaphylaxis"
        }) or high_risk_vitals:
            confidence = 0.88 if high_risk_vitals else 0.78
            return 2, confidence, "High-risk presentation"

        # ESI 3
        if any(p in complaint for p in {
            "abdominal pain", "back pain", "fracture", "laceration deep",
            "moderate pain", "vomiting", "fever", "shortness of breath mild"
        }):
            return 3, 0.82, "Multi-resource presentation"

        # ESI 4
        if any(p in complaint for p in {
            "sprain", "rash", "headache", "laceration", "ear pain",
            "sore throat", "urinary symptoms"
        }):
            return 4, 0.85, "Single-resource presentation"

        return 5, 0.80, "Non-urgent presentation"

    def _detect_specialty_flags(self, complaint: str) -> list[str]:
        flags = []
        if any(f in complaint for f in _CARDIAC_FLAGS):
            flags.append("cardiac")
        if any(f in complaint for f in _NEURO_FLAGS):
            flags.append("neuro")
        return flags

    @property
    def escalation_rate(self) -> float:
        if not self._scored_cases:
            return 0.0
        return self._escalation_count / len(self._scored_cases)

    @property
    def mean_confidence(self) -> float:
        if not self._scored_cases:
            return 0.0
        return sum(c["confidence"] for c in self._scored_cases) / len(self._scored_cases)
