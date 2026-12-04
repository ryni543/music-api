import os
from urllib.parse import quote
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
import yt_dlp

app = FastAPI(title="PulseMusic API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

DOWNLOAD_DIR = os.getenv("DOWNLOAD_DIR", "/tmp/pulsemusic_downloads")
os.makedirs(DOWNLOAD_DIR, exist_ok=True)
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")


@app.get("/")
def health():
    return {"status": "ok", "service": "PulseMusic API"}


@app.get("/search")
def search(q: str = Query(..., min_length=1), limit: int = Query(12, ge=1, le=25)):
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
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
        "quiet": True,
        "no_warnings": True,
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
        "quiet": True,
        "no_warnings": True,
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
