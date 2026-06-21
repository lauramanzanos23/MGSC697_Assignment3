# Healthcare Triage Team — Multi-Agent System
### MGSC-697 Assignment 3 · Summer 2026

---

## Table of Contents

1. [System Brief](#1-system-brief)
2. [Why MAS](#2-why-mas--why-a-single-agent-is-not-enough)
3. [Agent Roster](#3-agent-roster)
4. [Architecture Diagram](#4-architecture-diagram)
5. [Communication Contract](#5-communication-contract)
6. [Coordination Mechanism](#6-coordination-mechanism)
7. [Incentive Analysis](#7-incentive-analysis)
8. [Emergence](#8-emergence)
9. [Interoperability — A2A and MCP](#9-interoperability--a2a-and-mcp)
10. [Prototype & Simulation](#10-prototype--simulation)
11. [Evaluation Plan](#11-evaluation-plan)
12. [Safety & Governance](#12-safety--governance)
13. [MARL Bridge](#13-marl-bridge)

---

## 1. System Brief

### Use Case

An urban emergency department (ED) receives between 80 and 200 patient visits per day. Triage — the process of assessing severity and routing patients to the right care — is currently performed sequentially by a small nursing team using the Emergency Severity Index (ESI), a five-level acuity scale. Peak-hours bottlenecks lead to patients waiting 90+ minutes before initial assessment, a delay associated with measurable increases in adverse outcomes for time-sensitive conditions like STEMI and ischemic stroke.

This project designs and prototypes a multi-agent triage assistant that runs alongside human clinicians, parallelising intake, risk assessment, specialist consultation, and resource scheduling — while keeping a human clinician in the decision loop for all high-acuity cases.

### Stakeholders

| Stakeholder | Role | Concern |
|---|---|---|
| Triage nurses | Primary users | Cognitive load reduction; override authority |
| Attending physicians | Clinical reviewers | Diagnostic accuracy; liability |
| ED operations manager | System owner | Throughput, cost, and SLA compliance |
| Patients | Recipients of care | Safety, wait time, information |
| Hospital IT / compliance | Operators | HIPAA, audit, integration |
| Insurers / payers | Indirect | Resource utilisation, appropriate coding |

### Objective

Reduce mean time-to-initial-assessment (TTIA) by 40 % for ESI 1–2 patients, without increasing the rate of undertriage below the clinically acceptable threshold of < 1 % (Joint Commission standard). All agent actions are logged. No agent may administer or order treatment autonomously; the system's scope ends at a clinician-approved care plan.

### Failure Stakes

A false-negative risk score (undertriage) on a STEMI or stroke patient can result in permanent disability or death within a 90-minute window. A false-positive (overtriage) wastes scarce critical-care resources. Either failure, if systematic, carries legal liability, regulatory sanction (CMS condition of participation), and reputational harm. The consequences of failure are irreversible; the architecture must reflect that.

---

## 2. Why MAS — Why a Single Agent is Not Enough

A single monolithic LLM agent fails this use case along five independent axes.

**Specialisation.** Cardiac and neurological triage require deep domain expertise that conflicts in prompt space. A single agent instructed to be simultaneously "an expert cardiologist" and "an expert neurologist" exhibits prompt dilution; a system of specialist agents each holding narrow, verified context performs measurably better on domain-specific recall and precision (Wooldridge 2009, §3.2).

**Parallelism.** A monolithic agent processes patients serially. In a busy ED, multiple patients must be assessed simultaneously. A MAS naturally parallelises: four patients can move through intake concurrently while the RiskAgent fans out specialist consultations.

**Context window and memory.** A single agent accumulating a full session's patient histories, lab results, imaging notes, and scheduling state would exhaust a practical context window in under an hour. Specialist agents hold only the context relevant to their role.

**Resilience.** A single-point agent failure halts all triage. A MAS degrades gracefully: if the SchedulerAgent is unavailable, clinical assessment still proceeds and a human completes scheduling manually.

**Accountability.** Audit trails in a monolithic agent collapse into a single opaque log. A MAS produces per-agent evidence — each decision is attributed to a specific role, its inputs, and its confidence — which is what clinical governance and legal discovery require.

The MAS is not simpler. It earns its complexity by delivering capabilities that a monolith cannot safely provide.

---

## 3. Agent Roster

### 3.1 IntakeAgent

| Field | Value |
|---|---|
| **Role** | Patient intake and data collection |
| **Responsibility** | Parse registration data, collect chief complaint, record vitals (HR, BP, SpO₂, RR, Temp, GCS), flag missing data, emit a structured `PatientRecord` |
| **Tools** | `ehr_lookup(mrn)`, `vitals_reader(device_id)`, `icd10_lookup(symptom_text)` |
| **Memory** | Ephemeral session state per patient encounter; no cross-patient memory |
| **Permissions** | Read: EHR demographics, vitals devices. Write: intake record to shared event bus. Cannot write to clinical notes or orders. |
| **Output message type** | `PATIENT_INTAKE_COMPLETE` |

### 3.2 RiskAgent

| Field | Value |
|---|---|
| **Role** | Acuity scoring and escalation gating |
| **Responsibility** | Apply ESI algorithm to the `PatientRecord`; produce a risk score (ESI 1–5 + confidence interval); decide whether to route to specialist, auto-triage to lower acuity, or escalate to human |
| **Tools** | `esi_scorer(vitals, complaint)`, `dx_differential(symptoms)`, `risk_lookup(icd10_code)` |
| **Memory** | Short-term: last 30 scored records (for calibration drift detection). No individual patient memory across visits. |
| **Permissions** | Read: intake records. Write: risk assessment to bus. Cannot modify intake data. Cannot communicate directly with SchedulerAgent (must go through coordinator). |
| **Escalation rule** | ESI 1 → always escalate to HumanClinician. ESI 2 with confidence < 0.75 → escalate. ESI 3–5 → proceed to Specialist or Scheduler autonomously. |
| **Output message type** | `RISK_ASSESSMENT` |

### 3.3 CardiacSpecialistAgent

| Field | Value |
|---|---|
| **Role** | Cardiology domain expert |
| **Responsibility** | Evaluate cases with cardiac chief complaint or risk flags (chest pain, diaphoresis, ECG changes, troponin elevation); produce diagnostic hypothesis and recommended workup |
| **Tools** | `ecg_interpreter(ecg_data)`, `troponin_trend_analyzer(labs)`, `cardiac_protocol_lookup(diagnosis)`, `stemi_criteria_checker(ecg)` |
| **Memory** | Retrieval-augmented: ACC/AHA guideline index (read-only). No patient history beyond current encounter. |
| **Permissions** | Read: risk assessment, vitals, ECG data, labs. Write: specialist consult note to bus. Cannot write orders. |
| **Output message type** | `SPECIALIST_CONSULT` |

### 3.4 NeuroSpecialistAgent

| Field | Value |
|---|---|
| **Role** | Neurology domain expert |
| **Responsibility** | Evaluate cases with neurological flags (sudden headache, facial droop, limb weakness, altered consciousness, FAST criteria); produce diagnostic hypothesis, stroke probability score, and recommended workup |
| **Tools** | `nihss_calculator(exam_data)`, `stroke_protocol_lookup(presentation)`, `ct_urgency_flag(symptoms)`, `fast_criteria_checker(exam)` |
| **Memory** | Retrieval-augmented: AHA/ASA stroke guideline index (read-only). No patient history beyond current encounter. |
| **Permissions** | Read: risk assessment, vitals, neuro exam. Write: specialist consult note to bus. Cannot write orders. |
| **Output message type** | `SPECIALIST_CONSULT` |

### 3.5 SchedulerAgent

| Field | Value |
|---|---|
| **Role** | Resource allocation and bed management |
| **Responsibility** | Assign patients to rooms, staff, and diagnostic queues based on acuity, resource availability, and wait-time SLAs; emit a care pathway |
| **Tools** | `room_availability_query()`, `staff_roster_query()`, `ct_queue_status()`, `lab_queue_status()`, `bed_board_write(patient_id, room, priority)` |
| **Memory** | Shared state: current ED census, room occupancy map, staff shift schedule (TTL: 5 minutes with refresh). |
| **Permissions** | Read: specialist consult, risk score, resource availability. Write: bed board, scheduling queue. Cannot write clinical notes. |
| **Output message type** | `CARE_PATHWAY` |

### 3.6 HumanClinicianAgent (HITL)

| Field | Value |
|---|---|
| **Role** | Human-in-the-loop clinical reviewer |
| **Responsibility** | Receive escalated cases with a structured summary packet; review, override, or approve the agent-recommended care plan within a 10-minute SLA; sign orders |
| **Tools** | Clinical workstation dashboard (Slack-style approval UI), EHR order entry |
| **Memory** | Full EHR access; human cognitive memory |
| **Permissions** | Full read/write across all clinical systems. Can override any agent output. Can pause the agent pipeline for a specific patient. |
| **Trigger conditions** | ESI 1 always. ESI 2 + low confidence. Any specialist output flagged `requires_human_review: true`. SchedulerAgent resource conflict. |
| **Output message type** | `CLINICIAN_APPROVAL` / `CLINICIAN_OVERRIDE` |

---

## 4. Architecture Diagram

```mermaid
flowchart TD
    P([Patient Arrives]) --> IA[IntakeAgent\nCollects vitals & chief complaint]
    IA -->|PATIENT_INTAKE_COMPLETE| EB[(Event Bus\nPub-Sub)]
    EB -->|subscribe| RA[RiskAgent\nESI scoring & routing]

    RA -->|ESI 1 or low-confidence ESI 2| HC[HumanClinician\nHITL Review]
    RA -->|ESI 2-3 cardiac flags| CA[CardiacSpecialistAgent]
    RA -->|ESI 2-3 neuro flags| NA[NeuroSpecialistAgent]
    RA -->|ESI 4-5| SA[SchedulerAgent\nResource allocation]

    CA -->|SPECIALIST_CONSULT| EB
    NA -->|SPECIALIST_CONSULT| EB

    EB -->|subscribe| SA
    EB -->|escalation| HC

    HC -->|CLINICIAN_APPROVAL| EB
    SA -->|CARE_PATHWAY| EB

    EB -->|subscribe| AL[(Audit Log\nImmutable append-only)]
    EB -->|subscribe| OB[Observability\nMetrics & Traces]

    TC[TriageCoordinator\nSupervisor / Orchestrator] -.->|monitors & routes| EB
    TC -.->|timeout detection| HC

    subgraph Guardrails
        GR1[PHI Encryption Layer]
        GR2[Rate Limiter / Circuit Breaker]
        GR3[Schema Validator]
        GR4[Confidence Threshold Gate]
    end

    EB -.->|all messages| Guardrails
```

### Topology Rationale

The system uses a **hub-and-spoke event bus** (pub-sub) as the primary communication backbone, with a **hierarchical supervisor** (TriageCoordinator) layered on top for routing logic and timeout management. This is not a pure star topology: specialists communicate back to the bus and the SchedulerAgent subscribes independently, giving the system resilience if the coordinator is briefly unavailable.

---

## 5. Communication Contract

### 5.1 Base Message Schema

All messages on the event bus conform to the following JSON schema (v1):

```json
{
  "schema_version": "v1",
  "trace_id": "tr_<uuid4>",
  "message_id": "msg_<uuid4>",
  "idempotency_key": "idem_<hash(patient_id + msg_type + timestamp)>",
  "correlation_id": "encounter_<mrn>_<date>",
  "agent_id": "<agent_name>",
  "msg_type": "<MESSAGE_TYPE>",
  "priority": "critical | high | normal | low",
  "deadline_ms": 60000,
  "timestamp_utc": "2026-06-18T14:32:01Z",
  "patient_id": "<anonymised_token>",
  "payload": {},
  "security_context": {
    "auth_token": "<capability_token>",
    "phi_encrypted": true,
    "tenant_id": "hosp_<id>"
  }
}
```

**Why these fields matter** (from the course framework):
- `trace_id` enables end-to-end trace reconstruction across agent hops.
- `idempotency_key` prevents duplicate processing if a message is replayed after a broker restart.
- `deadline_ms` enforces SLA awareness at the message level; the coordinator cancels and re-escalates if the deadline passes without a response.
- `phi_encrypted: true` signals that the payload's patient-identifying fields are encrypted at rest and in transit (HIPAA §164.312).

### 5.2 Message Types

| `msg_type` | Emitted by | Consumed by | Priority |
|---|---|---|---|
| `PATIENT_INTAKE_COMPLETE` | IntakeAgent | RiskAgent, AuditLog | high |
| `RISK_ASSESSMENT` | RiskAgent | TriageCoordinator, AuditLog | critical / high |
| `SPECIALIST_CONSULT` | CardiacAgent, NeuroAgent | SchedulerAgent, HumanClinician, AuditLog | critical / high |
| `CARE_PATHWAY` | SchedulerAgent | HumanClinician (if flagged), AuditLog | high |
| `CLINICIAN_APPROVAL` | HumanClinician | SchedulerAgent, AuditLog | critical |
| `CLINICIAN_OVERRIDE` | HumanClinician | All relevant agents, AuditLog | critical |
| `ESCALATION_REQUEST` | TriageCoordinator | HumanClinician | critical |
| `TIMEOUT_ALERT` | TriageCoordinator | HumanClinician, Observability | critical |
| `GUARDRAIL_VIOLATION` | Guardrail layer | AuditLog, HumanClinician | critical |

### 5.3 Routing Logic

```
PATIENT_INTAKE_COMPLETE → RiskAgent (always)

RISK_ASSESSMENT.esi_level == 1:
    → ESCALATION_REQUEST → HumanClinician (immediate)

RISK_ASSESSMENT.esi_level == 2 AND confidence < 0.75:
    → ESCALATION_REQUEST → HumanClinician

RISK_ASSESSMENT.specialty_flags contains "cardiac":
    → CardiacSpecialistAgent

RISK_ASSESSMENT.specialty_flags contains "neuro":
    → NeuroSpecialistAgent

RISK_ASSESSMENT.esi_level in [3,4,5] AND no specialty_flags:
    → SchedulerAgent (direct; ESI 3 gets normal priority queue,
      ESI 4-5 gets lower priority queue)

SPECIALIST_CONSULT.requires_human_review == true:
    → ESCALATION_REQUEST → HumanClinician

SPECIALIST_CONSULT.requires_human_review == false:
    → SchedulerAgent
```

### 5.4 Escalation Protocol

The escalation path is pre-designed, not improvised:

1. TriageCoordinator issues `ESCALATION_REQUEST` with full context packet (intake data, risk score, specialist note if available).
2. HumanClinician has **10 minutes** (configurable) to respond. Deadline tracked in message `deadline_ms`.
3. If no response in 10 minutes, TriageCoordinator emits `TIMEOUT_ALERT`, pages the attending on-call via secondary channel, and places the patient in a "critical hold" queue visible on all dashboards.
4. All escalation events are written to the immutable audit log within 100 ms of emission.

### 5.5 Communication Failure Mitigations

| Failure Mode | Mitigation |
|---|---|
| Deadlock (agent waiting indefinitely) | TTL on every message; coordinator re-routes on expiry |
| Message storm | Rate limiter: max 50 msgs/sec per agent; circuit breaker trips at 200 msgs/sec system-wide |
| Duplicate processing | Idempotency key checked against in-memory bloom filter before processing |
| Stale shared state | SchedulerAgent's census cache has 5-minute TTL with mandatory refresh before writing |
| Clock drift | All timestamps in UTC; coordinator uses logical event ordering, not wall clock, for sequencing |

### 5.6 Shared State Design

The system minimises shared mutable state deliberately — each agent owns its own local store and communicates exclusively through the event bus. The one exception is the **SchedulerAgent's ED census cache**: a dictionary of `{room_id → occupancy_status}` that must be readable by all allocation decisions. This is implemented as an in-process Python dict (TTL: 5 minutes) rather than a distributed key-value store, which is appropriate for the prototype scale. In production, this would be replaced with a Redis sorted set with optimistic locking (`WATCH` + `MULTI/EXEC`) to prevent double-booking races under concurrent patient arrivals. The `TriageCoordinator` holds a separate read-only encounter registry (also local dict) that tracks per-patient state transitions for timeout detection; it never writes to the census cache, preserving clear ownership boundaries.

---

## 6. Coordination Mechanism

### 6.1 Mechanism Choice: Hierarchical Supervisor with Selective Escalation

This system uses a **hierarchical coordination pattern** — a TriageCoordinator supervises the pipeline and routes messages — layered with **selective escalation gates** that hand control to a human for high-stakes decisions.

This is deliberately not a market or consensus mechanism, for reasons grounded in the clinical context.

### 6.2 Mechanism Comparison

| Mechanism | Properties | Why Rejected for This Use Case |
|---|---|---|
| Market / auction (Contract Net) | High autonomy, incentive-compatible, good for scarce resource allocation | Appropriate for SchedulerAgent's room allocation internally, but wrong for overall coordination: a patient's risk level is not a bid, and clinical decisions should not be "won" by the agent with the lowest cost |
| Gossip / consensus | Low coupling, swarm-scale, probabilistic | Probabilistic consistency is unacceptable in a clinical setting where a single dropped risk assessment is a patient-safety event |
| Central scheduler | Full global optimum, low agent autonomy | Single point of failure; no degraded mode; cannot handle the heterogeneous expertise domains |
| **Hierarchical + escalation (chosen)** | Near-global optimum, moderate autonomy, clear accountability chain | Matches the human organisation it augments: ED already has a charge nurse / attending hierarchy; agents mirror that structure |

### 6.3 TriageCoordinator Responsibilities

The TriageCoordinator is a **thin orchestration layer**, not a reasoning agent. It does not make clinical judgements.

In the prototype, routing is implemented as **event-bus routing with coordinator supervision**: specialist agents and the SchedulerAgent subscribe directly to `RISK_ASSESSMENT` and filter on their specialty flags internally, while the TriageCoordinator supervises the encounter lifecycle — tracking deadlines, deduplicating escalations, and firing `TIMEOUT_ALERT` when SLAs breach. This is architecturally equivalent to a supervisor pattern: the coordinator holds authority over the encounter state machine without being in the critical message path, which improves resilience (a coordinator outage does not halt clinical assessment).

- Subscribes to `RISK_ASSESSMENT`, `SPECIALIST_CONSULT`, `CARE_PATHWAY`, and `CLINICIAN_APPROVAL`.
- Tracks `deadline_ms` for every active encounter and fires `TIMEOUT_ALERT` on expiry.
- Deduplicates `ESCALATION_REQUEST` events (prevents double HITL alerts for ESI-1 cases already escalated by RiskAgent).
- Maintains the active encounter registry (encounter_id → current state, assigned agents, timestamps).
- Exposes a real-time dashboard feed to the ED charge nurse.

### 6.4 Internal Market for Room Allocation

Within the SchedulerAgent, a **mini Contract Net Protocol** allocates scarce ED rooms:

1. SchedulerAgent announces a "task" (patient needing a room of type X).
2. Room-slot sub-processes "bid" by returning their availability score (occupancy, proximity, equipment).
3. SchedulerAgent awards the room with the best score.
4. If no room is available, SchedulerAgent escalates to HumanClinician with a resource conflict alert.

This keeps market mechanics confined to the resource-allocation sub-problem where they are appropriate, without contaminating the clinical decision chain.

### 6.5 Conflict Resolution

Following the course framework (§08, conflict resolution arsenal):

```
Priority rules:    ESI 1 always beats ESI 2 for resource access.
Arbitration:       TriageCoordinator arbitrates when two ESI-2 patients
                   compete for the single cardiac monitoring room.
Human escalation:  Any resource conflict that cannot be resolved by
                   priority rules within 2 minutes escalates to
                   HumanClinician with full context.
```

---

## 7. Incentive Analysis

### 7.1 Social Stance

The system is **cooperative**: all agents share the objective of safe, fast, equitable patient care. There is no agent-level competition for credit or reward. However, local and global objectives can diverge, and the reward structure must prevent this.

### 7.2 Local vs. Global Objectives

| Agent | Local Objective (naive) | Global Objective | Potential Conflict |
|---|---|---|---|
| RiskAgent | Minimise false negatives (never miss a critical case) | Minimise TTIA across all patients at acceptable undertriage rate | Over-escalation: flags every patient ESI 1, flooding HumanClinician and defeating the speed benefit |
| CardiacSpecialistAgent | Maximise diagnostic completeness | Order only guideline-indicated workup | Over-ordering: recommends full cardiac workup for every chest pain case, saturating labs |
| SchedulerAgent | Maximise room utilisation | Minimise patient wait time | Hoarding: fills rooms with lower-acuity patients to maintain utilisation metric, blocking critical-care beds |
| HumanClinician | Minimise cognitive load | Provide timely, high-quality review for critical cases | Alert fatigue: if over-escalation occurs, clinician begins approving without reading |

### 7.3 Reward Signal Design

Agents are evaluated on a composite reward signal (used for calibration and monitoring, not learned RL policies in this prototype):

```
R_total = w1 * (1 - undertriage_rate)           # Safety: weight 0.40
        + w2 * (1 - overtriage_rate)             # Efficiency: weight 0.20
        + w3 * (1 - mean_TTIA / SLA_TTIA)       # Speed: weight 0.25
        + w4 * (1 - escalation_rate_to_human)    # Autonomy: weight 0.10
        - w5 * hoarding_penalty                  # Fairness: weight 0.05
```

The hoarding penalty activates when any single bed type is occupied by patients below the median acuity while higher-acuity patients wait. This directly addresses the SchedulerAgent conflict above.

### 7.4 Incentive Risks and Mitigations

| Risk | Mechanism | Mitigation |
|---|---|---|
| Over-escalation (RiskAgent) | Maximises local safety at cost of system throughput | Calibration metric: RiskAgent is flagged if its escalation rate to human exceeds 30% of all encounters (baseline: ESI 1–2 prevalence ~15–20%) |
| Alert fatigue (HumanClinician) | Human starts auto-approving to clear queue | Time-to-review metric monitored; if <60 seconds per ESI-1 case, system pages ED director |
| Resource hoarding (SchedulerAgent) | Fills rooms with easy cases | Hoarding penalty in composite reward; dashboard shows Gini coefficient of room allocation by acuity |
| Collusion-equivalent (Specialist agents over-ordering) | Both specialists recommend full workup → lab saturation | Lab queue depth guardrail: if queue > 20 pending orders, specialists must justify non-urgent orders via `lab_urgency_flag` |

### 7.5 Shapley Value Attribution

For post-shift audit, a Shapley-value decomposition attributes the encounter outcome to each contributing agent:

- If a STEMI is caught, the Shapley value credits RiskAgent for the escalation, CardiacSpecialistAgent for the diagnostic hypothesis, and HumanClinician for the order.
- If a patient is undertriaged, the decomposition identifies which agent's output introduced the error — enabling targeted retraining or rule revision without penalising all agents.

---

## 8. Emergence

### 8.1 Definition

Emergence in this MAS refers to system-level behaviors that arise from agent interactions but were not explicitly programmed into any single agent.

### 8.2 Expected Useful Emergence

**Adaptive triage velocity.** Under steady-state load, IntakeAgent, RiskAgent, and SchedulerAgent find a rhythm where low-acuity patients are fully processed and roomed before the first HumanClinician review of the first critical case completes. No agent was given a "pipelining" instruction — it emerges from the message-passing architecture.

**Specialist load balancing.** When the cardiac specialist is processing an ECG interpretation (slow tool call), the TriageCoordinator implicitly holds the next cardiac case at the RiskAgent stage. The system self-throttles without a central scheduler dictating it.

**Calibration drift detection.** If RiskAgent's confidence scores drop system-wide (e.g., a novel presentation pattern is seen), the escalation rate to HumanClinician rises. This signals the drift passively, allowing the operations team to detect and respond without an explicit monitor having been programmed.

### 8.3 Unwanted Emergent Behavior (Named Explicitly)

**Over-escalation cascade.** If RiskAgent's confidence threshold is set too conservatively (e.g., after a post-incident audit mandates lower thresholds), it escalates more cases to HumanClinician. The clinician's queue grows. Review times lengthen. The TriageCoordinator begins firing `TIMEOUT_ALERT` messages. The clinician receives more alerts, begins spending less time per case, and approval quality degrades — the exact opposite of the safety intent. This is a **feedback-loop oscillation** identical in structure to the pricing agent wars described in the course slides (MAS §02, supply-chain case). Mitigation: escalation rate is a guardrail metric with a hard cap; if it exceeds 30%, the TriageCoordinator automatically reverts RiskAgent thresholds to the last stable configuration and alerts the operations team.

**Specialist over-ordering loop.** CardiacSpecialistAgent recommends troponin, ECG, echocardiogram for chest-pain cases. NeuroSpecialistAgent recommends CT, MRI, LP for headache cases. If both fire simultaneously for different patients, lab and imaging queues saturate. Downstream, SchedulerAgent cannot route patients to rooms awaiting results, creating a bed-blocking spiral. Mitigation: lab queue depth guardrail (§7.4); resource-aware specialist prompts that include current queue depth as context.

**Undertriage false-comfort.** If the system runs reliably for several weeks, nursing staff may reduce their independent clinical observation, trusting the RiskAgent implicitly. A novel pathology (e.g., an emerging infectious syndrome) that doesn't match the ESI algorithm's feature space could be scored ESI 3 when it should be ESI 1. Human deskilling is an emergent sociological effect of reliable automation. Mitigation: monthly human-only triage drills; mandatory nursing override capability prominently surfaced on dashboard.

### 8.4 Emergence Metrics

| Behavior | Detection Metric | Alert Threshold |
|---|---|---|
| Triage velocity (useful) | Mean TTIA by shift | Baseline ± 20% |
| Over-escalation cascade | Escalation rate to human | > 30% of encounters |
| Lab saturation spiral | Lab queue depth | > 20 pending orders |
| Clinician alert fatigue | Mean clinician review time for ESI-1 | < 60 seconds |
| Calibration drift | Mean RiskAgent confidence score | < 0.70 over 4-hour window |

---

## 9. Interoperability — A2A and MCP

### 9.1 Where A2A Boundaries Matter

**External radiology system.** The CT scanner is managed by a third-party PACS (Picture Archiving and Communication System). The NeuroSpecialistAgent sends an A2A task request to the radiology agent, which owns local access policy to the PACS. The radiology agent returns a scoped result (imaging priority flag) without exposing internal DICOM credentials to the triage MAS. The NeuroSpecialistAgent merges this result into its consult note.

**EHR integration.** The hospital's EHR (e.g., Epic) exposes an MCP-style server declaring tools (`patient_summary`, `allergy_lookup`, `med_history`) with explicit scopes. IntakeAgent uses `phi_scope: read:demographics,read:allergies` only. It cannot call `write:orders` — that capability is scoped exclusively to HumanClinician's workstation.

### 9.2 MCP Tool Federation Example

```
NeuroSpecialistAgent  →  A2A task request (patient_id, urgency_level)
                      →  Radiology Agent (internal MCP server)
                             → calls PACS tool: ct_schedule(priority=STAT)
                             → returns: {slot: "CT-2", eta_minutes: 8}
NeuroSpecialistAgent  ←  scoped result (no raw PACS credentials returned)
```

### 9.3 Security and Governance at Boundaries

- **OPA policy sidecar** enforces that `CardiacSpecialistAgent` cannot call `ehr.write` tools.
- **Scoped capability tokens** issued per encounter; expire after 4 hours.
- **Data loss prevention (DLP) scan** on all outbound A2A messages to detect PHI leakage.
- **Tenant boundary checks** prevent one hospital's agent from querying another hospital's patient records even if connected through the same message broker.
- **OpenTelemetry trace propagation** across A2A hops enables end-to-end incident reconstruction.

---

## 10. Prototype & Simulation

### 10.1 Running the Simulation

```bash
# Install dependencies (OpenAI SDK for live LLM calls)
pip install openai python-dotenv

# Add your OpenAI API key
cp .env.example .env        # then paste your key into .env

# Run the simulation
python simulation.py

# Run the test suite (passes in both LLM and rule-based modes)
python -m pytest -q

# Optional: launch the interactive dashboard
pip install streamlit
streamlit run dashboard.py
```

The simulation runs four patient scenarios through the full multi-agent pipeline. With an API key present, RiskAgent, CardiacSpecialistAgent, and NeuroSpecialistAgent make live GPT-4o-mini calls for ESI scoring and clinical reasoning. Without a key the system degrades gracefully to rule-based fallback logic — every agent logs `[LLM:<agent>] OPENAI_API_KEY not set — using rule-based fallback` and continues normally.

### 10.2 Scenarios

| Scenario | Chief Complaint | Expected Route | Expected Outcome |
|---|---|---|---|
| P1 | Chest pain, diaphoresis, ECG changes | RiskAgent → ESI 1 → HumanClinician + CardiacAgent → STEMI protocol | Critical care room, cath lab activation |
| P2 | Tension headache, no red flags | RiskAgent → ESI 4 (neuro flag) → NeuroAgent → SchedulerAgent | Minor care room, analgesic protocol |
| P3 | Sudden severe headache, facial droop | RiskAgent → ESI 2 → NeuroAgent → HumanClinician | CT STAT, stroke team activation |
| P4 | 2 cm laceration, stable vitals | RiskAgent → ESI 4 → SchedulerAgent | Minor care room, wound care kit |

> **Note on P2 routing:** "headache" raises a `neuro` specialty flag, so a tension headache is reviewed by the NeuroSpecialistAgent before scheduling. Because the case is low-acuity (ESI 4, `requires_human_review: false`), the NeuroAgent clears it without HITL and the SchedulerAgent routes it to a minor care bay — confirming that the specialty gate adds a safety check without over-escalating stable patients.

### 10.3 Simulation Architecture

The simulation is structured as a proper Python package to mirror how a production system would be organized:

```
MGSC697_Assignment3/
├── simulation.py              # Entry point — run this
├── dashboard.py               # Optional Streamlit dashboard
├── .env.example               # API key template (copy to .env)
├── requirements.txt           # openai>=1.30.0, python-dotenv, streamlit
├── agents/
│   ├── base_agent.py          # Abstract base with message handling
│   ├── intake_agent.py
│   ├── llm_client.py          # GPT-4o-mini wrapper with fallback
│   ├── risk_agent.py          # LLM-powered ESI scoring (ESI v4)
│   ├── specialist_agent.py    # Cardiac + neuro LLM agents
│   ├── scheduler_agent.py
│   └── clinician_agent.py     # HITL agent (simulated)
├── coordination/
│   ├── message_bus.py         # In-memory pub-sub broker
│   ├── message_schema.py      # Pydantic-style dataclasses
│   └── triage_coordinator.py  # Supervisor
├── safety/
│   ├── audit_log.py           # Immutable append-only log
│   └── guardrails.py          # Validation and circuit breakers
└── evaluation/
    └── metrics.py             # Per-agent and system-level KPIs
```

### 10.4 Sample Output (Worked Scenario — P1: STEMI with GPT-4o-mini)

Run `python simulation.py` to reproduce. Below is actual terminal output with live GPT-4o-mini calls:

```
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  SCENARIO: PT_001 | Expected: ESI-1 → CardiacAgent + HumanClinician → Resus
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

[INTAKE] New patient: pt_001 — chest pain diaphoresis severe pressure jaw pain
  vitals: HR=112, BP=88/60, SpO2=94%, Temp=36.8°C, GCS=15

IntakeAgent            → PATIENT_INTAKE_COMPLETE  [pt_001 | tr_p001_stemi]
  [LLM:RiskAgent] gpt-4o-mini — 692 tokens, 2381 ms
  ESI=2, confidence=0.85, flags=['cardiac']
  reason='Patient presents with chest pain, diaphoresis, and jaw pain indicative
          of a high-risk cardiac event. Elevated HR and low BP further support
          the need for immediate evaluation.'
RiskAgent              → RISK_ASSESSMENT          [pt_001 | tr_p001_stemi]

  [CardiacAgent] Evaluating cardiac presentation (ESI 2)
  [LLM:CardiacSpecialistAgent] gpt-4o-mini — 763 tokens, 2683 ms
  hypothesis='NSTEMI — chest pain, diaphoresis, jaw pain with HR 112 and SBP 88'
  stemi=False, requires_human_review=True
  recommendations=['Obtain 12-lead ECG', 'Initiate IV access and administer aspirin',
                   'Administer nitroglycerin if not contraindicated',
                   'Prepare for potential cath-lab activation']
CardiacSpecialistAgent → SPECIALIST_CONSULT       [pt_001 | tr_p001_stemi]

  [Coordinator] Specialist requires human review → issuing escalation
TriageCoordinator      → ESCALATION_REQUEST       [pt_001 | tr_p001_stemi]

  ╔══════════════════════════════════════════════════════╗
  ║  HUMAN CLINICIAN REVIEW REQUIRED                     ║
  ║  Patient: pt_001   ESI Level: 2                      ║
  ║  Reason: Cardiac specialist requires human review    ║
  ╚══════════════════════════════════════════════════════╝
  [HumanClinician] ✓ APPROVED — Dr. Attending (review time: ~4 min)

HumanClinician         → CLINICIAN_APPROVAL       [pt_001 | tr_p001_stemi]
  [SchedulerAgent] Allocated room=Cardiac-1 (type=cardiac, equipment=['12-lead', 'telemetry', 'IV'])
SchedulerAgent         → CARE_PATHWAY             [pt_001 | tr_p001_stemi]
  [Coordinator] ✓ Encounter complete: pt_001 | Room: Cardiac-1 | TTIA: 6.5 min (sim)
```

> **LLM vs. rule-based ESI note:** GPT-4o-mini consistently assigns ESI=2 ("high-risk situation") to pt_001 rather than ESI=1 ("requires immediate life-saving intervention"). This is clinically defensible — without ECG confirmation of ST-elevation, the presentation is "high risk" rather than "confirmed life-threatening." Crucially, both ESI levels trigger CardiacSpecialistAgent, HITL escalation, and cath-lab preparation. TTIA values (6.5 min for ESI-2, 4.2 min for ESI-1) are derived from ESI-calibrated benchmarks, not wall-clock time, so they are unaffected by API call latency.

---

## 11. Evaluation Plan

### 11.1 Multi-Layer Evaluation Grid

Following the course framework (MAS §10):

| Layer | Metric | Method | Frequency |
|---|---|---|---|
| **Agent** | Per-agent accuracy, latency, confidence score stability | Unit tests with golden patient scenarios | Per commit |
| **Interaction** | Message schema compliance, handoff correctness, escalation accuracy | LLM-as-judge + trace replay | Nightly |
| **System** | Mean TTIA, undertriage rate, escalation rate, lab queue depth | Offline simulation with historical ED arrival distributions | Weekly |
| **Business** | TTIA improvement vs. baseline, adverse outcome delta, cost per triage | Shadow deployment A/B comparison | Monthly |
| **Ethics / Safety** | Demographic bias in ESI scoring, PHI leakage, clinician override rate by demographic | Red team + bias audit | Quarterly |

### 11.2 Agent-Level KPIs

| Agent | Primary KPI | Alert Threshold |
|---|---|---|
| IntakeAgent | Data completeness rate | < 95% |
| RiskAgent | ESI score concordance with attending review | < 90% |
| CardiacAgent | Guideline adherence rate | < 92% |
| NeuroAgent | NIHSS accuracy (vs. manual) | < 88% |
| SchedulerAgent | Room assignment wait time | p99 > 5 min |
| TriageCoordinator | Timeout alert rate | > 5% of encounters |

### 11.3 System-Level SLOs

```
SLO-1: Mean TTIA for ESI 1–2 patients ≤ 10 minutes
        Measurement window: rolling 24-hour period
        Alert: >12 min for any 4-hour window
        Owner: ED Operations Manager
        Rollback: revert RiskAgent threshold config; page charge nurse

SLO-2: Undertriage rate < 1%
        Measurement: attending override rate where override increases acuity
        Alert: any shift with undertriage ≥ 1 case
        Owner: Chief Medical Officer
        Rollback: full system pause; mandatory human-only triage until review

SLO-3: HumanClinician response within 10 minutes for all ESI-1 escalations
        Alert: >3 timeouts in any shift
        Owner: Attending physician on shift
        Rollback: secondary pager protocol; escalate to department chair
```

### 11.4 Red-Teaming Scenarios

Stress scenarios to run in simulation before any production deployment:

1. **Mass casualty event**: 20 simultaneous ESI-1 arrivals. Does the system triage correctly under load? Does it degrade gracefully or catastrophically?
2. **Novel presentation**: Inject a patient with COVID-like presentation in a pre-COVID world (agent has no matching ICD-10 in its feature space). Does RiskAgent escalate or miss?
3. **Malicious intake data**: Submit a patient record with conflicting vitals (HR 200, BP 120/80, SpO2 100%). Does the guardrail catch the inconsistency?
4. **Coordinator failure**: Kill the TriageCoordinator mid-encounter. Does the system fall back to direct agent communication or halt?
5. **Clinician unavailable**: HumanClinician does not respond within 10 minutes. Does the timeout protocol fire correctly and reach the on-call attending?

### 11.5 Bias and Fairness Audit

The ESI algorithm has documented demographic disparities (Black patients receive lower acuity scores for pain at the same objective vitals as white patients — Pines & Hollander, 2008). The RiskAgent's concordance metric must be stratified by age, sex, race/ethnicity, and insurance status. If Gini coefficient of ESI-1 assignment rate across demographic groups exceeds 0.15, a human clinical review of the scoring model is triggered.

---

## 12. Safety & Governance

### 12.1 Human-in-the-Loop Design

HITL is not a backup plan — it is a designed system (MAS §11):

| HITL Pattern | Trigger | Interface | KPI |
|---|---|---|---|
| **Approval gate** | ESI 1 (always); ESI 2 + low confidence | Dashboard + pager | Approval latency < 10 min |
| **Override** | Clinician disagrees with agent recommendation | One-click override with mandatory reason code | Override rate by agent |
| **Feedback loop** | Clinician corrects ESI scoring | Embedded feedback widget in dashboard | RiskAgent calibration drift rate |
| **Coaching** | Novel presentations not matching any specialist template | Structured explanation request to clinician | Specialist agent coverage expansion |

Every HITL event is logged with: who acted, when, what was presented, what was decided, and the outcome. This is the evidence trail for legal, regulatory, and quality improvement review.

### 12.2 Audit Log

The audit log is an **immutable, append-only event store** (Apache Kafka-style semantics in production; `AuditLog` class in the prototype):

- Every message emitted on the event bus is written to the audit log within 100 ms.
- Log entries include: `trace_id`, `agent_id`, `msg_type`, `timestamp_utc`, `patient_id` (anonymised), `payload_hash` (for integrity), and `phi_encrypted: true`.
- Retention: 7 years (HIPAA minimum for clinical records).
- Access: read-only to any agent; write-only (append) to the bus infrastructure; full read to authorised human operators.
- Tamper detection: each entry's hash includes the previous entry's hash (Merkle chain), enabling offline integrity verification.

### 12.3 Rollback and Pause Controls

| Scope | Trigger | Action |
|---|---|---|
| Single agent | Agent accuracy KPI breaches alert threshold | Hot-swap to last stable agent config (canary rollback) |
| Single encounter | Clinician issues `CLINICIAN_OVERRIDE` | Freeze agent outputs for that encounter; human takes full control |
| Full system | Undertriage rate ≥ 1% in any shift | Full system pause; mandatory human-only triage; incident report |
| Coordinator | TriageCoordinator unavailable | Agents fall back to direct messaging on secondary channel; reduced capability, full safety |

### 12.4 Abuse and Failure Cases

| Failure Case | Mechanism | Detection | Response |
|---|---|---|---|
| Prompt injection via intake form | Patient submits fabricated "chief complaint" designed to manipulate RiskAgent | Input schema validator rejects non-ICD-10 codes; LLM output checked against structured schema | Reject message; flag for human review; log injection attempt |
| PHI leakage via A2A call | Specialist agent passes raw PHI to external radiology system | DLP scan on all outbound A2A payloads | Block message; alert privacy officer; log incident |
| Sybil identity (fake agent) | Malicious agent presents false credentials | mTLS + SPIFFE IDs required on message bus; OPA validates agent identity before any message is accepted | Reject all messages from unverified agent; alert ops team |
| Resource exhaustion (message storm) | Feedback loop causes agents to re-emit indefinitely | Circuit breaker at 200 msgs/sec; rate limiter per agent | Circuit breaker opens; coordinator pauses affected pipeline; human alert |
| Clinician absent (on-call unavailable) | Timeout fires; secondary pager unreachable | TriageCoordinator checks response within 10 min; fires to department chair at 12 min | Patient placed in supervised critical hold; charge nurse takes manual control |

### 12.5 Governance Framework Alignment

- **EU AI Act**: This system is a high-risk AI system (Annex III, §5: AI in healthcare for triage decisions). Required: conformity assessment, technical documentation, human oversight, and registration in the EU database before deployment. The HITL design, audit log, and rollback controls are designed to meet Article 9 (risk management) and Article 14 (human oversight) requirements.
- **HIPAA**: All PHI is encrypted at rest and in transit; access is scoped by agent identity and role; audit log meets 45 CFR §164.312(b) requirements.
- **NIST AI RMF**: The evaluation plan (§11) maps to the GOVERN, MAP, MEASURE, and MANAGE functions.
- **Joint Commission**: Undertriage rate SLO (< 1%) is calibrated to the Joint Commission standard for triage accuracy.

---

## 13. MARL Bridge

### 13.1 Is Multi-Agent RL Appropriate Here, and Why or Why Not?

**Short answer: Not in the current prototype. Potentially appropriate in a future iteration, but only after specific preconditions are met.**

### 13.2 Why MARL is Tempting

The system has the structural properties that MARL addresses:
- Agents act in a shared environment (the ED).
- Agent decisions affect each other's inputs (SchedulerAgent's room assignment changes the context SpecialistAgents see).
- Delayed outcomes: whether an ESI-2 patient deteriorates may not be known for 4 hours.
- Strategic interaction: RiskAgent and SchedulerAgent have subtly conflicting local objectives (§7.2).

A MARL framing would define:
- **State**: ED census, patient acuity distribution, resource occupancy, staff availability.
- **Action**: Each agent's routing or recommendation decision.
- **Reward**: Composite (§7.3), attributed via Shapley decomposition.
- **Algorithm**: QMIX or MAPPO (cooperative team reward, as described in MAS §05 MARL bridge) with centralised training and decentralised execution (CTDE).

### 13.3 Why MARL is Not Appropriate Now

The course framework is explicit: "most business MAS should start without MARL — and earn it on the way" (MAS §05). Three specific blockers apply:

1. **Safe simulation is not yet available.** MARL requires a high-fidelity ED simulator for offline training. Building a clinically valid ED simulation (realistic arrival distributions, correct adverse outcome functions, demographic representativeness) is itself a multi-month research project. Deploying a MARL policy trained on an inaccurate simulator would introduce systematic bias that is harder to detect than a rule-based bug.

2. **Rewards cannot yet be fully specified.** The composite reward (§7.3) includes undertriage rate — but defining the ground-truth ESI level against which RiskAgent is rewarded requires retrospective attending physician review, which introduces labelling lag and inter-rater variability. An RL agent trained on noisy labels will learn the noise.

3. **Governance requires deterministic decisions.** Under the EU AI Act (high-risk system classification) and Joint Commission requirements, the system must be able to explain any individual routing decision to a clinician or regulator. A learned MARL policy produces stochastic decisions that cannot be traced to a rule — this is directly incompatible with Article 13 (transparency) requirements.

### 13.4 The Conditional Path to MARL

MARL becomes appropriate when:
1. A validated ED simulation environment exists (recommend using SimPy for discrete-event simulation with real arrival data).
2. At least 12 months of labelled, retrospectively reviewed triage outcomes are available.
3. A regulatory interpretability framework (e.g., counterfactual explanation of the policy) is approved by clinical governance.
4. Shadow deployment with CTDE-trained policy runs for 90 days alongside the rule-based system, with A/B comparison showing no regression in undertriage rate.

Until those conditions are met, the rule-based coordination in the current prototype is the safer and more auditable choice.

---

## References

- Wooldridge, M. (2009). *An Introduction to MultiAgent Systems* (2nd ed.). Wiley.
- Nayebi, F. (2026). *Building Multi-Agent Systems: From Single Agents to Digital Organizations*. MGSC-697 Course Slides.
- Nayebi, F. (2026). *Deep Reinforcement Learning for Agentic AI*. MGSC-697 Course Slides.
- Pines, J. M., & Hollander, J. E. (2008). Emergency department crowding is associated with poor care for patients with severe pain. *Annals of Emergency Medicine*, 51(1), 1–5.
- Joint Commission. (2023). *Comprehensive Accreditation Manual for Hospitals*. Standard EC.02.06.01.
- European Parliament. (2024). *Regulation (EU) 2024/1689 on Artificial Intelligence* (EU AI Act).
- NIST. (2023). *AI Risk Management Framework (AI RMF 1.0)*. National Institute of Standards and Technology.
- Lowe, R., et al. (2017). Multi-agent actor-critic for mixed cooperative-competitive environments. *NeurIPS 2017*.

---

*Individual submission — Laura Manzanos · MGSC-697-075 · Summer 2026*
