"""Settings from environment variables (and an optional local .env file)."""

from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    agentack_api_base_url: str = "http://localhost:8000"
    agentack_api_key: SecretStr = SecretStr("")

    llm_base_url: str = ""
    llm_api_key: SecretStr = SecretStr("")
    llm_model_planner: str = ""
    llm_model_builder: str = ""
    llm_model_reviewer: str = ""
    llm_timeout_seconds: float = 180.0
    llm_structured_output: Literal["json_schema", "json_object", "none"] = "json_schema"

    def missing(self) -> list[str]:
        """Names of required settings that are empty."""
        values = {
            "AGENTACK_API_KEY": self.agentack_api_key.get_secret_value(),
            "LLM_BASE_URL": self.llm_base_url,
            "LLM_API_KEY": self.llm_api_key.get_secret_value(),
            "LLM_MODEL_PLANNER": self.llm_model_planner,
            "LLM_MODEL_BUILDER": self.llm_model_builder,
            "LLM_MODEL_REVIEWER": self.llm_model_reviewer,
        }
        return [name for name, value in values.items() if not value.strip()]
