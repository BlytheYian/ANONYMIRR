from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db import get_db
from app.templating import templates

router = APIRouter()

PAGE_SIZE = 12


def _table_names(db: Session) -> list[str]:
    return [
        row[0]
        for row in db.execute(
            text("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")
        ).all()
    ]


def _render_admin_db(request: Request, db: Session, table_name: str | None, page: int):
    tables = _table_names(db)
    counts = {table: db.execute(text(f'SELECT COUNT(*) FROM "{table}"')).scalar() for table in tables}

    columns = rows = None
    total = total_pages = 0
    if table_name is not None:
        if table_name not in tables:
            raise HTTPException(status_code=404, detail="table not found")
        columns = [row[1] for row in db.execute(text(f'PRAGMA table_info("{table_name}")')).all()]
        total = db.execute(text(f'SELECT COUNT(*) FROM "{table_name}"')).scalar()
        total_pages = max(1, -(-total // PAGE_SIZE))
        page = min(max(1, page), total_pages)
        offset = (page - 1) * PAGE_SIZE
        raw_rows = db.execute(
            text(f'SELECT * FROM "{table_name}" LIMIT :limit OFFSET :offset'),
            {"limit": PAGE_SIZE, "offset": offset},
        ).all()
        rows = [dict(zip(columns, row)) for row in raw_rows]

    return templates.TemplateResponse(
        "admin_db.html",
        {
            "request": request,
            "tables": tables,
            "counts": counts,
            "table_name": table_name,
            "columns": columns,
            "rows": rows,
            "page": page,
            "total_pages": total_pages,
            "total": total,
        },
    )


@router.get("/admin")
async def admin_db_index(request: Request, db: Session = Depends(get_db)):
    tables = _table_names(db)
    default_table = tables[0] if tables else None
    return _render_admin_db(request, db, table_name=default_table, page=1)


@router.get("/admin/{table_name}")
async def admin_db_table(request: Request, table_name: str, page: int = 1, db: Session = Depends(get_db)):
    return _render_admin_db(request, db, table_name=table_name, page=page)
