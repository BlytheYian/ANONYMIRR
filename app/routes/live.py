from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.db import get_db
from app.serializers import build_live_streamers
from app.templating import templates

router = APIRouter()


@router.get("/live")
async def live(request: Request, streamer: str | None = None, db: Session = Depends(get_db)):
    live_streamers = build_live_streamers(db)
    return templates.TemplateResponse(
        "live.html",
        {
            "request": request,
            "live_streamers": live_streamers,
            "selected_streamer": streamer,
        },
    )
