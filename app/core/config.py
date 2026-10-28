"""Application configuration, loaded from the environment and `.env`.

Caveat carried over from the old backend: its `.env` uses `PC12_DB_PORT` for the MySQL
instance (3306). Here the same key must address PC12 PostgreSQL, so the local `.env`
sets it to 5432 and this file defaults to 5432 as well.
"""

from functools import lru_cache

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    pc12_db_host: str
    pc12_db_port: int = 5432
    pc12_db_name: str = "traccar"
    pc12_fleetai_user: str = "fleetai"
    pc12_fleetai_pass: str

    pc12_api_url: str = "http://202.141.246.12:8082"
    pc12_api_user: str
    pc12_api_pass: str

    fleetai_schema: str = "business"
    port: int = 3002

    # Phase C3. Both default to empty on purpose: an unset secret must disable the feature
    # rather than silently fall back to a value that is published in a repository.
    jwt_secret_key: str = ""
    jwt_expire_days: int = 7
    admin_api_key: str = ""

    # Phase C6 dev login for the restored admin portal. Both must be set for the portal to be
    # able to log in at all; leaving either empty disables the route with a 503.
    admin_ui_email: str = ""
    admin_ui_password: str = ""
    admin_ui_name: str = "Administrator"

    # Traccar's OsmAnd protocol listener is a separate port from the REST API (8082).
    # PC12_OSMAND_URL already exists in the copied .env and is exactly this endpoint, so it
    # is the authoritative source; the default only covers a deployment without the file.
    osmand_url: str = Field(
        default="http://202.141.246.12:5055",
        validation_alias=AliasChoices("OSMAND_URL", "PC12_OSMAND_URL"),
    )

    @property
    def sqlalchemy_url(self) -> URL:
        # URL.create percent-encodes the password, so special characters cannot break the DSN.
        return URL.create(
            "postgresql+asyncpg",
            username=self.pc12_fleetai_user,
            password=self.pc12_fleetai_pass,
            host=self.pc12_db_host,
            port=self.pc12_db_port,
            database=self.pc12_db_name,
        )

    @property
    def traccar_base_url(self) -> str:
        return self.pc12_api_url.rstrip("/")


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
