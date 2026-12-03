"""Looking at scanned documents as images. Ported from udyam-digital's KYC photo checks.

- Quality: a small logistic model over six numbers about the image (sharpness, brightness, contrast,
  ink, tilt, glare) gives the chance the scan is too poor to read. Card: models/scan_quality.json.
  It is trained on grainy scanner pages and on clean white pages (what a phone scanner app makes).
- Editing: error-level analysis. A JPEG saved again changes least where it was already compressed
  the most, so a piece pasted in after scanning stands out from the rest of the page.
  Card: models/scan_forgery.json.
- OCR: Tesseract (or RapidOCR with OCR_ENGINE=rapidocr) reads a scan when the LLM can't.

None of these approve or reject anything. They can ask the vendor for a clearer copy (when nothing
could be read) or ask a reviewer to look; the rules decide what that means.
"""

import io
import math
import os
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps, ImageStat

from app import ml
from app.ml import cards
from app.ml.logistic import fit_logistic, sigmoid
from app.pdf_lock import serialized

QUALITY_CARD = "scan_quality"
FORGERY_CARD = "scan_forgery"
FEATURES = ("sharpness", "brightness", "contrast", "ink_share", "skew", "glare_share")
INK_THRESHOLD = 150
GLARE_FLOOR = 250        # glare is at least this bright...
GLARE_ABOVE_PAPER = 6    # ...and brighter than the page's own paper by this much
MAX_SKEW_DEGREES = 12
RESAVE_QUALITY = 90
BLOCK = 32
BASELINE_QUANTILE = 0.99
SPOILED = ("blur3", "blur5", "dark", "glare", "crop", "faint")
KEPT = ("jpeg", "small75", "tilt3")
# Spoiled ways shown on clean white pages too. Not glare: on pure-white paper it can't be told from
# blank space by brightness (see glare_share).
SPOILED_ON_WHITE = tuple(how for how in SPOILED if how != "glare")
# What each feature means when it is the reason a scan looks unreadable.
PROBLEM_WORDS = {
    "sharpness": "blurry", "brightness": "too dark", "contrast": "faded or low contrast",
    "ink_share": "hardly any text visible (cut off or faded)", "skew": "tilted", "glare_share": "washed out by glare",
}


# ------------------------------------------------------------------ getting the image

@serialized
def embedded_jpeg(path: Path) -> bytes | None:
    """The largest JPEG image on page 1, exactly as stored (needed for error-level analysis)."""
    import pypdfium2
    from pypdfium2 import raw

    best = None
    pdf = pypdfium2.PdfDocument(str(path))
    try:
        for obj in pdf[0].get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE]):
            if "DCTDecode" not in obj.get_filters():
                continue
            buf = io.BytesIO()
            obj.extract(buf, fb_format=None)
            data = buf.getvalue()
            if data[:2] == b"\xff\xd8" and (best is None or len(data) > len(best)):
                best = data
    finally:
        pdf.close()
    return best


# Size limits before anything is turned into pixels (a tiny PDF can declare a page metres wide, and one
# render of it would take gigabytes). A page larger than MAX_PAGE_POINTS on a side (about 70 cm, well past
# A2) is not drawn at all: the document counts as unreadable, so a person looks at it. Within that, the
# drawing scale is lowered so no side passes MAX_RENDER_SIDE pixels. An embedded scan over MAX_IMAGE_PIXELS
# is refused before it is decoded (600 dpi A4 is about 35 million pixels).
MAX_PAGE_POINTS = 2000
MAX_RENDER_SIDE = 5000
MAX_IMAGE_PIXELS = 50_000_000
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS  # Pillow's own bomb guard: refuses images twice this size outright


class PageTooLarge(Exception):
    """A page or embedded image too big to draw safely. The document goes to a person, never a guess."""


@serialized
def check_page(page) -> tuple[float, float]:
    """The page's size in points, or PageTooLarge when either side passes MAX_PAGE_POINTS."""
    width, height = page.get_size()
    if not (0 < width <= MAX_PAGE_POINTS and 0 < height <= MAX_PAGE_POINTS):
        raise PageTooLarge(f"the page is {width:.0f} x {height:.0f} points, larger than this app reads")
    return width, height


@serialized
def render_page(page, scale: float):
    """`page.render(scale)`, after the size checks: a scale that would pass MAX_RENDER_SIDE is lowered."""
    width, height = check_page(page)
    scale = min(scale, MAX_RENDER_SIDE / max(width, height))
    return page.render(scale=scale)


MAX_PAGES = 20  # every document type is one or two pages; a long PDF is not read at all (a person looks at it)


@serialized
def page_count(path: Path) -> int | None:
    """How many pages the PDF says it has, read from its page tree without drawing or parsing any page. None
    when pdfium can't open it (the readers then fail in their own way)."""
    import pypdfium2

    try:
        pdf = pypdfium2.PdfDocument(str(path))
    except Exception:
        return None
    try:
        return len(pdf)
    finally:
        pdf.close()


def too_many_pages(path: Path) -> str | None:
    """Why the PDF is too long to read, or None. Checked before any reader touches it: building every page of a
    PDF with tens of thousands of pages takes seconds and hundreds of MB, whatever the first page looks like."""
    count = page_count(path)
    if count is not None and count > MAX_PAGES:
        return f"the PDF has {count} pages, more than this app reads ({MAX_PAGES})"
    return None


@serialized
def first_page_too_large(path: Path, pages: int = 2) -> str | None:
    """Why the document can't be drawn safely (its first `pages` pages, or its embedded scan), else None."""
    import pypdfium2

    try:
        pdf = pypdfium2.PdfDocument(str(path))
        try:
            for i in range(min(len(pdf), pages)):
                check_page(pdf[i])
        finally:
            pdf.close()
        jpeg = embedded_jpeg(path)
        if jpeg:
            _open_scan(jpeg)
    except PageTooLarge as error:
        return str(error)
    return None


def _open_scan(jpeg: bytes) -> Image.Image:
    try:
        image = Image.open(io.BytesIO(jpeg))  # reads the header only: nothing is decoded yet
    except Image.DecompressionBombError as error:
        raise PageTooLarge("the scanned image is larger than this app reads") from error
    if image.width * image.height > MAX_IMAGE_PIXELS:
        raise PageTooLarge(f"the scanned image is {image.width} x {image.height} pixels, larger than this app reads")
    return image


@serialized
def page_image(path: Path, jpeg: bytes | None = None) -> Image.Image:
    """Page 1 as an image: the embedded scan if there is one, else the page drawn. PageTooLarge if too big."""
    if jpeg:
        return _open_scan(jpeg).convert("RGB")
    import pypdfium2

    with pypdfium2.PdfDocument(str(path)) as pdf:
        bitmap = render_page(pdf[0], 1.6)
        try:
            return bitmap.to_pil().convert("RGB")
        finally:
            bitmap.close()


# ------------------------------------------------------------------ quality

def sharpness(image: Image.Image) -> float:
    return ImageStat.Stat(image.convert("L").filter(ImageFilter.FIND_EDGES)).var[0]


def _ink(image: Image.Image) -> Image.Image:
    return image.convert("L").point(lambda v: 0 if v < INK_THRESHOLD else 255)


def _row_score(mask: Image.Image, angle: float) -> float:
    rotated = mask.rotate(angle, resample=Image.BILINEAR, fillcolor=255)
    return ImageStat.Stat(rotated.resize((1, rotated.height), Image.BOX)).var[0]


def skew_angle(image: Image.Image) -> float:
    """The rotation that lines the text rows up best (degrees)."""
    mask = _ink(image)
    small = mask.resize((max(1, mask.width // 4), max(1, mask.height // 4)), Image.BOX)
    best = max(range(-MAX_SKEW_DEGREES, MAX_SKEW_DEGREES + 1), key=lambda a: _row_score(small, a))
    return max((best + step / 4 for step in range(-4, 5)), key=lambda a: _row_score(small, a))


def paper_level(histogram: list[int]) -> int:
    """How bright this page's paper is: the 25th percentile of the pixels that aren't ink. Grey on a
    scanner or camera picture (about 244 on ours), pure white (255) on a clean render or a scanner
    app's output. The low percentile keeps it right while glare covers up to three quarters of the paper."""
    paper = histogram[INK_THRESHOLD:]
    target, seen = sum(paper) * 0.25, 0
    for offset, count in enumerate(paper):
        seen += count
        if seen >= target:
            return INK_THRESHOLD + offset
    return 255


def glare_share(histogram: list[int]) -> float:
    """Share of the page brighter than its own paper: a light spot washing the page out.

    Measured against the paper, not against white: counting every near-white pixel called every
    clean white page 'washed out by glare' (99% chance unreadable). On a page whose paper is already
    pure white nothing can be brighter, so this reads 0 there; text a glare spot wiped from such a
    page simply isn't read, and the missing fields are asked for like any others."""
    cut = max(GLARE_FLOOR, paper_level(histogram) + GLARE_ABOVE_PAPER)
    return sum(histogram[cut:]) / sum(histogram)


def image_features(image: Image.Image, skew: float | None = None) -> dict[str, float]:
    gray = image.convert("L")
    stat = ImageStat.Stat(gray)
    histogram = gray.histogram()
    total = sum(histogram)
    return {
        "sharpness": math.log1p(sharpness(image)),
        "brightness": stat.mean[0] / 255,
        "contrast": stat.stddev[0] / 255,
        "ink_share": sum(histogram[:INK_THRESHOLD]) / total,
        "skew": abs(skew_angle(image) if skew is None else skew) / MAX_SKEW_DEGREES,
        "glare_share": glare_share(histogram),
    }


def degrade(image: Image.Image, how: str) -> Image.Image:
    if how.startswith("blur"):
        return image.filter(ImageFilter.GaussianBlur(int(how[4:])))
    if how == "dark":
        return image.point(lambda v: int(v * 0.3))
    if how == "faint":
        return image.point(lambda v: 200 + int(v * 55 / 255))
    if how == "glare":
        out = image.copy()
        w, h = out.size
        mask = Image.new("L", out.size, 0)
        side = math.sqrt(0.45)
        box = (int(w * (0.5 - side / 2)), int(h * (0.45 - side / 2)), int(w * (0.5 + side / 2)), int(h * (0.45 + side / 2)))
        ImageDraw.Draw(mask).ellipse(box, fill=250)
        out.paste(Image.new("RGB", out.size, (255, 255, 255)), (0, 0), mask.filter(ImageFilter.GaussianBlur(25)))
        return out
    if how == "crop":
        w, h = image.size
        return image.crop((int(w * 0.55), int(h * 0.6), w, h))
    if how.startswith("small"):
        scale = int(how[5:]) / 100
        return image.resize((int(image.width * scale), int(image.height * scale)), Image.LANCZOS)
    if how.startswith("tilt"):
        return image.rotate(int(how[4:]), expand=True, fillcolor=(245, 245, 245), resample=Image.BICUBIC)
    if how == "jpeg":
        buf = io.BytesIO()
        image.save(buf, "JPEG", quality=55)
        return Image.open(io.BytesIO(buf.getvalue())).convert("RGB")
    raise ValueError(how)


class QualityModel:
    def __init__(self, weights: dict, bias: float, mean: dict, scale: dict):
        self.weights, self.bias, self.mean, self.scale = weights, bias, mean, scale

    def _scaled(self, f: dict) -> dict[str, float]:
        return {k: (f[k] - self.mean[k]) / (self.scale[k] or 1.0) for k in FEATURES}

    def unreadable_chance(self, f: dict) -> float:
        return sigmoid(self.bias + sum(self.weights.get(k, 0.0) * x for k, x in self._scaled(f).items()))

    def problems(self, f: dict, n: int = 2) -> list[str]:
        """The features pushing this scan towards 'unreadable' the most, in plain words."""
        pushes = {k: self.weights.get(k, 0.0) * x for k, x in self._scaled(f).items()}
        return [PROBLEM_WORDS[k] for k, v in sorted(pushes.items(), key=lambda kv: -kv[1])[:n] if v > 0.5]

    @classmethod
    def fit(cls, rows: list[tuple[dict, bool]]) -> "QualityModel":
        mean = {k: sum(f[k] for f, _ in rows) / len(rows) for k in FEATURES}
        scale = {k: math.sqrt(sum((f[k] - mean[k]) ** 2 for f, _ in rows) / len(rows)) for k in FEATURES}
        model = cls({}, 0.0, mean, scale)
        model.weights, model.bias = fit_logistic([(model._scaled(f), 1.0 if bad else 0.0) for f, bad in rows],
                                                 l2=1.0, epochs=200, seed=0)
        return model

    def numbers(self) -> dict:
        return {"weights": self.weights, "bias": self.bias, "mean": self.mean, "scale": self.scale}

    @classmethod
    def from_card(cls) -> "QualityModel | None":
        card = cards.live(QUALITY_CARD)
        p = card.params if card else {}
        if not all(k in p for k in ("weights", "bias", "mean", "scale")):
            return None
        return cls(p["weights"], p["bias"], p["mean"], p["scale"])


def unreadable_limit() -> float:
    card = cards.live(QUALITY_CARD)
    return float(card.params.get("unreadable_chance_limit", 0.8)) if card else 0.8


# ------------------------------------------------------------------ editing (ELA)

def _resaved_difference(data: bytes) -> tuple[Image.Image, Image.Image] | None:
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
        if image.format != "JPEG":
            return None
        image = image.convert("RGB")
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
    buf = io.BytesIO()
    image.save(buf, "JPEG", quality=RESAVE_QUALITY)
    again = Image.open(io.BytesIO(buf.getvalue())).convert("RGB")
    return image, ImageChops.difference(image, again).convert("L")


def _blocks(diff: Image.Image) -> list[tuple[float, tuple[int, int]]]:
    out = []
    for y in range(0, diff.height - BLOCK + 1, BLOCK):
        for x in range(0, diff.width - BLOCK + 1, BLOCK):
            out.append((ImageStat.Stat(diff.crop((x, y, x + BLOCK, y + BLOCK))).mean[0], (x, y)))
    return out


def _baseline(values: list[float]) -> float:
    ordered = sorted(values)
    return max(ordered[int(len(ordered) * BASELINE_QUANTILE)], 1e-3)


def ela_score(data: bytes | None) -> float | None:
    """How far the most suspicious block of the image stands out: its re-save difference divided by
    the page's normal high level (the 99th percentile block). About 1 for a genuine scan; a piece pasted
    in after scanning stands out at 2 or more. None for non-JPEG.

    udyam-digital's version averaged the brightest 1% of pixels over the whole page, and scanner grain
    drowned the edit out. Comparing blocks against the rest of the same page is what separates them."""
    if not data or data[:2] != b"\xff\xd8":
        return None
    pair = _resaved_difference(data)
    if pair is None:
        return None
    blocks = _blocks(pair[1])
    if len(blocks) < 20:
        return None
    values = [v for v, _ in blocks]
    return round(max(values) / _baseline(values), 3)


def ela_map(data: bytes, threshold: float) -> bytes | None:
    """A picture for the reviewer: the scan in grey, with the blocks that stand out outlined in red."""
    pair = _resaved_difference(data)
    if pair is None:
        return None
    image, diff = pair
    blocks = _blocks(diff)
    base_level = _baseline([v for v, _ in blocks])
    flagged = [(x, y) for value, (x, y) in blocks if value / base_level > threshold]
    picture = ImageOps.autocontrast(image.convert("L")).point(lambda v: 120 + v * 135 // 255).convert("RGB")
    overlay = Image.new("RGBA", picture.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    for x, y in flagged:
        draw.rectangle((x, y, x + BLOCK - 1, y + BLOCK - 1), fill=(214, 40, 40, 90), outline=(214, 40, 40, 255), width=2)
    picture = Image.alpha_composite(picture.convert("RGBA"), overlay).convert("RGB")
    if flagged:  # show a band of the page around the flagged area, so the outline is big enough to read
        top = max(0, min(y for _, y in flagged) - 4 * BLOCK)
        bottom = min(picture.height, max(y for _, y in flagged) + 5 * BLOCK)
        picture = picture.crop((0, top, picture.width, bottom))
    if picture.width > 1000:
        picture = picture.resize((1000, int(picture.height * 1000 / picture.width)), Image.LANCZOS)
    out = io.BytesIO()
    picture.save(out, "PNG", optimize=True)
    return out.getvalue()


def forgery_threshold() -> float | None:
    card = cards.load_card(FORGERY_CARD)
    value = card.params.get("threshold") if card else None
    return float(value) if isinstance(value, (int, float)) else None


def edited(score: float | None) -> bool | None:
    threshold = forgery_threshold()
    return None if score is None or threshold is None else score > threshold


# ------------------------------------------------------------------ OCR

def ocr_engine() -> str | None:
    wanted = os.environ.get("OCR_ENGINE", "tesseract").strip().lower()
    if wanted == "off":
        return None
    if wanted == "rapidocr" and ml.available("rapidocr_onnxruntime"):
        return "rapidocr"
    return "tesseract" if shutil.which("tesseract") else ("rapidocr" if ml.available("rapidocr_onnxruntime") else None)


def prepare_for_ocr(image: Image.Image) -> Image.Image:
    angle = skew_angle(image)
    gray = image.convert("L")
    if abs(angle) >= 0.5:
        gray = gray.rotate(angle, resample=Image.BICUBIC, expand=True, fillcolor=255)
    gray = gray.resize((gray.width * 2, gray.height * 2), Image.LANCZOS)
    return ImageOps.autocontrast(gray.filter(ImageFilter.MedianFilter(3)))


class OcrFailed(Exception):
    """The OCR engine is there but couldn't read this page (timed out, crashed). The page then counts as
    unreadable and goes to a person; it must never stop the whole run."""


def ocr_timeout() -> float:
    try:
        return float(os.environ.get("VO_OCR_TIMEOUT", 60))
    except ValueError:
        return 60.0


def ocr(image: Image.Image) -> tuple[str, float] | None:
    """(text, mean word confidence 0-1), or None when no OCR engine is installed. Raises OcrFailed."""
    engine = ocr_engine()
    if engine is None:
        return None
    prepared = prepare_for_ocr(image)
    if engine == "rapidocr":
        try:
            return _rapid(prepared)
        except Exception as error:  # a model or runtime error inside RapidOCR
            raise OcrFailed(f"RapidOCR failed ({type(error).__name__})") from error
    return _tesseract(prepared)


def _tesseract(image: Image.Image) -> tuple[str, float]:
    limit = ocr_timeout()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "page.png"
        image.save(path)
        try:
            out = subprocess.run(["tesseract", str(path), "stdout", "--psm", "4", "tsv"],
                                 capture_output=True, text=True, check=True, timeout=limit,
                                 env={**os.environ, "OMP_THREAD_LIMIT": "1"}).stdout
        except subprocess.TimeoutExpired as error:
            raise OcrFailed(f"Tesseract timed out after {limit:.0f} s") from error
        except (subprocess.CalledProcessError, OSError) as error:
            raise OcrFailed(f"Tesseract failed ({type(error).__name__})") from error
    lines: dict = {}
    confs = []
    for row in out.splitlines()[1:]:
        cols = row.split("\t")
        if len(cols) < 12 or cols[0] != "5" or not cols[11].strip():
            continue
        lines.setdefault((int(cols[2]), int(cols[3]), int(cols[4])), []).append((int(cols[6]), cols[11].strip()))
        confs.append(float(cols[10]))
    text = "\n".join(" ".join(w for _, w in sorted(words)) for _, words in sorted(lines.items()))
    return text, (sum(confs) / len(confs) / 100 if confs else 0.0)


@lru_cache(maxsize=1)
def _rapid_engine():
    from rapidocr_onnxruntime import RapidOCR

    return RapidOCR()


def _rapid(image: Image.Image) -> tuple[str, float]:
    import numpy

    found, _ = _rapid_engine()(numpy.asarray(image.convert("RGB")))
    boxes = sorted(found or [], key=lambda f: (round(min(p[1] for p in f[0]) / 20), min(p[0] for p in f[0])))
    rows: list[list] = []
    for box, text, score in boxes:
        top = min(p[1] for p in box)
        if rows and abs(rows[-1][0] - top) < 15:
            rows[-1][1].append(text)
        else:
            rows.append([top, [text]])
    scores = [float(s) for _, _, s in found or []]
    return "\n".join(" ".join(r[1]) for r in rows), (sum(scores) / len(scores) if scores else 0.0)


# ------------------------------------------------------------------ one call for the pipeline

def quality(path: Path) -> dict:
    """Image quality only: the six features, and the quality model's chance and problem words. No error-level
    analysis, no editing check: for the vendor's live document check (ADR-0008), whose work and timing must not
    depend on whether a scan looks edited."""
    image = page_image(path, embedded_jpeg(path))
    features = image_features(image)
    result: dict = {}
    model = QualityModel.from_card()
    if model:
        result["unreadable_chance"] = round(model.unreadable_chance(features), 3)
        result["problems"] = model.problems(features)
    return result


def analyse(path: Path, save=None) -> dict:
    """Everything we can say about a scanned page as an image. `save(name, png_bytes)` stores the ELA
    picture (by default in the file store, under ela/)."""
    jpeg = embedded_jpeg(path)
    image = page_image(path, jpeg)
    features = image_features(image)
    result: dict = {"features": {k: round(v, 4) for k, v in features.items()}}
    model = QualityModel.from_card()
    if model:
        result["unreadable_chance"] = round(model.unreadable_chance(features), 3)
        result["problems"] = model.problems(features)
    score = ela_score(jpeg)
    result["ela_score"] = score
    result["edited"] = edited(score)
    card = cards.load_card(FORGERY_CARD)
    result["forgery_status"] = card.status if card else "off"
    if jpeg and result["edited"]:
        picture = ela_map(jpeg, forgery_threshold())
        if picture:
            name = f"{hash_bytes(jpeg)}.png"
            if save is None:
                from app import files
                files.store().put(f"ela/{name}", picture)
            else:
                save(name, picture)
            result["ela_map"] = name
    return result


def hash_bytes(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()[:24]


# ------------------------------------------------------------------ drift

OUTSIDE_LIMIT = 0.1    # more than this share of live scans outside the training range: retrain
SET_ASIDE_LIMIT = 0.25  # more than this share of live scans set aside as unreadable: watch
RANGE_MARGIN = 0.05    # of the training range, added on each side so values at the edge don't count


def reference(rows: list[tuple[dict, bool]]) -> dict:
    """Saved on the card at training time: each measurement's range over all training pages."""
    ranges = {}
    for k in FEATURES:
        values = [f[k] for f, _ in rows]
        margin = (max(values) - min(values)) * RANGE_MARGIN
        ranges[k] = [round(min(values) - margin, 4), round(max(values) + margin, 4)]
    return {"feature_ranges": ranges}


def drift_report(params: dict, live: list[dict], limit: float) -> dict:
    """How live scans compare with the pages the model learned from. `live`: each scan's analysis.

    - retrain: over 10% of scans have a measurement outside the training range. The model never saw pages
      like these, so its score means little. White paper read as glare would have shown here on every page.
    - watch: over 25% of scans are set aside as unreadable: vendors are sending worse scans, or the
      model has started to misjudge good ones.
    Not PSI, unlike the risk model: the training pages come from 19 templated documents, so each
    measurement's training spread is narrow, and in a simulation PSI called ordinary traffic 'retrain'
    (3.3, over 0.25) while finding nothing wrong with it."""
    from app.ml import drift

    ranges = params.get("feature_ranges")
    rows = [s for s in live if s.get("features")]
    if not ranges:
        return {"rows": len(rows), "unit": "scans", "label": "not set up"}
    outside = {k: drift.outside_share([s["features"][k] for s in rows], *ranges[k]) for k in FEATURES}
    unseen = sorted((k for k, v in outside.items() if v > OUTSIDE_LIMIT), key=lambda k: -outside[k])
    chances = [s["unreadable_chance"] for s in rows if s.get("unreadable_chance") is not None]
    set_aside = sum(c >= limit for c in chances) / len(chances) if chances else None
    if len(rows) < drift.MIN_LIVE_ROWS:
        label = "not enough data"
    elif unseen:
        label = "retrain"
    elif set_aside is not None and set_aside > SET_ASIDE_LIMIT:
        label = "watch"
    else:
        label = "stable"
    return {
        "rows": len(rows), "unit": "scans", "label": label,
        "outside_training": {PROBLEM_WORDS[k]: round(outside[k], 3) for k in unseen},
        "set_aside_share": round(set_aside, 3) if set_aside is not None else None,
    }
