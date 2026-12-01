"""The size guard: the big form limit applies only to the routes that take documents."""

import pytest


def test_form_content_type_on_a_json_route_is_capped_at_64kb(api):
    body = b"a=" + b"x" * (200 * 1024)
    for kind in ("multipart/form-data; boundary=x", "application/x-www-form-urlencoded"):
        response = api.post("/api/auth/signup", content=body, headers={"content-type": kind})
        assert response.status_code == 413, kind
        assert response.json() == {"detail": "This request is too large."}


def test_upload_routes_still_take_large_forms(as_role):
    vendor = as_role("vendor")
    pdf = {"tax_certificate": ("a.pdf", b"%PDF" + b"0" * (2 * 1024 * 1024), "application/pdf")}
    response = vendor.post("/api/portal/runs", data={"submission": "{}"}, files=pdf)
    assert response.status_code != 413  # accepted by the guard (the run itself may be refused for other reasons)


@pytest.mark.parametrize("path", ["/api/runs", "/api/portal/runs", "/api/portal/runs/R-1/resubmit",
                                  "/api/runs/R-1/resubmit", "/api/portal/bank-changes"])
def test_upload_paths_match_every_document_route(path):
    from app import upload_guard

    assert upload_guard.is_upload_path(path)


@pytest.mark.parametrize("path", ["/api/auth/signup", "/api/runs/R-1/review", "/api/portal/runs/R-1",
                                  "/api/runs/sample/x", "/api/portal/runs/R-1/resubmit/extra"])
def test_other_paths_are_not_upload_paths(path):
    from app import upload_guard

    assert not upload_guard.is_upload_path(path)
