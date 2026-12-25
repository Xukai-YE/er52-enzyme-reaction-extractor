"""Source-only cues for DEV routing and anchored reading. No paper ids, learned labels or network.

Never skip a paper, never decide polarity from the router. Preserve mixed content, uncertainty,
units and qualifications in the actual extracts. A preview with omitted sections is not evidence
that a reaction or an assayed material was absent.
"""

from collections import Counter
from dataclasses import dataclass, asdict
import hashlib
import re
from pathlib import Path

from lxml import etree

ACCESSION = re.compile(
    r"(?<![\w])(?:[OPQ][0-9][A-Z0-9]{3}[0-9]|[A-NR-Z][0-9](?:[A-Z][A-Z0-9]{2}[0-9]){1,2}|"
    r"[A-Z]{3}\d{5,7}|[NXWYA]P_\d{6,9}|[A-Z]{1,2}\d{5,8}|[NX][MRCGTW]_\d{6,9})(?:\.\d+)?(?!\w)"
)
PROTEIN = re.compile(
    r"\b(?:UniProt(?:KB)?|protein accession|GenBank|accession (?:no|number|code)|"
    r"(?:amino[ -]acid|protein|nucleotide|gene) sequence|FASTA|PDB (?:code|entry|ID))\b",
    re.I,
)
POINT = re.compile(r"(?<!\w)[ACDEFGHIKLMNPQRSTVWY]\d{1,4}[ACDEFGHIKLMNPQRSTVWY](?!\w)")
PANEL = re.compile(
    r"\b(?:substrate (?:scope|panel|spectrum|range|specificit\w*)|screen(?:ing|ed)?|combinatorial|"
    r"library|libraries|high[ -]throughput|saturation mutagenesis|panel of|substrate promiscuity)\b",
    re.I,
)
ACTION = re.compile(
    r"\b(?:cataly[sz]\w*|convert\w*|conversion\w*|activit\w*|kinetic\w*|yields?|transformation\w*|"
    r"products?|substrates?|turnover|regioselectiv\w*|stereoselectiv\w*|assay\w*|metaboli\w*)\b",
    re.I,
)
CAUTION = re.compile(
    r"\b(?:not|negligible|undetect\w*|inactive|trace|putative|may|suggest\w*|propos\w*|"
    r"no (?:activity|conversion|product)|endogenous|control|lysate|whole[ -]cell|cascade|coupled)\b",
    re.I,
)
DATA = re.compile(r"(?:\d\s*(?:[%‰]|(?:[μµnm]?[Mm]|mg|mol|s|h)(?:\b|[−⁻-])))|±|\bk\s*cat\b", re.I)
RESULTS = re.compile(
    r"\b(?:results?|discussion|characteri[sz]ation|activit\w*|selectivit\w*|evaluation|functional|conversion)\b",
    re.I,
)
NORMAL = re.compile(r"\s+")


def clean(s):
    return NORMAL.sub(" ", s).strip()


def tag(n):
    return etree.QName(n).localname if isinstance(n.tag, str) else ""


def mixed(n):
    """Keep adjacency across inline superscripts and subscripts. Mark cell boundaries explicitly."""

    def parts(q):
        if q.text:
            yield q.text
        for e in q:
            k = tag(e)
            if not k:  # comment or processing instruction
                if e.tail:
                    yield e.tail
                continue
            if k in ("tr", "p", "label", "title", "caption", "fn"):
                yield " "
            if k in ("th", "td"):
                yield " | "
            yield from parts(e)
            if k in ("tr", "p", "label", "title", "caption", "fn"):
                yield " "
            if e.tail:
                yield e.tail

    return clean("".join(parts(n)))


@dataclass(frozen=True)
class Block:
    index: int
    kind: str
    section: str
    path: str
    body: str
    label: str = ""

    @property
    def digest(self):
        return hashlib.sha256(self.body.encode("utf8")).hexdigest()

    def export(self):
        return dict(asdict(self), sha256=self.digest)


def blocks(xml):
    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        remove_comments=False,
        huge_tree=False,
    )
    root = etree.fromstring(xml, parser=parser)
    tree = root.getroottree()
    out = []

    def add(n, kind, section, body=None):
        value = mixed(n) if body is None else body
        if value:
            label = next((mixed(y) for y in n if tag(y) == "label"), "")
            out.append(Block(len(out) + 1, kind, section, tree.getpath(n), value, label))

    def walk(n, sec):
        if not isinstance(n.tag, str):
            return
        name = tag(n)
        if name in (
            "ref-list",
            "journal-meta",
            "contrib-group",
            "permissions",
            "ack",
            "funding-group",
            "sub-article",
            "bio",
        ):
            return
        if name == "sec":
            own = next((mixed(q) for q in n if tag(q) == "title"), "")
            sec = " / ".join(k for k in (sec, own) if k)
        if name in (
            "abstract",
            "article-title",
            "fig",
            "table-wrap",
            "supplementary-material",
            "boxed-text",
            "disp-formula",
        ):
            add(n, name, sec)
            return
        if name in ("p", "list-item", "fn"):
            # Nested carriers are indexed separately, in addition to their surrounding sentence.
            if any(
                tag(e)
                in (
                    "table-wrap",
                    "fig",
                    "supplementary-material",
                    "boxed-text",
                    "disp-formula",
                    "list",
                )
                for e in n
            ):
                buf = [n.text or ""]
                for e in n:
                    if tag(e) in (
                        "table-wrap",
                        "fig",
                        "supplementary-material",
                        "boxed-text",
                        "disp-formula",
                        "list",
                    ):
                        walk(e, sec)
                        buf.append(" ")
                    elif tag(e):
                        buf.extend(e.itertext(with_tail=False)) if not len(e) else buf.append(
                            mixed(e)
                        )
                    buf.append(e.tail or "")
                add(n, name, sec, clean("".join(buf)))
            else:
                add(n, name, sec)
            return
        for e in n:
            walk(e, sec)

    walk(root, "")
    return out


def measure(items, assets):
    body = "\n".join(t.body for t in items)
    kinds = Counter(t.kind for t in items)
    files = [Path(x["path"]).suffix.lower() for x in assets if x.get("role") == "SUPPORTING"]
    cells = [t.body.count(" | ") for t in items if t.kind == "table-wrap"]
    return dict(
        chars=len(body),
        paragraphs=kinds["p"],
        figures=kinds["fig"],
        tables=len(cells),
        table_cells=sum(cells),
        peak_cells=max(cells, default=0),
        result_paragraphs=sum(t.kind == "p" and bool(RESULTS.search(t.section)) for t in items),
        identifiers=len(set(ACCESSION.findall(body))),
        material_mentions=len(PROTEIN.findall(body)),
        variant_labels=len(set(POINT.findall(body))),
        panel_mentions=len(PANEL.findall(body)),
        raw_literal=bool(re.search(r"[ACDEFGHIKLMNPQRSTVWY]{45,}", body)),
        identity_assets=sum(
            x in (".fasta", ".faa", ".gb", ".gff", ".fna", ".gbk", ".fa") for x in files
        ),
        sheets=sum(x in (".xlsx", ".xls", ".csv", ".tsv", ".ods") for x in files),
        supplements=len(files),
        actions=len(ACTION.findall(body)),
        measured_blocks=sum(bool(ACTION.search(t.body) and DATA.search(t.body)) for t in items),
    )


def decisions(f):
    """Literature-only routing. Absence of a cue is never a stop or a scientific judgment."""
    identity = bool(
        f["identifiers"] or f["material_mentions"] or f["raw_literal"] or f["identity_assets"]
    )
    multiplicity = bool(
        f["variant_labels"] >= 8
        or f["identifiers"] >= 8
        or (f["panel_mentions"] >= 4 and (f["sheets"] or f["peak_cells"] >= 100))
    )
    missing = f["chars"] < 2000 or f["paragraphs"] < 5
    base = "max" if missing or multiplicity else "high"
    lean = "medium" if base == "high" and not identity and f["variant_labels"] == 0 else base
    return dict(
        main=lean, conservative=base, material=identity, complexity=multiplicity, incomplete=missing
    )


def rank(t):
    if t.kind in ("abstract", "article-title"):
        return 1024
    if t.kind in ("fig", "table-wrap", "supplementary-material"):
        return 512
    b = t.body
    return (
        40 * bool(ACTION.search(b))
        + 28 * bool(RESULTS.search(t.section))
        + 22 * bool(DATA.search(b))
        + 25 * bool(PROTEIN.search(b) or ACCESSION.search(b))
        + 18 * bool(POINT.search(b))
        + 12 * bool(PANEL.search(b))
        + 7 * bool(CAUTION.search(b))
    )


def preview(items, limit, threshold=40):
    """Return whole source blocks with stable ids. Never truncate a table or claim.
    Exact positions, body digests and omitted ranges can be requested individually.
    """
    assert len({t.index for t in items}) == len(items)
    budget = limit
    selected = {}
    for t in sorted(items, key=lambda x: (-rank(x), x.index)):
        if rank(t) < threshold:
            continue
        a = f"[{t.index}] {t.body}\n"
        if len(a) > budget:
            continue
        budget -= len(a)
        selected[t.index] = a
    missing = [t.index for t in items if t.index not in selected]
    return dict(
        text="".join(selected[k] for k in sorted(selected)),
        selected=sorted(selected),
        omitted=missing,
        chars=limit - budget,
        unshown_carriers=[
            t.index for t in items if t.index not in selected and t.kind in ("fig", "table-wrap")
        ],
    )
