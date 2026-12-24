import yt_dlp
from yt_dlp.utils._jsruntime import DenoJsRuntime
import subprocess

# Check deno version detection
deno_path = "/home/ubuntu/.deno/bin/deno"

# Test direct version detection
result = subprocess.run([deno_path, "--version"], capture_output=True, text=True)
print("Deno version output:")
print(result.stdout)

# Check what DenoJsRuntime detects
runtime = DenoJsRuntime(deno_path)
print(f"\nRuntime info: {runtime.info}")
print(f"Runtime supported: {runtime.info.supported if runtime.info else 'N/A'}")
print(f"Runtime name: {runtime.info.name if runtime.info else 'N/A'}")
print(f"Runtime version: {runtime.info.version if runtime.info else 'N/A'}")

# Test with yt-dlp
opts = {
    "quiet": True,
    "no_warnings": True,
    "js_runtimes": {"deno": {"runtime": deno_path}},
}

with yt_dlp.YoutubeDL(opts) as ydl:
    print("\nyt-dlp JS runtimes:")
    for name, rt in ydl._js_runtimes.items():
        print(f"  {name}: {rt}")
        if rt and rt.info:
            print(f"    supported: {rt.info.supported}")
            print(f"    version: {rt.info.version}")
        else:
            print(f"    info: {rt.info}")