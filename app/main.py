from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles

from app.routes import admin, analysis, favorites, live, pages, search, streamer, video, watchlist
from app.scheduler import start_scheduler, stop_scheduler
from app.templating import BASE_DIR


@asynccontextmanager
async def lifespan(app: FastAPI):
    start_scheduler()
    yield
    stop_scheduler()


app = FastAPI(title="ANONYMIRR", lifespan=lifespan)


@app.middleware("http")
async def add_referrer_policy(request: Request, call_next):
    response = await call_next(request)
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

app.include_router(admin.router)
app.include_router(analysis.router)
app.include_router(favorites.router)
app.include_router(pages.router)
app.include_router(search.router)
app.include_router(live.router)
app.include_router(watchlist.router)
app.include_router(streamer.router)
app.include_router(video.router)
