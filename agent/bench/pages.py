"""Read-only page viewer. File numbers come directly from the common raw manifest."""

import base64, hashlib, io, json, re, sys, zipfile
from pathlib import Path
from xml.etree import ElementTree as ET
import fitz
from PIL import Image

R = Path(__file__).resolve().parents[1]


def read(p):
    return json.loads(p.read_bytes())


def sha(b):
    return hashlib.sha256(b.encode("utf8") if isinstance(b, str) else b).hexdigest()


def opened(uid, pin):
    if not __debug__:
        raise RuntimeError("assertions required")
    p = R / "source" / (uid + ".json")
    assert re.fullmatch(r"M[0-9a-f]{14}", uid) and sha(p.read_bytes()) == pin
    d = read(p)
    for f in d["files"]:
        t = Path(f["path"])
        assert (
            t.resolve().is_relative_to((R / "raw").resolve()) and sha(t.read_bytes()) == f["sha256"]
        )
    return d["files"]


def flat(e):
    return " ".join(" ".join(e.itertext()).split())


def formatted(e):
    out = []

    def visit(el):
        kind = el.tag.split("}")[-1]
        if kind in {"table", "tbl"}:
            for r in el.findall(".//{*}tr"):
                row = []
                for c in r:
                    if c.tag.split("}")[-1] in ("td", "tc", "th"):
                        n = int(c.attrib.get("colspan", "1"))
                        row.append(flat(c) + (f" [spans {n}]" if n > 1 else ""))
                out.append(" | ".join(row))
        elif not list(el):
            out.append(flat(el))
        else:
            if el.text:
                out.append(el.text.strip())
            for c in el:
                if (
                    c.tag.split("}")[-1]
                    in (
                        "sec",
                        "body",
                        "table",
                        "table-wrap",
                        "table-wrap-group",
                        "tbl",
                        "abstract",
                        "boxed-text",
                        "fig",
                        "caption",
                        "list",
                        "list-item",
                        "alternatives",
                    )
                    or c.find(".//{*}table") is not None
                ):
                    visit(c)
                else:
                    out.append(flat(c))
                if c.tail:
                    out.append(c.tail.strip())

    visit(e)
    return "\n".join(t for t in out if t)


class Viewer:
    def __init__(self, files):
        self.files = files
        self.data = {}
        self.errors = {}
        self.served = set()
        self.reused = False
        for j, f in enumerate(files, 1):
            p = Path(f["path"])
            try:
                self.load(j, p.name, p.read_bytes())
            except Exception as exc:
                self.errors[j] = type(exc).__name__

    def load(self, j, name, b):
        ext = Path(name).suffix.lower()
        if ext in (".zip", ".docx", ".xlsx", ".xlsm"):
            with zipfile.ZipFile(io.BytesIO(b)) as archive:
                entries = archive.infolist()
                if len(entries) > 10000 or sum(k.file_size for k in entries) > 200_000_000:
                    raise ValueError("archive limit exceeded")
        if ext in (".txt", ".csv", ".tsv"):
            self.data[j] = ("lines", b.decode("utf-8-sig", errors="replace").splitlines(), None)
            return
        if ext in (".xlsx", ".xlsm", ".xls"):
            self.data[j] = ("worksheet", spreadsheet(b, ext), None)
            return
        if ext == ".zip":
            with zipfile.ZipFile(io.BytesIO(b)) as z:
                info = [i for i in z.infolist() if not i.is_dir()]
                if info and all(i.filename.lower().endswith(".pse") for i in info):
                    self.data[j] = (
                        "unsupported-session",
                        ["Non-document session; not executed or interpreted."],
                        None,
                    )
                    return
                assert (
                    len(info) == 1
                    and info[0].filename.lower().endswith(".pdf")
                    and info[0].file_size < 200_000_000
                )
                return self.load(j, info[0].filename, z.read(info[0]))
        if ext == ".pdf":
            with fitz.open(stream=b, filetype="pdf") as pdf:
                self.data[j] = ("pdf", [p.get_text() for p in pdf], b)
        elif ext == ".docx":
            with zipfile.ZipFile(io.BytesIO(b)) as z:
                x = ET.fromstring(z.read("word/document.xml"))
                media = [z.read(f) for f in sorted(z.namelist()) if f.startswith("word/media/")]
                self.data[j] = (
                    "docx",
                    [formatted(x)] + ["Embedded image " + str(i + 1) for i in range(len(media))],
                    media,
                )
        elif ext in (".html", ".htm"):
            from lxml import html

            doc = html.fromstring(b, parser=html.HTMLParser(no_network=True))
            for bad in doc.xpath("//script|//style|//noscript"):
                bad.drop_tree()
            self.data[j] = ("html", [formatted(doc)], None)
        elif ext in (".xml", ".nxml"):
            t = ET.fromstring(b)
            es = (
                t.findall("./front/article-meta/title-group/article-title")
                + t.findall("./front/article-meta/abstract")
                + t.findall("./body/*")
                + t.findall("./floats-group/*")
            )
            self.data[j] = ("xml", [formatted(y) for y in es], None)
        elif ext in (".webp", ".png", ".tiff", ".tif", ".jpg", ".jpeg", ".gif"):
            self.data[j] = ("image", ["Original image"], b)
        else:
            raise ValueError("unexpected carrier")

    def listing(self):
        r = []
        for j, f in enumerate(self.files, 1):
            k, txt, _ = self.data.get(j, ("unreadable", [], None))
            r.append(f"F{j} {f['role']} {Path(f['path']).name} {k} {len(txt)} units")
        return "\n".join(r)

    def image(self, file, page, edge=1800):
        k, txt, b = self.data[file]
        assert 1 <= page <= len(txt)
        if k == "pdf":
            with fitz.open(stream=b, filetype="pdf") as pdf:
                p = pdf[page - 1]
                s = edge / max(p.rect.width, p.rect.height)
                pix = p.get_pixmap(matrix=fitz.Matrix(s, s), alpha=False, colorspace=fitz.csRGB)
                im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        else:
            if k == "docx" and page >= 2:
                b = b[page - 2]
            elif k != "image":
                raise ValueError("text only")
            im = Image.open(io.BytesIO(b))
            im.thumbnail((edge, edge))
            if im.mode in ("RGBA", "LA") or "transparency" in im.info:
                top = im.convert("RGBA")
                im = Image.new("RGB", top.size, "white")
                im.paste(top, mask=top.split()[-1])
            else:
                im = im.convert("RGB")
        dst = io.BytesIO()
        im.save(dst, format="JPEG", quality=90)
        return dst.getvalue()

    def handle(self, name, args):
        self.reused = False
        key = (name, json.dumps({k: v for k, v in args.items() if k != "repeat"}, sort_keys=True))
        if name in ("picture", "pages", "find") and key in self.served and not args.get("repeat"):
            self.reused = True
            return [
                {
                    "type": "text",
                    "text": "Already shown for these arguments. Set repeat=true to reopen.",
                }
            ]
        reply = self._read(name, args)
        self.served.add(key)
        return reply

    def _read(self, name, args):
        f = int(args.get("file", 0))
        p = int(args.get("page", 1))
        assert 0 <= f <= len(self.files) and p >= 1
        if name == "picture":
            b = self.image(f, p)
            return [
                {"type": "image", "mimeType": "image/jpeg", "data": base64.b64encode(b).decode()}
            ]
        if name == "pages":
            items = self.data[f][1]
            last = min(int(args.get("last", p)), len(items))
            assert p <= last
            full = "\n".join(f"F{f} unit {j + 1}\n" + items[j] for j in range(p - 1, last))
            i = max(0, int(args.get("offset", 0)))
            t = full[i : i + 27000]
            if i + len(t) < len(full):
                t += "\n[continues with offset " + str(i + len(t)) + "]"
        elif name == "find":
            terms = [x.strip().lower() for x in args["words"].split("|") if x.strip()]
            assert terms
            hits = []
            for j, (_, items, _) in self.data.items():
                if f and j != f:
                    continue
                for i, txt in enumerate(items, 1):
                    line = " ".join(txt.split())
                    low = line.lower()
                    pos = sorted(set(low.find(q) for q in terms if q in low))
                    intervals = []
                    for a in pos:
                        start = max(0, a - 68)
                        end = min(
                            len(line),
                            a + max(133, max(len(q) for q in terms if low.startswith(q, a))),
                        )
                        if intervals and start <= intervals[-1][1]:
                            intervals[-1][1] = max(end, intervals[-1][1])
                        else:
                            intervals.append([start, end])
                    for a, b in intervals:
                        hits.append(f"F{j} unit {i} " + line[a:b])
            offset = max(0, int(args.get("offset", 0)))
            t = "\n".join(hits[offset : offset + 65])
            if offset + 65 < len(hits):
                t += "\n[continues with offset " + str(offset + 65) + "]"
        elif name == "inventory":
            t = self.listing()
        else:
            raise ValueError("unknown tool")
        return [{"type": "text", "text": t or "[no text here, inspect image]"}]


def spreadsheet(data, ext):
    """Expose cached values with original coordinates. Never evaluate formulas or macros."""
    from openpyxl.utils import get_column_letter

    result = []

    def add(title, number, values):
        cells = [
            f"{get_column_letter(j)}{number}={v}"
            for j, v in enumerate(values, 1)
            if v is not None and v != ""
        ]
        if cells:
            result.append(f"{title} row {number} " + " | ".join(cells))
        if len(result) > 50000:
            raise ValueError("worksheet row limit exceeded")

    def check(rows, columns):
        if not rows or not columns or rows > 50000 or columns > 2048 or rows * columns > 3000000:
            raise ValueError("unsupported worksheet extent")

    if ext == ".xls":
        import xlrd

        book = xlrd.open_workbook(file_contents=data, on_demand=True)
        try:
            for sheet in book.sheets():
                if not sheet.nrows:
                    continue
                check(sheet.nrows, sheet.ncols)
                for i in range(sheet.nrows):
                    add(sheet.name, i + 1, sheet.row_values(i))
        finally:
            book.release_resources()
    else:
        import openpyxl

        book = openpyxl.load_workbook(
            io.BytesIO(data), read_only=True, data_only=True, keep_links=False
        )
        try:
            for sheet in book.worksheets:
                check(sheet.max_row, sheet.max_column)
                for i, row in enumerate(sheet.iter_rows(values_only=True), 1):
                    add(sheet.title, i, row)
        finally:
            book.close()
    return result


def tools():
    spec = [
        ("inventory", "List all original documents. File and page numbers start at 1.", [], []),
        (
            "pages",
            "Units: PDF pages, XML sections, text lines, or nonempty spreadsheet rows with original cell addresses. DOCX unit 1 is text, later units are images. A single PDF in ZIP reads as PDF. Use offset to continue the same range.",
            ["file", "page", "last", "offset"],
            ["file", "page"],
        ),
        (
            "find",
            "First literal hits per unit. Separate phrases with |. Omit file for all. Continue at returned offset.",
            ["words", "file", "offset"],
            ["words"],
        ),
        (
            "picture",
            "View original page image by file and page number. For figure or TIFF use page 1. For DOCX embedded pictures start at 2. For ZIP with PDF use its PDF page.",
            ["file", "page"],
            ["file", "page"],
        ),
    ]
    return [
        dict(
            name=n,
            description=d,
            inputSchema=dict(
                type="object",
                properties={
                    k: dict(
                        type="string" if k == "words" else "boolean" if k == "repeat" else "integer"
                    )
                    for k in keys + (["repeat"] if keys else [])
                },
                required=req,
                additionalProperties=False,
            ),
            annotations=dict(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
        )
        for n, d, keys, req in spec
    ]


def server(uid, pin):
    v = Viewer(opened(uid, pin))
    for raw in sys.stdin.buffer:
        msg = json.loads(raw)
        m = msg["method"]
        if "id" not in msg:
            continue
        reply = dict(jsonrpc="2.0", id=msg["id"])
        if m == "initialize":
            res = dict(
                protocolVersion=msg["params"]["protocolVersion"],
                capabilities={"tools": {}},
                serverInfo={"name": "paper", "version": "1.0.0"},
            )
        elif m == "tools/list":
            res = {"tools": tools()}
        elif m == "tools/call":
            p = msg["params"]
            name = p["name"]
            args = p.get("arguments", {})
            try:
                res = {"content": v.handle(name, args), "isError": False}
            except Exception as exc:
                res = {
                    "content": [
                        {
                            "type": "text",
                            "text": type(exc).__name__ + " — check file, unit and format",
                        }
                    ],
                    "isError": True,
                }
            with (R / "browse" / (uid + "-live.jsonl")).open("a", encoding="utf8") as log:
                log.write(
                    json.dumps(
                        dict(
                            op=name,
                            file=args.get("file"),
                            page=args.get("page"),
                            last=args.get("last"),
                            offset=args.get("offset"),
                            reused=v.reused,
                            reopen=bool(args.get("repeat")),
                            chars=sum(len(x.get("text", "")) for x in res["content"]),
                            error=res["isError"],
                        )
                    )
                    + "\n"
                )
        elif m in ("ping", "resources/list", "resources/templates/list", "prompts/list"):
            res = {
                "resources/list": {"resources": []},
                "resources/templates/list": {"resourceTemplates": []},
                "prompts/list": {"prompts": []},
            }.get(m, {})
        else:
            res = None
            reply["error"] = {"code": -32601, "message": "method not found"}
        if res is not None:
            reply["result"] = res
        print(json.dumps(reply, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    server(*sys.argv[1:])
