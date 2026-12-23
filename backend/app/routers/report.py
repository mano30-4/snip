from datetime import UTC, datetime

import ulid
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from minio.error import MinioException
from pika.exceptions import AMQPError
from sqlalchemy import or_
from sqlalchemy.orm import Session
from urllib3.exceptions import HTTPError

from .. import models, oauth2, schemas
from ..database import first_or_404, get_db
from ..queueing import publish_report
from .link import bucket, client
from .workspace import workspaces_for_user


router = APIRouter(tags=["reports"])


def shared_link_ids(user, db):
    return db.query(models.Linkshare.link_id).filter(
        models.Linkshare.viewer_id == user.id,
        models.Linkshare.end_date > datetime.now(UTC),
    )


def report_workspaces_for_user(user, db):
    if user.role != schemas.RoleName.VIEWER:
        return workspaces_for_user(user, db)

    memberships = db.query(models.WorkspaceMember.workspace_id).filter_by(user_id=user.id)
    shared_workspaces = db.query(models.Link.workspace_id).filter(
        models.Link.id.in_(shared_link_ids(user, db)), models.Link.trashed_at.is_(None),
    )
    return db.query(models.Workspace).filter(
        models.Workspace.tenant_id == user.tenant_id,
        or_(models.Workspace.id.in_(memberships), models.Workspace.id.in_(shared_workspaces)),
    )


def report_links_for_user(user, workspace_id, db):
    workspace = first_or_404(
        report_workspaces_for_user(user, db).filter(models.Workspace.id == workspace_id),
        "Workspace not found",
    )
    links = db.query(models.Link).filter_by(workspace_id=workspace.id, trashed_at=None)
    if user.role == schemas.RoleName.VIEWER and db.get(models.WorkspaceMember, (workspace.id, user.id)) is None:
        links = links.filter(models.Link.id.in_(shared_link_ids(user, db)))
    return links


@router.get("/reports/workspaces", response_model=list[schemas.WorkspaceOut])
def get_report_workspaces(
    user: models.Employee = Depends(oauth2.get_current_user),
    db: Session = Depends(get_db),
):
    return report_workspaces_for_user(user, db).order_by(models.Workspace.name).all()


@router.post("/reports", status_code=status.HTTP_202_ACCEPTED)
def create_report(
    data: schemas.ReportCreate,
    request: Request,
    user: models.Employee = Depends(oauth2.get_current_user),
    db: Session = Depends(get_db),
):
    workspace = first_or_404(
        report_workspaces_for_user(user, db).filter(models.Workspace.id == data.workspace_id),
        "Workspace not found",
    )
    report = models.Report(
        requested_by=user.id, workspace_id=workspace.id,
        start_date=data.start_date, end_date=data.end_date, format=data.format, status="queued",
    )
    company_id = workspace.tenant_id
    db.add(report)
    db.flush()
    report_id = report.id
    db.commit()

    event = {
        "event_id": str(ulid.new()),
        "type": "report.requested",
        "company_id": company_id,
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {
            "report_id": report_id,
            "ready_event_id": str(ulid.new()),
            "email_link": str(request.base_url).rstrip("/") + "/reports/dashboard",
        },
    }
    try:
        publish_report(event)
    except (AMQPError, OSError):
        db.query(models.Report).filter_by(id=report_id, status="queued").update({models.Report.status: "failed"})
        db.commit()
        raise HTTPException(status_code=503, detail="Report queue is unavailable")

    return {"id": report_id}


@router.get("/reports", response_model=list[schemas.ReportOut])
def get_reports(
    user: models.Employee = Depends(oauth2.get_current_user),
    db: Session = Depends(get_db),
):
    return db.query(models.Report).filter_by(requested_by=user.id).order_by(models.Report.id.desc()).all()


@router.get("/reports/{report_id}/download")
def download_report(
    report_id: int,
    user: models.Employee = Depends(oauth2.get_current_user),
    db: Session = Depends(get_db),
):
    report = first_or_404(
        db.query(models.Report).filter_by(id=report_id, requested_by=user.id),
        "Report not found",
    )
    if report.expires_at and report.expires_at <= datetime.now(UTC):
        raise HTTPException(status_code=410, detail="Report expired")
    if report.status != "ready":
        raise HTTPException(status_code=409, detail="Report is not ready")

    first_or_404(
        report_workspaces_for_user(user, db).filter(models.Workspace.id == report.workspace_id),
        "Workspace not found",
    )
    filename = f"{report.id}.{report.format}"

    try:
        obj = client.get_object(bucket, f"reports/{filename}")
        try:
            content = obj.read()
        finally:
            obj.close()
            obj.release_conn()
    except (MinioException, HTTPError, OSError):
        raise HTTPException(status_code=503, detail="Report unavailable")

    return Response(
        content=content,
        media_type="application/pdf" if report.format == "pdf" else "text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
