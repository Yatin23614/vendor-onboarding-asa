"""Builds the synthetic reference data and the demo submissions.

    python -m scripts.make_samples      (from backend/)

Writes backend/data/*.csv and backend/samples/<scenario>/ (meta.json, submission.json, PDFs).
Every company, person, tax ID and bank account is invented; the IDs are generated with valid
check digits so the format checks have something real to test. Every vendor is Indian (ADR-0009).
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


# ------------------------------------------------------------------ PDF drawing

def draw_doc(title: str, issuer: str, rows: list[tuple[str, str]], footer: str, accent: str = "#1f3a8a",
             subtitle: str | None = None, extra: list[str] | None = None) -> bytes:
    buf = io.BytesIO()
    pdf = canvas.Canvas(buf, pagesize=A4)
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
    for label, value in rows:
        pdf.setFont("Helvetica-Bold", 10)
        pdf.drawString(40, y, f"{label}:")
        pdf.setFont("Helvetica", 10)
        pdf.drawString(230, y, value)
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
    image = page.render(scale=SCAN_SCALE).to_pil().convert("L")
    if angle:
        image = image.rotate(angle, expand=True, fillcolor=245, resample=Image.BICUBIC)
    noise = Image.effect_noise(image.size, 18).convert("L")
    return Image.blend(image, noise, 0.08).filter(ImageFilter.GaussianBlur(0.4)).convert("RGB")


def image_pdf(image: Image.Image) -> bytes:
    """Save an image as an image-only PDF (JPEG inside, like a scanner's)."""
    out = io.BytesIO()
    image.save(out, format="PDF", resolution=150, quality=SCAN_QUALITY)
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


# ------------------------------------------------------------------ history (for the learned models)

# The planted truth: how much each fact raises the chance a reviewer finds a real problem.
# The risk model is not told these; train_models.py checks it finds them on months it never saw.
PLANTED = {
    "age=<6m": 1.3, "age=6-24m": 0.4, "age=unknown": 0.6, "bank_abroad=yes": 1.7, "email=free": 0.7,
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
            "country": hist.choices(["IN", "US", "GB", "DE"], [45, 25, 18, 12])[0],
            "category": hist.choices(["software", "professional_services", "goods", "logistics", "facilities"],
                                     [20, 25, 30, 15, 10])[0],
            "entity": hist.choices(["company", "llp", "partnership", "sole_proprietor"], [65, 8, 9, 18])[0],
            "spend": hist.choices(["<25k", "25-100k", "100-250k", "250k+"], [40, 35, 17, 8])[0],
            "age": hist.choices(["<6m", "6-24m", "2y+", "unknown"], [8, 17, 65, 10])[0],
            "email": hist.choices(["company", "free"], [80, 20])[0],
            "bank_abroad": hist.choices(["no", "yes"], [94, 6])[0],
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
    print(f"{len(registry_rows)} registry rows, {len(vendor_rows)} vendors, {len(list(SAMPLES.iterdir()))} scenarios")


if __name__ == "__main__":
    DATA.mkdir(exist_ok=True)
    build()
