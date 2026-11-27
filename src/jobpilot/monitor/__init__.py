"""Phase 5A: production monitoring and the feedback loop (``jobpilot monitor ...``).

* ``detectors``: deterministic known-pattern checks over the production traces
  (``scan``), written to ``monitor_findings``.
* ``feedback``: the user's own actions (accepted / rejected suggestions, sent / edited /
  deleted drafts) turned into label candidates for the eval lab.
* ``discover``: unknown unknowns. A cheap model reviews traces no detector flagged;
  its one-sentence observations are clustered and the clusters that match no detector
  and no eval failure category are reported as NEW.
* ``turns``: production chat traces (one redacted row per real chat turn), failure flags
  from code signals, the weekly review queue (``monitor review``) and the health summary
  (``monitor health``).
* ``report``: open findings, trends, clusters and feedback stats; a few lines for the
  daily digest.

Everything lives in the product DB (monitor-owned tables, created here, never by a
tracker migration) except label candidates, which go to ``~/.jobpilot/evals/``.
"""
