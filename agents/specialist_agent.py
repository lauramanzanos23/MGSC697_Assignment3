"""
SpecialistAgent — domain-specific clinical consultation.

Two variants:
  - CardiacSpecialistAgent: cardiology domain (ACC/AHA 2024 guidelines)
  - NeuroSpecialistAgent:   neurology domain  (AHA/ASA 2023 guidelines)

PRIMARY PATH  : GPT-4o-mini performs guideline-aligned clinical reasoning using
                patient vitals, chief complaint, and ESI context.

FALLBACK PATH : If the OpenAI API is unavailable, rule-based logic returns a
                conservative hypothesis matching ESI level.

Each specialist:
  1. Subscribes to RISK_ASSESSMENT messages with its specialty flag.
  2. Calls GPT-4o-mini with a guideline-grounded system prompt.
  3. Emits a SPECIALIST_CONSULT message with hypothesis and recommendations.
  4. Sets requires_human_review=True for all ESI 1-2 cases.
"""

from __future__ import annotations
import json
from agents.base_agent import BaseAgent
from agents.llm_client import llm_call
from coordination.message_schema import (
    TriageMessage,
    RISK_ASSESSMENT,
    SPECIALIST_CONSULT,
    PRIORITY_CRITICAL,
    PRIORITY_HIGH,
    PRIORITY_NORMAL,
)
from safety.guardrails import validate_specialist_output, GuardrailViolation


# ─────────────────────────────────────────────────────────────────────────────
#  CARDIAC
# ─────────────────────────────────────────────────────────────────────────────

_CARDIAC_SYSTEM_PROMPT = """\
You are a cardiology AI assistant embedded in an Emergency Department triage system. \
Apply ACC/AHA STEMI/NSTEMI guidelines (2024 update) to the patient data provided.

Your task: produce a differential diagnosis, recommend immediate actions, and \
indicate whether a cath-lab activation is warranted.

━━━━ Clinical Reasoning Framework ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
- STEMI criteria: ST elevation ≥1 mm in ≥2 contiguous limb leads OR ≥2 mm in \
  ≥2 contiguous precordial leads, OR new LBBB with ischaemic symptoms.
- NSTEMI: troponin rise + ischaemic symptoms WITHOUT persistent ST elevation.
- High-risk NSTEMI features: dynamic ECG changes, GRACE score >140, ongoing \
  chest pain at rest, haemodynamic instability.
- ACS mimics to consider: aortic dissection (tearing pain, pulse differential), \
  pulmonary embolism (pleuritic pain, tachycardia), myocarditis (young patient, \
  viral prodrome).

━━━━ Vital Sign Flags ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Killip class II-IV indicators: crackles, S3, JVD, cardiogenic shock (SBP < 90).

━━━━ Output Format ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Return ONLY valid JSON — no extra text, no markdown:
{
  "hypothesis": "<primary diagnosis and supporting evidence>",
  "differential": ["<alternative 1>", "<alternative 2>"],
  "stemi_criteria_met": <true|false>,
  "cath_lab_activation": <true|false>,
  "recommendations": ["<action 1>", "<action 2>", ...],
  "requires_human_review": <true|false>,
  "reasoning": "<concise 2-3 sentence clinical rationale>",
  "guideline_source": "ACC/AHA STEMI Guidelines 2024"
}
"""

_CARDIAC_FALLBACK_ESI12 = {
    "hypothesis": "Suspected STEMI (anterior) — ST elevation, high-risk presentation",
    "differential": ["NSTEMI", "Aortic dissection", "Pulmonary embolism"],
    "stemi_criteria_met": True,
    "cath_lab_activation": True,
    "recommendations": [
        "cath_lab_activation", "aspirin_300mg_PO",
        "heparin_IV_bolus", "12-lead_ECG_repeat_15min", "continuous_monitoring"
    ],
    "requires_human_review": True,
    "reasoning": "High-risk ESI 2 cardiac presentation; STEMI assumed pending ECG confirmation.",
    "guideline_source": "ACC/AHA STEMI Guidelines 2024",
}

_CARDIAC_FALLBACK_ESI345 = {
    "hypothesis": "NSTEMI / unstable angina — elevated troponin trend, no ST elevation",
    "differential": ["Stable angina", "GERD", "Musculoskeletal chest pain"],
    "stemi_criteria_met": False,
    "cath_lab_activation": False,
    "recommendations": [
        "troponin_serial_6h", "ECG_repeat_1h",
        "aspirin_81mg_PO", "cardiology_consult_routine"
    ],
    "requires_human_review": False,
    "reasoning": "Lower-risk cardiac presentation; serial troponin and monitoring appropriate.",
    "guideline_source": "ACC/AHA STEMI Guidelines 2024",
}


class CardiacSpecialistAgent(BaseAgent):
    def __init__(self, bus):
        super().__init__("CardiacSpecialistAgent", bus)

    def _handle(self, message: TriageMessage) -> None:
        if message.msg_type != RISK_ASSESSMENT:
            return
        payload = message.payload
        if "cardiac" not in payload.get("specialty_flags", []):
            return

        esi = payload.get("esi_level", 3)
        intake = payload.get("intake_data", {})

        print(f"  [CardiacAgent] Evaluating cardiac presentation (ESI {esi})")

        # Simulate clinical tool suite
        self._tool_call("ecg_interpreter",           latency_ms=40)
        self._tool_call("troponin_trend_analyzer",   latency_ms=30)
        self._tool_call("stemi_criteria_checker",    latency_ms=20)
        self._tool_call("cardiac_protocol_lookup",   latency_ms=15)

        # ── LLM call ──────────────────────────────────────────────────────────
        user_content = json.dumps({
            "esi_level":          esi,
            "esi_reasoning":      payload.get("reasoning", ""),
            "chief_complaint":    intake.get("chief_complaint", ""),
            "vitals":             intake.get("vitals", {}),
            "age":                intake.get("age", "unknown"),
            "medical_history":    intake.get("medical_history", []),
            "symptom_duration_minutes": intake.get("symptom_duration_minutes", 0),
        }, indent=2)

        fallback = _CARDIAC_FALLBACK_ESI12 if esi <= 2 else _CARDIAC_FALLBACK_ESI345

        result = llm_call(
            agent_id="CardiacSpecialistAgent",
            system_prompt=_CARDIAC_SYSTEM_PROMPT,
            user_content=user_content,
            fallback=fallback,
        )

        hypothesis    = result.get("hypothesis", fallback["hypothesis"])
        stemi         = bool(result.get("stemi_criteria_met", fallback["stemi_criteria_met"]))
        recs          = result.get("recommendations", fallback["recommendations"])
        req_review    = bool(result.get("requires_human_review", fallback["requires_human_review"]))

        # Safety override: ESI 1/2 always requires human review
        if esi <= 2:
            req_review = True

        priority = PRIORITY_CRITICAL if req_review else PRIORITY_HIGH

        consult_payload = {
            "specialty":           "cardiac",
            "hypothesis":          hypothesis,
            "differential":        result.get("differential", []),
            "stemi_criteria_met":  stemi,
            "cath_lab_activation": result.get("cath_lab_activation", stemi),
            "recommendations":     recs,
            "requires_human_review": req_review,
            "esi_level":           esi,
            "guideline_source":    result.get("guideline_source", "ACC/AHA STEMI Guidelines 2024"),
        }

        try:
            validate_specialist_output(consult_payload)
        except GuardrailViolation as e:
            print(f"  [GUARDRAIL] {e}")
            return

        print(f"  hypothesis='{hypothesis}'")
        print(f"  stemi={stemi}, requires_human_review={req_review}")
        print(f"  recommendations={recs}")

        self._emit(
            msg_type=SPECIALIST_CONSULT,
            patient_id=message.patient_id,
            payload=consult_payload,
            priority=priority,
            trace_id=message.trace_id,
            deadline_ms=600_000,
        )


# ─────────────────────────────────────────────────────────────────────────────
#  NEURO
# ─────────────────────────────────────────────────────────────────────────────

_NEURO_SYSTEM_PROMPT = """\
You are a neurology AI assistant embedded in an Emergency Department triage system. \
Apply AHA/ASA Acute Ischemic Stroke guidelines (2023 update) and current NIHSS \
scoring criteria.

Your task: screen for acute ischemic stroke, calculate a NIHSS estimate, \
determine tPA eligibility window, and recommend imaging.

━━━━ Clinical Reasoning Framework ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
- FAST criteria: Facial droop, Arm drift, Speech slurring, Time (onset).
- Stroke mimics: Todd's paralysis post-seizure, hemiplegic migraine, hypoglycaemia \
  (check glucose), Bell's palsy (peripheral VII — forehead spared?).
- tPA window: 3-4.5 h from symptom onset (AIS-IV extended criteria up to 4.5 h).
- Contraindications to tPA: BP > 185/110 not controlled, recent surgery, INR > 1.7, \
  platelets < 100k.
- Large vessel occlusion (LVO) indicators: NIHSS ≥ 6, gaze preference, severe hemi.

━━━━ Estimated NIHSS Tiers ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
0   : No stroke symptoms.
1-4 : Minor stroke.
5-15: Moderate stroke — often LVO candidate.
16+ : Severe stroke.

━━━━ Output Format ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Return ONLY valid JSON — no extra text, no markdown:
{
  "hypothesis": "<primary diagnosis and key supporting findings>",
  "differential": ["<alternative 1>", "<alternative 2>"],
  "nihss_estimate": <integer 0-42>,
  "tpa_candidate": <true|false>,
  "lvo_suspected": <true|false>,
  "recommendations": ["<action 1>", "<action 2>", ...],
  "requires_human_review": <true|false>,
  "reasoning": "<concise 2-3 sentence clinical rationale>",
  "guideline_source": "AHA/ASA Stroke Guidelines 2023"
}
"""

_NEURO_FALLBACK_ESI12 = {
    "hypothesis": "Acute ischemic stroke — FAST criteria positive, NIHSS estimated 14",
    "differential": ["Hemiplegic migraine", "Todd's paralysis", "Hypoglycaemia"],
    "nihss_estimate": 14,
    "tpa_candidate": True,
    "lvo_suspected": True,
    "recommendations": [
        "CT_head_STAT", "CT_angio_STAT", "stroke_team_activation",
        "tPA_eligibility_screen", "NPO_order", "BP_management_protocol"
    ],
    "requires_human_review": True,
    "reasoning": "High-risk ESI 2 neuro presentation; acute stroke assumed pending CT confirmation.",
    "guideline_source": "AHA/ASA Stroke Guidelines 2023",
}

_NEURO_FALLBACK_ESI345 = {
    "hypothesis": "Tension-type headache — no focal neurology, NIHSS 0",
    "differential": ["Migraine", "Hypertensive headache", "Subarachnoid haemorrhage"],
    "nihss_estimate": 0,
    "tpa_candidate": False,
    "lvo_suspected": False,
    "recommendations": [
        "analgesic_protocol", "hydration_IV", "neurology_consult_outpatient"
    ],
    "requires_human_review": False,
    "reasoning": "Lower-risk neuro presentation; outpatient follow-up after symptom management.",
    "guideline_source": "AHA/ASA Stroke Guidelines 2023",
}


class NeuroSpecialistAgent(BaseAgent):
    def __init__(self, bus):
        super().__init__("NeuroSpecialistAgent", bus)

    def _handle(self, message: TriageMessage) -> None:
        if message.msg_type != RISK_ASSESSMENT:
            return
        payload = message.payload
        if "neuro" not in payload.get("specialty_flags", []):
            return

        esi = payload.get("esi_level", 3)
        intake = payload.get("intake_data", {})

        print(f"  [NeuroAgent] Evaluating neurological presentation (ESI {esi})")

        # Simulate clinical tool suite
        self._tool_call("nihss_calculator",      latency_ms=35)
        self._tool_call("fast_criteria_checker", latency_ms=20)
        self._tool_call("ct_urgency_flag",       latency_ms=15)
        self._tool_call("stroke_protocol_lookup",latency_ms=15)

        # ── LLM call ──────────────────────────────────────────────────────────
        user_content = json.dumps({
            "esi_level":          esi,
            "esi_reasoning":      payload.get("reasoning", ""),
            "chief_complaint":    intake.get("chief_complaint", ""),
            "vitals":             intake.get("vitals", {}),
            "age":                intake.get("age", "unknown"),
            "medical_history":    intake.get("medical_history", []),
            "symptom_duration_minutes": intake.get("symptom_duration_minutes", 0),
        }, indent=2)

        fallback = _NEURO_FALLBACK_ESI12 if esi <= 2 else _NEURO_FALLBACK_ESI345

        result = llm_call(
            agent_id="NeuroSpecialistAgent",
            system_prompt=_NEURO_SYSTEM_PROMPT,
            user_content=user_content,
            fallback=fallback,
        )

        hypothesis    = result.get("hypothesis", fallback["hypothesis"])
        nihss         = int(result.get("nihss_estimate", fallback["nihss_estimate"]))
        recs          = result.get("recommendations", fallback["recommendations"])
        req_review    = bool(result.get("requires_human_review", fallback["requires_human_review"]))

        # Safety override: ESI 1/2 always requires human review
        if esi <= 2:
            req_review = True

        priority = PRIORITY_CRITICAL if req_review else PRIORITY_NORMAL

        consult_payload = {
            "specialty":           "neuro",
            "hypothesis":          hypothesis,
            "differential":        result.get("differential", []),
            "nihss_score":         nihss,
            "tpa_candidate":       result.get("tpa_candidate", fallback["tpa_candidate"]),
            "lvo_suspected":       result.get("lvo_suspected", fallback["lvo_suspected"]),
            "recommendations":     recs,
            "requires_human_review": req_review,
            "esi_level":           esi,
            "guideline_source":    result.get("guideline_source", "AHA/ASA Stroke Guidelines 2023"),
        }

        try:
            validate_specialist_output(consult_payload)
        except GuardrailViolation as e:
            print(f"  [GUARDRAIL] {e}")
            return

        print(f"  hypothesis='{hypothesis}'")
        print(f"  NIHSS={nihss}, tpa_candidate={result.get('tpa_candidate')}, "
              f"requires_human_review={req_review}")

        self._emit(
            msg_type=SPECIALIST_CONSULT,
            patient_id=message.patient_id,
            payload=consult_payload,
            priority=priority,
            trace_id=message.trace_id,
            deadline_ms=600_000,
        )
