"""Pembaruan master otomatis dari laporan bulanan.

Setiap kali ada laporan bulanan berisi bulan yang belum ada di master, aplikasi menyusun master terbaru
(modules/master_export.py: sheet KWH-MDU, hanya sel kosong yang diisi) lalu menjadikannya master
tersimpan. Master sebelumnya disimpan sebagai cadangan (jenis "master_prev") supaya bisa dikembalikan.

Modul ini hanya berisi logika murni (tanpa Streamlit) agar bisa diuji; app.py yang menyimpan hasilnya.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Sequence, Tuple

from modules import master_export as mexp
from modules.data_loader import file_hash

BACKUP_KIND = "master_prev"
NO_NEW_MONTH = "Tidak ada bulan baru"


@dataclass
class Outcome:
    status: str                                  # "updated" | "nothing" | "skip" | "error"
    new_item: Optional[dict] = None              # {"name", "data", "hash"} master baru
    filled: List[str] = field(default_factory=list)
    new_blocks: List[int] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    message: str = ""


def run_key(master_item: Optional[dict], reports: Sequence[Tuple[str, bytes, Optional[str]]]) -> str:
    """Kunci kombinasi master + laporan; pembaruan hanya dicoba sekali per kombinasi."""
    h = hashlib.md5()
    h.update((master_item or {}).get("hash", "").encode())
    for name, data, sheet in sorted(reports, key=lambda r: file_hash(r[1])):
        h.update(file_hash(data).encode())
        h.update(str(sheet).encode())
    return h.hexdigest()


def try_update(master_item: Optional[dict], reports: Sequence[Tuple[str, object]],
               builder: Optional[Callable] = None) -> Outcome:
    """reports: [(nama file, ReportResult), ...]. builder(data, name, reports) → ExportResult."""
    if not master_item or not reports:
        return Outcome("skip")
    if not master_item["name"].lower().endswith((".xlsx", ".xlsm")):
        return Outcome("skip", message="Master berformat .xls tidak bisa diperbarui otomatis; simpan ulang "
                                       "sebagai .xlsx lalu unggah lagi.")
    build = builder or (lambda d, n, r: mexp.build_kwh_master(d, n, list(r)))
    try:
        res = build(master_item["data"], master_item["name"], reports)
    except mexp.MasterExportError as e:
        if str(e).startswith(NO_NEW_MONTH):
            return Outcome("nothing", message=str(e))
        return Outcome("error", message=str(e))
    except Exception as e:  # noqa: BLE001
        return Outcome("error", message=f"Master gagal diperbarui otomatis: {e}")
    if not res.filled and not res.new_blocks:
        return Outcome("nothing")
    return Outcome("updated", new_item={"name": res.filename, "data": res.data, "hash": file_hash(res.data)},
                   filled=list(res.filled), new_blocks=list(res.new_blocks), warnings=list(res.warnings))
