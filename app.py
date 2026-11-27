from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, Query
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import scraper

BASE_DIR = Path(__file__).resolve().parent
DOCS_DIR = BASE_DIR / "docs"

app = FastAPI(title="FinRoast Radar")


class SavePayload(BaseModel):
    item: dict[str, Any]


@app.get("/", response_class=HTMLResponse)
def index():
    return FileResponse(DOCS_DIR / "index.html")


@app.get("/manifest.json")
def manifest():
    return FileResponse(DOCS_DIR / "manifest.json")


@app.get("/icon.svg")
def icon():
    return FileResponse(DOCS_DIR / "icon.svg")


@app.get("/feed.json")
def feed_json():
    if (DOCS_DIR / "feed.json").exists():
        return FileResponse(DOCS_DIR / "feed.json")
    return scraper.run_full_scan(days=7)


@app.get("/api/feed")
def get_feed(days: int = Query(default=7, ge=1, le=90)):
    cached = scraper.get_cached_feed()
    if cached and cached.get("items"):
        return cached
    return scraper.run_full_scan(days=days)


@app.post("/api/refresh")
def refresh_feed(days: int = Query(default=7, ge=1, le=90)):
    return scraper.run_full_scan(days=days)


@app.get("/api/comments")
def get_comments(platform: str, raw_id: str, limit: int = Query(default=6, ge=1, le=10)):
    if platform == "reddit":
        cmts = scraper.fetch_reddit_comments(raw_id, limit=limit)
        return {"comments": cmts, "meta": {}}
    if platform == "youtube":
        res = scraper.fetch_youtube_comments(raw_id, limit=limit)
        return {"comments": res.get("comments", []), "meta": res.get("meta", {})}
    return {"comments": [], "meta": {}}


@app.get("/api/search")
def custom_search(q: str = Query(min_length=2), days: int = Query(default=30, ge=1, le=365)):
    items = scraper.run_custom_search(q, days=days)
    return {"query": q, "count": len(items), "items": items}


@app.get("/api/saved")
def list_saved():
    return {"items": scraper.get_saved_items()}


@app.post("/api/saved")
def add_saved(payload: SavePayload):
    saved = scraper.save_item(payload.item)
    return {"items": saved}


@app.delete("/api/saved/{item_id}")
def remove_saved(item_id: str):
    saved = scraper.delete_saved_item(item_id)
    return {"items": saved}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8765, log_level="info")
