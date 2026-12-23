import time

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import OperationalError
from starlette.middleware.sessions import SessionMiddleware

from . import frontend, oauth2
from .database import engine
from .routers import auth, email, link, notification, report, user, workspace



while True:
    try:
        with engine.connect():
            pass
        print("Database connection was successful !!!")
        break
    except OperationalError as error:
        print("connecting to database failed")
        print("Error:", error)
        time.sleep(2)


app = FastAPI(title="Snip")
app.add_middleware(
    SessionMiddleware,
    secret_key=oauth2.SECRET_KEY,
    session_cookie="snip_google",
    max_age=600,
    https_only=auth.GOOGLE_REDIRECT_URI.startswith("https://"),
)

app.include_router(workspace.router)
app.include_router(auth.router)
app.include_router(user.router)
app.include_router(link.router)
app.include_router(report.router)
app.include_router(notification.router)
app.include_router(email.router)
app.include_router(frontend.router)
app.mount("/assets", StaticFiles(directory=frontend.FRONTEND_DIR / "assets"), name="assets")

