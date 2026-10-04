from urllib.parse import quote

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session, joinedload

from app.db import get_db
from app.models import Creator, Group
from app.serializers import augment_with_live_platform, build_watchlist_people, serialize_person
from app.templating import templates

router = APIRouter()


@router.get("/watchlist")
async def watchlist(request: Request, db: Session = Depends(get_db)):
    groups_db = db.query(Group).order_by(Group.name).all()
    groups = [
        {"name": g.name, "pic": g.pic, "members": build_watchlist_people(db, g.name)}
        for g in groups_db
    ]
    ungrouped = (
        db.query(Creator)
        .filter(Creator.group_id.is_(None))
        .options(joinedload(Creator.watch_targets))
        .all()
    )
    if ungrouped:
        groups.append(
            {"name": "未分組", "pic": None, "members": augment_with_live_platform([serialize_person(c) for c in ungrouped])}
        )
    return templates.TemplateResponse(
        "watchlist_groups.html", {"request": request, "groups": groups}
    )


@router.get("/watchlist/{group_name}")
async def watchlist_group(request: Request, group_name: str, db: Session = Depends(get_db)):
    if group_name == "未分組":
        people = augment_with_live_platform([
            serialize_person(c)
            for c in db.query(Creator)
            .filter(Creator.group_id.is_(None))
            .options(joinedload(Creator.watch_targets))
            .all()
        ])
        page_background_url = None
    else:
        people = build_watchlist_people(db, group_name)
        group = db.query(Group).filter(Group.name == group_name).first()
        page_background_url = group.pic if group else None
    return templates.TemplateResponse(
        "overview.html",
        {"request": request, "people": people, "group_name": group_name, "page_background_url": page_background_url},
    )


@router.get("/watchlist/groups/new-form")
async def group_new_form(request: Request):
    return templates.TemplateResponse("_group_new_modal.html", {"request": request})


@router.post("/watchlist/groups")
async def create_group(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    name = form.get("name", "").strip()
    pic = form.get("pic", "").strip() or None
    if name and not db.query(Group).filter(Group.name == name).first():
        db.add(Group(name=name, pic=pic))
        db.commit()
    return Response(status_code=204, headers={"HX-Redirect": "/watchlist"})


@router.get("/watchlist/groups/{group_name}/edit-form")
async def group_edit_form(request: Request, group_name: str, db: Session = Depends(get_db)):
    group = db.query(Group).filter(Group.name == group_name).first()
    if group is None:
        return Response(status_code=204)
    return templates.TemplateResponse("_group_edit_modal.html", {"request": request, "group": group})


@router.post("/watchlist/groups/{group_name}/edit")
async def group_edit_submit(request: Request, group_name: str, db: Session = Depends(get_db)):
    group = db.query(Group).filter(Group.name == group_name).first()
    if group is None:
        return Response(status_code=204, headers={"HX-Redirect": "/watchlist"})

    form = await request.form()
    new_name = form.get("name", "").strip()
    pic = form.get("pic", "").strip() or None

    if new_name and (new_name == group.name or not db.query(Group).filter(Group.name == new_name).first()):
        group.name = new_name
    group.pic = pic
    db.commit()

    return Response(status_code=204, headers={"HX-Redirect": f"/watchlist/{quote(group.name)}"})


@router.post("/watchlist/groups/{group_name}/delete")
async def group_delete(group_name: str, db: Session = Depends(get_db)):
    group = db.query(Group).filter(Group.name == group_name).first()
    if group is not None:
        db.delete(group)
        db.commit()
    return Response(status_code=204)
