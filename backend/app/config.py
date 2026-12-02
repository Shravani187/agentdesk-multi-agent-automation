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
    # Shared public demo workspace (emails masked, webhooks disabled). Real users register their own workspace.
    demo_email: str = "demo@agentdesk.app"
    demo_password: str = "demo1234"
    seed_demo: bool = True
    allow_registration: bool = True

    business_config: str = "business.json"
    fx_source_url: str = "https://api.frankfurter.dev/v1/latest?base=USD"
    fx_fallback: str | None = None  # optional owner-configured rates JSON with "as_of"
    fx_cache_hours: float = 12

    # Email: "simulated" stores messages in the Outbox only. "smtp" needs every SMTP_* value and never applies to the demo workspace.
    email_delivery: str = "simulated"
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    smtp_from: str | None = None

    # Hostnames allowed for the MCP HTTP endpoint (DNS-rebinding protection)
    public_hosts: str = "agentdesk-multi-agent-automation.onrender.com,localhost:*,127.0.0.1:*,testserver"
    max_body_bytes: int = 32_768

    follow_up_days: float = 3  # default for new workspaces; each workspace can change it
    scheduler_seconds: int = 30
    max_review_rounds: int = 2
    public_rate_per_min: int = 10
    fetch_websites: bool = True


settings = Settings()
