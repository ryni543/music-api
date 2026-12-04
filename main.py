import os
import base64
import tempfile
import shutil
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
import yt_dlp

app = FastAPI(title="PulseMusic API", version="1.3")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

COOKIE_PATH = "/tmp/yt_cookies.txt"


def load_cookies() -> bool:
    b64_data = os.environ.get("YT_COOKIES_BASE64", "").strip()
    if not b64_data:
        return False
    try:
        decoded = base64.b64decode(b64_data)
        with open(COOKIE_PATH, "wb") as f:
            f.write(decoded)
        return os.path.exists(COOKIE_PATH) and os.path.getsize(COOKIE_PATH) > 0
    except Exception:
        return False


def get_base_ydl_opts(cookies_ready: bool) -> dict:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "nocheckcertificate": True,
        "geo_bypass": True,
        "extractor_args": {
            "youtube": {
                "player_client": ["web", "mweb", "tv_embedded", "android"],
            }
        },
    }
    if cookies_ready and os.path.exists(COOKIE_PATH):
        opts["cookiefile"] = COOKIE_PATH
    return opts


@app.get("/")
def root():
    cookies_ready = load_cookies()
    return {
        "status": "ok",
        "service": "PulseMusic API v1.3",
        "cookies_loaded": cookies_ready,
    }


@app.get("/search")
def search(q: str = Query(..., min_length=1), limit: int = Query(15, ge=1, le=30)):
    cookies_ready = load_cookies()
    ydl_opts = get_base_ydl_opts(cookies_ready)
    ydl_opts["extract_flat"] = True

    query = f"ytsearch{limit}:{q}"
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(query, download=False)
            entries = info.get("entries", []) if info else []
            results = []
            for item in entries:
                if not item:
                    continue
                vid = item.get("id")
                if not vid:
                    continue
                thumbnails = item.get("thumbnails") or []
                thumb_url = thumbnails[-1]["url"] if thumbnails else f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
                results.append({
                    "id": vid,
                    "title": item.get("title", "Unknown Title"),
                    "artist": item.get("uploader") or item.get("channel") or "Unknown Artist",
                    "duration": item.get("duration") or 0,
                    "thumbnail": thumb_url,
                    "url": f"https://www.youtube.com/watch?v={vid}",
                })
            return {"results": results}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/stream/{video_id}")
def stream(video_id: str):
    cookies_ready = load_cookies()
    ydl_opts = get_base_ydl_opts(cookies_ready)
    ydl_opts["format"] = "bestaudio/best"

    url = f"https://www.youtube.com/watch?v={video_id}"
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            stream_url = info.get("url")
            if not stream_url:
                formats = info.get("formats") or []
                audio_formats = [f for f in formats if f.get("acodec") != "none" and f.get("url")]
                if audio_formats:
                    stream_url = audio_formats[-1]["url"]
            if not stream_url:
                raise HTTPException(status_code=404, detail="Stream URL tidak ditemukan")
            return {
                "id": video_id,
                "title": info.get("title"),
                "stream_url": stream_url,
                "ext": info.get("ext", "m4a"),
            }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/download/{video_id}")
def download(video_id: str):
    cookies_ready = load_cookies()
    temp_dir = tempfile.mkdtemp(prefix="pulsemusic_")
    out_tmpl = os.path.join(temp_dir, "%(title)s.%(ext)s")

    ydl_opts = get_base_ydl_opts(cookies_ready)
    ydl_opts.update({
        "format": "bestaudio[ext=m4a]/bestaudio/best",
        "outtmpl": out_tmpl,
        "noplaylist": True,
    })

    url = f"https://www.youtube.com/watch?v={video_id}"
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            downloaded_file = ydl.prepare_filename(info)
            if not os.path.exists(downloaded_file):
                files = os.listdir(temp_dir)
                if not files:
                    raise HTTPException(status_code=500, detail="File hasil unduhan tidak ditemukan")
                downloaded_file = os.path.join(temp_dir, files[0])

            filename = os.path.basename(downloaded_file)
            return FileResponse(
                path=downloaded_file,
                filename=filename,
                media_type="application/octet-stream",
            )
    except HTTPException:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise
    except Exception as e:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise HTTPException(status_code=500, detail=str(e))
