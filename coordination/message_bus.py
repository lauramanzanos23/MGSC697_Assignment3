"""
In-memory pub-sub message bus for the Healthcare Triage MAS.

Models the event-driven communication backbone described in README §5.
Includes:
  - topic-based subscription
  - idempotency key deduplication
  - rate limiting (simple token bucket)
  - circuit breaker (trips at MSG_STORM_THRESHOLD msgs/sec)
"""

from __future__ import annotations
import time
import collections
from typing import Callable
from coordination.message_schema import TriageMessage, GUARDRAIL_VIOLATION


MSG_STORM_THRESHOLD = 200   # msgs/sec before circuit breaker trips
RATE_LIMIT_PER_AGENT = 50   # msgs/sec per agent


class MessageBus:
    def __init__(self, audit_log=None):
        self._subscribers: dict[str, list[Callable]] = collections.defaultdict(list)
        self._seen_idempotency_keys: set[str] = set()
        self._agent_msg_counts: dict[str, list[float]] = collections.defaultdict(list)
        self._system_msg_times: list[float] = []
        self._circuit_open = False
        self._audit_log = audit_log
        self._total_messages = 0

    def subscribe(self, msg_type: str, handler: Callable) -> None:
        """Register a handler for a given message type."""
        self._subscribers[msg_type].append(handler)

    def publish(self, message: TriageMessage) -> bool:
        """
        Publish a message to all subscribers of its type.
        Returns True if published, False if blocked (circuit, rate limit, duplicate).
        """
        now = time.time()

        # Circuit breaker check
        if self._circuit_open:
            print(f"  [CIRCUIT BREAKER] Bus is open — message dropped: {message.msg_type}")
            return False

        # System-wide rate check
        self._system_msg_times = [t for t in self._system_msg_times if now - t < 1.0]
        self._system_msg_times.append(now)
        if len(self._system_msg_times) > MSG_STORM_THRESHOLD:
            self._circuit_open = True
            print(f"  [CIRCUIT BREAKER TRIPPED] Message storm detected — circuit open")
            return False

        # Per-agent rate check
        agent_times = self._agent_msg_counts[message.agent_id]
        self._agent_msg_counts[message.agent_id] = [
            t for t in agent_times if now - t < 1.0
        ]
        self._agent_msg_counts[message.agent_id].append(now)
        if len(self._agent_msg_counts[message.agent_id]) > RATE_LIMIT_PER_AGENT:
            print(f"  [RATE LIMIT] {message.agent_id} exceeded rate limit — message dropped")
            return False

        # Idempotency check
        if message.idempotency_key in self._seen_idempotency_keys:
            print(f"  [DUPLICATE] Idempotency key seen — message dropped: {message.idempotency_key}")
            return False
        self._seen_idempotency_keys.add(message.idempotency_key)

        # Write to audit log first (before delivery — write-ahead)
        if self._audit_log:
            self._audit_log.write(message)

        # Deliver to subscribers
        handlers = self._subscribers.get(message.msg_type, [])
        for handler in handlers:
            try:
                handler(message)
            except Exception as e:
                print(f"  [BUS ERROR] Handler error for {message.msg_type}: {e}")

        self._total_messages += 1
        return True

    def reset_circuit(self) -> None:
        """Reset circuit breaker (called by coordinator after investigation)."""
        self._circuit_open = False
        self._system_msg_times.clear()
        print("  [CIRCUIT BREAKER] Reset by coordinator")

    @property
    def stats(self) -> dict:
        return {
            "total_messages": self._total_messages,
            "unique_idempotency_keys": len(self._seen_idempotency_keys),
            "circuit_open": self._circuit_open,
        }
