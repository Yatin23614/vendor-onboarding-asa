"""Builds the synthetic reference data and the demo submissions.

    python -m scripts.make_samples      (from backend/)

Writes backend/data/*.csv and backend/samples/<scenario>/ (meta.json, submission.json, PDFs).
Every company, person, tax ID and bank account is invented; the IDs are generated with valid
check digits so the format checks have something real to test. Scenarios 01-09 are Indian; 10-14 are
from the UK, Germany and the US (ADR-0011).
"""

import csv
import io
import json
import random
import shutil
from pathlib import Path

from PIL import Image, ImageFilter
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from app import ids, registry

BACKEND = Path(__file__).resolve().parent.parent
DATA = BACKEND / "data"
SAMPLES = BACKEND / "samples"
rng = random.Random(2026)


# ------------------------------------------------------------------ ID makers

def gstin(state: str, pan: str, entity: str = "1") -> str:
    first14 = f"{state}{pan}{entity}Z"
    return first14 + ids.gstin_check_char(first14)


def gb_vat(seven: str) -> str:
    total = sum(int(d) * w for d, w in zip(seven, range(8, 1, -1)))
    return f"GB{seven}{(-total) % 97:02d}"


def de_vat(eight: str) -> str:
    return f"DE{eight}{ids.de_vat_check_digit(eight)}"


def iban(country: str, bban: str) -> str:
    return f"{country}{ids.iban_check_digits(country, bban)}{bban}"


def routing(eight: str) -> str:
    return eight + ids.routing_check_digit(eight)


def fmt_iban(value: str) -> str:
    return " ".join(value[i:i + 4] for i in range(0, len(value), 4))


# ------------------------------------------------------------------ PDF drawing

def draw_doc(title: str, issuer: str, rows: list[tuple[str, str]], footer: str, accent: str = "#1f3a8a",
             subtitle: str | None = None, extra: list[str] | None = None, *, producer: str | None = None,
             value_fonts: tuple[str, ...] | None = None, patch: tuple[int, str] | None = None,
             invariant: bool | None = None) -> bytes:
    """One synthetic page. The keyword-only options exist for the authenticity samples (ADR-0012) and leave
    every other document exactly as before: `producer` names the software in the PDF's metadata,
    `value_fonts` cycles the font of the values (a page remade in a design editor), and `patch` = (row, text)
    lays a white box over that row's value and types a new value in another font."""
    buf = io.BytesIO()
    pdf = canvas.Canvas(buf, pagesize=A4, invariant=invariant)
    if producer:
        pdf.setProducer(producer)
        pdf.setCreator(producer)
    width, height = A4
    pdf.setFillColor(HexColor(accent))
    pdf.rect(0, height - 70, width, 70, stroke=0, fill=1)
    pdf.setFillColor(HexColor("#ffffff"))
    pdf.setFont("Helvetica-Bold", 11)
    pdf.drawString(40, height - 30, issuer)
    pdf.setFont("Helvetica", 8)
    pdf.drawString(40, height - 45, "This is a synthetic document generated for a case-study demo.")
    pdf.setFillColor(HexColor("#111111"))
    pdf.setFont("Helvetica-Bold", 17)
    pdf.drawString(40, height - 110, title)
    y = height - 130
    if subtitle:
        pdf.setFont("Helvetica", 10)
        pdf.drawString(40, y, subtitle)
        y -= 18
    y -= 12
    for i, (label, value) in enumerate(rows):
        pdf.setFont("Helvetica-Bold", 10)
        pdf.drawString(40, y, f"{label}:")
        pdf.setFont(value_fonts[i % len(value_fonts)] if value_fonts else "Helvetica", 10)
        pdf.drawString(230, y, value)
        if patch and patch[0] == i:
            pdf.setFillColor(HexColor("#ffffff"))
            pdf.rect(226, y - 4, 320, 16, stroke=0, fill=1)
            pdf.setFillColor(HexColor("#111111"))
            pdf.setFont("Courier-Bold", 10.5)
            pdf.drawString(231, y, patch[1])
        y -= 22
    for line in extra or []:
        y -= 6
        pdf.setFont("Helvetica", 9)
        pdf.drawString(40, y, line)
        y -= 14
    pdf.setStrokeColor(HexColor("#999999"))
    pdf.line(40, 90, width - 40, 90)
    pdf.setFont("Helvetica-Oblique", 8)
    pdf.drawString(40, 75, footer)
    pdf.save()
    return buf.getvalue()


SCAN_SCALE = 1.6
SCAN_QUALITY = 80


def scan_image(pdf_bytes: bytes, angle: float = 1.4) -> Image.Image:
    """What a scanner makes of a page: rendered, tilted, grainy, slightly soft."""
    import pypdfium2

    page = pypdfium2.PdfDocument(pdf_bytes)[0]
    return scan_effects(page.render(scale=SCAN_SCALE).to_pil().convert("L"), angle)


def scan_effects(image: Image.Image, angle: float = 1.4) -> Image.Image:
    """A scanner's tilt, grain and softness on a rendered page (grey, "L")."""
    if angle:
        image = image.rotate(angle, expand=True, fillcolor=245, resample=Image.BICUBIC)
    noise = Image.effect_noise(image.size, 18).convert("L")
    return Image.blend(image, noise, 0.08).filter(ImageFilter.GaussianBlur(0.4)).convert("RGB")


def image_pdf(image: Image.Image, quality: int = SCAN_QUALITY) -> bytes:
    """Save an image as an image-only PDF (JPEG inside, like a scanner's)."""
    out = io.BytesIO()
    image.save(out, format="PDF", resolution=150, quality=quality)
    return out.getvalue()


def jpeg_round_trip(image: Image.Image) -> Image.Image:
    buf = io.BytesIO()
    image.save(buf, "JPEG", quality=SCAN_QUALITY)
    return Image.open(io.BytesIO(buf.getvalue())).convert("RGB")


def scanned(pdf_bytes: bytes, angle: float = 1.4) -> bytes:
    return image_pdf(scan_image(pdf_bytes, angle))


def row_box(row: int, subtitle: bool = False) -> tuple[int, int, int, int]:
    """Pixel box (at scan scale, no tilt) around the value of row `row` in a draw_doc page."""
    height = A4[1]
    y = height - 142 - (18 if subtitle else 0) - 22 * row
    s = SCAN_SCALE
    return int(225 * s), int((height - y - 13) * s), int(545 * s), int((height - y + 5) * s)


def edited_scan(genuine: bytes, altered: bytes, row: int) -> bytes:
    """A forger's edit: take the genuine scan (already a JPEG), paste in a crisp piece rendered from an
    altered page over one row, and save it as a JPEG again."""
    import pypdfium2

    scan = jpeg_round_trip(scan_image(genuine, angle=0))
    clean = pypdfium2.PdfDocument(altered)[0].render(scale=SCAN_SCALE).to_pil().convert("RGB")
    box = row_box(row)
    scan.paste(clean.crop(box), box[:2])
    return image_pdf(scan)


def photo_of(pdf_bytes: bytes) -> bytes:
    """A dark, blurry phone photo of a page."""
    image = scan_image(pdf_bytes, angle=4)
    image = image.filter(ImageFilter.GaussianBlur(6)).point(lambda v: int(v * 0.32))
    return image_pdf(image.resize((image.width * 2 // 3, image.height * 2 // 3)))


# ------------------------------------------------------------------ document templates

def gst_certificate(gstin_value, legal, trade, address, state, issued):
    return draw_doc("Form GST REG-06: Registration Certificate", "Government of India · Goods and Services Tax", [
        ("GSTIN", gstin_value), ("Legal Name", legal), ("Trade Name", trade or "-"),
        ("Constitution of Business", "Private Limited Company" if "PRIVATE LIMITED" in legal else "Proprietorship"),
        ("Principal Place of Business", f"{address}, {state}"), ("Date of Issue", issued), ("Status", "Active"),
    ], "Certificate issued electronically. Synthetic specimen.", accent="#7a4b00")


def mca_certificate(legal, cin, date, state):
    return draw_doc("Certificate of Incorporation", "Government of India · Ministry of Corporate Affairs", [
        ("Name of Company", legal), ("Corporate Identity Number", cin), ("Date of Incorporation", date),
        ("Jurisdiction", f"Registrar of Companies, {state}"),
    ], "Registrar of Companies. Synthetic specimen.", accent="#264653",
        subtitle="Pursuant to sub-section (2) of section 7 of the Companies Act, 2013")


def cheque_letter(bank, holder, account, ifsc, date, branch):
    return draw_doc("Bank Account Confirmation", f"{bank} · {branch}", [
        ("Account Holder", holder), ("Account Number", account), ("IFSC", ifsc), ("Bank Name", bank),
        ("Account Type", "Current Account"), ("Date", date),
    ], "Authorised signatory, branch manager. Synthetic specimen.", accent="#0b5394",
        extra=["We confirm that the above account is maintained with us and is in good standing."])


def insurance(insured, policy, insurer, limit, expiry, start):
    return draw_doc("Certificate of Insurance", insurer, [
        ("Named Insured", insured), ("Policy Number", policy), ("Insurer", insurer),
        ("Type", "Commercial General Liability"), ("Each Occurrence Limit", limit), ("Policy Start", start),
        ("Expiry Date", expiry),
    ], "This certificate is issued as a matter of information only. Synthetic specimen.", accent="#38761d")


# ------------------------------------------------------------------ authenticity samples (ADR-0012)
#
# The kinds of file the authenticity checks look for, each made from a plain page: signed by a synthetic test CA
# (and then edited, or broken), remade in a design editor, saved again, a scan tagged by Photoshop, a scan with
# pen marks, and a smooth picture like an image generator's. Used by the tests (tests/test_authenticity.py), by
# the learned score's training (scripts/train_models.py authenticity) and by the demo scenario 15. Every key is
# made fresh: no private key is ever written to disk or committed, only the test CA's public certificate.

PEN = 40  # ink of a pen stroke on a grey page


def make_test_ca(name: str = "Test GSTN CA") -> dict:
    """A throwaway certificate authority and one signing certificate under it (RSA 2048, valid 2025-2035)."""
    import datetime

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    def subject(common):
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common),
                          x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Synthetic test issuer (not a real CA)")])

    start = datetime.datetime(2025, 1, 1, tzinfo=datetime.timezone.utc)
    end = datetime.datetime(2035, 12, 31, tzinfo=datetime.timezone.utc)
    usage = dict(content_commitment=False, key_encipherment=False, data_encipherment=False, key_agreement=False,
                 encipher_only=False, decipher_only=False)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca = (x509.CertificateBuilder().subject_name(subject(name)).issuer_name(subject(name))
          .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
          .not_valid_before(start).not_valid_after(end)
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True, **usage), critical=True)
          .sign(ca_key, hashes.SHA256()))
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    leaf = (x509.CertificateBuilder().subject_name(subject(f"{name} signing service")).issuer_name(ca.subject)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(start).not_valid_after(end)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=False, crl_sign=False,
                                         **{**usage, "content_commitment": True}), critical=True)
            .sign(ca_key, hashes.SHA256()))
    return {"ca": ca, "ca_key": ca_key, "leaf": leaf, "key": key}


def ca_pem(ca: dict) -> bytes:
    from cryptography.hazmat.primitives import serialization

    return ca["ca"].public_bytes(serialization.Encoding.PEM)


def sign_pdf(pdf: bytes, ca: dict) -> bytes:
    """Sign the whole file with the CA's signing certificate (pyHanko, an incremental update)."""
    from asn1crypto import keys, x509
    from cryptography.hazmat.primitives import serialization
    from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
    from pyhanko.sign import signers
    from pyhanko_certvalidator.registry import SimpleCertificateStore

    der = serialization.Encoding.DER
    cert = x509.Certificate.load(ca["leaf"].public_bytes(der))
    root = x509.Certificate.load(ca["ca"].public_bytes(der))
    key = keys.PrivateKeyInfo.load(ca["key"].private_bytes(der, serialization.PrivateFormat.PKCS8,
                                                           serialization.NoEncryption()))
    signer = signers.SimpleSigner(signing_cert=cert, signing_key=key,
                                  cert_registry=SimpleCertificateStore.from_certs([root]))
    out = signers.sign_pdf(IncrementalPdfFileWriter(io.BytesIO(pdf)),
                           signers.PdfSignatureMetadata(field_name="IssuerSignature"), signer=signer)
    return out.getvalue()


def save_again(pdf: bytes, text: str = "2026-11-30", at: tuple[int, int] = (226, 600)) -> bytes:
    """Open the PDF and save a change as an incremental update (what an online editor or "edit and save" in a
    viewer does): a white box at `at` (points from the bottom left), and new text typed on it."""
    from pyhanko.pdf_utils import generic
    from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter

    writer = IncrementalPdfFileWriter(io.BytesIO(pdf))
    font = writer.add_object(generic.DictionaryObject({
        generic.NameObject("/Type"): generic.NameObject("/Font"),
        generic.NameObject("/Subtype"): generic.NameObject("/Type1"),
        generic.NameObject("/BaseFont"): generic.NameObject("/Courier")}))
    x, y = at
    content = f"q 1 g {x} {y} 320 16 re f Q BT /FEdit 10 Tf {x + 5} {y + 4} Td ({text}) Tj ET".encode()
    stream = writer.add_object(generic.StreamObject(stream_data=content))
    writer.add_stream_to_page(0, stream, resources=generic.DictionaryObject({
        generic.NameObject("/Font"): generic.DictionaryObject({generic.NameObject("/FEdit"): font})}))
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def break_signature(signed: bytes) -> bytes:
    """Change one byte inside the signed part of the file (in the Producer text), as a crude edit would."""
    data = bytearray(signed)
    at = signed.find(b"/Producer")
    at = signed.find(b"(", at) + 1
    data[at] = ord("X") if data[at] != ord("X") else ord("Y")
    return bytes(data)


def jpeg_pdf(jpeg: bytes) -> bytes:
    """An image-only PDF that holds these JPEG bytes exactly (Pillow's PDF writer re-encodes, and would drop the
    EXIF and Photoshop blocks a scanner app or editor wrote)."""
    width, height = Image.open(io.BytesIO(jpeg)).size
    w_pt, h_pt = width * 72 / 150, height * 72 / 150
    draw = f"q {w_pt:.2f} 0 0 {h_pt:.2f} 0 0 cm /Im0 Do Q".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {w_pt:.2f} {h_pt:.2f}] "
        f"/Resources << /XObject << /Im0 4 0 R >> >> /Contents 5 0 R >>".encode(),
        f"<< /Type /XObject /Subtype /Image /Width {width} /Height {height} /ColorSpace /DeviceRGB "
        f"/BitsPerComponent 8 /Filter /DCTDecode /Length {len(jpeg)} >>\nstream\n".encode() + jpeg + b"\nendstream",
        f"<< /Length {len(draw)} >>\nstream\n".encode() + draw + b"\nendstream",
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, 1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    out.write(b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets))
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


def photoshop_scan(pdf: bytes, software: str = "Adobe Photoshop 25.0 (Windows)") -> bytes:
    """A scan opened and saved again in Photoshop: its EXIF names the software and it carries a Photoshop block."""
    image = jpeg_round_trip(scan_image(pdf, angle=0.8))
    exif = Image.Exif()
    exif[0x0131] = software
    buf = io.BytesIO()
    image.save(buf, "JPEG", quality=SCAN_QUALITY, exif=exif.tobytes())
    data = buf.getvalue()
    block = b"Photoshop 3.0\x00" + b"8BIM\x04\x04\x00\x00\x00\x00\x00\x00"
    app13 = b"\xff\xed" + (len(block) + 2).to_bytes(2, "big") + block
    return jpeg_pdf(data[:2] + app13 + data[2:])


def _pen_line(draw, points, width=3):
    draw.line(points, fill=PEN, width=width, joint="curve")


def hand_marks(image: Image.Image, rng: random.Random) -> Image.Image:
    """Pen marks on a rendered page (grey): a signature scrawl, a value circled, ticks and a written note."""
    import math as m

    from PIL import ImageDraw

    out = image.copy()
    draw = ImageDraw.Draw(out)
    w, h = out.size
    # a signature: a quick wave with loops
    x0, y0 = int(w * rng.uniform(0.45, 0.6)), int(h * rng.uniform(0.78, 0.84))
    pts = []
    for i in range(160):
        t = i / 159
        pts.append((x0 + t * w * 0.3 + 14 * m.cos(t * 31), y0 + 18 * m.sin(t * 23 + rng.random()) + rng.uniform(-2, 2)))
    _pen_line(draw, pts, 3)
    # a value circled by hand
    cx, cy = int(w * rng.uniform(0.45, 0.65)), int(h * rng.uniform(0.25, 0.45))
    rx, ry = w * 0.2, h * 0.018
    _pen_line(draw, [(cx + rx * m.cos(a / 20) * rng.uniform(0.95, 1.05), cy + ry * m.sin(a / 20) * rng.uniform(0.9, 1.1))
                     for a in range(0, 140)], 3)
    # ticks and a scribbled note in the margin
    for _ in range(rng.randint(2, 4)):
        tx, ty = int(w * rng.uniform(0.04, 0.1)), int(h * rng.uniform(0.25, 0.6))
        _pen_line(draw, [(tx, ty), (tx + 10, ty + 14), (tx + 34, ty - 22)], 4)
    nx, ny = int(w * rng.uniform(0.6, 0.7)), int(h * rng.uniform(0.6, 0.7))
    for k in range(rng.randint(4, 7)):
        base = nx + k * 26
        _pen_line(draw, [(base + rng.uniform(-3, 3), ny + rng.uniform(-4, 4)) for _ in range(2)]
                  + [(base + 10 * m.cos(a / 3) + 8, ny + 12 * m.sin(a / 3)) for a in range(0, 20)], 3)
    return out


def hand_annotated(pdf: bytes, rng: random.Random, angle: float = 0.9) -> bytes:
    """A printed page with pen marks on it, then scanned."""
    import pypdfium2

    page = pypdfium2.PdfDocument(pdf)[0].render(scale=SCAN_SCALE).to_pil().convert("L")
    return image_pdf(jpeg_round_trip(scan_effects(hand_marks(page, rng), angle)))


def smooth_render(pdf: bytes, rng: random.Random) -> bytes:
    """What an image generator makes of a document: no paper grain at all, everything slightly soft and
    re-sharpened, a faint colour cast, saved as a high-quality JPEG with no text layer."""
    import pypdfium2

    from PIL import ImageEnhance

    page = pypdfium2.PdfDocument(pdf)[0].render(scale=SCAN_SCALE).to_pil().convert("RGB")
    small = page.resize((int(page.width * 0.6), int(page.height * 0.6)), Image.LANCZOS)
    image = small.filter(ImageFilter.GaussianBlur(rng.uniform(0.6, 1.0))).resize(page.size, Image.BICUBIC)
    image = image.filter(ImageFilter.UnsharpMask(radius=2, percent=120, threshold=2))
    tint = Image.new("RGB", image.size, (255, rng.randint(244, 252), rng.randint(228, 240)))
    image = ImageEnhance.Contrast(Image.blend(image, tint, 0.12)).enhance(1.05)
    return image_pdf(image, quality=95)


SYNTH_TITLES = (("Form GST REG-06: Registration Certificate", "Government of India · Goods and Services Tax"),
                ("Bank Account Confirmation", "Lotus Ridge Bank · Pune Camp Branch"),
                ("Certificate of Incorporation", "Registrar of Companies"),
                ("VAT Registration Certificate", "Tax Office"),
                ("Certificate of Insurance", "Sahyog General Insurance Co."))
SYNTH_LABELS = ("Legal Name", "Registration Number", "Account Number", "Address", "Date of Issue", "Status",
                "Policy Number", "Branch", "Trade Name", "Jurisdiction")
SYLLABLES = ("ka", "ra", "vi", "no", "te", "lu", "sa", "mi", "do", "re", "pa", "zen", "bri", "lo", "ta", "ven")


def synthetic_page(rng: random.Random):
    """A made-up document (invented company, invented numbers) for the authenticity model's training pages:
    (draw, rows), where draw(**style) draws it (draw_doc's keyword options)."""
    title, issuer = rng.choice(SYNTH_TITLES)
    name = " ".join("".join(rng.choice(SYLLABLES) for _ in range(rng.randint(2, 3))).title() for _ in range(2))
    values = {"Legal Name": f"{name} Private Limited", "Registration Number": "".join(rng.choice("0123456789ABCDEFGHJK") for _ in range(12)),
              "Account Number": "".join(rng.choice("0123456789") for _ in range(14)),
              "Address": f"{rng.randint(1, 99)} {name.split()[0]} Road, {rng.choice(('Pune', 'Leeds', 'Mainz', 'Austin'))}",
              "Date of Issue": f"20{rng.randint(15, 26)}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}",
              "Status": "Active", "Policy Number": f"P-{rng.randint(100000, 999999)}", "Branch": f"{name.split()[1]} Branch",
              "Trade Name": name, "Jurisdiction": rng.choice(("Maharashtra", "England and Wales", "Hessen", "Texas"))}
    rows = [(label, values[label]) for label in rng.sample(SYNTH_LABELS, rng.randint(4, 7))]
    accent = rng.choice(("#7a4b00", "#264653", "#0b5394", "#38761d", "#005a30", "#5c3d99"))
    return (lambda **style: draw_doc(title, issuer, rows, "Synthetic specimen.", accent=accent, **style)), rows


def authenticity_variants(rng: random.Random) -> dict[str, bytes]:
    """One synthetic page in every kind the learned score sees: two genuine, four not (see the card)."""
    draw, rows = synthetic_page(rng)
    pdf = draw()
    row = rng.randrange(min(len(rows), 4))
    return {
        "genuine_digital": pdf,
        "genuine_scan": image_pdf(jpeg_round_trip(scan_image(pdf, angle=rng.choice((0, 0.8, 1.4, -1.1))))),
        "editor_remade": draw(value_fonts=("Times-Roman", "Courier", "Helvetica-Oblique"), patch=(row, "2026-11-30")),
        "pasted_scan": edited_scan(pdf, pdf, row),
        "hand_annotated": hand_annotated(pdf, rng),
        "smooth_render": smooth_render(pdf, rng),
    }


GENUINE_KINDS = ("genuine_digital", "genuine_scan")


# ------------------------------------------------------------------ history (for the learned models)

# The planted truth: how much each fact raises the chance a reviewer finds a real problem.
# The risk model is not told these; train_models.py checks it finds them on months it never saw.
PLANTED = {
    "age=<6m": 1.3, "age=6-24m": 0.4, "age=unknown": 0.6, "email=free": 0.7,
    "website=no": 0.6, "spend=250k+": 0.5, "spend=100-250k": 0.2, "scanned=yes": 0.4,
    "entity=sole_proprietor": 0.3, "category=facilities": 0.2, "category=logistics": 0.2,
}
PLANTED_NEW_AND_BIG = 1.1  # new company AND big contract: an interaction only a tree model can see directly
PLANTED_BASE = -3.6


def build_history(n: int = 3000):
    """Past onboardings, Jan 2025 - Sep 2026: facts known at submission, what happened, how long it took."""
    import datetime
    import math

    hist = random.Random(7)
    start = datetime.date(2025, 1, 1)
    rows = []
    for i in range(n):
        f = {
            "category": hist.choices(["software", "professional_services", "goods", "logistics", "facilities"],
                                     [20, 25, 30, 15, 10])[0],
            "entity": hist.choices(["company", "llp", "partnership", "sole_proprietor"], [65, 8, 9, 18])[0],
            "spend": hist.choices(["<25k", "25-100k", "100-250k", "250k+"], [40, 35, 17, 8])[0],
            "age": hist.choices(["<6m", "6-24m", "2y+", "unknown"], [8, 17, 65, 10])[0],
            "email": hist.choices(["company", "free"], [80, 20])[0],
            "scanned": hist.choices(["no", "yes"], [70, 30])[0],
            "website": hist.choices(["yes", "no"], [78, 22])[0],
        }
        if f["entity"] == "sole_proprietor":
            f["age"] = "unknown" if hist.random() < 0.6 else f["age"]
        z = PLANTED_BASE + sum(PLANTED.get(f"{g}={v}", 0.0) for g, v in f.items())
        if f["age"] == "<6m" and f["spend"] in ("100-250k", "250k+"):
            z += PLANTED_NEW_AND_BIG
        problem = hist.random() < 1 / (1 + math.exp(-z))
        submitted = start + datetime.timedelta(days=int(i * 638 / n))
        first = ("rejected" if problem and hist.random() < 0.55 else
                 hist.choices(["approved", "pending_vendor", "pending_review"], [55, 33, 12])[0])
        vendor_days = round(hist.lognormvariate(math.log(3), 0.75), 1) if first == "pending_vendor" else ""
        review_days = round(hist.lognormvariate(math.log(0.8), 0.6), 1) if first == "pending_review" else ""
        rows.append({"submission_id": f"H-{i + 1:05d}", "submitted_on": submitted.isoformat(), **f,
                     "first_status": first, "days_to_vendor_reply": vendor_days, "days_to_review": review_days,
                     "problem_found": int(problem)})
    with open(DATA / "onboarding_history.csv", "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


# ------------------------------------------------------------------ scenarios

def scenario(name: str, meta: dict, submission: dict, files: dict[str, bytes], resubmission: dict | None = None):
    folder = SAMPLES / name
    folder.mkdir(parents=True, exist_ok=True)
    for filename, content in files.items():
        (folder / filename).write_bytes(content)
    (folder / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n")
    (folder / "submission.json").write_text(json.dumps(submission, indent=2, ensure_ascii=False) + "\n")
    if resubmission:
        (folder / "resubmission.json").write_text(json.dumps(resubmission, indent=2, ensure_ascii=False) + "\n")


def build():
    if SAMPLES.exists():
        shutil.rmtree(SAMPLES)
    SAMPLES.mkdir()
    registry_rows, vendor_rows = [], []

    # 1. Happy path, India -------------------------------------------------------
    pan1 = "AAPCB4821K"
    g1 = gstin("27", pan1)
    acct1, ifsc1 = "50200041873365", "SFHB0000123"
    registry_rows.append({"tax_id": g1, "legal_name": "BRIGHTLINE LOGISTICS PRIVATE LIMITED", "trade_name": "Brightline Logistics",
                          "status": "Active", "status_date": "2019-04-11", "country": "IN", "state": "Maharashtra"})
    scenario("01_happy_india", {
        "order": 1, "title": "Brightline Logistics (India)", "kind": "happy",
        "expected": "approved",
        "description": "Clean submission. The form says 'Pvt. Ltd.', the certificates say 'PRIVATE LIMITED': the same company, so it passes. Logistics vendors must also show liability insurance.",
    }, {
        "company": {"legal_name": "Brightline Logistics Pvt. Ltd.", "trade_name": "Brightline Logistics",
                    "entity_type": "company", "country": "IN", "registration_number": "U63030MH2019PTC324519",
                    "address": {"line1": "Unit 14, Bhiwandi Logistics Park", "city": "Thane", "state": "Maharashtra",
                                "postal_code": "421302", "country": "IN"}, "website": "brightline-logistics.example"},
        "tax": {"tax_id": g1, "pan": pan1},
        "bank": {"account_holder": "Brightline Logistics Private Limited", "bank_name": "Saffron Harbour Bank",
                 "account_number": acct1, "ifsc": ifsc1},
        "contact": {"name": "Priya Kulkarni", "email": "accounts@brightline-logistics.example", "phone": "+91 98200 11223"},
        "category": "logistics", "annual_spend_usd": 180000,
        "documents": {"tax_certificate": "gst_certificate.pdf", "incorporation_certificate": "certificate_of_incorporation.pdf",
                      "bank_letter": "bank_confirmation.pdf", "insurance_certificate": "insurance_certificate.pdf"},
    }, {
        "gst_certificate.pdf": gst_certificate(g1, "BRIGHTLINE LOGISTICS PRIVATE LIMITED", "Brightline Logistics",
                                               "Unit 14, Bhiwandi Logistics Park, Thane 421302", "Maharashtra", "2019-04-11"),
        "certificate_of_incorporation.pdf": mca_certificate("BRIGHTLINE LOGISTICS PRIVATE LIMITED", "U63030MH2019PTC324519",
                                                            "2019-03-02", "Mumbai"),
        "bank_confirmation.pdf": cheque_letter("Saffron Harbour Bank", "BRIGHTLINE LOGISTICS PRIVATE LIMITED", acct1, ifsc1,
                                               "2026-11-03", "Thane West Branch"),
        "insurance_certificate.pdf": insurance("Brightline Logistics Private Limited", "CGL-2026-448120",
                                               "Sahyog General Insurance Co.", "INR 5,00,00,000", "2027-06-30", "2026-07-01"),
    })

    # 2. Happy path, India, scanned bank letter ------------------------------------
    pan2 = "AAJCN6402L"
    g2 = gstin("29", pan2)
    acct2, ifsc2 = "912020045518273", "DKHB0004271"
    registry_rows.append({"tax_id": g2, "legal_name": "NILGIRI SOFTWARE SOLUTIONS PRIVATE LIMITED",
                          "trade_name": "Nilgiri Software", "status": "Active", "status_date": "2020-07-01",
                          "country": "IN", "state": "Karnataka"})
    scenario("02_happy_india_scanned", {
        "order": 2, "title": "Nilgiri Software Solutions (India, scanned letter)", "kind": "happy",
        "expected": "approved",
        "description": "Software vendor whose bank letter is a tilted, grainy scan with no text layer. Local OCR reads it; the rules still check every field it returns. If neither OCR nor the LLM can read it, the scan goes to a reviewer instead of being guessed.",
    }, {
        "company": {"legal_name": "Nilgiri Software Solutions Private Limited", "trade_name": "Nilgiri Software",
                    "entity_type": "company", "country": "IN", "registration_number": "U72200KA2020PTC138451",
                    "address": {"line1": "4th Floor, 12 Residency Road", "city": "Bengaluru", "state": "Karnataka",
                                "postal_code": "560025", "country": "IN"}, "website": "nilgirisoftware.example"},
        "tax": {"tax_id": g2, "pan": pan2},
        "bank": {"account_holder": "Nilgiri Software Solutions Private Limited", "bank_name": "Deccan Highland Bank",
                 "account_number": acct2, "ifsc": ifsc2},
        "contact": {"name": "Lakshmi Narayan", "email": "finance@nilgirisoftware.example", "phone": "+91 80 4110 2286"},
        "category": "software", "annual_spend_usd": 64000,
        "documents": {"tax_certificate": "gst_certificate.pdf", "incorporation_certificate": "certificate_of_incorporation.pdf",
                      "bank_letter": "bank_letter_scan.pdf"},
    }, {
        "gst_certificate.pdf": gst_certificate(g2, "NILGIRI SOFTWARE SOLUTIONS PRIVATE LIMITED", "Nilgiri Software",
                                               "4th Floor, 12 Residency Road, Bengaluru 560025", "Karnataka", "2020-07-01"),
        "certificate_of_incorporation.pdf": mca_certificate("NILGIRI SOFTWARE SOLUTIONS PRIVATE LIMITED",
                                                            "U72200KA2020PTC138451", "2020-06-15", "Bengaluru"),
        "bank_letter_scan.pdf": scanned(cheque_letter("Deccan Highland Bank", "NILGIRI SOFTWARE SOLUTIONS PRIVATE LIMITED",
                                                      acct2, ifsc2, "2026-10-20", "Residency Road Branch")),
    })

    # 3. Edge: bank account in a person's name -------------------------------------
    pan3 = "AABCK7319D"
    g3 = gstin("27", pan3)
    acct3, ifsc3 = "20381145560931", "WGCB0001187"
    acct3_new, ifsc3_new = "771045009382", "ASCB0002214"
    registry_rows.append({"tax_id": g3, "legal_name": "KONKAN FACILITY SERVICES PRIVATE LIMITED", "trade_name": "",
                          "status": "Active", "status_date": "2017-09-01", "country": "IN", "state": "Maharashtra"})
    konkan_ins = insurance("Konkan Facility Services Private Limited", "PL-77310482", "Sahyog General Insurance Co.",
                           "INR 4,00,00,000", "2027-03-31", "2026-04-01")
    scenario("03_edge_personal_bank_account", {
        "order": 3, "title": "Konkan Facility Services (India): bank account in a person's name", "kind": "edge",
        "expected": "pending (vendor action), then approved after resubmission",
        "description": "Every document is genuine, but the account to be paid belongs to 'Rajesh Patil', not the company. A classic invoice-redirection pattern. The vendor is asked for a company account; use 'Send vendor's corrections' to see the second attempt pass.",
    }, {
        "company": {"legal_name": "Konkan Facility Services Private Limited", "entity_type": "company", "country": "IN",
                    "registration_number": "U74999MH2017PTC298114",
                    "address": {"line1": "Office 7, Ashar IT Park, Wagle Estate", "city": "Thane", "state": "Maharashtra",
                                "postal_code": "400604", "country": "IN"}, "website": "konkan-fs.example"},
        "tax": {"tax_id": g3, "pan": pan3},
        "bank": {"account_holder": "Rajesh Patil", "bank_name": "Western Ghats Co-operative Bank",
                 "account_number": acct3, "ifsc": ifsc3},
        "contact": {"name": "Rajesh Patil", "email": "rajesh@konkan-fs.example", "phone": "+91 98190 44821"},
        "category": "facilities", "annual_spend_usd": 95000,
        "documents": {"tax_certificate": "gst_certificate.pdf", "incorporation_certificate": "certificate_of_incorporation.pdf",
                      "bank_letter": "bank_letter.pdf", "insurance_certificate": "public_liability.pdf"},
    }, {
        "gst_certificate.pdf": gst_certificate(g3, "KONKAN FACILITY SERVICES PRIVATE LIMITED", "-",
                                               "Office 7, Ashar IT Park, Wagle Estate, Thane 400604", "Maharashtra",
                                               "2017-09-01"),
        "certificate_of_incorporation.pdf": mca_certificate("KONKAN FACILITY SERVICES PRIVATE LIMITED",
                                                            "U74999MH2017PTC298114", "2017-08-24", "Mumbai"),
        "bank_letter.pdf": draw_doc("Bank Account Confirmation", "Western Ghats Co-operative Bank · Thane West", [
            ("Account Holder", "Mr Rajesh Patil"), ("Account Number", acct3), ("IFSC", ifsc3),
            ("Bank Name", "Western Ghats Co-operative Bank"), ("Account Type", "Savings Account"), ("Date", "2026-11-10"),
        ], "Synthetic specimen.", accent="#00395d", extra=["Personal savings account."]),
        "public_liability.pdf": konkan_ins,
        "bank_letter_company.pdf": cheque_letter("Arabian Sea Commercial Bank", "KONKAN FACILITY SERVICES PRIVATE LIMITED",
                                                 acct3_new, ifsc3_new, "2026-11-24", "Wagle Estate Branch"),
    }, resubmission={
        "bank": {"account_holder": "Konkan Facility Services Private Limited", "bank_name": "Arabian Sea Commercial Bank",
                 "account_number": acct3_new, "ifsc": ifsc3_new},
        "contact": {"name": "Rajesh Patil", "email": "rajesh@konkan-fs.example"},
        "documents": {"bank_letter": "bank_letter_company.pdf"},
    })

    # 4. Edge: the PAN typed where the GSTIN goes ----------------------------------
    pan4 = "AAECY4410M"
    g4 = gstin("07", pan4)
    acct4, ifsc4 = "601200448731", "IPMB0000916"
    registry_rows.append({"tax_id": g4, "legal_name": "YAMUNA ADVISORY PRIVATE LIMITED", "trade_name": "",
                          "status": "Active", "status_date": "2018-03-01", "country": "IN", "state": "Delhi"})
    scenario("04_edge_wrong_type_tax_id", {
        "order": 4, "title": "Yamuna Advisory (India): PAN given as the GSTIN", "kind": "edge",
        "expected": "pending (vendor action), then approved after resubmission",
        "description": "The vendor typed its PAN (a valid PAN, so a simple 'is it filled in' check would pass it) into the GSTIN box. The process recognises it as a PAN, explains in plain words where to find the GSTIN, and notices the certificate shows a different number.",
    }, {
        "company": {"legal_name": "Yamuna Advisory Private Limited", "entity_type": "company", "country": "IN",
                    "registration_number": "U74140DL2018PTC331207",
                    "address": {"line1": "B-14, Defence Colony", "city": "New Delhi", "state": "Delhi",
                                "postal_code": "110024", "country": "IN"}, "website": "yamuna-advisory.example"},
        "tax": {"tax_id": pan4, "pan": pan4},
        "bank": {"account_holder": "Yamuna Advisory Private Limited", "bank_name": "Indraprastha Merchant Bank",
                 "account_number": acct4, "ifsc": ifsc4},
        "contact": {"name": "Tarun Bhatia", "email": "t.bhatia@yamuna-advisory.example", "phone": "+91 11 4605 7710"},
        "category": "professional_services", "annual_spend_usd": 120000,
        "documents": {"tax_certificate": "gst_certificate.pdf", "incorporation_certificate": "certificate_of_incorporation.pdf",
                      "bank_letter": "bank_letter.pdf"},
    }, {
        "gst_certificate.pdf": gst_certificate(g4, "YAMUNA ADVISORY PRIVATE LIMITED", "-",
                                               "B-14, Defence Colony, New Delhi 110024", "Delhi", "2018-03-01"),
        "certificate_of_incorporation.pdf": mca_certificate("YAMUNA ADVISORY PRIVATE LIMITED", "U74140DL2018PTC331207",
                                                            "2018-02-14", "Delhi"),
        "bank_letter.pdf": cheque_letter("Indraprastha Merchant Bank", "YAMUNA ADVISORY PRIVATE LIMITED", acct4, ifsc4,
                                         "2026-11-05", "Defence Colony Branch"),
    }, resubmission={
        "tax": {"tax_id": g4},
    })

    # 5. Edge: borrowed GSTIN (looks fine, isn't) ---------------------------------
    pan5_real = "AAMCS7716Q"   # Sahyadri Castings, the real holder of the GSTIN
    pan5_given = "AAMCS2290H"  # what the vendor typed in as its own PAN
    g5 = gstin("27", pan5_real)
    acct5, ifsc5 = "39028811450", "PCKT0004417"
    registry_rows.append({"tax_id": g5, "legal_name": "SAHYADRI CASTINGS PRIVATE LIMITED", "trade_name": "Sahyadri Castings",
                          "status": "Active", "status_date": "2016-07-19", "country": "IN", "state": "Maharashtra"})
    scenario("05_edge_borrowed_gstin", {
        "order": 5, "title": "Sahyadri Components (India): someone else's GSTIN", "kind": "edge",
        "expected": "rejected",
        "description": "On the surface everything agrees: the GSTIN is valid, its check digit is right, and the certificate shows the vendor's own name. Two cross-references give it away: the PAN inside the GSTIN is not the vendor's PAN, and the tax registry says the GSTIN belongs to 'Sahyadri Castings'. The certificate has been edited.",
    }, {
        "company": {"legal_name": "Sahyadri Components Private Limited", "entity_type": "company", "country": "IN",
                    "registration_number": "U28910PN2024PTC231877",
                    "address": {"line1": "Plot 22, MIDC Chakan Phase 2", "city": "Pune", "state": "Maharashtra",
                                "postal_code": "410501", "country": "IN"}},
        "tax": {"tax_id": g5, "pan": pan5_given},
        "bank": {"account_holder": "Sahyadri Components Private Limited", "bank_name": "Peacock Trust Bank",
                 "account_number": acct5, "ifsc": ifsc5},
        "contact": {"name": "Amol Deshmukh", "email": "purchase@sahyadri-components.example", "phone": "+91 99230 44871"},
        "category": "goods", "annual_spend_usd": 140000,
        "documents": {"tax_certificate": "gst_certificate.pdf", "incorporation_certificate": "certificate_of_incorporation.pdf",
                      "bank_letter": "cancelled_cheque.pdf"},
    }, {
        "gst_certificate.pdf": gst_certificate(g5, "SAHYADRI COMPONENTS PRIVATE LIMITED", "Sahyadri Components",
                                               "Plot 22, MIDC Chakan Phase 2, Pune 410501", "Maharashtra", "2024-09-02"),
        "certificate_of_incorporation.pdf": mca_certificate("SAHYADRI COMPONENTS PRIVATE LIMITED", "U28910PN2024PTC231877",
                                                            "2024-08-21", "Pune"),
        "cancelled_cheque.pdf": cheque_letter("Peacock Trust Bank", "SAHYADRI COMPONENTS PRIVATE LIMITED", acct5, ifsc5,
                                              "2026-11-12", "Chakan Branch"),
    })

    # 6. Edge: bank account already used by another vendor ------------------------
    pan6 = "AAGCV5803B"
    g6 = gstin("24", pan6)
    acct6, ifsc6 = "4471902266", "SBRM0007120"
    registry_rows.append({"tax_id": g6, "legal_name": "VINDHYA OFFICE SUPPLIES PRIVATE LIMITED", "trade_name": "",
                          "status": "Active", "status_date": "2025-12-01", "country": "IN", "state": "Gujarat"})
    shared_key = registry.bank_key({"ifsc": ifsc6, "account_number": acct6}, "IN")
    vendor_rows.append({"vendor_id": "V-1017", "legal_name": "SUMMIT STATIONERY PRIVATE LIMITED", "country": "IN",
                        "tax_id": gstin("24", "AAKCS4410E"), "bank_key": shared_key, "status": "active",
                        "onboarded_at": "2025-03-18"})
    scenario("06_edge_shared_bank_account", {
        "order": 6, "title": "Vindhya Office Supplies (India): bank account of another vendor", "kind": "edge",
        "expected": "rejected",
        "description": "A young company whose documents are all consistent. But the account it wants to be paid into already belongs to an existing vendor, Summit Stationery (V-1017). Two unrelated vendors sharing one account is a strong fake-vendor signal: rejected, escalated, and the vendor is not told which check failed.",
    }, {
        "company": {"legal_name": "Vindhya Office Supplies Private Limited", "entity_type": "company", "country": "IN",
                    "registration_number": "U52100GJ2025PTC158274",
                    "address": {"line1": "Shop 11, Sahjanand Complex, C G Road", "city": "Ahmedabad", "state": "Gujarat",
                                "postal_code": "380009", "country": "IN"}},
        "tax": {"tax_id": g6, "pan": pan6},
        "bank": {"account_holder": "Vindhya Office Supplies Private Limited", "bank_name": "Sabarmati Rural Bank",
                 "account_number": acct6, "ifsc": ifsc6},
        "contact": {"name": "Hetal Shah", "email": "hetal@vindhyaoffice.example", "phone": "+91 79 2640 0148"},
        "category": "goods", "annual_spend_usd": 85000,
        "documents": {"tax_certificate": "gst_certificate.pdf", "incorporation_certificate": "certificate_of_incorporation.pdf",
                      "bank_letter": "bank_letter.pdf"},
    }, {
        "gst_certificate.pdf": gst_certificate(g6, "VINDHYA OFFICE SUPPLIES PRIVATE LIMITED", "-",
                                               "Shop 11, Sahjanand Complex, C G Road, Ahmedabad 380009", "Gujarat",
                                               "2025-12-01"),
        "certificate_of_incorporation.pdf": mca_certificate("VINDHYA OFFICE SUPPLIES PRIVATE LIMITED",
                                                            "U52100GJ2025PTC158274", "2025-11-20", "Ahmedabad"),
        "bank_letter.pdf": cheque_letter("Sabarmati Rural Bank", "VINDHYA OFFICE SUPPLIES PRIVATE LIMITED", acct6, ifsc6,
                                         "2026-11-14", "C G Road Branch"),
    })

    # 7. Edge: wrong document uploaded (sole proprietor) ---------------------------
    pan7 = "BQKPI5512M"
    g7 = gstin("33", pan7)
    acct7, ifsc7 = "1180155003921", "TMCB0002210"
    registry_rows.append({"tax_id": g7, "legal_name": "MEERA IYER", "trade_name": "Lotus Print Works", "status": "Active",
                          "status_date": "2020-01-15", "country": "IN", "state": "Tamil Nadu"})
    scenario("07_edge_wrong_document", {
        "order": 7, "title": "Lotus Print Works (India, sole proprietor): invoice sent as bank proof", "kind": "edge",
        "expected": "pending (vendor action), then approved after resubmission",
        "description": "A one-person print shop. The legal name is the owner's own name, and so is the bank account, which is normal for a sole proprietor and passes. But the 'bank proof' is actually one of her invoices. The LLM spots what the document really is; the vendor is asked for a cancelled cheque.",
    }, {
        "company": {"legal_name": "Meera Iyer", "trade_name": "Lotus Print Works", "entity_type": "sole_proprietor",
                    "country": "IN",
                    "address": {"line1": "17 Ranganathan Street, T. Nagar", "city": "Chennai", "state": "Tamil Nadu",
                                "postal_code": "600017", "country": "IN"}},
        "tax": {"tax_id": g7, "pan": pan7},
        "bank": {"account_holder": "Meera Iyer", "bank_name": "Tamarind Coast Bank",
                 "account_number": acct7, "ifsc": ifsc7},
        "contact": {"name": "Meera Iyer", "email": "lotusprintworks@gmail.com", "phone": "+91 94440 18822"},
        "category": "goods", "annual_spend_usd": 12000,
        "documents": {"tax_certificate": "gst_certificate.pdf", "bank_letter": "bank_proof.pdf"},
    }, {
        "gst_certificate.pdf": gst_certificate(g7, "MEERA IYER", "Lotus Print Works",
                                               "17 Ranganathan Street, T. Nagar, Chennai 600017", "Tamil Nadu", "2020-01-15"),
        "bank_proof.pdf": draw_doc("TAX INVOICE", "Lotus Print Works · Chennai", [
            ("Invoice No", "LPW/2026/0418"), ("Invoice Date", "2026-11-02"), ("GSTIN", g7),
            ("Bill To", "Coastline Retail Pvt Ltd"), ("Description", "2,000 A4 brochures, 4-colour"),
            ("Amount", "INR 38,000 + GST 18% = INR 44,840"),
            ("Pay to", f"Meera Iyer, Tamarind Coast Bank, A/c {acct7}, IFSC {ifsc7}"),
        ], "Thank you for your business.", accent="#b4005a"),
        "cancelled_cheque.pdf": cheque_letter("Tamarind Coast Bank", "MEERA IYER", acct7, ifsc7, "2026-11-25", "T. Nagar Branch"),
    }, resubmission={"documents": {"bank_letter": "cancelled_cheque.pdf"}})

    # 8. Edge: bank letter edited after scanning ------------------------------------
    pan8 = "AADCC2671H"
    g8 = gstin("33", pan8)
    ifsc8, genuine8, fraud8 = "MCBK0000652", "520417763018", "551029384417"
    registry_rows.append({"tax_id": g8, "legal_name": "COROMANDEL PRINT & PACKAGING PRIVATE LIMITED", "trade_name": "",
                          "status": "Active", "status_date": "2015-05-01", "country": "IN", "state": "Tamil Nadu"})

    def marina_letter(account):
        return cheque_letter("Marina Coast Bank", "COROMANDEL PRINT & PACKAGING PRIVATE LIMITED", account, ifsc8,
                             "2026-11-18", "Guindy Industrial Estate Branch")

    scenario("08_edge_edited_scan", {
        "order": 8, "title": "Coromandel Print & Packaging (India): edited bank letter", "kind": "edge",
        "expected": "pending (review)",
        "description": "Everything matches: the form, the bank letter, the registry. That is the point: the scanned bank letter was edited so its account number matches the fraudster's form. Error-level analysis spots the pasted-in number and shows the reviewer where.",
    }, {
        "company": {"legal_name": "Coromandel Print & Packaging Private Limited", "entity_type": "company", "country": "IN",
                    "registration_number": "U22219TN2015PTC100412",
                    "address": {"line1": "Plot 31, SIDCO Industrial Estate, Guindy", "city": "Chennai",
                                "state": "Tamil Nadu", "postal_code": "600032", "country": "IN"},
                    "website": "coromandel-pack.example"},
        "tax": {"tax_id": g8, "pan": pan8},
        "bank": {"account_holder": "Coromandel Print & Packaging Private Limited", "bank_name": "Marina Coast Bank",
                 "account_number": fraud8, "ifsc": ifsc8},
        "contact": {"name": "Karthik Raman", "email": "accounts@coromandel-pack.example", "phone": "+91 44 2250 0377"},
        "category": "goods", "annual_spend_usd": 60000,
        "documents": {"tax_certificate": "gst_certificate.pdf", "incorporation_certificate": "certificate_of_incorporation.pdf",
                      "bank_letter": "bank_letter_scan.pdf"},
    }, {
        "gst_certificate.pdf": gst_certificate(g8, "COROMANDEL PRINT & PACKAGING PRIVATE LIMITED", "-",
                                               "Plot 31, SIDCO Industrial Estate, Guindy, Chennai 600032", "Tamil Nadu",
                                               "2015-05-01"),
        "certificate_of_incorporation.pdf": mca_certificate("COROMANDEL PRINT & PACKAGING PRIVATE LIMITED",
                                                            "U22219TN2015PTC100412", "2015-04-14", "Chennai"),
        "bank_letter_scan.pdf": edited_scan(marina_letter(genuine8), marina_letter(fraud8), row=1),
    })

    # 9. Edge: unreadable phone photo -------------------------------------------------
    pan9 = "AAKCK3390R"
    g9 = gstin("29", pan9)
    acct9, ifsc9 = "6512783390", "BNYG0008021"
    registry_rows.append({"tax_id": g9, "legal_name": "KAVERI FRESH FOODS PRIVATE LIMITED", "trade_name": "Kaveri Fresh",
                          "status": "Active", "status_date": "2021-08-09", "country": "IN", "state": "Karnataka"})
    cheque9 = cheque_letter("Banyan Grove Bank", "KAVERI FRESH FOODS PRIVATE LIMITED", acct9, ifsc9, "2026-11-20",
                            "Jayanagar Branch")
    scenario("09_edge_blurry_photo", {
        "order": 9, "title": "Kaveri Fresh Foods (India): unreadable photo", "kind": "edge",
        "expected": "pending (vendor action), then approved after resubmission",
        "description": "The cancelled cheque is a dark, blurry phone photo. The scan-quality model says it is almost certainly unreadable, and nothing could be read from it, so instead of guessing (or saying 'wrong document') the vendor is asked for a clearer copy.",
    }, {
        "company": {"legal_name": "Kaveri Fresh Foods Private Limited", "entity_type": "company", "country": "IN",
                    "registration_number": "U15400KA2021PTC149022",
                    "address": {"line1": "No. 41, 9th Main, Jayanagar 4th Block", "city": "Bengaluru", "state": "Karnataka",
                                "postal_code": "560011", "country": "IN"}, "website": "kaverifresh.example"},
        "tax": {"tax_id": g9, "pan": pan9},
        "bank": {"account_holder": "Kaveri Fresh Foods Private Limited", "bank_name": "Banyan Grove Bank",
                 "account_number": acct9, "ifsc": ifsc9},
        "contact": {"name": "Shruti Rao", "email": "finance@kaverifresh.example", "phone": "+91 98450 22714"},
        "category": "goods", "annual_spend_usd": 40000,
        "documents": {"tax_certificate": "gst_certificate.pdf", "incorporation_certificate": "certificate_of_incorporation.pdf",
                      "bank_letter": "cheque_photo.pdf"},
    }, {
        "gst_certificate.pdf": gst_certificate(g9, "KAVERI FRESH FOODS PRIVATE LIMITED", "Kaveri Fresh",
                                               "No. 41, 9th Main, Jayanagar 4th Block, Bengaluru 560011", "Karnataka",
                                               "2021-08-09"),
        "certificate_of_incorporation.pdf": mca_certificate("KAVERI FRESH FOODS PRIVATE LIMITED", "U15400KA2021PTC149022",
                                                            "2021-07-26", "Bengaluru"),
        "cheque_photo.pdf": photo_of(cheque9),
        "cancelled_cheque.pdf": cheque9,
    }, resubmission={"documents": {"bank_letter": "cancelled_cheque.pdf"}})

    build_history()

    # Reference data ---------------------------------------------------------------
    filler_names = ["Orion Tooling", "Bluewave Analytics", "Greenfield Packaging", "Meridian Freight", "Cobalt Systems",
                    "Harbor Point Foods", "Silverline Textiles", "Northstar Security", "Copperleaf Media", "Riverstone Paper",
                    "Vantage Printing", "Quartz Electricals", "Evergreen Facilities", "Pinnacle Couriers", "Saffron Hospitality",
                    "Ironbridge Engineering", "Clearview Glass", "Tidewater Chemicals", "Brightpath Training", "Granite IT Services"]
    states = [("27", "Maharashtra"), ("29", "Karnataka"), ("07", "Delhi"), ("33", "Tamil Nadu"), ("24", "Gujarat")]
    for i, base in enumerate(filler_names):
        code, state = states[i % len(states)]
        pan = "AA" + "BCDEFGHJKL"[i % 10] + "C" + base[0].upper() + f"{rng.randint(1000, 9999)}" + "ABCDEFGHJK"[i % 10]
        tax_id, legal = gstin(code, pan), f"{base.upper()} PRIVATE LIMITED"
        key = f"IFSC:ICIC000{rng.randint(1000, 9999)}:{rng.randint(10**11, 10**12 - 1)}"
        status = "Cancelled" if i == 13 else "Active"
        registry_rows.append({"tax_id": tax_id, "legal_name": legal, "trade_name": base, "status": status,
                              "status_date": f"20{18 + i % 7}-0{1 + i % 9}-1{i % 9}", "country": "IN", "state": state})
        if i % 3 != 2:
            vendor_rows.append({"vendor_id": f"V-{1001 + i if 1001 + i != 1017 else 1099}", "legal_name": legal,
                                "country": "IN", "tax_id": tax_id, "bank_key": key, "status": "active",
                                "onboarded_at": f"202{3 + i % 3}-{1 + i % 12:02d}-{10 + i % 18}"})

    # Scenarios 10-14: the UK, German and US vendors (ADR-0011). They come after the Indian scenarios and the
    # filler rows, so the random numbers above, and every Indian file, come out exactly as before.
    # 10. Happy path, Germany, scanned bank letter --------------------------------
    vat2_x = de_vat("81462093")
    iban2_x = iban("DE", "20099071" + "0628441907")
    registry_rows.append({"tax_id": vat2_x, "legal_name": "Nordwerk Software GmbH", "trade_name": "", "status": "Active",
                          "status_date": "2021-02-01", "country": "DE", "state": "Hamburg"})
    letter2_x = draw_doc("Bankbestätigung / Bank Account Confirmation", "Elbufer Handelsbank AG · Hamburg", [
        ("Kontoinhaber / Account Holder", "Nordwerk Software GmbH"), ("IBAN", fmt_iban(iban2_x)), ("BIC", "ELHBDEHHXXX"),
        ("Bank", "Elbufer Handelsbank AG"), ("Datum / Date", "2026-10-20"),
    ], "Unterschrift / signature. Synthetic specimen.", accent="#5b5b5b",
        extra=["Wir bestätigen, dass das oben genannte Konto bei uns geführt wird."])
    scenario("10_happy_germany_scanned", {
        "order": 10, "title": "Nordwerk Software (Germany, scanned letter)", "kind": "happy",
        "expected": "approved",
        "description": "German vendor whose bank letter is a tilted, grainy scan with no text layer. The LLM reads the image; the rules still check every field it returns. If the LLM is down, the scan goes to a reviewer instead of being guessed.",
    }, {
        "company": {"legal_name": "Nordwerk Software GmbH", "entity_type": "company", "country": "DE",
                    "registration_number": "HRB 168422",
                    "address": {"line1": "Stresemannstraße 29", "city": "Hamburg", "state": "Hamburg",
                                "postal_code": "22769", "country": "DE"}, "website": "nordwerk.example"},
        "tax": {"tax_id": vat2_x},
        "bank": {"account_holder": "Nordwerk Software GmbH", "bank_name": "Elbufer Handelsbank AG",
                 "iban": fmt_iban(iban2_x), "swift": "ELHBDEHHXXX"},
        "contact": {"name": "Lena Hoffmann", "email": "finanzen@nordwerk.example", "phone": "+49 40 2286 1140"},
        "category": "software", "annual_spend_usd": 64000,
        "documents": {"tax_certificate": "ust_bestaetigung.pdf", "incorporation_certificate": "handelsregister_auszug.pdf",
                      "bank_letter": "bankbestaetigung_scan.pdf"},
    }, {
        "ust_bestaetigung.pdf": draw_doc("Umsatzsteuer: VAT Registration Certificate", "Bundeszentralamt für Steuern", [
            ("USt-IdNr", vat2_x), ("Legal Name", "Nordwerk Software GmbH"),
            ("Address", "Stresemannstraße 29, 22769 Hamburg"), ("Date of Issue", "2021-02-01"),
        ], "Synthetic specimen.", accent="#000000"),
        "handelsregister_auszug.pdf": draw_doc("Handelsregister B: Certificate of Incorporation (Auszug)", "Amtsgericht Hamburg", [
            ("Company Name", "Nordwerk Software GmbH"), ("HRB", "HRB 168422"), ("Date of Incorporation", "2021-01-12"),
            ("Register Court", "Amtsgericht Hamburg"),
        ], "Synthetic specimen.", accent="#3d3d3d"),
        "bankbestaetigung_scan.pdf": scanned(letter2_x),
    })

    # 11. Edge: bank account in a person's name -------------------------------------
    vat3_x = gb_vat("2849175")
    sort3_x, acct3_x = "99-21-47", "71625093"
    iban3_new_x = iban("GB", "MRCB" + "994784" + "83310457")
    registry_rows.append({"tax_id": vat3_x, "legal_name": "Kestrel Facility Services Ltd", "trade_name": "", "status": "Active",
                          "status_date": "2017-09-01", "country": "GB", "state": "Greater Manchester"})
    kestrel_ins_x = insurance("Kestrel Facility Services Ltd", "PL-77310482", "Northgate Mutual Insurance plc",
                            "GBP 5,000,000", "2027-03-31", "2026-04-01")
    scenario("11_edge_personal_bank_account_uk", {
        "order": 11, "title": "Kestrel Facility Services (UK): bank account in a person's name", "kind": "edge",
        "expected": "pending (vendor action), then approved after resubmission",
        "description": "Every document is genuine, but the account to be paid belongs to 'Jason Patel', not the company. A classic invoice-redirection pattern. The vendor is asked for a company account; use 'Send vendor's corrections' to see the second attempt pass.",
    }, {
        "company": {"legal_name": "Kestrel Facility Services Ltd", "entity_type": "company", "country": "GB",
                    "registration_number": "10942271",
                    "address": {"line1": "3 Ancoats Works, Pollard Street", "city": "Manchester", "state": "Greater Manchester",
                                "postal_code": "M4 7DS", "country": "GB"}, "website": "kestrel-fs.example"},
        "tax": {"tax_id": "GB 284 9175 " + vat3_x[-2:]},
        "bank": {"account_holder": "Jason Patel", "bank_name": "Pennine Mutual Bank",
                 "account_number": acct3_x, "sort_code": sort3_x},
        "contact": {"name": "Jason Patel", "email": "jason@kestrel-fs.example", "phone": "+44 161 496 0821"},
        "category": "facilities", "annual_spend_usd": 95000,
        "documents": {"tax_certificate": "vat_certificate.pdf", "incorporation_certificate": "companies_house.pdf",
                      "bank_letter": "bank_letter.pdf", "insurance_certificate": "public_liability.pdf"},
    }, {
        "vat_certificate.pdf": draw_doc("VAT Registration Certificate", "HM Revenue & Customs", [
            ("VAT Registration Number", "GB 284 9175 " + vat3_x[-2:]), ("Legal Name", "Kestrel Facility Services Ltd"),
            ("Address", "3 Ancoats Works, Pollard Street, Manchester M4 7DS"), ("Effective Date", "2017-09-01"),
        ], "Synthetic specimen.", accent="#005a30"),
        "companies_house.pdf": draw_doc("Certificate of Incorporation of a Private Limited Company", "Companies House", [
            ("Company Name", "KESTREL FACILITY SERVICES LIMITED"), ("Company Number", "10942271"),
            ("Date of Incorporation", "2017-08-24"), ("Jurisdiction", "England and Wales"),
        ], "Synthetic specimen.", accent="#1d3557"),
        "bank_letter.pdf": draw_doc("Bank Account Confirmation", "Pennine Mutual Bank plc · Manchester Piccadilly", [
            ("Account Name", "Mr Jason Patel"), ("Sort Code", sort3_x), ("Account Number", acct3_x),
            ("Bank Name", "Pennine Mutual Bank plc"), ("Date", "2026-11-10"),
        ], "Synthetic specimen.", accent="#00395d", extra=["Personal current account."]),
        "public_liability.pdf": kestrel_ins_x,
        "bank_letter_company.pdf": draw_doc("Bank Account Confirmation", "Mersey Commercial Bank plc · Manchester", [
            ("Account Name", "Kestrel Facility Services Ltd"), ("Sort Code", "99-47-84"), ("Account Number", "83310457"),
            ("IBAN", fmt_iban(iban3_new_x)), ("Bank Name", "Mersey Commercial Bank plc"), ("Date", "2026-11-24"),
        ], "Synthetic specimen.", accent="#db0011", extra=["Business current account."]),
    }, resubmission={
        "bank": {"account_holder": "Kestrel Facility Services Ltd", "bank_name": "Mersey Commercial Bank plc",
                 "account_number": "83310457", "sort_code": "99-47-84", "iban": fmt_iban(iban3_new_x)},
        "contact": {"name": "Jason Patel", "email": "jason@kestrel-fs.example"},
        "documents": {"bank_letter": "bank_letter_company.pdf"},
    })

    # 12. Edge: UK VAT number from a company registered in Germany -----------------
    vat4_gb_x = gb_vat("3318406")
    vat4_de_x = de_vat("29357718")
    iban4_x = iban("DE", "70099083" + "0015530817")
    registry_rows += [
        {"tax_id": vat4_gb_x, "legal_name": "Alpenblick Consulting Ltd", "trade_name": "", "status": "Active",
         "status_date": "2022-06-01", "country": "GB", "state": "London"},
        {"tax_id": vat4_de_x, "legal_name": "Alpenblick Consulting GmbH", "trade_name": "", "status": "Active",
         "status_date": "2018-03-01", "country": "DE", "state": "Bayern"},
    ]
    scenario("12_edge_wrong_country_tax_id", {
        "order": 12, "title": "Alpenblick Consulting (Germany): UK tax ID", "kind": "edge",
        "expected": "pending (vendor action), then approved after resubmission",
        "description": "Registered in Germany as a GmbH, but gave the VAT number of its UK sister company (a valid UK number, so a simple format check would pass it). The process recognises it as a UK VAT number, explains that in plain words, and notices the certificate is for 'Ltd', not 'GmbH'.",
    }, {
        "company": {"legal_name": "Alpenblick Consulting GmbH", "entity_type": "company", "country": "DE",
                    "registration_number": "HRB 241187",
                    "address": {"line1": "Leopoldstraße 112", "city": "München", "state": "Bayern",
                                "postal_code": "80802", "country": "DE"}, "website": "alpenblick.example"},
        "tax": {"tax_id": vat4_gb_x},
        "bank": {"account_holder": "Alpenblick Consulting GmbH", "bank_name": "Alpenglühen Bank",
                 "iban": fmt_iban(iban4_x), "swift": "AGLBDEMMXXX"},
        "contact": {"name": "Tobias Brandl", "email": "t.brandl@alpenblick.example", "phone": "+49 89 3304 7710"},
        "category": "professional_services", "annual_spend_usd": 120000,
        "documents": {"tax_certificate": "vat_certificate.pdf", "incorporation_certificate": "handelsregister.pdf",
                      "bank_letter": "bank_letter.pdf"},
    }, {
        "vat_certificate.pdf": draw_doc("VAT Registration Certificate", "HM Revenue & Customs", [
            ("VAT Registration Number", vat4_gb_x), ("Legal Name", "Alpenblick Consulting Ltd"),
            ("Address", "41 Old Street, London EC1V 9HL"), ("Effective Date", "2022-06-01"),
        ], "Synthetic specimen.", accent="#005a30"),
        "handelsregister.pdf": draw_doc("Handelsregister B: Certificate of Incorporation (Auszug)", "Amtsgericht München", [
            ("Company Name", "Alpenblick Consulting GmbH"), ("HRB", "HRB 241187"), ("Date of Incorporation", "2018-02-14"),
            ("Register Court", "Amtsgericht München"),
        ], "Synthetic specimen.", accent="#3d3d3d"),
        "bank_letter.pdf": draw_doc("Bank Account Confirmation", "Alpenglühen Bank eG", [
            ("Account Holder", "Alpenblick Consulting GmbH"), ("IBAN", fmt_iban(iban4_x)), ("BIC", "AGLBDEMMXXX"),
            ("Bank Name", "Alpenglühen Bank eG"), ("Date", "2026-11-05"),
        ], "Synthetic specimen.", accent="#004b87"),
        "ust_bestaetigung.pdf": draw_doc("Umsatzsteuer: VAT Registration Certificate", "Bundeszentralamt für Steuern", [
            ("USt-IdNr", vat4_de_x), ("Legal Name", "Alpenblick Consulting GmbH"),
            ("Address", "Leopoldstraße 112, 80802 München"), ("Date of Issue", "2018-03-01"),
        ], "Synthetic specimen.", accent="#000000"),
    }, resubmission={
        "tax": {"tax_id": vat4_de_x},
        "documents": {"tax_certificate": "ust_bestaetigung.pdf"},
    })

    # 13. Edge: bank account already used by another vendor ------------------------
    ein6_x = "84-2715093"
    routing6_x, acct6_x = routing("07199912"), "4471902266"
    registry_rows.append({"tax_id": ein6_x, "legal_name": "Apex Office Supplies LLC", "trade_name": "", "status": "Active",
                          "status_date": "2025-12-01", "country": "US", "state": "Illinois"})
    shared_key_x = registry.bank_key({"routing_number": routing6_x, "account_number": acct6_x}, "US")
    vendor_rows.append({"vendor_id": "V-1031", "legal_name": "Summit Stationery Inc", "country": "US",
                        "tax_id": "36-4410825", "bank_key": shared_key_x, "status": "active", "onboarded_at": "2025-03-18"})
    scenario("13_edge_shared_bank_account_us", {
        "order": 13, "title": "Apex Office Supplies (US): bank account of another vendor", "kind": "edge",
        "expected": "rejected",
        "description": "A brand-new LLC whose documents are all consistent. But the account it wants to be paid into already belongs to an existing vendor, Summit Stationery (V-1031). Two unrelated vendors sharing one account is a strong fake-vendor signal: rejected, escalated, and the vendor is not told which check failed.",
    }, {
        "company": {"legal_name": "Apex Office Supplies LLC", "entity_type": "company", "country": "US",
                    "registration_number": "LLC-0918274",
                    "address": {"line1": "1180 W Fulton Market, Suite 300", "city": "Chicago", "state": "Illinois",
                                "postal_code": "60607", "country": "US"}},
        "tax": {"tax_id": ein6_x},
        "bank": {"account_holder": "Apex Office Supplies LLC", "bank_name": "Lakeshore National Bank",
                 "account_number": acct6_x, "routing_number": routing6_x},
        "contact": {"name": "Dana Whitfield", "email": "dana@apexofficesupplies.example", "phone": "+1 312 555 0148"},
        "category": "goods", "annual_spend_usd": 85000,
        "documents": {"tax_certificate": "w9.pdf", "incorporation_certificate": "articles_of_organization.pdf",
                      "bank_letter": "bank_letter.pdf"},
    }, {
        "w9.pdf": draw_doc("Form W-9: Request for Taxpayer Identification Number", "Department of the Treasury · IRS", [
            ("Name", "Apex Office Supplies LLC"), ("Federal tax classification", "Limited liability company"),
            ("Address", "1180 W Fulton Market, Suite 300, Chicago, IL 60607"),
            ("Employer identification number", ein6_x), ("Date", "2026-11-14"),
        ], "Synthetic specimen.", accent="#1c1c1c"),
        "articles_of_organization.pdf": draw_doc("Certificate of Incorporation: Articles of Organization",
                                                 "State of Illinois · Secretary of State", [
            ("Company Name", "Apex Office Supplies LLC"), ("Registration Number", "LLC-0918274"),
            ("Date of Incorporation", "2025-11-20"), ("Jurisdiction", "Illinois"),
        ], "Synthetic specimen.", accent="#5c3d99"),
        "bank_letter.pdf": draw_doc("Bank Account Confirmation", "Lakeshore National Bank · Chicago", [
            ("Account Holder", "Apex Office Supplies LLC"), ("ABA Routing Number", routing6_x), ("Account Number", acct6_x),
            ("Bank Name", "Lakeshore National Bank"), ("Date", "2026-11-14"),
        ], "Synthetic specimen.", accent="#0f4c81"),
    })

    # 14. Edge: bank letter edited after scanning ------------------------------------
    vat8_x = gb_vat("4471820")
    sort8_x, genuine8_x, fraud8_x = "99-62-26", "20417763", "55102938"
    registry_rows.append({"tax_id": vat8_x, "legal_name": "Copperfield Print & Packaging Ltd", "trade_name": "",
                          "status": "Active", "status_date": "2015-05-01", "country": "GB", "state": "West Midlands"})

    def severn_letter_x(account):
        return draw_doc("Bank Account Confirmation", "Severn Valley Bank plc · Birmingham Colmore Row", [
            ("Account Name", "Copperfield Print & Packaging Ltd"), ("Sort Code", sort8_x), ("Account Number", account),
            ("Bank Name", "Severn Valley Bank plc"), ("Date", "2026-11-18"),
        ], "Synthetic specimen.", accent="#006a4d", extra=["Business current account."])

    scenario("14_edge_edited_scan_uk", {
        "order": 14, "title": "Copperfield Print & Packaging (UK): edited bank letter", "kind": "edge",
        "expected": "pending (review)",
        "description": "Everything matches: the form, the bank letter, the registry. That is the point: the scanned bank letter was edited so its account number matches the fraudster's form. Error-level analysis spots the pasted-in number and shows the reviewer where.",
    }, {
        "company": {"legal_name": "Copperfield Print & Packaging Ltd", "entity_type": "company", "country": "GB",
                    "registration_number": "09518832",
                    "address": {"line1": "Unit 6, Hockley Works, Vyse Street", "city": "Birmingham",
                                "state": "West Midlands", "postal_code": "B18 6LT", "country": "GB"},
                    "website": "copperfield-pack.example"},
        "tax": {"tax_id": vat8_x},
        "bank": {"account_holder": "Copperfield Print & Packaging Ltd", "bank_name": "Severn Valley Bank plc",
                 "account_number": fraud8_x, "sort_code": sort8_x},
        "contact": {"name": "Gareth Mills", "email": "accounts@copperfield-pack.example", "phone": "+44 121 496 0377"},
        "category": "goods", "annual_spend_usd": 60000,
        "documents": {"tax_certificate": "vat_certificate.pdf", "incorporation_certificate": "companies_house.pdf",
                      "bank_letter": "bank_letter_scan.pdf"},
    }, {
        "vat_certificate.pdf": draw_doc("VAT Registration Certificate", "HM Revenue & Customs", [
            ("VAT Registration Number", vat8_x), ("Legal Name", "Copperfield Print & Packaging Ltd"),
            ("Address", "Unit 6, Hockley Works, Vyse Street, Birmingham B18 6LT"), ("Effective Date", "2015-05-01"),
        ], "Synthetic specimen.", accent="#005a30"),
        "companies_house.pdf": draw_doc("Certificate of Incorporation of a Private Limited Company", "Companies House", [
            ("Company Name", "COPPERFIELD PRINT & PACKAGING LIMITED"), ("Company Number", "09518832"),
            ("Date of Incorporation", "2015-04-14"), ("Jurisdiction", "England and Wales"),
        ], "Synthetic specimen.", accent="#1d3557"),
        "bank_letter_scan.pdf": edited_scan(severn_letter_x(genuine8_x), severn_letter_x(fraud8_x), row=2),
    })

    with open(DATA / "tax_registry.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["tax_id", "legal_name", "trade_name", "status", "status_date", "country", "state"])
        writer.writeheader()
        writer.writerows(registry_rows)
    with open(DATA / "vendor_master.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["vendor_id", "legal_name", "country", "tax_id", "bank_key", "status", "onboarded_at"])
        writer.writeheader()
        writer.writerows(sorted(vendor_rows, key=lambda r: r["vendor_id"]))
    with open(DATA / "sanctions.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["name", "list", "country", "listed_on"])
        writer.writeheader()
        writer.writerows([
            {"name": "Volkov Maritime Trading LLC", "list": "Demo Consolidated Sanctions", "country": "AE", "listed_on": "2024-03-11"},
            {"name": "Crescent Ridge Holdings Ltd", "list": "Demo Consolidated Sanctions", "country": "CY", "listed_on": "2023-08-02"},
            {"name": "Baltic Amber Logistics OU", "list": "Demo Consolidated Sanctions", "country": "EE", "listed_on": "2025-01-20"},
            {"name": "Golden Delta Commodities FZE", "list": "Demo Export Denied Parties", "country": "AE", "listed_on": "2022-11-30"},
            {"name": "Nexa Dual-Use Components Co", "list": "Demo Export Denied Parties", "country": "HK", "listed_on": "2025-06-14"},
            {"name": "Viktor Semyonov", "list": "Demo Consolidated Sanctions", "country": "RU", "listed_on": "2022-04-08"},
        ])
    build_authenticity_scenario(build_authenticity())
    print(f"{len(registry_rows) + 1} registry rows, {len(vendor_rows)} vendors, {len(list(SAMPLES.iterdir()))} scenarios")


TRUST = BACKEND / "app" / "trust"
SIGNED_SCENARIO = "15_edge_signed_certificate_changed"


def build_authenticity_scenario(ca: dict) -> None:
    """Scenario 15: a GST certificate digitally signed by the (test) issuer and changed after signing. Everything
    else about the vendor is in order, so the one thing a person is asked to look at is the signature."""
    pan = "AAMCT5518F"
    g = gstin("27", pan)
    acct, ifsc = "60110048217735", "SFHB0000417"
    legal = "TAPTI PRECISION TOOLS PRIVATE LIMITED"
    row = {"tax_id": g, "legal_name": legal, "trade_name": "Tapti Precision Tools", "status": "Active",
           "status_date": "2021-07-19", "country": "IN", "state": "Maharashtra"}
    with open(DATA / "tax_registry.csv", newline="", encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if r["tax_id"] != g]
    with open(DATA / "tax_registry.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(row))
        writer.writeheader()
        writer.writerows([*rows, row])
    certificate = gst_certificate(g, legal, "Tapti Precision Tools", "Plot 22, MIDC Ambad, Nashik 422010",
                                  "Maharashtra", "2021-07-19")
    signed = sign_pdf(certificate, ca)
    scenario(SIGNED_SCENARIO, {
        "order": 15, "title": "Tapti Precision Tools (India): signed certificate changed", "kind": "edge",
        "expected": "pending (review)",
        "description": "The GST certificate carries the issuer's digital signature, and the signature itself is "
                       "genuine. But the file was changed after it was signed (a line added on top), so the "
                       "signature no longer covers what the page shows. A reviewer is asked to look; the vendor is "
                       "only told their documents are being checked.",
    }, {
        "company": {"legal_name": "Tapti Precision Tools Pvt. Ltd.", "trade_name": "Tapti Precision Tools",
                    "entity_type": "company", "country": "IN", "registration_number": "U28990MH2021PTC362184",
                    "address": {"line1": "Plot 22, MIDC Ambad", "city": "Nashik", "state": "Maharashtra",
                                "postal_code": "422010", "country": "IN"}, "website": "tapti-tools.example"},
        "tax": {"tax_id": g, "pan": pan},
        "bank": {"account_holder": "Tapti Precision Tools Private Limited", "bank_name": "Saffron Harbour Bank",
                 "account_number": acct, "ifsc": ifsc},
        "contact": {"name": "Rohan Deshpande", "email": "accounts@tapti-tools.example", "phone": "+91 253 238 4410"},
        "category": "goods", "annual_spend_usd": 48000,
        "documents": {"tax_certificate": "gst_certificate_signed.pdf",
                      "incorporation_certificate": "certificate_of_incorporation.pdf",
                      "bank_letter": "bank_letter.pdf"},
    }, {
        "gst_certificate_signed.pdf": save_again(signed, "Verified copy", at=(40, 300)),
        "certificate_of_incorporation.pdf": mca_certificate(legal, "U28990MH2021PTC362184", "2021-06-30", "Mumbai"),
        "bank_letter.pdf": cheque_letter("Saffron Harbour Bank", legal, acct, ifsc, "2026-11-20", "Nashik Road Branch"),
    })


def build_authenticity() -> dict:
    """A fresh synthetic test CA: its public certificate is pinned in app/trust/test_gstn_ca.pem (the private keys
    live only in memory and are dropped). Returns the CA so the caller can sign the demo's certificate with it."""
    ca = make_test_ca()
    TRUST.mkdir(exist_ok=True)
    (TRUST / "test_gstn_ca.pem").write_bytes(ca_pem(ca))
    return ca


if __name__ == "__main__":
    import sys

    DATA.mkdir(exist_ok=True)
    if sys.argv[1:] == ["authenticity"]:  # only the test CA and the authenticity scenario: the other samples stay as they are
        build_authenticity_scenario(build_authenticity())
    else:
        build()
