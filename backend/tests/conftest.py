import os

import pytest

os.environ["VO_LLM"] = "off"
os.environ["VO_STAGE_DELAY"] = "0"
os.environ["VO_TODAY"] = "2026-11-29"

from app import db, llm  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db(tmp_path):
    db.reset_for_tests(tmp_path)
    llm._breakers.clear()  # one test's LLM failures must not pause the LLM for the next
    yield
