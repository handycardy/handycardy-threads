"""Dijalankan GitHub Actions: posting carousel Threads yang jadwalnya sudah tiba.

jadwal.json  : {"posts": [{"id", "kode", "waktu" (ISO +07:00), "teks", "topik", "media": [path di docs/]}]}
status.json  : {id: {"status": proses|published|gagal|terlambat, "coba", "error", "permalink", "tayang"}}

Token hanya dibaca dari env THREADS_TOKEN dan tidak pernah dicetak.
--uji : buat container saja (cek token, URL media, format), tanpa publish.
"""
import json, os, sys, time, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

G = "https://graph.threads.net/v1.0"
PAGES = "https://handycardy.github.io/handycardy-threads/"
WIB = timezone(timedelta(hours=7))
MAKS_COBA = 3
MAKS_TELAT = timedelta(hours=6)   # lebih telat dari ini: jangan diposting, tandai "terlambat"
TOKEN = os.environ.get("THREADS_TOKEN", "")
UID = os.environ.get("THREADS_USER_ID", "")


class ApiError(Exception):
    pass


def api(method, path, **params):
    params["access_token"] = TOKEN
    data = urllib.parse.urlencode(params).encode()
    if method == "GET":
        req = urllib.request.Request(f"{G}/{path}?{data.decode()}")
    else:
        req = urllib.request.Request(f"{G}/{path}", data=data, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        isi = e.read().decode(errors="ignore")
        try:
            err = json.loads(isi).get("error", {})
            pesan = f"{err.get('message')} ({err.get('code')}/{err.get('error_subcode')}) {err.get('error_user_msg') or ''}".strip()
        except Exception:
            pesan = isi[:300]
        raise ApiError(f"HTTP {e.code}: {pesan}".replace(TOKEN, "***") if TOKEN else pesan)


def tunggu_siap(cid, batas=300):
    t0 = time.time()
    while True:
        r = api("GET", cid, fields="status,error_message")
        st = r.get("status")
        if st == "FINISHED":
            return
        if st in ("ERROR", "EXPIRED"):
            raise ApiError(f"container {st}: {r.get('error_message')}")
        if time.time() - t0 > batas:
            raise ApiError(f"container belum siap setelah {batas} dtk (status {st})")
        time.sleep(10)


def jenis(path):
    return "VIDEO" if path.lower().endswith((".mp4", ".mov")) else "IMAGE"


def buat_container(p):
    anak = []
    for m in p["media"]:
        url = PAGES + m
        j = jenis(m)
        r = api("POST", f"{UID}/threads", media_type=j, is_carousel_item="true",
                **({"video_url": url} if j == "VIDEO" else {"image_url": url}))
        anak.append(r["id"])
    for c in anak:
        tunggu_siap(c)
    kw = {"media_type": "CAROUSEL", "children": ",".join(anak), "text": p["teks"]}
    if p.get("topik"):
        kw["topic_tag"] = p["topik"]
    r = api("POST", f"{UID}/threads", **kw)
    tunggu_siap(r["id"])
    return r["id"]


def terbitkan(p):
    cid = buat_container(p)
    r = api("POST", f"{UID}/threads_publish", creation_id=cid)
    mid = r["id"]
    try:
        link = api("GET", mid, fields="permalink").get("permalink")
    except ApiError:
        link = None
    return mid, link


def main():
    uji = "--uji" in sys.argv
    if not TOKEN or not UID:
        sys.exit("THREADS_TOKEN / THREADS_USER_ID tidak ada di secret")
    jadwal = json.load(open("jadwal.json"))["posts"]
    status = json.load(open("status.json"))
    now = datetime.now(WIB)
    if uji:
        p = next((x for x in jadwal if x["id"] == os.environ.get("UJI_ID")), None) or (jadwal[0] if jadwal else None)
        if not p:
            sys.exit("jadwal kosong, tidak ada yang bisa diuji")
        cid = buat_container(p)
        print(f"UJI OK: {p['id']} -> container siap ({len(p['media'])} media), TIDAK dipublish")
        return
    ubah = False
    for p in sorted(jadwal, key=lambda x: x["waktu"]):
        s = status.get(p["id"], {})
        if s.get("status") in ("published", "terlambat", "batal") or s.get("coba", 0) >= MAKS_COBA:
            continue
        waktu = datetime.fromisoformat(p["waktu"])
        if waktu > now:
            continue
        if now - waktu > MAKS_TELAT:
            status[p["id"]] = {**s, "status": "terlambat", "error": f"lewat {MAKS_TELAT} dari jadwal, tidak diposting"}
            print(f"{p['id']}: terlambat, dilewati")
            ubah = True
            continue
        s["coba"] = s.get("coba", 0) + 1
        try:
            mid, link = terbitkan(p)
            status[p["id"]] = {"status": "published", "coba": s["coba"], "media_id": mid, "permalink": link,
                               "tayang": datetime.now(WIB).isoformat(timespec="minutes"), "error": None}
            print(f"{p['id']}: TAYANG {status[p['id']]['tayang']}")
        except Exception as e:
            akhir = s["coba"] >= MAKS_COBA
            status[p["id"]] = {**s, "status": "gagal" if akhir else "proses", "error": str(e)[:400]}
            print(f"{p['id']}: gagal percobaan {s['coba']}: {str(e)[:300]}")
        ubah = True
        json.dump(status, open("status.json", "w"), ensure_ascii=False, indent=1)
    if not ubah:
        print("tidak ada yang jatuh tempo")


if __name__ == "__main__":
    main()
