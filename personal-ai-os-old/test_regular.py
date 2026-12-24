import os
from dotenv import load_dotenv
load_dotenv('/opt/personal-ai-os/.env')

import sys
sys.path.insert(0, "/opt/personal-ai-os/personal-ai-os")
from app.services.video_extraction import _build_ydl_opts
import yt_dlp

opts = _build_ydl_opts(audio_only=True, for_download=False)
with yt_dlp.YoutubeDL(opts) as ydl:
    info = ydl.extract_info("https://www.youtube.com/watch?v=dQw4w9WgXcQ", download=False)
    print("Title:", info.get("title"))
    print("Formats:", len(info.get("formats", [])))
    for fmt in info.get("formats", [])[:3]:
        print(f"  {fmt.get('format_id')}: {fmt.get('ext')} {fmt.get('vcodec')}/{fmt.get('acodec')}")