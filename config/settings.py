"""Environment-driven settings for the Mutual Fund FAQ Assistant.

Every variable from architecture.md §14.3 is defined here with its default.
Values are read from environment variables, then from a `.env` file in the
project root. Nothing here should ever be hard-coded with a real secret.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = PROJECT_ROOT / "config"
DATA_DIR = PROJECT_ROOT / "data"
INDEX_DIR = PROJECT_ROOT / "index"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- LLM (Groq) -------------------------------------------------------
    # Optional at load time; only the generation code (Phase 4) requires it.
    groq_api_key: SecretStr | None = None
    groq_model: str = "openai/gpt-oss-120b"
    # Observed completions (low reasoning + answer): 25-89 tokens. 200 leaves ~2x headroom and keeps the
    # per-minute reservation small (Groq counts it against 8K TPM).
    llm_max_completion_tokens: int = Field(default=200, gt=0)
    llm_temperature: float = Field(default=0.1, ge=0.0, le=2.0)
    llm_reasoning_effort: str = "low"          # gpt-oss: reasoning tokens count against TPM
    llm_timeout_s: float = Field(default=15.0, gt=0)

    # Budgets kept below the Groq free-tier limits (30 RPM, 8K TPM, 1K RPD, 200K TPD).
    llm_rpm_budget: int = Field(default=25, gt=0)
    llm_tpm_budget: int = Field(default=7000, gt=0)
    llm_rpd_budget: int = Field(default=950, gt=0)
    llm_tpd_budget: int = Field(default=190_000, gt=0)

    # --- Embeddings and retrieval ------------------------------------------
    embed_model: str = "BAAI/bge-small-en-v1.5"
    # Where fastembed stores downloaded ONNX models (gitignored; cached in CI).
    embed_cache_dir: Path = PROJECT_ROOT / ".cache" / "fastembed"
    retrieval_top_k: int = Field(default=3, gt=0)
    # Weight of BM25 in weighted RRF; 0 = dense + field promotion only (Phase 3 research).
    retrieval_bm25_weight: float = Field(default=0.0, ge=0.0)
    retrieval_min_score: float = Field(default=0.50, ge=0.0, le=1.0)

    # --- App ----------------------------------------------------------------
    threads_enabled: bool = False
    cors_origins: list[str] = ["http://localhost:5173"]
    # Optional regex for extra origins, e.g. Vercel preview URLs: r"https://fundfacts-[a-z0-9-]+\.vercel\.app".
    # Production traffic goes through the Vercel /api rewrite (same origin), so CORS is only for direct calls.
    cors_origin_regex: str | None = None
    chat_rate_limit_per_min: int = Field(default=10, gt=0)     # per client, on /api/chat
    # Behind Railway / Vercel the client address is the first X-Forwarded-For entry.
    trust_forwarded_for: bool = True
    log_level: str = "INFO"
    log_json: bool = True                      # one JSON object per line (Arch §15); false = plain text

    # --- Response cache (Task 10.1) ------------------------------------------
    cache_max_entries: int = Field(default=512, ge=0)          # 0 disables the cache
    cache_ttl_s: float = Field(default=86_400.0, gt=0)          # 24 h
    # How often the API checks index/manifest.json for a new build (seconds; 0 = never).
    index_reload_check_s: float = Field(default=60.0, ge=0)

    def require_groq_key(self) -> str:
        """Return the Groq API key, or fail clearly if it is not configured."""
        if self.groq_api_key is None or not self.groq_api_key.get_secret_value():
            raise RuntimeError("GROQ_API_KEY is not set. Add it to the environment or .env.")
        return self.groq_api_key.get_secret_value()


@lru_cache
def get_settings() -> Settings:
    """Cached settings instance for application code."""
    return Settings()
