"""Pemeriksaan rumus & sel error di sheet KWH-MDU file master (hanya memberi tahu, tidak mengubah file).

Yang diperiksa per blok "Gabungan <tahun>" (mulai config.MASTER_START_YEAR) dan per kolom bulan:
1. Rumus JUMLAH (total) — baris jenis tarif yang tidak ikut dijumlah (langsung atau lewat subtotal).
2. Rumus subtotal "JUMLAH S/R/B/I/P" — baris tarif golongan itu yang tidak ikut dijumlah.
3. Nilai JUMLAH ≠ jumlah semua baris tarif pada bulan yang sudah berisi data.
4. Sel error Excel (#DIV/0!, #REF!, #VALUE!, #N/A, …): di area data blok (penting) dan di luar blok (ringkasan).
5. Sel bulan berisi teks (bukan angka) di baris tarif.

Hasil: daftar dict {level, sumber, lokasi, masalah, dampak}; level 'error' | 'warn' | 'info'.
"""
from __future__ import annotations

import io
import re
import zipfile
from collections import defaultdict
from typing import Dict, List

import config
from modules import master_export as mx
from modules.column_utils import fmt_id, norm_text, period_name
from modules.tarif_utils import clean_tarif_label, golongan_of, is_tarif_label, jumlah_kind

SOURCE = "Master rekap"
MAX_EXAMPLES = 6


def _issue(level, lokasi, masalah, dampak, sumber=SOURCE) -> dict:
    return {"level": level, "sumber": sumber, "lokasi": lokasi, "masalah": masalah, "dampak": dampak}


def _load_sheet(master_bytes: bytes):
    zin = zipfile.ZipFile(io.BytesIO(master_bytes))
    parts = {n: zin.read(n) for n in zin.namelist()}
    root_rels = mx._xml(parts["_rels/.rels"])
    wb_part = next(mx._resolve("", r.get("Target")) for r in root_rels
                   if r.get("Type", "").endswith("/officeDocument"))
    wb = mx._xml(parts[wb_part])
    wb_rels = mx._xml(parts[mx._rels_path(wb_part)])
    want = re.sub(r"\s+", "", config.MASTER_SHEET_NAME).casefold()
    sheet_el = next((s for s in wb.find(mx.M + "sheets")
                     if re.sub(r"\s+", "", s.get("name", "")).casefold() == want), None)
    if sheet_el is None:
        return None, None
    rid = sheet_el.get("{%s}id" % mx.NS_R)
    part = mx._resolve(wb_part, next(r.get("Target") for r in wb_rels if r.get("Id") == rid))
    sh = mx._Sheet(mx._xml(parts[part]), mx._shared_strings(parts, wb_part, wb_rels))
    mx._unshare(sh)
    return sh, sheet_el.get("name")


def _rows_text(sh, rows) -> str:
    labels = [clean_tarif_label(sh.text(r, 1)) for r in sorted(rows)]
    return ", ".join(labels)


def _same_col_only(sh, r: int, col: int) -> bool:
    """True bila rumus sel (r, col) hanya merujuk kolom col (rumus jumlah 'biasa'). Rumus yang mengambil
    kolom lain (mis. tabel bantu di kanan) tidak diperiksa cakupannya; nilainya tetap dicek di langkah 3."""
    f = sh.formula(r, col)
    cf = mx.compile_formula(f) if f else None
    return bool(cf) and all(c1 == c2 == col for _, c1, _, c2 in cf[1])


def _month_ranges(cols: List[int], names: Dict[int, str]) -> str:
    cols = sorted(cols)
    parts, i = [], 0
    while i < len(cols):
        j = i
        while j + 1 < len(cols) and cols[j + 1] == cols[j] + 1:
            j += 1
        parts.append(names[cols[i]] if i == j else f"{names[cols[i]]}–{names[cols[j]]}")
        i = j + 1
    return ", ".join(parts)


def audit_master(master_bytes: bytes, master_name: str) -> List[dict]:
    if not master_name.lower().endswith((".xlsx", ".xlsm")):
        return [_issue("info", master_name, "Rumus master tidak bisa diperiksa karena file berformat .xls.",
                       "Simpan ulang sebagai .xlsx agar rumus JUMLAH ikut diperiksa.")]
    try:
        sh, sheet = _load_sheet(master_bytes)
    except Exception as e:  # noqa: BLE001
        return [_issue("warn", master_name, f"Rumus master tidak bisa diperiksa: {e}", "–")]
    if sh is None:
        return []
    out: List[dict] = []
    blocks = [b for b in mx._find_blocks(sh) if b["year"] >= config.MASTER_START_YEAR]
    data_area = set()
    for b in blocks:
        subtotal: Dict[str, int] = {}
        gol_rows: Dict[str, List[int]] = defaultdict(list)
        for r in range(b["hdr"] + 1, b["total"]):
            lab = sh.text(r, 1)
            jk = jumlah_kind(lab)
            if jk and jk != "TOTAL" and not jk.startswith("?"):
                subtotal[jk] = r
            elif jk is None and is_tarif_label(lab):
                gol_rows[golongan_of(clean_tarif_label(lab))].append(r)
        tarif_rows = sorted(b["tarif"].values())
        mnames = {col: (norm_text(sh.text(b["hdr"], col)) or mx.num2col(col)) for col in b["months"].values()}
        # cakupan rumus: (baris rumus, nama rumus, baris terlewat) → {kolom: kWh terlewat}
        gaps: Dict[tuple, Dict[int, float]] = defaultdict(dict)
        for mth, col in sorted(b["months"].items()):
            cl = mx.num2col(col)
            pn = period_name(b["year"], mth)
            for r in tarif_rows + list(subtotal.values()) + [b["total"]]:
                data_area.add((r, col))
            vals = {r: (sh.number(r, col) or 0.0) for r in tarif_rows}
            texts = [r for r in tarif_rows if sh.cells.get((r, col)) is not None
                     and sh.cells[(r, col)].get("t") in ("s", "inlineStr", "str") and sh.formula(r, col) is None]
            if texts:
                out.append(_issue("warn", f"{sheet}!{cl}{texts[0]} ({pn})",
                                  f"{len(texts)} sel bulan berisi teks, bukan angka: {_rows_text(sh, texts)}.",
                                  "Dibaca sebagai 0 oleh aplikasi."))
            checks = [(b["total"], "JUMLAH", tarif_rows)] + [(rs, f"JUMLAH {g}", gol_rows.get(g, []))
                                                            for g, rs in subtotal.items()]
            for rf, label, rows in checks:
                if not _same_col_only(sh, rf, col):
                    continue
                covered = mx._covered_rows(sh, rf, col)
                miss = tuple(r for r in rows if r not in covered)
                if miss:
                    gaps[(rf, label, miss)][col] = {r: vals.get(r, 0.0) for r in miss}
            tot_v = sh.number(b["total"], col)
            if any(v != 0 for v in vals.values()) and tot_v is not None:
                s_ = sum(vals.values())
                if abs(s_ - tot_v) > config.TOTAL_TOLERANCE_KWH:
                    out.append(_issue("error", f"{sheet}!{cl}{b['total']} ({pn})",
                                      f"Nilai JUMLAH {fmt_id(tot_v)} ≠ jumlah semua baris tarif {fmt_id(s_)}.",
                                      f"Selisih {fmt_id(s_ - tot_v)} kWh; aplikasi memakai nilai JUMLAH ini "
                                      f"sebagai total {pn}."))
        for (rf, label, miss), per_col in sorted(gaps.items()):
            hit = {c: sum(v.values()) for c, v in per_col.items() if any(v.values())}
            quiet = [c for c, v in per_col.items() if not any(v.values())]
            for cols, level in ((sorted(hit), "error"), (sorted(quiet), "warn")):
                if not cols:
                    continue
                loc = (f"{sheet}!{mx.num2col(cols[0])}{rf}" if len(cols) == 1 else
                       f"{sheet}!{mx.num2col(cols[0])}{rf}:{mx.num2col(cols[-1])}{rf}")
                months = _month_ranges(cols, mnames)
                if level == "error":
                    filled = [r for r in miss if any(per_col[c].get(r) for c in cols)]
                    empty = [r for r in miss if r not in filled]
                    masalah = f"Rumus {label} tidak menjumlahkan baris yang berisi data: {_rows_text(sh, filled)}."
                    if empty:
                        masalah += f" Baris kosong yang juga terlewat: {_rows_text(sh, empty)}."
                    dampak = "; ".join(f"{label} {mnames[c]} kurang {fmt_id(hit[c])} kWh" for c in cols)
                else:
                    masalah = f"Rumus {label} tidak menjumlahkan baris: {_rows_text(sh, miss)}."
                    dampak = "Belum berpengaruh (baris itu masih kosong), tetapi akan kurang bila baris itu terisi."
                out.append(_issue(level, f"{loc} (Gabungan {b['year']}: {months})", masalah, dampak))
    in_area, outside = defaultdict(list), defaultdict(list)
    for (r, c), el in sorted(sh.cells.items()):
        if el.get("t") != "e":
            continue
        code = el.findtext(mx.M + "v") or "#ERROR"
        (in_area if (r, c) in data_area else outside)[code].append(f"{mx.num2col(c)}{r}")
    for code, cells in sorted(in_area.items()):
        out.append(_issue("error", f"{sheet}!{', '.join(cells[:MAX_EXAMPLES])}{'…' if len(cells) > MAX_EXAMPLES else ''}",
                          f"{len(cells)} sel {code} di area data blok Gabungan.",
                          "Sel error dibaca sebagai 0 oleh aplikasi; periksa rumus sel tersebut."))
    for code, cells in sorted(outside.items()):
        out.append(_issue("info", f"{sheet}!{', '.join(cells[:MAX_EXAMPLES])}{'…' if len(cells) > MAX_EXAMPLES else ''}",
                          f"{len(cells)} sel {code} di luar area data (tabel ringkasan/kolom bantu).",
                          "Tidak dipakai aplikasi. Biasanya karena pembagi masih kosong atau tautan ke file lain."))
    order = {"error": 0, "warn": 1, "info": 2}
    return sorted(out, key=lambda i: order[i["level"]])


def norm_level(level: str) -> str:
    return level if level in ("error", "warn", "info") else "warn"


def summarize(issues: List[dict]) -> Dict[str, int]:
    out = {"error": 0, "warn": 0, "info": 0}
    for i in issues:
        out[norm_level(i.get("level", "warn"))] += 1
    return out
