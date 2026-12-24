import os
from dotenv import load_dotenv
load_dotenv('/opt/personal-ai-os/.env')

import sys
sys.path.insert(0, '/opt/personal-ai-os/personal-ai-os')

from app.services.video_extraction import _build_ydl_opts
import yt_dlp

# Test with the actual service options
opts = _build_ydl_opts(audio_only=True, for_download=False)
opts["quiet"] = False
opts["no_warnings"] = False
opts["verbose"] = True

print("Options:")
print(f"  extractor_args: {opts.get('extractor_args')}")
print(f"  js_runtimes: {opts.get('js_runtimes')}")
print(f"  cookiefile: {opts.get('cookiefile')}")

with yt_dlp.YoutubeDL(opts) as ydl:
    info = ydl.extract_info("https://youtube.com/shorts/3oG2zFVVaUs", download=False)
    print("\nTitle:", info.get("title"))
    print("Formats:", len(info.get("formats", [])))
    for fmt in info.get("formats", [])[:5]:
        print(f"  {fmt.get('format_id')}: {fmt.get('ext')} {fmt.get('vcodec')}/{fmt.get('acodec')}")