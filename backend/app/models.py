from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String,func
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

class Linkshare(Base):
    __tablename__ = 'linkshares'

    id = Column(Integer, primary_key=True)
    short_url = Column(String(255),nullable=False)
    viewer_id = Column(Integer, ForeignKey("employees.id"), nullable=False,index = True)

class Clicks(Base):
    __tablename__ = 'clicks'

    id = Column(Integer,primary_key = True)
    linkshare_id = Column(Integer, ForeignKey("links.id"), nullable=False,index = True)
    clicked_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    referrer_id  = Column(Integer, ForeignKey("links.created_by"), nullable=False,index = True)
    iphash = Column(String(255), nullable=False)



