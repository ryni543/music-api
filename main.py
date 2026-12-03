import os
import tempfile
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
import yt_dlp

app = FastAPI(title="PulseMusic API")


@app.get("/")
def root():
    return {"status": "ok", "service": "PulseMusic API"}


@app.get("/search")
def search_tracks(q: str = Query(..., min_length=1), limit: int = Query(10, ge=1, le=25)):
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": True,
    }
    query = f"ytsearch{limit}:{q}"
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(query, download=False)
            entries = info.get("entries") or []
            results = []
            for item in entries:
                if not item:
                    continue
                vid_id = item.get("id")
                url = item.get("url") or (f"https://www.youtube.com/watch?v={vid_id}" if vid_id else "")
                results.append(
                    {
                        "id": vid_id,
                        "title": item.get("title") or "Unknown Title",
                        "artist": item.get("uploader") or item.get("channel") or "Unknown Artist",
                        "duration": item.get("duration") or 0,
                        "url": url,
                    }
                )
            return {"query": q, "results": results}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Gagal mencari lagu: {e}")


@app.get("/download")
def download_audio(url: str = Query(..., min_length=5)):
    tmp_dir = tempfile.mkdtemp(prefix="pulsemusic_")
    out_template = os.path.join(tmp_dir, "%(title).80s.%(ext)s")
    ydl_opts = {
        "format": "bestaudio/best",
        "outtmpl": out_template,
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
    }
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            filename = ydl.prepare_filename(info)
            if not os.path.exists(filename):
                files = [os.path.join(tmp_dir, f) for f in os.listdir(tmp_dir)]
                if not files:
                    raise HTTPException(status_code=500, detail="File audio tidak ditemukan setelah unduh.")
                filename = files[0]
            return FileResponse(
                path=filename,
                filename=os.path.basename(filename),
                media_type="application/octet-stream",
            )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Gagal mengunduh audio: {e}")
