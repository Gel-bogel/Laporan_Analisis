"""Penyimpanan file acuan di Google Drive (dipakai di Streamlit Cloud yang disknya sementara).

Cara kerja:
- Login memakai OAuth "refresh token" milik akun Google Anda (dibuat sekali dengan
  tools/buat_token_gdrive.py), disimpan di Secrets Streamlit — bukan di GitHub.
- Izin yang diminta hanya `drive.file`: aplikasi hanya bisa melihat/mengubah file yang DIBUATNYA
  SENDIRI, tidak bisa membaca file lain di Drive Anda.
- Aplikasi membuat folder config.GDRIVE_FOLDER_NAME (sekali), lalu menyimpan satu file per jenis:
  "<prefix>_master", "<prefix>_db". Nama file asli, hash, dan waktu simpan disimpan di deskripsi file.
- Hanya memakai pustaka `requests` (REST Drive API v3), tanpa pustaka Google tambahan.

Bentuk Secrets (TOML) yang dibaca modules/persist.py:
    [gdrive]
    client_id = "....apps.googleusercontent.com"
    client_secret = "..."
    refresh_token = "..."
    # folder_id = "..."   # opsional: pakai folder tertentu (harus dibuat oleh aplikasi ini / Shared Drive)
"""
from __future__ import annotations

import json
import time
import uuid
from datetime import datetime
from typing import Dict, Optional

import config
from modules.data_loader import file_hash

TOKEN_URI = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/drive/v3/files"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
FOLDER_MIME = "application/vnd.google-apps.folder"
COMMON = {"supportsAllDrives": "true"}


class DriveError(Exception):
    pass


def _q(s: str) -> str:
    return s.replace("\\", "\\\\").replace("'", "\\'")


class DriveStore:
    def __init__(self, cfg: Dict[str, str], session=None):
        missing = [k for k in ("client_id", "client_secret", "refresh_token") if not str(cfg.get(k, "")).strip()]
        if missing:
            raise DriveError(f"Secrets [gdrive] belum lengkap: {', '.join(missing)} kosong.")
        self.cfg = {k: str(v).strip() for k, v in cfg.items()}
        if session is None:
            import requests
            session = requests.Session()
        self.http = session
        self._token: Optional[str] = None
        self._token_exp = 0.0
        self._folder: Optional[str] = self.cfg.get("folder_id") or None
        self.prefix = getattr(config, "GDRIVE_FILE_PREFIX", "pln_mdu")
        self.folder_name = self.cfg.get("folder_name") or getattr(config, "GDRIVE_FOLDER_NAME", "PLN_MDU_data")

    # ------------------------------------------------------------------ HTTP
    def _refresh(self):
        r = self.http.request("POST", self.cfg.get("token_uri") or TOKEN_URI, data={
            "client_id": self.cfg["client_id"], "client_secret": self.cfg["client_secret"],
            "refresh_token": self.cfg["refresh_token"], "grant_type": "refresh_token"},
            timeout=config.GDRIVE_TIMEOUT_S)
        if r.status_code != 200:
            raise DriveError("Login Google Drive gagal (refresh token ditolak). Buat token baru dengan "
                             f"tools/buat_token_gdrive.py. Detail: {r.status_code} {r.text[:200]}")
        js = r.json()
        self._token = js["access_token"]
        self._token_exp = time.time() + float(js.get("expires_in", 3600)) - 60

    def _req(self, method: str, url: str, params=None, **kw):
        if not self._token or time.time() >= self._token_exp:
            self._refresh()
        p = dict(COMMON)
        p.update(params or {})
        base_headers = dict(kw.pop("headers", {}) or {})
        for attempt in (1, 2):
            headers = dict(base_headers)
            headers["Authorization"] = f"Bearer {self._token}"
            r = self.http.request(method, url, params=p, headers=headers, timeout=config.GDRIVE_TIMEOUT_S, **kw)
            if r.status_code == 401 and attempt == 1:
                self._refresh()
                continue
            if r.status_code >= 400:
                raise DriveError(f"Google Drive menolak permintaan ({r.status_code}): {r.text[:300]}")
            return r
        raise DriveError("Google Drive menolak permintaan (401).")

    def _multipart(self, meta: dict, data: bytes):
        b = "pln" + uuid.uuid4().hex
        body = (f"--{b}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
                f"{json.dumps(meta)}\r\n--{b}\r\nContent-Type: application/octet-stream\r\n\r\n").encode("utf-8")
        body += data + f"\r\n--{b}--\r\n".encode("ascii")
        return body, {"Content-Type": f"multipart/related; boundary={b}"}

    # ------------------------------------------------------------------ folder & file
    def folder_id(self) -> str:
        if self._folder:
            return self._folder
        q = (f"name = '{_q(self.folder_name)}' and mimeType = '{FOLDER_MIME}' and trashed = false")
        files = self._req("GET", API, params={"q": q, "fields": "files(id,name)", "spaces": "drive",
                                              "includeItemsFromAllDrives": "true"}).json().get("files", [])
        if files:
            self._folder = files[0]["id"]
        else:
            r = self._req("POST", API, params={"fields": "id"}, data=json.dumps(
                {"name": self.folder_name, "mimeType": FOLDER_MIME}),
                headers={"Content-Type": "application/json; charset=UTF-8"})
            self._folder = r.json()["id"]
        return self._folder

    def _name(self, kind: str) -> str:
        return f"{self.prefix}_{kind}"

    def find(self, kind: str) -> Optional[dict]:
        q = f"name = '{_q(self._name(kind))}' and '{_q(self.folder_id())}' in parents and trashed = false"
        files = self._req("GET", API, params={
            "q": q, "fields": "files(id,name,description,modifiedTime,md5Checksum,size)",
            "orderBy": "modifiedTime desc", "includeItemsFromAllDrives": "true"}).json().get("files", [])
        return files[0] if files else None

    def save(self, kind: str, name: str, data: bytes) -> dict:
        desc = {"name": name, "hash": file_hash(data), "saved_at": datetime.now().isoformat(timespec="seconds")}
        meta = {"name": self._name(kind), "description": json.dumps(desc, ensure_ascii=False),
                "mimeType": "application/octet-stream"}
        cur = self.find(kind)
        if cur:
            body, hdr = self._multipart(meta, data)
            self._req("PATCH", f"{UPLOAD}/{cur['id']}", params={"uploadType": "multipart", "fields": "id"},
                      data=body, headers=hdr)
        else:
            meta["parents"] = [self.folder_id()]
            body, hdr = self._multipart(meta, data)
            self._req("POST", UPLOAD, params={"uploadType": "multipart", "fields": "id"}, data=body, headers=hdr)
        return desc

    def load(self, kind: str) -> Optional[dict]:
        cur = self.find(kind)
        if not cur:
            return None
        data = self._req("GET", f"{API}/{cur['id']}", params={"alt": "media"}).content
        try:
            desc = json.loads(cur.get("description") or "{}")
        except ValueError:
            desc = {}
        h = file_hash(data)
        if desc.get("hash") and desc["hash"] != h:
            raise DriveError(f"Isi file {cur['name']} di Google Drive tidak cocok dengan catatannya; diabaikan.")
        return {"name": desc.get("name") or cur["name"], "data": data, "hash": h,
                "saved_at": desc.get("saved_at") or cur.get("modifiedTime", "")[:19], "persisted": True,
                "where": "gdrive"}

    def delete(self, kind: str):
        cur = self.find(kind)
        if cur:
            self._req("DELETE", f"{API}/{cur['id']}")
