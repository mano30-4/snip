from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse


FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"
router = APIRouter(include_in_schema=False)


@router.get("/")
@router.get("/sign-in")
@router.get("/admin/sign-in")
@router.get("/setup")
@router.get("/set-password")
@router.get("/reset-password", name="reset_password_page")
@router.get("/home")
@router.get("/account")
@router.get("/workspaces/dashboard")
@router.get("/links/dashboard")
@router.get("/people")
@router.get("/shared-links/dashboard")
@router.get("/admin")
@router.get("/admin/links")
@router.get("/admin/workspaces")
@router.get("/admin/email-log")
@router.get("/reports/dashboard")
@router.get("/notifications/dashboard")
@router.get("/trash")
@router.get("/team/add-user")
def frontend_page():
    return FileResponse(FRONTEND_DIR / "index.html", headers={"Cache-Control": "no-store"})
