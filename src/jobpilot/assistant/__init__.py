"""Phase 7: the JobPilot assistant (a chief of staff you text).

Public interface for channels and evals lives in :mod:`jobpilot.assistant.api`.
"""

from jobpilot.assistant.api import Assistant, Button, OutMessage

__all__ = ["Assistant", "Button", "OutMessage"]
