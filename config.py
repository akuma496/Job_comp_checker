from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent


class Settings(BaseSettings):
    # Absolute path, so scripts (and a future MCP server) started from any
    # folder still find the repo's .env and the same database.
    model_config = SettingsConfigDict(env_file=BASE_DIR / ".env", env_file_encoding="utf-8", extra="ignore")

    anthropic_api_key: str = ""
    # Board discovery uses Tavily when its key is set, otherwise Serper.
    tavily_api_key: str = ""
    serper_api_key: str = ""
    db_path: str = "data/job_comp_checker.db"
    # Only stored in the local users table. Never sent anywhere.
    user_email: str = ""

    # Extraction forces one tool call (tool_choice "tool"). The 5.5 and Fable models
    # reject that with a 400, so switching to one also needs a change in claude_client.py.
    claude_model: str = "claude-sonnet-5"
    embedding_model: str = "all-MiniLM-L6-v2"

    @property
    def db_full_path(self) -> Path:
        path = Path(self.db_path)
        if not path.is_absolute():
            path = BASE_DIR / path
        path.parent.mkdir(parents=True, exist_ok=True)
        return path


settings = Settings()
