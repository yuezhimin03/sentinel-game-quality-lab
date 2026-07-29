# Architecture

## Goal

Sentinel validates a game session protocol under the transport failures that are
hard to reproduce in an ordinary integration test. The oracle and candidate see
the exact same arrival schedule, and every intermediate state is compared. A
failure therefore points to the first causally relevant delivery rather than a
later user-visible symptom.

## Data flow

```text
seed -> semantic trace generator -> packet stream
                                      |
                                      v
                      loss / duplication / jitter
                                      |
                                      v
                          deterministic deliveries
                           /                  \
                          v                    v
                 reference model       independent candidate
                          \                    /
                           v                  v
                    invariant + state equivalence
                                      |
                           failure -> ddmin -> JSON replay
```

## Protocol semantics

Each player owns a monotonically increasing sequence. The receiver ignores
acknowledged sequences, buffers gaps, and drains a contiguous prefix. This
provides exactly-once, in-order command effects above an unreliable transport.
The game model adds lobby authorization, ready checks, shop economy, health and
phase transitions so duplicate delivery can cause meaningful state corruption.
Each per-actor reorder buffer is capped at 1,024 packets to keep a missing
sequence from causing unbounded growth.

## Determinism and shrinking

All pseudo-randomness is local to an explicit seed. A replay stores the concrete
deliveries, the actual case seed and both snapshots, so replay no longer depends
on the generator. Replay rejects a stored reason or snapshot that no longer
matches execution. The reducer uses classic delta debugging: remove schedule
chunks while the model/candidate divergence still reproduces, then increase
granularity until the trace is one-minimal.

The reference and candidate share packet/command value types but have separate
state containers and transition code. This does not prove a production server
correct; it makes the in-process differential demonstration non-tautological and
keeps the RPC replacement seam explicit.

## Extension seams

- Add a `Command` and its transition in `model.py`.
- Adapt a real server behind the `receive`/`observable` boundary.
- Add fault operators in `network.py` without changing replay format.
- Run `verify` in CI and upload `build/replay.json` when a mutant or real
  candidate diverges.
