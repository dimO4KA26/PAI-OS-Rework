import requests
import json

# Test the API endpoints
base = "https://89-168-122-242.sslip.io"

# Get openapi spec
resp = requests.get(f"{base}/openapi.json")
data = resp.json()

print("API Endpoints:")
for path, methods in data["paths"].items():
    for method, info in methods.items():
        print(f"  {method.upper()} {path}")

# Test capture creation
print("\nTesting capture creation...")
resp = requests.post(f"{base}/api/captures", json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"})
print(f"Status: {resp.status_code}")
print(f"Response: {resp.text[:500]}")