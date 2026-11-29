import pytest

from app import names


@pytest.mark.parametrize("a,b,verdict", [
    ("Brightline Logistics Pvt. Ltd.", "BRIGHTLINE LOGISTICS PRIVATE LIMITED", "same"),
    ("Kestrel Facility Services Ltd", "KESTREL FACILITY SERVICES LIMITED", "same"),
    ("M/s. Lotus Print Works", "Lotus Print Works", "same"),
    ("Acme & Sons Ltd", "Acme and Sons Limited", "same"),
    ("Acme Ltd", "Acme", "same"),
    ("Alpenblick Consulting GmbH", "Alpenblick Consulting Ltd", "almost"),
    ("Nordwerk Software GmbH", "Nordwerk Sofware GmbH", "almost"),
    ("Sahyadri Components Private Limited", "Sahyadri Castings Private Limited", "different"),
    ("Jason Patel", "Kestrel Facility Services Ltd", "different"),
    (None, "Acme", "different"),
])
def test_compare(a, b, verdict):
    assert names.compare(a, b) == verdict


def test_looks_like_person():
    assert names.looks_like_person("Jason Patel")
    assert names.looks_like_person("Mr Jason Patel")
    assert not names.looks_like_person("Summit Stationery Inc")
    assert not names.looks_like_person("Acme")
