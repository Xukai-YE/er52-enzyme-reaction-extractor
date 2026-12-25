"""Article-scoped addresses, conservative checks against the supplied views."""

import re
import hashlib
import unicodedata
from collections import defaultdict

FILE = re.compile(r"(?i)(?<![A-Za-z0-9])F\s*0*([1-9]\d{0,5})(?![A-Za-z0-9])")
CELL = re.compile(r"(?<![A-Za-z0-9])([A-Z]{1,3})([1-9]\d{0,6})(?![A-Za-z0-9])")
TABLE = re.compile(r"\b(?:Table\s*=?\s*|T)([Ss]?\d+)\b", re.I)
SHEET = re.compile(r'(?:\bsheet\s*=\s*"([^"]+)"|(?:^|\s)([^\s;!]+)!)', re.I)
START = re.compile(
    r"\s+(?:p(?:age)?\s*\d+|paras?\.?\s*\d+|table|fig|member|sheet|panel|T\d+\b|image)", re.I
)
PANEL = re.compile(
    r"\bFig(?:ure)?\.?\s*=?\s*[Ss]?\d+\s*[a-z](?:\s*[,/&]\s*[a-z])*\s*[,/&]\s*$", re.I
)
FIGNO = re.compile(r"\bFig(?:ure)?\.?\s*=?\s*([Ss]?\d+)(?!\d)", re.I)
BLOCK = re.compile(r"\bp(?:age)?\s*(\d+)\s+b(\d+)\b", re.I)
PARA = re.compile(r"\bparas?\.?\s*(\d+)\b", re.I)
MEMBER = re.compile(r"\bmember\s*=?\s*(\d+)", re.I)


def container(part):
    s = SHEET.search(part)
    if s:
        return ("sheet", s[1] or s[2])
    t = TABLE.search(part)
    if t:
        return ("table", t[1].upper())
    return None


def locate(evidence):
    """Classify overloaded tokens before checking for supplied file IDs."""
    files = []
    cells = []
    panels = []
    blocks = []
    references = []
    questionable = []
    for clause in re.split(r"[;；|\n]", evidence):
        anchors = []
        for m in FILE.finditer(clause):
            before = clause[anchors[-1].end() : m.start()] if anchors else ""
            after = clause[m.end() :]
            if anchors and PANEL.search(before) and re.match(r"\s*[×xX*]", after):
                panels.append(m[0])
                continue
            if (
                anchors
                and container(before)
                and not START.match(after)
                and (CELL.fullmatch(m[0]) or before.rstrip().endswith(":"))
            ):
                continue
            anchors.append(m)
            files.append(int(m[1]))
        for idx, m in enumerate(anchors):
            source = int(m[1])
            part = clause[
                m.end() : anchors[idx + 1].start() if idx + 1 < len(anchors) else len(clause)
            ]
            member = MEMBER.search(part)
            member = member[1] if member else ""
            for kind, rx in (("block", BLOCK), ("para", PARA)):
                for a in rx.finditer(part):
                    blocks.append((source, kind, *a.groups()))
            for kind, rx in (("table", TABLE), ("figure", FIGNO)):
                for a in rx.finditer(part):
                    references.append((source, kind, a[1].upper()))
            box = container(part)
            if box is None:
                continue
            prefix = SHEET.search(part) or TABLE.search(part)
            for c in CELL.finditer(part, prefix.end()):
                left = part[: c.start()].rstrip()
                right = part[c.end() :].lstrip()
                if right.startswith(".") and right[1:2].isdigit():
                    continue
                if re.search(r"(?:\bfig(?:ure)?\.?|\bpanel)\s*$", left, re.I):
                    continue
                if c[1] == "F" and START.match(part[c.end() :]):
                    questionable.append(c[0])
                    continue
                cells.append(
                    dict(
                        file=source,
                        kind=box[0],
                        name=box[1],
                        member=member,
                        column=c[1],
                        row=int(c[2]),
                        span=left.endswith(":") or right.startswith(":"),
                    )
                )
    return dict(
        files=list(dict.fromkeys(files)),
        cells=cells,
        panels=panels,
        blocks=blocks,
        references=references,
        questionable=questionable,
    )


def compact(x):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", x).replace("−", "-"))


def number_match(value, quantity):
    a, b = compact(value), compact(quantity)
    if not re.search(r"\d", b):
        return "no_number"
    if a == b:
        return "exact"
    if re.fullmatch(re.escape(b) + r"\[\d+\]", a):
        return "footnote"
    return "mismatch"


class View:
    def __init__(self, packet):
        files = packet["coverage"]["files"]
        self.fingerprints = {int(x["id"][1:]): x["sha256"] for x in files}
        if len(self.fingerprints) != len(files) or any(
            not re.fullmatch(r"F[1-9]\d*", x["id"]) for x in files
        ):
            raise ValueError("file identifiers must be unique and positive")
        self.visible = {int(x["id"][1:]) for x in files if x["provided"]}
        self.cells = defaultdict(list)
        self.blocks = defaultdict(list)
        self.headings = defaultdict(list)
        self.lines = []
        self.source_lines = defaultdict(list)
        for line in packet["text"].splitlines():
            a = re.match(r"^\[F(\d+) (.+?)\]\s+(.*)$", line)
            if not a or int(a[1]) not in self.visible:
                continue
            f, loc, text = int(a[1]), a[2], a[3]
            self.lines.append((f, loc, text))
            self.source_lines[(f, loc)].append(text)
            for kind, rx in (("block", BLOCK), ("para", PARA)):
                pos = rx.match(loc)
                if pos:
                    self.blocks[f, kind, *pos.groups()].append(text)
            h = re.match(r"^\s*(Table|Fig(?:ure)?\.?)\s+([Ss]?\d+)\b(?:[.:)| ]|$)", text, re.I)
            if h:
                typ = "table" if h[1].lower() == "table" else "figure"
                self.headings[f, typ, h[2].upper()].append((loc, text))
            tb = re.match(r"table=(\d+)\b.*\bheader\b", loc, re.I)
            if tb:
                self.headings[f, "table", tb[1]].append((loc, text))
            row = re.search(r"\brow\s+(\d+)$", loc)
            box = container(loc)
            if not row or not box:
                continue
            member = MEMBER.search(loc)
            for pair in text.split(" | "):
                c = re.fullmatch(r"([A-Z]{1,3})(\d+)?(?:/[^=]*)?=(.+)", pair.strip())
                if c and (not c[2] or c[2] == row[1]):
                    self.cells[(f, *box, c[1], int(row[1]))].append(
                        (member[1] if member else "", c[3], loc)
                    )

    def text_support(self, ref):
        """Use an exact indexed line or a unique block/paragraph. Every citation must resolve."""
        found = []
        for token in re.split(r"[;；\n]", ref):
            token = token.strip()
            quoted = re.fullmatch(r"\[F([1-9]\d*) ([^\[\]\n]+)\]", token)
            plain = re.fullmatch(r"F([1-9]\d*)\s+(.+)", token)
            if quoted:
                f = int(quoted[1])
                label = quoted[2]
                parts = self.source_lines.get((f, label), ())
                # A data row may verify a value, but never the causal assertion by itself.
                if re.search(r"\brow\s+\d+$", label, re.I):
                    return []
            elif plain:
                f = int(plain[1])
                label = plain[2]
                match = BLOCK.fullmatch(label) or PARA.fullmatch(label)
                if not match:
                    return []
                kind = "block" if match.re is BLOCK else "para"
                parts = self.blocks.get((f, kind, *match.groups()), ())
            else:
                return []
            if len(parts) != 1 or not re.search(r"[^\W\d_]{2,}", parts[0]):
                return []
            found.append(
                (
                    dict(file=f, label=label, sha256=hashlib.sha256(parts[0].encode()).hexdigest()),
                    parts[0],
                )
            )
        return found

    def readout_seen(self, ref, quantity):
        """Check every typed readout against a unique supplied point or an explicit text index."""
        for token in re.split(r"[;；\n]", ref):
            token = token.strip()
            if self.text_support(token):
                continue
            z, _ = self.resolve(token, quantity)
            if z["missing"] or z["questionable"] or not z["cells"] or z["blocks"]:
                return False
            if any(t not in ("exact", "footnote", "no_number") for t in z["checks"]):
                return False
            if set(z["files"]) != {c["file"] for c in z["cells"]}:
                return False
            if len(z["anchors"]) != len(z["cells"]):
                return False
            if re.search(r"\b(?:page|p|para|panel|fig(?:ure)?)\.?\s*\d+", token, re.I):
                return False
        return True

    def resolve(self, evidence, quantity):
        info = locate(evidence)
        info["missing"] = sorted(set(info["files"]) - self.visible)
        checks = []
        anchors = []
        context = []
        for c in info["cells"]:
            key = (c["file"], c["kind"], c["name"], c["column"], c["row"])
            vals = [t for t in self.cells.get(key, ()) if not c["member"] or c["member"] == t[0]]
            if c["span"]:
                state = "range"
            elif not vals:
                state = "not_seen"
            elif len(vals) > 1:
                state = "ambiguous"
            else:
                state = number_match(vals[0][1], quantity)
                anchors.append((key[0], "cell", vals[0][2], key[3], key[4]))
            checks.append(state)
        for key in info["blocks"]:
            v = self.blocks.get(key, [])
            if len(v) == 1:
                context.append(("block", list(key), v[0]))
                anchors.append(key)
        for key in info["references"]:
            caption = self.headings.get(key, [])
            # Only unique headings. Do not treat article-level language as evidence.
            distinct = {t for _, t in caption}
            if len(distinct) == 1:
                context.append(("heading", list(key), caption[0][1][:400]))
        info["checks"] = checks
        info["anchors"] = sorted(set(anchors))
        return info, context
