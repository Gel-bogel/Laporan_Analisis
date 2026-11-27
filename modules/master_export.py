"""Unduh master terbaru: sheet KWH-MDU dari file master asli, diisi bulan baru dari laporan bulanan.

Prinsip (supaya hasil tetap sesuai template):
- File master ASLI dipakai sebagai dasar. Isi XML sheet KWH-MDU disunting langsung (bukan dibangun ulang
  dengan openpyxl), sehingga format, lebar kolom, merge cell, grafik, dan gambar di sheet itu tetap utuh.
- Hasil hanya berisi sheet KWH-MDU. Sheet lain, external link, dan calcChain dibuang. Rumus yang merujuk
  sheet/file lain diganti NILAI terakhirnya (supaya tidak #REF!); rumus di dalam sheet tetap rumus.
- Hanya sel bulan yang KOSONG pada blok "Gabungan <tahun>" yang diisi (per jenis tarif). Sel yang sudah
  berisi angka/rumus tidak pernah ditimpa. Nilai 0 dari laporan tidak ditulis (template memakai sel kosong).
- Bila blok tahun laporan belum ada (mis. Januari tahun baru), blok baru dibuat dengan menyalin blok tahun
  terakhir: baris disisipkan tepat setelah blok itu (seperti "Insert rows" di Excel), label, format, dan
  rumus JUMLAH ikut tersalin; angka bulanan dikosongkan.
- Nilai tersimpan (cache) rumus yang terpengaruh dihitung ulang (rumus di sheet ini hanya + − × ÷ dan SUM),
  dan workbook ditandai fullCalcOnLoad supaya Excel menghitung ulang saat dibuka.

Tidak ada angka bisnis di sini: posisi blok, kolom bulan, dan baris tarif dicari dari teks sel.
"""
from __future__ import annotations

import io
import math
import posixpath
import re
import zipfile
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from lxml import etree

import config
from modules.column_utils import month_from_token, norm_text, period_name
from modules.tarif_utils import clean_tarif_label, is_tarif_label, jumlah_kind, tarif_key

NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
NS_CT = "http://schemas.openxmlformats.org/package/2006/content-types"
NS_XDR = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
NS_C = "http://schemas.openxmlformats.org/drawingml/2006/chart"
M = "{%s}" % NS_MAIN
TMP_FOREIGN = "plnForeign"                     # atribut sementara penanda rumus antar-sheet (dibuang lagi)
REL_KEEP_WB = ("/worksheet", "/styles", "/theme", "/sharedStrings")


class MasterExportError(Exception):
    pass


@dataclass
class ExportResult:
    data: bytes
    filename: str
    filled: List[str] = field(default_factory=list)          # periode yang diisi
    new_blocks: List[int] = field(default_factory=list)      # tahun blok baru
    skipped: List[str] = field(default_factory=list)         # periode yang tidak diisi + alasan
    warnings: List[str] = field(default_factory=list)
    static_formulas: int = 0                                 # rumus antar-sheet yang diganti nilai


# =========================================================================== alamat sel & rumus
def col2num(s: str) -> int:
    n = 0
    for ch in s:
        n = n * 26 + (ord(ch) - 64)
    return n


def num2col(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def split_addr(a: str) -> Tuple[int, int]:
    m = re.match(r"^\$?([A-Z]{1,3})\$?(\d+)$", a)
    return int(m.group(2)), col2num(m.group(1))


_REF_RX = re.compile(
    r"(?<![A-Za-z0-9_.\]])((?:'(?:[^']|'')+'|[A-Za-z_][A-Za-z0-9_.]*)!)?"
    r"(\$?)([A-Z]{1,3})(\$?)(\d+)(?![A-Za-z0-9_(])")


def _map_refs(formula: str, fn) -> str:
    """Terapkan fn pada tiap referensi sel di luar teks berkutip. fn(prefix, cabs, col, rabs, row) → str."""
    parts = re.split(r'("(?:[^"]|"")*")', formula)
    out = []
    for i, p in enumerate(parts):
        if i % 2 == 1:
            out.append(p)
            continue
        out.append(_REF_RX.sub(lambda m: fn(m.group(1) or "", m.group(2), m.group(3), m.group(4),
                                             int(m.group(5))), p))
    return "".join(out)


def _sheet_of(prefix: str) -> str:
    s = prefix[:-1]
    if s.startswith("'"):
        s = s[1:-1].replace("''", "'")
    return s


def translate(formula: str, dr: int, dc: int) -> str:
    """Geser referensi RELATIF sejauh (dr baris, dc kolom), seperti salin-tempel di Excel."""
    def fn(prefix, cabs, col, rabs, row):
        c = col2num(col) if cabs else col2num(col) + dc
        r = row if rabs else row + dr
        return f"{prefix}{cabs}{num2col(max(c, 1))}{rabs}{max(r, 1)}"
    return _map_refs(formula, fn)


def shift_rows(formula: str, at: int, n: int, sheet: str) -> str:
    """Efek 'sisip n baris di baris at' pada rumus: referensi ke sheet ini dengan baris ≥ at bergeser n."""
    def fn(prefix, cabs, col, rabs, row):
        if prefix and _sheet_of(prefix).casefold() != sheet.casefold():
            return f"{prefix}{cabs}{col}{rabs}{row}"
        return f"{prefix}{cabs}{col}{rabs}{row + n if row >= at else row}"
    return _map_refs(formula, fn)


def names_regex(names: List[str]):
    """Satu regex untuk semua nama terdefinisi workbook (bisa ribuan)."""
    names = sorted({n for n in names if n}, key=len, reverse=True)
    if not names:
        return None
    return re.compile(r"(?<![A-Za-z0-9_\\.])(?:" + "|".join(re.escape(n) for n in names) + r")(?![A-Za-z0-9_(])")


def is_foreign(formula: str, sheet: str, names_rx=None) -> bool:
    """True bila rumus merujuk sheet lain, file lain, nama terdefinisi, atau sudah #REF!."""
    if "#REF!" in formula.upper() or re.search(r"\[\d+\]", formula):
        return True
    bare = re.sub(r'"(?:[^"]|"")*"', "", formula)
    for m in re.finditer(r"((?:'(?:[^']|'')+'|[A-Za-z_][A-Za-z0-9_.]*)!)", bare):
        if _sheet_of(m.group(1)).casefold() != sheet.casefold():
            return True
    if names_rx is not None:
        cleaned = _REF_RX.sub("", bare)                    # buang alamat sel (A1 bisa mirip nama)
        if names_rx.search(cleaned):
            return True
    return False


# =========================================================================== evaluator rumus sederhana
_TOK_RX = re.compile(
    r"\s*(?:(?P<rng>(?:'(?:[^']|'')+'!|[A-Za-z_][A-Za-z0-9_.]*!)?\$?[A-Z]{1,3}\$?\d+:\$?[A-Z]{1,3}\$?\d+)"
    r"|(?P<ref>(?:'(?:[^']|'')+'!|[A-Za-z_][A-Za-z0-9_.]*!)?\$?[A-Z]{1,3}\$?\d+)"
    r"|(?P<num>\d+(?:\.\d*)?(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)"
    r"|(?P<fn>SUM\()|(?P<op>[-+*/^(),]))")


class _Err(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def compile_formula(formula: str):
    """Rumus → (kode python, daftar referensi) atau None bila di luar kemampuan evaluator."""
    s = formula.strip()
    if s.startswith("="):
        s = s[1:]
    pos, py, refs, depth_sum = 0, [], [], []
    while pos < len(s):
        m = _TOK_RX.match(s, pos)
        if not m or m.end() == pos:
            return None
        pos = m.end()
        if m.group("rng"):
            if not depth_sum:
                return None                                  # rentang di luar SUM tidak didukung
            a, b = re.sub(r"^.*!", "", m.group("rng")).split(":")
            (r1, c1), (r2, c2) = split_addr(a), split_addr(b)
            r1, r2, c1, c2 = min(r1, r2), max(r1, r2), min(c1, c2), max(c1, c2)
            refs.append((r1, c1, r2, c2))
            py.append(f"_R({r1},{c1},{r2},{c2})")
        elif m.group("ref"):
            r, c = split_addr(re.sub(r"^.*!", "", m.group("ref")))
            refs.append((r, c, r, c))
            py.append(f"_V({r},{c})")
        elif m.group("num"):
            py.append(repr(float(m.group("num"))))
        elif m.group("fn"):
            depth_sum.append(0)
            py.append("_SUM(")
        else:
            op = m.group("op")
            if op == "(":
                if depth_sum:
                    depth_sum[-1] += 1
                py.append("(")
            elif op == ")":
                if depth_sum and depth_sum[-1] == 0:
                    depth_sum.pop()
                elif depth_sum:
                    depth_sum[-1] -= 1
                py.append(")")
            elif op == ",":
                if not depth_sum:
                    return None
                py.append(",")
            elif op == "^":
                py.append("**")
            else:
                py.append(op)
    code = "".join(py)
    try:
        return compile(code, "<rumus>", "eval"), refs
    except SyntaxError:
        return None


# =========================================================================== paket xlsx
def _rels_path(part: str) -> str:
    d, b = posixpath.split(part)
    return posixpath.join(d, "_rels", b + ".rels")


def _resolve(base_part: str, target: str) -> str:
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(posixpath.dirname(base_part), target))


def _xml(data: bytes):
    return etree.fromstring(data, etree.XMLParser(remove_blank_text=False, huge_tree=True))


def _dump(root) -> bytes:
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


class _Sheet:
    """Model sel sheet: sel[(baris, kolom)] = elemen <c>."""

    def __init__(self, root, shared: List[str]):
        self.root = root
        self.shared = shared
        self.data = root.find(M + "sheetData")
        self.rows: Dict[int, etree._Element] = {}
        self.cells: Dict[Tuple[int, int], etree._Element] = {}
        self._index()

    def _index(self):
        self.rows.clear()
        self.cells.clear()
        for row in self.data.findall(M + "row"):
            self.rows[int(row.get("r"))] = row
            for c in row.findall(M + "c"):
                self.cells[split_addr(c.get("r"))] = c

    # ---- nilai
    def text(self, r: int, c: int) -> str:
        el = self.cells.get((r, c))
        if el is None:
            return ""
        t = el.get("t")
        if t == "s":
            v = el.findtext(M + "v")
            return self.shared[int(v)] if v not in (None, "") else ""
        if t == "inlineStr":
            return "".join(el.itertext())
        return el.findtext(M + "v") or ""

    def number(self, r: int, c: int) -> Optional[float]:
        el = self.cells.get((r, c))
        if el is None or el.get("t") in ("s", "inlineStr", "str", "e"):
            return None
        v = el.findtext(M + "v")
        if v in (None, ""):
            return None
        try:
            return float(v)
        except ValueError:
            return None

    def formula(self, r: int, c: int) -> Optional[str]:
        el = self.cells.get((r, c))
        f = None if el is None else el.find(M + "f")
        return None if f is None else (f.text or "")

    def is_empty(self, r: int, c: int) -> bool:
        el = self.cells.get((r, c))
        if el is None:
            return True
        if el.find(M + "f") is not None or el.find(M + "is") is not None:
            return False
        return el.findtext(M + "v") in (None, "")

    # ---- tulis
    def ensure_row(self, r: int):
        row = self.rows.get(r)
        if row is not None:
            return row
        row = etree.Element(M + "row", r=str(r))
        after = [k for k in self.rows if k < r]
        if after:
            self.rows[max(after)].addnext(row)
        else:
            self.data.insert(0, row)
        self.rows[r] = row
        return row

    def ensure_cell(self, r: int, c: int, style_from: Optional[Tuple[int, int]] = None):
        el = self.cells.get((r, c))
        if el is not None:
            return el
        row = self.ensure_row(r)
        el = etree.Element(M + "c", r=f"{num2col(c)}{r}")
        src = self.cells.get(style_from) if style_from else None
        if src is not None and src.get("s"):
            el.set("s", src.get("s"))
        prev = [x for x in row.findall(M + "c") if split_addr(x.get("r"))[1] < c]
        if prev:
            prev[-1].addnext(el)
        else:
            row.insert(0, el)
        self.cells[(r, c)] = el
        return el

    def set_number(self, r: int, c: int, value: float, style_from=None):
        el = self.ensure_cell(r, c, style_from)
        for ch in list(el):
            el.remove(ch)
        el.attrib.pop("t", None)
        v = etree.SubElement(el, M + "v")
        v.text = _fmt_num(value)

    def set_inline_text(self, el, text: str):
        for ch in list(el):
            el.remove(ch)
        el.set("t", "inlineStr")
        is_ = etree.SubElement(el, M + "is")
        t = etree.SubElement(is_, M + "t")
        t.text = text


def _fmt_num(x: float) -> str:
    if float(x).is_integer() and abs(x) < 1e15:
        return str(int(x))
    return repr(float(x))


# =========================================================================== langkah-langkah
def _shared_strings(parts: Dict[str, bytes], wb_part: str, wb_rels) -> List[str]:
    for rel in wb_rels:
        if rel.get("Type", "").endswith("/sharedStrings"):
            p = _resolve(wb_part, rel.get("Target"))
            if p in parts:
                root = _xml(parts[p])
                return ["".join(si.itertext()) for si in root.findall(M + "si")]
    return []


def _unshare(sh: _Sheet):
    masters = {}
    for (r, c), el in sh.cells.items():
        f = el.find(M + "f")
        if f is not None and f.get("t") == "shared" and f.get("ref") and (f.text or "").strip():
            masters[f.get("si")] = (r, c, f.text)
    for (r, c), el in sh.cells.items():
        f = el.find(M + "f")
        if f is None or f.get("t") != "shared":
            continue
        mr_, mc_, txt = masters.get(f.get("si"), (r, c, f.text or ""))
        f.text = translate(txt, r - mr_, c - mc_) if (r, c) != (mr_, mc_) else txt
        for a in ("t", "ref", "si"):
            f.attrib.pop(a, None)


def _mark_foreign(sh: _Sheet, sheet_name: str, names: List[str]) -> int:
    n = 0
    rx = names_regex(names)
    for el in sh.cells.values():
        f = el.find(M + "f")
        if f is not None and is_foreign(f.text or "", sheet_name, rx):
            el.set(TMP_FOREIGN, "1")
            n += 1
    return n


def _make_static(sh: _Sheet):
    for el in sh.cells.values():
        if el.get(TMP_FOREIGN) != "1":
            continue
        del el.attrib[TMP_FOREIGN]
        f = el.find(M + "f")
        if f is not None:
            el.remove(f)
        t = el.get("t")
        v = el.findtext(M + "v")
        if t == "str":
            if v is None:
                for ch in list(el):
                    el.remove(ch)
                el.attrib.pop("t", None)
            else:
                sh.set_inline_text(el, v)
        elif v is None:
            el.attrib.pop("t", None)


def _find_blocks(sh: _Sheet) -> List[dict]:
    rx = re.compile(config.MASTER_BLOCK_PATTERN, re.I)
    starts = []
    for r in sorted(sh.rows):
        m = rx.match(norm_text(sh.text(r, 1)))
        if m:
            starts.append((r, int(m.group(1))))
    blocks = []
    for i, (start, year) in enumerate(starts):
        nxt = starts[i + 1][0] if i + 1 < len(starts) else max(sh.rows) + 1
        hdr = next((j for j in range(start + 1, start + 1 + config.MASTER_HEADER_SEARCH_ROWS)
                    if norm_text(sh.text(j, 1)) == config.MASTER_HEADER_LABEL), None)
        if hdr is None:
            continue
        months = {}
        c = 2
        while True:
            mth = month_from_token(sh.text(hdr, c))
            if mth is None:
                break
            months[mth] = c
            c += 1
        tarif, total = {}, None
        for r in range(hdr + 1, nxt):
            lab = sh.text(r, 1)
            if not norm_text(lab):
                continue
            jk = jumlah_kind(lab)
            if jk == "TOTAL":
                total = r
                break
            if jk is None and is_tarif_label(lab):
                tarif.setdefault(tarif_key(clean_tarif_label(lab)), r)
        if total is None:
            continue
        blocks.append({"year": year, "start": start, "hdr": hdr, "months": months, "tarif": tarif,
                       "total": total, "next": nxt})
    return blocks


def _insert_rows(sh: _Sheet, at: int, n: int, sheet_name: str, extra: dict):
    """Sisipkan n baris kosong di baris `at` (seperti Insert Rows di Excel)."""
    for r in sorted(sh.rows, reverse=True):
        if r < at:
            continue
        row = sh.rows[r]
        row.set("r", str(r + n))
        for c in row.findall(M + "c"):
            rr, cc = split_addr(c.get("r"))
            c.set("r", f"{num2col(cc)}{rr + n}")
    for el in sh.data.iter(M + "f"):
        el.text = shift_rows(el.text or "", at, n, sheet_name)
    sh._index()

    def shift_sqref(s: str) -> str:
        def one(a):
            m = re.match(r"^(\$?[A-Z]{1,3}\$?)(\d+)$", a)
            if not m:
                return a
            r = int(m.group(2))
            return f"{m.group(1)}{r + n if r >= at else r}"
        return " ".join(":".join(one(a) for a in part.split(":")) for part in s.split())

    for tag, attr in (("mergeCell", "ref"), ("selection", "sqref"), ("selection", "activeCell"),
                      ("pane", "topLeftCell"), ("sheetView", "topLeftCell"), ("conditionalFormatting", "sqref"),
                      ("dataValidation", "sqref"), ("hyperlink", "ref")):
        for el in sh.root.iter(M + tag):
            if el.get(attr):
                el.set(attr, shift_sqref(el.get(attr)))
    for brk in sh.root.iter(M + "brk"):
        if brk.getparent().tag == M + "rowBreaks" and int(brk.get("id", "0")) >= at:
            brk.set("id", str(int(brk.get("id")) + n))
    # gambar & grafik (anchor 0-based)
    for root in extra.get("drawings", []):
        for tag in ("from", "to"):
            for anc in root.iter("{%s}%s" % (NS_XDR, tag)):
                rw = anc.find("{%s}row" % NS_XDR)
                if rw is not None and int(rw.text) >= at - 1:
                    rw.text = str(int(rw.text) + n)
    for root in extra.get("charts", []):
        for f in root.iter("{%s}f" % NS_C):
            f.text = shift_rows(f.text or "", at, n, sheet_name)


def _copy_block(sh: _Sheet, tmpl: dict, new_year: int, dest_start: int, length: int):
    """Salin baris tmpl['start'] .. +length ke dest_start: label, format, rumus dalam-sheet; angka dikosongkan."""
    dr = dest_start - tmpl["start"]
    rx = re.compile(config.MASTER_BLOCK_PATTERN, re.I)
    for i in range(length):
        src_r, dst_r = tmpl["start"] + i, dest_start + i
        src_row = sh.rows.get(src_r)
        if src_row is None:
            continue
        row = sh.ensure_row(dst_r)
        for a, v in src_row.attrib.items():
            if a != "r":
                row.set(a, v)
        for c_el in src_row.findall(M + "c"):
            _, c = split_addr(c_el.get("r"))
            new = sh.ensure_cell(dst_r, c)
            if c_el.get("s"):
                new.set("s", c_el.get("s"))
            t = c_el.get("t")
            f = c_el.find(M + "f")
            if c == 1 and rx.match(norm_text(sh.text(src_r, 1))):
                sh.set_inline_text(new, re.sub(r"\d{4}", str(new_year), sh.text(src_r, 1), count=1))
            elif t in ("s", "inlineStr"):
                for ch in c_el:
                    new.append(etree.fromstring(etree.tostring(ch)))
                new.set("t", t)
            elif c == 1 and f is None and c_el.findtext(M + "v"):
                for ch in c_el:
                    new.append(etree.fromstring(etree.tostring(ch)))
                if t:
                    new.set("t", t)
            elif (f is not None and c_el.get(TMP_FOREIGN) != "1" and compile_formula(f.text or "")
                  and compile_formula(f.text or "")[1]):
                nf = etree.SubElement(new, M + "f")
                nf.text = translate(f.text or "", dr, 0)
            # selain itu: angka / rumus antar-sheet / rumus konstanta → sel kosong bergaya sama


def _recalc(sh: _Sheet, seeds: Set[Tuple[int, int]], force: Set[Tuple[int, int]]):
    """Hitung ulang cache rumus yang bergantung pada sel `seeds` (+ semua sel di `force`)."""
    compiled = {}
    for (r, c), el in sh.cells.items():
        f = el.find(M + "f")
        if f is None:
            continue
        cf = compile_formula(f.text or "")
        compiled[(r, c)] = cf

    vals: Dict[Tuple[int, int], object] = {}

    def V(r, c):
        if (r, c) in vals:
            x = vals[(r, c)]
        else:
            el = sh.cells.get((r, c))
            if el is not None and el.get("t") == "e":
                raise _Err(el.findtext(M + "v") or "#VALUE!")
            x = sh.number(r, c)
        if isinstance(x, _Err):
            raise x
        return 0.0 if x is None else x

    def R(r1, c1, r2, c2):
        out = []
        for (r, c) in [(r, c) for r in range(r1, r2 + 1) for c in range(c1, c2 + 1)]:
            if (r, c) in sh.cells or (r, c) in vals:
                out.append(V(r, c))
        return out

    def SUM(*args):
        tot = 0.0
        for a in args:
            tot += sum(a) if isinstance(a, list) else a
        return tot

    env = {"__builtins__": {}, "_V": V, "_R": R, "_SUM": SUM}
    changed = set(seeds)
    todo = set(force)
    for _ in range(200):
        if not changed and not todo:
            break
        cand = set(todo)
        todo = set()
        for key, cf in compiled.items():
            if cf is None:
                if any(_hit(rr, changed) for rr in _refs_any(sh, key)):
                    cand.add(key)
                continue
            if any(_hit(rr, changed) for rr in cf[1]):
                cand.add(key)
        new_changed = set()
        for key in sorted(cand):
            cf = compiled.get(key)
            el = sh.cells[key]
            old = sh.number(*key) if key not in vals else vals[key]
            if cf is None:                                   # tidak bisa dihitung → buang cache
                v = el.find(M + "v")
                if v is not None:
                    el.remove(v)
                continue
            try:
                res = eval(cf[0], env)                       # noqa: S307 — kode hasil tokenizer terbatas
                if isinstance(res, float) and (math.isinf(res) or math.isnan(res)):
                    raise _Err("#NUM!")
            except ZeroDivisionError:
                res = _Err("#DIV/0!")
            except _Err as e:
                res = e
            vals[key] = res
            if res != old:
                new_changed.add(key)
        changed = new_changed
    for key, res in vals.items():
        el = sh.cells[key]
        v = el.find(M + "v")
        if v is None:
            v = etree.SubElement(el, M + "v")
        if isinstance(res, _Err):
            el.set("t", "e")
            v.text = res.code
        else:
            el.attrib.pop("t", None)
            v.text = _fmt_num(res)


def _covered_rows(sh: "_Sheet", r: int, c: int, depth: int = 3) -> Set[int]:
    """Baris di kolom c yang ikut dijumlah rumus sel (r, c), menelusuri rumus subtotal sampai `depth` tingkat."""
    out: Set[int] = set()
    f = sh.formula(r, c)
    cf = compile_formula(f) if f else None
    if not cf:
        return out
    for r1, c1, r2, c2 in cf[1]:
        if not (c1 <= c <= c2):
            continue
        for rr in range(r1, r2 + 1):
            out.add(rr)
            if depth and sh.formula(rr, c):
                out |= _covered_rows(sh, rr, c, depth - 1)
    return out


def _hit(rng, changed) -> bool:
    r1, c1, r2, c2 = rng
    return any(r1 <= r <= r2 and c1 <= c <= c2 for r, c in changed)


def _refs_any(sh: _Sheet, key) -> List[Tuple[int, int, int, int]]:
    out = []
    f = sh.formula(*key) or ""
    _map_refs(f, lambda p, ca, col, ra, row: out.append((row, col2num(col), row, col2num(col))) or "")
    return out


# =========================================================================== utama
def build_kwh_master(master_bytes: bytes, master_name: str, reports: List[Tuple[str, object]]) -> ExportResult:
    """master_bytes: file master .xlsx asli. reports: [(nama file, ReportResult), ...]."""
    if not master_name.lower().endswith((".xlsx", ".xlsm")):
        raise MasterExportError("Master harus berformat .xlsx agar template bisa dipertahankan. "
                                "Simpan ulang file master sebagai .xlsx lalu unggah lagi.")
    try:
        zin = zipfile.ZipFile(io.BytesIO(master_bytes))
    except zipfile.BadZipFile as e:
        raise MasterExportError(f"File master tidak bisa dibuka: {e}") from e
    parts = {n: zin.read(n) for n in zin.namelist()}
    res = ExportResult(b"", "")

    # ---- workbook & sheet KWH-MDU
    root_rels = _xml(parts["_rels/.rels"])
    wb_part = next(_resolve("", r.get("Target")) for r in root_rels
                   if r.get("Type", "").endswith("/officeDocument"))
    wb = _xml(parts[wb_part])
    wb_rels_part = _rels_path(wb_part)
    wb_rels = _xml(parts[wb_rels_part])
    sheets_el = wb.find(M + "sheets")
    want = re.sub(r"\s+", "", config.MASTER_SHEET_NAME).casefold()
    sheet_list = list(sheets_el)
    idx, sheet_el = next(((i, s) for i, s in enumerate(sheet_list)
                          if re.sub(r"\s+", "", s.get("name", "")).casefold() == want), (None, None))
    if sheet_el is None:
        raise MasterExportError(f"Sheet '{config.MASTER_SHEET_NAME}' tidak ditemukan di file master.")
    sheet_name = sheet_el.get("name")
    rid = sheet_el.get("{%s}id" % NS_R)
    sheet_part = _resolve(wb_part, next(r.get("Target") for r in wb_rels if r.get("Id") == rid))
    shared = _shared_strings(parts, wb_part, wb_rels)
    dn_el = wb.find(M + "definedNames")
    all_names = [d.get("name") for d in (dn_el if dn_el is not None else [])]

    sroot = _xml(parts[sheet_part])
    sh = _Sheet(sroot, shared)

    # gambar & grafik di sheet ini (untuk penyesuaian saat menyisip baris)
    drawings, charts = {}, {}
    srels_part = _rels_path(sheet_part)
    if srels_part in parts:
        for rel in _xml(parts[srels_part]):
            if rel.get("Type", "").endswith("/drawing"):
                dp = _resolve(sheet_part, rel.get("Target"))
                drawings[dp] = _xml(parts[dp])
                drels = _rels_path(dp)
                if drels in parts:
                    for r2 in _xml(parts[drels]):
                        if r2.get("Type", "").endswith("/chart"):
                            cp = _resolve(dp, r2.get("Target"))
                            charts[cp] = _xml(parts[cp])

    _unshare(sh)
    res.static_formulas = _mark_foreign(sh, sheet_name, all_names)

    # ---- periode yang perlu diisi
    blocks = _find_blocks(sh)
    if not blocks:
        raise MasterExportError("Tidak ada blok 'Gabungan <tahun>' lengkap (header TARIF & baris JUMLAH) "
                                "di sheet KWH-MDU.")
    reps = sorted(reports, key=lambda x: tuple(x[1].period))
    new_cells: Set[Tuple[int, int]] = set()
    for _, rep in reps:
        y = rep.period[0]
        have = {b["year"] for b in blocks}
        if y in have or y < max(have):
            continue
        for ny in range(max(have) + 1, y + 1):                # buat blok tahun baru berurutan
            last = max(blocks, key=lambda b: b["start"])
            starts = sorted(b["start"] for b in blocks)
            span = (starts[-1] - starts[-2]) if len(starts) > 1 else (last["total"] - last["start"] + 1)
            length = min(last["total"] - last["start"] + 1 + config.MASTER_BLOCK_TAIL_ROWS, span)
            at = last["start"] + length
            dest = last["start"] + span
            n_ins = dest - at + length
            _insert_rows(sh, at, n_ins, sheet_name, {"drawings": drawings.values(), "charts": charts.values()})
            _copy_block(sh, last, ny, dest, length)
            sh._index()
            new_cells |= {(dest + i, c) for i in range(length) for c in range(1, 400)
                          if (dest + i, c) in sh.cells and sh.cells[(dest + i, c)].find(M + "f") is not None}
            res.new_blocks.append(ny)
            blocks = _find_blocks(sh)

    filled_cells: Set[Tuple[int, int]] = set()
    by_year = {b["year"]: b for b in blocks}
    for fname, rep in reps:
        y, mth = rep.period
        pn = period_name(y, mth)
        b = by_year.get(y)
        if b is None:
            res.skipped.append(f"{pn}: blok Gabungan {y} tidak ada di master (lebih lama dari blok yang ada).")
            continue
        col = b["months"].get(mth)
        if col is None:
            res.skipped.append(f"{pn}: kolom bulan tidak ditemukan di header blok Gabungan {y}.")
            continue
        tot = sh.number(b["total"], col)
        if tot not in (None, 0.0):
            res.skipped.append(f"{pn}: sudah terisi di master (JUMLAH {tot:,.0f}); tidak diubah.")
            continue
        rt = rep.tarif.groupby("key")["kwh"].sum()
        missing = [k for k, v in rt.items() if k not in b["tarif"] and v and math.isfinite(v)]
        if missing:
            labels = rep.tarif.set_index("key")["tarif"]
            raise MasterExportError(
                f"{pn} ({fname}): jenis tarif berikut tidak ada di blok Gabungan {y} sehingga tidak bisa "
                f"diisi: {', '.join(str(labels.get(k, k)) for k in missing)}. File master tidak dibuat.")
        conflict = []
        for k, r in b["tarif"].items():
            v = rt.get(k)
            if v is None or not math.isfinite(v) or v == 0:
                continue
            if not sh.is_empty(r, col):
                conflict.append(clean_tarif_label(sh.text(r, 1)))
                continue
            sh.set_number(r, col, float(v), style_from=(r, col - 1))
            filled_cells.add((r, col))
        if conflict:
            res.warnings.append(f"{pn}: {len(conflict)} sel sudah berisi angka/rumus dan tidak ditimpa: "
                                f"{', '.join(conflict[:5])}{'…' if len(conflict) > 5 else ''}.")
        res.filled.append(pn)

    if not res.filled and not res.new_blocks:
        raise MasterExportError("Tidak ada bulan baru untuk diisi: semua periode laporan sudah ada di master. "
                                + " ".join(res.skipped))

    _make_static(sh)
    sh._index()
    _recalc(sh, filled_cells, new_cells)

    # ---- cek: JUMLAH hasil vs laporan
    blocks = _find_blocks(sh)
    by_year = {b["year"]: b for b in blocks}
    for fname, rep in reps:
        y, mth = rep.period
        if period_name(y, mth) not in res.filled:
            continue
        b = by_year[y]
        col = b["months"][mth]
        written = sum(sh.number(r, col) or 0.0 for r in b["tarif"].values())
        rep_sum = float(rep.tarif["kwh"].fillna(0).sum())
        if abs(written - rep_sum) > config.TOTAL_TOLERANCE_KWH:
            raise MasterExportError(f"{period_name(y, mth)}: jumlah kWh yang terisi ({written:,.3f}) ≠ jumlah "
                                    f"jenis tarif laporan ({rep_sum:,.3f}). File master tidak dibuat.")
        # rumus JUMLAH di template bisa tidak mencakup semua baris tarif → beri tahu
        tot_val = sh.number(b["total"], col) or 0.0
        if abs(tot_val - rep_sum) > config.TOTAL_TOLERANCE_KWH:
            covered = _covered_rows(sh, b["total"], col)
            miss = [clean_tarif_label(sh.text(r, 1)) for r in sorted(b["tarif"].values())
                    if r not in covered and (sh.number(r, col) or 0.0) != 0.0]
            addr = f"{num2col(col)}{b['total']}"
            res.warnings.append(
                f"{period_name(y, mth)}: JUMLAH di master (sel {addr}) = {tot_val:,.3f}, sedangkan jumlah jenis "
                f"tarif laporan = {rep_sum:,.3f} (selisih {rep_sum - tot_val:,.3f}). Rumus sel {addr} di template "
                f"tidak menjumlahkan baris: {', '.join(miss) or '(tidak teridentifikasi)'}. Angka per tarif sudah "
                f"benar; perbaiki rumus JUMLAH itu di Excel bila perlu.")

    # ---- dimensi
    max_r = max(sh.rows) if sh.rows else 1
    max_c = max((c for _, c in sh.cells), default=1)
    dim = sroot.find(M + "dimension")
    if dim is not None:
        dim.set("ref", f"A1:{num2col(max_c)}{max_r}")

    # ---- susun paket: hanya sheet KWH-MDU
    for s in sheet_list:
        if s is not sheet_el:
            sheets_el.remove(s)
    ext = wb.find(M + "externalReferences")
    if ext is not None:
        wb.remove(ext)
    if dn_el is not None:
        for d in list(dn_el):
            keep = (d.get("localSheetId") == str(idx) and not is_foreign(d.text or "", sheet_name)
                    and "#REF" not in (d.text or ""))
            if keep:
                d.set("localSheetId", "0")
            else:
                dn_el.remove(d)
        if len(dn_el) == 0:
            wb.remove(dn_el)
    for v in wb.iter(M + "workbookView"):
        v.set("activeTab", "0")
        v.set("firstSheet", "0")
    calc = wb.find(M + "calcPr")
    if calc is None:
        calc = etree.SubElement(wb, M + "calcPr")
    calc.set("fullCalcOnLoad", "1")
    for rel in list(wb_rels):
        typ = rel.get("Type", "")
        if typ.endswith("/worksheet") and rel.get("Id") != rid:
            wb_rels.remove(rel)
        elif not typ.endswith(REL_KEEP_WB):
            wb_rels.remove(rel)

    out_parts = {wb_part: _dump(wb), wb_rels_part: _dump(wb_rels), sheet_part: _dump(sroot)}
    for p, root in list(drawings.items()) + list(charts.items()):
        out_parts[p] = _dump(root)
    # ikuti relasi dari bagian yang dipertahankan
    queue = [wb_part]
    keep = {wb_part, wb_rels_part}
    while queue:
        p = queue.pop()
        rp_ = _rels_path(p)
        if rp_ not in parts and rp_ not in out_parts:
            continue
        keep.add(rp_)
        rels = _xml(out_parts.get(rp_, parts.get(rp_)))
        for rel in rels:
            if rel.get("TargetMode") == "External":
                continue
            t = _resolve(p, rel.get("Target"))
            if t in parts and t not in keep:
                keep.add(t)
                queue.append(t)
    # root rels: workbook + core properties saja
    for rel in list(root_rels):
        typ = rel.get("Type", "")
        if typ.endswith("/officeDocument") or typ.endswith("/core-properties"):
            keep.add(_resolve("", rel.get("Target")))
        else:
            root_rels.remove(rel)
    out_parts["_rels/.rels"] = _dump(root_rels)
    keep.add("_rels/.rels")
    ct = _xml(parts["[Content_Types].xml"])
    for o in list(ct.findall("{%s}Override" % NS_CT)):
        if o.get("PartName", "").lstrip("/") not in keep:
            ct.remove(o)
    out_parts["[Content_Types].xml"] = _dump(ct)
    keep.add("[Content_Types].xml")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zout:
        for name in ["[Content_Types].xml"] + [n for n in zin.namelist() if n != "[Content_Types].xml"]:
            if name in keep:
                zout.writestr(name, out_parts.get(name, parts[name]))
    res.data = buf.getvalue()
    last = max(reps, key=lambda x: tuple(x[1].period))[1].period if reps else None
    tag = f"{config.MONTH_NAME_ID[last[1]]}_{last[0]}" if last else "terbaru"
    res.filename = f"MASTER_{sheet_name.replace(' ', '_')}_sd_{tag}.xlsx"
    return res
