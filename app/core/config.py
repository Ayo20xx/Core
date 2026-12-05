from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from redis.asyncio import Redis as RedisClient

config_model = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

class AppSetting(BaseSettings):
    app_name: str
    environment: str

class DatabaseSetting(BaseSettings):
    Database_url: str

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT.lower() in {"production", "prod"}
    
    model_config = config_model



setting = DatabaseSetting()
Database_url = setting.DATABASE_URL


class SMTPSettings(BaseSettings):
    smtp_host: str = "smtp.fastmail.com"
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""

    model_config = config_model

smtp_setting = SMTPSettings()


class RedisSettings(BaseSettings):
    redis_url: str = "redis://localhost:6379/0"

    model_config = config_model

    def redis_client(self) -> RedisClient:
        return RedisClient.from_url(self.redis_url, decode_responses=True)


class AuthSettings(BaseSettings):
    jwt_secret_key: SecretStr = Field(min_length=32)
    access_token_ttl_minutes: int = Field(default=15, gt=0)
    refresh_token_ttl_days: int = Field(default=30, gt=0)

    model_config = config_model


auth_setting = AuthSettings()