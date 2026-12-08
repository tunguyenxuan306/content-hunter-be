from cryptography.fernet import Fernet
from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from urllib.parse import urlparse


class Settings(BaseSettings):
    app_name: str = "Content Hunter"
    environment: str = "development"
    database_url: str = "sqlite:///./content_hunter.db"
    redis_url: str = "redis://localhost:6379/0"
    jwt_secret: str = "change-this-in-production"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 60
    cors_origins: str = "http://localhost:3000"
    credential_encryption_key: str = ""
    meta_app_id: str = ""
    meta_app_secret: str = ""
    meta_redirect_uri: str = ""
    meta_graph_api_version: str = "v27.0"
    meta_publishing_enabled: bool = False
    # Enable only after Meta approves Page Public Content Access for this app.
    meta_public_page_access_enabled: bool = False
    frontend_base_url: str = "http://localhost:3000"
    timezone: str = "Asia/Ho_Chi_Minh"
    media_storage_path: str = "./private_media"
    s3_endpoint_url: str = ""
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_bucket: str = ""
    max_upload_bytes: int = 10485760

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @field_validator("database_url", mode="before")
    @classmethod
    def prefer_installed_postgres_driver(cls, value):
        if isinstance(value, str):
            if value.startswith("postgres://"):
                return "postgresql+psycopg://" + value.removeprefix("postgres://")
            if value.startswith("postgresql://"):
                return "postgresql+psycopg://" + value.removeprefix("postgresql://")
            if value.startswith("postgresql+psycopg2://"):
                return "postgresql+psycopg://" + value.removeprefix("postgresql+psycopg2://")
        return value

    @model_validator(mode="after")
    def validate_production_secrets(self):
        if self.environment.lower() not in {"prod", "production"}:
            return self
        if self.jwt_secret == "change-this-in-production" or len(self.jwt_secret) < 32:
            raise ValueError("Production requires a unique JWT_SECRET with at least 32 characters.")
        if not self.database_url.startswith("postgresql+psycopg://"):
            raise ValueError("Production requires DATABASE_URL to point to PostgreSQL via psycopg.")
        redis_host = urlparse(self.redis_url).hostname
        if not redis_host or redis_host.lower() in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("Production requires REDIS_URL to point to the configured Redis service.")
        meta_configured = any((self.meta_app_id, self.meta_app_secret, self.meta_redirect_uri))
        if meta_configured:
            if not all((self.meta_app_id, self.meta_app_secret, self.meta_redirect_uri)):
                raise ValueError("Production Meta OAuth requires app ID, app secret, and redirect URI together.")
            if not self.credential_encryption_key:
                raise ValueError("Production Meta OAuth requires CREDENTIAL_ENCRYPTION_KEY.")
            try:
                Fernet(self.credential_encryption_key.encode("ascii"))
            except (ValueError, UnicodeEncodeError) as exc:
                raise ValueError("CREDENTIAL_ENCRYPTION_KEY must be a valid Fernet key.") from exc
        return self


settings = Settings()
