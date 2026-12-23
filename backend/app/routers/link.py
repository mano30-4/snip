from datetime import UTC, datetime, timedelta
from io import BytesIO
from urllib.parse import urlsplit
from ..queueing import publish_click, publish_trash
import hmac
import ulid
import qrcode
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse, Response
from minio import Minio
from minio.error import MinioException, S3Error
from pika.exceptions import AMQPError
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from urllib3.exceptions import HTTPError

from .. import models, oauth2, schemas
from ..rate_limiter import rate_limit
from ..database import first_or_404, get_db
from .workspace import workspaces_for_user


router = APIRouter(tags=["links"])
bucket = "images"
client = Minio(
    "localhost:9000",
    access_key="minioadmin",
    secret_key="minioadmin",
    secure=False,
)

get_link_writer = oauth2.require_roles(
    *oauth2.WORKSPACE_ROLES,
    detail="Viewers cannot create or update links",
)


def links_for_user(user: models.Employee, db: Session):
    links = db.query(models.Link).join(models.Employee, models.Link.created_by == models.Employee.id).filter(
        models.Link.trashed_at.is_(None),
    )
    if user.role == schemas.RoleName.ADMIN:
        return links.filter(models.Employee.tenant_id == user.tenant_id)
    return links.filter(models.Link.created_by == user.id)


def links_in_user_workspaces(user: models.Employee, db: Session, *, include_trashed=False):
    workspace_ids = workspaces_for_user(user, db).with_entities(models.Workspace.id)
    links = db.query(models.Link).filter(models.Link.workspace_id.in_(workspace_ids))
    return links if include_trashed else links.filter(models.Link.trashed_at.is_(None))


def get_managed_link(link_id, user, db):
    link = first_or_404(
        links_in_user_workspaces(user, db, include_trashed=True).filter_by(id=link_id).with_for_update(),
        "Link not found",
    )
    if user.role == schemas.RoleName.MEMBER and link.created_by != user.id:
        raise HTTPException(status_code=403, detail="Members can only manage links they created")
    return link


def get_referrer(request: Request):
    try:
        referrer = urlsplit(request.headers.get("referer", ""))
        hostname = (referrer.hostname or "").removeprefix("www.").rstrip(".")
    except ValueError:
        return None
    return hostname if referrer.scheme in ("http", "https") and 0 < len(hostname) <= 255 else None


def get_ip_hash(request: Request):
    if request.client is None or not oauth2.SECRET_KEY:
        return None
    return hmac.new(
        oauth2.SECRET_KEY.encode(), f"snip-click-ip:{request.client.host}".encode(), "sha256",
    ).hexdigest()


@router.get("/s/{short_url}", status_code=status.HTTP_302_FOUND, response_class=RedirectResponse)
def redirect_link(
    short_url: str,
    request: Request,
    db: Session = Depends(get_db),
    rate_check=Depends(rate_limit(300, 60)),
):
    link = first_or_404(
        db.query(models.Link).filter_by(short_url=short_url, trashed_at=None),
        "Link not found",
    )

    workspace = db.get(models.Workspace, link.workspace_id)
    event = {
        "event_id": str(ulid.new()),
        "type": "click.recorded",
        "company_id": workspace.tenant_id,
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {
            "link_id": link.id,
            "referrer": get_referrer(request),
            "iphash": get_ip_hash(request),
        },
    }

    publish_click(event)
    return RedirectResponse(url=link.original_url, status_code=status.HTTP_302_FOUND)


@router.get("/links", response_model=list[schemas.LinkListItem])
def get_links(
    user: models.Employee = Depends(oauth2.get_current_user),
    db: Session = Depends(get_db),
):
    links = (
        links_for_user(user, db).add_columns(models.Employee.name)
        .order_by(models.Link.id.desc()).all()
    )
    return [
        {**schemas.LinkOut.model_validate(link).model_dump(), "owner_name": owner_name, "clicks": link.clicks}
        for link, owner_name in links
    ]


@router.post("/links", status_code=status.HTTP_201_CREATED, response_model=schemas.LinkOut)
def create_link(
    link: schemas.WorkspaceLinkCreate,
    request: Request,
    user: models.Employee = Depends(get_link_writer),
    db: Session = Depends(get_db),
):
    workspace = first_or_404(
        workspaces_for_user(user, db).filter(models.Workspace.id == link.workspace_id),
        "Workspace not found",
    )

    new_link = models.Link(
        workspace_id=workspace.id,
        short_url=link.short_url,
        original_url=str(link.long_url),
        created_by=user.id,
    )

    try:
        db.add(new_link)
        db.flush()
        short_url = str(request.url_for("redirect_link", short_url=new_link.short_url))
        with BytesIO() as buffer:
            qrcode.make(short_url).save(buffer, format="PNG")
            length = buffer.tell()
            buffer.seek(0)
            client.put_object(
                bucket_name=bucket,
                object_name=new_link.short_url,
                data=buffer,
                length=length,
                content_type="image/png",
            )
    except (IntegrityError, MinioException) as error:
        db.rollback()
        if isinstance(error, IntegrityError):
            raise HTTPException(status_code=409, detail="This short URL is already taken")
        raise HTTPException(status_code=503, detail="QR image storage is unavailable")

    db.commit()
    db.refresh(new_link)
    return new_link


@router.put("/links", response_model=schemas.LinkOut)
def update_link(
    link: schemas.LinkCreate,
    user: models.Employee = Depends(get_link_writer),
    db: Session = Depends(get_db),
):
    saved_link = first_or_404(
        links_in_user_workspaces(user, db).filter_by(short_url=link.short_url).with_for_update(),
        "Link not found",
    )
    if user.role == schemas.RoleName.MEMBER and saved_link.created_by != user.id:
        raise HTTPException(status_code=403, detail="Members can only edit links they created")

    new_url = str(link.long_url)
    if saved_link.original_url != new_url:
        db.add(models.LinkEdit(
            link_id=saved_link.id,
            edited_by=user.id,
            old_url=saved_link.original_url,
            new_url=new_url,
        ))
        saved_link.original_url = new_url
    db.commit()
    db.refresh(saved_link)
    return saved_link


@router.get("/links/trash", response_model=list[schemas.TrashedLinkOut])
def get_trash(
    user: models.Employee = Depends(get_link_writer),
    db: Session = Depends(get_db),
):
    links = links_in_user_workspaces(user, db, include_trashed=True).filter(models.Link.trashed_at.is_not(None))
    if user.role == schemas.RoleName.MEMBER:
        links = links.filter_by(created_by=user.id)

    rows = links.join(models.Employee, models.Link.created_by == models.Employee.id).add_columns(
        models.Employee.name,
    ).order_by(models.Link.trashed_at.desc(), models.Link.id.desc()).all()
    return [
        {**schemas.LinkOut.model_validate(link).model_dump(), "owner_name": owner_name,
         "clicks": link.clicks, "trashed_at": link.trashed_at}
        for link, owner_name in rows
    ]


@router.delete("/links/{link_id}", status_code=status.HTTP_202_ACCEPTED)
def trash_link(
    link_id: int,
    user: models.Employee = Depends(get_link_writer),
    db: Session = Depends(get_db),
):
    link = get_managed_link(link_id, user, db)
    if link.trashed_at is not None:
        return {"status": "trashed"}

    link.trashed_at = datetime.now(UTC)
    event = {
        "event_id": str(ulid.new()),
        "type": "link.trashed",
        "company_id": user.tenant_id,
        "occurred_at": link.trashed_at.isoformat(),
        "payload": {"link_id": link.id, "trashed_at": link.trashed_at.isoformat()},
    }
    try:
        publish_trash(event)
    except (AMQPError, OSError):
        db.rollback()
        raise HTTPException(status_code=503, detail="Trash queue is unavailable")

    db.commit()
    return {"status": "trashed"}


@router.post("/links/{link_id}/restore")
def restore_link(
    link_id: int,
    user: models.Employee = Depends(get_link_writer),
    db: Session = Depends(get_db),
):
    link = get_managed_link(link_id, user, db)
    link.trashed_at = None
    db.commit()
    return {"status": "restored"}


@router.get("/links/{link_id}/analytics", response_model=schemas.LinkAnalytics)
def get_link_analytics(
    link_id: int,
    user: models.Employee = Depends(oauth2.get_current_user),
    db: Session = Depends(get_db),
):
    first_or_404(links_in_user_workspaces(user, db).filter_by(id=link_id), "Link not found")

    top_source = (
        db.query(models.Clicks.referrer, func.count(models.Clicks.id))
        .filter(
            models.Clicks.link_id == link_id,
            models.Clicks.clicked_at >= datetime.now(UTC) - timedelta(days=30),
        )
        .group_by(models.Clicks.referrer)
        .order_by(func.count(models.Clicks.id).desc(), models.Clicks.referrer)
        .first()
    )
    source, clicks = top_source or (None, 0)
    return {"top_source": source or "Direct / Unknown", "top_source_clicks": clicks}


@router.get("/links/{link_id}/edit-history", response_model=list[schemas.LinkEditOut])
def get_link_edit_history(
    link_id: int,
    user: models.Employee = Depends(oauth2.get_current_user),
    db: Session = Depends(get_db),
):
    first_or_404(links_in_user_workspaces(user, db).filter_by(id=link_id), "Link not found")
    return (
        db.query(
            models.LinkEdit.id, models.LinkEdit.edited_by, models.Employee.name.label("editor_name"),
            models.LinkEdit.old_url, models.LinkEdit.new_url, models.LinkEdit.edited_at,
        )
        .join(models.Employee, models.LinkEdit.edited_by == models.Employee.id)
        .filter(models.LinkEdit.link_id == link_id)
        .order_by(models.LinkEdit.edited_at.desc(), models.LinkEdit.id.desc())
        .all()
    )


@router.get("/images/{filename}", response_class=Response)
def get_image(
    filename: str,
    user: models.Employee = Depends(oauth2.get_current_user),
    db: Session = Depends(get_db),
):
    first_or_404(
        links_in_user_workspaces(user, db).filter_by(short_url=filename),
        "Image not found",
    )

    try:
        response = client.get_object(bucket, filename)
        try:
            return Response(content=response.read(), media_type="image/png")
        finally:
            response.close()
            response.release_conn()
    except (MinioException, HTTPError, OSError) as error:
        if isinstance(error, S3Error) and error.code == "NoSuchKey":
            raise HTTPException(status_code=404, detail="Image not found")
        raise HTTPException(status_code=503, detail="QR image storage is unavailable")
