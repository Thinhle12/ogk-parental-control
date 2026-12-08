import pytest

from ogk_agent.core.domainname import second_level


@pytest.mark.parametrize("name,want", [
    ("vi.wikipedia.org", "wikipedia.org"),
    ("WWW.Example.COM.", "example.com"),
    ("wikipedia.org", "wikipedia.org"),
    ("hcmus.edu.vn", "hcmus.edu.vn"),
    ("fit.hcmus.edu.vn", "hcmus.edu.vn"),
    ("a.b.news.bbc.co.uk", "bbc.co.uk"),
    ("shop.example.com.vn", "example.com.vn"),
    ("a.b.c.d.example.net", "example.net"),
])
def test_second_level(name, want):
    assert second_level(name) == want


@pytest.mark.parametrize("name", ["localhost", "192.168.1.5", "::1", "printer.local", "x.invalid", "4.3.2.1.in-addr.arpa",
                                  "", "com", "co.uk", "a..b", "bad name.com", "x" * 300 + ".com"])
def test_second_level_rejects_non_internet_names(name):
    assert second_level(name) is None
