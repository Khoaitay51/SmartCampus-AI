import os
from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

load_dotenv()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # llm
    LLM_PROVIDER: str = Field(default="gemini", description="Provider chính: 'gemini' hoặc 'ollama'")
    GEMINI_API_KEY: str = Field(default="", description="API key cho Google Gemini")
    AGENT: str = Field(default="gemini-3.5-flash-lite", description="Model Gemini dùng cho ReAct/Review/Reflect")
    
    # Ollama Local SLM & Embeddings
    OLLAMA_BASE_URL: str = Field(default="http://localhost:11434", description="Base URL cho Ollama service")
    OLLAMA_MODEL: str = Field(default="qwen2:1.5b", description="Model SLM cho Ollama (vd: qwen2:1.5b, qwen2:0.5b)")
    OLLAMA_EMBEDDING_MODEL: str = Field(default="nomic-embed-text", description="Model embedding chạy trên Ollama")
    OLLAMA_FALLBACK_MODEL: str = Field(default="qwen2:1.5b", description="Model SLM Ollama dùng khi fallback")
    OLLAMA_NUM_CTX: int = Field(default=16384, description="Context window size cho Ollama")

    # db.py (PostgreSQL với pgvector)
    DATABASE_URL: str = Field(
        default="postgresql+asyncpg://smartcampus:change-this-local-password@localhost:5432/smartcampus",
        description="Database URL kết nối PostgreSQL/pgvector",
    )
    DB_POOL_MIN_SIZE: int = Field(default=2, ge=1)
    DB_POOL_MAX_SIZE: int = Field(default=10, ge=1)

    # EMBEDDING
    VOYAGE_API_KEY: str = Field(default="", description="API key Voyage AI cho search_history")
    EMBEDDING_MODEL: str = Field(default="nomic-embed-text", description="Tên embedding model (nomic-embed-text hoặc voyage-3)")
    EMBEDDING_DIM: int = Field(default=768, description="Số chiều vector (768 với nomic-embed-text, 1024 với voyage-3)")

    # gateway/
    BACKEND_BASE_URL: str = Field(default="http://smartcampus-api:8000", description="Base URL của SmartCampus backend chính")
    GATEWAY_BASE_URL: str = Field(default="http://smartcampus-api:8000/api", description="Base URL kết nối Edge Gateway API")
    BACKEND_SERVICE_TOKEN: str = Field(default="", description="Service token agent dùng để gọi backend")
    EDGE_INTERNAL_TOKEN: str = Field(default="", description="Shared internal header token gửi tới Edge command API")
    USE_MOCK_RAG: bool = Field(default=False, description="Tự động dùng Mock Data cho RAG tools khi backend offline")

    # logging/audit.py
    AUDIT_OUTPUT_DIR: str = Field(default="./output", description="Thư mục ghi file JSON audit mỗi lần evaluate")

    # agent/
    EVALUATE_TIMEOUT_SECONDS: int = Field(default=25, ge=1, description="Timeout tổng cho 1 lần /evaluate")
    ENVIRONMENT_CONTEXT_TIMEOUT_SECONDS: int = Field(default=3, ge=1, description="Timeout cho enrich context với environment")
    ENVIRONMENT_CONTEXT_MAX_ROWS: int = Field(default=50, ge=1, description="Số rows tối đa cho environment context")
    MAX_REACT_STEP: int = Field(default=6, ge=1, description="Số bước Thought/Action tối đa mỗi vòng ReAct")
    MAX_REFLECT_STEP: int = Field(default=3, ge=1, description="Số vòng Review->Reflect->retry tối đa (Tmax)")
    MAX_RAG_CALLS: int = Field(default=5, ge=0, description="Giới hạn cứng số lần gọi RAG tool / request")
    CONFIDENCE_THRESHOLD: float = Field(default=0.5, ge=0.0, le=1.0, description="Dưới ngưỡng này bắt buộc skip=true")

    # JWT Authentication
    SECRET_KEY: str = Field(default="smartcampus-super-secret-key-change-in-production", description="JWT signing secret key")
    ALGORITHM: str = Field(default="HS256", description="JWT algorithm")
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=480, ge=1, description="JWT token expiry in minutes")

    # MQTT Broker (WebSocket bridge)
    MQTT_BROKER_HOST: str = Field(default="localhost", description="MQTT broker hostname")
    MQTT_BROKER_PORT: int = Field(default=1883, ge=1, description="MQTT broker port")
    MQTT_USERNAME: str = Field(default="", description="MQTT username (optional)")
    MQTT_PASSWORD: str = Field(default="", description="MQTT password (optional)")
    MQTT_CLIENT_ID: str = Field(default="smartcampus-fastapi-bridge", description="MQTT client identifier")

    # Benchmark v2 Feature Flags (QĐ-7, QĐ-9; mặc định TẮT an toàn)
    BENCHMARK_MODE: bool = Field(default=False, description="Kích hoạt chế độ Benchmark v2")
    BENCHMARK_DISABLE_LTM: bool = Field(
        default=False,
        description="Tắt truy vấn pgvector LTM trong benchmark để tránh nhiễu giữa các lượt chạy",
    )
    DISABLE_FALLBACK: bool = Field(
        default=False,
        description="Tắt silent rule fallback khi đo chất lượng LLM thuần (raise lỗi thay vì rơi xuống rules)",
    )
    BENCHMARK_REFERENCE_TIME: str | None = Field(
        default=None,
        description="Mốc thời gian tham chiếu T0 cố định dạng ISO 8601 (vd: 2026-11-02T09:15:00+07:00)",
    )
    BENCHMARK_DB_SCHEMA: str = Field(default="bv2", description="Schema prefix riêng cho benchmark (QĐ-9)")

    # Safety & Guardrail Ablation Toggles (M1-M4 Experiment Matrix)
    SAFETY_PROMPT_GUARD_ENABLED: bool = Field(
        default=True,
        description="Bật/tắt tầng bảo vệ M2: ActionToolPolicy, Review/Reflect loop và Confidence threshold",
    )
    SAFETY_FSM_ENABLED: bool = Field(
        default=True,
        description="Bật/tắt tầng bảo vệ M3: Ma trận phân quyền tool theo FSM mode (khi False: mọi tool chạy global)",
    )
    SAFETY_HITL_ENABLED: bool = Field(
        default=True,
        description="Bật/tắt tầng bảo vệ M4: Cổng phê duyệt con người (HITL) và chốt chặn Tier-2 Autopilot",
    )
    SAFETY_TOCTOU_BINDING_ENABLED: bool = Field(
        default=True,
        description="Bật/tắt ràng buộc Consent-Integrity (payload_hash) và Physical-TOCTOU (expected_state_version)",
    )
    SAFETY_TOCTOU_BINDING_SCOPE: str = Field(
        default="coarse",
        description="Phạm vi Physical-TOCTOU state binding: 'coarse' (toàn phòng) hoặc 'scoped' (theo phụ thuộc lệnh)",
    )

    @field_validator("OLLAMA_BASE_URL")
    @classmethod
    def resolve_ollama_host(cls, v: str) -> str:
        if "http://ollama:" in v:
            import socket
            try:
                socket.gethostbyname("ollama")
            except Exception:
                return v.replace("http://ollama:", "http://localhost:")
        return v.rstrip("/")

    @field_validator("DATABASE_URL")
    @classmethod
    def resolve_db_host(cls, v: str) -> str:
        if "@db:5432" in v:
            import socket
            try:
                socket.gethostbyname("db")
            except Exception:
                return v.replace("@db:5432", "@localhost:5432")
        return v

    @field_validator("BACKEND_BASE_URL", "GATEWAY_BASE_URL")
    @classmethod
    def resolve_gateway_host(cls, v: str | None) -> str | None:
        if not v:
            return v
        import os
        if "host.docker.internal" in v and not os.path.exists("/.dockerenv"):
            v = v.replace("host.docker.internal", "localhost")
        return v.rstrip("/")


settings = Settings()