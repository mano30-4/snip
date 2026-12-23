from sqlalchemy import Boolean, Column, Date, DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship

from .database import Base



class Role(Base):
    __tablename__ = "roles"

    id = Column(Integer, primary_key=True)
    role_name = Column(String(11), nullable=False, unique=True)


class Tenant(Base):
    __tablename__ = "tenants"

    id = Column(Integer, primary_key=True)
    name = Column(String(150), nullable=False)
    domain = Column(String(253), nullable=False, unique=True)


class Employee(Base):
    __tablename__ = "employees"

    id = Column(Integer, primary_key=True)
    role_id = Column(Integer, ForeignKey("roles.id"), nullable=False)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False, index=True)
    name = Column(String(150), nullable=False)
    email = Column(String(254), nullable=False, unique=True)
    password_hash = Column(String(255), nullable=False)
    status = Column(String(8), nullable=False)
    temporary_password_expires_at = Column(DateTime(timezone=True))
    last_sign_in_time = Column(DateTime(timezone=True))
    token_version = Column(Integer, nullable=False, default=0)
    password_reset_id = Column(String(32))
    google_sub = Column(String(255), unique=True)

    role_record = relationship("Role")

    @property
    def role(self):
        return self.role_record.role_name


class EmployeeOTP(Base):
    __tablename__ = "otps"

    id = Column(Integer, primary_key=True)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False, unique=True)
    otp_hash = Column(String(60))
    expires_at = Column(DateTime(timezone=True), nullable=False)
    used = Column(Boolean, nullable=False, default=False)
    failed_attempts = Column(Integer, nullable=False, default=0)


class Workspace(Base):
    __tablename__ = "workspaces"

    id = Column(Integer, primary_key=True)
    name = Column(String(150), nullable=False)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False, index=True)
    created_by = Column(Integer, ForeignKey("employees.id"), nullable=False)


class WorkspaceMember(Base):
    __tablename__ = "workspace_members"

    workspace_id = Column(Integer, ForeignKey("workspaces.id"), primary_key=True)
    user_id = Column(Integer, ForeignKey("employees.id"), primary_key=True)
    added_by = Column(Integer, ForeignKey("employees.id"), nullable=False)


class Link(Base):
    __tablename__ = "links"

    id = Column(Integer, primary_key=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id"), nullable=False, index=True)
    short_url = Column(String(255), nullable=False, unique=True)
    created_by = Column(Integer, ForeignKey("employees.id"), nullable=False)
    original_url = Column(String(2083), nullable=False)
    clicks = Column(Integer, nullable=False, default=0, server_default="0")
    trashed_at = Column(DateTime(timezone=True))

class Linkshare(Base):
    __tablename__ = "link_shares"

    link_id = Column(Integer, ForeignKey("links.id"), primary_key=True)
    viewer_id = Column(Integer, ForeignKey("employees.id"), primary_key=True, index=True)
    end_date = Column(DateTime(timezone=True), nullable=False)
    event_id = Column(String(26), unique=True)

class Clicks(Base):
    __tablename__ = "clicks"
    __table_args__ = (Index("ix_clicks_link_id_clicked_at", "link_id", "clicked_at"),)

    id = Column(Integer, primary_key=True)
    link_id = Column(Integer, ForeignKey("links.id"), nullable=False)
    clicked_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    referrer = Column(String(255))
    iphash = Column(String(64))
    event_id = Column(String(26), unique=True)


class LinkEdit(Base):
    __tablename__ = "link_edits"
    __table_args__ = (Index("ix_link_edits_link_id_edited_at", "link_id", "edited_at"),)

    id = Column(Integer, primary_key=True)
    link_id = Column(Integer, ForeignKey("links.id"), nullable=False)
    edited_by = Column(Integer, ForeignKey("employees.id"), nullable=False)
    old_url = Column(String(2083), nullable=False)
    new_url = Column(String(2083), nullable=False)
    edited_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

class ProcessedEvent(Base):
    __tablename__ = "processed_events"

    consumer = Column(String(100), primary_key=True)
    event_id = Column(String(26), primary_key=True)


class Report(Base):
    __tablename__ = "reports"

    id = Column(Integer, primary_key=True)
    requested_by = Column(Integer, ForeignKey("employees.id"), nullable=False, index=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id"), nullable=False)
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=False)
    format = Column(String(3), nullable=False)
    status = Column(String(7), nullable=False, default="queued", server_default="queued")
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    expires_at = Column(DateTime(timezone=True))


class Notification(Base):
    __tablename__ = "notifications"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("employees.id"), nullable=False, index=True)
    event_id = Column(String(26), nullable=False, unique=True)
    event_type = Column(String(60), nullable=False)
    title = Column(String(150), nullable=False)
    body = Column(Text, nullable=False)
    link = Column(String(2083))
    read_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class EmailLog(Base):
    __tablename__ = "email_log"

    id = Column(Integer, primary_key=True)
    event_id = Column(String(26), nullable=False, unique=True)
    recipient = Column(String(254), nullable=False)
    template = Column(String(60), nullable=False)
    priority = Column(Integer, nullable=False)
    attempt = Column(Integer, nullable=False, default=0)
    last_response = Column(Text)
    next_try_at = Column(DateTime(timezone=True))
    status = Column(String(8), nullable=False)
    sent_at = Column(DateTime(timezone=True))
    event_payload = Column(JSONB)

    @property
    def can_retry(self):
        return self.status == "failed" and self.event_payload is not None


class AuditLog(Base):
    __tablename__ = "audit_log"

    id = Column(Integer, primary_key=True)
    event_id = Column(String(26), nullable=False, unique=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False, index=True)
    actor_id = Column(Integer, ForeignKey("employees.id"), nullable=False)
    event_type = Column(String(60), nullable=False)
    target = Column(String(150), nullable=False)
    details = Column(JSONB, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

