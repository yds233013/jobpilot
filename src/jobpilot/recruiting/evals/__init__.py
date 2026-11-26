"""Offline eval suites + gates for the recruiting capabilities (``jobpilot recruit gate``).

HTTP (job boards, Apollo) and the model (web search, writer) are scripted fixtures, so
a run costs $0 and never touches the network. What the gates measure is the code that
decides: normalization, ranking, provenance checks on people, the draft checks, the
approval path, the background job. They do NOT measure how good live model output is;
that needs a recorded live run (budget)."""
