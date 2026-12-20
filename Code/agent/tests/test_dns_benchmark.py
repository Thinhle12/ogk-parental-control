"""F2 acceptance: block >= 95% of a 50-domain test set, 0 false positives on 20 education domains.

Every query goes through the real DnsProxy over UDP (upstream is a local fake that answers
93.184.216.34), so the whole path is measured: normalisation, subdomain matching, rules,
built-in categories. Only public, child-safe domains are used (social networks, games,
streaming, schools): no adult content, as the assignment requires.
"""
import pytest
from dnslib import DNSRecord
from ogk_shared.policy_schema import DomainRule
from test_dnsproxy import FakeUpstream, query

from ogk_agent.service.dnsproxy import DnsConfig, DnsProxy

# The parent's policy for the benchmark: games and streaming blocked by rule (the built-in
# list blocks only social + restricted, so social needs no rule).
SOCIAL = ("facebook.com instagram.com tiktok.com twitter.com x.com snapchat.com reddit.com pinterest.com "
          "linkedin.com discord.com telegram.org zalo.me whatsapp.com messenger.com tumblr.com "
          "threads.net quora.com line.me viber.com wechat.com").split()
GAMES = ("roblox.com minecraft.net steampowered.com epicgames.com riotgames.com leagueoflegends.com "
         "garena.vn fortnite.com ea.com blizzard.com ubisoft.com supercell.com miniclip.com poki.com "
         "crazygames.com").split()
STREAMING = ("youtube.com netflix.com spotify.com zingmp3.vn twitch.tv fptplay.vn vieon.vn imdb.com "
             "soundcloud.com dailymotion.com vimeo.com disneyplus.com bilibili.com hulu.com "
             "crunchyroll.com").split()
BLOCK_SET = SOCIAL + GAMES + STREAMING

# 14 from the built-in education list, 6 that are in no list at all (must default to allow).
EDUCATION = ("wikipedia.org khanacademy.org coursera.org duolingo.com moet.gov.vn hcmus.edu.vn "
             "britannica.com nasa.gov code.org python.org mit.edu scratch.mit.edu quizlet.com "
             "olm.vn phet.colorado.edu ck12.org readworks.org mathplayground.com "
             "pbslearningmedia.org sesamestreet.org").split()

RULES = [DomainRule(domain=d, action="block", category="game" if d in GAMES else "entertainment")
         for d in GAMES + STREAMING]


def _addresses(proxy, name):
    return [str(x.rdata) for x in query(proxy.port, name).rr]


@pytest.fixture(scope="module")
def proxy():
    up = FakeUpstream()
    p = DnsProxy(lambda: DnsConfig(rules=RULES, safe_search=True), lambda: [("127.0.0.1", up.port)],
                 lambda kind, subject: None, port=0)
    p.start()
    yield p
    p.stop()
    up.close()


def test_sets_are_the_sizes_the_acceptance_criteria_name():
    assert len(BLOCK_SET) == 50 and len(set(BLOCK_SET)) == 50
    assert len(EDUCATION) == 20 and len(set(EDUCATION)) == 20
    assert not set(BLOCK_SET) & set(EDUCATION)


def test_blocks_at_least_95_percent_of_the_50_test_domains(proxy):
    missed = [d for d in BLOCK_SET if _addresses(proxy, d) != ["0.0.0.0"]]
    rate = 100 * (len(BLOCK_SET) - len(missed)) / len(BLOCK_SET)
    print(f"\nBLOCK: {len(BLOCK_SET) - len(missed)}/{len(BLOCK_SET)} blocked ({rate:.0f}%), missed: {missed}")
    assert rate >= 95


def test_blocking_covers_every_subdomain(proxy):
    missed = [n for d in BLOCK_SET for n in (f"www.{d}", f"m.{d}", f"a.b.c.{d}")
              if _addresses(proxy, n) != ["0.0.0.0"]]
    print(f"\nSUBDOMAINS: {3 * len(BLOCK_SET) - len(missed)}/{3 * len(BLOCK_SET)} blocked, missed: {missed}")
    assert missed == []


def test_no_false_positive_on_20_education_domains(proxy):
    blocked = [d for d in EDUCATION if _addresses(proxy, d) != ["93.184.216.34"]]
    print(f"\nEDUCATION: {len(EDUCATION) - len(blocked)}/{len(EDUCATION)} allowed, wrongly blocked: {blocked}")
    assert blocked == []


def test_education_subdomains_and_lookalikes_stay_allowed(proxy):
    # "notfacebook.com" must not match the facebook.com rule (suffix match is per label).
    names = [f"www.{d}" for d in EDUCATION] + ["notfacebook.com", "myyoutube.com.example.org"]
    wrong = [n for n in names if _addresses(proxy, n) != ["93.184.216.34"]]
    assert wrong == []
