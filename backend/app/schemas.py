from datetime import datetime
from enum import Enum

from pydantic import BaseModel, EmailStr, Field, HttpUrl, field_validator


class RoleName(str, Enum):
    ADMIN = "admin"
    COORDINATOR = "coordinator"
    VIEWER = "viewer"
    MEMBER = "member"


class UserStatus(str, Enum):
    ACTIVE = "active"
    INACTIVE = "inactive"
    DISABLED = "disabled"


class PasswordInput(BaseModel):
    password: str = Field(min_length=1, max_length=64, pattern=r"^[^\x00]*$")


class CompanyRegistration(PasswordInput):
    name: str = Field(min_length=1, max_length=150, pattern=r"\S")
    email: EmailStr
    tenant_name: str = Field(min_length=1, max_length=150, pattern=r"\S")


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=150, pattern=r"\S")


class WorkspaceOut(BaseModel, from_attributes=True):
    id: int
    name: str
    tenant_id: int
    created_by: int


class WorkspaceMemberCreate(BaseModel):
    workspace_id: int
    user_id: int


class WorkspaceMemberOut(WorkspaceMemberCreate, from_attributes=True):
    added_by: int


class UserCreate(BaseModel):
    name: str = Field(min_length=1, max_length=150, pattern=r"\S")
    email: EmailStr
    role: RoleName


class UserLogin(PasswordInput):
    email: EmailStr


class OTPRequest(BaseModel):
    email: EmailStr


class OTPVerify(OTPRequest):
    code: str = Field(pattern=r"^[0-9]{6}$")


class UserOut(BaseModel, from_attributes=True):
    id: int
    name: str
    email: EmailStr
    role: RoleName
    status: UserStatus
    tenant_id: int
    temporary_password_expires_at: datetime | None
    last_sign_in_time: datetime | None


class AccountOut(BaseModel):
    user: UserOut
    workspace_name: str
    domain: str
    google_linked: bool


class TenantOut(BaseModel, from_attributes=True):
    id: int
    name: str
    domain: str


class CompanyRegistered(BaseModel):
    tenant: TenantOut
    admin: UserOut


class TemporaryPasswordOut(BaseModel):
    user: UserOut
    temporary_password: str


class ChangePassword(BaseModel):
    new_password: str = Field(min_length=9, max_length=63, pattern=r"^[^\x00]*$")

    @field_validator("new_password")
    @classmethod
    def check_password(cls, password: str):
        if not (
            any(character.islower() for character in password)
            and any(character.isupper() for character in password)
            and any(character.isdecimal() for character in password)
        ):
            raise ValueError("Use at least one lowercase letter, one uppercase letter, and one number")
        return password


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
    password_change_required: bool = False


class LinkCreate(BaseModel):
    short_url: str = Field(min_length=1, max_length=10, pattern=r"^[A-Za-z0-9_-]+$")
    long_url: HttpUrl

class WorkspaceLinkCreate(LinkCreate):
    workspace_id: int = Field(gt=0)


class LinkOut(BaseModel, from_attributes=True):
    id: int
    workspace_id: int
    short_url: str
    original_url: str
    created_by: int


class LinkListItem(LinkOut):
    owner_name: str
    clicks: int
