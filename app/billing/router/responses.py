"""Dependencies and error responses shared by the billing routes."""

from typing import Annotated, Any

from fastapi import Depends, status
from sqlalchemy.orm import Session

from app.auth.service import CurrentUser, get_current_user
from app.core.db import get_db

# Signing in also sets the account on the session, so row-level security shows only its rows.
SignedIn = Annotated[CurrentUser, Depends(get_current_user)]
Db = Annotated[Session, Depends(get_db)]

NOT_SIGNED_IN: dict[int | str, dict[str, Any]] = {
    status.HTTP_401_UNAUTHORIZED: {"description": "Not signed in."}
}
