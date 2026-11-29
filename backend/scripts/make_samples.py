"""Builds the synthetic reference data and the demo submissions.

    python -m scripts.make_samples      (from backend/)

Writes backend/data/*.csv and backend/samples/<scenario>/ (meta.json, submission.json, PDFs).
Every company, person, tax ID and bank account is invented; the IDs are generated with valid
check digits so the format checks have something real to test.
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


def scanned(pdf_bytes: bytes, angle: float = 1.4) -> bytes:
    """Render a PDF page to an image, tilt it, add grain, and save as an image-only PDF."""
    import pypdfium2

    page = pypdfium2.PdfDocument(pdf_bytes)[0]
    image = page.render(scale=1.6).to_pil().convert("L")
    image = image.rotate(angle, expand=True, fillcolor=245, resample=Image.BICUBIC)
    noise = Image.effect_noise(image.size, 18).convert("L")
    image = Image.blend(image, noise, 0.08).filter(ImageFilter.GaussianBlur(0.4))
    out = io.BytesIO()
    image.convert("RGB").save(out, format="PDF", resolution=150)
    return out.getvalue()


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
    acct1, ifsc1 = "50200041873365", "HDFC0000123"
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
        "bank": {"account_holder": "Brightline Logistics Private Limited", "bank_name": "HDFC Bank", "bank_country": "IN",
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
        "bank_confirmation.pdf": cheque_letter("HDFC Bank", "BRIGHTLINE LOGISTICS PRIVATE LIMITED", acct1, ifsc1,
                                               "2026-11-03", "Thane West Branch"),
        "insurance_certificate.pdf": insurance("Brightline Logistics Private Limited", "CGL-2026-448120",
                                               "Sahyog General Insurance Co.", "INR 5,00,00,000", "2027-06-30", "2026-07-01"),
    })

    # 2. Happy path, Germany, scanned bank letter --------------------------------
    vat2 = de_vat("81462093")
    iban2 = iban("DE", "20040000" + "0628441907")
    registry_rows.append({"tax_id": vat2, "legal_name": "Nordwerk Software GmbH", "trade_name": "", "status": "Active",
                          "status_date": "2021-02-01", "country": "DE", "state": "Hamburg"})
    letter2 = draw_doc("Bankbestätigung / Bank Account Confirmation", "Hanseatische Commerzbank AG · Hamburg", [
        ("Kontoinhaber / Account Holder", "Nordwerk Software GmbH"), ("IBAN", fmt_iban(iban2)), ("BIC", "COBADEFFXXX"),
        ("Bank", "Hanseatische Commerzbank AG"), ("Datum / Date", "2026-10-20"),
    ], "Unterschrift / signature. Synthetic specimen.", accent="#5b5b5b",
        extra=["Wir bestätigen, dass das oben genannte Konto bei uns geführt wird."])
    scenario("02_happy_germany_scanned", {
        "order": 2, "title": "Nordwerk Software (Germany, scanned letter)", "kind": "happy",
        "expected": "approved",
        "description": "German vendor whose bank letter is a tilted, grainy scan with no text layer. The LLM reads the image; the rules still check every field it returns. If the LLM is down, the scan goes to a reviewer instead of being guessed.",
    }, {
        "company": {"legal_name": "Nordwerk Software GmbH", "entity_type": "company", "country": "DE",
                    "registration_number": "HRB 168422",
                    "address": {"line1": "Stresemannstraße 29", "city": "Hamburg", "state": "Hamburg",
                                "postal_code": "22769", "country": "DE"}, "website": "nordwerk.example"},
        "tax": {"tax_id": vat2},
        "bank": {"account_holder": "Nordwerk Software GmbH", "bank_name": "Hanseatische Commerzbank AG", "bank_country": "DE",
                 "iban": fmt_iban(iban2), "swift": "COBADEFFXXX"},
        "contact": {"name": "Lena Hoffmann", "email": "finanzen@nordwerk.example", "phone": "+49 40 2286 1140"},
        "category": "software", "annual_spend_usd": 64000,
        "documents": {"tax_certificate": "ust_bestaetigung.pdf", "incorporation_certificate": "handelsregister_auszug.pdf",
                      "bank_letter": "bankbestaetigung_scan.pdf"},
    }, {
        "ust_bestaetigung.pdf": draw_doc("Umsatzsteuer: VAT Registration Certificate", "Bundeszentralamt für Steuern", [
            ("USt-IdNr", vat2), ("Legal Name", "Nordwerk Software GmbH"),
            ("Address", "Stresemannstraße 29, 22769 Hamburg"), ("Date of Issue", "2021-02-01"),
        ], "Synthetic specimen.", accent="#000000"),
        "handelsregister_auszug.pdf": draw_doc("Handelsregister B: Certificate of Incorporation (Auszug)", "Amtsgericht Hamburg", [
            ("Company Name", "Nordwerk Software GmbH"), ("HRB", "HRB 168422"), ("Date of Incorporation", "2021-01-12"),
            ("Register Court", "Amtsgericht Hamburg"),
        ], "Synthetic specimen.", accent="#3d3d3d"),
        "bankbestaetigung_scan.pdf": scanned(letter2),
    })

    # 3. Edge: bank account in a person's name -------------------------------------
    vat3 = gb_vat("2849175")
    sort3, acct3 = "40-47-84", "71625093"
    iban3_new = iban("GB", "HBUK" + "404784" + "83310457")
    registry_rows.append({"tax_id": vat3, "legal_name": "Kestrel Facility Services Ltd", "trade_name": "", "status": "Active",
                          "status_date": "2017-09-01", "country": "GB", "state": "Greater Manchester"})
    kestrel_ins = insurance("Kestrel Facility Services Ltd", "PL-77310482", "Northgate Mutual Insurance plc",
                            "GBP 5,000,000", "2027-03-31", "2026-04-01")
    scenario("03_edge_personal_bank_account", {
        "order": 3, "title": "Kestrel Facility Services (UK): bank account in a person's name", "kind": "edge",
        "expected": "pending (vendor action), then approved after resubmission",
        "description": "Every document is genuine, but the account to be paid belongs to 'Jason Patel', not the company. A classic invoice-redirection pattern. The vendor is asked for a company account; use 'Send vendor's corrections' to see the second attempt pass.",
    }, {
        "company": {"legal_name": "Kestrel Facility Services Ltd", "entity_type": "company", "country": "GB",
                    "registration_number": "10942271",
                    "address": {"line1": "3 Ancoats Works, Pollard Street", "city": "Manchester", "state": "Greater Manchester",
                                "postal_code": "M4 7DS", "country": "GB"}, "website": "kestrel-fs.example"},
        "tax": {"tax_id": "GB 284 9175 " + vat3[-2:]},
        "bank": {"account_holder": "Jason Patel", "bank_name": "Barclays", "bank_country": "GB",
                 "account_number": acct3, "sort_code": sort3},
        "contact": {"name": "Jason Patel", "email": "jason@kestrel-fs.example", "phone": "+44 161 496 0821"},
        "category": "facilities", "annual_spend_usd": 95000,
        "documents": {"tax_certificate": "vat_certificate.pdf", "incorporation_certificate": "companies_house.pdf",
                      "bank_letter": "bank_letter.pdf", "insurance_certificate": "public_liability.pdf"},
    }, {
        "vat_certificate.pdf": draw_doc("VAT Registration Certificate", "HM Revenue & Customs", [
            ("VAT Registration Number", "GB 284 9175 " + vat3[-2:]), ("Legal Name", "Kestrel Facility Services Ltd"),
            ("Address", "3 Ancoats Works, Pollard Street, Manchester M4 7DS"), ("Effective Date", "2017-09-01"),
        ], "Synthetic specimen.", accent="#005a30"),
        "companies_house.pdf": draw_doc("Certificate of Incorporation of a Private Limited Company", "Companies House", [
            ("Company Name", "KESTREL FACILITY SERVICES LIMITED"), ("Company Number", "10942271"),
            ("Date of Incorporation", "2017-08-24"), ("Jurisdiction", "England and Wales"),
        ], "Synthetic specimen.", accent="#1d3557"),
        "bank_letter.pdf": draw_doc("Bank Account Confirmation", "Barclays Bank UK PLC · Manchester Piccadilly", [
            ("Account Name", "Mr Jason Patel"), ("Sort Code", sort3), ("Account Number", acct3),
            ("Bank Name", "Barclays Bank UK PLC"), ("Date", "2026-11-10"),
        ], "Synthetic specimen.", accent="#00395d", extra=["Personal current account."]),
        "public_liability.pdf": kestrel_ins,
        "bank_letter_company.pdf": draw_doc("Bank Account Confirmation", "HSBC UK Bank plc · Manchester", [
            ("Account Name", "Kestrel Facility Services Ltd"), ("Sort Code", "40-47-84"), ("Account Number", "83310457"),
            ("IBAN", fmt_iban(iban3_new)), ("Bank Name", "HSBC UK Bank plc"), ("Date", "2026-11-24"),
        ], "Synthetic specimen.", accent="#db0011", extra=["Business current account."]),
    }, resubmission={
        "bank": {"account_holder": "Kestrel Facility Services Ltd", "bank_name": "HSBC UK Bank plc",
                 "account_number": "83310457", "sort_code": "40-47-84", "iban": fmt_iban(iban3_new)},
        "contact": {"name": "Jason Patel", "email": "jason@kestrel-fs.example"},
        "documents": {"bank_letter": "bank_letter_company.pdf"},
    })

    # 4. Edge: UK VAT number from a company registered in Germany -----------------
    vat4_gb = gb_vat("3318406")
    vat4_de = de_vat("29357718")
    iban4 = iban("DE", "70020270" + "0015530817")
    registry_rows += [
        {"tax_id": vat4_gb, "legal_name": "Alpenblick Consulting Ltd", "trade_name": "", "status": "Active",
         "status_date": "2022-06-01", "country": "GB", "state": "London"},
        {"tax_id": vat4_de, "legal_name": "Alpenblick Consulting GmbH", "trade_name": "", "status": "Active",
         "status_date": "2018-03-01", "country": "DE", "state": "Bayern"},
    ]
    scenario("04_edge_wrong_country_tax_id", {
        "order": 4, "title": "Alpenblick Consulting (Germany): UK tax ID", "kind": "edge",
        "expected": "pending (vendor action), then approved after resubmission",
        "description": "Registered in Germany as a GmbH, but gave the VAT number of its UK sister company (a valid UK number, so a simple format check would pass it). The process recognises it as a UK VAT number, explains that in plain words, and notices the certificate is for 'Ltd', not 'GmbH'.",
    }, {
        "company": {"legal_name": "Alpenblick Consulting GmbH", "entity_type": "company", "country": "DE",
                    "registration_number": "HRB 241187",
                    "address": {"line1": "Leopoldstraße 112", "city": "München", "state": "Bayern",
                                "postal_code": "80802", "country": "DE"}, "website": "alpenblick.example"},
        "tax": {"tax_id": vat4_gb},
        "bank": {"account_holder": "Alpenblick Consulting GmbH", "bank_name": "Isarbank München", "bank_country": "DE",
                 "iban": fmt_iban(iban4), "swift": "HYVEDEMMXXX"},
        "contact": {"name": "Tobias Brandl", "email": "t.brandl@alpenblick.example", "phone": "+49 89 3304 7710"},
        "category": "professional_services", "annual_spend_usd": 120000,
        "documents": {"tax_certificate": "vat_certificate.pdf", "incorporation_certificate": "handelsregister.pdf",
                      "bank_letter": "bank_letter.pdf"},
    }, {
        "vat_certificate.pdf": draw_doc("VAT Registration Certificate", "HM Revenue & Customs", [
            ("VAT Registration Number", vat4_gb), ("Legal Name", "Alpenblick Consulting Ltd"),
            ("Address", "41 Old Street, London EC1V 9HL"), ("Effective Date", "2022-06-01"),
        ], "Synthetic specimen.", accent="#005a30"),
        "handelsregister.pdf": draw_doc("Handelsregister B: Certificate of Incorporation (Auszug)", "Amtsgericht München", [
            ("Company Name", "Alpenblick Consulting GmbH"), ("HRB", "HRB 241187"), ("Date of Incorporation", "2018-02-14"),
            ("Register Court", "Amtsgericht München"),
        ], "Synthetic specimen.", accent="#3d3d3d"),
        "bank_letter.pdf": draw_doc("Bank Account Confirmation", "Isarbank München eG", [
            ("Account Holder", "Alpenblick Consulting GmbH"), ("IBAN", fmt_iban(iban4)), ("BIC", "HYVEDEMMXXX"),
            ("Bank Name", "Isarbank München eG"), ("Date", "2026-11-05"),
        ], "Synthetic specimen.", accent="#004b87"),
        "ust_bestaetigung.pdf": draw_doc("Umsatzsteuer: VAT Registration Certificate", "Bundeszentralamt für Steuern", [
            ("USt-IdNr", vat4_de), ("Legal Name", "Alpenblick Consulting GmbH"),
            ("Address", "Leopoldstraße 112, 80802 München"), ("Date of Issue", "2018-03-01"),
        ], "Synthetic specimen.", accent="#000000"),
    }, resubmission={
        "tax": {"tax_id": vat4_de},
        "documents": {"tax_certificate": "ust_bestaetigung.pdf"},
    })

    # 5. Edge: borrowed GSTIN (looks fine, isn't) ---------------------------------
    pan5_real = "AAMCS7716Q"   # Sahyadri Castings, the real holder of the GSTIN
    pan5_given = "AAMCS2290H"  # what the vendor typed in as its own PAN
    g5 = gstin("27", pan5_real)
    acct5, ifsc5 = "39028811450", "SBIN0004417"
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
        "bank": {"account_holder": "Sahyadri Components Private Limited", "bank_name": "State Bank of India",
                 "bank_country": "IN", "account_number": acct5, "ifsc": ifsc5},
        "contact": {"name": "Amol Deshmukh", "email": "purchase@sahyadri-components.example", "phone": "+91 99230 44871"},
        "category": "goods", "annual_spend_usd": 140000,
        "documents": {"tax_certificate": "gst_certificate.pdf", "incorporation_certificate": "certificate_of_incorporation.pdf",
                      "bank_letter": "cancelled_cheque.pdf"},
    }, {
        "gst_certificate.pdf": gst_certificate(g5, "SAHYADRI COMPONENTS PRIVATE LIMITED", "Sahyadri Components",
                                               "Plot 22, MIDC Chakan Phase 2, Pune 410501", "Maharashtra", "2024-09-02"),
        "certificate_of_incorporation.pdf": mca_certificate("SAHYADRI COMPONENTS PRIVATE LIMITED", "U28910PN2024PTC231877",
                                                            "2024-08-21", "Pune"),
        "cancelled_cheque.pdf": cheque_letter("State Bank of India", "SAHYADRI COMPONENTS PRIVATE LIMITED", acct5, ifsc5,
                                              "2026-11-12", "Chakan Branch"),
    })

    # 6. Edge: bank account already used by another vendor ------------------------
    ein6 = "84-2715093"
    routing6, acct6 = routing("07100001"), "4471902266"
    registry_rows.append({"tax_id": ein6, "legal_name": "Apex Office Supplies LLC", "trade_name": "", "status": "Active",
                          "status_date": "2025-12-01", "country": "US", "state": "Illinois"})
    shared_key = registry.bank_key({"routing_number": routing6, "account_number": acct6}, "US")
    vendor_rows.append({"vendor_id": "V-1017", "legal_name": "Summit Stationery Inc", "country": "US",
                        "tax_id": "36-4410825", "bank_key": shared_key, "status": "active", "onboarded_at": "2025-03-18"})
    scenario("06_edge_shared_bank_account", {
        "order": 6, "title": "Apex Office Supplies (US): bank account of another vendor", "kind": "edge",
        "expected": "rejected",
        "description": "A brand-new LLC whose documents are all consistent. But the account it wants to be paid into already belongs to an existing vendor, Summit Stationery (V-1017). Two unrelated vendors sharing one account is a strong fake-vendor signal: rejected, escalated, and the vendor is not told which check failed.",
    }, {
        "company": {"legal_name": "Apex Office Supplies LLC", "entity_type": "company", "country": "US",
                    "registration_number": "LLC-0918274",
                    "address": {"line1": "1180 W Fulton Market, Suite 300", "city": "Chicago", "state": "Illinois",
                                "postal_code": "60607", "country": "US"}},
        "tax": {"tax_id": ein6},
        "bank": {"account_holder": "Apex Office Supplies LLC", "bank_name": "Lakeshore National Bank", "bank_country": "US",
                 "account_number": acct6, "routing_number": routing6},
        "contact": {"name": "Dana Whitfield", "email": "dana@apexofficesupplies.example", "phone": "+1 312 555 0148"},
        "category": "goods", "annual_spend_usd": 85000,
        "documents": {"tax_certificate": "w9.pdf", "incorporation_certificate": "articles_of_organization.pdf",
                      "bank_letter": "bank_letter.pdf"},
    }, {
        "w9.pdf": draw_doc("Form W-9: Request for Taxpayer Identification Number", "Department of the Treasury · IRS", [
            ("Name", "Apex Office Supplies LLC"), ("Federal tax classification", "Limited liability company"),
            ("Address", "1180 W Fulton Market, Suite 300, Chicago, IL 60607"),
            ("Employer identification number", ein6), ("Date", "2026-11-14"),
        ], "Synthetic specimen.", accent="#1c1c1c"),
        "articles_of_organization.pdf": draw_doc("Certificate of Incorporation: Articles of Organization",
                                                 "State of Illinois · Secretary of State", [
            ("Company Name", "Apex Office Supplies LLC"), ("Registration Number", "LLC-0918274"),
            ("Date of Incorporation", "2025-11-20"), ("Jurisdiction", "Illinois"),
        ], "Synthetic specimen.", accent="#5c3d99"),
        "bank_letter.pdf": draw_doc("Bank Account Confirmation", "Lakeshore National Bank · Chicago", [
            ("Account Holder", "Apex Office Supplies LLC"), ("ABA Routing Number", routing6), ("Account Number", acct6),
            ("Bank Name", "Lakeshore National Bank"), ("Date", "2026-11-14"),
        ], "Synthetic specimen.", accent="#0f4c81"),
    })

    # 7. Edge: wrong document uploaded (sole proprietor) ---------------------------
    pan7 = "BQKPI5512M"
    g7 = gstin("33", pan7)
    acct7, ifsc7 = "1180155003921", "CNRB0002210"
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
        "bank": {"account_holder": "Meera Iyer", "bank_name": "Canara Bank", "bank_country": "IN",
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
            ("Pay to", f"Meera Iyer, Canara Bank, A/c {acct7}, IFSC {ifsc7}"),
        ], "Thank you for your business.", accent="#b4005a"),
        "cancelled_cheque.pdf": cheque_letter("Canara Bank", "MEERA IYER", acct7, ifsc7, "2026-11-25", "T. Nagar Branch"),
    }, resubmission={"documents": {"bank_letter": "cancelled_cheque.pdf"}})

    # Reference data ---------------------------------------------------------------
    filler_names = ["Orion Tooling", "Bluewave Analytics", "Greenfield Packaging", "Meridian Freight", "Cobalt Systems",
                    "Harbor Point Foods", "Silverline Textiles", "Northstar Security", "Copperleaf Media", "Riverstone Paper",
                    "Vantage Printing", "Quartz Electricals", "Evergreen Facilities", "Pinnacle Couriers", "Saffron Hospitality",
                    "Ironbridge Engineering", "Clearview Glass", "Tidewater Chemicals", "Brightpath Training", "Granite IT Services"]
    states = [("27", "Maharashtra"), ("29", "Karnataka"), ("07", "Delhi"), ("33", "Tamil Nadu"), ("24", "Gujarat")]
    for i, base in enumerate(filler_names):
        country = ["IN", "IN", "US", "GB", "DE"][i % 5]
        if country == "IN":
            code, state = states[i % len(states)]
            pan = "AA" + "BCDEFGHJKL"[i % 10] + "C" + base[0].upper() + f"{rng.randint(1000, 9999)}" + "ABCDEFGHJK"[i % 10]
            tax_id, legal = gstin(code, pan), f"{base.upper()} PRIVATE LIMITED"
            key = f"IFSC:ICIC000{rng.randint(1000, 9999)}:{rng.randint(10**11, 10**12 - 1)}"
        elif country == "US":
            tax_id, legal, state = f"{rng.choice(['46', '81', '27', '93'])}-{rng.randint(1000000, 9999999)}", f"{base} Inc", "Texas"
            key = f"ABA:{routing(str(rng.randint(10**7, 10**8 - 1)))}:{rng.randint(10**9, 10**10 - 1)}"
        elif country == "GB":
            tax_id, legal, state = gb_vat(str(rng.randint(10**6, 10**7 - 1))), f"{base} Ltd", "London"
            key = f"SORT:{rng.randint(100000, 999999)}:{rng.randint(10**7, 10**8 - 1)}"
        else:
            tax_id, legal, state = de_vat(str(rng.randint(10**7, 10**8 - 1))), f"{base} GmbH", "Berlin"
            key = "IBAN:" + iban("DE", f"{rng.randint(10**7, 10**8 - 1)}{rng.randint(10**9, 10**10 - 1)}")
        status = "Cancelled" if i == 13 else "Active"
        registry_rows.append({"tax_id": tax_id, "legal_name": legal, "trade_name": base, "status": status,
                              "status_date": f"20{18 + i % 7}-0{1 + i % 9}-1{i % 9}", "country": country, "state": state})
        if i % 3 != 2:
            vendor_rows.append({"vendor_id": f"V-{1001 + i if 1001 + i != 1017 else 1099}", "legal_name": legal,
                                "country": country, "tax_id": tax_id, "bank_key": key, "status": "active",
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
