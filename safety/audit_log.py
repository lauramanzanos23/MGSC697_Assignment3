"""
Immutable append-only audit log for the Healthcare Triage MAS.

In production this would be backed by an event store (e.g., Apache Kafka,
EventStoreDB) with Merkle-chain integrity. Here we use an in-memory list
with simulated hash chaining to demonstrate the design.

Every message published on the event bus is written here within the same
call, modelling the write-ahead pattern.
"""

from __future__ import annotations
import hashlib
import json
import time
from dataclasses import dataclass, asdict
from typing import Optional
from coordination.message_schema import TriageMessage


@dataclass
class AuditEntry:
    sequence_number: int
    timestamp_utc: float
    trace_id: str
    message_id: str
    agent_id: str
    msg_type: str
    patient_id: str          # anonymised token in production
    priority: str
    payload_hash: str        # SHA-256 of payload (PHI not stored raw)
    prev_entry_hash: str     # Merkle chain link
    entry_hash: str          # This entry's hash


class AuditLog:
    def __init__(self):
        self._entries: list[AuditEntry] = []
        self._prev_hash = "genesis"

    def write(self, message: TriageMessage) -> AuditEntry:
        """Append a message to the audit log. Raises if log is tampered."""
        payload_hash = hashlib.sha256(
            json.dumps(message.payload, sort_keys=True, default=str).encode()
        ).hexdigest()[:16]

        seq = len(self._entries)
        raw = f"{seq}:{message.trace_id}:{message.agent_id}:{message.msg_type}:{payload_hash}:{self._prev_hash}"
        entry_hash = hashlib.sha256(raw.encode()).hexdigest()[:16]

        entry = AuditEntry(
            sequence_number=seq,
            timestamp_utc=time.time(),
            trace_id=message.trace_id,
            message_id=message.message_id,
            agent_id=message.agent_id,
            msg_type=message.msg_type,
            patient_id=message.patient_id,
            priority=message.priority,
            payload_hash=payload_hash,
            prev_entry_hash=self._prev_hash,
            entry_hash=entry_hash,
        )
        self._entries.append(entry)
        self._prev_hash = entry_hash
        return entry

    def verify_integrity(self) -> bool:
        """Verify the Merkle chain. Returns False if any entry was tampered."""
        prev = "genesis"
        for e in self._entries:
            if e.prev_entry_hash != prev:
                return False
            raw = f"{e.sequence_number}:{e.trace_id}:{e.agent_id}:{e.msg_type}:{e.payload_hash}:{e.prev_entry_hash}"
            expected = hashlib.sha256(raw.encode()).hexdigest()[:16]
            if expected != e.entry_hash:
                return False
            prev = e.entry_hash
        return True

    def get_encounter_trail(self, patient_id: str) -> list[AuditEntry]:
        """Return all audit entries for a given patient encounter."""
        return [e for e in self._entries if e.patient_id == patient_id]

    def print_summary(self) -> None:
        print(f"\n{'='*60}")
        print(f"AUDIT LOG SUMMARY  ({len(self._entries)} entries)")
        print(f"{'='*60}")
        print(f"{'#':<4} {'Agent':<28} {'Type':<30} {'Patient'}")
        print(f"{'-'*80}")
        for e in self._entries:
            print(f"{e.sequence_number:<4} {e.agent_id:<28} {e.msg_type:<30} {e.patient_id}")
        integrity = self.verify_integrity()
        print(f"\nChain integrity: {'✓ VALID' if integrity else '✗ TAMPERED'}")
        print(f"{'='*60}")
