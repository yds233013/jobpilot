"""Word stems for "do these two lines talk about the same thing?" (fit evidence, angles,
"N+ years in X"). Deliberately small: keywords (brief._keywords), a light suffix stem, a
few words too common to mean anything on their own, and a short synonym list so "LLM"
matches "Claude" and "led" matches "lead"."""

from __future__ import annotations

# too common in postings and resumes to make a match on their own
WEAK = {"experience", "team", "work", "build", "built", "ship", "product", "engineer",
        "software", "strong", "skill", "use", "year", "role", "company", "new", "data",
        "professional", "industry", "relevant", "related", "hands", "full", "time",
        "ability", "abil", "understand", "knowledge", "familiar", "familiarity", "proven",
        "track", "record", "excellent", "good", "great", "solid", "deep", "comfort",
        "comfortable", "environment", "production", "plus", "prefer", "preferred",
        "require", "required", "must", "nice", "have", "bonus", "engine"}  # fmt: skip

# a stem -> the group it belongs to (both sides are mapped before comparing)
_GROUPS = {
    "llm": ("llm", "llms", "claude", "gpt", "openai", "anthropic", "agent", "prompt", "rag",
            "langchain", "genai", "chatbot"),
    "ml": ("ml", "pytorch", "tensorflow", "model", "train", "neural", "deep-learning",
           "scikit-learn", "sklearn", "xgboost"),
    "backend": ("backend", "api", "service", "server", "postgres", "database", "sql",
                "microservice", "distributed"),
    "lead": ("lead", "led", "manag", "mentor", "supervis", "head"),
    "frontend": ("frontend", "react", "typescript", "javascript", "css", "html", "vue"),
    "infra": ("kubernet", "docker", "terraform", "aws", "gcp", "azure", "infra", "devop"),
}


def stem(w: str) -> str:
    for suf in ("ing", "ers", "er", "ed", "es", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 4:
            return w[: -len(suf)]
    return w


_SYN = {k: g for g, ws in _GROUPS.items() for w in ws for k in (w, stem(w))}


def stems(text: str, *, groups: bool = False) -> set[str]:
    """Content-word stems of ``text`` (weak words dropped); ``groups``: also each stem's
    synonym group ("claude" -> "llm")."""
    from jobpilot.recruiting.brief import _keywords

    out = set()
    for w in _keywords(text):
        s = stem(w)
        if s in WEAK or w in WEAK:
            continue
        out.add(s)
        if groups and (g := _SYN.get(s) or _SYN.get(w)):
            out.add("~" + g)
    return out


def overlap(a: str, b: str) -> set[str]:
    """What ``a`` and ``b`` share (stems or synonym groups)."""
    return stems(a, groups=True) & stems(b, groups=True)
