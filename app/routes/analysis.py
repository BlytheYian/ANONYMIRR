from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.analysis import recent_topics
from app.db import get_db

router = APIRouter(prefix="/api/analysis")


@router.get("/topics")
def topics(days: int = Query(default=30, ge=1, le=90), db: Session = Depends(get_db)):
    return recent_topics(db, days)
