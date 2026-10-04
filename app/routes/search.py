from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.db import get_db
from app.search import search_videos
from app.templating import templates

router = APIRouter()
SEARCH_PAGE_SIZE = 18


@router.get("/search/suggestions")
async def search_suggestions(request: Request, q: str = "", db: Session = Depends(get_db)):
    query = q.strip()
    results = search_videos(db, query)[:6] if query else []
    return templates.TemplateResponse(
        "_search_suggestions.html",
        {"request": request, "query": query, "results": results},
    )


@router.get("/search")
async def search_page(request: Request, q: str = "", db: Session = Depends(get_db)):
    query = q.strip()
    all_results = search_videos(db, query) if query else []
    return templates.TemplateResponse(
        "search.html",
        {
            "request": request,
            "search_query": query,
            "results": all_results[:SEARCH_PAGE_SIZE],
            "result_count": len(all_results),
            "has_more": len(all_results) > SEARCH_PAGE_SIZE,
            "next_page": 2,
        },
    )


@router.get("/search/results")
async def search_result_page(
    request: Request,
    q: str = "",
    page: int = 2,
    db: Session = Depends(get_db),
):
    query = q.strip()
    page = max(page, 2)
    all_results = search_videos(db, query) if query else []
    offset = (page - 1) * SEARCH_PAGE_SIZE
    return templates.TemplateResponse(
        "_search_video_cards.html",
        {
            "request": request,
            "search_query": query,
            "results": all_results[offset:offset + SEARCH_PAGE_SIZE],
            "has_more": len(all_results) > offset + SEARCH_PAGE_SIZE,
            "next_page": page + 1,
        },
    )
