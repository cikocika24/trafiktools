import ipaddress
import json
import os
import socket
from urllib.parse import urlparse

import requests
from flask import Flask, Response, render_template, request

app = Flask(__name__)

PANEL_PROXIES = {
    "1": os.getenv("PROXY_PANEL_1", "").strip() or None,
    "2": os.getenv("PROXY_PANEL_2", "").strip() or None,
    "3": os.getenv("PROXY_PANEL_3", "").strip() or None,
}

# Pisahkan session per (panel, profile) agar cookie/state antar profil tidak tercampur
PANEL_SESSIONS = {
    f"{panel_id}:{profile}": requests.Session()
    for panel_id in ("1", "2", "3")
    for profile in ("desktop-id", "mobile-sg", "tablet-us")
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

HOP_BY_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "content-encoding",
    "content-length",
    "x-frame-options",
    "content-security-policy",
    "content-security-policy-report-only",
}


def is_valid_http_url(raw_url: str) -> bool:
    parsed = urlparse(raw_url)
    return parsed.scheme in ("http", "https") and bool(parsed.hostname)


def is_blocked_target_host(raw_url: str) -> bool:
    parsed = urlparse(raw_url)
    host = (parsed.hostname or "").strip().lower()
    if not host or host in ("localhost", "localhost.localdomain"):
        return True
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False

    for info in infos:
        ip_str = info[4][0]
        try:
            ip_obj = ipaddress.ip_address(ip_str)
            if (
                ip_obj.is_private
                or ip_obj.is_loopback
                or ip_obj.is_link_local
                or ip_obj.is_multicast
                or ip_obj.is_reserved
                or ip_obj.is_unspecified
            ):
                return True
        except ValueError:
            continue
    return False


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


@app.route("/")
def index():
    proxy_status = {
        k: {"configured": bool(v), "label": mask_proxy(v)}
        for k, v in PANEL_PROXIES.items()
    }
    return render_template("index.html", proxy_status_json=json.dumps(proxy_status))


@app.route("/proxy")
def proxy():
    target = request.args.get("url", "").strip()
    panel_id = request.args.get("panel", "1").strip()
    profile = request.args.get("profile", "desktop-id").strip()
    proxy_mode = request.args.get("proxy_mode", "default").strip()
    manual_proxy = request.args.get("manual_proxy", "").strip()
    cache_bust = request.args.get("cb", "").strip()

    if panel_id not in ("1", "2", "3"):
        panel_id = "1"
    if profile not in PROFILE_HEADERS:
        profile = "desktop-id"
    if not is_valid_http_url(target):
        return Response("URL tidak valid.", status=400)
    if is_blocked_target_host(target):
        return Response("Host target diblokir (SSRF guard).", status=403)

    if proxy_mode == "direct":
        proxy_url = None
    elif proxy_mode == "manual":
        if not manual_proxy or not is_valid_proxy_url(manual_proxy):
            return Response("Proxy manual tidak valid.", status=400)
        proxy_url = manual_proxy
    else:
        proxy_url = PANEL_PROXIES.get(panel_id)

    proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else None
    headers = dict(PROFILE_HEADERS[profile])
    if cache_bust:
        headers["Cache-Control"] = "no-cache"
        headers["Pragma"] = "no-cache"

    sess = PANEL_SESSIONS[f"{panel_id}:{profile}"]

    try:
        resp = sess.get(
            target,
            timeout=15,
            headers=headers,
            proxies=proxies,
            allow_redirects=True,
        )
    except requests.RequestException as exc:
        return Response(f"Gagal ambil halaman: {exc}", status=502)

    ctype = resp.headers.get("Content-Type", "application/octet-stream")
    final_url = resp.url or target

    if "text/html" in ctype.lower():
        encoding = resp.encoding or resp.apparent_encoding or "utf-8"
        try:
            text = resp.content.decode(encoding, errors="replace")
        except LookupError:
            text = resp.content.decode("utf-8", errors="replace")

        base_tag = f'<base href="{final_url}">'
        lower = text.lower()
        head_idx = lower.find("<head")
        if head_idx != -1:
            gt_idx = text.find(">", head_idx)
            if gt_idx != -1:
                text = text[: gt_idx + 1] + base_tag + text[gt_idx + 1 :]
            else:
                text = base_tag + text
        else:
            text = base_tag + text
        body = text.encode("utf-8")
    else:
        body = resp.content

    out_headers = {}
    for k, v in resp.headers.items():
        if k.lower() not in HOP_BY_HOP_HEADERS:
            out_headers[k] = v
    out_headers["Content-Type"] = ctype

    return Response(body, status=resp.status_code, headers=out_headers)


if __name__ == "__main__":
    host = os.getenv("FLASK_HOST", "127.0.0.1")
    port = int(os.getenv("FLASK_PORT", "5000"))
    debug = os.getenv("FLASK_DEBUG", "0") == "1"
    app.run(host=host, port=port, debug=debug)
