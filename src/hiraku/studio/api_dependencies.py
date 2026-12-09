"""Shared database and local identity dependencies for Studio routes."""

from __future__ import annotations

from collections.abc import Generator

from fastapi import Depends, HTTPException, Request
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from .database import Membership, User


def get_db(request: Request) -> Generator[Session, None, None]:
    with request.app.state.sessions() as db:
        yield db


def ensure_local_user(db: Session) -> User:
    user = db.get(User, "local-user")
    if user is None:
        db.execute(
            insert(User)
            .values(
                id="local-user",
                issuer="local",
                subject="local",
                email="local@hiraku",
                name="Local researcher",
            )
            .on_conflict_do_nothing(index_elements=[User.id])
        )
        db.commit()
        user = db.get(User, "local-user")
    return user


def current_user(db: Session = Depends(get_db)) -> User:
    return ensure_local_user(db)


def require_member(
    project_id: str,
    db: Session,
    user: User,
    roles: set[str] | None = None,
) -> Membership:
    membership = db.get(Membership, (project_id, user.id))
    if membership is None or (roles is not None and membership.role not in roles):
        raise HTTPException(status_code=403, detail="Project access denied")
    return membership
