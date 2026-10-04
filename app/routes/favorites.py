from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from sqlalchemy.orm import Session, selectinload

from app.db import get_db
from app.models import ContentItem, Favorite, FavoriteFolder, WatchTarget
from app.serializers import serialize_content_item
from app.templating import templates

router = APIRouter()


def _render_popup(request: Request, content_item_id: int, db: Session):
    folders = db.query(FavoriteFolder).order_by(FavoriteFolder.created_at).all()
    checked_folder_ids = {
        row[0]
        for row in db.query(Favorite.folder_id).filter(Favorite.content_item_id == content_item_id).all()
    }
    return templates.TemplateResponse(
        "_favorite_popup.html",
        {
            "request": request,
            "folders": folders,
            "checked_folder_ids": checked_folder_ids,
            "content_item_id": content_item_id,
        },
    )


@router.get("/favorites/popup/{content_item_id}")
async def favorites_popup(request: Request, content_item_id: int, db: Session = Depends(get_db)):
    return _render_popup(request, content_item_id, db)


@router.post("/favorites/toggle")
async def favorites_toggle(
    request: Request,
    content_item_id: int = Form(...),
    folder_id: int = Form(...),
    db: Session = Depends(get_db),
):
    existing = (
        db.query(Favorite)
        .filter(Favorite.content_item_id == content_item_id, Favorite.folder_id == folder_id)
        .first()
    )
    if existing:
        db.delete(existing)
    else:
        db.add(Favorite(content_item_id=content_item_id, folder_id=folder_id))
    db.commit()
    return _render_popup(request, content_item_id, db)


@router.post("/favorites/folders")
async def create_favorite_folder(
    request: Request,
    name: str = Form(...),
    content_item_id: int | None = Form(None),
    db: Session = Depends(get_db),
):
    name = name.strip()
    if not name:
        if content_item_id is not None:
            return _render_popup(request, content_item_id, db)
        return Response(status_code=204)

    folder = FavoriteFolder(name=name)
    db.add(folder)
    db.flush()
    if content_item_id is not None:
        db.add(Favorite(content_item_id=content_item_id, folder_id=folder.id))
    db.commit()

    if content_item_id is not None:
        return _render_popup(request, content_item_id, db)
    return Response(status_code=204, headers={"HX-Redirect": f"/favorites/{folder.id}"})


def _render_folder(request: Request, folder_id: int | None, db: Session):
    folders = db.query(FavoriteFolder).order_by(FavoriteFolder.created_at).all()
    folder = next((f for f in folders if f.id == folder_id), None) if folder_id is not None else None

    items = []
    if folder is not None:
        content_items = (
            db.query(ContentItem)
            .join(Favorite, Favorite.content_item_id == ContentItem.id)
            .filter(Favorite.folder_id == folder.id)
            .options(selectinload(ContentItem.watch_target).selectinload(WatchTarget.creator))
            .order_by(Favorite.created_at.desc())
            .all()
        )
        items = [serialize_content_item(item) for item in content_items]

    return templates.TemplateResponse(
        "favorites.html",
        {
            "request": request,
            "folders": folders,
            "folder_id": folder.id if folder else None,
            "folder_name": folder.name if folder else None,
            "items": items,
        },
    )


@router.get("/favorites")
async def favorites_index(request: Request, db: Session = Depends(get_db)):
    first_folder = db.query(FavoriteFolder).order_by(FavoriteFolder.created_at).first()
    return _render_folder(request, first_folder.id if first_folder else None, db)


@router.get("/favorites/{folder_id}")
async def favorites_folder(request: Request, folder_id: int, db: Session = Depends(get_db)):
    folder_exists = db.query(FavoriteFolder).filter(FavoriteFolder.id == folder_id).first()
    if folder_exists is None:
        raise HTTPException(status_code=404, detail="folder not found")
    return _render_folder(request, folder_id, db)
