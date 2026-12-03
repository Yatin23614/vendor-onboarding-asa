"""Public notices must remain safe for vendors and match the storage actually shipped."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from app import auth
from app.pet.guard import BANNED

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope='module')
def notices():
    if not shutil.which('node'):
        pytest.skip('Node is required to inspect the public interface notices')
    module = (ROOT / 'frontend/src/policies.js').as_uri()
    script = f"import {{ POLICIES, FOOTER_GROUPS }} from {json.dumps(module)}; console.log(JSON.stringify({{POLICIES, FOOTER_GROUPS}}))"
    output = subprocess.run(['node', '--input-type=module', '-e', script], capture_output=True, check=True,
                            text=True, encoding='utf-8', timeout=30)
    return json.loads(output.stdout)


def test_public_policy_text_never_exposes_vendor_banned_reasons(notices):
    text = json.dumps(notices, ensure_ascii=False)
    assert not BANNED.search(text)


def test_cookie_notice_matches_the_actual_session_and_help_preference(notices):
    cookie = next(p for p in notices['POLICIES'] if p['slug'] == 'cookies')
    rows = cookie['sections'][0]['table']['rows']
    assert auth.COOKIE_NAME in rows[0][0]
    assert f'{auth.SESSION_LIMIT.days} days' in rows[0][2]
    assert f'{int(auth.IDLE_LIMIT.total_seconds() / 3600)} hours' in rows[0][2]
    source = (ROOT / 'frontend/src/pet/usePet.js').read_text(encoding='utf-8')
    flag = re.search(r"const FLAG = '([^']+)'", source).group(1)
    assert flag in rows[1][0]


def test_public_footer_links_do_not_require_any_private_api(notices):
    slugs = {p['slug'] for p in notices['POLICIES']}
    assert {s for g in notices['FOOTER_GROUPS'] for s in g['slugs']} == slugs
    source = (ROOT / 'frontend/src/components/Footer.jsx').read_text(encoding='utf-8')
    assert 'api.' not in source
