import json
import os
from urllib.parse import urlparse
import requests
from flask import Flask, Response, render_template, request

app = Flask(__name__)

ALLOWED_ORIGIN = os.getenv("ALLOWED_ORIGIN", "https://cikocika24.github.io").strip()

PANEL_PROXIES = {
    "1": os.getenv("PROXY_PANEL_1", "").strip() or None,
    "2": os.getenv("PROXY_PANEL_2", "").strip() or None,
    "3": os.getenv("PROXY_PANEL_3", "").strip() or None,
}

PANEL_SESSIONS = {
    "1": requests.Session(),
    "2": requests.Session(),
    "3": requests.Session(),
}

PROFILE_HEADERS = {
    "desktop-id": {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8",
    },
    "mobile-sg": {
        "User-Agent": "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36",
        "Accept-Language": "en-SG,en;q=0.9,id;q=0.7",
    },
    "tablet-us": {
        "User-Agent": "Mozilla/5.0 (iPad; CPU OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1",
        "Accept-Language": "en-US,en;q=0.9",
    },
}


def is_valid_http_url(raw_url: str) -> bool:
    parsed = urlparse(raw_url)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def is_valid_proxy_url(raw_proxy: str) -> bool:
    parsed = urlparse(raw_proxy)
    return parsed.scheme in ("http", "https", "socks5", "socks5h") and bool(parsed.hostname)


def mask_proxy(proxy_url: str | None) -> str:
    if not proxy_url:
        return "Direct"
    parsed = urlparse(proxy_url)
    host = parsed.hostname or "proxy"
    port = f":{parsed.port}" if parsed.port else ""
    return f"{parsed.scheme or 'http'}://{host}{port}"


def attach_cors_headers(resp: Response) -> Response:
    if ALLOWED_ORIGIN:
        resp.headers["Access-Control-Allow-Origin"] = ALLOWED_ORIGIN
        resp.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
        resp.headers["Vary"] = "Origin"
    return resp


@app.route("/")
def index():
    proxy_status = {
        k: {"configured": bool(v), "label": mask_proxy(v)}
        for k, v in PANEL_PROXIES.items()
    }
    return render_template("index.html", proxy_status_json=json.dumps(proxy_status))


@app.route("/proxy", methods=["GET", "OPTIONS"])
def proxy():
    if request.method == "OPTIONS":
        return attach_cors_headers(Response("", status=204))

    target = request.args.get("url", "").strip()
    panel_id = request.args.get("panel", "1").strip()
    profile = request.args.get("profile", "desktop-id").strip()
    proxy_mode = request.args.get("proxy_mode", "default").strip()
    manual_proxy = request.args.get("manual_proxy", "").strip()

    if panel_id not in PANEL_SESSIONS:
        panel_id = "1"
    if not is_valid_http_url(target):
        return attach_cors_headers(Response("URL tidak valid.", status=400))

    if proxy_mode == "direct":
        proxy_url = None
    elif proxy_mode == "manual":
        if not manual_proxy or not is_valid_proxy_url(manual_proxy):
            return attach_cors_headers(Response("Proxy manual tidak valid.", status=400))
        proxy_url = manual_proxy
    else:
        proxy_url = PANEL_PROXIES.get(panel_id)

    proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else None
    headers = PROFILE_HEADERS.get(profile, PROFILE_HEADERS["desktop-id"])

    try:
        resp = PANEL_SESSIONS[panel_id].get(target, timeout=15, headers=headers, proxies=proxies)
    except requests.RequestException as exc:
        return attach_cors_headers(Response(f"Gagal ambil halaman: {exc}", status=502))

    ctype = resp.headers.get("Content-Type", "text/html; charset=utf-8")
    body = resp.content
    if "text/html" in ctype.lower():
        text = resp.text
        base = f'<base href="{target}">'
        idx = text.lower().find("<head")
        if idx != -1 and text.find(">", idx) != -1:
            end = text.find(">", idx)
            text = text[: end + 1] + base + text[end + 1 :]
        else:
            text = base + text
        body = text.encode("utf-8")

    resp_out = Response(body, status=resp.status_code, headers={"Content-Type": ctype})
    return attach_cors_headers(resp_out)


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    app.run(host="0.0.0.0", port=port, debug=False)
