"""Penyimpanan permanen file acuan (master rekap, database klaster): Google Drive atau folder lokal.

Tempat simpan dipilih config.PERSIST_BACKEND:
- "auto"  : Google Drive bila Secrets [gdrive] tersedia (Streamlit Cloud / .streamlit/secrets.toml),
            selain itu folder lokal di bawah ini.
- "local" / "gdrive" : paksa salah satu.
Detail Google Drive ada di modules/gdrive_store.py. Pesan galat terakhir per jenis file bisa diambil
dengan pop_error(jenis) supaya tampil di panel "Peringatan data".

--- Penyimpanan lokal ---

File yang diunggah lewat Menu 1 disalin ke folder config.PERSIST_DIR. Saat aplikasi dibuka lagi
(sesi browser baru, komputer dinyalakan ulang), file itu otomatis dimuat sehingga tidak perlu
diunggah ulang. Mengunggah file baru menimpa yang lama; tombol "Hapus file tersimpan" menghapusnya.

Isi folder per jenis file:
    <jenis>.bin   isi file apa adanya
    <jenis>.json  {"name": nama file asli, "hash": md5, "saved_at": waktu simpan ISO}

Lokasi folder: variabel lingkungan PLN_DATA_DIR bila diisi; selain itu config.PERSIST_DIR
(relatif terhadap folder aplikasi). Penulisan memakai file sementara + os.replace supaya file
lama tidak rusak bila proses terhenti di tengah jalan (aman di Windows maupun Linux).
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Optional, Tuple

import config
from modules.data_loader import file_hash

_APP_DIR = Path(config.__file__).resolve().parent
_ERRORS: dict = {}
_DRIVE = {"key": None, "store": None}


def _secrets_gdrive() -> Optional[dict]:
    """Secrets [gdrive] dari Streamlit, atau JSON di variabel lingkungan PLN_GDRIVE_JSON."""
    env = os.environ.get("PLN_GDRIVE_JSON", "").strip()
    if env:
        try:
            return dict(json.loads(env))
        except ValueError:
            return None
    try:
        import streamlit as st
        sec = st.secrets.get("gdrive")
        return dict(sec) if sec else None
    except Exception:  # noqa: BLE001 — tidak ada secrets.toml / bukan di Streamlit
        return None


def backend() -> str:
    mode = getattr(config, "PERSIST_BACKEND", "auto")
    if mode in ("local", "gdrive"):
        return mode
    return "gdrive" if _secrets_gdrive() else "local"


def _drive():
    from modules.gdrive_store import DriveError, DriveStore
    cfg = _secrets_gdrive()
    if not cfg:
        raise DriveError("Secrets [gdrive] belum diisi. Lihat README bagian Google Drive.")
    key = json.dumps(cfg, sort_keys=True)
    if _DRIVE["key"] != key:
        _DRIVE["store"], _DRIVE["key"] = DriveStore(cfg), key
    return _DRIVE["store"]


def location_label() -> str:
    if backend() == "gdrive":
        return f"Google Drive (folder {getattr(config, 'GDRIVE_FOLDER_NAME', '')})"
    return f"folder aplikasi ({folder().name})"


def pop_error(kind: str) -> Optional[str]:
    return _ERRORS.pop(kind, None)


def enabled() -> bool:
    return bool(getattr(config, "PERSIST_ENABLED", False))


def kinds() -> Tuple[str, ...]:
    return tuple(getattr(config, "PERSIST_KINDS", ()))


def folder() -> Path:
    env = os.environ.get("PLN_DATA_DIR", "").strip()
    p = Path(env) if env else Path(getattr(config, "PERSIST_DIR", "data_tersimpan"))
    return p if p.is_absolute() else _APP_DIR / p


def _paths(kind: str) -> Tuple[Path, Path]:
    d = folder()
    return d / f"{kind}.bin", d / f"{kind}.json"


def _atomic_write(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def save(kind: str, name: str, data: bytes, force: bool = False) -> Optional[str]:
    """Simpan file. Mengembalikan pesan galat (str) bila gagal, None bila berhasil.
    force=True: simpan walau jenisnya tidak di PERSIST_KINDS (dipakai untuk cadangan master)."""
    if not enabled() or (kind not in kinds() and not force):
        return None
    if backend() == "gdrive":
        try:
            _drive().save(kind, name, data)
        except Exception as e:  # noqa: BLE001
            return f"File tidak bisa disimpan ke Google Drive: {e}"
        return None
    bin_p, meta_p = _paths(kind)
    meta = {"name": name, "hash": file_hash(data), "saved_at": datetime.now().isoformat(timespec="seconds")}
    try:
        _atomic_write(bin_p, data)
        _atomic_write(meta_p, json.dumps(meta, ensure_ascii=False, indent=1).encode("utf-8"))
    except OSError as e:
        return f"File tidak bisa disimpan permanen di {folder()}: {e}"
    return None


def load(kind: str, force: bool = False) -> Optional[dict]:
    """File tersimpan sebagai dict seperti st.session_state.files[kind] (+ 'saved_at'), atau None."""
    if not enabled() or (kind not in kinds() and not force):
        return None
    if backend() == "gdrive":
        try:
            return _drive().load(kind)
        except Exception as e:  # noqa: BLE001
            _ERRORS[kind] = f"File tersimpan tidak bisa diambil dari Google Drive: {e}"
            return None
    bin_p, meta_p = _paths(kind)
    if not (bin_p.is_file() and meta_p.is_file()):
        return None
    try:
        data = bin_p.read_bytes()
        meta = json.loads(meta_p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    h = file_hash(data)
    if meta.get("hash") and meta["hash"] != h:          # isi tidak cocok dengan catatan → abaikan
        return None
    return {"name": meta.get("name") or bin_p.name, "data": data, "hash": h,
            "saved_at": meta.get("saved_at", ""), "persisted": True}


def delete(kind: str) -> Optional[str]:
    if backend() == "gdrive":
        try:
            _drive().delete(kind)
        except Exception as e:  # noqa: BLE001
            return f"File tersimpan di Google Drive tidak bisa dihapus: {e}"
        return None
    for p in _paths(kind):
        try:
            if p.exists():
                p.unlink()
        except OSError as e:
            return f"File tersimpan tidak bisa dihapus: {e}"
    return None


def saved_label(item: Optional[dict]) -> str:
    """'tersimpan permanen sejak <tanggal> <jam>' untuk ditampilkan di kartu."""
    if not item or not item.get("persisted"):
        return ""
    ts = item.get("saved_at", "")
    try:
        ts = datetime.fromisoformat(ts).strftime("%d-%m-%Y %H:%M")
    except ValueError:
        pass
    where = "di Google Drive" if item.get("where") == "gdrive" else "permanen"
    return f"tersimpan {where} sejak {ts}" if ts else f"tersimpan {where}"
