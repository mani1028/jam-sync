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
active_jams: Dict[str, Dict] = {}  # in-memory jam sessions
SYNC_THROTTLE_SEC = 2.5  # low-bandwidth sync interval
_api_cache: Dict[str, tuple] = {}  # key -> (expires_at, payload)
CACHE_TTL_SEC = 300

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
    "te": ("Telugu", ["telugu songs latest", "telugu hit songs", "tollywood songs"]),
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
    "te": ("Telugu Trending", ["telugu trending songs", "telugu viral songs", "tollywood trending"]),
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

YDL_OPTS = {
    'format': 'bestaudio/best',
    'noplaylist': True,
    'quiet': True,
    'no_warnings': True,
    'default_search': 'auto',
    'source_address': '0.0.0.0',
    'extract_flat': False,
    'nocheckcertificate': True,
    'ignoreerrors': True,
    'logtostderr': False,
    'prefer_ffmpeg': True,
    'geo_bypass': True,
    'geo_bypass_country': 'US',
    # Do not force postprocessors in streaming endpoints (we only extract URLs)
}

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

def youtube_thumbnail(video_id: str) -> str:
    return f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"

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

# ----------------------------
# Routes (continued)
# ----------------------------
@app.get("/health")
async def health():
    return JSONResponse({
        "status": "ok",
        "active_jams": len(active_jams),
        "service": "JamSync",
    })

# ----------------------------
# Routes (continued)
# ----------------------------
@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return Response(status_code=204)

@app.get("/", response_class=HTMLResponse)
async def index():
    return HTMLResponse(content=frontend_html, status_code=200)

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
        results = search_youtube_entries(query, count=12)
        return JSONResponse({"results": results})
    except Exception:
        logger.exception("YouTube search error")
        return JSONResponse({"error": "Search failed"}, status_code=500)

def collect_language_results(lang_map: dict, code: str, limit: int) -> tuple:
    if code not in lang_map:
        code = "en"
    label, queries = lang_map[code]
    random.shuffle(queries)
    collected = []
    seen = set()
    for query in queries:
        for entry in search_youtube_entries(query, count=25):
            if entry["id"] in seen:
                continue
            seen.add(entry["id"])
            collected.append(entry)
            if len(collected) >= limit * 3:
                break
        if len(collected) >= limit * 3:
            break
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
        label, results = collect_language_results(TRENDING_QUERIES, code, limit)
        payload = {"language": code, "language_label": label, "results": results}
        if results:
            cache_set(cache_key, payload)
        return JSONResponse(payload)
    except Exception:
        logger.exception("YouTube trending error")
        if cached:
            return JSONResponse(cached)
        return JSONResponse({"error": "Trending failed", "results": []}, status_code=200)

@app.get("/youtube/discover")
async def youtube_discover(
    lang: str = Query("en", min_length=2, max_length=5),
    limit: int = Query(10, ge=3, le=20),
):
    """Discover songs for a language — used by Random Play."""
    try:
        code = normalize_language(lang)
        label, results = collect_language_results(LANGUAGE_DISCOVERY, code, limit)
        return JSONResponse({
            "language": code,
            "language_label": label,
            "results": results,
        })
    except Exception:
        logger.exception("YouTube discover error")
        return JSONResponse({"error": "Discover failed"}, status_code=500)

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
# YouTube streaming endpoint (robust)
# ----------------------------
def _pick_best_audio_url(info: dict) -> Optional[str]:
    """
    Given yt_dlp extracted info, attempt to find a stable audio-only URL.
    Preference order:
      1. info.get('url') (may be direct media URL attached by extractors)
      2. info.get('requested_formats') (like dash manifest)
      3. info.get('formats') filtered for audio-only formats (vcodec == 'none')
      4. any format with acodec != 'none'
    Returns the URL string or None.
    """
    # 1) direct url on info
    if info.get('url'):
        return info['url']

    # 2) requested_formats
    if info.get('requested_formats') and isinstance(info['requested_formats'], list):
        audio_candidates = [f for f in info['requested_formats'] if f.get('acodec') != 'none']
        if audio_candidates:
            # prefer highest abr
            audio_candidates.sort(key=lambda f: f.get('abr') or f.get('bitrate') or 0, reverse=True)
            return audio_candidates[0].get('url')

    # 3) formats list
    if info.get('formats') and isinstance(info['formats'], list):
        # prefer audio-only formats (no video codec)
        audio_only = [f for f in info['formats'] if f.get('acodec') != 'none' and (f.get('vcodec') in (None, '', 'none'))]
        if audio_only:
            audio_only.sort(key=lambda f: f.get('abr') or f.get('tbr') or 0, reverse=True)
            return audio_only[0].get('url')
        # fallback: any format with audio
        audio_with_video = [f for f in info['formats'] if f.get('acodec') != 'none']
        if audio_with_video:
            audio_with_video.sort(key=lambda f: f.get('abr') or f.get('tbr') or 0, reverse=True)
            return audio_with_video[0].get('url')

    return None

@app.get("/youtube/stream/{video_id}")
async def youtube_stream(video_id: str):
    """Get audio-only streaming URL for YouTube video."""
    # Sanity check for video_id
    if not video_id or len(video_id.strip()) == 0:
        raise HTTPException(status_code=400, detail="Missing video id")

    tried_opts = []
    # Try an ordered list of yt-dlp options to increase chance of success across hosts
    attempts = [
        {
            **_base_ydl_opts(),
            'format': 'bestaudio[ext=m4a]/bestaudio/best',
            'extract_flat': False,
            'nocheckcertificate': True,
            'prefer_ffmpeg': True,
            'geo_bypass': True,
            'geo_bypass_country': 'US',
        },
        {**_base_ydl_opts(), **YDL_OPTS},
    ]

    for ydl_opts in attempts:
        tried_opts.append(ydl_opts)
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                # extract_info sometimes raises; catch and try next options
                info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
                if not info:
                    continue

                audio_url = _pick_best_audio_url(info)
                if not audio_url:
                    # sometimes yt-dlp stores final urls in 'url' of formats/first format
                    # as a last-ditch, try the first format entry
                    if info.get('formats'):
                        f0 = info['formats'][0]
                        audio_url = f0.get('url')

                if not audio_url:
                    continue

                # Append simple cache-busting parameter
                audio_url = audio_url + (('&' in audio_url or '?' in audio_url) and f'&_={int(time.time())}' or f'?_={int(time.time())}')

                return JSONResponse({
                    "video_id": video_id,
                    "url": audio_url,
                    "title": info.get('title', 'Unknown Title'),
                    "duration": info.get('duration', 0),
                    "thumbnail": info.get('thumbnail'),
                    "artist": info.get('uploader', 'Unknown Artist'),
                    "source": "youtube"
                })
        except yt_dlp.utils.DownloadError:
            logger.exception("yt_dlp DownloadError while fetching info; will retry with next options.")
            continue
        except Exception:
            logger.exception("Unexpected error while extracting YouTube info; trying fallback options.")
            continue

    # If we get here, all attempts failed
    logger.error("All yt-dlp attempts failed for video_id=%s", video_id)
    raise HTTPException(status_code=500, detail="Failed to get audio stream from YouTube (yt-dlp failed)")

# ----------------------------
# WebSocket & Jam endpoints
# (kept largely intact from your original file)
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
                if nowt - jam.get("last_update_time", 0) < SYNC_THROTTLE_SEC:
                    continue
                jam["last_update_time"] = nowt
                jam["is_playing"] = data.get("is_playing", jam["is_playing"])
                jam["position"] = float(data.get("position", jam["position"] or 0.0))
                if "volume" in data:
                    jam["volume"] = float(data.get("volume", jam.get("volume", 1.0)))
                await broadcast_to_all(jam_id, {
                    "type": "sync",
                    "is_playing": jam["is_playing"],
                    "position": jam["position"],
                    "actor": actor,
                })

            elif typ == "song_change":
                jam["current_song"] = data.get("song")
                jam["is_playing"] = True
                jam["position"] = 0.0
                await broadcast_to_all(jam_id, {
                    "type": "song_change",
                    "song": jam["current_song"],
                    "is_playing": True,
                    "position": 0.0,
                    "actor": actor,
                })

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
                        "position": 0.0
                    })
                await broadcast_to_all(jam_id, {"type": "playlist_update", "playlist": jam["playlist"], "actor": actor})

            elif typ == "seek":
                jam["position"] = float(data.get("position", jam.get("position", 0.0)))
                await broadcast_to_all(jam_id, {"type": "seek", "position": jam["position"], "actor": actor})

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
                            "position": 0.0
                        })
                    else:
                        jam["current_song"] = None
                        jam["is_playing"] = False
                        jam["position"] = 0.0
                        await broadcast_to_all(jam_id, {
                            "type": "song_change",
                            "song": None,
                            "is_playing": False,
                            "position": 0.0
                        })
                else:
                    jam["current_song"] = None
                    jam["is_playing"] = False
                    jam["position"] = 0.0
                    await broadcast_to_all(jam_id, {
                        "type": "song_change",
                        "song": None,
                        "is_playing": False,
                        "position": 0.0
                    })

            elif typ == "sync_request":
                await send_compressed(websocket, {
                    "type": "sync",
                    "song": jam.get("current_song"),
                    "is_playing": jam.get("is_playing", False),
                    "position": jam.get("position", 0.0),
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
    <script src="https://cdn.tailwindcss.com"></script>
    <script src="https://cdnjs.cloudflare.com/ajax/libs/pako/2.1.0/pako.min.js"></script>
    <script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=ca-pub-8346311897787343"
     crossorigin="anonymous"></script>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;600;700&display=swap" rel="stylesheet">
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.0.0-beta3/css/all.min.css">
    <style>
        :root {
            --bg: #0f1117;
            --card: #1a1d27;
            --card2: #222633;
            --text: #f3f4f6;
            --muted: #9ca3af;
            --accent: #6366f1;
            --accent2: #8b5cf6;
            --success: #10b981;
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
        }
        .app-shell {
            max-width: 480px;
            margin: 0 auto;
            min-height: 100dvh;
            display: flex;
            flex-direction: column;
            padding-bottom: calc(var(--nav-h) + env(safe-area-inset-bottom));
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
            background: rgba(15,17,23,0.92);
            backdrop-filter: blur(12px);
            border-bottom: 1px solid #2a2f3d;
        }
        .app-header h1 {
            font-size: 1.125rem;
            font-weight: 700;
            margin: 0;
            background: linear-gradient(90deg, #a5b4fc, #c4b5fd);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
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
        }
        .sync-dot {
            width: 8px;
            height: 8px;
            border-radius: 50%;
            background: #6b7280;
        }
        .sync-dot.live { background: var(--success); box-shadow: 0 0 8px var(--success); }
        .app-main { flex: 1; padding: 0.75rem; }
        .tab-panel { display: none; }
        .tab-panel.active { display: block; }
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
            background: #312e81;
            color: #c7d2fe;
            padding: 0.15rem 0.5rem;
            border-radius: 999px;
        }
        .trending-grid {
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 0.65rem;
        }
        .trend-card {
            background: var(--card);
            border: 1px solid #2a2f3d;
            border-radius: 0.75rem;
            overflow: hidden;
            cursor: pointer;
            transition: transform 0.15s, border-color 0.15s;
            touch-action: manipulation;
        }
        .trend-card:active { transform: scale(0.98); border-color: var(--accent); }
        .trend-card img {
            width: 100%;
            aspect-ratio: 16/10;
            object-fit: cover;
            display: block;
            background: #111;
        }
        .trend-card .info { padding: 0.5rem; }
        .trend-card .title {
            font-size: 0.75rem;
            font-weight: 600;
            line-height: 1.3;
            display: -webkit-box;
            -webkit-line-clamp: 2;
            -webkit-box-orient: vertical;
            overflow: hidden;
        }
        .trend-card .artist {
            font-size: 0.65rem;
            color: var(--muted);
            margin-top: 0.2rem;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }
        .player-card {
            background: var(--card);
            border: 1px solid #2a2f3d;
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
            background: #374151;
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
            background: linear-gradient(to right, var(--accent) var(--progress, 0%), #374151 var(--progress, 0%));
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
            box-shadow: 0 8px 24px rgba(99,102,241,0.4);
        }
        .ctrl-btn.active { color: var(--success); }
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
        .btn-secondary { background: var(--card2); color: var(--text); border: 1px solid #2a2f3d; }
        .btn-danger { background: #7f1d1d; color: #fecaca; }
        .btn-row { display: flex; gap: 0.5rem; margin-top: 0.75rem; }
        .btn-row .action-btn { flex: 1; }
        .playlist-item {
            display: flex;
            align-items: center;
            gap: 0.65rem;
            padding: 0.65rem;
            background: var(--card);
            border: 1px solid #2a2f3d;
            border-radius: 0.75rem;
            margin-bottom: 0.5rem;
            cursor: pointer;
            touch-action: manipulation;
        }
        .playlist-item.current-song { border-color: var(--accent); background: #1e1b4b; }
        .playlist-item img { width: 44px; height: 44px; border-radius: 0.5rem; object-fit: cover; }
        .playlist-item .meta { flex: 1; min-width: 0; }
        .playlist-item .meta p { margin: 0; font-size: 0.8rem; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .playlist-item .meta span { font-size: 0.7rem; color: var(--muted); }
        .jam-card {
            background: var(--card);
            border: 1px solid #2a2f3d;
            border-radius: 1rem;
            padding: 1rem;
        }
        .participant-badge {
            display: inline-flex;
            align-items: center;
            background: #1e1b4b;
            color: #c7d2fe;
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
            background: rgba(26,29,39,0.96);
            backdrop-filter: blur(12px);
            border-top: 1px solid #2a2f3d;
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
        .nav-btn.active { color: #a5b4fc; }
        #youtube-player-wrap { position: absolute; width: 1px; height: 1px; overflow: hidden; opacity: 0; }
        #toast-container { position: fixed; bottom: calc(var(--nav-h) + 1rem); left: 50%; transform: translateX(-50%); width: calc(100% - 2rem); max-width: 440px; z-index: 60; }
        .toast { background: #111827; color: white; padding: 0.75rem 1rem; border-radius: 0.75rem; margin-top: 0.5rem; font-size: 0.8rem; box-shadow: 0 10px 30px rgba(0,0,0,0.3); }
        .modal-overlay {
            position: fixed; inset: 0; background: rgba(0,0,0,0.7);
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
        .skeleton {
            background: linear-gradient(90deg, #222633 25%, #2a2f3d 50%, #222633 75%);
            background-size: 200% 100%;
            animation: shimmer 1.2s infinite;
            border-radius: 0.75rem;
            height: 120px;
        }
        @keyframes shimmer { 0% { background-position: 200% 0; } 100% { background-position: -200% 0; } }
        .reconnecting { animation: pulse 2s infinite; }
        @keyframes pulse { 0%,100% { opacity: 1; } 50% { opacity: 0.5; } }
        .empty-state { text-align: center; color: var(--muted); padding: 2rem 1rem; font-size: 0.875rem; }
        .hidden { display: none !important; }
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
        <h1>JamSync</h1>
        <div class="sync-pill">
            <span id="sync-dot" class="sync-dot"></span>
            <span id="sync-status-text">Offline</span>
        </div>
    </header>

    <main class="app-main">
        <section id="tab-home" class="tab-panel active">
            <h2 class="section-title">
                <span>Trending Now</span>
                <span id="language-badge" class="lang-badge">EN</span>
            </h2>
            <div id="trending-grid" class="trending-grid">
                <div class="skeleton"></div><div class="skeleton"></div>
                <div class="skeleton"></div><div class="skeleton"></div>
            </div>
            <div class="btn-row" style="margin-top:1rem">
                <button id="play-random-button" class="action-btn btn-primary">
                    <i class="fas fa-random"></i> Random Mix
                </button>
            </div>
        </section>

        <section id="tab-player" class="tab-panel">
            <div class="player-card">
                <div class="album-wrap">
                    <img id="album-art" src="https://placehold.co/400x400/312e81/c7d2fe?text=JamSync" alt="Album Art">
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
                    <button id="paste-youtube-button" class="action-btn btn-secondary"><i class="fab fa-youtube"></i> Paste Link</button>
                    <button id="show-add-options-button" class="action-btn btn-secondary"><i class="fas fa-search"></i> Search</button>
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
                        <input type="text" id="jam-link-input" readonly style="flex:1;background:var(--card2);border:1px solid #2a2f3d;border-radius:0.5rem;padding:0.5rem;color:var(--text);font-size:0.75rem">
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
                        <input type="text" id="chat-input" placeholder="Message..." style="flex:1;background:var(--card2);border:1px solid #2a2f3d;border-radius:0.5rem;padding:0.6rem;color:var(--text);font-size:0.85rem">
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
                       style="flex:1;background:var(--card2);border:1px solid #2a2f3d;border-radius:0.5rem;padding:0.65rem;color:var(--text)">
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
        const nextButton = document.getElementById('next-button');
        const rewindButton = document.getElementById('rewind-button');
        const forwardButton = document.getElementById('forward-button');
        const autoplayToggle = document.getElementById('autoplay-toggle');
        const playRandomButton = document.getElementById('play-random-button');
        const languageBadge = document.getElementById('language-badge');
        const pasteYoutubeButton = document.getElementById('paste-youtube-button');
        const showAddOptionsButton = document.getElementById('show-add-options-button');
        const managePlaylistButton = document.getElementById('manage-playlist-button');
        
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

        function onYTStateChange(event) {
            if (event.data === YT.PlayerState.PLAYING) {
                isPlaying = true;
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
            }
        }

        function onYTError(event) {
            console.warn('YouTube player error', event && event.data);
            showToast('Cannot play this video. Trying next...');
            if (autoplayEnabled) setTimeout(() => isRotationMode ? playNextAndRotate() : playNextSong(), 800);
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

        function detectUserLanguage() {
            return (navigator.language || 'en').split('-')[0].toLowerCase();
        }

        function updateLanguageBadge() {
            userLanguage = detectUserLanguage();
            languageBadge.textContent = userLanguage.toUpperCase();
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
                thumbnail: item.thumbnail || `https://i.ytimg.com/vi/${id}/hqdefault.jpg`,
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

        function updateNowPlayingUI(song) {
            audioPlayer.currentSong = song;
            trackTitle.textContent = song.title;
            artistName.textContent = song.artist || 'YouTube';
            albumArt.src = song.thumbnail || `https://i.ytimg.com/vi/${song.video_id}/hqdefault.jpg`;
            document.querySelectorAll('.playlist-item').forEach(item => item.classList.remove('current-song'));
            const currentPlaylistItem = document.querySelector(`[data-song-id="${song.id}"]`);
            if (currentPlaylistItem) {
                currentPlaylistItem.classList.add('current-song');
                currentPlaylistItem.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
            }
        }

        function loadYouTubeVideo(song, seekTime = 0, autoPlay = true) {
            const videoId = getVideoIdFromSong(song);
            if (!videoId) throw new Error('Missing YouTube video id');
            const normalized = buildYouTubeSong(song, videoId);
            updateNowPlayingUI(normalized);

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
                    jamSocket.send(JSON.stringify({ type: "song_change", song: normalized }));
                }
                switchTab('player');
            } catch (error) {
                console.error("Failed to play song:", error);
                showToast('Failed to play: ' + error.message);
            } finally {
                showLoadingIndicator(false);
            }
        }


        function pauseSong() {
            audioPlayer.pause();
            playPauseIcon.classList.remove('fa-pause');
            playPauseIcon.classList.add('fa-play');
            isPlaying = false;
            
            if (jamId && jamSocket && jamSocket.readyState === WebSocket.OPEN) {
                jamSocket.send(JSON.stringify({
                    type: "player_state_update",
                    is_playing: false,
                    position: audioPlayer.currentTime
                }));
            }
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
                
                if (jamId && jamSocket && jamSocket.readyState === WebSocket.OPEN) {
                    jamSocket.send(JSON.stringify({
                        type: "player_state_update",
                        is_playing: true,
                        position: audioPlayer.currentTime
                    }));
                }
            }
        }

        function updateProgressBar() {
            if (isSeeking) return; // Don't update UI if user is dragging the slider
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
                        song: audioPlayer.currentSong,
                        playlist: currentPlaylist,
                        is_playing: isPlaying,
                        position: audioPlayer.currentTime,
                        volume: audioPlayer.volume
                    }));
                } else {
                    jamSocket.send(JSON.stringify({ type: 'sync_request' }));
                }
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
                        handleSyncMessage(data);
                        break;
                        
                    case 'song_change':
                        handleSongChange(data);
                        break;
                        
                    case 'playlist_update':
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
                        if (data.position !== undefined) {
                            audioPlayer.currentTime = data.position;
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
            if (jamId && jamSocket && jamSocket.readyState === WebSocket.OPEN && isPlaying) {
                jamSocket.send(JSON.stringify({
                    type: "player_state_update",
                    is_playing: isPlaying,
                    position: audioPlayer.currentTime
                }));
            }
        }

        function handleSyncMessage(data) {
            if (data.song && (!audioPlayer.currentSong || data.song.id !== audioPlayer.currentSong.id)) {
                handleSongChange(data);
                return;
            }
            
            if (data.is_playing && audioPlayer.paused) {
                audioPlayer.play().catch(err => {});
                playPauseIcon.classList.remove('fa-play');
                playPauseIcon.classList.add('fa-pause');
                isPlaying = true;
            } else if (!data.is_playing && !audioPlayer.paused) {
                audioPlayer.pause();
                playPauseIcon.classList.remove('fa-pause');
                playPauseIcon.classList.add('fa-play');
                isPlaying = false;
            }
            
            // Only seek if the difference is significant, to avoid jitter
            if (Math.abs((audioPlayer.currentTime || 0) - (data.position || 0)) > 2.0) {
                audioPlayer.currentTime = data.position || 0;
            }
            
            if (typeof data.volume !== 'undefined' && Math.abs(audioPlayer.volume - data.volume) > 0.05) {
                audioPlayer.volume = data.volume;
                volumeBar.value = Math.round(audioPlayer.volume * 100);
            }
            if (data.actor && data.actor !== username) {
                showToast(data.actor + ' updated playback');
            }
        }

        async function handleSongChange(data) {
            if (!data.song) {
                resetPlayerUI();
                return;
            }
            try {
                showLoadingIndicator(true);
                loadYouTubeVideo(data.song, data.position || 0, !!data.is_playing);
                isPlaying = !!data.is_playing;
                playPauseIcon.className = `fas ${isPlaying ? 'fa-pause' : 'fa-play'} text-xl md:text-2xl`;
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
                handleSongChange({
                    song: data.current_song,
                    is_playing: data.is_playing,
                    position: data.position
                });
            }
            if (typeof data.volume !== 'undefined') {
                audioPlayer.volume = data.volume;
                volumeBar.value = Math.round(audioPlayer.volume * 100);
                volumeBar.style.setProperty('--volume', volumeBar.value + '%');
            }
        }

        function syncPlaylistWithServer() {
            if (jamId && jamSocket && jamSocket.readyState === WebSocket.OPEN) {
                jamSocket.send(JSON.stringify({ type: 'playlist_update', playlist: currentPlaylist }));
            }
        }

        function renderPlaylist() {
            playlistContainer.innerHTML = '';
            if (!currentPlaylist.length) {
                playlistContainer.innerHTML = '<li class="empty-state">Queue is empty — pick from Trending</li>';
                return;
            }

            const currentSongId = audioPlayer.currentSong ? audioPlayer.currentSong.id : null;
            currentSongIndex = currentSongId ? currentPlaylist.findIndex(s => s.id === currentSongId) : -1;

            currentPlaylist.forEach((song, idx) => {
                const li = document.createElement('li');
                li.className = 'playlist-item' + (idx === currentSongIndex ? ' current-song' : '');
                li.dataset.songId = song.id;
                li.innerHTML = `
                    <img src="${song.thumbnail || 'https://i.ytimg.com/vi/' + song.video_id + '/hqdefault.jpg'}" alt="">
                    <div class="meta">
                        <p>${song.title}</p>
                        <span>${song.artist || 'YouTube'}</span>
                    </div>
                    <button class="remove-song-button ctrl-btn" data-song-id="${song.id}" style="font-size:0.8rem"><i class="fas fa-times"></i></button>
                `;
                playlistContainer.appendChild(li);

                li.addEventListener('click', (e) => {
                    if (e.target.closest('.remove-song-button')) return;
                    currentSongIndex = idx;
                    isRotationMode = false;
                    playSong(currentPlaylist[currentSongIndex]);
                });
            });

            document.querySelectorAll('.remove-song-button').forEach(btn => {
                btn.addEventListener('click', (e) => {
                    e.stopPropagation();
                    removeSongFromPlaylist(e.currentTarget.dataset.songId);
                });
            });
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
            currentSongIndex = (currentSongIndex + 1) % currentPlaylist.length;
            playSong(currentPlaylist[currentSongIndex]);
            renderPlaylist();
        }

        async function playRandomByLanguage() {
            try {
                showLoadingIndicator(true);
                const lang = detectUserLanguage();
                const response = await fetch(`/youtube/discover?lang=${encodeURIComponent(lang)}&limit=12`);
                if (!response.ok) throw new Error('Could not load songs for your language');
                const data = await response.json();
                if (!data.results || !data.results.length) throw new Error('No songs found');

                isRotationMode = true;
                autoplayEnabled = true;
                autoplayToggle.classList.add('active');
                autoplayToggle.title = 'Autoplay: ON';
                localStorage.setItem('autoplayEnabled', 'true');

                currentPlaylist = data.results.map(item => buildYouTubeSong(item, item.id));
                currentSongIndex = 0;
                renderPlaylist();
                syncPlaylistWithServer();
                await playSong(currentPlaylist[0]);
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
                const response = await fetch(`/youtube/discover?lang=${encodeURIComponent(lang)}&limit=5`);
                const data = await response.json();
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
            currentSongIndex = lastPlayedIndex >= currentPlaylist.length ? 0 : lastPlayedIndex;
            syncPlaylistWithServer();
            await playSong(currentPlaylist[currentSongIndex]);
            renderPlaylist();
        }

        function handleTrackEnded() {
            if (!autoplayEnabled || !currentPlaylist.length) {
                pauseSong();
                return;
            }
            if (isRotationMode) {
                playNextAndRotate();
            } else if (jamId && jamSocket && jamSocket.readyState === WebSocket.OPEN) {
                jamSocket.send(JSON.stringify({ type: 'song_ended' }));
            } else if (!jamId) {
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

        async function loadTrending() {
            const lang = detectUserLanguage();
            updateLanguageBadge();
            trendingGrid.innerHTML = '<div class="skeleton"></div><div class="skeleton"></div><div class="skeleton"></div><div class="skeleton"></div>';
            try {
                const controller = new AbortController();
                const timer = setTimeout(() => controller.abort(), 45000);
                const res = await fetch(`/youtube/trending?lang=${encodeURIComponent(lang)}&limit=12`, { signal: controller.signal });
                clearTimeout(timer);
                const data = await res.json();
                trendingGrid.innerHTML = '';
                if (!data.results || !data.results.length) {
                    trendingGrid.innerHTML = '<p class="empty-state">No trending found. Tap Random Mix or Search.</p>';
                    return;
                }
                data.results.forEach(item => {
                    const card = document.createElement('div');
                    card.className = 'trend-card';
                    const img = document.createElement('img');
                    img.src = item.thumbnail || `https://i.ytimg.com/vi/${item.id}/hqdefault.jpg`;
                    img.alt = '';
                    img.loading = 'lazy';
                    const info = document.createElement('div');
                    info.className = 'info';
                    const title = document.createElement('div');
                    title.className = 'title';
                    title.textContent = item.title || 'Unknown';
                    const artist = document.createElement('div');
                    artist.className = 'artist';
                    artist.textContent = item.artist || 'YouTube';
                    info.appendChild(title);
                    info.appendChild(artist);
                    card.appendChild(img);
                    card.appendChild(info);
                    card.addEventListener('click', async () => {
                        const song = buildYouTubeSong(item, item.id || item.video_id);
                        addSongToPlaylist(song);
                        currentSongIndex = currentPlaylist.length - 1;
                        await playSong(song);
                    });
                    trendingGrid.appendChild(card);
                });
            } catch (e) {
                console.error('loadTrending', e);
                trendingGrid.innerHTML = '<p class="empty-state">Trending slow to load. Try Random Mix or Search.</p>';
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

        // --- YouTube API Functions ---
        async function fetchVideoMeta(videoId) {
            const response = await fetch(`/youtube/meta/${videoId}`);
            if (!response.ok) throw new Error('Video not found');
            return await response.json();
        }

        async function discoverSongs(lang, limit = 10) {
            const response = await fetch(`/youtube/discover?lang=${encodeURIComponent(lang)}&limit=${limit}`);
            if (!response.ok) throw new Error('Discover failed');
            return await response.json();
        }

        async function searchYouTube(query) {
            const response = await fetch(`/youtube/search?query=${encodeURIComponent(query)}`);
            if (!response.ok) throw new Error('YouTube search failed');
            return (await response.json()).results || [];
        }

        async function playYouTubeAudio(videoId, immediate = false, item = null) {
            try {
                showLoadingIndicator(true);
                let youtubeSong;
                if (item) {
                    youtubeSong = buildYouTubeSong(item, videoId);
                } else {
                    try {
                        const meta = await fetchVideoMeta(videoId);
                        youtubeSong = buildYouTubeSong(meta, videoId);
                    } catch (e) {
                        youtubeSong = buildYouTubeSong({ title: 'YouTube Track', artist: 'YouTube' }, videoId);
                    }
                }
                if (immediate) {
                    addSongToPlaylist(youtubeSong);
                    currentSongIndex = currentPlaylist.length - 1;
                    await playSong(youtubeSong);
                } else {
                    addSongToPlaylist(youtubeSong);
                }
            } catch (error) {
                showToast('Failed to play: ' + error.message);
            } finally {
                showLoadingIndicator(false);
            }
        }

        function showLoadingIndicator(show) {
            let loader = document.getElementById('youtube-loader');
            if (show) {
                if (!loader) {
                    loader = document.createElement('div');
                    loader.id = 'youtube-loader';
                    loader.innerHTML = '<div class="fixed top-0 left-0 w-full h-full bg-black bg-opacity-50 flex items-center justify-center z-50"><div class="bg-white p-4 rounded-lg"><i class="fas fa-spinner fa-spin text-2xl text-indigo-600"></i><p class="mt-2">Loading audio...</p></div></div>';
                    document.body.appendChild(loader);
                }
            } else {
                if (loader) loader.remove();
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
                unifiedSearchResults.appendChild(createSearchResultItem(item, 'youtube'));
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
                youtubeResults.forEach(video => unifiedSearchResults.appendChild(createSearchResultItem(video, 'youtube')));
            } catch (error) {
                unifiedSearchResults.innerHTML = '<p class="text-red-500 text-center py-4">Search failed.</p>';
            }
        }

        function createSearchResultItem(item, source) {
            const resultDiv = document.createElement('div');
            resultDiv.className = 'playlist-item';
            const vid = item.id || item.video_id;
            resultDiv.innerHTML = `
                <img src="${item.thumbnail || 'https://i.ytimg.com/vi/' + vid + '/hqdefault.jpg'}" alt="">
                <div class="meta" style="cursor:pointer">
                    <p>${item.title}</p>
                    <span>${item.artist || 'YouTube'}</span>
                </div>
                <button class="add-search-result action-btn btn-primary" style="width:auto;padding:0.35rem 0.6rem;font-size:0.7rem">Add</button>
            `;
            
            const addButton = resultDiv.querySelector('.add-search-result');
            addButton.addEventListener('click', async (e) => {
                e.stopPropagation();
                addButton.textContent = 'Adding...';
                addButton.disabled = true;

                try {
                    addSongToPlaylist(buildYouTubeSong(item, vid));
                    addButton.textContent = 'Added';
                    addButton.disabled = true;
                } catch (error) {
                    alert('Failed to add song: ' + error.message);
                    addButton.textContent = 'Add';
                    addButton.disabled = false;
                } finally {
                    showLoadingIndicator(false);
                }
            });
            
            resultDiv.querySelector('.meta').addEventListener('click', () => {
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
            
            // Start interval to send player state updates
            syncInterval = setInterval(sendPlayerStateUpdate, SYNC_INTERVAL_MS);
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




