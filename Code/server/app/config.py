from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OGK_")

    database_url: str = "sqlite:///./ogk.db"
    signing_key_b64: str | None = None
    signing_key_file: str = "./data/signing_key.b64"
    data_key_b64: str | None = None
    data_key_file: str = "./data/data_key.b64"
    report_tz: str = "Asia/Ho_Chi_Minh"
    cookie_secure: bool = True
    retention_days: int = 90
    login_rate_limit: int = 20
    # Comma-separated e-mails that become admin at registration. There is no API to self-promote.
    admin_emails: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
