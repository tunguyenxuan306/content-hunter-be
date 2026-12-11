from cryptography.fernet import Fernet
from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url


class Settings(BaseSettings):
    app_name: str = "Content Hunter"
    environment: str = "development"
    database_url: str = Field(..., description="PostgreSQL SQLAlchemy URL, supplied by DATABASE_URL")
    render_deployment: bool = Field(default=False, validation_alias="RENDER")
    redis_url: str = "redis://localhost:6379/0"
    jwt_secret: str = "change-this-in-production"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 60
    # One-time secret used only to authorize the first production admin signup.
    admin_bootstrap_secret: str = ""
    email_smtp_host: str = ""
    email_smtp_port: int = 587
    email_smtp_username: str = ""
    email_smtp_password: str = ""
    email_from_address: str = ""
    email_smtp_starttls: bool = True
    cors_origins: str = "http://localhost:3000"
    credential_encryption_key: str = ""
    meta_app_id: str = ""
    meta_app_secret: str = ""
    meta_redirect_uri: str = ""
    meta_graph_api_version: str = "v27.0"
    meta_publishing_enabled: bool = False
    # Enable only after Meta approves Page Public Content Access for this app.
    meta_public_page_access_enabled: bool = False
    # App-wide System User token for approved Page Public Content Access only.
    # Keep in the deployment secret store; never persist it in PostgreSQL.
    meta_public_content_system_user_token: str = ""
    frontend_base_url: str = "http://localhost:3000"
    timezone: str = "Asia/Ho_Chi_Minh"
    media_storage_path: str = "./private_media"
    s3_endpoint_url: str = ""
    s3_region: str = ""
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_bucket: str = ""
    max_upload_bytes: int = 10485760
    schedule_lateness_grace_minutes: int = 5
    ai_content_enabled: bool = False
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"

    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
        hide_input_in_errors=True,
    )

    @field_validator("database_url", mode="before")
    @classmethod
    def prefer_installed_postgres_driver(cls, value):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("DATABASE_URL is required and must be a PostgreSQL connection URL.")
        raw = value.strip()
        for prefix in ("postgres://", "postgresql://", "postgresql+psycopg2://"):
            if raw.startswith(prefix):
                raw = "postgresql+psycopg://" + raw.removeprefix(prefix)
                break
        try:
            parsed = make_url(raw)
        except Exception:
            raise ValueError("DATABASE_URL must be a valid PostgreSQL connection URL.") from None
        if parsed.get_backend_name() != "postgresql" or parsed.drivername != "postgresql+psycopg":
            raise ValueError("DATABASE_URL must use PostgreSQL with the psycopg driver; other databases are unsupported.")
        if not parsed.database:
            raise ValueError("DATABASE_URL must include a PostgreSQL database name.")
        return parsed.render_as_string(hide_password=False)

    @model_validator(mode="after")
    def validate_production_secrets(self):
        if self.render_deployment and self.environment.lower() not in {"prod", "production"}:
            raise ValueError("Render deployments require ENVIRONMENT=production.")
        if self.ai_content_enabled and not self.openai_api_key:
            raise ValueError("AI_CONTENT_ENABLED requires OPENAI_API_KEY to be configured on the server.")
        if self.environment.lower() not in {"prod", "production"}:
            return self
        if self.jwt_secret == "change-this-in-production" or len(self.jwt_secret) < 32:
            raise ValueError("Production requires a unique JWT_SECRET with at least 32 characters.")
        redis_host = None
        try:
            redis_host = make_url(self.redis_url).host
        except Exception:
            pass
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
