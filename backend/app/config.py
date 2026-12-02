from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./data/agentdesk.db"
    # Any OpenAI-compatible API (Groq free tier by default). Without a key every agent uses its rule-based fallback.
    llm_base_url: str = "https://api.groq.com/openai/v1"
    llm_api_key: str = ""
    # Model routing: comma-separated, in order of preference. Light = quick classification/rewrites, heavy = writing and tool use.
    llm_light_models: str = "openai/gpt-oss-20b,qwen/qwen3.8-27b,openai/gpt-oss-120b"
    llm_heavy_models: str = "openai/gpt-oss-120b,qwen/qwen3.8-27b,openai/gpt-oss-20b"
    llm_max_wait: float = 6  # seconds to wait when every model is cooling down, before falling back
    llm_max_cooldown: float = 120
    llm_max_system_chars: int = 14000
    llm_max_user_chars: int = 6000
    llm_timeout: float = 45

    # Lead triage: "auto" = fine-tuned local model if installed, else LLM, else rules
    triage_backend: str = "auto"
    triage_model_dir: str = "../finetune/out/triage-lora"
    triage_base_model: str = "HuggingFaceTB/SmolLM2-135M-Instruct"

    jwt_secret: str = "dev-only-change-me"
    owner_email: str = "demo@agentdesk.app"
    owner_password: str = "demo1234"
    webhook_token: str = "demo-webhook-token"
    seed_demo: bool = True

    follow_up_days: float = 3
    scheduler_seconds: int = 30
    max_review_rounds: int = 2
    public_rate_per_min: int = 10
    fetch_websites: bool = True


settings = Settings()
