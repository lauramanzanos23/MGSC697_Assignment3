"""
Abstract base class for all triage MAS agents.

Enforces:
  - Schema version declaration
  - Mandatory trace logging
  - Tool call simulation with latency model
"""

from __future__ import annotations
import time
import random
from abc import ABC, abstractmethod
from coordination.message_schema import TriageMessage
from coordination.message_bus import MessageBus


class BaseAgent(ABC):
    SCHEMA_VERSION = "v1"

    def __init__(self, agent_id: str, bus: MessageBus):
        self.agent_id = agent_id
        self.bus = bus
        self._processed = 0
        self._errors = 0
        self._latencies: list[float] = []

    def handle(self, message: TriageMessage) -> None:
        """Public entry point — called by the message bus on delivery."""
        start = time.time()
        try:
            self._handle(message)
            self._processed += 1
        except Exception as e:
            self._errors += 1
            print(f"  [ERROR] {self.agent_id}: {e}")
        finally:
            self._latencies.append(time.time() - start)

    @abstractmethod
    def _handle(self, message: TriageMessage) -> None:
        """Subclasses implement their logic here."""

    def _emit(
        self,
        msg_type: str,
        patient_id: str,
        payload: dict,
        priority: str,
        trace_id: str,
        deadline_ms: int = 60_000,
    ) -> TriageMessage:
        """Build and publish a message, returning it."""
        msg = TriageMessage(
            schema_version=self.SCHEMA_VERSION,
            agent_id=self.agent_id,
            msg_type=msg_type,
            patient_id=patient_id,
            payload=payload,
            priority=priority,
            deadline_ms=deadline_ms,
            trace_id=trace_id,
        )
        print(msg.to_log_str())
        self.bus.publish(msg)
        return msg

    def _tool_call(self, tool_name: str, latency_ms: float = 0.0) -> None:
        """Simulate a tool call with optional latency."""
        if latency_ms > 0:
            time.sleep(latency_ms / 1000)
        # In production: structured tool-call trace would be emitted here

    @property
    def metrics(self) -> dict:
        avg_lat = (
            sum(self._latencies) / len(self._latencies) * 1000
            if self._latencies else 0.0
        )
        return {
            "agent_id": self.agent_id,
            "processed": self._processed,
            "errors": self._errors,
            "avg_latency_ms": round(avg_lat, 2),
            "p99_latency_ms": round(
                sorted(self._latencies)[int(len(self._latencies) * 0.99)] * 1000
                if len(self._latencies) >= 2 else avg_lat, 2
            ),
        }
