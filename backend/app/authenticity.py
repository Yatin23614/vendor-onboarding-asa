"""Is this file what it says it is? Readers of the traces a document file carries (ADR-0012).

Readers only. Every function here turns a file into facts; `checks.check_authenticity` turns the facts into
rows, and those rows are passed, review or skipped: never a failure, never a block, never a request to the
vendor. Called by the full pipeline only, never by the vendor's live document check (doccheck.py, ADR-0008).

1. Digital signature. A PDF that carries a signature (a /ByteRange in its bytes) is checked with pyHanko:
   the signed bytes still match the signature (cryptography), the signer's certificate chains to a root we pin,
   and nothing was added after signing. The pinned root here is a synthetic test CA ("Test GSTN CA",
   app/trust/test_gstn_ca.pem). A real deployment must swap in the official GSTN / issuer roots
   (VO_SIGNATURE_ROOTS). Unsigned is normal (most uploads are scans) and counts for nothing.
2. Editing software and re-saves. The PDF's Producer / Creator / XMP and the scan's EXIF, XMP and Photoshop
   blocks are searched for design and image editors (Canva, Photoshop, GIMP, online PDF editors...).
   A PDF saved again after it was first written (an incremental update: a second %%EOF) or modified long
   after it was created is noted too, unless a signature explains it.
3. Reuse across applicants. The exact bytes (sha256), the text (for PDFs with a text layer) and a 256-bit
   difference hash of the page (for scans) are compared with documents sent by OTHER vendors. The same
   vendor's earlier runs (same run chain, same portal account, same tax ID or the same company name) never
   count: sending your own certificate again is not reuse.
4. A learned score (card models/document_authenticity.json). A small logistic model over image and file
   measurements gives the chance a document was made or touched by hand, an editor or an image generator.
   Trained on synthetic documents only, so it stays in shadow until real labelled documents clear the bar in
   scripts/train_models.py; in shadow it is shown to staff and adds no row.
"""

import datetime
import hashlib
import io
import logging
import math
import os
import re
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter, ImageOps, ImageStat

from app import ml
from app.ml import cards
from app.ml.logistic import fit_logistic, sigmoid
from app.pdf_lock import serialized

CARD = "document_authenticity"
TRUST_DIR = Path(__file__).resolve().parent / "trust"
DEFAULT_ROOT = TRUST_DIR / "test_gstn_ca.pem"

# ------------------------------------------------------------------ 1. digital signature

SIGNED_MARK = b"/ByteRange"
# What a signature check can say. Only "intact" passes; "unsigned" and "not_checked" are skipped.
SIGNATURE_STATES = ("unsigned", "intact", "changed", "invalid", "untrusted", "not_checked")
_WORST = {"invalid": 4, "changed": 3, "untrusted": 2, "intact": 1}


def root_paths() -> list[Path]:
    """The certificate roots a signature must chain to: VO_SIGNATURE_ROOTS (PEM files, separated by commas),
    else the synthetic test CA. Production sets the official issuer roots here."""
    raw = os.environ.get("VO_SIGNATURE_ROOTS", "").strip()
    return [Path(p.strip()) for p in raw.split(",") if p.strip()] if raw else [DEFAULT_ROOT]


@lru_cache(maxsize=8)
def _roots(paths: tuple[str, ...]) -> tuple:
    from asn1crypto import pem, x509

    out = []
    for p in paths:
        data = Path(p).read_bytes()
        for _kind, _headers, der in (pem.unarmor(data, multiple=True) if pem.detect(data) else [(None, None, data)]):
            out.append(x509.Certificate.load(der))
    return tuple(out)


def trust_roots() -> tuple:
    return _roots(tuple(str(p) for p in root_paths()))


def root_names() -> list[str]:
    try:
        return [_common_name(c) for c in trust_roots()]
    except (OSError, ValueError):
        return []


def signature(data: bytes) -> dict:
    """{"status": one of SIGNATURE_STATES, "signer", "signed_at", "signatures", "detail"}. Never raises."""
    if SIGNED_MARK not in data:
        return {"status": "unsigned"}
    if not ml.available("pyhanko"):
        return {"status": "not_checked", "detail": "pyHanko is not installed"}
    from pyhanko.pdf_utils.misc import PdfError
    from pyhanko.sign.general import CMSExtractionError, CMSStructuralError

    try:
        return _validate(data)
    except (PdfError, CMSExtractionError, CMSStructuralError, ValueError, KeyError, TypeError) as error:
        # a broken signature dictionary or signature blob is a bad signature, never a crash
        return {"status": "invalid", "detail": f"the signature could not be read ({type(error).__name__})"}
    except Exception as error:  # anything else is our problem, not the file's: say it wasn't checked
        return {"status": "not_checked", "detail": f"the signature check failed ({type(error).__name__})"}


def _common_name(cert) -> str | None:
    if cert is None:
        return None
    native = cert.subject.native
    return native.get("common_name") or cert.subject.human_friendly


def _validate(data: bytes) -> dict:
    from pyhanko.pdf_utils.reader import PdfFileReader
    from pyhanko.sign.validation.errors import SignatureValidationError
    from pyhanko.sign.validation import validate_pdf_signature
    from pyhanko.sign.validation.status import SignatureCoverageLevel
    from pyhanko_certvalidator import ValidationContext

    reader = PdfFileReader(io.BytesIO(data), strict=False)
    found = reader.embedded_signatures
    if not found:
        return {"status": "invalid", "detail": "the file is marked as signed but holds no readable signature"}
    try:
        roots = list(trust_roots())
    except (OSError, ValueError):
        roots = []
    results = []
    quiet = logging.getLogger("pyhanko")
    level = quiet.level
    quiet.setLevel(logging.CRITICAL)  # an untrusted chain is logged with a traceback: it is a result here, not an error
    try:
        for embedded in found:
            # No fetching: revocation lists and OCSP are not asked over the network (soft-fail), so a check is
            # quick and works offline. A production setup with real roots can turn fetching on.
            context = ValidationContext(trust_roots=roots, allow_fetching=False, revocation_mode="soft-fail")
            try:
                status = validate_pdf_signature(embedded, signer_validation_context=context)
            except SignatureValidationError as error:
                results.append({"status": "invalid", "detail": str(error)[:200]})
                continue
            entry = {
                "signer": _common_name(status.signing_cert),
                "signed_at": status.signer_reported_dt.isoformat() if status.signer_reported_dt else None,
                "coverage": status.coverage.name if status.coverage else None,
                "modification": status.modification_level.name if status.modification_level else None,
            }
            if not (status.intact and status.valid):
                entry.update(status="invalid", detail="the signed bytes no longer match the signature")
            elif status.coverage != SignatureCoverageLevel.ENTIRE_FILE:
                entry.update(status="changed", detail="the file was changed after it was signed")
            elif not status.trusted:
                entry.update(status="untrusted", detail="the signer's certificate does not chain to a pinned root")
            else:
                entry.update(status="intact")
            results.append(entry)
    finally:
        quiet.setLevel(level)
    worst = max(results, key=lambda r: _WORST.get(r["status"], 0))
    return {**worst, "signatures": len(results)}


# ------------------------------------------------------------------ 2. editing software and re-saves

# Design, image and online editors. Not Acrobat, Word or Distiller: real issuers make documents with those.
EDITORS = (
    ("Canva", r"canva"), ("Adobe Photoshop", r"photoshop"), ("Adobe Illustrator", r"illustrator"),
    ("Adobe Express", r"adobe express"), ("GIMP", r"\bgimp\b"), ("Inkscape", r"inkscape"),
    ("Affinity", r"affinity (photo|designer|publisher)"), ("Pixelmator", r"pixelmator"),
    ("Paint.NET", r"paint\.net"), ("Photopea", r"photopea"), ("Picsart", r"picsart"), ("Fotor", r"fotor"),
    ("Snapseed", r"snapseed"), ("iLovePDF", r"ilovepdf"), ("Smallpdf", r"smallpdf"), ("Sejda", r"sejda"),
    ("PDFescape", r"pdfescape"), ("PDF Candy", r"pdf ?candy"), ("pdfFiller", r"pdffiller"), ("DocFly", r"docfly"),
    ("Soda PDF", r"soda ?pdf"), ("PDF-XChange Editor", r"pdf-xchange editor"), ("Foxit PhantomPDF", r"phantompdf"),
)
_EDITOR_PATTERNS = [(name, re.compile(pattern, re.I)) for name, pattern in EDITORS]
_XMP_TAGS = re.compile(rb"<(xmp:CreatorTool|pdf:Producer|xmp:Creator)>([^<]{1,200})</|"
                       rb"(xmp:CreatorTool|pdf:Producer)=\"([^\"]{1,200})\"")
_PDF_DATE = re.compile(r"D:(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?(Z|[+\-]\d{2}'?\d{2}'?)?")


def editor_name(text: str | None) -> str | None:
    for name, pattern in _EDITOR_PATTERNS:
        if text and pattern.search(text):
            return name
    return None


def pdf_date(value: str | None) -> datetime.datetime | None:
    m = _PDF_DATE.match((value or "").strip())
    if not m:
        return None
    parts = [int(x) if x else d for x, d in zip(m.groups()[:6], (0, 1, 1, 0, 0, 0))]
    try:
        stamp = datetime.datetime(*parts)
    except ValueError:
        return None
    zone = m.group(7)
    if zone and zone != "Z":
        digits = zone.replace("'", "")
        offset = datetime.timedelta(hours=int(digits[1:3]), minutes=int(digits[3:5] or 0))
        stamp -= offset if digits[0] == "+" else -offset
    return stamp


def revisions(data: bytes) -> int:
    """How many times the PDF was written: one %%EOF per save. A linearized ("fast web view") file has one
    extra by design, so it is not counted."""
    count = len(re.findall(rb"%%EOF", data))
    if b"/Linearized" in data[:1024]:
        count -= 1
    return max(count, 1)


def _jpeg_traces(jpeg: bytes) -> list[dict]:
    out = []
    try:
        image = Image.open(io.BytesIO(jpeg))
        software = image.getexif().get(0x0131)
        if software:
            out.append({"where": "scan EXIF Software", "value": str(software)[:120]})
        xmp = image.info.get("xmp")
        if isinstance(xmp, (bytes, str)):
            raw = xmp if isinstance(xmp, bytes) else xmp.encode("utf-8", "ignore")
            out += [{"where": "scan XMP", "value": v} for v in _xmp_values(raw)]
            if b"photoshop:" in raw:
                out.append({"where": "scan XMP", "value": "Photoshop metadata block"})
        for marker, payload in getattr(image, "applist", []):
            if marker == "APP13" and payload.startswith(b"Photoshop 3.0"):
                out.append({"where": "scan APP13 block", "value": "Photoshop 3.0 resource block"})
    except (OSError, ValueError, Image.DecompressionBombError):
        pass
    return out


def _xmp_values(raw: bytes) -> list[str]:
    from xml.etree import ElementTree

    values = []
    # Prefixes are arbitrary in XML; use namespace URIs and read both elements and attributes.
    # Do not expand entity definitions from an uploaded metadata packet.
    if len(raw) <= 1_000_000 and not re.search(rb"<!\s*(DOCTYPE|ENTITY)", raw, re.I):
        try:
            root = ElementTree.fromstring(raw)
        except (ElementTree.ParseError, ValueError):
            pass
        else:
            tags = {"{http://ns.adobe.com/xap/1.0/}CreatorTool",
                    "{http://ns.adobe.com/pdf/1.3/}Producer"}
            for node in root.iter():
                if node.tag in tags and node.text and node.text.strip():
                    values.append(node.text.strip()[:120])
                values.extend(v.strip()[:120] for k, v in node.attrib.items() if k in tags and v.strip())
    for m in _XMP_TAGS.finditer(raw):
        value = (m.group(2) or m.group(4) or b"").decode("utf-8", "ignore").strip()
        if value:
            values.append(value[:120])
    return list(dict.fromkeys(values))


def _pdf_xmp_values(data: bytes) -> list[str]:
    """Read the catalog's metadata stream, including Flate-compressed XMP packets."""
    from pyhanko.pdf_utils.reader import PdfFileReader

    reader = PdfFileReader(io.BytesIO(data), strict=False)
    metadata = reader.root.get('/Metadata')
    if metadata is None:
        return []
    return _xmp_values(metadata.get_object().data)


@serialized
def editor_traces(data: bytes, path: Path, jpeg: bytes | None, signature_status: str) -> dict:
    """{"editors": [{"where", "value", "tool"}], "modified_after_created": {...} | None, "saved_again": {...} | None}."""
    import pypdfium2

    seen: list[dict] = []
    meta: dict = {}
    try:
        pdf = pypdfium2.PdfDocument(str(path))
        try:
            meta = {k: v for k, v in pdf.get_metadata_dict().items() if v}
        finally:
            pdf.close()
    except Exception:
        meta = {}
    for key in ("Producer", "Creator"):
        if meta.get(key):
            seen.append({"where": f"PDF {key}", "value": str(meta[key])[:120]})
    seen += [{"where": "PDF XMP", "value": v} for v in _xmp_values(data)]
    try:
        seen += [{"where": "PDF XMP", "value": v} for v in _pdf_xmp_values(data)]
    except Exception:
        # Broken or absent XMP must not hide the other metadata sources.
        pass
    if jpeg:
        seen += _jpeg_traces(jpeg)
    editors = []
    for item in seen:
        tool = editor_name(item["value"]) or ("Adobe Photoshop" if "Photoshop" in item["value"] else None)
        if tool:
            editors.append({**item, "tool": tool})

    signed = signature_status not in ("unsigned", "not_checked")
    modified = None
    created, changed = pdf_date(meta.get("CreationDate")), pdf_date(meta.get("ModDate"))
    if created and changed and not signed:  # signing stamps a new ModDate: the signature row judges that file
        gap = (changed - created).total_seconds() / 60
        if changed != created:
            modified = {"created": created.isoformat(), "modified": changed.isoformat(), "gap_minutes": round(gap)}
    saved = revisions(data)
    saved_again = {"revisions": saved} if saved > 1 and not signed else None
    return {"editors": editors, "modified_after_created": modified, "saved_again": saved_again,
            "producer": meta.get("Producer"), "creator": meta.get("Creator")}


# ------------------------------------------------------------------ 3. fingerprints, for reuse across applicants

HASH_SIDE = 16                 # a 16 x 16 difference hash: 256 bits
SAME_PICTURE_BITS = 20         # at most this many of 256 bits differ: the same page saved again (about 13 after a
                               # resize and re-save); two different pages of one template differ in 34 or more
MIN_TEXT_CHARS = 40            # less text than this says too little to call two documents the same


def text_hash(text: str | None) -> str | None:
    words = re.sub(r"\s+", " ", (text or "").lower()).strip()
    if len(words) < MIN_TEXT_CHARS:
        return None
    return hashlib.sha256(words.encode("utf-8")).hexdigest()


def image_hash(image: Image.Image) -> str:
    """A difference hash: for each of 16 rows of a 17 x 16 thumbnail, whether each pixel is brighter than the
    next. 256 bits, as 64 hex digits. Survives re-saving, rescaling and light noise; a different page of the
    same template still differs in many bits (tests/test_authenticity.py checks every sample pair)."""
    gray = ImageOps.autocontrast(image.convert("L"), cutoff=1).resize((HASH_SIDE + 1, HASH_SIDE), Image.LANCZOS)
    pixels = list(gray.tobytes())
    bits = 0
    for row in range(HASH_SIDE):
        for col in range(HASH_SIDE):
            left = pixels[row * (HASH_SIDE + 1) + col]
            right = pixels[row * (HASH_SIDE + 1) + col + 1]
            bits = (bits << 1) | (1 if left > right else 0)
    return f"{bits:0{HASH_SIDE * HASH_SIDE // 4}x}"



def hash_distance(a: str, b: str) -> int:
    return (int(a, 16) ^ int(b, 16)).bit_count()


def fingerprint(text: str | None, image: Image.Image | None) -> dict:
    """The text hash for a document with a text layer; the picture hash for a scan (no text layer)."""
    if text_hash(text):
        return {"text_hash": text_hash(text), "image_hash": None}
    return {"text_hash": None, "image_hash": image_hash(image) if image is not None else None}


def _chain_root(conn, run_id: str) -> str:
    seen = set()
    while run_id and run_id not in seen:
        seen.add(run_id)
        row = conn.execute("SELECT parent_id FROM runs WHERE id = ?", (run_id,)).fetchone()
        if not row or not row["parent_id"]:
            return run_id
        run_id = row["parent_id"]
    return run_id


def _who(conn, run_id: str) -> dict | None:
    row = conn.execute("SELECT id, owner_user_id, submission FROM runs WHERE id = ?", (run_id,)).fetchone()
    if not row:
        return None
    from app import db, ids

    sub = db.loads(row["submission"]) or {}
    return {"run_id": row["id"], "root": _chain_root(conn, row["id"]), "owner": row["owner_user_id"],
            "tax": ids.tax_key((sub.get("tax") or {}).get("tax_id")),
            "name": (sub.get("company") or {}).get("legal_name")}


def same_vendor(a: dict, b: dict) -> bool:
    """The same applicant: one run chain, one portal account, one tax ID, or the same company name."""
    from app import names

    if a["root"] == b["root"]:
        return True
    if a["owner"] is not None and a["owner"] == b["owner"]:
        return True
    if a["tax"] and a["tax"] == b["tax"]:
        return True
    return names.compare(a["name"], b["name"]) == "same"


def reused_by_others(conn, run_id: str, document_id: str, sha256: str, prints: dict) -> list[dict]:
    """Documents of OTHER vendors with the same bytes, the same text or the same picture. Each:
    {"run_id", "vendor_id", "how"}. The same vendor's earlier runs never count."""
    me = _who(conn, run_id)
    if me is None:
        return []
    found: dict[str, tuple[str, str]] = {}  # other document id -> (its run, how it matched)
    for row in conn.execute("SELECT id, run_id FROM documents WHERE sha256 = ? AND id <> ?", (sha256, document_id)):
        found.setdefault(row["id"], (row["run_id"], "identical file"))
    if prints.get("text_hash"):
        for row in conn.execute("SELECT document_id, run_id FROM document_fingerprints WHERE text_hash = ? "
                                "AND document_id <> ?", (prints["text_hash"], document_id)):
            found.setdefault(row["document_id"], (row["run_id"], "same text"))
    if prints.get("image_hash"):
        for row in conn.execute("SELECT document_id, run_id, image_hash FROM document_fingerprints "
                                "WHERE image_hash IS NOT NULL AND document_id <> ?", (document_id,)):
            if hash_distance(row["image_hash"], prints["image_hash"]) <= SAME_PICTURE_BITS:
                found.setdefault(row["document_id"], (row["run_id"], "same picture"))
    out, seen_runs = [], set()
    for _doc, (other_run, how) in sorted(found.items(), key=lambda kv: kv[1]):
        if other_run in seen_runs:
            continue
        seen_runs.add(other_run)
        them = _who(conn, other_run)
        if them is None or same_vendor(me, them):
            continue
        vendor = conn.execute("SELECT id FROM vendors WHERE run_id = ?", (other_run,)).fetchone()
        out.append({"run_id": other_run, "vendor_id": vendor["id"] if vendor else None, "how": how})
    return out


def remember(conn, document_id: str, run_id: str, sha256: str, prints: dict) -> None:
    conn.execute("INSERT INTO document_fingerprints (document_id, run_id, sha256, text_hash, image_hash, created_at) "
                 "VALUES (?,?,?,?,?,?) ON CONFLICT (document_id) DO NOTHING",
                 (document_id, run_id, sha256, prints.get("text_hash"), prints.get("image_hash"), _now()))


def _now() -> str:
    from app import db

    return db.now()


# ------------------------------------------------------------------ 4. the learned score

FEATURES = ("noise_residual", "jpeg_quant", "ela_spread", "text_layer", "font_count", "stroke_irregularity",
            "overlay_regions", "smooth_image")
FEATURE_WORDS = {
    "noise_residual": "almost no sensor grain", "jpeg_quant": "saved at an unusual JPEG quality",
    "ela_spread": "parts compressed differently", "text_layer": "a typed text layer",
    "font_count": "many different fonts", "stroke_irregularity": "long hand-drawn pen strokes",
    "overlay_regions": "flat patches laid over the page", "smooth_image": "a picture with no scanner grain",
}
WORK_WIDTH = 800
NOISE_REFERENCE = 0.2   # a scanner page's typical paper grain (mean residual against a 3x3 median, about 0.2)
FLAT_BLOCK = 16
PEN_WIDTH = 400          # the ink map for pen strokes is this many pixels wide
INK_LEVEL = 140


def font_count(data: bytes) -> int:
    return len({m.group(1).split(b"+")[-1] for m in _FONT.finditer(data)})


_FONT = re.compile(rb"/BaseFont\s*/([A-Za-z0-9+\-_,]+)")


def stroke_irregularity(gray: Image.Image) -> float:
    """Share of the ink in long, thin, curving strokes: a signature, a circled value, a note in the margin.
    Each joined piece of ink on a small ink map is measured: printed words are short and dense, and filled
    bands and ruled lines are flat; a pen stroke is wide AND tall AND mostly empty inside its box."""
    small = gray.convert("L").resize((PEN_WIDTH, max(1, int(gray.height * PEN_WIDTH / gray.width))), Image.BOX)
    width, height = small.size
    ink = bytearray(1 if v < INK_LEVEL else 0 for v in small.tobytes())
    total = sum(ink)
    if not total:
        return 0.0
    seen = bytearray(len(ink))
    pen = 0
    for start, value in enumerate(ink):
        if not value or seen[start]:
            continue
        stack, count = [start], 0
        seen[start] = 1
        left = top = 1 << 30
        right = bottom = -1
        while stack:
            i = stack.pop()
            count += 1
            y, x = divmod(i, width)
            left, right, top, bottom = min(left, x), max(right, x), min(top, y), max(bottom, y)
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    nx, ny = x + dx, y + dy
                    if 0 <= nx < width and 0 <= ny < height:
                        j = ny * width + nx
                        if ink[j] and not seen[j]:
                            seen[j] = 1
                            stack.append(j)
        box_w, box_h = right - left + 1, bottom - top + 1
        if box_w >= width * 0.04 and box_h >= height * 0.012 and count / (box_w * box_h) < 0.3:
            pen += count
    return pen / total


def noise_residual(gray: Image.Image) -> float:
    """Grain on the paper: the mean difference from a 3x3 median, over light pixels away from ink only (ink
    edges would swamp it). A scanner or camera leaves grain; a rendered or generated page has almost none."""
    smooth = gray.filter(ImageFilter.MedianFilter(3))
    paper = smooth.point(lambda v: 255 if v > 200 else 0).filter(ImageFilter.MinFilter(5))
    if ImageStat.Stat(paper).mean[0] < 255 * 0.05:  # hardly any paper (a dark photo): grain can't be judged
        return NOISE_REFERENCE
    return ImageStat.Stat(ImageChops.difference(gray, smooth), paper).mean[0]


def overlay_share(gray: Image.Image, noise: float) -> float:
    """On a grainy page, the share of blocks that are exactly flat and light: a patch laid over the scan.
    A clean page (no grain) is flat everywhere, so it says nothing there (0)."""
    if noise < NOISE_REFERENCE / 2:
        return 0.0
    flat = total = 0
    for y in range(0, gray.height - FLAT_BLOCK + 1, FLAT_BLOCK):
        for x in range(0, gray.width - FLAT_BLOCK + 1, FLAT_BLOCK):
            stat = ImageStat.Stat(gray.crop((x, y, x + FLAT_BLOCK, y + FLAT_BLOCK)))
            total += 1
            flat += stat.stddev[0] < 0.05 and stat.mean[0] > 200
    return flat / total if total else 0.0


def jpeg_quant(jpeg: bytes | None) -> float:
    """The mean of the JPEG's luminance quantisation table, over 100 (scanners: about 0.05-0.15 at quality
    75-85; an editor's or generator's export at quality 95+: under 0.03). 0 without a JPEG."""
    if not jpeg:
        return 0.0
    try:
        tables = Image.open(io.BytesIO(jpeg)).quantization or {}
    except (OSError, ValueError, Image.DecompressionBombError):
        return 0.0
    first = tables.get(0)
    return round(sum(first) / len(first) / 100, 4) if first else 0.0


def features(data: bytes, image: Image.Image, text_layer: bool, jpeg: bytes | None) -> dict[str, float]:
    from app import scan

    ela = scan.ela_score(jpeg) if jpeg else None
    out = {
        "noise_residual": 0.0, "jpeg_quant": jpeg_quant(jpeg),
        "ela_spread": round(min(ela, 5.0), 4) if ela is not None else 1.0,
        "text_layer": 1.0 if text_layer else 0.0, "font_count": float(min(font_count(data), 8)),
        "stroke_irregularity": 0.0, "overlay_regions": 0.0, "smooth_image": 0.0,
    }
    if text_layer:  # a typed page: grain, pen strokes and pasted patches are questions about pictures
        return out
    gray = image.convert("L")
    if gray.width > WORK_WIDTH:
        gray = gray.resize((WORK_WIDTH, int(gray.height * WORK_WIDTH / gray.width)), Image.BILINEAR)
    noise = noise_residual(gray)
    out.update({
        "noise_residual": round(math.log1p(noise), 4),
        "stroke_irregularity": round(stroke_irregularity(gray), 4),
        "overlay_regions": round(overlay_share(gray, noise) * 100, 4),
        "smooth_image": round(max(0.0, 1 - noise / NOISE_REFERENCE), 4),
    })
    return out


class Model:
    """Logistic regression over scaled FEATURES: the chance a document is not a plain original."""

    def __init__(self, weights: dict, bias: float, mean: dict, scale: dict):
        self.weights, self.bias, self.mean, self.scale = weights, bias, mean, scale

    def _scaled(self, f: dict) -> dict[str, float]:
        return {k: (f[k] - self.mean[k]) / (self.scale[k] or 1.0) for k in FEATURES}

    def chance(self, f: dict) -> float:
        return sigmoid(self.bias + sum(self.weights.get(k, 0.0) * x for k, x in self._scaled(f).items()))

    def reasons(self, f: dict, n: int = 2) -> list[str]:
        pushes = {k: self.weights.get(k, 0.0) * x for k, x in self._scaled(f).items()}
        return [FEATURE_WORDS[k] for k, v in sorted(pushes.items(), key=lambda kv: -kv[1])[:n] if v > 0.5]

    @classmethod
    def fit(cls, rows: list[tuple[dict, bool]]) -> "Model":
        mean = {k: sum(f[k] for f, _ in rows) / len(rows) for k in FEATURES}
        scale = {k: math.sqrt(sum((f[k] - mean[k]) ** 2 for f, _ in rows) / len(rows)) for k in FEATURES}
        model = cls({}, 0.0, mean, scale)
        model.weights, model.bias = fit_logistic([(model._scaled(f), 1.0 if bad else 0.0) for f, bad in rows],
                                                 l2=1.0, epochs=200, seed=0)
        return model

    def numbers(self) -> dict:
        return {"weights": self.weights, "bias": self.bias, "mean": self.mean, "scale": self.scale}

    @classmethod
    def from_card(cls, card: "cards.Card | None") -> "Model | None":
        p = card.params if card else {}
        if not all(k in p for k in ("weights", "bias", "mean", "scale")):
            return None
        return cls(p["weights"], p["bias"], p["mean"], p["scale"])


def model_score(f: dict) -> dict:
    """{"status": live | shadow | off, "chance", "flagged", "reasons"}. Off without a card."""
    card = cards.load_card(CARD)
    model = Model.from_card(card)
    if card is None or model is None or card.status == "off":
        return {"status": "off"}
    chance = model.chance(f)
    threshold = float(card.params.get("threshold", 0.5))
    return {"status": card.status, "chance": round(chance, 3), "threshold": threshold,
            "flagged": chance >= threshold, "reasons": model.reasons(f) if chance >= threshold else []}


# ------------------------------------------------------------------ one call for the pipeline

def inspect(path: Path, text: str | None = None) -> dict:
    """Every reader on one file: {"signature", "editing", "fingerprint", "features", "model"}. A reader that
    fails says so in its own part ({"error": ...}); the others still run, and the run never stops."""
    from app import scan

    data = Path(path).read_bytes()
    out: dict = {}
    out["signature"] = signature(data)
    jpeg = image = None
    try:
        jpeg = scan.embedded_jpeg(Path(path))
    except Exception:
        jpeg = None
    try:
        out["editing"] = editor_traces(data, Path(path), jpeg, out["signature"]["status"])
    except Exception as error:
        out["editing"] = {"error": type(error).__name__}
    try:
        if scan.too_many_pages(Path(path)) or scan.first_page_too_large(Path(path)):
            raise scan.PageTooLarge("too large to draw")
        image = scan.page_image(Path(path), jpeg)
    except Exception as error:
        image = None
        out["image_error"] = type(error).__name__
    if text is None:
        try:
            from app.extract import pdf_text

            text = pdf_text(Path(path))
        except Exception:
            text = ""
    out["fingerprint"] = fingerprint(text, image)
    if image is not None:
        try:
            f = features(data, image, bool(text and text.strip()), jpeg)
            out["features"] = f
            out["model"] = model_score(f)
        except Exception as error:
            out["model"] = {"status": "error", "error": type(error).__name__}
    else:
        out["model"] = {"status": "error", "error": out.get("image_error", "no image")}
    return out


def inspect_document(conn, path: Path, run_id: str, document_id: str, sha256: str) -> dict:
    """`inspect`, plus the documents of other vendors this one matches (looked up before this document's own
    fingerprint is stored, so it never matches itself). Never raises: a failure is {"error": ...}."""
    try:
        facts = inspect(path)
    except Exception as error:
        return {"error": type(error).__name__}
    facts["reused_by"] = reused_by_others(conn, run_id, document_id, sha256, facts["fingerprint"])
    remember(conn, document_id, run_id, sha256, facts["fingerprint"])
    return facts


def staff_view(facts: dict) -> dict:
    """What the run page shows staff about one document (no fingerprints: they mean nothing to a person)."""
    if facts.get("error"):
        return {"error": facts["error"]}
    sig = facts.get("signature") or {}
    editing = facts.get("editing") or {}
    model = facts.get("model") or {}
    return {
        "signature": {k: sig.get(k) for k in ("status", "signer", "signed_at", "detail") if sig.get(k)},
        "editors": sorted({e["tool"] for e in editing.get("editors") or []}),
        "producer": editing.get("producer"),
        "saved_again": (editing.get("saved_again") or {}).get("revisions"),
        "modified_after_created": editing.get("modified_after_created"),
        "reused_by": [r["run_id"] for r in facts.get("reused_by") or []],
        "model": {k: model.get(k) for k in ("status", "chance", "flagged", "reasons") if k in model},
    }
