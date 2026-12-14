"""Map connectivity test for the Fleet backend PC.

Run it from the backend folder (venv active):
    python maptest.py

It sends the SAME kind of requests as the backend's "Find nearby garages on map" button
and prints OK / FAIL (with the real error) for every map server.
"""
import json
import ssl
import sys
import urllib.parse
import urllib.request

LAT, LON = 32.039097, 74.210542      # a point near Gujranwala / Sialkot
RADIUS_M = 15000
UA = "FleetAI-Telematics/1.0 (fleet admin portal)"
HEADERS = {"User-Agent": UA, "Accept": "application/json, text/plain, */*"}

OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]


def make_context():
    try:
        import certifi
        print("[info] using certifi certificates")
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        print("[info] certifi not installed, using Windows/Python default certificates")
        return ssl.create_default_context()


CTX = make_context()


def overpass(url):
    query = (
        "[out:json][timeout:20];\n(\n"
        f'  node["shop"="car_repair"](around:{RADIUS_M},{LAT},{LON});\n'
        f'  way["shop"="car_repair"](around:{RADIUS_M},{LAT},{LON});\n'
        f'  node["shop"="tyres"](around:{RADIUS_M},{LAT},{LON});\n'
        ");\nout center 20;"
    )
    body = urllib.parse.urlencode({"data": query}).encode("utf-8")
    headers = dict(HEADERS)
    headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=12, context=CTX) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return len(data.get("elements", []))


def nominatim():
    params = urllib.parse.urlencode({
        "q": "car repair", "format": "jsonv2", "limit": 20, "bounded": 1,
        "viewbox": f"{LON - 0.15},{LAT + 0.15},{LON + 0.15},{LAT - 0.15}",
    })
    req = urllib.request.Request("https://nominatim.openstreetmap.org/search?" + params, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=12, context=CTX) as resp:
        return len(json.loads(resp.read().decode("utf-8")))


def run(label, fn, *args):
    try:
        count = fn(*args)
        print(f"OK    {label}  -> {count} garages found")
        return True
    except Exception as e:
        print(f"FAIL  {label}  -> {e!r}")
        return False


print("Python", sys.version.split()[0])
print("-" * 60)
results = [run("nominatim.openstreetmap.org", nominatim)]
results += [run(url.split('/')[2], overpass, url) for url in OVERPASS_URLS]
print("-" * 60)
if any(results):
    print("RESULT: at least one map server works. The backend button should work.")
else:
    print("RESULT: no map server worked. Send this whole output to your developer.")
