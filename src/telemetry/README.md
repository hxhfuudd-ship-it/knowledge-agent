# Telemetry

Status: reserved; durable Run events remain the current source of truth.

This package will own shared trace identifiers, spans, latency, usage, and
error observations once those concerns are extracted without changing the SSE
or persistence contract. Telemetry observes behavior; it does not decide it.
