# app.py
import os
import json
import uuid
import time
import zlib
import logging
import random
import shutil
import asyncio
import concurrent.futures
from datetime import datetime
from typing import Dict, Optional

import yt_dlp
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Query, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse, Response
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager

# ----------------------------
# Logging & App setup
# ----------------------------
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("uvicorn.error")

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    asyncio.create_task(cleanup_inactive_sessions())
    yield
    # Shutdown would go here

app = FastAPI(title="JamSync", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ----------------------------
# Routes
# ----------------------------
@app.get("/ads.txt")
async def serve_ads():
    return FileResponse("ads.txt", media_type="text/plain")

# ----------------------------
# Config / State
# ----------------------------
APP_VERSION = "3.2.3"
SYNC_THROTTLE_SEC = 1.0  # position sync interval; play/pause always immediate
active_jams: Dict[str, Dict] = {}  # in-memory jam sessions
_api_cache: Dict[str, tuple] = {}  # key -> (expires_at, payload)
CACHE_TTL_SEC = 600
SEARCH_TIMEOUT_SEC = 12.0
_ytdl_executor = concurrent.futures.ThreadPoolExecutor(max_workers=3, thread_name_prefix="ytdl")

# Improved YouTube DL options for better audio stability
def _node_runtime_path() -> Optional[str]:
    return os.environ.get("NODE_PATH") or shutil.which("node") or "/exec-daemon/node"

def _base_ydl_opts(flat: bool = False) -> dict:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": True,
        "noplaylist": True,
    }
    node = _node_runtime_path()
    if node:
        opts["js_runtimes"] = {"node": {"path": node}}
    if flat:
        opts.update({
            "extract_flat": "in_playlist",
            "skip_download": True,
            "default_search": "ytsearch",
        })
    return opts

LANGUAGE_DISCOVERY = {
    "te": ("Telugu", ["telugu song lyrics", "telugu lyrical video", "telugu songs with lyrics"]),
    "hi": ("Hindi", ["hindi songs latest", "bollywood songs", "hindi romantic songs"]),
    "ta": ("Tamil", ["tamil songs latest", "tamil hit songs", "kollywood songs"]),
    "kn": ("Kannada", ["kannada songs latest", "kannada hit songs"]),
    "ml": ("Malayalam", ["malayalam songs latest", "malayalam hit songs"]),
    "en": ("English", ["english pop hits", "top english songs", "english music"]),
    "es": ("Spanish", ["canciones populares", "musica latina hits"]),
    "fr": ("French", ["chansons françaises", "french pop hits"]),
    "de": ("German", ["deutsche hits", "german pop songs"]),
    "ja": ("Japanese", ["jpop hits", "japanese songs"]),
    "ko": ("Korean", ["kpop hits", "korean songs"]),
    "ar": ("Arabic", ["arabic songs hits", "arabic music"]),
}

TRENDING_QUERIES = {
    "te": ("Telugu Trending", ["telugu song lyrics", "telugu lyrical songs", "telugu love song lyrics"]),
    "hi": ("Hindi Trending", ["hindi trending songs", "bollywood trending", "hindi viral songs"]),
    "ta": ("Tamil Trending", ["tamil trending songs", "tamil viral hits"]),
    "kn": ("Kannada Trending", ["kannada trending songs"]),
    "ml": ("Malayalam Trending", ["malayalam trending songs"]),
    "en": ("Global Trending", ["trending music", "top hits today", "viral songs"]),
    "es": ("Spanish Trending", ["canciones tendencia", "musica viral"]),
    "fr": ("French Trending", ["tendances musique française"]),
    "de": ("German Trending", ["deutsche charts aktuell"]),
    "ja": ("Japan Trending", ["japan trending music"]),
    "ko": ("Korea Trending", ["kpop trending"]),
    "ar": ("Arabic Trending", ["arabic trending songs"]),
}

SKIP_TITLE_KEYWORDS = ("non-stop", "nonstop", "back to back", "hours mix", "hour mix", "8d audio")
EMBED_BLOCK_HINTS = (
    "vevo", "t-series", "aditya music", "lahari music", "sony music", "zee music",
    "tips telugu", "gold telugu", "saregama", "wynk music", "times music", "- topic",
)

def is_embed_friendly(entry: dict) -> bool:
    uploader = (entry.get("uploader") or entry.get("channel") or "").lower()
    title = (entry.get("title") or "").lower()
    blob = f"{uploader} {title}"
    if any(h in blob for h in EMBED_BLOCK_HINTS):
        return False
    if entry.get("is_live"):
        return False
    if "official music video" in title and "lyric" not in title:
        return False
    return True

def cache_get(key: str):
    item = _api_cache.get(key)
    if not item:
        return None
    expires_at, payload = item
    if time.time() > expires_at:
        _api_cache.pop(key, None)
        return None
    return payload

def cache_set(key: str, payload: dict):
    _api_cache[key] = (time.time() + CACHE_TTL_SEC, payload)

YDL_OPTS = _base_ydl_opts(flat=True)

# ----------------------------
# Utilities
# ----------------------------
def extract_video_id(value: str) -> Optional[str]:
    """Extract a YouTube video id from a URL or bare id string."""
    if not value:
        return None
    value = value.strip()
    if len(value) == 11 and all(c.isalnum() or c in "-_" for c in value):
        return value
    try:
        from urllib.parse import parse_qs, urlparse
        parsed = urlparse(value)
        host = (parsed.hostname or "").lower().replace("www.", "")
        if host in ("youtube.com", "m.youtube.com", "music.youtube.com"):
            vid = parse_qs(parsed.query).get("v", [None])[0]
            return vid if vid else None
        if host == "youtu.be" and parsed.path:
            return parsed.path.lstrip("/").split("/")[0] or None
    except Exception:
        return None
    return None

async def send_compressed(ws: WebSocket, data: dict):
    """Send compressed JSON (clients use pako to decompress)."""
    try:
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        compressed = zlib.compress(payload)
        await ws.send_bytes(compressed)
    except Exception:
        logger.debug("send_compressed failed", exc_info=True)

def validate_username(name: str) -> bool:
    if not name or len(name) < 3 or len(name) > 20:
        return False
    return all(c.isalnum() or c in (" ", "-", "_") for c in name)

def validate_message(msg: str) -> bool:
    if not msg or len(msg.strip()) == 0:
        return False
    return len(msg) <= 500

def normalize_language(lang: Optional[str]) -> str:
    code = (lang or "en").strip().lower().split("-")[0]
    return code if code in LANGUAGE_DISCOVERY else "en"

def youtube_thumbnail(video_id: str, small: bool = False) -> str:
    size = "mqdefault" if small else "hqdefault"
    return f"https://i.ytimg.com/vi/{video_id}/{size}.jpg"

def _fallback_song(video_id: str, title: str, artist: str = "YouTube") -> dict:
    return {
        "id": video_id,
        "video_id": video_id,
        "title": title,
        "duration": 0,
        "thumbnail": youtube_thumbnail(video_id, small=True),
        "artist": artist,
        "source": "youtube",
    }

# Last-resort IDs (widely embeddable). Prefer lyric search results when online.
FALLBACK_PLAYLISTS: Dict[str, list] = {
    "te": [
        _fallback_song("9bZkp7q19f0", "Gangnam Style", "PSY"),
        _fallback_song("dQw4w9WgXcQ", "Never Gonna Give You Up", "Rick Astley"),
    ],
    "en": [
        _fallback_song("9bZkp7q19f0", "Gangnam Style", "PSY"),
        _fallback_song("dQw4w9WgXcQ", "Never Gonna Give You Up", "Rick Astley"),
    ],
}

def format_youtube_entry(entry: dict, strict: bool = True) -> Optional[dict]:
    if not entry or not entry.get("id"):
        return None
    video_id = entry["id"]
    title = entry.get("title") or "Unknown Title"
    lower_title = title.lower()
    duration = entry.get("duration") or 0
    if strict:
        if any(k in lower_title for k in SKIP_TITLE_KEYWORDS):
            return None
        if not is_embed_friendly(entry):
            return None
        if duration and (duration < 30 or duration > 1800):
            return None
    return {
        "id": video_id,
        "video_id": video_id,
        "title": title,
        "duration": duration,
        "thumbnail": entry.get("thumbnail") or youtube_thumbnail(video_id),
        "artist": entry.get("uploader") or entry.get("channel") or entry.get("artist") or "YouTube",
        "source": "youtube",
    }

def song_from_video_id(video_id: str, title: str = "YouTube Track", artist: str = "YouTube") -> dict:
    return {
        "id": video_id,
        "video_id": video_id,
        "title": title,
        "duration": 0,
        "thumbnail": youtube_thumbnail(video_id),
        "artist": artist,
        "source": "youtube",
    }

def search_youtube_entries(query: str, count: int = 15) -> list:
    ydl_opts = _base_ydl_opts(flat=True)
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(f"ytsearch{count}:{query}", download=False)
    entries = []
    for entry in info.get("entries") or []:
        formatted = format_youtube_entry(entry, strict=True)
        if formatted:
            entries.append(formatted)
    if not entries:
        for entry in info.get("entries") or []:
            formatted = format_youtube_entry(entry, strict=False)
            if formatted:
                entries.append(formatted)
    return entries

async def search_youtube_entries_async(query: str, count: int = 15) -> list:
    loop = asyncio.get_running_loop()
    try:
        return await asyncio.wait_for(
            loop.run_in_executor(_ytdl_executor, search_youtube_entries, query, count),
            timeout=SEARCH_TIMEOUT_SEC,
        )
    except asyncio.TimeoutError:
        logger.warning("YouTube search timed out for query=%s", query)
        return []
    except Exception:
        logger.exception("YouTube search failed for query=%s", query)
        return []

def fallback_results(lang: str, limit: int) -> list:
    code = lang if lang in FALLBACK_PLAYLISTS else "te"
    return list(FALLBACK_PLAYLISTS[code][:limit])

async def fallback_results_async(lang: str, limit: int) -> list:
    lyric_queries = {
        "te": ["telugu song lyrics", "telugu lyrical video", "telugu songs with lyrics"],
        "hi": ["hindi song lyrics", "bollywood song lyrics"],
        "en": ["song lyrics", "lyrical video"],
    }
    code = lang if lang in lyric_queries else "te"
    for query in lyric_queries.get(code, lyric_queries["te"]):
        entries = await search_youtube_entries_async(query, count=15)
        friendly = [e for e in entries if is_embed_friendly(e)]
        if friendly:
            random.shuffle(friendly)
            return friendly[:limit]
    return fallback_results(code, limit)

# ----------------------------
# Routes (continued)
# ----------------------------
@app.get("/health")
async def health():
    return JSONResponse({
        "status": "ok",
        "version": APP_VERSION,
        "playback": "youtube-iframe",
        "low_bandwidth": True,
        "active_jams": len(active_jams),
        "service": "JamSync",
    })

@app.get("/version")
async def version():
    return JSONResponse({"version": APP_VERSION, "playback": "youtube-iframe", "low_bandwidth": True})

# ----------------------------
# Routes (continued)
# ----------------------------
@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return Response(status_code=204)

@app.get("/", response_class=HTMLResponse)
async def index():
    return HTMLResponse(
        content=frontend_html,
        status_code=200,
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "X-JamSync-Version": APP_VERSION,
        },
    )

@app.get("/get-jam-playlist/{jam_id}")
async def get_jam_playlist(jam_id: str):
    jam = active_jams.get(jam_id)
    if not jam:
        return JSONResponse({"error": "Jam not found"}, status_code=404)
    return JSONResponse({
        "current_song": jam.get("current_song"),
        "playlist": jam.get("playlist", []),
        "is_playing": jam.get("is_playing", False),
        "position": jam.get("position", 0.0),
        "volume": jam.get("volume", 1.0),
        "host": {"name": jam.get("host", {}).get("name")},
        "guests": [{"name": g["name"], "join_time": g["join_time"]} for g in jam.get("guests", [])],
        "created_at": jam.get("created_at")
    })

@app.get("/create-jam")
async def create_jam(name: str = Query("Host", min_length=1, max_length=20)):
    if not validate_username(name):
        return JSONResponse({"error": "Invalid username"}, status_code=400)
    jam_id = str(uuid.uuid4())[:8]
    active_jams[jam_id] = {
        "host": {"ws": None, "name": name},
        "guests": [],
        "current_song": None,
        "playlist": [],
        "is_playing": False,
        "position": 0.0,
        "volume": 1.0,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "last_update_time": 0.0,
        "last_heartbeat": time.time()
    }
    return {"jam_id": jam_id, "host_name": name, "created_at": active_jams[jam_id]["created_at"]}

@app.get("/youtube/search")
async def youtube_search(query: str = Query(..., min_length=1)):
    """Search YouTube for individual songs (metadata only)."""
    try:
        results = await search_youtube_entries_async(query, count=10)
        return JSONResponse({"results": results})
    except Exception:
        logger.exception("YouTube search error")
        return JSONResponse({"error": "Search failed", "results": []}, status_code=200)

async def collect_language_results(lang_map: dict, code: str, limit: int) -> tuple:
    if code not in lang_map:
        code = "en"
    label, queries = lang_map[code]
    random.shuffle(queries)
    collected = []
    seen = set()
    for query in queries:
        entries = await search_youtube_entries_async(query, count=12)
        for entry in entries:
            if entry["id"] in seen:
                continue
            seen.add(entry["id"])
            collected.append(entry)
            if len(collected) >= limit * 2:
                break
        if len(collected) >= limit * 2:
            break
    if not collected:
        fb_code = code if code in FALLBACK_PLAYLISTS else "te"
        return f"{label} (quick play)", await fallback_results_async(fb_code, limit)
    random.shuffle(collected)
    return label, collected[:limit]

@app.get("/youtube/trending")
async def youtube_trending(
    lang: str = Query("en", min_length=2, max_length=5),
    limit: int = Query(12, ge=4, le=20),
):
    """Trending songs by language — shown on app startup."""
    code = normalize_language(lang)
    cache_key = f"trending:{code}:{limit}"
    cached = cache_get(cache_key)
    if cached:
        return JSONResponse(cached)
    try:
        if code not in TRENDING_QUERIES:
            code = "en"
        label, results = await collect_language_results(TRENDING_QUERIES, code, limit)
        if not results:
            results = await fallback_results_async(code if code in FALLBACK_PLAYLISTS else "te", limit)
            label = "Telugu Quick Play" if code == "te" else label
        payload = {"language": code, "language_label": label, "results": results, "cached": False}
        if results:
            cache_set(cache_key, payload)
        return JSONResponse(payload)
    except Exception:
        logger.exception("YouTube trending error")
        if cached:
            return JSONResponse(cached)
        fb = await fallback_results_async(code if code in FALLBACK_PLAYLISTS else "te", limit)
        return JSONResponse({
            "language": code,
            "language_label": "Quick Play (low connection)",
            "results": fb,
            "cached": False,
        })

@app.get("/youtube/discover")
async def youtube_discover(
    lang: str = Query("en", min_length=2, max_length=5),
    limit: int = Query(10, ge=3, le=20),
):
    """Discover songs for a language — used by Random Play."""
    try:
        code = normalize_language(lang)
        label, results = await collect_language_results(LANGUAGE_DISCOVERY, code, limit)
        if not results:
            results = await fallback_results_async(code if code in FALLBACK_PLAYLISTS else "te", limit)
        return JSONResponse({
            "language": code,
            "language_label": label,
            "results": results,
        })
    except Exception:
        logger.exception("YouTube discover error")
        code = normalize_language(lang)
        return JSONResponse({
            "language": code,
            "language_label": "Quick Play",
            "results": await fallback_results_async(code if code in FALLBACK_PLAYLISTS else "te", limit),
        })

@app.get("/youtube/meta/{video_id}")
async def youtube_meta(video_id: str):
    """Lightweight metadata for a video id (no stream extraction)."""
    vid = extract_video_id(video_id)
    if not vid:
        raise HTTPException(status_code=400, detail="Invalid video id")
    fallback = song_from_video_id(vid)
    try:
        ydl_opts = _base_ydl_opts(flat=True)
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(f"https://www.youtube.com/watch?v={vid}", download=False)
        if info:
            formatted = format_youtube_entry(info, strict=False) or fallback
            return JSONResponse({
                "video_id": vid,
                "id": vid,
                "title": formatted["title"],
                "duration": formatted.get("duration", 0),
                "thumbnail": formatted.get("thumbnail") or youtube_thumbnail(vid),
                "artist": formatted.get("artist", "YouTube"),
                "source": "youtube",
            })
    except Exception:
        logger.exception("YouTube meta error for %s", vid)
    return JSONResponse({
        "video_id": vid,
        "id": vid,
        "title": fallback["title"],
        "duration": 0,
        "thumbnail": youtube_thumbnail(vid),
        "artist": "YouTube",
        "source": "youtube",
    })

# ----------------------------
# WebSocket & Jam endpoints
# ----------------------------
@app.websocket("/ws/simple-test")
async def simple_test(websocket: WebSocket):
    await websocket.accept()
    await websocket.send_json({"status": "connected"})
    await websocket.close()

@app.websocket("/ws/jam/{jam_id}")
async def websocket_jam_endpoint(websocket: WebSocket, jam_id: str):
    await websocket.accept()
    params = dict(websocket.query_params)
    username = params.get("username", "Guest")
    if not validate_username(username):
        await websocket.close(code=1008, reason="Invalid username")
        return
    if jam_id not in active_jams:
        await websocket.close(code=1008, reason="Jam session not found")
        return

    jam = active_jams[jam_id]
    is_host = False

    try:
        # assign host if absent, else guest
        if jam["host"]["ws"] is None:
            jam["host"]["ws"] = websocket
            jam["host"]["name"] = username
            is_host = True
            logger.info(f"Host connected: {username} to jam {jam_id}")
        else:
            all_names = [g["name"] for g in jam["guests"]] + [jam["host"]["name"]]
            if username in all_names:
                await websocket.close(code=1008, reason="Username already taken")
                return
            guest = {"ws": websocket, "name": username, "join_time": datetime.now().strftime("%H:%M:%S"), "last_heartbeat": time.time()}
            jam["guests"].append(guest)
            logger.info(f"Guest connected: {username} to jam {jam_id}")

        jam["last_heartbeat"] = time.time()

        # Always send initial sync with playlist and current song
        await send_compressed(websocket, {
            "type": "initial_sync",
            "current_song": jam.get("current_song"),
            "playlist": jam.get("playlist", []),
            "is_playing": jam.get("is_playing", False),
            "position": jam.get("position", 0.0),
            "volume": jam.get("volume", 1.0),
            "host": {"name": jam.get("host", {}).get("name")},
            "guests": [{"name": g["name"], "join_time": g["join_time"]} for g in jam.get("guests", [])],
            "session_created": jam.get("created_at"),
            "you_are_host": is_host
        })

        await broadcast_participants_update(jam_id)

        while True:
            try:
                text = await asyncio.wait_for(websocket.receive_text(), timeout=30)
            except asyncio.TimeoutError:
                try:
                    await websocket.send_json({"type": "heartbeat"})
                except Exception:
                    raise WebSocketDisconnect()
                continue

            try:
                data = json.loads(text)
            except Exception:
                continue

            jam["last_heartbeat"] = time.time()
            if not is_host:
                for g in jam["guests"]:
                    if g["ws"] == websocket:
                        g["last_heartbeat"] = time.time()
                        break

            typ = data.get("type")
            actor = username

            # --- collaborative control: everyone can drive playback ---
            if typ == "player_state_update":
                nowt = time.time()
                new_playing = data.get("is_playing", jam["is_playing"])
                new_position = float(data.get("position", jam["position"] or 0.0))
                state_changed = new_playing != jam.get("is_playing")
                if not state_changed and nowt - jam.get("last_update_time", 0) < SYNC_THROTTLE_SEC:
                    continue
                jam["last_update_time"] = nowt
                jam["is_playing"] = new_playing
                jam["position"] = new_position
                if "volume" in data:
                    jam["volume"] = float(data.get("volume", jam.get("volume", 1.0)))
                await broadcast_to_all(jam_id, {
                    "type": "sync",
                    "is_playing": jam["is_playing"],
                    "position": jam["position"],
                    "actor": actor,
                    "sent_at": nowt,
                }, exclude_ws=websocket)

            elif typ == "song_change":
                jam["current_song"] = data.get("song")
                jam["is_playing"] = data.get("is_playing", True)
                jam["position"] = float(data.get("position", 0.0))
                await broadcast_to_all(jam_id, {
                    "type": "song_change",
                    "song": jam["current_song"],
                    "is_playing": jam["is_playing"],
                    "position": jam["position"],
                    "actor": actor,
                }, exclude_ws=websocket)

            elif typ == "playlist_update":
                jam["playlist"] = data.get("playlist", jam.get("playlist", []))
                if not jam.get("current_song") and jam["playlist"]:
                    jam["current_song"] = jam["playlist"][0]
                    jam["is_playing"] = False
                    jam["position"] = 0.0
                    await broadcast_to_all(jam_id, {
                        "type": "song_change",
                        "song": jam["current_song"],
                        "is_playing": False,
                        "position": 0.0,
                        "actor": actor,
                    }, exclude_ws=websocket)
                await broadcast_to_all(jam_id, {"type": "playlist_update", "playlist": jam["playlist"], "actor": actor}, exclude_ws=websocket)

            elif typ == "seek":
                jam["position"] = float(data.get("position", jam.get("position", 0.0)))
                await broadcast_to_all(jam_id, {"type": "seek", "position": jam["position"], "actor": actor}, exclude_ws=websocket)

            elif typ == "song_ended":
                if jam.get("playlist"):
                    current = jam.get("current_song")
                    current_id = (current or {}).get("id")
                    idx = next((i for i, s in enumerate(jam["playlist"]) if s.get("id") == current_id), -1)
                    if idx != -1 and len(jam["playlist"]) > 1:
                        next_song = jam["playlist"][(idx + 1) % len(jam["playlist"])]
                    elif jam["playlist"]:
                        next_song = jam["playlist"][0]
                    else:
                        next_song = None

                    if next_song:
                        jam["current_song"] = next_song
                        jam["is_playing"] = True
                        jam["position"] = 0.0
                        await broadcast_to_all(jam_id, {
                            "type": "song_change",
                            "song": jam["current_song"],
                            "is_playing": True,
                            "position": 0.0,
                            "actor": actor,
                        }, exclude_ws=websocket)
                    else:
                        jam["current_song"] = None
                        jam["is_playing"] = False
                        jam["position"] = 0.0
                        await broadcast_to_all(jam_id, {
                            "type": "song_change",
                            "song": None,
                            "is_playing": False,
                            "position": 0.0,
                            "actor": actor,
                        }, exclude_ws=websocket)
                else:
                    jam["current_song"] = None
                    jam["is_playing"] = False
                    jam["position"] = 0.0
                    await broadcast_to_all(jam_id, {
                        "type": "song_change",
                        "song": None,
                        "is_playing": False,
                        "position": 0.0,
                        "actor": actor,
                    }, exclude_ws=websocket)

            elif typ == "sync_request":
                nowt = time.time()
                await send_compressed(websocket, {
                    "type": "sync",
                    "song": jam.get("current_song"),
                    "is_playing": jam.get("is_playing", False),
                    "position": jam.get("position", 0.0),
                    "sent_at": nowt,
                })

            elif typ in ("host_init", "room_init"):
                jam["current_song"] = data.get("song")
                jam["playlist"] = data.get("playlist", jam.get("playlist", []))
                jam["is_playing"] = data.get("is_playing", False)
                jam["position"] = float(data.get("position", 0.0))
                jam["volume"] = float(data.get("volume", jam.get("volume", 1.0)))

            elif typ == "chat_message":
                msg = data.get("message", "")
                if validate_message(msg):
                    await broadcast_chat_message(jam_id, {
                        "sender": username,
                        "message": msg,
                        "timestamp": datetime.now().strftime("%H:%M")
                    })

    except WebSocketDisconnect:
        logger.info(f"WebSocket disconnected: {username} (host={is_host})")
        if jam_id in active_jams:
            jam_local = active_jams[jam_id]
            if is_host:
                logger.info(f"Host {username} left jam {jam_id}. Terminating session.")
                await broadcast_to_all(jam_id, {"type": "jam_ended", "reason": f"Host {jam_local.get('host', {}).get('name', 'Host')} left the session"})
                for g in jam_local.get("guests", []):
                    try: await g["ws"].close(code=1000, reason="Host disconnected")
                    except Exception: pass
                active_jams.pop(jam_id, None)
            else:
                jam_local["guests"] = [g for g in jam_local.get("guests", []) if g["ws"] != websocket]
                await broadcast_participants_update(jam_id)
    except Exception:
        logger.exception("Unexpected WebSocket error")
        try:
            await websocket.close(code=1011, reason="Internal server error")
        except Exception:
            pass

# ----------------------------
# Broadcast helpers
# ----------------------------
async def broadcast_to_all(jam_id: str, message: dict, exclude_ws: Optional[WebSocket] = None):
    if jam_id not in active_jams:
        return
    jam = active_jams[jam_id]
    host_ws = jam.get("host", {}).get("ws")
    if host_ws and host_ws != exclude_ws:
        try:
            await send_compressed(host_ws, message)
        except Exception:
            logger.debug(f"Failed to send to host of jam {jam_id}")

    alive_guests = []
    for guest in jam.get("guests", []):
        guest_ws = guest.get("ws")
        if guest_ws and guest_ws != exclude_ws:
            try:
                await send_compressed(guest_ws, message)
                alive_guests.append(guest)
            except Exception:
                logger.debug(f"Dropping disconnected guest from jam {jam_id}")
                continue
        else:
            alive_guests.append(guest)
    jam["guests"] = alive_guests

async def broadcast_participants_update(jam_id: str):
    if jam_id not in active_jams:
        return
    jam = active_jams[jam_id]
    update = {
        "type": "participants_update",
        "host": {"name": jam.get("host", {}).get("name")},
        "guests": [{"name": g["name"], "join_time": g["join_time"]} for g in jam.get("guests", [])]
    }
    await broadcast_to_all(jam_id, update)

async def broadcast_chat_message(jam_id: str, message: dict):
    if jam_id not in active_jams:
        return
    jam = active_jams[jam_id]
    chat = {
        "type": "chat_message",
        "sender": message["sender"],
        "message": message["message"],
        "timestamp": message["timestamp"],
        "is_host": message["sender"] == jam.get("host", {}).get("name")
    }
    await broadcast_to_all(jam_id, chat)

# ----------------------------
# Cleanup task
# ----------------------------
async def cleanup_inactive_sessions():
    while True:
        await asyncio.sleep(60)
        nowt = time.time()
        to_delete = []
        for jam_id, jam in list(active_jams.items()):
            if nowt - jam.get("last_heartbeat", 0) > 300:
                to_delete.append(jam_id)
        
        for j in to_delete:
            logger.info(f"Cleaning inactive jam {j}")
            jam_to_clean = active_jams.get(j)
            if jam_to_clean:
                await broadcast_to_all(j, {"type": "jam_ended", "reason": "Session timed out due to inactivity"})
                host_ws = jam_to_clean.get("host", {}).get("ws")
                if host_ws:
                    try: await host_ws.close(code=1000, reason="Session timeout")
                    except Exception: pass
                for g in jam_to_clean.get("guests", []):
                    try: await g["ws"].close(code=1000, reason="Session timeout")
                    except Exception: pass
            active_jams.pop(j, None)


# ----------------------------
# Frontend HTML (updated with synchronization fixes)
# ----------------------------
frontend_html = """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <meta name="google-site-verification" content="tO7b8L4nGaugCRWpX0o61nv2CyPTbYX6ILEDcQSd6DI" />
    <title>JamSync - Listen Together</title>
    <link rel="preconnect" href="https://www.youtube.com" crossorigin>
    <link rel="preconnect" href="https://www.google.com" crossorigin>
    <link rel="preconnect" href="https://i.ytimg.com" crossorigin>
    <link rel="dns-prefetch" href="https://www.youtube.com">
    <script src="https://cdnjs.cloudflare.com/ajax/libs/pako/2.1.0/pako.min.js"></script>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700&display=swap" rel="stylesheet">
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.0.0-beta3/css/all.min.css">
    <style>
        :root {
            --bg: #071525;
            --bg2: #0c2340;
            --card: #0f2d52;
            --card2: #153a66;
            --border: #1e4d82;
            --text: #e8f4ff;
            --muted: #8eb8e8;
            --accent: #2563eb;
            --accent2: #38bdf8;
            --accent-soft: #1d4ed8;
            --success: #22c55e;
            --danger: #ef4444;
            --nav-h: 64px;
            --header-h: 56px;
        }
        * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
        body {
            font-family: 'Inter', sans-serif;
            background: var(--bg);
            color: var(--text);
            margin: 0;
            min-height: 100dvh;
            overflow-x: hidden;
            -webkit-font-smoothing: antialiased;
        }
        .app-shell {
            max-width: 480px;
            margin: 0 auto;
            min-height: 100dvh;
            display: flex;
            flex-direction: column;
            padding-bottom: calc(var(--nav-h) + env(safe-area-inset-bottom));
            isolation: isolate;
        }
        .app-header {
            position: sticky;
            top: 0;
            z-index: 40;
            height: var(--header-h);
            display: flex;
            align-items: center;
            justify-content: space-between;
            padding: 0 1rem;
            background: var(--bg);
            border-bottom: 1px solid var(--border);
        }
        .app-header h1 {
            font-size: 1.125rem;
            font-weight: 700;
            margin: 0;
            color: #60a5fa;
        }
        .sync-pill {
            display: flex;
            align-items: center;
            gap: 0.35rem;
            font-size: 0.7rem;
            color: var(--muted);
            background: var(--card);
            padding: 0.25rem 0.6rem;
            border-radius: 999px;
            border: 1px solid var(--border);
        }
        .sync-dot {
            width: 8px;
            height: 8px;
            border-radius: 50%;
            background: #6b7280;
        }
        .sync-dot.live { background: var(--success); }
        .app-main { flex: 1; padding: 0.75rem; contain: layout style; }
        .tab-panel { display: none; content-visibility: hidden; }
        .tab-panel.active { display: block; content-visibility: visible; }
        .section-title {
            font-size: 1rem;
            font-weight: 600;
            margin: 0 0 0.75rem;
            display: flex;
            align-items: center;
            justify-content: space-between;
        }
        .lang-badge {
            font-size: 0.65rem;
            background: #1e40af;
            color: #bfdbfe;
            padding: 0.15rem 0.5rem;
            border-radius: 999px;
            border: 1px solid #3b82f6;
        }
        .trending-list {
            display: flex;
            flex-direction: column;
            gap: 0.5rem;
        }
        .trending-list .playlist-item .play-hint {
            color: var(--accent);
            font-size: 0.85rem;
            flex-shrink: 0;
        }
        .player-layout {
            display: flex;
            flex-direction: column;
            gap: 0.85rem;
        }
        .player-queue-section {
            background: var(--card);
            border: 1px solid var(--border);
            border-radius: 1rem;
            padding: 0.85rem;
        }
        .player-queue-section .section-title {
            margin-bottom: 0.65rem;
        }
        .queue-count-badge {
            font-size: 0.65rem;
            background: var(--accent);
            color: white;
            padding: 0.15rem 0.5rem;
            border-radius: 999px;
            margin-left: 0.35rem;
            font-weight: 600;
        }
        #player-queue-container {
            max-height: none;
            overflow-y: visible;
        }
        #tab-player.active {
            display: flex;
            flex-direction: column;
            gap: 0.85rem;
        }
        .player-card.compact-player .album-wrap {
            max-width: 150px;
            margin-bottom: 0.65rem;
        }
        .player-card {
            background: var(--card);
            border: 1px solid var(--border);
            border-radius: 1rem;
            padding: 1rem;
        }
        .album-wrap {
            width: 100%;
            max-width: 220px;
            margin: 0 auto 1rem;
            aspect-ratio: 1;
            border-radius: 1rem;
            overflow: hidden;
            box-shadow: 0 20px 40px rgba(0,0,0,0.4);
        }
        .album-wrap img { width: 100%; height: 100%; object-fit: cover; }
        .track-meta { text-align: center; margin-bottom: 1rem; }
        .track-meta h3 { font-size: 1rem; font-weight: 700; margin: 0 0 0.25rem; }
        .track-meta p { font-size: 0.8rem; color: var(--muted); margin: 0; }
        input[type="range"] {
            -webkit-appearance: none;
            appearance: none;
            width: 100%;
            height: 6px;
            background: #1e3a5f;
            border-radius: 999px;
            outline: none;
        }
        input[type="range"]::-webkit-slider-thumb {
            -webkit-appearance: none;
            width: 18px;
            height: 18px;
            background: var(--accent);
            border-radius: 50%;
            border: 2px solid white;
        }
        .progress-bar-container input[type="range"] {
            background: linear-gradient(to right, var(--accent) var(--progress, 0%), #1e3a5f var(--progress, 0%));
        }
        .controls-row {
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 1.25rem;
            margin: 1rem 0;
        }
        .ctrl-btn {
            background: none;
            border: none;
            color: var(--text);
            font-size: 1.1rem;
            padding: 0.75rem;
            min-width: 44px;
            min-height: 44px;
            border-radius: 50%;
            cursor: pointer;
        }
        .ctrl-btn.play {
            background: linear-gradient(135deg, var(--accent), var(--accent2));
            color: white;
            font-size: 1.25rem;
            width: 56px;
            height: 56px;
            box-shadow: 0 8px 24px rgba(37, 99, 235, 0.45);
        }
        .ctrl-btn.active { color: var(--accent2); }
        .action-btn {
            width: 100%;
            padding: 0.75rem;
            border: none;
            border-radius: 0.75rem;
            font-size: 0.875rem;
            font-weight: 600;
            cursor: pointer;
            min-height: 44px;
            touch-action: manipulation;
        }
        .btn-primary { background: linear-gradient(135deg, var(--accent), var(--accent2)); color: white; }
        .btn-secondary { background: var(--card2); color: var(--text); border: 1px solid var(--border); }
        .btn-danger { background: #7f1d1d; color: #fecaca; }
        .btn-row { display: flex; gap: 0.5rem; margin-top: 0.75rem; }
        .btn-row .action-btn { flex: 1; }
        .playlist-item {
            display: flex;
            align-items: center;
            gap: 0.65rem;
            padding: 0.65rem;
            background: var(--card2);
            border: 1px solid var(--border);
            border-radius: 0.75rem;
            margin-bottom: 0.5rem;
            cursor: pointer;
            touch-action: manipulation;
            transition: border-color 0.15s, background 0.15s;
        }
        .playlist-item:active { border-color: var(--accent2); }
        .playlist-item.current-song {
            border-color: var(--accent2);
            background: #1e3a8a;
        }
        .queue-index {
            width: 1.5rem;
            text-align: center;
            font-size: 0.7rem;
            color: var(--muted);
            flex-shrink: 0;
        }
        .playlist-item.current-song .queue-index { color: #bfdbfe; font-weight: 700; }
        .playlist-item img { width: 44px; height: 44px; border-radius: 0.5rem; object-fit: cover; }
        .playlist-item .meta { flex: 1; min-width: 0; }
        .playlist-item .meta p { margin: 0; font-size: 0.8rem; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .playlist-item .meta span { font-size: 0.7rem; color: var(--muted); }
        .jam-card {
            background: var(--card);
            border: 1px solid var(--border);
            border-radius: 1rem;
            padding: 1rem;
        }
        .participant-badge {
            display: inline-flex;
            align-items: center;
            background: #1e3a8a;
            color: #bfdbfe;
            padding: 0.2rem 0.5rem;
            border-radius: 999px;
            font-size: 0.7rem;
            margin: 0.15rem;
        }
        .host-badge { background: #064e3b; color: #a7f3d0; }
        .chat-container {
            max-height: 180px;
            overflow-y: auto;
            margin-top: 0.75rem;
            display: flex;
            flex-direction: column;
            gap: 0.4rem;
        }
        .chat-message {
            background: var(--card2);
            padding: 0.5rem 0.65rem;
            border-radius: 0.5rem;
            font-size: 0.8rem;
        }
        .bottom-nav {
            position: fixed;
            bottom: 0;
            left: 50%;
            transform: translateX(-50%);
            width: 100%;
            max-width: 480px;
            height: var(--nav-h);
            padding-bottom: env(safe-area-inset-bottom);
            background: var(--card);
            border-top: 1px solid var(--border);
            display: grid;
            grid-template-columns: repeat(4, 1fr);
            z-index: 50;
        }
        .nav-btn {
            background: none;
            border: none;
            color: var(--muted);
            font-size: 0.65rem;
            display: flex;
            flex-direction: column;
            align-items: center;
            justify-content: center;
            gap: 0.2rem;
            min-height: 44px;
            cursor: pointer;
        }
        .nav-btn i { font-size: 1.1rem; }
        .nav-btn.active { color: #60a5fa; }
        #youtube-player-wrap { position: absolute; width: 1px; height: 1px; overflow: hidden; opacity: 0; }
        #toast-container { position: fixed; bottom: calc(var(--nav-h) + 1rem); left: 50%; transform: translateX(-50%); width: calc(100% - 2rem); max-width: 440px; z-index: 60; }
        .toast { background: var(--card); color: white; padding: 0.75rem 1rem; border-radius: 0.75rem; margin-top: 0.5rem; font-size: 0.8rem; border: 1px solid var(--border); }
        .modal-overlay {
            position: fixed; inset: 0; background: rgba(7, 21, 37, 0.88);
            display: flex; align-items: flex-end; justify-content: center;
            z-index: 70; padding: 0;
        }
        .modal-overlay.hidden { display: none; }
        .modal-sheet {
            background: var(--card);
            width: 100%; max-width: 480px;
            max-height: 85dvh;
            border-radius: 1rem 1rem 0 0;
            padding: 1rem;
            display: flex; flex-direction: column;
        }
        .loader-overlay {
            position: fixed; inset: 0; background: rgba(7, 21, 37, 0.85);
            display: flex; align-items: center; justify-content: center; z-index: 50;
        }
        .loader-card {
            background: var(--card); border: 1px solid var(--border); border-radius: 0.75rem;
            padding: 1rem 1.25rem; text-align: center; color: var(--text); font-size: 0.85rem;
        }
        .skeleton {
            background: var(--card2);
            border-radius: 0.75rem;
            animation: pulse-skeleton 1.4s ease-in-out infinite;
        }
        @keyframes pulse-skeleton { 0%, 100% { opacity: 0.55; } 50% { opacity: 1; } }
        .reconnecting { animation: pulse 2s infinite; }
        @keyframes pulse { 0%,100% { opacity: 1; } 50% { opacity: 0.5; } }
        .empty-state { text-align: center; color: var(--muted); padding: 2rem 1rem; font-size: 0.875rem; }
        .network-slow .sync-pill { border-color: #38bdf8; color: #bfdbfe; }
        @media (prefers-reduced-motion: reduce) {
            .skeleton, .reconnecting, .fa-spin { animation: none !important; }
            .playlist-item { transition: none; }
        }
    </style>
    <script src="https://www.youtube.com/iframe_api"></script>
    <script>
        window._ytInitQueue = window._ytInitQueue || [];
        window.onYouTubeIframeAPIReady = function() {
            window._ytApiLoaded = true;
            window._ytInitQueue.forEach(function(fn) { try { fn(); } catch(e) {} });
            window._ytInitQueue = [];
        };
    </script>
</head>
<body>
<div class="app-shell">
    <header class="app-header">
        <h1>JamSync <span id="app-version" style="font-size:0.65rem;color:#60a5fa;font-weight:400">v3.2.3</span></h1>
        <div class="sync-pill">
            <span id="sync-dot" class="sync-dot"></span>
            <span id="sync-status-text">Offline</span>
        </div>
    </header>

    <main class="app-main">
        <section id="tab-home" class="tab-panel active">
            <h2 class="section-title">
                <span>Telugu Trending</span>
                <span id="language-badge" class="lang-badge">TE</span>
            </h2>
            <p style="font-size:0.75rem;color:var(--muted);margin:-0.35rem 0 0.75rem">Tap any song to play instantly</p>
            <div id="trending-grid" class="trending-list">
                <div class="skeleton" style="height:56px"></div>
                <div class="skeleton" style="height:56px"></div>
                <div class="skeleton" style="height:56px"></div>
                <div class="skeleton" style="height:56px"></div>
            </div>
            <div class="btn-row" style="margin-top:1rem">
                <button id="play-random-button" class="action-btn btn-primary">
                    <i class="fas fa-random"></i> Play Random Songs
                </button>
            </div>
        </section>

        <section id="tab-player" class="tab-panel">
            <div class="player-layout">
            <div class="player-card compact-player">
                <div class="album-wrap">
                    <img id="album-art" src="https://placehold.co/400x400/1e40af/bfdbfe?text=JamSync" alt="Album Art">
                </div>
                <div class="track-meta">
                    <h3 id="track-title">Pick a song</h3>
                    <p id="artist-name">Tap trending or search</p>
                </div>
                <div id="youtube-player-wrap"><div id="youtube-player"></div></div>
                <div class="progress-bar-container">
                    <input type="range" id="progress-bar" value="0" min="0" max="100">
                    <div style="display:flex;justify-content:space-between;font-size:0.7rem;color:var(--muted);margin-top:0.35rem">
                        <span id="current-time">0:00</span>
                        <span id="total-time">0:00</span>
                    </div>
                </div>
                <div class="controls-row">
                    <button id="autoplay-toggle" class="ctrl-btn" title="Autoplay"><i class="fas fa-infinity"></i></button>
                    <button id="rewind-button" class="ctrl-btn"><i class="fas fa-backward"></i></button>
                    <button id="play-pause-button" class="ctrl-btn play"><i id="play-pause-icon" class="fas fa-play"></i></button>
                    <button id="forward-button" class="ctrl-btn"><i class="fas fa-forward"></i></button>
                    <button id="next-button" class="ctrl-btn"><i class="fas fa-forward-step"></i></button>
                </div>
                <div style="display:flex;align-items:center;gap:0.5rem;margin-bottom:0.75rem">
                    <i class="fas fa-volume-down" style="color:var(--muted);font-size:0.8rem"></i>
                    <input type="range" id="volume-bar" value="100" min="0" max="100" style="flex:1">
                </div>
                <div class="btn-row">
                    <button id="play-random-button-player" class="action-btn btn-primary"><i class="fas fa-random"></i> Random</button>
                    <button id="paste-youtube-button" class="action-btn btn-secondary"><i class="fab fa-youtube"></i> Paste</button>
                    <button id="show-add-options-button" class="action-btn btn-secondary"><i class="fas fa-search"></i> Search</button>
                </div>
            </div>
            <div class="player-queue-section">
                <h2 class="section-title">
                    <span>Up Next <span id="queue-count-badge" class="queue-count-badge">0</span></span>
                    <button id="manage-playlist-button-player" class="action-btn btn-secondary" style="width:auto;padding:0.35rem 0.75rem;font-size:0.75rem">Clear</button>
                </h2>
                <ul id="player-queue-container" class="queue-list" style="list-style:none;padding:0;margin:0"></ul>
            </div>
            </div>
        </section>

        <section id="tab-playlist" class="tab-panel">
            <h2 class="section-title">
                <span>Queue</span>
                <button id="manage-playlist-button" class="action-btn btn-secondary" style="width:auto;padding:0.35rem 0.75rem;font-size:0.75rem">Clear</button>
            </h2>
            <ul id="playlist-container" style="list-style:none;padding:0;margin:0"></ul>
        </section>

        <section id="tab-jam" class="tab-panel">
            <div class="jam-card" id="jam-container">
                <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:0.75rem">
                    <div>
                        <div style="font-weight:600;font-size:0.9rem" id="jam-status-text">Not in a jam</div>
                        <div style="font-size:0.7rem;color:var(--muted)">Everyone has full control</div>
                    </div>
                    <button id="jam-toggle" class="action-btn btn-primary" style="width:auto;padding:0.5rem 1rem">Start Jam</button>
                </div>
                <div id="reconnect-container" class="hidden" style="color:#fbbf24;font-size:0.8rem;margin-bottom:0.5rem">
                    <i class="fas fa-sync-alt fa-spin"></i> Reconnecting...
                    <button id="cancel-reconnect" style="background:none;border:none;color:var(--muted);margin-left:0.5rem">Cancel</button>
                </div>
                <div id="jam-host-controls" class="hidden">
                    <div style="display:flex;gap:0.5rem;margin-bottom:0.5rem">
                        <input type="text" id="jam-link-input" readonly style="flex:1;background:var(--card2);border:1px solid var(--border);border-radius:0.5rem;padding:0.5rem;color:var(--text);font-size:0.75rem">
                        <button id="jam-copy-link" class="action-btn btn-secondary" style="width:auto;padding:0.5rem 0.75rem"><i class="fas fa-copy"></i></button>
                    </div>
                </div>
                <div id="jam-guest-info" class="hidden" style="font-size:0.8rem;color:var(--muted);margin-bottom:0.5rem">Connected — synced with friends</div>
                <div id="participants-container" class="hidden">
                    <div style="font-size:0.7rem;color:var(--muted);margin-bottom:0.35rem">In this room</div>
                    <div id="participants-list"></div>
                </div>
                <div id="chat-section" class="hidden" style="margin-top:0.75rem">
                    <div id="chat-container" class="chat-container"></div>
                    <div style="display:flex;gap:0.5rem;margin-top:0.5rem">
                        <input type="text" id="chat-input" placeholder="Message..." style="flex:1;background:var(--card2);border:1px solid var(--border);border-radius:0.5rem;padding:0.6rem;color:var(--text);font-size:0.85rem">
                        <button id="send-chat-button" class="action-btn btn-primary" style="width:auto;padding:0.6rem 0.9rem"><i class="fas fa-paper-plane"></i></button>
                    </div>
                </div>
            </div>
        </section>
    </main>

    <nav class="bottom-nav">
        <button class="nav-btn active" data-tab="home"><i class="fas fa-fire"></i>Trending</button>
        <button class="nav-btn" data-tab="player"><i class="fas fa-play-circle"></i>Player</button>
        <button class="nav-btn" data-tab="playlist"><i class="fas fa-list"></i>Queue</button>
        <button class="nav-btn" data-tab="jam"><i class="fas fa-users"></i>Jam</button>
    </nav>
</div>

    <div id="unified-search-modal" class="modal-overlay hidden">
        <div class="modal-sheet">
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:0.75rem">
                <h3 style="margin:0;font-size:1rem">Search YouTube</h3>
                <button id="close-search-modal" style="background:none;border:none;color:var(--muted);font-size:1.25rem"><i class="fas fa-times"></i></button>
            </div>
            <div style="display:flex;gap:0.5rem;margin-bottom:0.75rem">
                <input type="text" id="unified-search-input" placeholder="Song name or YouTube link..."
                       style="flex:1;background:var(--card2);border:1px solid var(--border);border-radius:0.5rem;padding:0.65rem;color:var(--text)">
                <button id="unified-search-button" class="action-btn btn-primary" style="width:auto;padding:0.65rem 1rem"><i class="fas fa-search"></i></button>
            </div>
            <div id="unified-search-results" style="overflow-y:auto;flex:1;min-height:200px">
                <p class="empty-state">Search or paste a link</p>
            </div>
            <button id="done-search-button" class="action-btn btn-secondary" style="margin-top:0.75rem">Close</button>
        </div>
    </div>

    <div id="toast-container"></div>

    <script>
        // Get DOM elements
        const playPauseButton = document.getElementById('play-pause-button');
        const playPauseIcon = document.getElementById('play-pause-icon');
        const progressBar = document.getElementById('progress-bar');
        const currentTimeSpan = document.getElementById('current-time');
        const totalTimeSpan = document.getElementById('total-time');
        const volumeBar = document.getElementById('volume-bar');
        const trackTitle = document.getElementById('track-title');
        const artistName = document.getElementById('artist-name');
        const albumArt = document.getElementById('album-art');
        const playlistContainer = document.getElementById('playlist-container');
        const playerQueueContainer = document.getElementById('player-queue-container');
        const queueCountBadge = document.getElementById('queue-count-badge');
        const nextButton = document.getElementById('next-button');
        const rewindButton = document.getElementById('rewind-button');
        const forwardButton = document.getElementById('forward-button');
        const autoplayToggle = document.getElementById('autoplay-toggle');
        const playRandomButton = document.getElementById('play-random-button');
        const playRandomButtonPlayer = document.getElementById('play-random-button-player');
        const languageBadge = document.getElementById('language-badge');
        const pasteYoutubeButton = document.getElementById('paste-youtube-button');
        const showAddOptionsButton = document.getElementById('show-add-options-button');
        const managePlaylistButton = document.getElementById('manage-playlist-button');
        const managePlaylistButtonPlayer = document.getElementById('manage-playlist-button-player');
        
        // Unified search elements
        const unifiedSearchModal = document.getElementById('unified-search-modal');
        const unifiedSearchInput = document.getElementById('unified-search-input');
        const unifiedSearchResults = document.getElementById('unified-search-results');
        const unifiedSearchButton = document.getElementById('unified-search-button');
        const closeSearchModal = document.getElementById('close-search-modal');
        const doneSearchButton = document.getElementById('done-search-button');
        
        // Jam Session elements
        const jamContainer = document.getElementById('jam-container');
        const jamToggle = document.getElementById('jam-toggle');
        const jamStatusText = document.getElementById('jam-status-text');
        const syncDot = document.getElementById('sync-dot');
        const syncStatusText = document.getElementById('sync-status-text');
        const trendingGrid = document.getElementById('trending-grid');
        const jamHostControls = document.getElementById('jam-host-controls');
        const jamLinkInput = document.getElementById('jam-link-input');
        const jamCopyLink = document.getElementById('jam-copy-link');
        const jamGuestInfo = document.getElementById('jam-guest-info');
        const participantsContainer = document.getElementById('participants-container');
        const participantsList = document.getElementById('participants-list');
        const reconnectContainer = document.getElementById('reconnect-container');
        const cancelReconnectButton = document.getElementById('cancel-reconnect');
        
        // Chat elements
        const chatSection = document.getElementById('chat-section');
        const chatInput = document.getElementById('chat-input');
        const sendChatButton = document.getElementById('send-chat-button');
        const chatContainer = document.getElementById('chat-container');

        let currentPlaylist = [];
        let currentSongIndex = -1;
        let isPlaying = false;
        let jamSocket = null;
        let isHost = false;
        let jamId = null;
        let syncInterval;
        const SYNC_INTERVAL_MS = 2500;
        let heartbeatInterval;
        let reconnectAttempts = 0;
        let maxReconnectAttempts = 5;
        let reconnectTimeout = null;
        let username = "Guest";
        let autoplayEnabled = false;
        let isRotationMode = false;
        let isSeeking = false;
        let ytPlayer = null;
        let ytReady = false;
        let pendingPlayback = null;
        let progressTimer = null;
        let userLanguage = (navigator.language || 'en').split('-')[0];
        let applyingRemoteSync = false;
        let wsHasConnectedBefore = false;
        let bufferRetryTimer = null;
        let playRetryCount = 0;
        let consecutivePlayFailures = 0;
        let lastLoadedVideoId = null;
        const failedVideoIds = new Set();
        const SEEK_SYNC_THRESHOLD = 2.5;
        const SEEK_SYNC_THRESHOLD_PLAYING = 1.8;
        const MAX_AUTO_SKIP_FAILURES = 4;

        const CLIENT_FALLBACK_TELUGU = [
            { id: '9bZkp7q19f0', video_id: '9bZkp7q19f0', title: 'Gangnam Style', artist: 'PSY' },
            { id: 'dQw4w9WgXcQ', video_id: 'dQw4w9WgXcQ', title: 'Never Gonna Give You Up', artist: 'Rick Astley' },
        ];
        const TRENDING_CACHE_KEY = 'jamsync_trending_te_v2';

        function isSlowConnection() {
            const c = navigator.connection || navigator.mozConnection || navigator.webkitConnection;
            if (!c) return false;
            if (c.saveData) return true;
            return ['slow-2g', '2g', '3g'].includes(c.effectiveType);
        }

        function getSyncIntervalMs() {
            return isSlowConnection() ? 2000 : 1000;
        }

        function getFetchTimeoutMs() {
            return isSlowConnection() ? 20000 : 12000;
        }

        function thumbUrl(vid) {
            const size = isSlowConnection() ? 'mqdefault' : 'hqdefault';
            return `https://i.ytimg.com/vi/${vid}/${size}.jpg`;
        }

        function slimSong(song) {
            if (!song) return song;
            const vid = song.video_id || (song.id && song.id.startsWith('yt_') ? song.id.slice(3) : song.id);
            return {
                id: song.id || `yt_${vid}`,
                video_id: vid,
                title: song.title,
                artist: song.artist,
                duration: song.duration || 0,
                source: song.source || 'youtube',
            };
        }

        async function fetchJson(url, opts = {}) {
            const timeoutMs = opts.timeoutMs ?? getFetchTimeoutMs();
            const retries = opts.retries ?? (isSlowConnection() ? 1 : 2);
            let lastErr;
            for (let attempt = 0; attempt <= retries; attempt++) {
                const controller = new AbortController();
                const timer = setTimeout(() => controller.abort(), timeoutMs);
                try {
                    const res = await fetch(url, { signal: controller.signal });
                    clearTimeout(timer);
                    if (!res.ok) throw new Error('HTTP ' + res.status);
                    return await res.json();
                } catch (err) {
                    clearTimeout(timer);
                    lastErr = err;
                    if (attempt < retries) await new Promise(r => setTimeout(r, 700 * (attempt + 1)));
                }
            }
            throw lastErr;
        }

        function songsMatch(a, b) {
            if (!a || !b) return false;
            return getVideoIdFromSong(a) === getVideoIdFromSong(b);
        }

        function applyPlaybackState(is_playing, position, sent_at) {
            if (is_playing && !isPlaying) {
                audioPlayer.play().catch(() => {});
                playPauseIcon.classList.remove('fa-play');
                playPauseIcon.classList.add('fa-pause');
                isPlaying = true;
            } else if (!is_playing && isPlaying) {
                audioPlayer.pause();
                playPauseIcon.classList.remove('fa-pause');
                playPauseIcon.classList.add('fa-play');
                isPlaying = false;
            }
            const targetPos = adjustedSyncPosition(position, is_playing, sent_at);
            const cur = audioPlayer.currentTime || 0;
            const threshold = (is_playing && isPlaying) ? SEEK_SYNC_THRESHOLD_PLAYING : SEEK_SYNC_THRESHOLD;
            if (Math.abs(cur - targetPos) > threshold) {
                audioPlayer.currentTime = targetPos;
            }
        }

        function beginRemoteSync() {
            applyingRemoteSync = true;
        }

        function endRemoteSync() {
            setTimeout(() => { applyingRemoteSync = false; }, 400);
        }

        function adjustedSyncPosition(position, is_playing, sent_at) {
            const base = position || 0;
            if (!is_playing || !sent_at) return base;
            const elapsed = (Date.now() / 1000) - sent_at;
            return base + Math.max(0, Math.min(elapsed, 2.5));
        }

        function broadcastPlaybackState() {
            if (applyingRemoteSync) return;
            if (jamId && jamSocket && jamSocket.readyState === WebSocket.OPEN) {
                jamSocket.send(JSON.stringify({
                    type: "player_state_update",
                    is_playing: isPlaying,
                    position: audioPlayer.currentTime
                }));
            }
        }

        function applyLowBandwidthMode() {
            if (isSlowConnection()) document.body.classList.add('network-slow');
        }

        const audioPlayer = {
            currentSong: null,
            get currentTime() {
                return ytPlayer && ytReady ? ytPlayer.getCurrentTime() || 0 : 0;
            },
            set currentTime(value) {
                if (ytPlayer && ytReady) ytPlayer.seekTo(value, true);
            },
            get duration() {
                return ytPlayer && ytReady ? ytPlayer.getDuration() || 0 : 0;
            },
            get volume() {
                return ytPlayer && ytReady ? (ytPlayer.getVolume() || 100) / 100 : 1;
            },
            set volume(value) {
                if (ytPlayer && ytReady) ytPlayer.setVolume(Math.round(value * 100));
            },
            get paused() {
                return !isPlaying;
            },
            pause() {
                if (ytPlayer && ytReady) ytPlayer.pauseVideo();
            },
            play() {
                if (ytPlayer && ytReady) ytPlayer.playVideo();
                return Promise.resolve();
            },
            load() {}
        };

        function escapeHtml(text) {
            const d = document.createElement('div');
            d.textContent = text || '';
            return d.innerHTML;
        }

        function ensureYouTubePlayer() {
            if (ytPlayer) return;
            if (!document.getElementById('youtube-player')) return;
            ytPlayer = new YT.Player('youtube-player', {
                host: 'https://www.youtube-nocookie.com',
                height: '1',
                width: '1',
                playerVars: {
                    autoplay: 0,
                    controls: 0,
                    disablekb: 1,
                    fs: 0,
                    modestbranding: 1,
                    rel: 0,
                    playsinline: 1,
                    iv_load_policy: 3,
                    enablejsapi: 1,
                    origin: window.location.origin
                },
                events: {
                    onReady: onYTReady,
                    onStateChange: onYTStateChange,
                    onError: onYTError
                }
            });
        }

        function bootYouTubePlayer() {
            if (window.YT && window.YT.Player) {
                ensureYouTubePlayer();
            } else {
                window._ytInitQueue.push(ensureYouTubePlayer);
            }
        }

        bootYouTubePlayer();

        function onYTReady() {
            ytReady = true;
            if (pendingPlayback) {
                const { song, seekTime, autoPlay } = pendingPlayback;
                pendingPlayback = null;
                loadYouTubeVideo(song, seekTime, autoPlay);
            }
        }

        function applyLowBandwidthPlayback() {
            if (!ytPlayer || !ytReady) return;
            try {
                if (isSlowConnection() && ytPlayer.setPlaybackQuality) {
                    ['tiny', 'small', 'medium'].forEach(q => {
                        try { ytPlayer.setPlaybackQuality(q); } catch (e) {}
                    });
                }
            } catch (e) {}
        }

        function showBufferingStatus(on) {
            if (on) {
                syncStatusText.textContent = 'Buffering…';
            } else {
                updateSyncStatus(!!(jamSocket && jamSocket.readyState === WebSocket.OPEN));
            }
        }

        function onYTStateChange(event) {
            if (event.data === YT.PlayerState.BUFFERING) {
                showBufferingStatus(true);
                showLoadingIndicator(true);
                clearTimeout(bufferRetryTimer);
                bufferRetryTimer = setTimeout(() => {
                    if (ytPlayer && ytReady) ytPlayer.playVideo();
                }, 3500);
            } else {
                showBufferingStatus(false);
            }
            if (event.data === YT.PlayerState.PLAYING) {
                isPlaying = true;
                playRetryCount = 0;
                consecutivePlayFailures = 0;
                showLoadingIndicator(false);
                applyLowBandwidthPlayback();
                playPauseIcon.classList.remove('fa-play');
                playPauseIcon.classList.add('fa-pause');
                startProgressTimer();
            } else if (event.data === YT.PlayerState.PAUSED) {
                isPlaying = false;
                playPauseIcon.classList.remove('fa-pause');
                playPauseIcon.classList.add('fa-play');
            } else if (event.data === YT.PlayerState.ENDED) {
                isPlaying = false;
                handleTrackEnded();
            } else if (event.data === YT.PlayerState.CUED) {
                applyLowBandwidthPlayback();
            }
        }

        function isEmbedBlockedError(code) {
            return code === 100 || code === 101 || code === 150;
        }

        function playNextSkippingFailed() {
            if (!currentPlaylist.length) return resetPlayerUI();
            let tried = 0;
            while (tried < currentPlaylist.length) {
                currentSongIndex = (currentSongIndex + 1) % currentPlaylist.length;
                const song = currentPlaylist[currentSongIndex];
                const vid = getVideoIdFromSong(song);
                if (vid && !failedVideoIds.has(vid)) {
                    playSong(song);
                    return;
                }
                tried++;
            }
            showToast('No playable songs in queue. Try Search or Paste Link (lyric videos work best).');
            consecutivePlayFailures = 0;
            autoplayEnabled = false;
            autoplayToggle.classList.remove('active');
        }

        function onYTError(event) {
            const code = event && event.data;
            console.warn('YouTube player error', code);
            showLoadingIndicator(false);
            const vid = getVideoIdFromSong(audioPlayer.currentSong);
            if (vid) failedVideoIds.add(vid);

            const blocked = isEmbedBlockedError(code);
            if (!blocked && playRetryCount < 2 && audioPlayer.currentSong) {
                playRetryCount += 1;
                showToast('Slow connection — retrying audio…');
                setTimeout(() => {
                    if (ytPlayer && ytReady && vid) {
                        ytPlayer.loadVideoById({ videoId: vid, startSeconds: audioPlayer.currentTime || 0 });
                    }
                }, 1200);
                return;
            }

            playRetryCount = 0;
            consecutivePlayFailures += 1;

            if (blocked) {
                showToast('This video blocks in-app playback — skipping');
            } else {
                showToast('Playback failed — skipping');
            }

            if (consecutivePlayFailures >= MAX_AUTO_SKIP_FAILURES) {
                showToast('Tip: use Search/Paste for lyric videos (not official label uploads)');
                consecutivePlayFailures = 0;
                autoplayEnabled = false;
                autoplayToggle.classList.remove('active');
                return;
            }

            if (autoplayEnabled || isRotationMode) {
                setTimeout(() => isRotationMode ? playNextAndRotate() : playNextSkippingFailed(), 800);
            }
        }

        function startProgressTimer() {
            clearInterval(progressTimer);
            progressTimer = setInterval(updateProgressBar, 500);
        }

        function showToast(message) {
            const container = document.getElementById('toast-container');
            const toast = document.createElement('div');
            toast.className = 'toast';
            toast.textContent = message;
            container.appendChild(toast);
            setTimeout(() => toast.remove(), 3500);
        }

        const TRENDING_LANGUAGE = 'te';

        function detectUserLanguage() {
            return (navigator.language || 'en').split('-')[0].toLowerCase();
        }

        function updateLanguageBadge(lang) {
            const code = (lang || TRENDING_LANGUAGE).toLowerCase();
            userLanguage = code;
            languageBadge.textContent = code.toUpperCase();
        }

        // --- YouTube helpers ---
        function extractYouTubeVideoId(input) {
            const trimmed = (input || '').trim();
            if (!trimmed) return null;
            if (/^[a-zA-Z0-9_-]{11}$/.test(trimmed)) return trimmed;
            try {
                const url = new URL(trimmed);
                const host = url.hostname.replace(/^www\\./, '');
                if (host === 'youtu.be') return url.pathname.slice(1).split('/')[0] || null;
                if (host.includes('youtube.com')) return url.searchParams.get('v');
            } catch (e) {}
            return null;
        }

        function getVideoIdFromSong(song) {
            if (!song) return null;
            if (song.video_id) return song.video_id;
            if (song.id && song.id.startsWith('yt_')) return song.id.slice(3);
            return extractYouTubeVideoId(song.url || '');
        }

        function buildYouTubeSong(item, videoId) {
            const id = videoId || item.video_id || item.id;
            return {
                id: `yt_${id}`,
                video_id: id,
                title: item.title || 'Unknown Title',
                artist: item.artist || item.uploader || 'YouTube',
                thumbnail: item.thumbnail || thumbUrl(id),
                duration: item.duration || 0,
                source: 'youtube'
            };
        }

        function switchTab(tabName) {
            document.querySelectorAll('.tab-panel').forEach(p => p.classList.remove('active'));
            document.querySelectorAll('.nav-btn').forEach(b => b.classList.remove('active'));
            const panel = document.getElementById('tab-' + tabName);
            const btn = document.querySelector(`.nav-btn[data-tab="${tabName}"]`);
            if (panel) panel.classList.add('active');
            if (btn) btn.classList.add('active');
        }

        function updateSyncStatus(connected) {
            if (connected) {
                syncDot.classList.add('live');
                syncStatusText.textContent = jamId ? 'Synced' : 'Online';
            } else {
                syncDot.classList.remove('live');
                syncStatusText.textContent = jamId ? 'Reconnecting' : 'Offline';
            }
        }

        function updateControlPermissions() {
            updateSyncStatus(!!(jamSocket && jamSocket.readyState === WebSocket.OPEN));
        }

        function updateNowPlayingUI(song, scrollQueue) {
            audioPlayer.currentSong = song;
            trackTitle.textContent = song.title;
            artistName.textContent = song.artist || 'YouTube';
            const thumb = song.thumbnail || thumbUrl(song.video_id);
            if (albumArt.src !== thumb) albumArt.src = thumb;
            document.querySelectorAll('.playlist-item').forEach(item => item.classList.remove('current-song'));
            const currentPlaylistItem = document.querySelector(`[data-song-id="${song.id}"]`);
            if (currentPlaylistItem) {
                currentPlaylistItem.classList.add('current-song');
                if (scrollQueue) {
                    currentPlaylistItem.scrollIntoView({ block: 'nearest', behavior: 'auto' });
                }
            }
        }

        function loadYouTubeVideo(song, seekTime = 0, autoPlay = true) {
            const videoId = getVideoIdFromSong(song);
            if (!videoId) throw new Error('Missing YouTube video id');
            const normalized = buildYouTubeSong(song, videoId);
            updateNowPlayingUI(normalized);

            if (videoId !== lastLoadedVideoId) {
                playRetryCount = 0;
                lastLoadedVideoId = videoId;
            }

            if (!ytReady) {
                pendingPlayback = { song: normalized, seekTime, autoPlay };
                bootYouTubePlayer();
                return normalized;
            }

            try {
                if (autoPlay) {
                    ytPlayer.loadVideoById({ videoId, startSeconds: seekTime });
                    isPlaying = true;
                    playPauseIcon.classList.remove('fa-play');
                    playPauseIcon.classList.add('fa-pause');
                } else {
                    ytPlayer.cueVideoById({ videoId, startSeconds: seekTime });
                    isPlaying = false;
                    playPauseIcon.classList.remove('fa-pause');
                    playPauseIcon.classList.add('fa-play');
                }
                setTimeout(applyLowBandwidthPlayback, 400);
            } catch (e) {
                console.error('loadVideoById failed', e);
                throw e;
            }
            setTimeout(updateTotalTime, 500);
            return normalized;
        }

        async function playSong(song, seekTime = 0) {
            if (!song) return;

            try {
                showLoadingIndicator(true);
                const normalized = loadYouTubeVideo(song, seekTime, true);
                const playlistIndex = currentPlaylist.findIndex(s => s.id === normalized.id);
                if (playlistIndex !== -1) currentPlaylist[playlistIndex] = normalized;
                currentSongIndex = playlistIndex !== -1 ? playlistIndex : currentSongIndex;

                if (jamId && jamSocket && jamSocket.readyState === WebSocket.OPEN) {
                    jamSocket.send(JSON.stringify({
                        type: "song_change",
                        song: slimSong(normalized),
                        is_playing: true,
                        position: seekTime
                    }));
                }
                switchTab('player');
            } catch (error) {
                console.error("Failed to play song:", error);
                showLoadingIndicator(false);
                showToast('Failed to play: ' + error.message);
            }
        }


        function pauseSong() {
            audioPlayer.pause();
            playPauseIcon.classList.remove('fa-pause');
            playPauseIcon.classList.add('fa-play');
            isPlaying = false;
            broadcastPlaybackState();
        }

        function togglePlayPause() {
            if (!audioPlayer.currentSong) return;

            if (isPlaying) {
                pauseSong();
            } else {
                audioPlayer.play().catch(error => console.error("Error resuming playback:", error));
                playPauseIcon.classList.remove('fa-play');
                playPauseIcon.classList.add('fa-pause');
                isPlaying = true;
                broadcastPlaybackState();
            }
        }

        let lastProgressPaint = 0;
        function updateProgressBar() {
            if (isSeeking || applyingRemoteSync) return;
            const now = Date.now();
            if (now - lastProgressPaint < 400) return;
            lastProgressPaint = now;
            const dur = audioPlayer.duration || 0;
            const cur = audioPlayer.currentTime || 0;
            progressBar.value = dur ? (cur / dur) * 100 : 0;
            progressBar.style.setProperty('--progress', progressBar.value + '%');
            currentTimeSpan.textContent = formatTime(cur);
        }

        function updateTotalTime() {
            totalTimeSpan.textContent = isNaN(audioPlayer.duration) ? '0:00' : formatTime(audioPlayer.duration);
        }

        function formatTime(seconds) {
            if (!seconds || isNaN(seconds) || seconds < 0) return "0:00";
            const minutes = Math.floor(seconds / 60);
            const secs = Math.floor(seconds % 60);
            return minutes + ':' + (secs < 10 ? '0' : '') + secs;
        }

        // --- Autoplay Functions ---
        function toggleAutoplay() {
            autoplayEnabled = !autoplayEnabled;
            autoplayToggle.classList.toggle('active', autoplayEnabled);
            autoplayToggle.title = autoplayEnabled ? 'Autoplay: ON' : 'Autoplay: OFF';
            localStorage.setItem('autoplayEnabled', autoplayEnabled.toString());
        }

        // --- Chat Functions ---
        function addChatMessage(sender, message, timestamp, isHostFlag) {
            const messageDiv = document.createElement('div');
            messageDiv.className = `chat-message ${isHostFlag ? 'host-message' : 'guest-message'}`;
            messageDiv.innerHTML = `
                <div class="flex justify-between items-baseline">
                    <span class="message-sender">${sender}</span>
                    <span class="message-time">${timestamp}</span>
                </div>
                <div class="message-text">${message}</div>
            `;
            chatContainer.appendChild(messageDiv);
            chatContainer.scrollTop = chatContainer.scrollHeight;
        }

        // --- Participant Management ---
        function updateParticipantsDisplay(host, guests) {
            participantsList.innerHTML = '';
            
            // Add host
            if(host && host.name) {
                const hostBadge = document.createElement('span');
                hostBadge.className = 'participant-badge host-badge';
                hostBadge.innerHTML = `<i class="fas fa-crown mr-1"></i>${host.name}`;
                participantsList.appendChild(hostBadge);
            }
            
            // Add guests
            (guests || []).forEach(guest => {
                const guestBadge = document.createElement('span');
                guestBadge.className = 'participant-badge';
                guestBadge.textContent = guest.name;
                participantsList.appendChild(guestBadge);
            });
        }

        // --- Reconnection Logic ---
        function attemptReconnect() {
            if (reconnectAttempts >= maxReconnectAttempts) {
                alert("Failed to reconnect to jam session. Please try joining again.");
                endJamSession();
                return;
            }
            
            reconnectContainer.classList.remove('hidden');
            jamStatusText.textContent = 'Reconnecting...';
            updateSyncStatus(false);
            
            const delay = Math.min(1000 * Math.pow(2, reconnectAttempts), 30000);
            reconnectAttempts++;
            reconnectTimeout = setTimeout(() => {
                connectWebSocket();
            }, delay);
        }

        function cancelReconnect() {
            if (reconnectTimeout) clearTimeout(reconnectTimeout);
            endJamSession();
        }

        // --- Heartbeat Mechanism ---
        function startHeartbeat() {
            clearInterval(heartbeatInterval);
            heartbeatInterval = setInterval(() => {
                if (jamSocket && jamSocket.readyState === WebSocket.OPEN) {
                    jamSocket.send(JSON.stringify({ type: "heartbeat" }));
                }
            }, 25000);
        }

        // --- Jam Session Functions ---
        async function startJamSession() {
            username = prompt("Enter your name to host the jam session (3-20 characters):", "Host") || "Host";
            if (!username || username.length < 3 || username.length > 20 || !/^[a-zA-Z0-9\\s_-]+$/.test(username)) {
                alert("Username must be 3-20 alphanumeric characters (spaces, hyphens, and underscores allowed).");
                return;
            }
            try {
                const response = await fetch(`/create-jam?name=${encodeURIComponent(username)}`);
                if (!response.ok) throw new Error('Failed to create jam session');
                const data = await response.json();
                jamId = data.jam_id;
                isHost = true;
                connectWebSocket();
            } catch (err) {
                console.error("Failed to start jam:", err);
                alert("Failed to start jam session.");
            }
        }

        function endJamSession() {
            if (jamSocket) {
                try { jamSocket.close(1000); } catch (e) {}
                jamSocket = null;
            }
            clearInterval(syncInterval);
            clearInterval(heartbeatInterval);
            if (reconnectTimeout) clearTimeout(reconnectTimeout);
            jamToggle.textContent = 'Start Jam';
            jamStatusText.textContent = 'Not in a jam';
            jamHostControls.classList.add('hidden');
            jamGuestInfo.classList.add('hidden');
            participantsContainer.classList.add('hidden');
            chatSection.classList.add('hidden');
            reconnectContainer.classList.add('hidden');
            isHost = false;
            jamId = null;
            reconnectAttempts = 0;
            wsHasConnectedBefore = false;
            isRotationMode = false;
            updateSyncStatus(false);
        }

        function joinJamSession(jamIdToJoin) {
            username = prompt("Enter your name to join the jam session (3-20 characters):", "Guest") || "Guest";
            if (!username || username.length < 3 || username.length > 20 || !/^[a-zA-Z0-9\\s_-]+$/.test(username)) {
                alert("Username must be 3-20 alphanumeric characters (spaces, hyphens, and underscores allowed).");
                return;
            }
            jamId = jamIdToJoin;
            isHost = false;
            connectWebSocket();
        }

        function connectWebSocket() {
            if (!jamId) {
                console.error("connectWebSocket called without a jamId.");
                return;
            }
            const proto = window.location.protocol === 'https:' ? 'wss://' : 'ws://';
            const url = `${proto}${window.location.host}/ws/jam/${jamId}?username=${encodeURIComponent(username)}`;
            try {
                jamSocket = new WebSocket(url);
            } catch (err) {
                console.error("WebSocket connect failed", err);
                attemptReconnect();
                return;
            }
            jamSocket.binaryType = 'arraybuffer';

            jamSocket.onopen = () => {
                console.log("WebSocket open as", username);
                reconnectContainer.classList.add('hidden');
                reconnectAttempts = 0;
                if (isHost) {
                    jamSocket.send(JSON.stringify({
                        type: "room_init",
                        song: slimSong(audioPlayer.currentSong),
                        playlist: currentPlaylist.map(slimSong),
                        is_playing: isPlaying,
                        position: audioPlayer.currentTime,
                        volume: audioPlayer.volume
                    }));
                } else if (wsHasConnectedBefore) {
                    // Reconnect only — initial state comes from initial_sync on first connect
                    jamSocket.send(JSON.stringify({ type: 'sync_request' }));
                }
                wsHasConnectedBefore = true;
                updateControlPermissions();

                jamToggle.textContent = 'Leave Jam';
                jamStatusText.textContent = isHost ? 'Hosting jam' : 'In jam session';
                if (isHost) jamHostControls.classList.remove('hidden');
                else jamGuestInfo.classList.remove('hidden');
                participantsContainer.classList.remove('hidden');
                chatSection.classList.remove('hidden');
                jamLinkInput.value = `${window.location.origin}/?jam=${jamId}`;
                updateSyncStatus(true);
                startHeartbeat();
            };

            jamSocket.onmessage = async (ev) => {
                let data = null;
                try {
                    if (ev.data instanceof ArrayBuffer) {
                        const inflated = pako.inflate(new Uint8Array(ev.data));
                        const text = new TextDecoder().decode(inflated);
                        data = JSON.parse(text);
                    } else if (typeof ev.data === 'string') {
                        data = JSON.parse(ev.data);
                    } else {
                        return;
                    }
                } catch (err) {
                    console.error("WS parse error", err, ev.data);
                    return;
                }

                if (!data || !data.type) return;
                
                console.log("Received WS message:", data.type, data);
                
                switch(data.type) {
                    case 'heartbeat':
                        // This is a ping from server, we do nothing. Our client sends its own heartbeat.
                        break;
                        
                    case 'sync':
                        if (!data.actor || data.actor !== username) {
                            handleSyncMessage(data);
                        }
                        break;

                    case 'song_change':
                        if (data.actor && data.actor === username) break;
                        handleSongChange(data);
                        break;

                    case 'playlist_update':
                        if (data.actor && data.actor === username) break;
                        currentPlaylist = data.playlist || [];
                        renderPlaylist();
                        break;

                    case 'initial_sync':
                        isHost = !!data.you_are_host;
                        handleInitialSync(data);
                        updateParticipantsDisplay(data.host, data.guests);
                        updateControlPermissions();
                        break;

                    case 'participants_update':
                        updateParticipantsDisplay(data.host, data.guests);
                        break;

                    case 'chat_message':
                        addChatMessage(data.sender, data.message, data.timestamp, data.is_host);
                        break;

                    case 'seek':
                        if (data.actor && data.actor === username) break;
                        if (data.position !== undefined) {
                            beginRemoteSync();
                            audioPlayer.currentTime = data.position;
                            endRemoteSync();
                        }
                        break;
                        
                    case 'jam_ended':
                        alert("Jam session ended: " + (data.reason || "Host disconnected"));
                        endJamSession();
                        break;
                }
            };

            jamSocket.onclose = (ev) => {
                console.log("WS closed", ev.code, ev.reason);
                if (ev.code === 1008) { // Policy Violation
                    alert("Connection closed: " + ev.reason);
                    endJamSession();
                } else if (ev.code !== 1000 && jamId) {
                    attemptReconnect();
                } else {
                    endJamSession();
                }
            };

            jamSocket.onerror = (err) => {
                console.error("WS error", err);
            };
        }
        
        // This function sends frequent player state updates to the server.
        function sendPlayerStateUpdate() {
            if (!isPlaying) return;
            broadcastPlaybackState();
        }

        function handleSyncMessage(data) {
            beginRemoteSync();
            try {
                if (data.song) {
                    if (songsMatch(audioPlayer.currentSong, data.song)) {
                        updateNowPlayingUI(buildYouTubeSong(data.song, getVideoIdFromSong(data.song)));
                        applyPlaybackState(data.is_playing, data.position, data.sent_at);
                        return;
                    }
                    handleSongChange(data);
                    return;
                }
                applyPlaybackState(data.is_playing, data.position, data.sent_at);
                if (typeof data.volume !== 'undefined' && Math.abs(audioPlayer.volume - data.volume) > 0.05) {
                    audioPlayer.volume = data.volume;
                    volumeBar.value = Math.round(audioPlayer.volume * 100);
                }
            } finally {
                endRemoteSync();
            }
        }

        async function handleSongChange(data) {
            if (!data.song) {
                resetPlayerUI();
                return;
            }
            const incomingVid = getVideoIdFromSong(data.song);
            const targetPos = data.position || 0;
            const shouldPlay = !!data.is_playing;

            if (songsMatch(audioPlayer.currentSong, data.song)) {
                beginRemoteSync();
                try {
                    updateNowPlayingUI(buildYouTubeSong(data.song, incomingVid));
                    applyPlaybackState(shouldPlay, targetPos, data.sent_at);
                    renderPlaylist();
                } finally {
                    endRemoteSync();
                }
                return;
            }

            try {
                showLoadingIndicator(true);
                loadYouTubeVideo(data.song, targetPos, shouldPlay);
                isPlaying = shouldPlay;
                playPauseIcon.classList.remove('fa-play', 'fa-pause');
                playPauseIcon.classList.add(shouldPlay ? 'fa-pause' : 'fa-play');
                renderPlaylist();
            } catch (error) {
                console.error("Failed to load synced song:", error);
            } finally {
                showLoadingIndicator(false);
            }
        }

        function handleInitialSync(data) {
            if (data.playlist) {
                currentPlaylist = data.playlist;
                renderPlaylist();
            }
            if (data.current_song) {
                beginRemoteSync();
                try {
                    if (songsMatch(audioPlayer.currentSong, data.current_song)) {
                        updateNowPlayingUI(buildYouTubeSong(data.current_song, getVideoIdFromSong(data.current_song)));
                        applyPlaybackState(data.is_playing, data.position, data.sent_at);
                    } else {
                        handleSongChange({
                            song: data.current_song,
                            is_playing: data.is_playing,
                            position: data.position
                        });
                    }
                } finally {
                    endRemoteSync();
                }
            }
            if (typeof data.volume !== 'undefined') {
                audioPlayer.volume = data.volume;
                volumeBar.value = Math.round(audioPlayer.volume * 100);
                volumeBar.style.setProperty('--volume', volumeBar.value + '%');
            }
        }

        function syncPlaylistWithServer() {
            if (jamId && jamSocket && jamSocket.readyState === WebSocket.OPEN) {
                jamSocket.send(JSON.stringify({ type: 'playlist_update', playlist: currentPlaylist.map(slimSong) }));
            }
        }

        function renderPlaylistToContainer(container, { showRemove = true, showIndex = false } = {}) {
            if (!container) return;
            container.innerHTML = '';
            if (!currentPlaylist.length) {
                container.innerHTML = '<li class="empty-state">Queue is empty — add from Trending or Search</li>';
                return;
            }

            const currentSongId = audioPlayer.currentSong ? audioPlayer.currentSong.id : null;
            currentSongIndex = currentSongId ? currentPlaylist.findIndex(s => s.id === currentSongId) : -1;

            currentPlaylist.forEach((song, idx) => {
                const li = document.createElement('li');
                li.className = 'playlist-item' + (idx === currentSongIndex ? ' current-song' : '');
                li.dataset.songId = song.id;
                const indexHtml = showIndex ? `<span class="queue-index">${idx + 1}</span>` : '';
                li.innerHTML = `
                    ${indexHtml}
                    <img src="${song.thumbnail || thumbUrl(song.video_id)}" alt="">
                    <div class="meta">
                        <p>${song.title}</p>
                        <span>${song.artist || 'YouTube'}</span>
                    </div>
                    ${showRemove ? `<button class="remove-song-button ctrl-btn" data-song-id="${song.id}" style="font-size:0.8rem"><i class="fas fa-times"></i></button>` : ''}
                `;
                container.appendChild(li);

                li.addEventListener('click', (e) => {
                    if (e.target.closest('.remove-song-button')) return;
                    currentSongIndex = idx;
                    isRotationMode = false;
                    playSong(currentPlaylist[currentSongIndex]);
                });
            });

            container.querySelectorAll('.remove-song-button').forEach(btn => {
                btn.addEventListener('click', (e) => {
                    e.stopPropagation();
                    removeSongFromPlaylist(e.currentTarget.dataset.songId);
                });
            });
        }

        function updateQueueCountBadge() {
            if (queueCountBadge) queueCountBadge.textContent = String(currentPlaylist.length);
        }

        function renderPlaylist() {
            renderPlaylistToContainer(playlistContainer, { showRemove: true, showIndex: true });
            renderPlaylistToContainer(playerQueueContainer, { showRemove: true, showIndex: true });
            updateQueueCountBadge();
        }

        function addSongToPlaylist(song) {
            if (currentPlaylist.some(s => s.id === song.id)) return;
            isRotationMode = false;
            currentPlaylist.push(buildYouTubeSong(song, getVideoIdFromSong(song)));
            renderPlaylist();
            syncPlaylistWithServer();
        }

        function removeSongFromPlaylist(songId) {
            const idx = currentPlaylist.findIndex(s => s.id === songId);
            if (idx === -1) return;

            const isRemovingCurrent = (currentSongIndex === idx);
            currentPlaylist.splice(idx, 1);

            if (isRemovingCurrent) {
                pauseSong();
                if (currentPlaylist.length > 0) {
                    currentSongIndex = idx % currentPlaylist.length;
                    playSong(currentPlaylist[currentSongIndex]);
                } else {
                    currentSongIndex = -1;
                    resetPlayerUI();
                }
            } else if (currentSongIndex > idx) {
                currentSongIndex--;
            }
            
            renderPlaylist();
            syncPlaylistWithServer();
        }
        
        function playNextSong() {
            if (!currentPlaylist.length) { resetPlayerUI(); return; }
            isRotationMode = false;
            playNextSkippingFailed();
            renderPlaylist();
        }

        async function playRandomByLanguage() {
            try {
                showLoadingIndicator(true);
                const lang = detectUserLanguage();
                let data;
                try {
                    data = await fetchJson(`/youtube/discover?lang=${encodeURIComponent(lang)}&limit=10`);
                } catch (e) {
                    data = { results: CLIENT_FALLBACK_TELUGU, language_label: 'Quick Play' };
                }
                if (!data.results || !data.results.length) {
                    data.results = CLIENT_FALLBACK_TELUGU;
                }

                isRotationMode = true;
                localStorage.setItem('autoplayEnabled', 'false');

                currentPlaylist = data.results.map(item => buildYouTubeSong(item, item.id));
                currentSongIndex = 0;
                renderPlaylist();
                syncPlaylistWithServer();
                await playSong(currentPlaylist[0]);
                switchTab('player');
                showToast(`Random ${data.language_label || lang.toUpperCase()} mix started`);
            } catch (error) {
                showToast(error.message);
            } finally {
                showLoadingIndicator(false);
            }
        }

        async function playNextAndRotate() {
            if (!currentPlaylist.length) return resetPlayerUI();

            const lastPlayedIndex = currentSongIndex;
            currentPlaylist.splice(lastPlayedIndex, 1);

            try {
                const lang = detectUserLanguage();
                const data = await fetchJson(`/youtube/discover?lang=${encodeURIComponent(lang)}&limit=5`, { retries: 0 });
                const existing = new Set(currentPlaylist.map(s => s.video_id));
                for (const item of (data.results || [])) {
                    if (!existing.has(item.id)) {
                        currentPlaylist.push(buildYouTubeSong(item, item.id));
                        break;
                    }
                }
            } catch (e) {
                console.warn('Could not fetch next random song', e);
            }

            if (!currentPlaylist.length) return resetPlayerUI();
            let idx = lastPlayedIndex >= currentPlaylist.length ? 0 : lastPlayedIndex;
            let tried = 0;
            while (tried < currentPlaylist.length) {
                const vid = getVideoIdFromSong(currentPlaylist[idx]);
                if (vid && !failedVideoIds.has(vid)) {
                    currentSongIndex = idx;
                    break;
                }
                idx = (idx + 1) % currentPlaylist.length;
                tried++;
            }
            if (tried >= currentPlaylist.length) {
                showToast('No more playable songs. Try Search or Paste Link.');
                return resetPlayerUI();
            }
            syncPlaylistWithServer();
            await playSong(currentPlaylist[currentSongIndex]);
            renderPlaylist();
        }

        function handleTrackEnded() {
            if (!currentPlaylist.length) {
                pauseSong();
                return;
            }
            if (isRotationMode) {
                playNextAndRotate();
                return;
            }
            if (!autoplayEnabled) {
                pauseSong();
                return;
            }
            if (jamId && jamSocket && jamSocket.readyState === WebSocket.OPEN) {
                jamSocket.send(JSON.stringify({ type: 'song_ended' }));
            } else {
                playNextSong();
            }
        }

        function clearPlaylist() {
            if (!currentPlaylist.length) return;
            if (!confirm('Clear the entire playlist?')) return;
            isRotationMode = false;
            currentPlaylist = [];
            currentSongIndex = -1;
            resetPlayerUI();
            renderPlaylist();
            syncPlaylistWithServer();
        }

        function toggleManagePlaylist() {
            if (!currentPlaylist.length) { showToast('Queue is empty'); return; }
            if (confirm('Clear entire queue?')) clearPlaylist();
        }

        function loadTrendingFromCache() {
            try {
                const raw = localStorage.getItem(TRENDING_CACHE_KEY);
                if (!raw) return null;
                const parsed = JSON.parse(raw);
                return Array.isArray(parsed) && parsed.length ? parsed : null;
            } catch (e) {
                return null;
            }
        }

        function saveTrendingCache(results) {
            try {
                localStorage.setItem(TRENDING_CACHE_KEY, JSON.stringify(results));
            } catch (e) {}
        }

        function renderTrendingResults(results) {
            trendingGrid.innerHTML = '';
            results.forEach(item => {
                const row = document.createElement('div');
                row.className = 'playlist-item';
                const vid = item.id || item.video_id;
                row.innerHTML = `
                    <img src="${item.thumbnail || thumbUrl(vid)}" alt="" loading="lazy">
                    <div class="meta">
                        <p>${item.title || 'Unknown'}</p>
                        <span>${item.artist || 'YouTube'}</span>
                    </div>
                    <span class="play-hint"><i class="fas fa-play-circle"></i></span>
                `;
                row.addEventListener('click', async () => {
                    const song = buildYouTubeSong(item, vid);
                    addSongToPlaylist(song);
                    currentSongIndex = currentPlaylist.length - 1;
                    await playSong(song);
                    switchTab('player');
                });
                trendingGrid.appendChild(row);
            });
        }

        async function loadTrending() {
            const lang = TRENDING_LANGUAGE;
            updateLanguageBadge(lang);
            const cached = loadTrendingFromCache();
            if (cached) {
                renderTrendingResults(cached);
            } else {
                trendingGrid.innerHTML = '<div class="skeleton" style="height:56px"></div><div class="skeleton" style="height:56px"></div><div class="skeleton" style="height:56px"></div>';
            }
            try {
                const data = await fetchJson(`/youtube/trending?lang=${encodeURIComponent(lang)}&limit=12`);
                if (data.results && data.results.length) {
                    saveTrendingCache(data.results);
                    renderTrendingResults(data.results);
                } else if (!cached) {
                    renderTrendingResults(CLIENT_FALLBACK_TELUGU);
                    showToast('Using quick play list');
                }
            } catch (e) {
                console.error('loadTrending', e);
                if (!cached) {
                    renderTrendingResults(CLIENT_FALLBACK_TELUGU);
                    showToast('Slow connection — quick play list loaded');
                }
            }
        }
        
        function resetPlayerUI() {
            audioPlayer.pause();
            if (ytPlayer && ytReady) ytPlayer.stopVideo();
            audioPlayer.currentSong = null;
            progressBar.value = 0;
            progressBar.style.setProperty('--progress', '0%');
            currentTimeSpan.textContent = '0:00';
            totalTimeSpan.textContent = '0:00';
            trackTitle.textContent = 'No song loaded';
            artistName.textContent = '';
            albumArt.src = 'https://placehold.co/128x128/CCCCCC/FFFFFF?text=No+Track';
            playPauseIcon.classList.remove('fa-pause');
            playPauseIcon.classList.add('fa-play');
            isPlaying = false;
            if(jamId) syncPlaylistWithServer();
        }

        // --- YouTube: search metadata only, playback via IFrame API in browser ---
        async function searchYouTube(query) {
            const data = await fetchJson(`/youtube/search?query=${encodeURIComponent(query)}`, { retries: 1 });
            return data.results || [];
        }

        async function playYouTubeAudio(videoId, immediate = false, item = null) {
            const youtubeSong = buildYouTubeSong(item || { title: 'YouTube Track', artist: 'YouTube' }, videoId);
            if (immediate) {
                addSongToPlaylist(youtubeSong);
                currentSongIndex = currentPlaylist.length - 1;
                await playSong(youtubeSong);
            } else {
                addSongToPlaylist(youtubeSong);
                showToast('Added to queue');
            }
        }

        function showLoadingIndicator(show) {
            let loader = document.getElementById('youtube-loader');
            if (show) {
                if (!loader) {
                    loader = document.createElement('div');
                    loader.id = 'youtube-loader';
                    loader.className = 'loader-overlay';
                    loader.innerHTML = '<div class="loader-card"><i class="fas fa-spinner fa-spin" style="color:#60a5fa"></i><p style="margin:0.5rem 0 0">Loading audio…</p></div>';
                    document.body.appendChild(loader);
                }
            } else if (loader) {
                loader.remove();
            }
        }

        // --- Unified Search Functions ---
        function openUnifiedSearchModal() {
            unifiedSearchModal.classList.remove('hidden');
            unifiedSearchInput.value = '';
            unifiedSearchResults.innerHTML = '<p class="text-gray-500 text-center py-4">Search YouTube or paste a link...</p>';
            unifiedSearchInput.focus();
        }

        function closeUnifiedSearchModal() {
            unifiedSearchModal.classList.add('hidden');
        }

        async function performUnifiedSearch() {
            const query = unifiedSearchInput.value.trim();
            if (!query) return;
            unifiedSearchResults.innerHTML = '<p class="text-center py-4"><i class="fas fa-spinner fa-spin mr-2"></i>Searching...</p>';

            const directVideoId = extractYouTubeVideoId(query);
            if (directVideoId) {
                unifiedSearchResults.innerHTML = '';
                const item = { id: directVideoId, video_id: directVideoId, title: 'YouTube Video', artist: 'YouTube', thumbnail: `https://i.ytimg.com/vi/${directVideoId}/hqdefault.jpg` };
                unifiedSearchResults.appendChild(createSearchResultItem(item));
                return;
            }

            try {
                const youtubeResults = await searchYouTube(query);
                unifiedSearchResults.innerHTML = '';
                if (!youtubeResults.length) {
                    unifiedSearchResults.innerHTML = '<p class="text-center py-4">No results found</p>';
                    return;
                }

                const header = document.createElement('div');
                header.className = 'text-sm font-semibold text-gray-700 mb-2';
                header.textContent = 'YouTube Results';
                unifiedSearchResults.appendChild(header);
                youtubeResults.forEach(video => unifiedSearchResults.appendChild(createSearchResultItem(video)));
            } catch (error) {
                unifiedSearchResults.innerHTML = '<p class="text-red-500 text-center py-4">Search failed.</p>';
            }
        }

        function createSearchResultItem(item) {
            const resultDiv = document.createElement('div');
            resultDiv.className = 'playlist-item';
            const vid = item.id || item.video_id;

            const img = document.createElement('img');
            img.src = item.thumbnail || `https://i.ytimg.com/vi/${vid}/hqdefault.jpg`;
            img.alt = '';

            const meta = document.createElement('div');
            meta.className = 'meta';
            meta.style.cursor = 'pointer';
            const title = document.createElement('p');
            title.textContent = item.title || 'Unknown';
            const artist = document.createElement('span');
            artist.textContent = item.artist || 'YouTube';
            meta.appendChild(title);
            meta.appendChild(artist);

            const addButton = document.createElement('button');
            addButton.className = 'add-search-result action-btn btn-primary';
            addButton.style.cssText = 'width:auto;padding:0.35rem 0.6rem;font-size:0.7rem';
            addButton.textContent = 'Add';

            resultDiv.appendChild(img);
            resultDiv.appendChild(meta);
            resultDiv.appendChild(addButton);

            addButton.addEventListener('click', (e) => {
                e.stopPropagation();
                addSongToPlaylist(buildYouTubeSong(item, vid));
                addButton.textContent = 'Added';
                addButton.disabled = true;
                showToast('Added to queue');
            });

            meta.addEventListener('click', () => {
                playYouTubeAudio(vid, true, item);
                closeUnifiedSearchModal();
            });
            return resultDiv;
        }

        // --- Event listeners ---
        playPauseButton.addEventListener('click', togglePlayPause);
        startProgressTimer();

        progressBar.addEventListener('mousedown', () => { isSeeking = true; });
        progressBar.addEventListener('mouseup', () => { isSeeking = false; });
        progressBar.addEventListener('input', () => {
            if (!isSeeking || isNaN(audioPlayer.duration)) return;
            const seekTime = (progressBar.value / 100) * audioPlayer.duration;
            currentTimeSpan.textContent = formatTime(seekTime);
        });
        progressBar.addEventListener('change', () => {
            if (isNaN(audioPlayer.duration)) return;
            const seekTime = (progressBar.value / 100) * audioPlayer.duration;
            audioPlayer.currentTime = seekTime;
            if (jamId && jamSocket && jamSocket.readyState === WebSocket.OPEN) {
                jamSocket.send(JSON.stringify({ type: 'seek', position: seekTime }));
                broadcastPlaybackState();
            }
        });

        volumeBar.addEventListener('input', (e) => audioPlayer.volume = e.target.value / 100);

        nextButton.addEventListener('click', () => {
            if (!currentPlaylist.length) return;
            if (isRotationMode) playNextAndRotate();
            else playNextSong();
        });
        rewindButton.addEventListener('click', () => {
            const newTime = Math.max(0, audioPlayer.currentTime - 10);
            audioPlayer.currentTime = newTime;
            if (jamId && jamSocket) jamSocket.send(JSON.stringify({ type: 'seek', position: newTime }));
        });
        forwardButton.addEventListener('click', () => {
            const newTime = Math.min(audioPlayer.duration || 0, audioPlayer.currentTime + 10);
            audioPlayer.currentTime = newTime;
            if (jamId && jamSocket) jamSocket.send(JSON.stringify({ type: 'seek', position: newTime }));
        });

        playRandomButton.addEventListener('click', playRandomByLanguage);
        if (playRandomButtonPlayer) playRandomButtonPlayer.addEventListener('click', playRandomByLanguage);
        pasteYoutubeButton.addEventListener('click', async () => {
            const link = prompt('Paste a YouTube URL or video ID:');
            if (!link) return;
            const videoId = extractYouTubeVideoId(link);
            if (!videoId) {
                showToast('Invalid YouTube link.');
                return;
            }
            await playYouTubeAudio(videoId, true);
            switchTab('player');
        });
        managePlaylistButton.addEventListener('click', toggleManagePlaylist);
        if (managePlaylistButtonPlayer) managePlaylistButtonPlayer.addEventListener('click', toggleManagePlaylist);
        showAddOptionsButton.addEventListener('click', openUnifiedSearchModal);

        // Unified search event listeners
        unifiedSearchButton.addEventListener('click', performUnifiedSearch);
        unifiedSearchInput.addEventListener('keypress', (e) => { if (e.key === 'Enter') performUnifiedSearch(); });
        closeSearchModal.addEventListener('click', closeUnifiedSearchModal);
        doneSearchButton.addEventListener('click', closeUnifiedSearchModal);

        sendChatButton.addEventListener('click', () => {
            const msg = chatInput.value.trim();
            if (!msg || msg.length > 500) return;
            if (jamSocket && jamSocket.readyState === WebSocket.OPEN) {
                jamSocket.send(JSON.stringify({ type: 'chat_message', message: msg }));
                chatInput.value = '';
            }
        });

        chatInput.addEventListener('keypress', (e) => { if (e.key === 'Enter') sendChatButton.click(); });
        jamCopyLink.addEventListener('click', () => {
            navigator.clipboard.writeText(jamLinkInput.value)
                .then(() => {
                    jamCopyLink.innerHTML = '<i class="fas fa-check"></i>';
                    setTimeout(()=>{ jamCopyLink.innerHTML = '<i class="fas fa-copy"></i>'; }, 2000);
                });
        });
        cancelReconnectButton.addEventListener('click', cancelReconnect);
        jamToggle.addEventListener('click', () => jamId ? endJamSession() : startJamSession());

        document.querySelectorAll('.nav-btn').forEach(btn => {
            btn.addEventListener('click', () => switchTab(btn.dataset.tab));
        });
        autoplayToggle.addEventListener('click', toggleAutoplay);

        document.addEventListener('DOMContentLoaded', () => {
            applyLowBandwidthMode();
            bootYouTubePlayer();
            resetPlayerUI();
            renderPlaylist();
            updateLanguageBadge();
            loadTrending();
            updateSyncStatus(false);
            volumeBar.value = Math.round((audioPlayer.volume || 1) * 100);
            volumeBar.style.setProperty('--volume', volumeBar.value + '%');
            const savedAutoplay = localStorage.getItem('autoplayEnabled');
            if (savedAutoplay === 'true') {
                autoplayEnabled = true;
                autoplayToggle.classList.add('active');
            }
            const params = new URLSearchParams(window.location.search);
            const jamParam = params.get('jam');
            if (jamParam) joinJamSession(jamParam);

            if (syncInterval) clearInterval(syncInterval);
            syncInterval = setInterval(sendPlayerStateUpdate, getSyncIntervalMs());
            const net = navigator.connection || navigator.mozConnection || navigator.webkitConnection;
            if (net && net.addEventListener) {
                net.addEventListener('change', () => {
                    applyLowBandwidthMode();
                    clearInterval(syncInterval);
                    syncInterval = setInterval(sendPlayerStateUpdate, getSyncIntervalMs());
                });
            }
        });
    </script>
</body>
</html>
"""

# ----------------------------
# Run with Uvicorn when executed directly
# ----------------------------
if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 8000))
    
    # This is the correct way to run uvicorn programmatically

    uvicorn.run("app:app",port=port, reload=True)




