"""Static domain classification (spec 4.4), DoH list and SafeSearch map.

Only public, well-known sites. No adult-content domains are listed anywhere in this project.
A name matches an entry when it equals it or is a subdomain of it.
"""
from __future__ import annotations


def _w(text: str) -> tuple[str, ...]:
    return tuple(text.split())


CATEGORY_DOMAINS: dict[str, tuple[str, ...]] = {
    "education": _w("""
        wikipedia.org khanacademy.org coursera.org edx.org duolingo.com vietjack.com olm.vn hocmai.vn
        moet.gov.vn hcmus.edu.vn hcmue.edu.vn vnu.edu.vn hust.edu.vn tdtu.edu.vn ctu.edu.vn
        britannica.com nationalgeographic.com nasa.gov code.org codecademy.com w3schools.com
        python.org ted.com quizlet.com brilliant.org wolframalpha.com geogebra.org openstax.org
        mit.edu stanford.edu harvard.edu ox.ac.uk cam.ac.uk violet.vn tuyensinh247.com
        loigiaihay.com hoc247.net vndoc.com scratch.mit.edu udemy.com futurelearn.com classdojo.com kahoot.it padlet.com
        mathway.com desmos.com ixl.com abcmouse.com starfall.com pbskids.org
        hocvalamtheobac.vn thuvienhoclieu.com tienganh123.com elsaspeak.com
        oxfordlearnersdictionaries.com dictionary.cambridge.org merriam-webster.com tracnghiem.net sachgiaokhoa.vn hoc10.vn loigiaihay.net
    """),
    "entertainment": _w("""
        youtubekids.com nickjr.com cartoonnetwork.com storylineonline.net funbrain.com
        getepic.com highlightskids.com storynory.com scholastic.com sesamestreet.org
        youtube.com netflix.com spotify.com zingmp3.vn nhaccuatui.com twitch.tv tv360.vn fptplay.vn
        vieon.vn imdb.com soundcloud.com dailymotion.com vimeo.com disneyplus.com max.com
        primevideo.com crunchyroll.com kenh14.vn 9gag.com imgur.com bilibili.com deezer.com
        pandora.com hulu.com viki.com vtv.vn vtvgo.vn mp3.zing.vn
        nghenhac.vn mojitv.com galaxyplay.vn clip.vn tvhay.org giaitri.vnexpress.net
        funimation.com plex.tv tidal.com audible.com wattpad.com truyenfull.vn
        webtoons.com mangadex.org
    """),
    "social": _w("""
        facebook.com instagram.com tiktok.com twitter.com x.com snapchat.com reddit.com
        pinterest.com linkedin.com discord.com telegram.org zalo.me whatsapp.com messenger.com
        tumblr.com threads.net weibo.com vk.com line.me viber.com wechat.com quora.com
        mastodon.social bsky.app lemon8-app.com fb.com fb.me t.me discordapp.com
        tiktokv.com tiktokcdn.com cdninstagram.com fbcdn.net facebook.net twimg.com
        zaloapp.com chat.zalo.me
    """),
    "game": _w("""
        roblox.com minecraft.net steampowered.com steamcommunity.com epicgames.com riotgames.com
        leagueoflegends.com garena.vn garena.com fortnite.com ea.com blizzard.com battle.net
        ubisoft.com playvalorant.com supercell.com clashofclans.com brawlstars.com mojang.com
        miniclip.com y8.com poki.com crazygames.com itch.io gog.com xbox.com playstation.com
        nintendo.com pubgmobile.com curseforge.com friv.com kongregate.com newgrounds.com
        addictinggames.com hoyoverse.com mihoyo.com nexon.com wargaming.net lienminh.garena.vn
        ngoisaotv.vn gamevn.com
    """),
    "restricted": _w("""
        bet365.com williamhill.com 888casino.com pokerstars.com draftkings.com fanduel.com
        betfair.com 1xbet.com unibet.com bwin.com ladbrokes.com paddypower.com betway.com
        bovada.lv partypoker.com casino.com sportingbet.com 888.com betmgm.com caesars.com
        stake.com bodog.com mrgreen.com leovegas.com coral.co.uk skybet.com betvictor.com
        tonybet.com
    """),
    "uncategorized": _w("""
        google.com microsoft.com github.com apple.com amazon.com cloudflare.com mozilla.org
        gmail.com outlook.com live.com bing.com duckduckgo.com yahoo.com vnexpress.net
        tuoitre.vn thanhnien.vn dantri.com.vn zingnews.vn baomoi.com vietnamnet.vn
        nhandan.vn laodong.vn tienphong.vn shopee.vn lazada.vn tiki.vn grab.com momo.vn
        zalopay.vn dropbox.com wordpress.com medium.com stackoverflow.com
    """),
}
# Parents relax a single site with a ``domain_rules`` allow; the policy schema is not changed.
DEFAULT_BLOCKED_CATEGORIES = frozenset({"restricted", "social"})

# Never blocked, whatever the parent's rules or groups say (design principle NT6: safety first):
# school portals (every ``edu.vn`` host, the ministry, the school-record portal) and the national
# child-protection hotline 111 / rescue 114 sites.
ALWAYS_ALLOWED_DOMAINS: frozenset[str] = frozenset(_w("""
    edu.vn moet.gov.vn vnedu.vn tongdai111.vn 114.vn
"""))

DOH_DOMAINS: tuple[str, ...] = _w("""
    dns.google dns.google.com cloudflare-dns.com one.one.one.one dns.quad9.net doh.opendns.com
    dns.nextdns.io doh.cleanbrowsing.org dns.adguard.com dns.adguard-dns.com doh.dns.sb
    doh.mullvad.net dns.twnic.tw doh.libredns.gr doh.pub dns.alidns.com
""")

_GOOGLE_TLDS = ("com", "com.vn", "vn", "co.uk", "fr", "de", "jp", "co.jp", "co.in", "ca", "com.au",
                "com.br", "ru", "es", "it", "com.sg", "co.kr", "com.hk", "com.tw")

SAFESEARCH_CNAME: dict[str, str] = {}
for _t in _GOOGLE_TLDS:
    SAFESEARCH_CNAME[f"google.{_t}"] = "forcesafesearch.google.com"
    SAFESEARCH_CNAME[f"www.google.{_t}"] = "forcesafesearch.google.com"
for _n in ("www.bing.com", "bing.com"):
    SAFESEARCH_CNAME[_n] = "strict.bing.com"
for _n in ("www.youtube.com", "m.youtube.com", "youtubei.googleapis.com", "youtube.googleapis.com",
           "www.youtube-nocookie.com"):
    SAFESEARCH_CNAME[_n] = "restrict.youtube.com"
for _n in ("duckduckgo.com", "www.duckduckgo.com"):
    SAFESEARCH_CNAME[_n] = "safe.duckduckgo.com"
