from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


Seconds = Annotated[float, Field(gt=0, allow_inf_nan=False)]
ReadingSource = Literal["environment", "soil", "fire"]
# Addresses of this computer. The local model must be on one of them, so a question can never leave the laptop.
LOOPBACK = ("127.0.0.1", "localhost", "::1")


class Settings(BaseSettings):
    """All settings come from environment variables that start with HOME_ (or a .env file)."""

    # hide_input_in_errors: a bad setting is named in the error, but its value (a password or key) is never shown.
    model_config = SettingsConfigDict(env_file=".env", env_prefix="HOME_", extra="ignore", hide_input_in_errors=True)

    env: str = "dev"
    api_token: str = "change-me"
    cors_origins: list[str] = []
    rate_limit_per_minute: int = 60

    mqtt_enabled: bool = True
    mqtt_host: str = "localhost"
    mqtt_port: int = 1883
    # The server's own MQTT identity (docs/MQTT_SECURITY.md). Never put them on the command line.
    mqtt_username: str | None = None
    mqtt_password: str | None = None
    # TLS: the broker's certificate is always checked. mqtt_ca_file is the authority that signed it; leave it empty to use
    # the computer's own trusted authorities. There is no setting to skip the check.
    mqtt_tls: bool = False
    mqtt_ca_file: str | None = None

    db_path: str = "data/home.db"
    reading_store_interval: float = 10.0
    # Stage 2.3.8: how long JARVIS waits for a board's own report after a command before saying it is not confirmed yet
    jarvis_confirm_seconds: Annotated[float, Field(ge=0, le=5)] = 3.0
    # Stage 2.4: the laptop's speech service for the phone's microphone (ai/jarvis/speech_service.py, 127.0.0.1 only)
    speech_url: str = "http://127.0.0.1:8765"

    # A sensor reading older than this is not given as the current one. The boards should send one every 2 to 10
    # seconds (docs/CONTRACT.md). 60 is a first choice: the hardware team still has to confirm it.
    reading_fresh_seconds: Seconds = 60.0
    # Only for sources that need a different limit, for example {"soil": 600}.
    reading_fresh_seconds_by_source: dict[ReadingSource, Seconds] = {}

    # Mold risk: damp and warm for long enough. Short on purpose so it can be shown in a demo.
    mold_humidity_min: float = 70.0
    mold_temp_min: float = 20.0
    mold_temp_max: float = 30.0
    mold_hold_seconds: float = 120.0

    soil_dry_pct: float = 25.0
    gas_alert_level: float = 60.0
    camera_min_confidence: float = 0.6

    failed_unlock_limit: int = 3
    failed_unlock_window: float = 60.0
    alert_cooldown: float = 60.0
    present_timeout: float = 600.0
    # An unnamed "person" seen this soon after a known person is treated as that same person.
    known_grace_seconds: float = 15.0

    # JARVIS's optional language model (docs/JARVIS_LLM.md). It only chooses which read-only tool answers a question
    # that the rules did not understand. Off unless it is turned on; then JARVIS works exactly as before.
    llm_enabled: bool = False
    # ollama: a model on this laptop. groq: a cloud model, which also needs llm_cloud_allowed and a key.
    llm_provider: Literal["ollama", "groq"] = "ollama"
    llm_local_url: str = "http://127.0.0.1:11434"
    llm_local_model: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$")] = "qwen3:1.7b"
    # The app and the voice program give up after 8 seconds, so JARVIS must answer before that.
    llm_timeout_seconds: Annotated[float, Field(gt=0, lt=8, allow_inf_nan=False)] = 6.0
    llm_context_size: Annotated[int, Field(ge=512, le=8192)] = 2048  # the question and the tool list need about 900
    llm_max_output_tokens: Annotated[int, Field(ge=16, le=512)] = 64  # a choice is about 30
    llm_max_concurrent_requests: Annotated[int, Field(ge=1, le=4)] = 1  # more are refused, not queued
    # How long Ollama keeps the model in memory after the last question: "0" (unload straight away), or a number with
    # s, m or h. Never forever. Loading it again takes about 10 seconds.
    llm_keep_alive: Annotated[str, Field(pattern=r"^(?:0|[1-9][0-9]{0,3}[smh])$")] = "10m"

    # The cloud model (Groq, docs/JARVIS_LLM.md). Questions only leave the laptop when llm_provider is "groq" AND this
    # is true. The address is fixed in llm.py; only approved models can be chosen.
    llm_cloud_allowed: bool = False
    llm_cloud_model: Literal["openai/gpt-oss-20b"] = "openai/gpt-oss-20b"
    llm_cloud_api_key: SecretStr | None = None  # never logged, never sent to the app
    llm_cloud_reasoning_effort: Literal["low", "medium", "high"] = "low"
    # Within the app's and the voice program's 8 seconds, with time left for the server.
    llm_cloud_timeout_seconds: Annotated[float, Field(gt=0, lt=8, allow_inf_nan=False)] = 6.0
    # Reasoning tokens count too. A choice is about 25 tokens, and "low" reasoning about 10 to 100 more.
    llm_cloud_max_output_tokens: Annotated[int, Field(ge=64, le=1024)] = 256
    llm_cloud_max_concurrent_requests: Annotated[int, Field(ge=1, le=1)] = 1  # one at a time for now; more are refused
    # Our own limits, below Groq's free limits (each question uses about 1,450 tokens of the 8,000 per minute).
    llm_cloud_requests_per_minute: Annotated[int, Field(ge=1, le=30)] = 4
    llm_cloud_requests_per_day: Annotated[int, Field(ge=1, le=1000)] = 200

    # Intelligence modes (Stage 2.3.4, docs/JARVIS_LLM.md): local, cloud, auto (local first) or rules. This is only the
    # starting mode: the app can change it, and its choice is saved, but only to a mode these settings allow.
    # Empty: taken from llm_provider as before (ollama: local, groq: cloud). llm_enabled=false always means rules.
    llm_mode: Literal["local", "cloud", "auto", "rules", "smart"] | None = None
    # Automatic mode may send a question to the cloud when the local AI cannot answer, only when this AND
    # llm_cloud_allowed are true. Explicit cloud mode does not need it.
    llm_auto_cloud_fallback_allowed: bool = False
    # All the model work for one question, in every mode, so a fallback never makes the reply later than this. The app
    # and the voice program give up after 8 seconds; the rest is for the server.
    llm_request_budget_seconds: Annotated[float, Field(gt=0, lt=8, allow_inf_nan=False)] = 6.0
    # Automatic mode: the most time the local AI gets, and the least time worth giving the cloud after it.
    llm_auto_local_seconds: Annotated[float, Field(gt=0, lt=8, allow_inf_nan=False)] = 2.5
    llm_auto_min_cloud_seconds: Annotated[float, Field(gt=0, lt=8, allow_inf_nan=False)] = 2.0
    # Changes of the mode from the app, for everyone together (every app has the same token).
    llm_mode_changes_per_minute: Annotated[int, Field(ge=1, le=60)] = 10

    # The house's time zone (an IANA name), for JARVIS's history answers (Stage 2.3.6, docs/JARVIS_HISTORY.md): "today",
    # "yesterday" and "this morning" are calendar times in this zone. Readings are still saved in UTC. Europe/Istanbul is the
    # development house's zone. The Analytics screen shows times in the phone's own zone, which can be different.
    timezone: str = "Europe/Istanbul"

    def fresh_seconds(self, source: ReadingSource) -> float:
        return self.reading_fresh_seconds_by_source.get(source, self.reading_fresh_seconds)

    def configured_mode(self) -> str:
        """The mode from these settings: before anything chosen in the app. Precedence is described in JARVIS_LLM.md."""
        if not self.llm_enabled:
            return "rules"
        # Stage 2.5: "smart" (JARVIS chooses per question) unless a mode is set, or only the cloud provider is named
        return self.llm_mode or ("cloud" if self.llm_provider == "groq" else "smart")

    @field_validator("llm_mode", mode="before")
    @classmethod
    def _empty_mode_is_no_mode(cls, mode):
        return None if isinstance(mode, str) and not mode.strip() else mode

    @field_validator("timezone")
    @classmethod
    def _timezone_must_be_known(cls, name: str) -> str:
        """An IANA name such as Europe/Istanbul. A wrong name stops the server at start-up instead of giving wrong days."""
        try:
            if not isinstance(name, str) or not name.strip() or name != name.strip():
                raise ValueError
            ZoneInfo(name)
        except (ValueError, ZoneInfoNotFoundError, OSError):
            raise ValueError("HOME_TIMEZONE must be an IANA time zone name, such as Europe/Istanbul.") from None
        return name

    def zone(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @field_validator("llm_local_url")
    @classmethod
    def _local_model_must_be_on_this_computer(cls, url: str) -> str:
        parts = urlsplit(url)
        try:
            parts.port  # a port that is not a number raises here
        except ValueError:
            raise ValueError("HOME_LLM_LOCAL_URL has a bad port.") from None
        if (
            parts.scheme not in ("http", "https")
            or parts.hostname not in LOOPBACK
            or parts.username is not None
            or parts.path not in ("", "/")
            or parts.query
            or parts.fragment
        ):
            raise ValueError("HOME_LLM_LOCAL_URL must be this computer, such as http://127.0.0.1:11434, with nothing after the port.")
        return url.rstrip("/")

    @field_validator("llm_cloud_api_key", mode="before")
    @classmethod
    def _key_is_one_plain_word(cls, key):
        """An empty key is no key. A key with spaces or odd characters would break the request header."""
        if isinstance(key, SecretStr):
            key = key.get_secret_value()
        if key is None or (isinstance(key, str) and not key.strip()):
            return None
        if not isinstance(key, str) or len(key) > 200 or not all("!" <= c <= "~" for c in key):
            raise ValueError("HOME_LLM_CLOUD_API_KEY must be one word of plain letters, numbers and signs.")
        return key

    @model_validator(mode="after")
    def _token_must_be_set_outside_dev(self):
        if self.env != "dev" and self.api_token in ("", "change-me"):
            raise ValueError("Set HOME_API_TOKEN to a long random value when HOME_ENV is not 'dev'.")
        return self

    @model_validator(mode="after")
    def _mqtt_must_be_secured(self):
        if self.mqtt_tls and self.mqtt_ca_file and not Path(self.mqtt_ca_file).is_file():
            raise ValueError(f"HOME_MQTT_CA_FILE is not a file: {self.mqtt_ca_file}")
        if self.env != "dev" and self.mqtt_enabled and not (self.mqtt_username and self.mqtt_password):
            raise ValueError("Set HOME_MQTT_USERNAME and HOME_MQTT_PASSWORD when HOME_ENV is not 'dev': the broker must not allow anonymous clients.")
        return self
