import urllib.request, urllib.error, sys

TOKEN = sys.argv[1] if len(sys.argv) > 1 else ""
if not TOKEN:
    print("Usage: python test_admin_token.py <portal_token>")
    sys.exit(1)

url = "http://localhost:3001/api/maintenance/workshops"
req = urllib.request.Request(url, headers={"Authorization": f"Bearer {TOKEN}"})
try:
    r = urllib.request.urlopen(req)
    print(f"HTTP {r.status}")
    body = r.read().decode()
    print(body[:800])
except urllib.error.HTTPError as e:
    print(f"HTTP {e.code}")
    print(e.read().decode()[:500])