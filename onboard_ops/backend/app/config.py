"""Application settings, read from environment variables or backend/.env."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "OnboardMate"
    environment: str = "local"
    data_dir: Path = BACKEND_DIR / "data"
    knowledge_dir: Path = BACKEND_DIR / "knowledge"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # --- Auth ---------------------------------------------------------------
    session_hours: int = 10
    password_min_length: int = 8
    max_failed_logins: int = 5
    lockout_minutes: int = 15

    # --- LLM (Ollama only) --------------------------------------------------
    llm_provider: str = "ollama"  # "ollama" in normal use; tests swap in a fake model
    ollama_base_url: str = "http://localhost:11434"
    ollama_chat_model: str = "llama3.1:8b"
    ollama_embed_model: str = "nomic-embed-text"
    ollama_num_ctx: int = 8192
    ollama_temperature: float = 0.0
    ollama_keep_alive: str = "30m"
    llm_timeout_seconds: int = 240

    # --- Agent behaviour ----------------------------------------------------
    # "llm": the model picks tools via native tool calling (deterministic fallback if it doesn't)
    # "deterministic": tools are mapped from the decomposed intent (faster on CPU-only machines)
    delegate_mode: str = "llm"
    max_tool_iterations: int = 2

    # --- RAG -----------------------------------------------------------------
    rag_top_k: int = 4
    rag_min_score: float = 0.45  # cosine similarity; below this the agent abstains/escalates
    rag_chunk_size: int = 900
    rag_chunk_overlap: int = 120

    # --- Enterprise integrations ----------------------------------------------
    enterprise_base_url: str = "http://localhost:8100"
    enterprise_api_key: str = "dev-enterprise-key"
    enterprise_timeout_seconds: int = 20
    hrms_provider: str = "mock"
    payroll_provider: str = "mock"
    timesheet_provider: str = "mock"
    itsm_provider: str = "mock"
    lms_provider: str = "mock"
    logistics_provider: str = "mock"

    # --- Orchestration --------------------------------------------------------
    orchestrator: str = "langgraph"  # "agentmesh" once the platform adapter is implemented
    agentmesh_endpoint: str = ""
    agentmesh_api_key: str = ""

    # --- Observability (Langfuse, optional) -------------------------------------
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "http://localhost:3000"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "onboardmate.db"

    @property
    def checkpoint_path(self) -> Path:
        return self.data_dir / "checkpoints.db"

    @property
    def faiss_dir(self) -> Path:
        return self.data_dir / "faiss"

    @property
    def langfuse_enabled(self) -> bool:
        return bool(self.langfuse_public_key and self.langfuse_secret_key)


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.data_dir.mkdir(parents=True, exist_ok=True)
    return s
