"""The harness arms the horizon compares (one change at a time, same journeys and seeds).

``None`` = the product as shipped (``RecruitingAssistant``, the flag off)."""

from __future__ import annotations


def _state_note_class():
    from jobpilot.recruiting.assistant import RecruitingAssistant

    class StateNoteAssistant(RecruitingAssistant):
        """The product with ``[recruiting] state_note`` forced on (the arm under test)."""

        force_state_note = True

    return StateNoteAssistant


class _Lazy(dict):
    def __getitem__(self, k):
        v = super().__getitem__(k)
        return v() if callable(v) else v


ARMS: dict = _Lazy(baseline=None, plan_note=_state_note_class)
