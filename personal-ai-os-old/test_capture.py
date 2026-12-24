import requests
import json

base = "https://89-168-122-242.sslip.io"

# Test quick capture
print("Testing quick capture...")
resp = requests.post(f"{base}/api/v1/captures/quick", json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"})
print(f"Status: {resp.status_code}")
print(f"Response: {json.dumps(resp.json(), indent=2)[:1000]}")