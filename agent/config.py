"""Settings from environment variables (and an optional local .env file)."""

from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROLES = ("planner", "builder", "reviewer")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    agentack_api_base_url: str = "http://localhost:8000"
    agentack_api_key: SecretStr = SecretStr("")  # CLI only; the service uses each person's key

    # LLM: one shared endpoint, with optional per-agent overrides (empty = use the shared one).
    llm_base_url: str = ""
    llm_api_key: SecretStr = SecretStr("")
    llm_planner_base_url: str = ""
    llm_planner_api_key: SecretStr = SecretStr("")
    llm_builder_base_url: str = ""
    llm_builder_api_key: SecretStr = SecretStr("")
    llm_reviewer_base_url: str = ""
    llm_reviewer_api_key: SecretStr = SecretStr("")
    llm_model_planner: str = ""
    llm_model_builder: str = ""
    llm_model_reviewer: str = ""
    llm_timeout_seconds: float = 180.0
    llm_structured_output: Literal["json_schema", "json_object", "none"] = "json_schema"

    # Service (Milestone 2)
    agent_host: str = "127.0.0.1"
    agent_port: int = 8100
    agent_data_dir: str = "./data"
    agent_hash_secret: SecretStr = SecretStr("")
    agent_ip_hash_salt: SecretStr = SecretStr("")
    agent_client_ip_header: str = ""
    agent_allowed_origin: str = ""
    agent_max_concurrent_builds: int = 3
    agent_chat_retention_days: int = 30
    agent_sse_ping_seconds: float = 15.0

    agent_guest_builds: bool = False
    agent_guest_new_sites: int = 1
    agent_guest_follow_ups: int = 3
    agent_free_new_sites_per_day: int = 3
    agent_free_follow_ups_per_day: int = 10
    agent_standard_new_sites_per_day: int = 10
    agent_standard_follow_ups_per_day: int = 30
    agent_builds_per_ip_per_day: int = 10
    agent_daily_llm_calls: int = 200
    agent_reserved_calls: int = 0

    def llm_endpoint(self, role: str) -> tuple[str, str]:
        """(base_url, api_key) for one agent: its override if set, else the shared one."""
        base_url = getattr(self, f"llm_{role}_base_url").strip() or self.llm_base_url
        api_key = getattr(self, f"llm_{role}_api_key").get_secret_value().strip() or self.llm_api_key.get_secret_value()
        return base_url, api_key

    def missing_llm(self) -> list[str]:
        """Required LLM settings that are empty (per agent, after overrides)."""
        missing = []
        for role in ROLES:
            base_url, api_key = self.llm_endpoint(role)
            if not base_url.strip():
                missing.append(f"LLM_BASE_URL (or LLM_{role.upper()}_BASE_URL)")
            if not api_key.strip():
                missing.append(f"LLM_API_KEY (or LLM_{role.upper()}_API_KEY)")
            if not getattr(self, f"llm_model_{role}").strip():
                missing.append(f"LLM_MODEL_{role.upper()}")
        return list(dict.fromkeys(missing))

    def missing_cli(self) -> list[str]:
        key = [] if self.agentack_api_key.get_secret_value().strip() else ["AGENTACK_API_KEY"]
        return key + self.missing_llm()

    def missing_service(self) -> list[str]:
        secrets = {
            "AGENT_HASH_SECRET": self.agent_hash_secret.get_secret_value(),
            "AGENT_IP_HASH_SALT": self.agent_ip_hash_salt.get_secret_value(),
        }
        return [name for name, value in secrets.items() if not value.strip()] + self.missing_llm()
