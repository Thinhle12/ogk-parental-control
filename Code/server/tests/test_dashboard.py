import re
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent / "app" / "web"
CSP_PARTS = ["default-src 'self'", "script-src 'self'", "style-src 'self'", "frame-ancestors 'none'",
             "base-uri 'none'", "form-action 'self'", "connect-src 'self'"]


def test_root_redirects_to_dashboard(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code in (302, 307) and r.headers["location"] == "/dashboard/"


@pytest.mark.parametrize("path", ["/dashboard/", "/dashboard/style.css", "/dashboard/js/app.js"])
def test_dashboard_files_served_with_security_headers(client, path):
    r = client.get(path)
    assert r.status_code == 200
    csp = r.headers["content-security-policy"]
    assert all(p in csp for p in CSP_PARTS)
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "no-referrer"


def test_api_responses_are_not_given_dashboard_csp(client):
    assert "content-security-policy" not in client.get("/children").headers


def test_dashboard_index_is_html(client):
    r = client.get("/dashboard/")
    assert r.headers["content-type"].startswith("text/html") and "<title>" in r.text


def test_no_path_traversal_out_of_web_dir(client):
    assert client.get("/dashboard/..%2f..%2fconfig.py").status_code == 404
    for p in ("/dashboard/%2e%2e/main.py", "/dashboard/..%5cmain.py", "/dashboard/js/../../main.py"):
        r = client.get(p)
        assert "create_app" not in r.text, p


def test_html_has_no_inline_script_style_or_handlers():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert not re.search(r"<script(?![^>]*\bsrc=)", html)
    assert not re.search(r"\son[a-z]+\s*=", html, re.I)
    assert "style=" not in html.lower()
    assert not re.search(r"(src|href)=[\"']https?://", html, re.I)


def test_js_has_no_dangerous_sinks():
    banned = ["innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "new Function", "document.write",
              "localStorage", "sessionStorage", "setAttribute(\"on", "http://", "https://"]
    for f in sorted((WEB / "js").glob("*.js")):
        src = f.read_text(encoding="utf-8").replace("http://www.w3.org/2000/svg", "")  # XML namespace id, not a URL
        for b in banned:
            assert b not in src, f"{f.name} uses {b}"


def test_every_js_module_imported_exists():
    for f in (WEB / "js").glob("*.js"):
        for m in re.findall(r"from\s+\"\./([a-z]+\.js)\"", f.read_text(encoding="utf-8")):
            assert (WEB / "js" / m).exists(), m


def test_policy_history_includes_rules_for_editor(parent_client, child):
    from test_policy import make_rules, post_policy
    assert post_policy(parent_client, child, make_rules()).status_code == 201
    items = parent_client.get("/policy/history", params={"child_id": child}).json()
    assert items and "rules_json" in items[0] and "daily_quota" in items[0]["rules_json"]
