"""Adds the macOS platform to the app's App Store Connect record (a draft Mac version), if it has none yet.
Needs APPSTORE_ISSUER_ID, APPSTORE_KEY_ID, APPSTORE_KEY_P8. Never fails the build: it only prints what happened."""
import json, os, sys, time, urllib.request, urllib.error
import jwt

app = json.load(open(sys.argv[1]))
bid = "dev.digonto." + app["slug"].replace("digonto-", "")
tok = jwt.encode({"iss": os.environ["APPSTORE_ISSUER_ID"], "iat": int(time.time()), "exp": int(time.time()) + 1100,
                  "aud": "appstoreconnect-v1"}, os.environ["APPSTORE_KEY_P8"], algorithm="ES256",
                 headers={"kid": os.environ["APPSTORE_KEY_ID"], "typ": "JWT"})


def api(method, path, body=None):
    req = urllib.request.Request("https://api.appstoreconnect.apple.com" + path, method=method,
                                 data=json.dumps(body).encode() if body else None,
                                 headers={"Authorization": "Bearer " + tok, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


st, d = api("GET", f"/v1/apps?filter[bundleId]={bid}")
apps = d.get("data", [])
if not apps:
    print(f"::warning::no App Store Connect app record for {bid} - make one (macOS) in App Store Connect first")
    sys.exit(0)
aid = apps[0]["id"]
st, d = api("GET", f"/v1/apps/{aid}/appStoreVersions?filter[platform]=MAC_OS&limit=5")
if d.get("data"):
    print("Mac version already there:", [v["attributes"]["versionString"] for v in d["data"]])
    sys.exit(0)
st, d = api("POST", "/v1/appStoreVersions", {"data": {"type": "appStoreVersions",
            "attributes": {"platform": "MAC_OS", "versionString": app["version"]},
            "relationships": {"app": {"data": {"type": "apps", "id": aid}}}}})
print("add Mac platform:", st, json.dumps(d)[:600])
