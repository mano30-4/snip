from io import BytesIO

import qrcode
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse, Response
from minio import Minio
from minio.error import MinioException, S3Error
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from urllib3.exceptions import HTTPError

from .. import models, oauth2, schemas
from ..rate_limiter import rate_limit
from ..database import get_db
from .workspace import workspaces_for_user


router = APIRouter(tags=["links"])
bucket = "images"
client = Minio(
    "localhost:9000",
    access_key="minioadmin",
    secret_key="minioadmin",
    secure=False,
)


@router.get("/s/{short_url}", status_code=status.HTTP_302_FOUND, response_class=RedirectResponse)
def redirect_link(short_url: str, db: Session = Depends(get_db), rate_check = Depends(rate_limit(300, 60))):
    link = db.query(models.Link).filter_by(short_url=short_url).with_for_update().first()
    if link is None:
        raise HTTPException(status_code=404, detail="Link not found")

    link.clicks += 1
    new_click = models.Clicks(linkshare_id=link.id,referrer_id=link.created_by,iphash="hash")
    db.add(new_click)
    original_url = link.original_url
    db.commit()
    return RedirectResponse(url=original_url, status_code=status.HTTP_302_FOUND)


def links_for_user(user: models.Employee, db: Session):
    links = db.query(models.Link).join(models.Employee, models.Link.created_by == models.Employee.id)
    if user.role == schemas.RoleName.ADMIN:
        return links.filter(models.Employee.tenant_id == user.tenant_id)
    return links.filter(models.Link.created_by == user.id)


def links_in_user_workspaces(user: models.Employee, db: Session):
    workspace_ids = workspaces_for_user(user, db).with_entities(models.Workspace.id)
    return db.query(models.Link).filter(models.Link.workspace_id.in_(workspace_ids))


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
    user: models.Employee = Depends(oauth2.get_current_user),
    db: Session = Depends(get_db),
):
    if user.role == schemas.RoleName.VIEWER:
        raise HTTPException(status_code=403, detail="Viewers cannot create links")

    workspace = workspaces_for_user(user, db).filter(models.Workspace.id == link.workspace_id).first()
    if workspace is None:
        raise HTTPException(status_code=404, detail="Workspace not found")

    new_link = models.Link(
        workspace_id=workspace.id,
        short_url=link.short_url,
        original_url=str(link.long_url),
        created_by=user.id,
    )

    try:
        db.add(new_link)
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="This short URL is already taken")

    short_url = str(request.url_for("redirect_link", short_url=new_link.short_url))
    try:
        with BytesIO() as buffer:
            qrcode.make(short_url).save(buffer, format="PNG")
            length = buffer.tell()
            buffer.seek(0)
            client.put_object(bucket, new_link.short_url, buffer, length, content_type="image/png")
    except (MinioException, HTTPError, OSError):
        db.rollback()
        raise HTTPException(status_code=503, detail="QR image storage is unavailable") from None

    db.commit()
    db.refresh(new_link)
    return new_link


@router.put("/links", response_model=schemas.LinkOut)
def update_link(
    link: schemas.LinkCreate,
    user: models.Employee = Depends(oauth2.get_current_user),
    db: Session = Depends(get_db),
):
    if user.role == schemas.RoleName.VIEWER:
        raise HTTPException(status_code=403, detail="Viewers cannot update links")

    saved_link = links_in_user_workspaces(user, db).filter(models.Link.short_url == link.short_url).first()
    if saved_link is None:
        raise HTTPException(status_code=404, detail="Link not found")
    if user.role == schemas.RoleName.MEMBER and saved_link.created_by != user.id:
        raise HTTPException(status_code=403, detail="Members can only edit links they created")

    saved_link.original_url = str(link.long_url)
    db.commit()
    db.refresh(saved_link)
    return saved_link


@router.get("/images/{filename}", response_class=Response)
def get_image(
    filename: str,
    user: models.Employee = Depends(oauth2.get_current_user),
    db: Session = Depends(get_db),
):
    link = links_in_user_workspaces(user, db).filter_by(short_url=filename).first()
    if link is None:
        raise HTTPException(status_code=404, detail="Image not found")

    try:
        response = client.get_object(bucket, filename)
        try:
            return Response(content=response.read(), media_type="image/png")
        finally:
            response.close()
            response.release_conn()
    except S3Error as error:
        if error.code == "NoSuchKey":
            raise HTTPException(status_code=404, detail="Image not found") from None
        raise HTTPException(status_code=503, detail="QR image storage is unavailable") from None
    except (MinioException, HTTPError, OSError):
        raise HTTPException(status_code=503, detail="QR image storage is unavailable") from None
