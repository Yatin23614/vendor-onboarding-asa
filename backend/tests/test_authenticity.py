"""Authenticity checks (ADR-0012): each signal on a sample of its kind, and the promise that every row is passed,
review or skipped, never a failure, and never seen by the vendor."""

import io
import json
import random
import re
from pathlib import Path

import pytest

from app import authenticity, checks, db, decide, pipeline, portal, samples
from app.main import _submission
from app.ml import cards
from app.pet.guard import BANNED
from scripts import make_samples as ms

SAMPLES = Path(__file__).resolve().parent.parent / "samples"
ALLOWED = {("passed", "info"), ("review", "review"), ("skipped", "info")}
PREFIXES = ("signature:", "editing_software:", "file_reuse:", "authenticity_model:", "authenticity:")


@pytest.fixture(scope="module")
def ca():
    return ms.make_test_ca()


@pytest.fixture
def pinned(ca, tmp_path, monkeypatch):
    """Pin this test's own CA (the committed one's private key no longer exists)."""
    pem = tmp_path / "root.pem"
    pem.write_bytes(ms.ca_pem(ca))
    monkeypatch.setenv("VO_SIGNATURE_ROOTS", str(pem))
    return ca


def certificate(name: str = "VELLORE TEXTILE MILLS PRIVATE LIMITED") -> bytes:
    return ms.gst_certificate("33AACCV1234A1Z5", name, "Vellore Textile", "12 Mill Road, Vellore 632001",
                              "Tamil Nadu", "2020-01-15")


def facts_of(data: bytes, tmp_path: Path) -> dict:
    path = tmp_path / f"doc{random.random()}.pdf"
    path.write_bytes(data)
    return authenticity.inspect(path)


def rows_for(facts: dict, doc_type: str = "tax_certificate", reused=()) -> dict:
    ctx = checks.Ctx(sub={"company": {"country": "IN"}}, conn=None,
                     docs={doc_type: {"id": "d1", "filename": "file.pdf", "extraction": None,
                                      "authenticity": {**facts, "reused_by": list(reused)}}})
    rows = checks.check_authenticity(ctx)
    assert all((r["result"], r["severity"]) in ALLOWED for r in rows), rows  # never a failure, never a block
    assert all(r["request"] is None for r in rows)  # never an ask to the vendor
    return {r["id"].split(":")[0]: r for r in rows}


# ------------------------------------------------------------------ 1. digital signature

def test_signed_and_untouched_certificate_passes(pinned, tmp_path):
    facts = facts_of(ms.sign_pdf(certificate(), pinned), tmp_path)
    assert facts["signature"]["status"] == "intact"
    assert facts["signature"]["signer"] == "Test GSTN CA signing service"
    rows = rows_for(facts)
    assert rows["signature"]["result"] == "passed"
    # signing is itself an incremental save with a new date: that is not a re-save or an edit
    assert rows["editing_software"]["result"] == "passed"


def test_signed_then_edited_certificate_goes_to_a_person(pinned, tmp_path):
    facts = facts_of(ms.save_again(ms.sign_pdf(certificate(), pinned)), tmp_path)
    assert facts["signature"]["status"] == "changed"
    row = rows_for(facts)["signature"]
    assert row["result"] == "review" and "changed after it was signed" in row["reason"]


def test_bytes_altered_inside_the_signature_go_to_a_person(pinned, tmp_path):
    facts = facts_of(ms.break_signature(ms.sign_pdf(certificate(), pinned)), tmp_path)
    assert facts["signature"]["status"] == "invalid"
    assert rows_for(facts)["signature"]["result"] == "review"


def test_bytes_appended_after_signing_are_changed_even_without_a_pdf_revision(pinned, tmp_path):
    signed = ms.sign_pdf(certificate(), pinned)
    facts = facts_of(signed + b"\n% appended after signing\n", tmp_path)
    assert facts["signature"]["status"] == "changed"
    assert rows_for(facts)["signature"]["result"] == "review"


def test_a_signature_from_an_unpinned_issuer_goes_to_a_person(pinned, tmp_path):
    stranger = ms.make_test_ca("Someone Else CA")
    facts = facts_of(ms.sign_pdf(certificate(), stranger), tmp_path)
    assert facts["signature"]["status"] == "untrusted"
    row = rows_for(facts)["signature"]
    assert row["result"] == "review" and "does not chain to a root we trust" in row["reason"]


def test_a_garbled_signature_is_invalid_not_a_crash(tmp_path):
    data = certificate().replace(b"%%EOF", b"/ByteRange [0 1 2 3] /Contents <00>\n%%EOF")
    assert facts_of(data, tmp_path)["signature"]["status"] == "invalid"


def test_unsigned_is_normal_and_counts_for_nothing(tmp_path):
    facts = facts_of(certificate(), tmp_path)
    assert facts["signature"] == {"status": "unsigned"}
    assert rows_for(facts)["signature"]["result"] == "skipped"
    assert "signature" not in rows_for(facts, "bank_letter")  # only the tax certificate says so


def test_the_committed_root_is_the_synthetic_test_ca():
    assert authenticity.root_paths() == [authenticity.DEFAULT_ROOT]
    assert authenticity.root_names() == ["Test GSTN CA"]


def test_the_demo_certificate_validates_against_the_committed_root():
    data = (SAMPLES / ms.SIGNED_SCENARIO / "gst_certificate_signed.pdf").read_bytes()
    assert authenticity.signature(data)["status"] == "changed"  # genuine signature, edited after signing
    # the file as it was signed (before the edit) is intact under the committed root
    end = data.rfind(b"%%EOF", 0, data.rfind(b"%%EOF")) + 5
    while data[end:end + 1] in (b"\r", b"\n"):
        end += 1
    signed_part = data[:end]
    assert authenticity.signature(signed_part)["status"] == "intact"


# ------------------------------------------------------------------ 2. editing software and re-saves

def test_a_canva_made_pdf_goes_to_a_person(tmp_path):
    data = ms.draw_doc("Form GST REG-06: Registration Certificate", "Goods and Services Tax",
                       [("GSTIN", "33AACCV1234A1Z5"), ("Legal Name", "VELLORE TEXTILE MILLS")], "x", producer="Canva")
    facts = facts_of(data, tmp_path)
    assert {e["tool"] for e in facts["editing"]["editors"]} == {"Canva"}
    row = rows_for(facts)["editing_software"]
    assert row["result"] == "review" and "Canva" in row["reason"]


def test_a_photoshop_tagged_scan_goes_to_a_person(tmp_path):
    facts = facts_of(ms.photoshop_scan(certificate()), tmp_path)
    found = {e["where"] for e in facts["editing"]["editors"]}
    assert {"scan EXIF Software", "scan APP13 block"} <= found
    assert rows_for(facts, "bank_letter")["editing_software"]["result"] == "review"


@pytest.mark.parametrize("attribute", [False, True])
def test_compressed_xmp_with_alternate_prefix_names_the_editor(tmp_path, attribute, monkeypatch):
    from pyhanko.pdf_utils import generic
    from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter

    declaration = 'xmlns:tool="http://ns.adobe.com/xap/1.0/"'
    xmp = (f'<packet {declaration} tool:CreatorTool="Canva"/>' if attribute else
           f'<packet {declaration}><tool:CreatorTool>Canva</tool:CreatorTool></packet>')
    writer = IncrementalPdfFileWriter(io.BytesIO(certificate()))
    metadata = generic.StreamObject({generic.NameObject('/Type'): generic.NameObject('/Metadata'),
                                     generic.NameObject('/Subtype'): generic.NameObject('/XML')},
                                    stream_data=xmp.encode())
    metadata.compress()
    writer.root[generic.NameObject('/Metadata')] = writer.add_object(metadata)
    writer.update_root()
    # Keep the deliberately unusual packet: pyHanko otherwise replaces it with its own metadata.
    monkeypatch.setattr(writer, '_update_meta', lambda: None)
    out = io.BytesIO()
    writer.write(out)
    facts = facts_of(out.getvalue(), tmp_path)
    assert any(e['tool'] == 'Canva' and e['where'] == 'PDF XMP' for e in facts['editing']['editors'])
    assert 'Canva' in rows_for(facts)['editing_software']['reason']


def test_a_pdf_saved_again_goes_to_a_person(tmp_path):
    facts = facts_of(ms.save_again(certificate()), tmp_path)
    assert facts["editing"]["saved_again"] == {"revisions": 2}
    row = rows_for(facts)["editing_software"]
    assert row["result"] == "review" and "saved 2 times" in row["reason"]


def test_a_pdf_modified_days_after_it_was_made_goes_to_a_person(tmp_path):
    data = certificate()
    made = re.search(rb"/ModDate \(D:(\d{8})", data)
    later = data[:made.start(1)] + b"20270301" + data[made.end(1):]  # same length: the file stays valid
    facts = facts_of(later, tmp_path)
    assert facts["editing"]["modified_after_created"]["gap_minutes"] > 60 * 24
    assert "modified" in rows_for(facts)["editing_software"]["reason"]


@pytest.mark.parametrize('seconds', [-1, 1, 300])
def test_any_metadata_date_difference_is_reviewed(tmp_path, seconds):
    import datetime

    data = certificate()
    made = re.search(rb'/ModDate \(D:(\d{14})', data)
    original = datetime.datetime.strptime(made.group(1).decode(), '%Y%m%d%H%M%S')
    changed = (original + datetime.timedelta(seconds=seconds)).strftime('%Y%m%d%H%M%S').encode()
    data = data[:made.start(1)] + changed + data[made.end(1):]
    facts = facts_of(data, tmp_path)
    assert facts['editing']['modified_after_created'] is not None
    assert rows_for(facts)['editing_software']['result'] == 'review'


def test_a_linearized_file_is_not_counted_as_saved_again():
    assert authenticity.revisions(b"%PDF-1.7\n1 0 obj << /Linearized 1 >> endobj\n%%EOF\nxref\n%%EOF\n") == 1


def test_acrobat_and_word_are_not_editors():
    assert authenticity.editor_name("Adobe Acrobat Pro 2024") is None
    assert authenticity.editor_name("Microsoft® Word for Microsoft 365") is None
    assert authenticity.editor_name("Canva") == "Canva" and authenticity.editor_name("GPL Ghostscript; GIMP 2.10") == "GIMP"


def test_every_sample_document_is_clean(tmp_path):
    """The existing samples were made by the issuer's own tools in our story: none may be flagged."""
    for path in sorted(SAMPLES.glob("*/*.pdf")):
        if path.parent.name == ms.SIGNED_SCENARIO:
            continue
        facts = authenticity.inspect(path)
        rows = rows_for(facts)
        assert rows["editing_software"]["result"] == "passed", (path, facts["editing"])
        assert facts["signature"]["status"] == "unsigned", path


# ------------------------------------------------------------------ 3. reuse across applicants

def run_with(name: str, docs_from: str | None = None, **company) -> tuple[str, dict]:
    data, files = samples.load(name)
    if docs_from:
        files = {k: v for k, v in samples.load(docs_from)[1].items() if k in files} or files
    data["company"].update(company)
    run_id = pipeline.create_run(_submission(data), files, source="form", background=False)
    row = db.conn().execute("SELECT result FROM runs WHERE id = ?", (run_id,)).fetchone()
    return run_id, json.loads(row["result"])


def by_id(result: dict) -> dict:
    return {c["id"]: c for c in result["checks"]}


def test_a_file_sent_by_another_vendor_goes_to_a_person():
    first, _ = run_with("01_happy_india")
    _, second = run_with("02_happy_india_scanned", docs_from="01_happy_india")
    row = by_id(second)["file_reuse:tax_certificate"]
    assert row["result"] == "review" and row["severity"] == "review"
    assert first in row["reason"] and row["evidence"]["runs"] == [first]
    assert "identical file" in row["reason"]
    # only run and vendor ids: no other company's name, tax ID or bank details
    assert "Brightline" not in row["reason"] and "27AAPCB4821K1ZC" not in row["reason"]


def test_the_same_vendor_sending_its_own_file_again_is_not_reuse():
    run_with("01_happy_india")
    _, again = run_with("01_happy_india")  # the same tax ID and name: the same vendor
    assert {k: v["result"] for k, v in by_id(again).items() if k.startswith("file_reuse:")} == {
        "file_reuse:tax_certificate": "passed", "file_reuse:incorporation_certificate": "passed",
        "file_reuse:bank_letter": "passed", "file_reuse:insurance_certificate": "passed"}


@pytest.mark.parametrize('kind', ['text_hash', 'image_hash'])
def test_fingerprint_reuse_matches_other_vendors_without_identical_bytes(kind):
    first, _ = run_with('01_happy_india')
    second, _ = run_with('02_happy_india_scanned')
    conn = db.conn()
    original = conn.execute('SELECT id FROM documents WHERE run_id = ? LIMIT 1', (first,)).fetchone()['id']
    other = conn.execute('SELECT id FROM documents WHERE run_id = ? LIMIT 1', (second,)).fetchone()['id']
    value = '0' * 64
    conn.execute('UPDATE document_fingerprints SET text_hash = ?, image_hash = ? WHERE document_id = ?',
                 (value if kind == 'text_hash' else None, value if kind == 'image_hash' else None, original))
    # Different bytes; the picture also differs by one bit, as a re-encoded scan can.
    prints = {kind: value if kind == 'text_hash' else '0' * 63 + '1'}
    matches = authenticity.reused_by_others(conn, second, other, 'different-file-sha', prints)
    assert any(m['run_id'] == first and m['how'] == ('same text' if kind == 'text_hash' else 'same picture')
               for m in matches)


def test_same_vendor_rules():
    base = {"root": "r1", "owner": None, "tax": "27AAPCB4821K1ZC", "name": "Brightline Logistics Pvt. Ltd."}
    assert authenticity.same_vendor(base, {**base, "tax": "X", "name": "Other Co"})  # one run chain
    other = {"root": "r2", "owner": None, "tax": "29AAJCN6402L1Z3", "name": "Nilgiri Software"}
    assert not authenticity.same_vendor(base, other)
    assert not authenticity.same_vendor({**base, "owner": None}, {**other, "owner": None})  # NULL is nobody
    assert authenticity.same_vendor({**base, "owner": 7}, {**other, "owner": 7})
    assert authenticity.same_vendor(base, {**other, "name": "BRIGHTLINE LOGISTICS PRIVATE LIMITED"})


def test_a_rescan_of_the_same_page_has_the_same_picture():
    path = SAMPLES / "02_happy_india_scanned" / "bank_letter_scan.pdf"
    from app import scan

    image = scan.page_image(path, scan.embedded_jpeg(path))
    again = ms.jpeg_round_trip(image.resize((image.width * 3 // 4, image.height * 3 // 4)))
    assert authenticity.hash_distance(authenticity.image_hash(image), authenticity.image_hash(again)) \
        <= authenticity.SAME_PICTURE_BITS


def test_no_two_sample_documents_of_different_vendors_match():
    """Every sample in a country shares one template: the fingerprints must still tell them apart."""
    prints = []
    for path in sorted(SAMPLES.glob("*/*.pdf")):
        facts = authenticity.inspect(path)
        prints.append((path.parent.name, path.name, facts["fingerprint"]))
    for i, (folder, name, a) in enumerate(prints):
        for other_folder, other_name, b in prints[i + 1:]:
            if folder == other_folder:
                continue
            assert not (a["text_hash"] and a["text_hash"] == b["text_hash"]), (folder, name, other_folder, other_name)
            if a["image_hash"] and b["image_hash"]:
                assert authenticity.hash_distance(a["image_hash"], b["image_hash"]) > authenticity.SAME_PICTURE_BITS


# ------------------------------------------------------------------ 4. the learned score

def score(data: bytes, tmp_path: Path) -> dict:
    return facts_of(data, tmp_path)["model"]


def test_hand_marks_and_smooth_pictures_score_above_genuine_pages(tmp_path):
    rng = random.Random(99)
    pdf = certificate()
    genuine = [score(pdf, tmp_path), score(ms.scanned(pdf), tmp_path)]
    marked = score(ms.hand_annotated(pdf, rng), tmp_path)
    smooth = score(ms.smooth_render(pdf, rng), tmp_path)
    assert all(g["status"] == "shadow" and not g["flagged"] for g in genuine), genuine
    assert marked["flagged"] and "long hand-drawn pen strokes" in marked["reasons"], marked
    assert smooth["flagged"] and "a picture with no scanner grain" in smooth["reasons"], smooth
    assert min(marked["chance"], smooth["chance"]) > max(g["chance"] for g in genuine)


def test_the_learned_score_ships_in_shadow_and_adds_no_row(tmp_path):
    card = cards.load_card(authenticity.CARD)
    assert card.status == "shadow"
    assert card.metrics["real_documents"] < card.params["bar"]["real_documents"]  # why: no real documents yet
    facts = facts_of(ms.smooth_render(certificate(), random.Random(1)), tmp_path)
    assert facts["model"]["flagged"]
    assert "authenticity_model" not in rows_for(facts)


def test_once_live_the_learned_score_only_asks_a_person(tmp_path, monkeypatch):
    card = cards.load_card(authenticity.CARD)
    monkeypatch.setattr(cards, "load_card", lambda name: cards.Card(**{**card.__dict__, "status": "live"})
                        if name == authenticity.CARD else card)
    flagged = rows_for(facts_of(ms.smooth_render(certificate(), random.Random(2)), tmp_path))["authenticity_model"]
    assert flagged["result"] == "review" and "decides nothing" in flagged["reason"]
    clean = rows_for(facts_of(certificate(), tmp_path))["authenticity_model"]
    assert clean["result"] == "passed"


# ------------------------------------------------------------------ the run, the vendor, robustness

def test_a_file_that_cannot_be_read_still_gives_facts_not_an_error(tmp_path):
    path = tmp_path / "junk.pdf"
    path.write_bytes(b"%PDF-1.4\n garbage")
    facts = authenticity.inspect(path)
    assert facts["signature"]["status"] == "unsigned" and facts["model"]["status"] == "error"
    assert set(rows_for(facts)) >= {"editing_software", "file_reuse"}


def test_a_reader_crash_is_a_skipped_row_and_the_run_goes_on(monkeypatch):
    monkeypatch.setattr(authenticity, "inspect", lambda path, text=None: 1 / 0)
    _, result = run_with("01_happy_india")
    assert result["decision"]["status"] == "approved"
    assert by_id(result)["authenticity:tax_certificate"]["result"] == "skipped"


def test_concurrent_authenticity_and_reader_rendering_keep_pdfium_safe(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from app import extract, scan

    path = tmp_path / 'concurrent.pdf'
    path.write_bytes(certificate())
    start = Barrier(6)

    def read(index):
        start.wait(timeout=10)
        for _ in range(3):
            if index % 3 == 0:
                facts = authenticity.inspect(path)
                assert facts['signature']['status'] == 'unsigned'
                assert 'features' in facts and not facts.get('image_error')
            elif index % 3 == 1:
                assert extract.page_images(path)[0].startswith(b'\x89PNG')
            else:
                assert scan.page_count(path) == 1
                assert scan.first_page_too_large(path) is None
                assert scan.page_image(path).width > 0
        return True

    with ThreadPoolExecutor(max_workers=6) as pool:
        assert all(pool.map(read, range(6)))


def test_the_live_document_check_never_runs_these_readers(monkeypatch, tmp_path):
    from app import doccheck

    monkeypatch.setattr(authenticity, "inspect", lambda *a, **k: pytest.fail("authenticity ran in the live check"))
    path = tmp_path / "c.pdf"
    path.write_bytes(ms.save_again(certificate()))
    doccheck.check(path, "tax_certificate")


def test_the_vendor_sees_no_reason_only_that_a_person_is_checking(as_role):
    from tests.test_portal import submit_and_wait

    vendor = as_role("vendor")
    run_id = submit_and_wait(vendor, ms.SIGNED_SCENARIO)
    own = vendor.get(f"/api/portal/runs/{run_id}").json()
    assert own["status_word"] == portal.CHECKING and own["asks"] == []
    vendor_text = json.dumps([own, vendor.get("/api/portal/runs").json()])
    for word in ("signature", "signed", "edit", "reuse", "applicant", "Photoshop", "Canva", "authentic"):
        assert word.lower() not in vendor_text.lower(), word
    assert not BANNED.search(vendor_text)
    # staff see the row and its reason; the vendor's own account is refused the staff view
    staff = as_role("viewer").get(f"/api/runs/{run_id}").json()
    rows = {c["id"]: c for c in staff["result"]["checks"]}
    assert rows["signature:tax_certificate"]["result"] == "review"
    assert vendor.get(f"/api/runs/{run_id}").status_code in (401, 403, 404)


def test_no_authenticity_reason_reaches_a_vendor_message():
    """Every vendor-facing sentence the decision can make, for a run whose only problems are these rows."""
    rows = [{"id": "signature:tax_certificate", "title": "t", "result": "review", "severity": "review",
             "reason": "file was changed after it was signed", "request": None, "group": "g", "evidence": {}},
            {"id": "file_reuse:bank_letter", "title": "t", "result": "review", "severity": "review",
             "reason": "Another applicant sent this document", "request": None, "group": "g2", "evidence": {}}]
    decision = decide.decide(rows)
    message = decide.vendor_message(decision, {"contact": {"email": "a@b.example", "name": "A"}}, "R1", None)
    text = message["subject"] + message["body"] + json.dumps(portal.asks({"checks": rows}))
    assert decision["pending_kind"] == "internal_review"
    assert "changed" not in text and "applicant" not in text and not BANNED.search(text)


def test_reasons_on_staff_rows_name_no_other_vendors_details(pinned, tmp_path):
    """The staff reasons are for any staff role, viewers included: no other company's tax ID or bank."""
    row = rows_for({**facts_of(certificate(), tmp_path)},
                   reused=[{"run_id": "R-1", "vendor_id": "V-1001", "how": "same text"}])["file_reuse"]
    assert row["reason"].startswith("Another applicant sent this document before: run R-1 (vendor V-1001), same text.")
