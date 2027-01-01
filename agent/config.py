"""Settings from environment variables (and an optional local .env file)."""

import ipaddress
import re
from typing import Literal
from urllib.parse import urlparse

from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

ROLES = ("planner", "builder", "reviewer")
MIN_SECRET_CHARS = 32
CLOUDFLARE_IDLE_SECONDS = 100  # Cloudflare's proxy closes an idle connection after 100 s (error 524)
# Settings that must be positive whole numbers for the service to start.
POSITIVE_INTS = (
    "agent_port",
    "agent_max_concurrent_builds",
    "agent_chat_retention_days",
    "agent_shutdown_grace_seconds",
    "agent_guest_new_sites",
    "agent_guest_follow_ups",
    "agent_free_new_sites_per_day",
    "agent_free_follow_ups_per_day",
    "agent_standard_new_sites_per_day",
    "agent_standard_follow_ups_per_day",
    "agent_builds_per_ip_per_day",
    "agent_daily_llm_calls",
    "agent_plans_per_day",
    "agent_plans_per_ip_per_day",
    "llm_builder_attempts",
    "llm_planner_max_tokens",
    "llm_builder_max_tokens",
    "llm_reviewer_max_tokens",
)
LEADS_POSITIVE_INTS = (
    "agent_leads_max_concurrent",
    "agent_leads_max_seconds",
    "agent_leads_retention_hours",
    "agent_leads_jobs_per_day",
    "agent_leads_daily_llm_calls",
    "leads_max_rows",
    "leads_radius_km",
    "leads_max_area_km",
    "leads_max_website_checks",
    "llm_leads_max_tokens",
)
Provider = Literal["openai", "bedrock"]
Effort = Literal["", "low", "medium", "high"]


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
    # Optional fallback for the Builder: used when its model fails LLM_BUILDER_ATTEMPTS times or is
    # out of quota. Empty base URL or key = the shared LLM_BASE_URL / LLM_API_KEY; empty model = off.
    llm_builder_fallback_base_url: str = ""
    llm_builder_fallback_api_key: SecretStr = SecretStr("")
    llm_model_builder_fallback: str = ""
    llm_builder_attempts: int = 3
    llm_timeout_seconds: float = 180.0
    # How the Builder changes a site: full (it writes every file again) or patch (only its changes,
    # agent/patch.py; it writes the whole site if they don't fit).
    llm_edit_mode: Literal["full", "patch"] = "full"
    # The same choice for fix rounds only (what the checks or the Reviewer sent back). Six measured rewrites really
    # changed 0-23% of what they wrote again, and one broke what was right.
    llm_fix_mode: Literal["full", "patch"] = "patch"
    llm_structured_output: Literal["json_schema", "json_object", "none"] = "json_schema"
    # Which client each agent uses: openai (any OpenAI-compatible URL, above) or bedrock (Amazon
    # Bedrock Converse; LLM_MODEL_* are then Bedrock model or inference-profile IDs). Empty per-agent
    # provider = LLM_PROVIDER. Bedrock reads AWS credentials from boto3's default chain.
    llm_provider: Provider = "openai"
    llm_planner_provider: Literal["", "openai", "bedrock"] = ""
    llm_builder_provider: Literal["", "openai", "bedrock"] = ""
    llm_reviewer_provider: Literal["", "openai", "bedrock"] = ""
    llm_builder_fallback_provider: Literal["", "openai", "bedrock"] = ""
    llm_bedrock_region: str = ""  # empty = AWS_REGION
    aws_region: str = ""
    # Bedrock only: effort (empty = the model's default) and the output-token cap per agent.
    llm_planner_effort: Effort = ""
    llm_builder_effort: Effort = ""
    llm_reviewer_effort: Effort = ""
    llm_planner_max_tokens: int = 16000
    llm_builder_max_tokens: int = 64000
    llm_reviewer_max_tokens: int = 4000  # real reviews took at most 1,300; the rest is a model going round in circles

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
    # On SIGTERM: stop taking builds, let running ones finish for up to this long.
    agent_shutdown_grace_seconds: int = 300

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
    # False: the Planner never asks questions; a new chat builds straight away (as before Milestone 5).
    agent_ask_questions: bool = True
    # True: every site we build is drawn in a real browser (agent/render.py) before publishing, and a
    # site drawn broken is not published. Needs Chromium, which the Docker image installs.
    agent_draw_check: bool = True
    # True: a new site for a café, bakery, restaurant or the like is drawn by code in the handmade design (agent/food/).
    # False: every site is built by the Builder, as before. Sites already built keep their design either way.
    agent_food_design: bool = True
    # True: a change starts from the live files, keeps what the owner changed there by hand (agent/owner_edits.py) and
    # is published only if the site is still that version. False: from the chat's own copy, as before.
    agent_read_live_site: bool = True
    # First messages of new chats (the Planner may only ask questions): per account and per IP, per day.
    agent_plans_per_day: int = 20
    agent_plans_per_ip_per_day: int = 30
    # This service's public address, for draft preview links (e.g. https://build.example.com).
    # Empty: the address the request came in on (fine locally, wrong behind a tunnel).
    agent_public_url: str = ""
    # Stock photos for new sites whose person sent none: Pixabay first, else Pexels. Both empty = none.
    pixabay_api_key: SecretStr = SecretStr("")
    pexels_api_key: SecretStr = SecretStr("")

    # AgenTack account ids (comma-separated) that may read GET /v1/admin/usage. Empty: the route is 404.
    agent_admin_operators: str = ""

    # AI credits (agent/credits.py): AgenTack's internal app on the Docker network, asked before a run calls
    # a model. Both or neither; neither = no calls and no credits check.
    agent_credits_url: str = ""
    agent_credits_secret: SecretStr = SecretStr("")

    # Lead finder (agent/leads/). Off by default; when on, only the listed AgenTack accounts may use it.
    agent_leads_enabled: bool = False
    agent_leads_operators: str = ""  # comma-separated AgenTack account ids
    agent_leads_max_concurrent: int = 1
    agent_leads_max_seconds: int = 900
    agent_leads_retention_hours: int = 24
    agent_leads_jobs_per_day: int = 20  # per account, per UTC day
    agent_leads_daily_llm_calls: int = 100  # global, its own budget (not AGENT_DAILY_LLM_CALLS)
    leads_max_rows: int = 500
    leads_radius_km: int = 5
    leads_max_area_km: int = 60
    leads_user_agent: str = ""
    leads_nominatim_url: str = ""
    leads_overpass_urls: str = ""  # comma-separated, the first is the main server
    leads_check_websites: bool = False
    leads_max_website_checks: int = 50
    # The lead finder's model: Amazon Bedrock only, through an optional role of its own.
    llm_model_leads: str = ""
    llm_leads_role_arn: str = ""
    llm_leads_max_tokens: int = 4000
    # Reading uploaded screenshots (agent/screenshots.py). Off unless the model is set. Its key may only
    # invoke that model.
    llm_model_screenshots: str = ""
    llm_screenshots_region: str = "eu-north-1"
    llm_screenshots_access_key_id: SecretStr = SecretStr("")
    llm_screenshots_secret_access_key: SecretStr = SecretStr("")
    llm_screenshots_timeout_seconds: float = 20.0

    def screenshots_problems(self) -> list[str]:
        """Why the screenshot step can't run with these settings (only when its model is set)."""
        if not self.llm_model_screenshots.strip():
            return []
        problems = []
        if not self.llm_screenshots_region.strip():
            problems.append("LLM_SCREENSHOTS_REGION is missing")
        for name in ("llm_screenshots_access_key_id", "llm_screenshots_secret_access_key"):
            if not getattr(self, name).get_secret_value().strip():
                problems.append(f"{name.upper()} is missing; LLM_MODEL_SCREENSHOTS is set")
        if self.llm_screenshots_timeout_seconds <= 0:
            problems.append("LLM_SCREENSHOTS_TIMEOUT_SECONDS must be positive")
        return problems

    def credits_on(self) -> bool:
        return bool(self.agent_credits_url.strip() and self.agent_credits_secret.get_secret_value().strip())

    def credits_problems(self) -> list[str]:
        url, secret = self.agent_credits_url.strip(), self.agent_credits_secret.get_secret_value().strip()
        if not url and not secret:
            return []
        problems = []
        if not url:
            problems.append("AGENT_CREDITS_URL is missing; AGENT_CREDITS_SECRET is set (set both or neither)")
        elif not _is_internal_endpoint(url):
            problems.append(
                "AGENT_CREDITS_URL must be AgenTack's internal address on the Docker network, an http(s) URL with"
                " no path, user, query or fragment and no public IP address (e.g. http://api:8002)"
            )
        if not secret:
            problems.append("AGENT_CREDITS_SECRET is missing; AGENT_CREDITS_URL is set (set both or neither)")
        elif len(secret) < MIN_SECRET_CHARS:
            problems.append(f"AGENT_CREDITS_SECRET is shorter than {MIN_SECRET_CHARS} characters; use AgenTack's AGENTACK_CREDITS_SECRET")
        return problems

    def admin_operator_ids(self) -> list[str]:
        return [x.strip() for x in self.agent_admin_operators.split(",") if x.strip()]

    def leads_operator_ids(self) -> list[str]:
        return [x.strip() for x in self.agent_leads_operators.split(",") if x.strip()]

    def leads_overpass_list(self) -> list[str]:
        return [x.strip() for x in self.leads_overpass_urls.split(",") if x.strip()]

    def leads_problems(self) -> list[str]:
        """Why the lead finder can't run with these settings (only checked when it is enabled)."""
        problems = []
        if not self.leads_operator_ids():
            problems.append("AGENT_LEADS_OPERATORS is empty; list the AgenTack account ids that may search for leads")
        ua = self.leads_user_agent.strip()
        if len(ua) < 10 or not ua.isprintable():
            problems.append(
                "LEADS_USER_AGENT is missing; Nominatim's and Overpass's policies want one that names the app and a contact"
            )
        if not _is_endpoint(self.leads_nominatim_url.strip()):
            problems.append("LEADS_NOMINATIM_URL must be an http(s) URL without user, query or fragment")
        overpass = self.leads_overpass_list()
        if not overpass or not all(_is_endpoint(u) for u in overpass):
            problems.append("LEADS_OVERPASS_URLS must be one or more http(s) URLs, comma-separated")
        if not self.llm_model_leads.strip():
            problems.append("LLM_MODEL_LEADS is missing (a Bedrock model or inference-profile ID)")
        if not self.bedrock_region():
            problems.append("LLM_BEDROCK_REGION (or AWS_REGION) is missing; the lead finder's model is on Amazon Bedrock")
        arn = self.llm_leads_role_arn.strip()
        if arn and not re.fullmatch(r"arn:aws[\w-]*:iam::\d{12}:role/[\w+=,.@/-]{1,512}", arn):
            problems.append("LLM_LEADS_ROLE_ARN must be an IAM role ARN (arn:aws:iam::<account>:role/<name>)")
        for name in LEADS_POSITIVE_INTS:
            if getattr(self, name) < 1:
                problems.append(f"{name.upper()} must be a positive whole number")
        return problems

    def llm_endpoint(self, role: str) -> tuple[str, str]:
        """(base_url, api_key) for one agent: its override if set, else the shared one."""
        base_url = getattr(self, f"llm_{role}_base_url").strip() or self.llm_base_url
        api_key = getattr(self, f"llm_{role}_api_key").get_secret_value().strip() or self.llm_api_key.get_secret_value()
        return base_url, api_key

    def provider(self, role: str) -> str:
        """openai or bedrock for one agent ("planner", "builder", "reviewer" or "builder_fallback")."""
        return getattr(self, f"llm_{role}_provider") or self.llm_provider

    def bedrock_region(self) -> str:
        return self.llm_bedrock_region.strip() or self.aws_region.strip()

    def builder_fallback_endpoint(self) -> tuple[str, str]:
        base_url = self.llm_builder_fallback_base_url.strip() or self.llm_base_url
        api_key = self.llm_builder_fallback_api_key.get_secret_value().strip() or self.llm_api_key.get_secret_value()
        return base_url, api_key

    def missing_llm(self) -> list[str]:
        """Required LLM settings that are empty (per agent, after overrides)."""
        missing = []
        for role in ROLES:
            if self.provider(role) == "bedrock":
                if not self.bedrock_region():
                    missing.append("LLM_BEDROCK_REGION (or AWS_REGION)")
                if not getattr(self, f"llm_model_{role}").strip():
                    missing.append(f"LLM_MODEL_{role.upper()}")
                continue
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

    def service_problems(self) -> list[str]:
        """Why the service must not start, one line per setting; empty when all is well."""
        problems = []
        for name in ("AGENT_HASH_SECRET", "AGENT_IP_HASH_SALT"):
            value = getattr(self, name.lower()).get_secret_value().strip()
            if len(value) < MIN_SECRET_CHARS:
                state = "is missing" if not value else f"is shorter than {MIN_SECRET_CHARS} characters"
                problems.append(f"{name} {state}; make one with: openssl rand -hex 32")
        url = urlparse(self.agentack_api_base_url.strip())
        if url.scheme not in ("http", "https") or not url.netloc:
            problems.append("AGENTACK_API_BASE_URL must be an http(s) URL, e.g. http://api:8000")
        bedrock_roles = [role for role in ROLES if self.provider(role) == "bedrock"]
        if self.llm_model_builder_fallback.strip() and self.provider("builder_fallback") == "bedrock":
            bedrock_roles.append("builder_fallback")
        if bedrock_roles and not self.bedrock_region():
            names = ", ".join(role.replace("_", " ") for role in bedrock_roles)
            problems.append(f"LLM_BEDROCK_REGION (or AWS_REGION) is missing; the agents on Amazon Bedrock need it ({names})")
        for role in ROLES:
            upper = role.upper()
            if role in bedrock_roles:
                if not getattr(self, f"llm_model_{role}").strip():
                    problems.append(f"LLM_MODEL_{upper} is missing")
                continue
            base_url, api_key = self.llm_endpoint(role)
            if not api_key.strip():
                problems.append(f"LLM_API_KEY is missing and LLM_{upper}_API_KEY is not set")
            if urlparse(base_url.strip()).scheme not in ("http", "https"):
                problems.append(f"LLM_BASE_URL is missing or not an http(s) URL, and LLM_{upper}_BASE_URL is not set")
            if not getattr(self, f"llm_model_{role}").strip():
                problems.append(f"LLM_MODEL_{upper} is missing")
        if self.llm_model_builder_fallback.strip() and "builder_fallback" not in bedrock_roles:
            base_url, api_key = self.builder_fallback_endpoint()
            if urlparse(base_url.strip()).scheme not in ("http", "https"):
                problems.append("LLM_BUILDER_FALLBACK_BASE_URL is not an http(s) URL (and LLM_BASE_URL is not set)")
            if not api_key.strip():
                problems.append("LLM_BUILDER_FALLBACK_API_KEY is missing (and LLM_API_KEY is not set)")
        for field in POSITIVE_INTS:
            if getattr(self, field) < 1:
                problems.append(f"{field.upper()} must be a positive whole number")
        if self.agent_daily_llm_calls >= 1 and not 0 <= self.agent_reserved_calls < self.agent_daily_llm_calls:
            problems.append("AGENT_RESERVED_CALLS must be a whole number from 0 to AGENT_DAILY_LLM_CALLS - 1")
        if not 0 < self.agent_sse_ping_seconds < CLOUDFLARE_IDLE_SECONDS:
            problems.append(
                f"AGENT_SSE_PING_SECONDS must be a positive number under {CLOUDFLARE_IDLE_SECONDS}"
                " (Cloudflare closes a connection that is quiet that long)"
            )
        public = urlparse(self.agent_public_url.strip())
        if self.agent_public_url.strip() and (
            public.scheme not in ("http", "https") or not public.hostname or public.query or public.fragment
            or self.agent_public_url.strip().endswith("/")
        ):
            problems.append(
                "AGENT_PUBLIC_URL must be this service's http(s) address without a trailing slash"
                " (e.g. https://build.example.com)"
            )
        if self.agent_allowed_origin.strip() and not _is_origin(self.agent_allowed_origin.strip()):
            problems.append(
                "AGENT_ALLOWED_ORIGIN must be one origin, scheme://host[:port] with no path or trailing slash,"
                " https unless localhost (e.g. https://www.example.com)"
            )
        problems += self.credits_problems()
        problems += self.screenshots_problems()
        if self.agent_leads_enabled:
            problems += self.leads_problems()
        return list(dict.fromkeys(problems))


def _is_endpoint(value: str) -> bool:
    """An operator-configured endpoint: checked once here, not on every request (agent/leads/netguard.py
    is for URLs from requests and data)."""
    url = urlparse(value)
    return (
        url.scheme in ("http", "https") and bool(url.hostname) and not url.username and not url.password
        and not url.query and not url.fragment
    )


def _is_internal_endpoint(value: str) -> bool:
    """AGENT_CREDITS_URL: a bare http(s) origin that is not a public IP address. A name can't be judged
    here; the deployment keeps it on the Docker network (docs/API.md, "AI credits")."""
    url = urlparse(value)
    if not _is_endpoint(value) or url.path not in ("", "/") or url.params:
        return False
    try:
        return not ipaddress.ip_address(url.hostname).is_global
    except ValueError:
        return True  # a name, e.g. api


def _is_origin(value: str) -> bool:
    """A browser Origin header value: CORS compares it exactly, so "https://www.example.com/" would never match."""
    url = urlparse(value)
    if url.scheme not in ("http", "https") or not url.hostname or url.path or url.query or url.fragment:
        return False
    if url.username or url.password or value != f"{url.scheme}://{url.netloc}":
        return False
    return url.scheme == "https" or url.hostname in ("localhost", "127.0.0.1")


def load_service_settings(**kwargs) -> tuple[Settings | None, list[str]]:
    """Settings for the service, or the problems that stop it from starting (one line each)."""
    try:
        settings = Settings(**kwargs)
    except ValidationError as exc:
        problems = []
        for error in exc.errors(include_input=False):
            name = str(error["loc"][0]).upper() if error["loc"] else "settings"
            kind = "a positive whole number" if error["type"].startswith("int") else "valid"
            problems.append(f"{name} must be {kind} ({error['msg']})")
        return None, problems
    return settings, settings.service_problems()
