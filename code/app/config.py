"""Small configuration module. Secrets and provider URLs come from .env only."""
from __future__ import annotations

import os
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
REPO_DIR = CODE_DIR.parent


def load_env_file(path: Path | None = None) -> None:
    """Load simple KEY=VALUE settings without replacing the real environment."""
    path = path or CODE_DIR / ".env"
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env_file()
os.environ.setdefault("LANGGRAPH_STRICT_MSGPACK", "true")
DATA_DIR = Path(os.environ.get("DATA_DIR", REPO_DIR)).expanduser().resolve()
STATE_DIR = CODE_DIR / "state"
OUT_DIR = CODE_DIR / "out"
CHECKPOINT_DB = STATE_DIR / "langgraph_checkpoints.sqlite"
REGISTRY_DB = STATE_DIR / "run_registry.sqlite"
MODEL_LOG = OUT_DIR / "model_calls.jsonl"
TRACE_LOG = OUT_DIR / "run_trace.jsonl"
MOCK_SYSTEM_DIR = REPO_DIR / "mock_system"

GROQ_MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
LLM_MODE = os.environ.get("LLM_MODE", "auto").lower()
MAX_LLM_ATTEMPTS = 2
MAX_REVIEW_ROUNDS = 2
APPROVAL_THRESHOLD = 500000.0

# Standard paid-tier list rates as checked 23 Dec 2026. Estimates only; providers
# may update prices and actual bills depend on plan, caching and billing tier.
MODEL_RATES = {
    "groq": {"input_per_million": 0.33, "output_per_million": 0.71},
    "gemini": {"input_per_million": 0.30, "output_per_million": 2.50},
}


def ensure_runtime_dirs() -> None:
    for path in (STATE_DIR, OUT_DIR):
        path.mkdir(parents=True, exist_ok=True)
