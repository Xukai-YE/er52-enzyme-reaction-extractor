"""Bounded, source-only reader for local paper bundles. No inference, shell or network.
Every output position is local to one manifest; positions and source figure labels
are complementary. One packet is a view, never a certificate of full coverage.
"""

from __future__ import annotations
import sys, re, io, hashlib, zipfile, posixpath
from collections import Counter, defaultdict
from pathlib import Path
from lxml import etree as ET
from PIL import Image, ImageOps
import pymupdf as fitz

TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))
import pdf_views_r8 as pdf
import anchored_reader_r9 as r9

VERSION = "source-multi-1"
MB = 1024 * 1024
PIX = {".jpg", ".png", ".tiff", ".tif", ".jpeg", ".webp", ".gif", ".bmp"}
MAXFILE = 120 * MB


def sha(p):
    with Path(p).open("rb") as h:
        return hashlib.file_digest(h, "sha256").hexdigest()


def clean(t):
    return " ".join(str(t or "").replace("\x00", " ").split())


def tag(n):
    return n.tag.rsplit("}", 1)[-1] if isinstance(n.tag, str) else ""


def txt(n):
    return clean("".join(n.itertext())) if n is not None else ""


def xml(s):
    return ET.fromstring(
        s,
        ET.XMLParser(
            resolve_entities=False,
            load_dtd=False,
            no_network=True,
            recover=False,
            huge_tree=False,
            remove_comments=True,
            remove_pis=True,
        ),
    )


def col(i):
    s = ""
    while i > 0:
        i, b = divmod(i - 1, 26)
        s = chr(65 + b) + s
    return s


def order(x):
    return [int(a) if a.isdigit() else a.lower() for a in re.split(r"(\d+)", x)]


def refs(row):
    # raw source links are labels, never opened
    return [
        v
        for n in row.iter()
        for k, v in n.attrib.items()
        if k.endswith("}href") or k.endswith("}embed") or (k == "src" and tag(n) == "img")
    ]


def filesafe(name):
    return not (
        name.startswith(("/", "\\")) or ".." in name.replace("\\", "/").split("/") or ":" in name
    )


def safezip(data):
    z = zipfile.ZipFile(io.BytesIO(data))
    if len(z.filelist) > 8192 or sum(i.file_size for i in z.filelist) > 260 * MB:
        raise ValueError("archive envelope")
    return z


def member(z, k, cap=32 * MB):
    i = k if isinstance(k, zipfile.ZipInfo) else z.getinfo(k)
    if (
        not filesafe(i.filename)
        or i.flag_bits & 1
        or i.file_size > cap
        or i.file_size > max(2048 * i.compress_size, MB)
    ):
        raise ValueError("member envelope")
    with z.open(i) as h:
        raw = h.read(cap + 1)
    if len(raw) != i.file_size:
        raise ValueError("member length")
    return raw


def locate(s):
    v = defaultdict(list)
    for q in s:
        if not isinstance(q, str):
            continue
        for m in re.finditer(
            r"(?i)(?<![A-Za-z0-9])F\s*0*([1-9][0-9]{0,4})(.*?)(?=(?:\s|[,;])F\s*\d+|$)", q[:500]
        ):
            v["F" + str(int(m[1]))].append(m[2].strip())
    return v


def rng(t, pat):
    ans = set()
    for m in re.finditer(pat + r"\s*[.:=#]?\s*(\d{1,7})(?:\s*[-–—]\s*(\d{1,7}))?", t, re.I):
        a = int(m[1])
        b = int(m[2] or a)
        ans.update(range(a, min(a + 400, b + 1)))
    return ans


class Source:
    def __init__(self, i, f, q):
        self.id = "F" + str(i)
        self.p = Path(f["path"])
        self.r = f["role"]
        self.q = q
        self.meta = dict(
            id=self.id,
            path=str(self.p),
            sha256=f["sha256"],
            role=self.r,
            provided=False,
            truncated=False,
            issues=[],
            sections=[],
            image_locations=[],
        )
        self.units = []
        self.pics = []
        self.prefix = ""
        self.count = 0
        self.pg = rng(" ".join(q), r"\bp(?:p|age[s]?)?")
        self.tb = rng(" ".join(q), r"\btab(?:le)?")
        self.fg = rng(" ".join(q), r"\bfig(?:ure)?")
        self.rw = rng(" ".join(q), r"\brows?")
        self.sh = [
            (x or y).casefold()
            for x, y in re.findall(r'\bsheet\s*[=:]\s*(?:"([^"]+)"|([^,\s]+))', " ".join(q), re.I)
        ]

    def warn(self, why):
        if why not in self.meta["issues"] and len(self.meta["issues"]) < 80:
            self.meta["issues"].append(why)
        self.meta["truncated"] = True

    def add(self, loc, value, score=50):
        s = clean(value)
        if not s:
            return
        if self.count > 2600000 or len(self.units) > 40000:
            self.warn("source_text_envelope")
            return
        if len(s) > 18000:
            s = s[:18000] + " […]"
            self.warn("very_long_unit")
        loc = self.prefix + loc
        for j in range(0, len(s), 2400):
            a = loc + (" +" + str(j) if j else "")
            v = "[" + self.id + " " + a + "] " + s[j : j + 2400] + "\n"
            self.units.append((a, v, score if j else score + 1))
            self.count += len(v)

    def pic(self, loc, score, kind, key, n=0):
        self.pics.append((score, self.prefix + loc, kind, key, n))

    def read(self, deep=True):
        if sha(self.p) != self.meta["sha256"]:
            raise ValueError("source digest mismatch " + self.id)
        self.meta["bytes"] = self.p.stat().st_size
        if not deep:
            self.warn("outside_revisit")
            return
        if self.meta["bytes"] > MAXFILE:
            self.warn("file_size_limit")
            return
        ext = self.p.suffix.lower()
        try:
            if ext == ".pdf":
                self.pdf(self.p)
            elif ext in PIX:
                self.pic("image", 126 if self.r != "INLINE_FIGURE" else 108, "image", self.p)
            else:
                self.dispatch(self.p.read_bytes(), ext, False)
        except Exception as e:
            self.warn("parse:" + type(e).__name__)

    def dispatch(self, data, ext, nested):
        if ext == ".pdf":
            self.pdf(data)
        elif ext in (".xml", ".nxml", ".html", ".htm"):
            self.article(data, ext in (".html", ".htm"))
        elif ext in (".xls", ".xlsx", ".xlsm", ".docx", ".pptx", ".zip"):
            self.office(data, ext, nested)
        elif ext in PIX:
            self.pic("image", 95, "image", data)
        elif ext in (".csv", ".txt", ".tsv"):
            self.lines(data)
        else:
            self.warn("unhandled:" + ext)

    def lines(self, data):
        for j, row in enumerate(data.decode("utf-8-sig", "replace").splitlines(), 1):
            if j > 12000:
                self.warn("row_limit")
                break
            self.add("row " + str(j), row, 140 if j <= 3 or j in self.rw else 90)

    def pdf(self, item):
        with (
            fitz.open(item) if isinstance(item, Path) else fitz.open(stream=item, filetype="pdf")
        ) as d:
            if d.needs_pass:
                self.warn("protected_pdf")
                return
            n = len(d)
            self.meta.setdefault("pdf_pages", {})[self.prefix or "file"] = n
            wanted = sorted(x for x in self.pg if 1 <= x <= n) if self.pg else []
            numbers = wanted or list(range(1, min(n, 160) + 1))
            if self.pg and set(wanted) != self.pg:
                self.warn("missing_target_pdf_page")
            if len(numbers) < n:
                self.warn("pdf_page_subset")
            ref = False
            for i in numbers:
                try:
                    p = pdf.inspect_page(d[i - 1])
                    p["likely_refs"] = bool(ref and not p["carrier"] and not p["measured"])
                    if i >= n * 0.4 and any(x["ref_heading"] for x in p["blocks"]):
                        ref = True
                    priority = r9.weight(p)
                    face = p["carrier"] or p["text_risk"] or p["visual"] or p["cells"] or n <= 4
                    if face or wanted:
                        self.pic(
                            "p" + str(i),
                            1000
                            if wanted
                            else 90
                            + min(priority, 300) * 0.24
                            + (0 if self.r == "MAIN_PDF" else 6),
                            "pdf",
                            item,
                            i,
                        )
                    if p["text_risk"]:
                        self.meta.setdefault("sparse_or_bad_text", []).append(
                            self.prefix + "p" + str(i)
                        )
                    s = 0
                    for b in p["blocks"]:
                        score = 31 + min(91, b["score"]) + int(i == 1 and b["idx"] < 4) * 70
                        if p["likely_refs"] or b["reflike"]:
                            score -= 42
                        if wanted:
                            score += 200
                        self.add(f"p{i} b{b['idx']}", b["text"], score)
                        s += 1
                    self.meta.setdefault("pdf_block_counts", {})[self.prefix + "p" + str(i)] = s
                except Exception as e:
                    self.warn(f"p{i}_parse:" + type(e).__name__)
                    self.pic("p" + str(i), 180, "pdf", item, i)

    def article(self, data, is_html):
        tree = ET.HTML(data, ET.HTMLParser(no_network=True)) if is_html else xml(data)
        j = 0
        tn = 0
        gn = 0
        section = ""
        for n in tree.iter():
            t = tag(n)
            if t not in {
                "article-title",
                "title",
                "abstract",
                "p",
                "table-wrap",
                "table",
                "fig",
                "supplementary-material",
                "h1",
                "h2",
                "h3",
                "li",
                "tr",
            }:
                continue
            parents = {tag(p) for p in n.iterancestors()}
            if parents & {
                "ref-list",
                "table-wrap",
                "table",
                "fig",
                "supplementary-material",
                "abstract",
                "script",
                "style",
            }:
                continue
            if t in ("table-wrap", "table"):
                tn += 1
                loc = f"table={tn} " + (n.get("id") or "")
                head = " ".join(txt(c) for c in n if tag(c) in ("label", "caption", "title"))
                links = refs(n)
                self.add(
                    loc + " header",
                    head + " " + ("images " + ", ".join(links) if links else ""),
                    190,
                )
                if not any(tag(x) == "tr" for x in n.iter()):
                    self.warn("non_native_table:" + str(tn))
                for z, tab in enumerate([c for c in n.iter() if tag(c) == "table"], 1):
                    self.table(tab, loc + " t" + str(z), tn, False)
                foot = " ".join(txt(c) for c in n if tag(c) == "table-wrap-foot")
                self.add(loc + " foot", foot, 186)
            elif t == "fig":
                gn += 1
                self.add(
                    "fig=" + str(gn) + " " + (n.get("id") or ""),
                    txt(n) + " " + " ".join(refs(n)),
                    390 if gn in self.fg else 140,
                )
            elif t == "supplementary-material":
                self.add("supplement", txt(n) + " " + " ".join(refs(n)), 139)
            elif t in ("title", "h1", "h2", "h3"):
                section = txt(n)
                self.add("heading " + str(j), section, 137)
            else:
                j += 1
                s = txt(n)
                if t in ("article-title", "abstract"):
                    sc = 190
                elif re.search(r"results|discussion|substrate|selectiv|conversion", section, re.I):
                    sc = 125
                elif re.search(r"references|acknowledg|contribution", section, re.I):
                    sc = 5
                elif re.search(r"method|material|introduction", section, re.I):
                    sc = 55
                else:
                    sc = 88
                if pdf.ACTION.search(s) and pdf.DATA.search(s):
                    sc += 18
                self.add("para " + str(j), s, sc)

    def table(self, tab, loc, num, word):
        rtag = "tr"
        held = {}
        for rn, row in enumerate([r for r in tab.iter() if tag(r) == rtag], 1):
            if rn > 8000:
                self.warn("table_row_limit")
                break
            x = 1
            vals = []
            ishead = False
            for cell in row:
                if tag(cell) not in ("tc", "td", "th"):
                    continue
                while held.get(x, 0) >= rn:
                    x += 1
                if word:
                    v = cell.find("{*}tcPr/{*}gridSpan")
                    fields = list(v.attrib.values()) if v is not None else []
                    cs = int(fields[0]) if fields and fields[0].isdigit() else 1
                    rs = 1
                    merged = cell.find("{*}tcPr/{*}vMerge") is not None
                    s = wordtext(cell)
                    if merged:
                        s += " [vertical merge]"
                else:
                    cs = int(cell.get("colspan", "1")) if cell.get("colspan", "1").isdigit() else 1
                    rs = int(cell.get("rowspan", "1")) if cell.get("rowspan", "1").isdigit() else 1
                    s = txt(cell)
                cs = max(1, min(cs, 2000))
                rs = max(1, min(rs, 8000))
                if rs > 1:
                    for a in range(x, x + cs):
                        held[a] = rn + rs - 1
                ishead |= tag(cell) == "th"
                vals.append(
                    col(x)
                    + (f":{col(x + cs - 1)}" if cs > 1 else "")
                    + (f"/r{rn}-{rn + rs - 1}" if rs > 1 else "")
                    + "="
                    + s
                )
                x += cs
            rank = 184 if rn <= 3 or ishead else 147
            self.add(
                f"{loc} row {rn}",
                " | ".join(vals),
                rank + (280 if num in self.tb or rn in self.rw else 0),
            )

    def office(self, data, ext, nested):
        if ext == ".xls":
            import xlrd

            book = xlrd.open_workbook(file_contents=data, on_demand=True)
            try:
                for sn in book.sheet_names()[:100]:
                    sh = book.sheet_by_name(sn)
                    self.add(f'sheet="{sn}"', "binary xls, stored values only", 175)
                    target = not self.sh or sn.casefold() in self.sh
                    rows = list(range(min(8000, sh.nrows)))
                    if target and self.rw:
                        chosen = [j - 1 for j in sorted(self.rw) if 1 <= j <= sh.nrows]
                        rows = list(dict.fromkeys(chosen + rows))
                    for i in rows:
                        v = " | ".join(
                            col(j + 1) + "=" + str(val)
                            for j, val in enumerate(sh.row_values(i))
                            if val != ""
                        )
                        boost = target and (i + 1 in self.rw or (self.sh and not self.rw) or i < 5)
                        self.add(f'sheet="{sn}" row {i + 1}', v, 420 if boost else 147)
                    if sh.nrows > 8000:
                        self.warn("xls_row_limit")
                    book.unload_sheet(sn)
                self.warn("xls_cached_values_only")
            finally:
                book.release_resources()
            return
        with safezip(data) as z:
            names = z.namelist()
            if ext == ".zip":
                if nested:
                    self.warn("no_nested_zip")
                    return
                size = 0
                for i, k in enumerate(z.infolist(), 1):
                    if k.is_dir():
                        continue
                    self.add(f"member={i}", k.filename, 160)
                    if i > 70 or k.file_size + size > 68 * MB:
                        self.warn("archive_subset")
                        continue
                    size += k.file_size
                    self.prefix = f"member={i} "
                    try:
                        self.dispatch(member(z, k, 45 * MB), Path(k.filename).suffix.lower(), True)
                    except Exception as e:
                        self.warn(f"member={i}:" + type(e).__name__)
                    finally:
                        self.prefix = ""
                return
            if ext == ".docx":
                w = xml(member(z, "word/document.xml"))
                pn = tn = 0
                rm = {}
                if "word/_rels/document.xml.rels" in names:
                    rm = {
                        n.get("Id"): n.get("Target")
                        for n in xml(member(z, "word/_rels/document.xml.rels"))
                        if n.get("TargetMode") != "External"
                    }
                for n in w.find("{*}body"):
                    if tag(n) == "p":
                        pn += 1
                        s = wordtext(n)
                        self.add(f"para {pn}", s, 168 if pdf.CAP.search(s) else 83)
                    if tag(n) == "tbl":
                        tn += 1
                        self.table(n, "table=" + str(tn), tn, True)
                for key in ("footnotes", "endnotes"):
                    if "word/" + key + ".xml" in names:
                        for m, elem in enumerate(xml(member(z, "word/" + key + ".xml")), 1):
                            self.add(key + " " + str(m), wordtext(elem), 162)
                for k, v in rm.items():
                    if v.startswith("media/"):
                        self.add("drawing " + k, v, 164)
            elif ext == ".pptx":
                for n in sorted(names, key=order):
                    if re.fullmatch(r"ppt/slides/slide\d+\.xml", n):
                        self.add(n, " | ".join(txt(t) for t in xml(member(z, n)).iter("{*}t")), 142)
                self.warn("slide_layout_not_rendered")
            elif ext in (".xlsx", ".xlsm"):
                w = xml(member(z, "xl/workbook.xml"))
                rm = {
                    n.get("Id"): n.get("Target")
                    for n in xml(member(z, "xl/_rels/workbook.xml.rels"))
                    if n.get("TargetMode") != "External"
                }
                strings = []
                if "xl/sharedStrings.xml" in names:
                    strings = [
                        "".join(t.text or "" for t in n.iter("{*}t"))
                        for n in xml(member(z, "xl/sharedStrings.xml"))
                    ]
                sheets = list(w.iter("{*}sheet"))
                if self.sh:
                    sheets.sort(key=lambda s: s.get("name", "").casefold() not in self.sh)
                for i, s in enumerate(sheets, 1):
                    if i > 120:
                        self.warn("sheet_limit")
                        break
                    sn = s.get("name", "")
                    rid = next((v for k, v in s.attrib.items() if k.endswith("}id")), None)
                    target = rm.get(rid, "")
                    loc = f'sheet="{sn}"'
                    target = posixpath.normpath(posixpath.join("xl", target)).lstrip("/")
                    try:
                        tab = xml(member(z, target, 18 * MB))
                    except Exception as e:
                        self.warn("sheet=" + sn + " " + type(e).__name__)
                        continue
                    merges = [n.get("ref", "") for n in tab.iter("{*}mergeCell")]
                    self.add(
                        loc,
                        "state=" + s.get("state", "visible") + " merged=" + ",".join(merges),
                        205,
                    )
                    target = not self.sh or sn.casefold() in self.sh
                    self.meta.setdefault("worksheets", []).append(self.prefix + sn)
                    for row in tab.iter("{*}row"):
                        rn = int(row.get("r", "0"))
                        if target and self.rw and rn > 5 and rn not in self.rw:
                            self.warn("sheet_row_subset")
                            continue
                        if rn > 20000 and rn not in self.rw:
                            self.warn("sheet_row_limit")
                            continue
                        vals = []
                        for c in row:
                            if tag(c) != "c":
                                continue
                            t = c.get("t")
                            v = txt(c.find("{*}v"))
                            f = txt(c.find("{*}f"))
                            if t == "s" and v.isdigit() and int(v) < len(strings):
                                v = strings[int(v)]
                            elif t == "inlineStr":
                                v = txt(c.find("{*}is"))
                            if f:
                                v += " [formula " + f + "]"
                            if t == "e":
                                v += " [error]"
                            if v:
                                vals.append(c.get("r", "?") + "=" + v)
                        rank = 184 if rn <= 5 else 143
                        if target:
                            if rn in self.rw or (self.sh and not self.rw) or (rn <= 5 and self.sh):
                                rank += 300
                        self.add(
                            loc
                            + " row "
                            + str(rn)
                            + (" hidden" if row.get("hidden") == "1" else ""),
                            " | ".join(vals),
                            rank,
                        )
            media = [n for n in names if re.search(r"^(?:word|xl|ppt)/media/", n)]
            if len(media) > 80:
                self.warn("media_count_limit")
            for ix, k in enumerate(sorted(media, key=order)[:80], 1):
                if Path(k).suffix.lower() in PIX:
                    self.pic(
                        "fig=" + str(ix) + " " + k,
                        440 if ix in self.fg else 111,
                        "media",
                        (data, k),
                    )
                else:
                    self.warn("unsupported_media:" + Path(k).suffix)


def wordtext(n):
    out = []
    for t in n.iter():
        if tag(t) == "t":
            out.append(t.text or "")
        elif tag(t) in ("tab", "p", "br"):
            out.append(" ")
        elif tag(t) in ("blip", "imagedata"):
            out.extend(
                "[drawing " + v + "]" for k, v in t.attrib.items() if k.endswith(("}embed", "}id"))
            )
    return clean("".join(out))


def render(kind, key, n, out):
    multi = False
    if kind == "pdf":
        with (
            fitz.open(key) if isinstance(key, Path) else fitz.open(stream=key, filetype="pdf")
        ) as d:
            p = d[n - 1]
            ratio = 1640 / max(p.rect.width, p.rect.height)
            pix = p.get_pixmap(matrix=fitz.Matrix(ratio, ratio), alpha=False, colorspace=fitz.csRGB)
            im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    else:
        if kind == "media":
            with safezip(key[0]) as z:
                key = member(z, key[1], 14 * MB)
        with Image.open(key if isinstance(key, Path) else io.BytesIO(key)) as inp:
            if inp.width * inp.height > 40_000_000:
                raise ValueError("image envelope")
            inp.thumbnail((1640, 1640))
            multi = getattr(inp, "n_frames", 1) > 1
            im = ImageOps.exif_transpose(inp)
            if im.mode in ("P", "LA", "RGBA"):
                f = im.convert("RGBA")
                im = Image.new("RGB", f.size, "white")
                im.paste(f, mask=f.split()[-1])
            else:
                im = im.convert("RGB")
    with out.open("xb") as h:
        im.save(h, "PNG")
    return multi


def make(files, out, locators):
    out = Path(out).resolve()
    if not files:
        raise ValueError("empty source set")
    out.mkdir(parents=True, exist_ok=True)
    targeted = locators is not None
    cap, piccap = (42000, 8) if targeted else (110000, 12)
    picks = locate(locators or [])
    docs = [Source(i + 1, f, picks.get("F" + str(i + 1), [])) for i, f in enumerate(files)]
    if targeted and not set(picks).intersection(s.id for s in docs):
        raise ValueError("no valid F locator")
    for s in docs:
        s.read(not targeted or s.id in picks)
    pool = []
    for i, s in enumerate(docs):
        for j, p in enumerate(sorted(s.pics, key=lambda x: -x[0])):
            # Allow a minimum of visual diversity across files without crowding out tables.
            score = p[0] - min(j * 2, 18) + (10 if j == 0 and s.r != "INLINE_FIGURE" else 0)
            pool.append((-score, i, j, p))
    attached = []
    images = []
    for _, i, j, (score, loc, kind, key, n) in sorted(pool):
        if len(attached) >= piccap:
            break
        s = docs[i]
        target = out / ("image_%02d.png" % (len(attached) + 1))
        try:
            if render(kind, key, n, target):
                s.warn("first_image_frame_only:" + loc)
        except Exception as e:
            s.warn("image:" + loc + " " + type(e).__name__)
            continue
        s.meta["image_locations"].append(loc)
        attached.append(dict(source=s.id, location=loc, sha256=sha(target)))
        images.append(str(target))
    selected = defaultdict(set)
    queue = []
    for i, s in enumerate(docs):
        covered = {x for x in s.meta["image_locations"]}
        if len(covered) < len(s.pics):
            s.warn("visuals_not_all_sent")
            s.meta["unsent_images"] = [p[1] for p in s.pics if p[1] not in covered]
        for j, (loc, t, sc) in enumerate(s.units):
            page = re.fullmatch(r"((?:member=\d+ )?p\d+) b\d+(?: \+\d+)?", loc)
            if page:
                sc += 26 if page[1] not in covered else -15
                if s.r == "MAIN_PDF" and any(z.r == "MAIN_XML" and z.units for z in docs):
                    sc -= 18
            queue.append((-sc, i, j, len(t)))
    # Retain high-ranked text at each source as well as the highest ranking units globally.
    quota = min(1250, cap // (3 * max(1, sum(bool(s.units) for s in docs))))
    reserved = 1000 + sum(136 + min(100, len(s.p.name)) for s in docs)
    reserved = min(max(2000, reserved), cap // 4)
    room = cap - reserved
    counts = Counter()
    queue.sort()
    for top in (True, False):
        for _, i, j, m in queue:
            if j in selected[i] or (top and counts[i] >= quota) or room < m:
                continue
            selected[i].add(j)
            room -= m
            counts[i] += m
    header = [
        "Original file numbers F#; page/row numbers are 1-based. Table and figure indexes are local, printed labels may differ. Sheet cells shown as raw values (formats may differ), formulas as text. Gaps are unknown."
    ]
    header.extend(
        "Image %d = %s %s" % (i, a["source"], a["location"]) for i, a in enumerate(attached, 1)
    )
    output = []
    for i, s in enumerate(docs):
        m = s.meta
        m["unit_count"] = len(s.units)
        m["sections"] = [s.units[j][0] for j in sorted(selected[i])]
        m["text_chars"] = counts[i]
        m["provided"] = bool(selected[i] or m["image_locations"])
        if len(selected[i]) < len(s.units):
            s.warn("text_budget")
            m["unsent_text_units"] = [x[0] for j, x in enumerate(s.units) if j not in selected[i]]
        if "pdf_block_counts" in m:
            pg = set(m["pdf_block_counts"]) - set(m["image_locations"])
            seen = Counter(x.split(" b")[0] for x in m["sections"] if " b" in x and " +" not in x)
            m["pdf_no_view"] = sorted(x for x in pg if not seen[x])
            m["pdf_partial_no_image"] = sorted(
                x for x in pg if seen[x] and seen[x] < m["pdf_block_counts"][x]
            )
            if m["pdf_no_view"]:
                s.warn("pdf_no_view")
        if not m["provided"]:
            s.warn("no_view")
        if not targeted or s.id in picks:
            note = "partial: " + ", ".join(m["issues"][:3]) if m["truncated"] else "supplied view"
            header.append(f"{s.id} {s.r} {clean(s.p.name)[:100]} | {note[:84]}")
        output.extend(s.units[j][1] for j in sorted(selected[i]))
    pre = "\n".join(header) + "\n"
    hcut = len(pre) > reserved
    if hcut:
        pre = pre[: reserved - 32] + "\n[file list shortened]\n"
    text = pre + "".join(output)
    if len(text) > cap:
        raise AssertionError("source budget")
    coverage = dict(
        version=VERSION,
        files=[s.meta for s in docs],
        images=attached,
        requested=locators,
        text_sha256=hashlib.sha256(text.encode()).hexdigest(),
        chars=len(text),
        directory_cut=hcut,
        complete=False,
        reviewed=False,
        source_code={
            x.name: sha(x)
            for x in map(
                Path,
                [
                    __file__,
                    pdf.__file__,
                    r9.__file__,
                    TOOLS / "agent_evidence_r8.py",
                    TOOLS / "claim_wire_r8.py",
                    TOOLS / "figure_layout_r7.py",
                ],
            )
        },
    )
    return dict(text=text, images=images, coverage=coverage)


def prepare(files, out: Path):
    return make(files, out, None)


def revisit(files, out: Path, locators: list[str]):
    return make(files, out, locators)
