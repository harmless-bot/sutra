"""Cross-session agent memory for the SUTRA project.

Fully local: Ollama for extraction and embeddings, on-disk Qdrant for vectors.
Nothing leaves this machine, and no API key is required.

This stores *project* knowledge — decisions taken, approaches that failed, and
conventions agreed — so that any agent picking up the work has continuity.
It is deliberately NOT wired to case data: investigative records never enter
agent memory.

Usage:
    from sutra.memory import get_memory
    m = get_memory()
    m.add("Chose DuckDB over Postgres for the demo: zero infra to stand up.",
          user_id="sutra")
    m.search("why duckdb", user_id="sutra")
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

# mem0 ships anonymous telemetry (posthog) enabled by default. Off, before import.
os.environ.setdefault("MEM0_TELEMETRY", "false")
os.environ.setdefault("ANONYMIZED_TELEMETRY", "false")

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MEMORY_DIR = PROJECT_ROOT / ".sutra" / "memory"

OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
LLM_MODEL = os.environ.get("SUTRA_MEMORY_LLM", "llama3.1:latest")
EMBED_MODEL = os.environ.get("SUTRA_MEMORY_EMBEDDER", "nomic-embed-text")
EMBED_DIMS = 768  # nomic-embed-text


def build_config() -> dict:
    """mem0 configuration pinned to local providers."""
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    return {
        "llm": {
            "provider": "ollama",
            "config": {
                "model": LLM_MODEL,
                "ollama_base_url": OLLAMA_BASE_URL,
                "temperature": 0.1,
            },
        },
        "embedder": {
            "provider": "ollama",
            "config": {
                "model": EMBED_MODEL,
                "ollama_base_url": OLLAMA_BASE_URL,
            },
        },
        "vector_store": {
            "provider": "qdrant",
            "config": {
                "collection_name": "sutra_project_memory",
                "path": str(MEMORY_DIR / "qdrant"),
                "embedding_model_dims": EMBED_DIMS,
                "on_disk": True,
            },
        },
    }


AGENT_ID = "sutra"


@lru_cache(maxsize=1)
def get_memory():
    """Return a configured mem0 Memory instance (cached per process).

    An atexit hook closes the Qdrant client explicitly. Without it, qdrant's
    ``__del__`` runs during interpreter teardown, when ``sys.meta_path`` is
    already gone, and emits a noisy (harmless) ImportError traceback that looks
    like a write failure but is not.
    """
    import atexit
    import contextlib

    from mem0 import Memory

    mem = Memory.from_config(build_config())

    def _close() -> None:
        client = getattr(getattr(mem, "vector_store", None), "client", None)
        if client is not None:
            with contextlib.suppress(Exception):  # teardown is best-effort
                client.close()

    atexit.register(_close)
    return mem


def remember(text: str, agent_id: str = AGENT_ID) -> dict:
    """Record a project fact, decision, or failed approach."""
    return get_memory().add(text, user_id=agent_id)


def recall(query: str, agent_id: str = AGENT_ID, limit: int = 5) -> list[str]:
    """Retrieve project knowledge relevant to `query`, most relevant first.

    mem0 >=2.0 requires entity scoping via `filters` rather than a top-level
    `user_id` kwarg; older releases accept the kwarg only. Support both so the
    module does not break across a mem0 upgrade.
    """
    mem = get_memory()
    try:
        hits = mem.search(query, filters={"user_id": agent_id}, limit=limit)
    except (TypeError, ValueError):
        hits = mem.search(query, user_id=agent_id, limit=limit)
    results = hits.get("results", hits) if isinstance(hits, dict) else hits
    return [str(h.get("memory")) for h in results if h.get("memory")]


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 2 and sys.argv[1] == "add":
        remember(" ".join(sys.argv[2:]))
        print("remembered")
    elif len(sys.argv) > 2 and sys.argv[1] == "search":
        for line in recall(" ".join(sys.argv[2:])):
            print(f"  · {line}")
    else:
        print(__doc__)
