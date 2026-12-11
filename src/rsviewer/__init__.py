"""Results viewer — stream-first inspection tool (ADR 0005/0006).

Layering (pinned by tests/test_architecture.py):
core/ and io/ import no rsforge, no fastapi, no profiles; adapter.py is the
ONLY module importing the rest of rsforge; server/ is the composition root.
"""
