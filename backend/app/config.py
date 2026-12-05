from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


Seconds = Annotated[float, Field(gt=0, allow_inf_nan=False)]
ReadingSource = Literal["environment", "soil", "fire"]


class Settings(BaseSettings):
    """All settings come from environment variables that start with HOME_ (or a .env file)."""

    model_config = SettingsConfigDict(env_file=".env", env_prefix="HOME_", extra="ignore")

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

    def fresh_seconds(self, source: ReadingSource) -> float:
        return self.reading_fresh_seconds_by_source.get(source, self.reading_fresh_seconds)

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
