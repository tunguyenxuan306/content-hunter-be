import uuid
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from pydantic import BaseModel, ConfigDict, EmailStr, Field, HttpUrl
from pydantic import field_validator, model_validator


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8)


class AccountStatusUpdate(BaseModel):
    is_active: bool


class PasswordRecoveryRequest(BaseModel):
    email: EmailStr


class PasswordRecoveryComplete(BaseModel):
    token: str = Field(min_length=32, max_length=128)
    new_password: str = Field(min_length=12, max_length=128)

    @field_validator("new_password")
    @classmethod
    def password_fits_bcrypt_input_limit(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 72:
            raise ValueError("Password must be at most 72 UTF-8 bytes")
        return value


class EmergencyStopUpdate(BaseModel):
    enabled: bool
    resume_confirmation: str | None = Field(default=None, max_length=64)


class ProcessHeartbeatStatus(BaseModel):
    status: Literal["online", "stale", "offline"]
    last_seen_at: datetime | None
    instance_id: str | None = None


class AutomationControlResponse(BaseModel):
    available: bool
    emergency_stop: bool
    publishing_enabled: bool
    updated_at: datetime | None
    worker: ProcessHeartbeatStatus
    beat: ProcessHeartbeatStatus


class ScanJobRecoveryResponse(BaseModel):
    id: uuid.UUID
    status: Literal["QUEUED", "FAILED"]
    enqueued: bool


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8)
    full_name: str
    language: str = "vi"
    timezone: str = "Asia/Ho_Chi_Minh"
    admin_bootstrap_code: str | None = Field(default=None, max_length=256)


class BrandProfileUpdate(BaseModel):
    brand_name: str = Field(min_length=1, max_length=255)
    business_description: str = Field(default="", max_length=5000)
    industry: str = Field(default="", max_length=255)
    products_services: list[str] = Field(default_factory=list, max_length=50)
    target_audience: str = Field(default="", max_length=3000)
    voice_tone: str = Field(default="", max_length=2000)
    content_style: str = Field(default="", max_length=2000)
    preferred_keywords: list[str] = Field(default_factory=list, max_length=50)
    prohibited_keywords: list[str] = Field(default_factory=list, max_length=50)
    key_messages: list[str] = Field(default_factory=list, max_length=50)
    default_cta: str = Field(default="", max_length=1000)
    contact_info: dict[str, str] = Field(default_factory=dict)
    content_rules: str = Field(default="", max_length=5000)
    verified_facts: list[str] = Field(default_factory=list, max_length=100)
    language: Literal["vi", "en"] = "vi"

    @field_validator(
        "products_services", "preferred_keywords", "prohibited_keywords", "key_messages", "verified_facts"
    )
    @classmethod
    def clean_list_values(cls, value: list[str]) -> list[str]:
        cleaned = [item.strip() for item in value if item.strip()]
        if any(len(item) > 500 for item in cleaned):
            raise ValueError("Brand profile list values must be 500 characters or fewer")
        return cleaned

    @field_validator("contact_info")
    @classmethod
    def validate_contact_info(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > 30 or any(len(key) > 64 or len(item) > 500 for key, item in value.items()):
            raise ValueError("Contact fields exceed the supported limits")
        return {key.strip(): item.strip() for key, item in value.items() if key.strip()}


class BrandProfileResponse(BrandProfileUpdate):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    created_at: datetime
    updated_at: datetime


class BrandProfileEnvelope(BaseModel):
    profile: BrandProfileResponse | None


class AIContentRewriteRequest(BaseModel):
    goal: str = Field(min_length=3, max_length=500)
    confirm_external_processing: bool = False


class AIContentRewriteResult(BaseModel):
    title: str = Field(max_length=300)
    body: str = Field(min_length=1, max_length=10000)
    cta: str = Field(default="", max_length=1000)
    hashtags: list[str] = Field(default_factory=list, max_length=30)
    image_suggestion: str = Field(default="", max_length=1000)
    topic: str = Field(default="", max_length=500)
    marketing_goal: str = Field(default="", max_length=500)
    source_inspiration: str = Field(default="", max_length=1000)
    missing_information: list[str] = Field(default_factory=list, max_length=30)
    facts_to_confirm: list[str] = Field(default_factory=list, max_length=30)
    warnings: list[str] = Field(default_factory=list, max_length=30)


class SourceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    source_url: HttpUrl
    external_id: str | None = None
    source_type: Literal["facebook_page", "facebook_group", "external"]
    access_method: str = "manual_import"
    collection_frequency_minutes: int = Field(default=60, ge=30)
    keywords: list[str] = Field(default_factory=list)


class SourceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    source_url: HttpUrl | None = None
    external_id: str | None = None
    source_type: Literal["facebook_page", "facebook_group", "external"] | None = None
    access_method: str | None = None
    enabled: bool | None = None
    collection_frequency_minutes: int | None = Field(default=None, ge=30)
    keywords: list[str] | None = None


class SourceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    name: str
    source_url: str
    external_id: str | None
    source_type: str
    access_method: str
    status: str
    enabled: bool
    collection_frequency_minutes: int
    keywords: list[str]
    last_successful_collection: datetime | None
    error_message: str | None
    created_at: datetime


class PostCreate(BaseModel):
    source_id: uuid.UUID
    external_post_id: str = Field(min_length=1, max_length=255)
    original_content: str = Field(max_length=100000)
    source_url: HttpUrl | None = None
    original_publication_date: datetime
    media_asset_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)


class PostEdit(BaseModel):
    edited_content: str = Field(max_length=100000)
    hashtags: list[str] = Field(default_factory=list)
    expected_version: int = Field(ge=0)
    media_asset_ids: list[uuid.UUID] | None = Field(default=None, max_length=20)


class PostResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    source_id: uuid.UUID
    external_post_id: str
    original_content: str
    edited_content: str | None
    source_url: str
    original_publication_date: datetime
    collected_at: datetime
    status: str
    media_asset_ids: list[str]
    hashtags: list[str]
    facebook_metrics: dict | None = None
    edit_version: int


class PostListResponse(PostResponse):
    source_name: str
    media: list[dict] = Field(default_factory=list)


class BulkPostAction(BaseModel):
    post_ids: list[uuid.UUID] = Field(min_length=1, max_length=100)
    action: Literal["archive", "delete", "submit_review"]


class ApprovalDecision(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


class MediaUpdate(BaseModel):
    post_id: uuid.UUID | None = None
    position: int | None = Field(default=None, ge=0)
    usage_permissions: str | None = Field(default=None, min_length=1, max_length=2000)
    file_name: str | None = Field(default=None, min_length=1, max_length=255)
    permission_status: Literal["PERMITTED", "UNVERIFIED", "NOT_PERMITTED"] | None = None
    rights_basis: Literal["USER_UPLOAD", "LICENSED", "OWNER_PERMISSION", "AI_GENERATED"] | None = None
    rights_holder: str | None = Field(default=None, max_length=255)
    rights_evidence_url: HttpUrl | None = None
    confirm_rights: bool = False


class MediaOrderUpdate(BaseModel):
    media_asset_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    expected_version: int = Field(ge=0)


class ScheduleCreate(BaseModel):
    post_id: uuid.UUID
    page_id: uuid.UUID
    scheduled_at: datetime
    override_rules: bool = False


class AutoScheduleRequest(BaseModel):
    post_ids: list[uuid.UUID] = Field(default_factory=list, max_length=100)


class PublishNowRequest(BaseModel):
    post_id: uuid.UUID


class FacebookPageSelection(BaseModel):
    page_id: uuid.UUID


class PublishingSlot(BaseModel):
    time: str = Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    enabled: bool = True


class ScheduleSettingsUpdate(BaseModel):
    timezone: str = Field(min_length=1, max_length=64)
    time_slots: list[PublishingSlot] = Field(min_length=1, max_length=24)
    working_days: list[int] = Field(min_length=1, max_length=7)
    daily_limit: int = Field(ge=1, le=10)
    auto_schedule_enabled: bool = False
    publishing_paused: bool = False

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("Unknown IANA timezone") from exc
        return value

    @field_validator("working_days")
    @classmethod
    def valid_working_days(cls, value: list[int]) -> list[int]:
        if any(day < 0 or day > 6 for day in value) or len(value) != len(set(value)):
            raise ValueError("Working days must be unique weekdays numbered 0 through 6")
        return value

    @field_validator("time_slots")
    @classmethod
    def unique_slots(cls, value: list[PublishingSlot]) -> list[PublishingSlot]:
        times = [slot.time for slot in value]
        if len(times) != len(set(times)):
            raise ValueError("Publishing slots must have unique times")
        return sorted(value, key=lambda slot: slot.time)


class ScheduleReschedule(BaseModel):
    scheduled_at: datetime
    override_rules: bool = False


class ReconcilePublishing(BaseModel):
    outcome: Literal["published", "not_published"]
    facebook_post_id: str | None = Field(default=None, min_length=1, max_length=255)
    confirmation: bool

    @model_validator(mode="after")
    def require_proof_or_confirmation(self):
        if self.outcome == "published" and not self.facebook_post_id:
            raise ValueError("Provide the Facebook post ID when confirming publication")
        if self.outcome == "not_published" and not self.confirmation:
            raise ValueError("Confirm that no Facebook post was created before retrying")
        return self
