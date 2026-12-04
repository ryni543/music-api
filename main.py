import base64
import os
import tempfile
from urllib.parse import quote
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
import yt_dlp

app = FastAPI(title="PulseMusic API", version="1.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

DOWNLOAD_DIR = os.getenv("DOWNLOAD_DIR", "/tmp/pulsemusic_downloads")
os.makedirs(DOWNLOAD_DIR, exist_ok=True)

# Optional cookies support via env var YT_COOKIES_TXT or YT_COOKIES_BASE64 or local cookies.txt
COOKIES_PATH = os.path.join(tempfile.gettempdir(), "yt_cookies.txt")


def get_cookiefile():
    if os.path.exists("cookies.txt") and os.path.getsize("cookies.txt") > 0:
        return "cookies.txt"
    b64 = os.getenv("YT_COOKIES_BASE64", "").strip()
    if b64:
        try:
            with open(COOKIES_PATH, "wb") as f:
                f.write(base64.b64decode(b64))
            return COOKIES_PATH
        except Exception:
            pass
    raw_txt = os.getenv("YT_COOKIES_TXT", "").strip()
    if raw_txt:
        with open(COOKIES_PATH, "w", encoding="utf-8") as f:
            f.write(raw_txt)
        return COOKIES_PATH
    return None


def base_ydl_opts():
    opts = {
        "quiet": True,
        "no_warnings": True,
        "nocheckcertificate": True,
        # Bypass default web client bot-check on datacenter IPs
        "extractor_args": {
            "youtube": {
                "player_client": ["android_vr", "ios", "mweb", "web"],
                "player_skip": ["webpage", "configs"],
            }
        },
        "http_headers": {
            "User-Agent": (
                "Mozilla/5.0 (Linux; Android 14; Pixel 8 Pro) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Mobile Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9",
        },
    }
    cookiefile = get_cookiefile()
    if cookiefile:
        opts["cookiefile"] = cookiefile
    return opts


@app.get("/")
def health():
    return {
        "status": "ok",
        "service": "PulseMusic API",
        "cookies_loaded": bool(get_cookiefile()),
    }


@app.get("/search")
def search(q: str = Query(..., min_length=1), limit: int = Query(12, ge=1, le=25)):
    ydl_opts = {
        **base_ydl_opts(),
        "extract_flat": True,
        "skip_download": True,
    }
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(f"ytsearch{limit}:{q}", download=False)
            entries = (info or {}).get("entries") or []
            results = []
            for idx, entry in enumerate(entries):
                if not entry:
                    continue
                vid_id = str(entry.get("id") or f"yt_{idx}")
                title = str(entry.get("title") or "Unknown Title")
                artist = str(entry.get("uploader") or entry.get("channel") or "Unknown Artist")
                duration = int(entry.get("duration") or 0)
                webpage_url = str(entry.get("url") or f"https://www.youtube.com/watch?v={vid_id}")
                if not webpage_url.startswith("http"):
                    webpage_url = f"https://www.youtube.com/watch?v={vid_id}"
                results.append({
                    "id": vid_id,
                    "title": title,
                    "artist": artist,
                    "duration": duration,
                    "url": webpage_url,
                })
            return {"results": results}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Search error: {e}")


@app.get("/stream")
def stream(url: str = Query(..., min_length=5)):
    ydl_opts = {
        **base_ydl_opts(),
        "format": "bestaudio[ext=m4a]/bestaudio/best",
        "noplaylist": True,
    }
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            direct_url = (info or {}).get("url")
            if not direct_url and (info or {}).get("formats"):
                audio_fmts = [f for f in info["formats"] if f.get("acodec") != "none" and f.get("url")]
                if audio_fmts:
                    direct_url = audio_fmts[-1]["url"]
            if not direct_url:
                raise HTTPException(status_code=404, detail="Direct audio stream not found")
            return JSONResponse({"stream_url": direct_url, "url": direct_url})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Stream resolve error: {e}")


@app.get("/download")
def download(url: str = Query(..., min_length=5)):
    out_template = os.path.join(DOWNLOAD_DIR, "%(id)s.%(ext)s")
    ydl_opts = {
        **base_ydl_opts(),
        "format": "bestaudio[ext=m4a]/bestaudio/best",
        "outtmpl": out_template,
        "noplaylist": True,
    }
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            prepared = ydl.prepare_filename(info)
            file_path = prepared if os.path.exists(prepared) else None
            if not file_path:
                vid_id = str((info or {}).get("id") or "")
                for fn in os.listdir(DOWNLOAD_DIR):
                    if vid_id and fn.startswith(vid_id):
                        file_path = os.path.join(DOWNLOAD_DIR, fn)
                        break
            if not file_path or not os.path.exists(file_path):
                raise HTTPException(status_code=500, detail="Downloaded audio file missing")

            title = str((info or {}).get("title") or "audio").replace('"', "").replace("/", "_")
            ext = os.path.splitext(file_path)[1] or ".m4a"
            safe_name = f"{title[:70]}{ext}"
            media_type = "audio/mp4" if ext == ".m4a" else "application/octet-stream"
            return FileResponse(
                path=file_path,
                media_type=media_type,
                filename=safe_name,
                headers={"Content-Disposition": f'attachment; filename="{quote(safe_name)}"'},
            )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Download error: {e}")
