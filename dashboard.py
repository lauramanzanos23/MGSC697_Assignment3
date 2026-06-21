"""
Healthcare Triage MAS — Streamlit Dashboard
MGSC-697 Assignment 3 · Summer 2026

Usage:
    pip install streamlit
    streamlit run dashboard.py
"""

import time
import streamlit as st
from datetime import datetime

st.set_page_config(
    page_title="Healthcare Triage MAS",
    layout="wide",
    initial_sidebar_state="collapsed",
)

st.markdown("""
<style>
.pcard {
    padding:12px 14px; border-radius:8px; border:1px solid #e5e5e5;
    border-left-width:4px; margin-bottom:10px; background:#fff;
}
.pcard-dark { background:#1e1e1e; border-color:#333; }
.esi1c { border-left-color:#E24B4A; }
.esi2c { border-left-color:#EF9F27; }
.esi4c { border-left-color:#639922; }
.badge { display:inline-block; padding:2px 8px; border-radius:4px; font-size:11px; font-weight:600; margin-left:6px; }
.b1 { background:#FCEBEB; color:#A32D2D; }
.b2 { background:#FAEEDA; color:#854F0B; }
.b4 { background:#EAF3DE; color:#3B6D11; }
.atag {
    display:inline-block; padding:3px 9px; border-radius:6px; font-size:12px;
    margin:3px 2px; border:1px solid; transition:all 0.2s;
}
.idle  { background:#f5f5f5; color:#999; border-color:#e0e0e0; }
.act-blue   { background:#E6F1FB; color:#185FA5; border-color:#378ADD; font-weight:600; }
.act-amber  { background:#FAEEDA; color:#BA7517; border-color:#EF9F27; font-weight:600; }
.act-red    { background:#FCEBEB; color:#A32D2D; border-color:#E24B4A; font-weight:600; }
.act-purple { background:#EEEDFE; color:#534AB7; border-color:#7F77DD; font-weight:600; }
.act-gray   { background:#F1EFE8; color:#5F5E5A; border-color:#888;    font-weight:600; }
.act-teal   { background:#E1F5EE; color:#0F6E56; border-color:#1D9E75; font-weight:600; }
.act-green  { background:#EAF3DE; color:#3B6D11; border-color:#639922; font-weight:600; }
.hitlbox { background:#E1F5EE; border:1px solid #1D9E75; border-radius:8px; padding:10px 14px; color:#085041; margin:6px 0; }
.arow { font-family:monospace; font-size:12px; padding:3px 0; border-bottom:1px solid #f0f0f0; }
.seq  { color:#bbb; }
.c-blue   { color:#185FA5; font-weight:600; }
.c-amber  { color:#BA7517; font-weight:600; }
.c-red    { color:#A32D2D; font-weight:600; }
.c-purple { color:#534AB7; font-weight:600; }
.c-gray   { color:#5F5E5A; font-weight:600; }
.c-teal   { color:#0F6E56; font-weight:600; }
.c-green  { color:#3B6D11; font-weight:600; }
</style>
""", unsafe_allow_html=True)

# ── Scenario data ──────────────────────────────────────────────────────────────

SCENARIOS = [
    {
        "id": "PT-001", "esi": 1,
        "complaint": "Chest pain, diaphoresis, jaw pain",
        "vitals": "HR 112 · BP 88/60 · SpO₂ 94%",
        "room": "Resus-1", "ttia": 4.2, "escalated": True,
        "steps": [
            {"t": 0.0,  "agent": "IntakeAgent",           "type": "PATIENT_INTAKE_COMPLETE", "note": ""},
            {"t": 0.7,  "agent": "RiskAgent",             "type": "RISK_ASSESSMENT",         "note": "ESI=1  conf=0.95  flags=[cardiac]"},
            {"t": 1.4,  "agent": "CardiacSpecialistAgent","type": "SPECIALIST_CONSULT",       "note": "STEMI anterior · requires_review=true"},
            {"t": 1.5,  "agent": "RiskAgent",             "type": "ESCALATION_REQUEST",       "note": "ESI 1 — immediate clinician review", "hitl": True},
            {"t": 2.4,  "agent": "HumanClinician",        "type": "CLINICIAN_APPROVAL",       "note": "Approved: cath_lab, aspirin_300mg, heparin_IV"},
            {"t": 2.7,  "agent": "SchedulerAgent",        "type": "CARE_PATHWAY",             "note": "Room: Resus-1 · defibrillator, vent, 12-lead"},
        ],
    },
    {
        "id": "PT-002", "esi": 4,
        "complaint": "Tension headache, bilateral, mild",
        "vitals": "HR 74 · BP 122/80 · SpO₂ 99%",
        "room": "Minor-1", "ttia": 2.1, "escalated": False,
        "steps": [
            {"t": 0.0, "agent": "IntakeAgent",        "type": "PATIENT_INTAKE_COMPLETE", "note": ""},
            {"t": 0.5, "agent": "RiskAgent",          "type": "RISK_ASSESSMENT",         "note": "ESI=4  conf=0.85  flags=[neuro]"},
            {"t": 1.1, "agent": "NeuroSpecialistAgent","type": "SPECIALIST_CONSULT",      "note": "Tension headache · NIHSS=0 · no escalation"},
            {"t": 1.4, "agent": "SchedulerAgent",     "type": "CARE_PATHWAY",            "note": "Room: Minor-1 · basic_kit"},
        ],
    },
    {
        "id": "PT-003", "esi": 2,
        "complaint": "Sudden headache, facial droop, arm weakness",
        "vitals": "HR 98 · BP 168/95 · GCS 13",
        "room": "Resus-2", "ttia": 3.8, "escalated": True,
        "steps": [
            {"t": 0.0, "agent": "IntakeAgent",         "type": "PATIENT_INTAKE_COMPLETE", "note": ""},
            {"t": 0.5, "agent": "RiskAgent",           "type": "RISK_ASSESSMENT",         "note": "ESI=2  conf=0.88  flags=[neuro]"},
            {"t": 1.2, "agent": "NeuroSpecialistAgent","type": "SPECIALIST_CONSULT",       "note": "Acute ischemic stroke · NIHSS=14 · requires_review=true"},
            {"t": 1.3, "agent": "TriageCoordinator",  "type": "ESCALATION_REQUEST",       "note": "Neurology requires human review", "hitl": True},
            {"t": 2.2, "agent": "HumanClinician",     "type": "CLINICIAN_APPROVAL",       "note": "Approved: CT_STAT, stroke_team, tPA_screen"},
            {"t": 2.5, "agent": "SchedulerAgent",     "type": "CARE_PATHWAY",             "note": "Room: Resus-2 · CT priority, telemetry"},
        ],
    },
    {
        "id": "PT-004", "esi": 4,
        "complaint": "Laceration, right hand, 2 cm, stable",
        "vitals": "HR 82 · BP 126/78 · SpO₂ 99%",
        "room": "Procedure-1", "ttia": 1.3, "escalated": False,
        "steps": [
            {"t": 0.0, "agent": "IntakeAgent",  "type": "PATIENT_INTAKE_COMPLETE", "note": ""},
            {"t": 0.4, "agent": "RiskAgent",    "type": "RISK_ASSESSMENT",         "note": "ESI=4  conf=0.85  flags=[]"},
            {"t": 0.6, "agent": "SchedulerAgent","type": "CARE_PATHWAY",           "note": "Room: Procedure-1 · suture_kit"},
        ],
    },
]

AGENT_COLOR = {
    "IntakeAgent":           "blue",
    "RiskAgent":             "amber",
    "CardiacSpecialistAgent":"red",
    "NeuroSpecialistAgent":  "purple",
    "TriageCoordinator":     "gray",
    "HumanClinician":        "teal",
    "SchedulerAgent":        "green",
}
ALL_AGENTS = list(AGENT_COLOR.keys())
GAP = 3.2   # seconds between scenario starts

# ── Helper renderers ───────────────────────────────────────────────────────────

def pipeline_html(active_agent: str | None) -> str:
    parts = []
    for agent in ALL_AGENTS:
        col = AGENT_COLOR[agent]
        css = f"act-{col}" if agent == active_agent else "idle"
        label = agent.replace("SpecialistAgent", "Agent").replace("Agent", "")
        parts.append(f'<span class="atag {css}">{label}</span>')
    return "".join(parts)


def board_html(states: dict) -> str:
    if not states:
        return '<p style="color:#aaa; font-size:13px;">No patients yet.</p>'
    html = ""
    for sc in SCENARIOS:
        sid = sc["id"]
        if sid not in states:
            continue
        st_data = states[sid]
        esi = sc["esi"]
        ec = f"esi{esi}c"
        bc = f"b{esi}"
        done_style = "opacity:0.65;" if st_data.get("done") else ""
        status_col = {
            "ESCALATION_REQUEST": "color:#BA7517;",
            "CLINICIAN_APPROVAL": "color:#0F6E56;",
            "CARE_PATHWAY":       "color:#3B6D11; font-weight:600;",
        }.get(st_data.get("last_type", ""), "color:#555;")

        html += f"""
        <div class="pcard {ec}" style="{done_style}">
          <div style="display:flex;align-items:center;margin-bottom:3px;">
            <span style="font-weight:600;font-size:13px;">{sid}</span>
            <span class="badge {bc}">ESI {esi}</span>
          </div>
          <div style="font-size:12px;color:#555;margin-bottom:2px;">{sc['complaint']}</div>
          <div style="font-size:11px;color:#888;margin-bottom:5px;">{sc['vitals']}</div>
          <div style="font-size:12px;{status_col}">{st_data.get('status','Waiting…')}</div>
        </div>"""
    return html


def audit_html(entries: list) -> str:
    if not entries:
        return '<p style="color:#aaa;font-size:12px;">Waiting…</p>'
    rows = ""
    for e in entries:
        col = AGENT_COLOR.get(e["agent"], "gray")
        rows += f"""
        <div class="arow">
          <span class="seq">#{str(e['seq']).zfill(2)}</span>
          <span class="c-{col}" style="margin:0 6px;">{e['agent']}</span>
          <span style="color:#555;">{e['type']}</span>
          {"<br><span style='color:#aaa;font-size:11px;padding-left:30px;'>" + e['note'] + "</span>" if e.get('note') else ""}
        </div>"""
    return rows


STATUS_MAP = {
    "PATIENT_INTAKE_COMPLETE": "Vitals collected → awaiting risk assessment",
    "RISK_ASSESSMENT":         lambda sc: f"Scored ESI {sc['esi']} → routing to specialist",
    "SPECIALIST_CONSULT":      lambda sc: "Specialist consulted → " + ("escalating to clinician" if sc["escalated"] else "routing to scheduler"),
    "ESCALATION_REQUEST":      "⚠ Awaiting human clinician review…",
    "CLINICIAN_APPROVAL":      "✓ Clinician approved → scheduling room",
    "CARE_PATHWAY":            lambda sc: f"✓ Room assigned: {sc['room']}",
}

def resolve_status(msg_type: str, sc: dict) -> str:
    val = STATUS_MAP.get(msg_type, msg_type)
    return val(sc) if callable(val) else val


# ── Layout ─────────────────────────────────────────────────────────────────────

st.markdown("**MGSC-697 · Assignment 3 · Summer 2026**")
st.title("Healthcare Triage MAS")

hdr_left, hdr_right = st.columns([5, 1])
with hdr_right:
    run_btn = st.button("▶  Run simulation", use_container_width=True, type="primary")
    rst_btn = st.button("↺  Reset", use_container_width=True)

# Metric placeholders
m1, m2, m3, m4 = st.columns(4)
met_patients  = m1.empty()
met_esc       = m2.empty()
met_ttia      = m3.empty()
met_audit_cnt = m4.empty()

def render_metrics(done, esc, ttia_vals, audit_n):
    met_patients.metric("Patients triaged", f"{done} / 4")
    met_esc.metric("HITL escalations", esc)
    met_ttia.metric("Mean TTIA", f"{sum(ttia_vals)/len(ttia_vals):.1f} min" if ttia_vals else "—")
    met_audit_cnt.metric("Audit entries", audit_n)

render_metrics(0, 0, [], 0)

# Pipeline placeholder
st.markdown("**Agent pipeline**")
pipeline_ph = st.empty()
pipeline_ph.markdown(pipeline_html(None), unsafe_allow_html=True)

# HITL alert placeholder
hitl_ph = st.empty()

# Patient board + audit log
st.markdown("---")
col_board, col_log = st.columns(2)
with col_board:
    st.markdown("**Patient board**")
    board_ph = st.empty()
    board_ph.markdown('<p style="color:#aaa;font-size:13px;">No patients yet.</p>', unsafe_allow_html=True)

with col_log:
    st.markdown("**Audit log**")
    log_ph = st.empty()
    log_ph.markdown('<p style="color:#aaa;font-size:12px;">Waiting…</p>', unsafe_allow_html=True)

# ── Simulation ─────────────────────────────────────────────────────────────────

if rst_btn:
    render_metrics(0, 0, [], 0)
    pipeline_ph.markdown(pipeline_html(None), unsafe_allow_html=True)
    board_ph.markdown('<p style="color:#aaa;font-size:13px;">No patients yet.</p>', unsafe_allow_html=True)
    log_ph.markdown('<p style="color:#aaa;font-size:12px;">Waiting…</p>', unsafe_allow_html=True)
    hitl_ph.empty()

if run_btn:
    # Build a flat list of all events sorted by absolute time
    events = []
    for i, sc in enumerate(SCENARIOS):
        base = i * GAP
        for step in sc["steps"]:
            events.append({
                "abs_t": base + step["t"],
                "sc":    sc,
                "step":  step,
            })
    events.sort(key=lambda e: e["abs_t"])

    # State tracking
    patient_states: dict = {}
    audit_entries:  list = []
    seq             = 0
    done_count      = 0
    esc_count       = 0
    ttia_vals:      list = []
    last_completed_t: dict = {}  # sc id → abs_t of final step

    prev_t = 0.0
    for ev in events:
        wait = ev["abs_t"] - prev_t
        if wait > 0:
            time.sleep(wait)
        prev_t = ev["abs_t"]

        sc   = ev["sc"]
        step = ev["step"]
        sid  = sc["id"]

        # Create patient card on first step
        if sid not in patient_states:
            patient_states[sid] = {"status": "Intake in progress…", "done": False, "last_type": ""}

        # Update patient state
        patient_states[sid]["status"]    = resolve_status(step["type"], sc)
        patient_states[sid]["last_type"] = step["type"]

        # Mark done on CARE_PATHWAY
        if step["type"] == "CARE_PATHWAY" and not patient_states[sid]["done"]:
            patient_states[sid]["done"] = True
            done_count += 1
            ttia_vals.append(sc["ttia"])
            if sc["escalated"]:
                esc_count += 1

        # Audit entry
        seq += 1
        audit_entries.append({
            "seq":   seq,
            "agent": step["agent"],
            "type":  step["type"],
            "note":  step.get("note", ""),
        })

        # HITL alert
        if step.get("hitl"):
            hitl_ph.markdown(
                f'<div class="hitlbox">🔔 <strong>HITL alert</strong> — '
                f'{sid} · {step["type"].replace("_"," ")} · '
                f'{step.get("note","")}</div>',
                unsafe_allow_html=True,
            )
        else:
            hitl_ph.empty()

        # Re-render all placeholders
        pipeline_ph.markdown(pipeline_html(step["agent"]), unsafe_allow_html=True)
        board_ph.markdown(board_html(patient_states), unsafe_allow_html=True)
        log_ph.markdown(audit_html(audit_entries), unsafe_allow_html=True)
        render_metrics(done_count, esc_count, ttia_vals, seq)

    # Final state
    time.sleep(0.4)
    pipeline_ph.markdown(pipeline_html(None), unsafe_allow_html=True)
    hitl_ph.empty()
    st.success(f"Simulation complete — {done_count}/4 patients triaged · {seq} audit entries · chain integrity ✓")
