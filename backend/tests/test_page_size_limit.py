"""A tiny PDF can declare a huge page; drawing it would take gigabytes (security review H2). Such a page is
never drawn: the document counts as unreadable and a person looks at it, and the run still finishes."""

import io
import json

import pytest
from PIL import Image

from app import db, extract, pipeline, samples, scan
from app.main import _submission


def huge_page_pdf(width: int = 14400, height: int = 14400) -> bytes:
    """A blank one-page PDF (no text layer) whose page is `width` x `height` points: about 1 KB on disk."""
    import pypdfium2

    pdf = pypdfium2.PdfDocument.new()
    pdf.new_page(width, height)
    buf = io.BytesIO()
    pdf.save(buf)
    return buf.getvalue()


def _never_render(*args, **kwargs):
    raise AssertionError("an oversize page was drawn")


def test_the_page_is_refused_before_it_is_drawn(tmp_path, monkeypatch):
    path = tmp_path / "huge.pdf"
    path.write_bytes(huge_page_pdf())
    assert len(path.read_bytes()) < 5000
    import pypdfium2

    monkeypatch.setattr(pypdfium2.PdfPage, "render", _never_render)
    result = extract.extract(path, "bank_letter", sub={}, today=None)
    assert result["readable"] is False and result["fields"] == {} and result["method"] == "none"
    assert "larger than this app reads" in result["notes"]
    with pytest.raises(scan.PageTooLarge):
        scan.page_image(path)
    with pytest.raises(scan.PageTooLarge):
        extract.page_images(path)


def test_a_large_but_allowed_page_is_drawn_at_a_lower_scale(tmp_path):
    path = tmp_path / "poster.pdf"
    path.write_bytes(huge_page_pdf(1900, 1900))  # under the 2000-point limit; 1.6x would be 3040 px
    image = scan.page_image(path)
    assert max(image.size) <= scan.MAX_RENDER_SIDE
    images = extract.page_images(path, limit=1)  # 2x would be 3800 px: still under the side limit
    assert max(Image.open(io.BytesIO(images[0])).size) <= scan.MAX_RENDER_SIDE


def test_an_oversize_embedded_scan_is_refused_before_it_is_decoded(monkeypatch):
    buf = io.BytesIO()
    Image.new("L", (100, 100), 255).save(buf, "JPEG")
    monkeypatch.setattr(scan, "MAX_IMAGE_PIXELS", 5000)
    with pytest.raises(scan.PageTooLarge):
        scan.page_image(None, buf.getvalue())


def test_a_run_with_an_oversize_page_goes_to_a_person_instead_of_crashing():
    data, files = samples.load("01_happy_india")
    files["bank_letter"] = ("letter.pdf", huge_page_pdf())
    run_id = pipeline.create_run(_submission(data), files, source="form", background=False)
    row = db.conn().execute("SELECT status, pending_kind, result FROM runs WHERE id = ?", (run_id,)).fetchone()
    assert row["status"] == "pending" and row["pending_kind"] == "internal_review"
    checks = {c["id"]: c for c in json.loads(row["result"])["checks"]}
    assert checks["readable:bank_letter"]["result"] == "review"
