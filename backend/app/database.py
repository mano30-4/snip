from fastapi import HTTPException, status
from psycopg2.errors import UniqueViolation
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Query, Session, declarative_base, sessionmaker


SQLALCHEMY_DATABASE_URL = 'postgresql+psycopg2://manohargajula:@localhost:5432/snip'

engine = create_engine(SQLALCHEMY_DATABASE_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def first_or_404(query: Query, detail: str):
    record = query.first()
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)
    return record


def commit_or_conflict(db: Session, detail: str, *, duplicate_detail: str | None = None):
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        if duplicate_detail is not None and isinstance(error.orig, UniqueViolation):
            detail = duplicate_detail
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)
