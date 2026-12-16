#!/usr/bin/env python3
"""검색에 잡히는 개별 페이지를 만든다.

videos.js, briefs.js, stocks.js, notes.js 를 읽어서
  brief/<날짜>/index.html       일간 브리핑
  week/<월요일날짜>/index.html   주간 브리핑
  stock/<종목>/index.html       종목 종합
  brief/, week/, stock/          모아보기
  sitemap.xml
를 만든다. 디자인은 index.html 의 스타일을 그대로 가져다 써서 메인 화면과 똑같이 보인다.
제미나이를 쓰지 않아서 한도나 비용이 들지 않는다. 한 번 만든 페이지는 지우지 않는다.
사용법: python scripts/pages.py
"""
import datetime
import html
import hashlib
import json
import os
import re
from pathlib import Path
import sys
from urllib.parse import quote

try:  # 종목 별칭(하이닉스 -> SK하이닉스)은 summarize.py에 있는 표를 같이 쓴다
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from summarize import canon_stock
except Exception:
    def canon_stock(n):
        return (n or "").strip()

ROOT = Path(__file__).resolve().parent.parent
SITE = os.environ.get("SITE_URL", "https://marketraven.kr").rstrip("/")
BASE = "/" + SITE.split("://", 1)[1].split("/", 1)[1].strip("/") + "/" if SITE.count("/") > 2 else "/"
SITE_NAME = os.environ.get("SITE_NAME", "Market Raven")
GA_ID = os.environ.get("GA_ID", "G-RNKNJWH6EC")  # 방문 통계 (Google 애널리틱스 측정 ID, 공개해도 되는 값)
TAGLINE = "경제 유튜브, 대신 보고 핵심만 전한다"
CONTACT = os.environ.get("CONTACT_EMAIL", "gomajjy0@gmail.com")
MANIFEST = ROOT / "pages.json"
KST = datetime.timezone(datetime.timedelta(hours=9))
WD = "월화수목금토일"


# ---------- 데이터 읽기 ----------
def read_const(path, name, default):
    try:
        t = Path(path).read_text(encoding="utf-8")
    except Exception:
        return default
    i = t.find(f"const {name}=")
    if i < 0:
        return default
    try:
        return json.JSONDecoder().raw_decode(t[i + len(f"const {name}="):].lstrip())[0]
    except Exception:
        return default


def vid_of(url):
    m = re.search(r"(?:v=|youtu\.be/)([A-Za-z0-9_-]{11})", url or "")
    return m.group(1) if m else None


def norm(n):
    return re.sub(r"[\s·・\-_.()（）]", "", canon_stock(n)).upper()


def slug(name):
    s = re.sub(r"[^0-9A-Za-z가-힣]+", "-", name or "").strip("-")
    return s or "stock"


def secs(t):
    n = 0
    for p in (t or "").split(":"):
        if not p.isdigit():
            return 0
        n = n * 60 + int(p)
    return n


e = lambda s: html.escape(str(s if s is not None else ""), quote=True)


def kdate(d):
    try:
        x = datetime.date.fromisoformat(d)
        return f"{x.year}.{x.month:02d}.{x.day:02d} ({WD[x.weekday()]})"
    except Exception:
        return d or ""


def is_weekend(d):
    try:
        return datetime.date.fromisoformat(d).weekday() >= 5
    except Exception:
        return False


def blabel(d):
    """토·일 브리핑은 '주말 브리핑', 평일은 '시장 브리핑'"""
    return "주말 브리핑" if is_weekend(d) else "시장 브리핑"


def mdk(d):
    """2026-11-22 → '11월 22일'"""
    try:
        x = datetime.date.fromisoformat(d)
        return f"{x.month}월 {x.day}일"
    except Exception:
        return d or ""


def wkk(d):
    """주의 월요일 → '11월 넷째 주' (그 달의 몇 번째 월요일인지)"""
    try:
        x = datetime.date.fromisoformat(d)
        return f"{x.month}월 {['첫째', '둘째', '셋째', '넷째', '다섯째'][min((x.day - 1) // 7, 4)]} 주"
    except Exception:
        return d or ""


def sdate(d):
    return (d or "")[5:].replace("-", ".")


def url(path):
    return SITE + "/" + path.lstrip("/")


def href(path):
    return BASE + path.lstrip("/")


def video_ld(v, vid):
    """검색엔진용 영상 정보(VideoObject): 원본 유튜브 영상을 가리킨다"""
    d = v.get("date") or ""
    data = {"@context": "https://schema.org", "@type": "VideoObject", "name": (v.get("title") or "")[:200],
            "description": v.get("conclusion") or v.get("title") or "",
            "thumbnailUrl": [f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"],
            "embedUrl": f"https://www.youtube.com/embed/{vid}", "url": f"https://www.youtube.com/watch?v={vid}",
            "inLanguage": "ko"}
    curl = channel_url(v.get("channel"))
    if curl:  # 채널 주소를 알 때만 author를 넣는다 (주소 없이 넣으면 서치콘솔이 'url 누락' 경고를 보낸다)
        data["author"] = {"@type": "Organization", "name": v.get("channel") or "", "url": curl}
    if re.match(r"\d{4}-\d{2}-\d{2}$", d):
        data["uploadDate"] = (v.get("ts") + ":00+09:00") if re.match(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$", v.get("ts") or "") else d + "T00:00:00+09:00"
    dur = int(v.get("dur") or 0)
    if dur > 0:  # 영상 길이 (구글 권장 항목)
        data["duration"] = f"PT{dur // 3600}H{dur % 3600 // 60}M{dur % 60}S"
    # 주요 장면(Clip): 요약 항목마다 붙은 시각을 구간으로 알린다. 검색 결과에 '04:58 규모 착시 현상' 같은 구간 링크가 붙을 수 있다
    pts = []
    for pt in v.get("parts") or []:
        its = [it for it in pt.get("items") or [] if len(it) > 1 and secs(it[0])]
        if its:
            pts.append((secs(its[0][0]), pt.get("t") or ""))
    pts = sorted({s: n for s, n in pts if n}.items())
    if len(pts) >= 2:
        clips = []
        for i, (s, n) in enumerate(pts):
            end = pts[i + 1][0] if i + 1 < len(pts) else (dur if dur > s else s + 120)
            if end > s:
                clips.append({"@type": "Clip", "name": n[:100], "startOffset": s, "endOffset": end,
                              "url": f"https://www.youtube.com/watch?v={vid}&t={s}s"})
        if len(clips) >= 2:
            data["hasPart"] = clips
    return data


_CH_URLS = None


def channel_url(name):
    """channels.json에서 채널 유튜브 주소를 찾는다 (이름이 조금 달라도 앞부분이 같으면 같은 채널로 본다)"""
    global _CH_URLS
    if _CH_URLS is None:
        _CH_URLS = {}
        try:
            for c in json.loads((ROOT / "channels.json").read_text(encoding="utf-8")):
                h, i = (c.get("handle") or "").strip(), (c.get("id") or "").strip()
                u = f"https://www.youtube.com/{h}" if h.startswith("@") else (f"https://www.youtube.com/channel/{i}" if i else "")
                if c.get("name") and u:
                    _CH_URLS[c["name"].replace(" ", "").lower()] = u
        except Exception:
            pass
    k = (name or "").replace(" ", "").lower()
    if not k:
        return ""
    return _CH_URLS.get(k) or next((u for n, u in _CH_URLS.items() if k.startswith(n) or n.startswith(k)), "")


def short_title(t):
    """탭·검색 결과용 짧은 제목: 앞뒤의 [말머리]·#번호와 | 뒤 출연자 표기를 뺀다"""
    s = (t or "").strip()
    s = re.sub(r"^(\s*[\[【][^\]】]{0,20}[\]】]\s*)+", "", s)
    s = re.split(r"[|ㅣ｜]", s)[0]
    s = re.sub(r"(\s*([\[【][^\]】]{0,20}[\]】]|#\d+))+\s*$", "", s).strip(" -·")
    if len(s) < 6:
        s = (t or "").strip()
    return re.sub(r"\s+", " ", s)


def desc_of(*parts, n=150):
    t = re.sub(r"\s+", " ", " ".join(x for x in parts if x)).strip()
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


# ---------- 디자인: 메인 화면(index.html)의 스타일을 그대로 쓴다 ----------
_CSS_V = None


def css_ver():
    """모든 하위 페이지가 같이 쓰는 site.css를 만들고, 내용이 바뀔 때만 바뀌는 버전 번호를 돌려준다 (브라우저가 한 번 받아 두고 계속 쓴다)."""
    global _CSS_V
    if _CSS_V is None:
        css = main_css() + EXTRA_CSS
        _CSS_V = hashlib.md5(css.encode("utf-8")).hexdigest()[:8]
        p = ROOT / "site.css"
        if not p.exists() or p.read_text(encoding="utf-8") != css:
            p.write_text(css, encoding="utf-8")
    return _CSS_V


def main_css():
    try:
        t = (ROOT / "index.html").read_text(encoding="utf-8")
        return re.search(r"<style>(.*?)</style>", t, re.S).group(1)
    except Exception:
        return ""


EXTRA_CSS = """
/* 맨 위로 버튼: 한 화면 넘게 내려가면 오른쪽 아래에 뜬다 */
.totop{position:fixed;right:18px;bottom:calc(18px + env(safe-area-inset-bottom));z-index:40;width:44px;height:44px;border-radius:99px;border:1px solid var(--line);background:var(--card);color:var(--accent);box-shadow:0 6px 18px rgba(0,0,0,.14);display:flex;align-items:center;justify-content:center;cursor:pointer;opacity:0;transform:translateY(8px);pointer-events:none;transition:opacity .2s,transform .2s}.totop.on{opacity:1;transform:none;pointer-events:auto}.totop:hover{border-color:var(--accent)}body:has(.pop.sheet) .totop{display:none}
.nf p{color:var(--sub)}.nfl{display:flex;flex-wrap:wrap;gap:8px;margin-top:14px}.nfl a{border:1px solid var(--line);background:var(--card);border-radius:99px;padding:6px 14px;text-decoration:none;color:var(--ink);font-weight:600}
.pstk p .tone{margin-right:2px;vertical-align:1px}
.logo{font-size:2rem;font-weight:800;letter-spacing:-.03em;margin:0 0 16px;color:var(--ink)}
@media(max-width:640px){.logo{font-size:1.55rem}}
.nav a{border:0;background:none;padding:10px 16px;font-weight:700;color:var(--sub);text-decoration:none;border-bottom:3px solid transparent;margin-bottom:-1px;flex:none}
.nav{display:flex;gap:4px}
.nav a.on{color:var(--ink);border-bottom-color:var(--accent)}
.foot a{color:var(--accent);text-decoration:none;font-weight:600}
.brief h1{font-size:1.5rem;line-height:1.4;font-weight:800;letter-spacing:-.02em;margin:14px 0 10px}
.bdates a,.bhead .link{border:1px solid var(--line);background:none;color:var(--sub);border-radius:99px;padding:3px 11px;font-size:.8rem;text-decoration:none}
.bdates a:hover{color:var(--accent);border-color:var(--accent)}
a.vc{color:inherit;text-decoration:none}
.vgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(380px,100%),1fr));gap:10px}
.chips a{display:inline-block;background:var(--chip);border-radius:99px;padding:3px 12px;margin:0 6px 6px 0;font-size:.88rem;text-decoration:none;color:var(--ink)}
.plist .tone{margin-left:6px;vertical-align:2px}
.bli{display:flex!important;gap:18px;align-items:center}
.bld{flex:none;width:76px;display:flex;flex-direction:column}
.bld b{font-size:1.45rem!important;font-weight:800!important;letter-spacing:-.03em;line-height:1.1;color:var(--ink)}
.bld.wk b{font-size:1.15rem!important}
.bld small{margin-top:2px!important}
.vpage .bhead>b{font-size:1.15rem}
.vtop{display:grid;grid-template-columns:300px minmax(0,1fr);grid-template-rows:auto auto 1fr;grid-template-areas:"hero meta" "hero title" "hero btn";gap:6px 20px;align-items:start;margin:14px 0 18px}
.vhero{grid-area:hero;display:block;position:relative;border-radius:12px;overflow:hidden;aspect-ratio:16/9;background:linear-gradient(135deg,#dbe3f4,#b9c6e6)}
.vhero img{width:100%;height:100%;object-fit:cover;display:block}
.vhero iframe{width:100%;height:100%;border:0;display:block}
.vhero i{position:absolute;inset:0;margin:auto;width:44px;height:31px;border-radius:9px;background:rgba(0,0,0,.7);color:#fff;font-style:normal;display:flex;align-items:center;justify-content:center;font-size:.85rem}
.vmeta{grid-area:meta;display:flex;flex-wrap:wrap;align-items:center;gap:2px 8px;font-size:.85rem;color:var(--sub)}
.vmeta b{color:var(--accent)}
.vshr{all:unset;cursor:pointer;color:var(--sub);font-size:.8rem;border:1px solid var(--line);border-radius:99px;padding:1px 10px}.vshr:hover{color:var(--accent);border-color:var(--accent)}
.vshr{margin-left:auto}.vmeta a+.vshr{margin-left:6px}
#shtoast{position:fixed;left:50%;bottom:24px;transform:translate(-50%,20px);background:#14181f;color:#fff;font-size:.88rem;padding:10px 16px;border-radius:10px;opacity:0;pointer-events:none;transition:.2s;max-width:90vw;word-break:break-all;z-index:99}
#shtoast.on{opacity:1;transform:translate(-50%,0);pointer-events:auto}
button.link.shr{font:inherit;cursor:pointer}
.vmeta a{margin-left:auto;color:var(--sub);text-decoration:none;font-size:.8rem}
.vmeta a:hover{color:var(--accent)}
.brief .vh1{grid-area:title;font-size:1.1rem;line-height:1.5;margin:0;font-weight:800;letter-spacing:-.01em}
.vyt{grid-area:btn;align-self:end;justify-self:start;border:1px solid var(--line);color:var(--sub);font-weight:600;font-size:.76rem;padding:3px 10px;border-radius:99px;text-decoration:none;white-space:nowrap}
.vyt:hover{border-color:var(--accent);color:var(--accent)}
.vpage .digest p{font-size:1.08rem;line-height:1.65}
.vpage{padding-top:20px}
@media(max-width:640px){.vpage{padding-top:16px}
 .vtop{grid-template-columns:62% minmax(0,1fr);grid-template-rows:auto auto auto;grid-template-areas:"meta meta" "title title" "hero btn";gap:6px 10px;margin-top:0}
 .vhero{margin-top:6px}.brief .vh1{font-size:1.02rem}.vpage .digest p{font-size:1.02rem}
 .vyt{font-size:.7rem;padding:2px 8px}.vyl{display:none}}
.vpage .digest .md{color:#fff;font-size:.72rem;font-weight:700;padding:0 8px;border-radius:99px;line-height:1.7}
.vpage .bsec h2.bt,.vpage h2.bt{margin:22px 0 6px}
.vrow{display:flex;gap:12px;align-items:baseline;margin:0;padding:9px 0;border-top:1px solid var(--line);line-height:1.65}
.vrow>span:not(.rt){flex:1;min-width:0}
.vrow .rt{flex:none}
.vrow .tm{text-decoration:none}
/* 모바일: 시간 버튼이 칸을 차지하지 않고 글 끝에 붙는다(자리가 없으면 다음 줄로) */
@media(max-width:600px){.vrow{display:block}.vrow .vsn{display:block;min-width:0;margin-bottom:1px}
 .vrow .rt{display:inline-flex;float:none;margin:0 0 0 6px;vertical-align:1px}}
.vsn{flex:none;min-width:88px}.vsn a{color:inherit}
/* 영상 요약 항목 머리기호 (팝업과 같은 모양) */
.vrow.vpt{display:flow-root;position:relative;padding-left:14px}
.vrow.vpt>span:first-child{display:inline}
.vrow.vpt .rt{float:right;display:inline-flex;margin:2px 0 0 10px}
.vrow.vpt::before{content:"";display:inline-block;width:5px;height:5px;border-radius:50%;background:var(--accent);margin:0 9px 0 -12px;vertical-align:.28em}
.vrow.vnum>span.vsn{flex:none;width:170px}.vnum .vsn{display:flex;flex-direction:column;line-height:1.45}.vnum .vsn b{font-weight:700}.vnum .vsn small{font-size:.92rem;color:var(--ink)}
@media(max-width:600px){.vnum .vsn{width:auto;flex-direction:row;flex-wrap:wrap;gap:0 8px;align-items:baseline}}
.vlab{color:var(--sub);font-size:.78rem}
.vnote{color:var(--sub);font-size:.8rem;margin:6px 0 0}
.vtags{display:flex;flex-wrap:wrap;gap:6px;margin:20px 0 4px}
.vkw{background:var(--chip);color:var(--sub);border-radius:99px;padding:3px 11px;font-size:.84rem;text-decoration:none}
.vkw:hover{color:var(--accent)}
.strend{display:flex;align-items:flex-end;gap:4px;height:64px;padding:4px 0}
.strend span{flex:1;background:var(--accent);border-radius:4px 4px 0 0;opacity:.85}
.strend span.z{background:var(--line);opacity:1}
.strl{display:flex;justify-content:space-between;color:var(--sub);font-size:.74rem}
.sgd{margin:14px 0 2px;font-size:.8rem;font-weight:700;color:var(--sub)}
.slist .more{display:none}.slist.open .more{display:block}
.sgb{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));column-gap:28px;align-items:start;margin-bottom:6px}
.sgb .sgd{grid-column:1/-1;display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin:16px 0 4px;color:var(--ink)}.sgb .sgd b{font-size:.9rem}
.slist.open .sgb.more{display:grid}.sgb .srow.gm{display:none}.sgb.gopen .srow.gm{display:block}
.gmore{grid-column:1/-1;justify-self:start;margin:6px 0 4px;border:0;background:none;color:var(--accent);font:inherit;font-size:.84rem;font-weight:700;cursor:pointer;padding:0}
.tbar{display:inline-flex;width:90px;height:8px;border-radius:99px;overflow:hidden;background:var(--line)}.tbar i{display:block;height:100%}
.tcnt{font-size:.76rem;display:inline-flex;gap:8px}.tcnt b{font-weight:700}
.sh1 .tper{font-size:.78rem;font-weight:500;color:var(--sub);margin-left:6px;vertical-align:5px}
.md.mpanel{background:var(--chip);color:var(--sub)}
.prc .pall{display:block;font-size:.74rem;font-weight:500;color:var(--sub);margin-bottom:2px}
.evban{display:flex;align-items:center;gap:10px;padding:12px 16px;border:1px solid var(--line);border-left:4px solid var(--hot);border-radius:14px;background:var(--card);color:var(--ink);text-decoration:none;margin:12px 0 0;word-break:keep-all}
.evban b{flex:1;font-size:.93rem;line-height:1.4}.evban small{color:var(--sub);flex:none;font-size:.8rem}.evban .evd{margin:0;flex:none}
.evd.evh1{margin:0 8px 0 0;vertical-align:4px;font-size:.78rem}
.evd{margin-left:auto;background:var(--hot);color:#fff;border-radius:99px;padding:1px 10px;font-weight:700;font-size:.8rem}
.evg{border:1px solid var(--line);border-radius:14px;padding:12px 14px;margin:10px 0;background:var(--card)}
.evh{display:flex;justify-content:space-between;align-items:baseline}.evh b{font-size:1rem}.evh span{font-weight:700;color:var(--accent)}
.evbar{height:8px;border-radius:99px;background:var(--chip);margin:8px 0}.evbar i{display:block;height:100%;border-radius:99px;background:var(--accent)}
.evg.im .evbar i{background:var(--hot)}
.evg p{margin:4px 0 6px;font-size:.92rem;line-height:1.5}
.thbody{margin:0 0 4px;padding-bottom:14px;border-bottom:1px solid var(--line);line-height:1.75;font-size:.98rem}.thbody p{margin:0}.thbody+.thr{border-top:0}
.sshift{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin:0 0 14px}.sshift>div{background:var(--chip);border-radius:10px;padding:10px 12px;display:flex;flex-direction:column;gap:2px}
.sshift small{font-size:.75rem;color:var(--sub)}.sshift b{font-size:1.1rem}.sshift span{font-size:.85rem;color:var(--sub)}.sshift .wide{grid-column:1/-1}.sshift .wide span{color:var(--ink)}
.srow .sdt{color:var(--sub);font-size:.78rem;margin-right:4px}.sall{display:block;text-align:right;margin-top:10px;font-size:.88rem;font-weight:600}
.evr{list-style:none;margin:8px 0 4px;padding:0;border-top:1px dashed var(--line)}
.evr li{padding:8px 0;border-bottom:1px dashed var(--line);font-size:.9rem;line-height:1.55}
.evr li>span:first-child{display:block;position:relative;padding-left:14px}
.evr li>span:first-child::before{content:"";position:absolute;left:2px;top:.62em;width:5px;height:5px;border-radius:50%;background:var(--accent)}
.evg.im .evr li>span:first-child::before{background:var(--hot)}
.evrw{display:flex;flex-wrap:wrap;gap:6px;align-items:center;justify-content:flex-end;margin-top:4px}.evrw .hv{font-size:.72rem}.evrw .tm{font-size:.72rem}
.evg p.evrest{margin:6px 0 0;font-size:.8rem;color:var(--sub)}
.evw{display:flex;flex-wrap:wrap;gap:4px}.evw small{color:var(--sub);align-self:center}
.evwl{margin:6px 0;padding-left:20px;line-height:1.7}
.evq small .hv{background:none;border:0;padding:0;font-weight:400;font-size:.78rem;color:var(--sub);text-decoration:underline;text-decoration-color:var(--line);text-underline-offset:3px}
.evq small .tm{margin-left:6px;color:var(--sub);font-size:.76rem}
.evqs .evq{padding:10px 0;border-bottom:1px dashed var(--line)}.evq p{margin:0;font-size:.92rem;line-height:1.5}.evq small{color:var(--sub);font-size:.78rem}
.strend .evday{outline:2px solid var(--hot)}
details.evold{margin:14px 0}details.evold summary{cursor:pointer;color:var(--accent);font-weight:600}
.dvl{display:flex;align-items:baseline;gap:6px;margin:0 0 6px;align-self:flex-start}
.wrap .thc .dis .dv{border:1.5px solid var(--hot);border-radius:12px;padding:12px 14px;background:none}
.dvl b{font-size:.9rem;font-weight:700;color:var(--ink)}.dvl small{color:var(--sub);font-size:.78rem}
.thh b{font-size:1.08rem;font-weight:800;color:var(--ink)}
.thr.thrd{display:block}.thq{display:flex;align-items:baseline;gap:8px;flex-wrap:wrap;margin:0 0 10px}
.thq .dq{display:inline;margin:0;font-size:.86rem;font-weight:500;color:var(--sub)}
.thq .thl{flex:none}
.why{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.why>div{border:1px solid var(--line);border-radius:14px;padding:12px 14px;background:var(--card)}
.why h3{margin:0 0 6px;font-size:.92rem}.why .wu h3{color:#1d8a55}.why .wd h3{color:#c0364b}
.why p{margin:0;padding:8px 0;font-size:.9rem;line-height:1.5}.why p+p{border-top:1px dashed var(--line)}
.why p small{display:block;color:var(--sub);font-size:.76rem;margin-top:3px}
.why small .hv{background:none;border:0;padding:0;font-weight:400;font-size:.76rem;color:var(--sub);text-decoration:underline;text-decoration-color:var(--line);text-underline-offset:3px}
.why small .hv:hover{color:var(--ink);text-decoration-color:currentColor}
.why small .hv+.hv::before{content:"·";margin:0 5px;display:inline-block;color:var(--sub)}
.why .wn{color:var(--sub);font-size:.85rem;padding:8px 0}
.enote .eby{display:block;margin-top:4px;font-size:.76rem;color:var(--sub)}.enote .eby a{color:inherit}
.why.one{grid-template-columns:1fr}.why.one h3{color:var(--head);font-size:1rem;margin-bottom:4px}.why p>.rel{float:right;margin:2px 0 0 10px}.why.sis{margin-top:14px}.why.one p>b:first-child{display:block}.why b a{color:inherit;text-decoration:underline;text-decoration-color:var(--line);text-underline-offset:3px}.why h3 small{font-weight:400;color:var(--sub);font-size:.76rem;margin-left:6px}
.why .mrow{font-size:.9rem;line-height:1.5}.why .mrow b{display:block}
.why small a{color:var(--sub);text-decoration:underline;text-decoration-color:var(--line);text-underline-offset:3px}
.relm{display:block;width:100%;margin:6px 0 2px;padding:9px;border:1px solid var(--line);border-radius:10px;background:none;color:var(--sub);font-size:.85rem;font-weight:600;cursor:pointer}
@media (max-width:720px){.why{grid-template-columns:1fr}}
.s긍정{background:#2f9e6b}.s중립{background:#9aa1ad}.s부정{background:#d9485f}.s{background:var(--line)}
.tcnt b.s긍정{background:none;color:#1d8a55}.tcnt b.s중립{background:none;color:var(--sub)}.tcnt b.s부정{background:none;color:#c0364b}
.srow .st{display:inline-block;width:8px;height:8px;border-radius:50%;margin:0 8px 1px 0;vertical-align:middle}
.strend.stk span{display:flex;flex-direction:column-reverse;overflow:hidden;background:none}.strend.stk span i{display:block;width:100%}
.strend.stk span.z{background:var(--line)}
.slg{display:flex;gap:14px;align-items:center;font-size:.78rem;color:var(--sub);margin-top:8px}.slg span{display:inline-flex;align-items:center;gap:5px}
.slg i{width:10px;height:10px;border-radius:3px;display:inline-block}.slg small{margin-left:auto}
.pstk{border:0;text-align:left;font:inherit;color:inherit;cursor:pointer}.pstk:hover{outline:1px solid var(--accent)}
.pchipw{display:flex;flex-wrap:wrap;gap:8px}.pchip{border:1px solid var(--line);background:var(--card);border-radius:99px;padding:5px 12px;font:inherit;font-size:.86rem;cursor:pointer;color:var(--ink)}
.pchip[aria-expanded=true],.pstk[aria-expanded=true]{outline:2px solid var(--accent)}
.psay{border:1px solid var(--accent);border-radius:12px;padding:6px 16px 12px;background:var(--card);margin:0 0 12px}
.psay ul{list-style:none;margin:0;padding:0}.psay li{display:flex;gap:10px;padding:10px 0;border-bottom:1px dashed var(--line)}
.psay li .st{flex:none;width:9px;height:9px;border-radius:50%;margin-top:8px}.psay li p{margin:0;line-height:1.6}.psay li small{color:var(--sub);font-size:.78rem}
.psay .link{display:inline-block;margin-top:10px;font-size:.86rem}
@media (max-width:760px){.sgb{grid-template-columns:1fr}.tcnt{display:none}}
.smore{margin:12px 0 0;border:1px solid var(--line);background:var(--card);color:var(--sub);border-radius:99px;padding:6px 14px;font:inherit;font-size:.84rem;cursor:pointer}
.smore:hover{color:var(--accent)}
.infodoc h2.bt{margin:26px 0 8px}.infodoc p,.infodoc li{line-height:1.75}
#themes,#agree,#disagree{scroll-margin-top:12px}
.dis .dv .hv{align-self:flex-end}
.dis .dv{justify-content:flex-start}
.dvi{display:flex;flex-direction:column;gap:8px;flex:1}.dvi>span{flex:1}
.dvi+.dvi{border-top:1px dashed var(--line);padding-top:10px;margin-top:2px}
.dvi .hv,.dvi .dvc{align-self:flex-end}
.brief .tcard>p{display:block;-webkit-line-clamp:unset;overflow:visible;cursor:default}
.pop:not(.wide):not(.sheet) .vc{grid-template-columns:210px auto minmax(0,1fr)}
.pop.sheet{position:fixed;left:0;right:0;bottom:0;top:auto;width:auto;border-radius:20px 20px 0 0;padding:10px 12px calc(14px + env(safe-area-inset-bottom));max-height:60vh;box-shadow:0 -12px 40px rgba(0,0,0,.28)}
.pop.sheet::before{content:"";display:block;width:42px;height:5px;border-radius:9px;background:var(--line);margin:0 auto 10px}
.pop.sheet .vc{grid-template-columns:120px auto minmax(0,1fr);padding:6px 4px}

.pop.sheet.drag{transition:none}.pop.sheet.back{transition:transform .2s}
.psb{display:flex;gap:8px;margin-top:14px}.psb a{flex:1;text-align:center;padding:12px 0;border-radius:12px;font-weight:800;text-decoration:none}
.psb .go{background:var(--accent);color:#fff}.psb .go2{background:var(--chip);color:var(--ink)}.psb small{font-weight:600;color:var(--sub);margin-left:4px}.psb a{white-space:nowrap;font-size:.95rem}
a.tm[hidden]{display:none!important}
.pop:not(.sheet) .psb{margin:6px 8px 4px}.pop:not(.sheet) .psb a{padding:9px 0;font-size:.88rem}
.nwh{font-size:.95rem;margin:4px 0 10px;color:var(--ink)}
.nws{list-style:none;margin:0 0 18px;padding:0}.nws li{display:flex;gap:14px;align-items:baseline;padding:9px 0;border-bottom:1px solid var(--line)}
.nws li b{flex:none;width:96px;font-size:.9rem;color:var(--head)}.nws li span{flex:1}.nws li small{flex:none;font-size:.72rem;color:var(--sub);background:var(--chip);border-radius:99px;padding:1px 8px}
.nwg{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.nwv{border:1px solid var(--line);border-radius:12px;padding:12px 14px}
.nwv b{display:block;margin-bottom:4px}.nwv p{margin:0;font-size:.92rem;line-height:1.6;color:var(--sub);word-break:keep-all}
@media (max-width:700px){.nwg{grid-template-columns:1fr}.nws li b{width:84px}}
.pview{display:flex;gap:12px;align-items:stretch}.pva{align-self:center;font-weight:900;color:var(--sub);font-size:1.2rem}
.pvb{flex:1;border:1px solid var(--line);border-radius:14px;padding:14px 16px;background:var(--card)}.pvb.new{border-color:var(--accent)}
.pvh{display:flex;align-items:center;gap:8px;margin-bottom:8px;flex-wrap:wrap}.pvh b{font-size:.95rem}.pvh small{color:var(--sub);font-size:.78rem;margin-left:auto}
.pvh .md{color:#fff;font-size:.72rem;font-weight:700;padding:0 8px;border-radius:99px;line-height:1.7}
.pvb p{margin:0;line-height:1.65;word-break:keep-all}.pvc{margin:12px 0 0;font-weight:700;color:var(--head)}.pvc::before{content:"▸ ";color:var(--hot)}
.pstks{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin-bottom:12px}
.pstk{background:var(--chip);border-radius:12px;padding:12px 14px;display:flex;flex-direction:column;gap:6px}
.pskh{display:flex;align-items:baseline;gap:8px}.pskh a,.pskh span{color:var(--ink)}.pskh small{color:var(--sub);font-size:.76rem}
.pstk p{margin:0;font-size:.9rem;line-height:1.55;word-break:keep-all}.psd{color:var(--sub);font-size:.74rem;margin-top:auto}
@media (max-width:700px){.pview{flex-direction:column}.pva{transform:rotate(90deg)}.pstks{grid-template-columns:1fr}}
.btm{font-size:.8rem;font-weight:500;color:var(--sub);margin-left:4px}
.thc{border:1px solid var(--line);border-radius:14px;padding:14px 18px 6px;margin-bottom:12px;background:var(--card)}
.thh{display:flex;justify-content:space-between;align-items:center;gap:10px;margin-bottom:6px}.thh b{font-size:1.14rem;font-weight:800;letter-spacing:-.01em}
.thb{font-size:.94rem}
.thr{display:flex;gap:14px;align-items:flex-start;padding:12px 0}.thr+.thr{border-top:1px dashed var(--line)}
.thl{flex:none;width:auto;text-align:center;font-size:.76rem;font-weight:800;border-radius:8px;padding:3px 10px;margin-top:2px}  /* 모인 의견·갈린 의견 꼬리표 크기를 같게 */
.thl.ag{color:#15734a;background:#e7f5ee}.thl.dg{color:#c4563b;background:#fdeee9}
.thb{flex:1;min-width:0;line-height:1.6;word-break:keep-all}.thag{display:flex;gap:10px;align-items:flex-start;justify-content:space-between}
.thb .dis{margin:0}.thb .dis .dq{display:block;font-size:.98rem;font-weight:700;color:var(--ink);margin:1px 0 10px;line-height:1.6}
.bh1,.dhl{text-wrap:balance;word-break:keep-all}
@media (prefers-color-scheme:dark){.thl.ag{color:#4cc38a;background:rgba(76,195,138,.12)}.thl.dg{color:var(--hot);background:rgba(242,154,130,.12)}}
@media (max-width:700px){.thag{flex-direction:column;gap:6px}.thag .rel{align-self:flex-end}.thr{flex-direction:column;gap:6px}.thr>.thb{align-self:stretch}.thl{width:auto;padding:2px 10px}.thc{padding:12px 14px 4px}}
.tcard.flash{outline:2px solid var(--accent);outline-offset:2px;transition:outline-color .4s}
.blt{min-width:0}
.bli:hover .bld b{color:var(--accent)}
@media(max-width:600px){.bli{gap:12px}.bld{width:62px}.bld b{font-size:1.2rem!important}.bld.wk b{font-size:1rem!important}}
.srow .tm{text-decoration:none}
/* 브리핑 머리: 흰 박스 밖에 페이지 제목처럼 */
.bpre{margin:4px 0 14px}
.bpt{display:flex;flex-wrap:wrap;align-items:baseline;gap:2px 10px}
.bpt b{color:var(--accent);font-weight:800;font-size:1.15rem}
.bpt span{color:var(--sub);font-size:.88rem}
.bpl{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px;margin-top:10px}
.bpl .bdates{margin-left:0;display:flex;gap:6px;flex-wrap:wrap}
.bpl .bdates a.on{background:var(--accent);border-color:var(--accent);color:#fff}
.bpl .bdates a.oth{border-style:dashed}
.bpl .bact{display:flex;gap:6px;flex-wrap:wrap;margin-left:auto}
.bpl .link{border:1px solid var(--line);background:var(--card);color:var(--sub);border-radius:99px;padding:3px 11px;font-size:.8rem;text-decoration:none;cursor:pointer}
.bpl .link:hover{color:var(--accent);border-color:var(--accent)}
.brief h1.bh1{margin-top:0}
/* 종합한 영상: 홈의 영상 카드와 같은 모양 */
a.card{color:inherit;text-decoration:none}
.brief .bvgrid .card h2{margin:0;font-size:.85rem;line-height:1.45;letter-spacing:0;-webkit-line-clamp:2}
.bvgrid{grid-template-columns:repeat(auto-fill,minmax(min(210px,100%),1fr))}
@media(min-width:601px){.bvgrid .card p{font-size:.95rem;-webkit-line-clamp:3}.brief .bvgrid .card h2{font-size:.85rem}.bvgrid .card .body{gap:6px}}
@media(min-width:601px){.bvgrid .card{border:0;border-radius:0;background:none}.bvgrid .card .thumb{border-radius:10px}.bvgrid .card .body{padding:10px 2px 0}.bvgrid .card:hover p{color:var(--accent)}}
.bpl .bact .link{font:inherit;font-size:.8rem;line-height:1.5}
.bpl .bact .bsh,.bpl .bact .btg{display:inline-flex;align-items:center;gap:5px;font-weight:700;color:#fff;padding:5px 13px}
.bpl .bact .bsh{background:var(--accent);border-color:var(--accent)}
.bpl .bact .btg{background:#1774a8;border-color:#1774a8}
.bpl .bact .bsh:hover,.bpl .bact .btg:hover{color:#fff;filter:brightness(1.08)}
@media(max-width:600px){.bpl .bact{margin-left:0}.bpt b{font-size:1.05rem}
 .tcard{display:block}.tcard>p{margin-bottom:6px}.tcard>.rel{display:block;margin:0 0 0 auto}}
/* 종목 탭: 숫자·지표 탭과 같은 모양 */
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.sother a{padding:12px 16px}
/* 영상 페이지: 버튼 줄, 같은 날 다른 채널, 이어서 볼 영상 */
.vbtns{grid-area:btn;align-self:end;display:flex;gap:8px}.vshr2{display:none}
.vbtns .vyt{grid-area:auto;justify-self:stretch;align-self:auto}
.sdc{display:flex;flex-direction:column;gap:8px;margin:6px 0 14px}.vpage .dq{display:block;margin-top:4px}
.sdc .dv{display:flex;flex-direction:column;gap:8px;background:none;border:1.5px solid var(--hot);padding:12px 14px;border-radius:12px;font-size:.95rem;line-height:1.6}
.sdc .dv>.hv,.sdc .dv>.rel{align-self:flex-end}
.sdc .dv.agv{border-color:#2f9e6b}
.vpage .vnote a{color:var(--sub)}
@media(min-width:601px){.rvgrid{grid-template-columns:repeat(3,minmax(0,1fr))}}
.vpage .rvgrid .card h2{margin:0;font-size:.85rem;line-height:1.45;-webkit-line-clamp:2}
@media(max-width:600px){
 .vtop{grid-template-columns:1fr;grid-template-areas:"meta" "title" "hero" "btn"}
 .vhero{margin-top:6px}
 .vbtns{display:grid;grid-template-columns:1fr 1fr;gap:8px;width:100%;margin-top:2px}
 .vbtns .vyt,.vbtns .vshr2{display:block;text-align:center;font-size:.85rem;padding:8px 0;border-radius:10px;font-weight:600}
 .vmeta .vshr{display:none}.vbtns .vshr2{border:1px solid var(--line);color:var(--sub);background:var(--card);font:inherit;font-size:.85rem;font-weight:600;cursor:pointer;margin:0}
 .ppl a span{white-space:normal;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical}}
/* 출연자 페이지 */
.brief h1.ph1{margin-bottom:4px}.ph1 small{font-size:.95rem;font-weight:600;color:var(--sub);margin-left:6px;letter-spacing:0}
.brief p.pmeta{display:block;margin:0 0 16px;font-size:.88rem}
.pchips{display:flex;flex-wrap:wrap;gap:8px;align-items:center}.pchips a,.pchips span{line-height:1.5;margin:0;display:inline-flex;align-items:center;gap:5px;border:1px solid var(--line);border-radius:99px;padding:4px 12px;font-size:.88rem;color:var(--ink);text-decoration:none;background:var(--card)}
.pchips a:hover{border-color:var(--accent);color:var(--accent)}.pchips small{color:var(--sub);font-size:.75rem}
.plog .prow{display:block;padding:12px 0;border-top:1px solid var(--line);color:inherit;text-decoration:none}
.plog .prow:first-child{border-top:0}.plog .prow:hover .prc{color:var(--accent)}
.prm{display:flex;align-items:center;gap:8px;font-size:.82rem;color:var(--sub)}.prm b{color:var(--ink);font-weight:700}.prm .md{margin-left:auto}
.prm .md,.brief .digest .md{color:#fff;font-size:.72rem;font-weight:700;padding:0 8px;border-radius:99px;line-height:1.7}
.brief .plog p.prt{margin:4px 0 2px;font-size:.84rem;color:var(--sub);line-height:1.45;display:-webkit-box;-webkit-line-clamp:1;-webkit-box-orient:vertical;overflow:hidden}
.brief .plog p.prc{margin:0;font-weight:700;font-size:1rem;line-height:1.5}
.ppl a{display:grid;grid-template-columns:auto minmax(0,1fr) auto;align-items:baseline;gap:2px 10px;padding:12px 16px}
.ppl a b{grid-column:1}.ppl .prl{grid-column:2;display:inline;margin:0}.ppl a span{grid-column:1/3;color:var(--ink);opacity:.8;font-size:.88rem;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ppl a em{grid-column:3;grid-row:1;font-style:normal;color:var(--sub);font-size:.8rem;white-space:nowrap}
.vpage .dh a.plk{color:inherit;text-decoration:underline;text-underline-offset:3px}
.sh1 .nvl{display:inline-block;margin-left:12px;vertical-align:6px;font-size:.78rem;font-weight:500;letter-spacing:0;color:var(--sub);border:1px solid var(--line);border-radius:99px;padding:2px 10px;text-decoration:none;white-space:nowrap}
.sh1 .nvl:hover{color:var(--ink);border-color:var(--sub)}
@media(max-width:600px){.logo{font-size:1.55rem}.nav a{padding:10px 12px}.brief h1{font-size:1.22rem}}
"""

SHARE_ICON = '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 12v7a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-7"/><path d="M12 3v12"/><path d="M7 8l5-5 5 5"/></svg>'
TG_ICON = '<svg width="13" height="13" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M21.5 3.6 2.9 10.8c-1.3.5-1.3 1.2-.2 1.5l4.8 1.5 1.8 5.6c.2.6.4.8.9.8.4 0 .6-.2.9-.5l2.3-2.2 4.7 3.5c.9.5 1.5.2 1.7-.8l3.1-14.7c.3-1.3-.5-1.9-1.4-1.5ZM9.6 14l8.7-5.5c.4-.3.8-.1.5.2l-7.4 6.7-.3 3.1L9.6 14Z"/></svg>'

# ----- 종목 이름 → 국내 종목 코드 (네이버페이 증권 종목 페이지로 바로 보내기 위해) -----
# 한국거래소 KIND의 상장법인 목록(회사 이름과 종목 코드만 있는 공개 목록)을 실행할 때마다 한 번 받아 쓴다.
# 시세 데이터가 아니라 이름·코드 목록이다. 못 받으면 네이버 검색 링크로 대신한다.
CODE_ALIAS = {"현대차": "005380", "현대자동차": "005380", "네이버": "035420", "NAVER": "035420", "LG엔솔": "373220",
              "삼성바이오": "207940", "포스코홀딩스": "005490", "POSCO홀딩스": "005490", "한화에어로": "012450",
              "SK하이닉스": "000660", "삼성전자": "005930", "카카오": "035720", "셀트리온": "068270"}
_CODES = None
# 해외 주요 종목: 네이버페이 증권 해외주식 페이지 코드 (나스닥은 .O, 뉴욕증권거래소는 뒤에 붙는 것 없음)
US_CODES = {
    "엔비디아": "NVDA.O", "AMD": "AMD.O", "애플": "AAPL.O", "마이크로소프트": "MSFT.O", "MS": "MSFT.O",
    "구글": "GOOGL.O", "알파벳": "GOOGL.O", "아마존": "AMZN.O", "메타": "META.O", "테슬라": "TSLA.O",
    "브로드컴": "AVGO.O", "마이크론": "MU.O", "인텔": "INTC.O", "퀄컴": "QCOM.O", "ASML": "ASML.O",
    "넷플릭스": "NFLX.O", "팔란티어": "PLTR.O", "코어위브": "CRWV.O", "ARM": "ARM.O", "암": "ARM.O",
    "AMAT": "AMAT.O", "어플라이드머티리얼즈": "AMAT.O", "램리서치": "LRCX.O", "마벨": "MRVL.O", "마벨테크놀로지": "MRVL.O",
    "슈퍼마이크로": "SMCI.O", "코스트코": "COST.O", "페이팔": "PYPL.O", "코인베이스": "COIN.O", "마이크로스트래티지": "MSTR.O", "스트래티지": "MSTR.O",
    "로빈후드": "HOOD.O", "아이온큐": "IONQ.O", "TSMC": "TSM", "오라클": "ORCL", "버크셔해서웨이": "BRK.B",
    "일라이릴리": "LLY", "JP모건": "JPM", "비자": "V", "월마트": "WMT", "코카콜라": "KO", "엑슨모빌": "XOM",
    "세일즈포스": "CRM", "IBM": "IBM", "디즈니": "DIS", "나이키": "NKE", "보잉": "BA", "캐터필러": "CAT",
    "유나이티드헬스": "UNH", "노보노디스크": "NVO", "알리바바": "BABA", "버티브": "VRT", "GE버노바": "GEV",
}


def _norm_code_name(n):
    return re.sub(r"[\s·()\-]", "", n or "").upper()


def _parse_corplist(raw):
    out = {}
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", raw, re.S):
        tds = [re.sub(r"<[^>]+>", "", t).strip() for t in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        code = next((t for t in tds[1:4] if re.fullmatch(r"[0-9A-Z]{6}", t)), None)
        if tds and code:
            out[_norm_code_name(tds[0])] = code
    return out


def stock_codes():
    """종목 이름 → 코드. 1순위: 저장소에 올려둔 KIND 상장법인목록 파일(scripts/corplist.xls),
    2순위: KIND에서 직접 받기(GitHub 서버에서는 막힐 수 있다). 둘 다 안 되면 직접 적어둔 몇 종목만 쓴다."""
    global _CODES
    if _CODES is not None:
        return _CODES
    _CODES = {}
    f = ROOT / "scripts" / "corplist.xls"
    if f.exists():
        try:
            b = f.read_bytes()
            raw = b.decode("utf-8") if b[:3] == b"\xef\xbb\xbf" or b"charset=utf-8" in b[:500].lower() else b.decode("euc-kr", "ignore")
            _CODES = _parse_corplist(raw)
            print(f"종목 코드 목록: {len(_CODES)}개 (저장소 파일)")
        except Exception as ex:
            print(f"종목 코드 파일을 못 읽었다: {str(ex)[:80]}")
    if not _CODES:
        try:
            import urllib.request
            req = urllib.request.Request("https://kind.krx.co.kr/corpgeneral/corpList.do?method=download&searchType=13",
                                         headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
                                                  "Referer": "https://kind.krx.co.kr/corpgeneral/corpList.do?method=loadInitPage"})
            _CODES = _parse_corplist(urllib.request.urlopen(req, timeout=15).read().decode("euc-kr", "ignore"))
            print(f"종목 코드 목록: {len(_CODES)}개 (KIND에서 받음)")
        except Exception as ex:
            print(f"종목 코드 목록을 못 받았다(scripts/corplist.xls 파일을 올리면 해결된다): {str(ex)[:80]}")
    for k, v in CODE_ALIAS.items():
        _CODES.setdefault(_norm_code_name(k), v)
    return _CODES


def price_link(name):
    """국내 종목·해외 주요 종목은 네이버페이 증권 종목 페이지, 목록에 없으면 네이버 '종목명 주가' 검색."""
    code = stock_codes().get(_norm_code_name(name))
    if code:
        return f"https://finance.naver.com/item/main.naver?code={code}"
    us = {_norm_code_name(k): v for k, v in US_CODES.items()}.get(_norm_code_name(name))
    if us:
        return f"https://stock.naver.com/worldstock/stock/{us}/total"
    return "https://search.naver.com/search.naver?query=" + quote(name + " 주가")


TAPE = '<div class="mtape" aria-label="해외 시세"><div class="tradingview-widget-container"><div class="tradingview-widget-container__widget"></div><script src="https://s3.tradingview.com/external-embedding/embed-widget-ticker-tape.js" async>{"symbols":[{"proName":"FOREXCOM:SPXUSD","title":"S&P500"},{"proName":"FOREXCOM:NSXUSD","title":"나스닥100"},{"proName":"FX_IDC:USDKRW","title":"원/달러"},{"proName":"FRED:DGS10","title":"미국10년물"},{"proName":"TVC:USOIL","title":"WTI"},{"proName":"OANDA:XAUUSD","title":"금"},{"proName":"BITSTAMP:BTCUSD","title":"비트코인"}],"showSymbolLogo":false,"isTransparent":true,"displayMode":"compact","colorTheme":"light","locale":"kr"}</script></div></div>'

POP_JS = """<script>
// 공유하기: 폰에서는 카톡·스레드 등으로 보내는 창, 안 되면 링크 복사
document.addEventListener("click",async ev=>{const b=ev.target.closest&&ev.target.closest("[data-share]");if(!b)return;
const u=location.href.split("#")[0],d={title:document.title,url:u};
try{if(navigator.share){await navigator.share(d);return}}catch(x){if(x&&x.name==="AbortError")return}
let ok=false;try{await navigator.clipboard.writeText(u);ok=true}catch(x){}
let t=document.getElementById("shtoast");if(!t){t=document.createElement("div");t.id="shtoast";document.body.appendChild(t)}
t.textContent=ok?"링크를 복사했다. 붙여넣어 공유하면 된다.":u;t.className="on";clearTimeout(t._h);t._h=setTimeout(()=>t.className="",ok?2200:6000)});
(()=>{const m=/^#theme-([0-9]+)$/.exec(location.hash);if(!m)return;const go=()=>{const s=document.getElementById("themes"),c=document.getElementById("theme-"+m[1]);
if(s)s.scrollIntoView({block:"start"});if(c){c.classList.add("flash");setTimeout(()=>c.classList.remove("flash"),2600)}};
if(document.readyState==="loading")document.addEventListener("DOMContentLoaded",()=>setTimeout(go,0));else setTimeout(go,0)})();
</script><script>
(()=>{const pop=document.createElement("div");pop.className="pop";pop.hidden=true;document.body.appendChild(pop);let cur=null;
// 영상 하나 창 아래 버튼: 요약 보기 + (종목 언급처럼 시간이 있으면) 그 종목이 언급된 장면부터 보기
function btns(html,el){const tmp=document.createElement("div");tmp.innerHTML=html;const a=tmp.querySelector("a.vc"),tl=el.parentNode&&el.parentNode.querySelector("a.tm");
 if(!tl)return "";const t=tl.textContent.replace("▶","").trim();
 return '<div class="psb">'+(a?'<a class="go" href="'+a.getAttribute("href")+'">요약 보기</a>':"")+'<a class="go2" href="'+tl.getAttribute("href")+'">▶ 언급 장면 보기 <small>'+t+'</small></a></div>'}
function show(el,html,wide){
 // 폰에서 영상 하나를 누르면 아래에서 올라오는 작은 시트로 (작은 썸네일 + 요약 보기 / 이 장면 보기 버튼, 끌어내리면 닫힌다)
 if(!wide&&innerWidth<600){pop.className="pop sheet";pop.innerHTML=html+btns(html,el);
  pop.hidden=false;pop.scrollTop=0;pop.removeAttribute("style");cur=el;return}
 pop.className="pop"+(wide?" wide":"");
 pop.innerHTML=html+(wide?"":btns(html,el));pop.hidden=false;pop.scrollTop=0;const r=el.getBoundingClientRect(),w=Math.min(wide?600:520,innerWidth-24);
pop.style.width=w+"px";pop.style.left=(scrollX+Math.min(Math.max(12,r.left),innerWidth-w-12))+"px";const h=pop.offsetHeight||0;let top=r.bottom+8;
if(h&&top+h>innerHeight&&r.top-8-h>12)top=r.top-8-h;pop.style.top=(scrollY+top)+"px";cur=el}
function hide(){pop.hidden=true;cur=null;pop.style.transform=""}
// 폰 시트: 목록이 맨 위에 있을 때 아래로 끌어내리면 닫힌다
let sy0=null,dy=0;
pop.addEventListener("touchstart",e=>{if(!pop.classList.contains("sheet")||pop.scrollTop>0)return;sy0=e.touches[0].clientY;dy=0;pop.classList.add("drag")},{passive:true});
pop.addEventListener("touchmove",e=>{if(sy0===null)return;dy=Math.max(0,e.touches[0].clientY-sy0);if(dy>0)pop.style.transform="translateY("+dy+"px)"},{passive:true});
pop.addEventListener("touchend",()=>{if(sy0===null)return;pop.classList.remove("drag");sy0=null;
 if(dy>70){hide()}else{pop.classList.add("back");pop.style.transform="";setTimeout(()=>pop.classList.remove("back"),220)}});
document.addEventListener("click",e=>{const t=e.target;const p=t.closest&&t.closest(".rel,.hv");
 if(p){const tp=document.getElementById(p.dataset.t);if(!tp)return;if(cur===p&&!pop.hidden)hide();else show(p,tp.innerHTML,p.classList.contains("rel"));return}
 const rm=t.closest&&t.closest(".relm");if(rm){const xs=rm.previousElementSibling;if(xs)xs.hidden=false;rm.remove();return}
 const x=t.closest&&t.closest("[data-exp]");if(x){x.classList.toggle("open");return}
 const sy=t.closest&&t.closest("[data-say]");if(sy){const pnl=document.getElementById(sy.dataset.say);if(pnl){const open=pnl.hidden;
  document.querySelectorAll(".psay").forEach(q=>q.hidden=true);document.querySelectorAll("[data-say]").forEach(q=>q.setAttribute("aria-expanded","false"));
  pnl.hidden=!open;sy.setAttribute("aria-expanded",open?"true":"false")}return}
 if(!(t.closest&&t.closest(".pop")))hide()});
addEventListener("resize",hide)})();
</script>"""


def community_on():
    """config.js에 Supabase 주소가 들어 있을 때만 커뮤니티 메뉴를 보인다 (비어 있으면 '준비 중' 막다른 길이 된다)"""
    try:
        return bool(re.search(r'url:"https?://', (ROOT / "config.js").read_text(encoding="utf-8")))
    except Exception:
        return False


CRUMBS = {"brief": ("브리핑", "brief/"), "week": ("브리핑", "brief/"), "stock": ("종목", "stock/"), "people": ("출연자", "people/"),
          "v": ("영상 요약", "#videos"), "q": ("이벤트", "")}


# 사이트의 공식 채널 (구조화 데이터의 sameAs: 구글이 이 계정들을 같은 운영 주체로 이해한다)
SAME_AS = ["https://t.me/marketraven", "https://blog.naver.com/marketraven", "https://www.threads.com/@gglee.money"]
EDITOR = {"@type": "Person", "name": "마켓레이븐 운영자", "url": url("about/")}


def page(path, title, desc, body, kind="article", date=None, nav_on="home", tab_title=None, image=None, extra_ld=None, noindex=False, modified=None, crumb=None, edited=False):
    canon = url(path)
    ld = ""
    org = {"@type": "Organization", "name": SITE_NAME, "url": url(""), "logo": {"@type": "ImageObject", "url": url("favicon-192.png")}, "sameAs": SAME_AS}
    if kind == "article":
        data = {"@context": "https://schema.org", "@type": "Article", "headline": title[:110], "description": desc,
                "url": canon, "inLanguage": "ko", "author": [org, EDITOR] if edited else org, "publisher": org, "mainEntityOfPage": canon}  # 편집자 한마디가 붙은 글은 운영자도 작성자로
        if date:
            data["datePublished"] = date
            data["dateModified"] = modified or date
        if image:
            data["image"] = image
        ld = '<script type="application/ld+json">' + json.dumps(data, ensure_ascii=False).replace("</", "<\\/") + "</script>"
    if extra_ld:
        ld += '<script type="application/ld+json">' + json.dumps(extra_ld, ensure_ascii=False).replace("</", "<\\/") + "</script>"
    # 경로 (검색 결과에 '홈 › 종목 › 삼성전자'로 보인다)
    seg = path.strip("/").split("/")[0] if path.strip("/") else ""
    if seg in CRUMBS and "/" in path.strip("/"):
        cn, ch = CRUMBS[seg]
        items = [{"@type": "ListItem", "position": 1, "name": "홈", "item": url("")}]
        if ch and not ch.startswith("#"):
            items.append({"@type": "ListItem", "position": 2, "name": cn, "item": url(ch)})
        items.append({"@type": "ListItem", "position": len(items) + 1, "name": (crumb or title.split(":")[0])[:60], "item": canon})
        ld += '<script type="application/ld+json">' + json.dumps({"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": items},
                                                                    ensure_ascii=False).replace("</", "<\\/") + "</script>"
    tabs = [("home", "홈", ""), ("brief", "브리핑", "brief/"), ("videos", "영상", "#videos"), ("stocks", "종목", "stock/"), ("people", "출연자", "people/"),
            ("numbers", "지표", "#numbers")] + ([("community", "커뮤니티", "#community")] if community_on() else [])
    nav = "".join(f'<a href="{BASE}{h}" class="{"on" if k == nav_on else ""}">{t}</a>' for k, t, h in tabs)
    return f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
{(f'<script async src="https://www.googletagmanager.com/gtag/js?id={GA_ID}"></script><script>window.dataLayer=window.dataLayer||[];function gtag(){{dataLayer.push(arguments)}}gtag("js",new Date());(function(){{var me;try{{var q=location.search;if(/[?&]me=1/.test(q))localStorage.mr_me="1";if(/[?&]me=0/.test(q))localStorage.removeItem("mr_me");me=localStorage.mr_me==="1"}}catch(e){{}}gtag("config","{GA_ID}",me?{{traffic_type:"internal"}}:{{}});}})();</script>' if GA_ID else "")}
<title>{e(tab_title or (title + " | " + SITE_NAME))}</title>
<meta name="description" content="{e(desc)}">
<link rel="canonical" href="{e(canon)}">{'<meta name="robots" content="noindex,follow">' if noindex else '<meta name="robots" content="max-image-preview:large">'}
<meta property="og:type" content="{'article' if kind == 'article' else 'website'}"><meta property="og:site_name" content="{e(SITE_NAME)}">
<meta property="og:title" content="{e(title)}"><meta property="og:description" content="{e(desc)}"><meta property="og:url" content="{e(canon)}">
<meta property="og:image" content="{e(image or url("og.png"))}"><link rel="alternate" type="application/rss+xml" title="{e(SITE_NAME)}" href="{e(url("rss.xml"))}"><meta name="twitter:card" content="summary_large_image">
<link rel="icon" href="/favicon.ico" sizes="48x48"><link rel="icon" href="/favicon-96.png" sizes="96x96" type="image/png"><link rel="icon" href="/favicon-192.png" sizes="192x192" type="image/png"><link rel="icon" href="/favicon.svg" type="image/svg+xml"><link rel="apple-touch-icon" href="/apple-touch-icon.png">
<link rel="preconnect" href="https://cdn.jsdelivr.net" crossorigin><link rel="stylesheet" href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css"><link rel="stylesheet" href="{BASE}site.css?v={css_ver()}">{ld}</head>
<body><div class="wrap">
<div class="logo brand"><a href="{BASE}"><img src="{BASE}logo.svg" alt="" width="54" height="43">{e(SITE_NAME)}</a><small>{e(TAGLINE)}</small></div>
<nav class="nav">{nav}</nav><script>(n=>{{if(!n)return;const f=()=>n.classList.toggle("more",n.scrollWidth-n.clientWidth-n.scrollLeft>4);n.addEventListener("scroll",f,{{passive:true}});addEventListener("resize",f);f()}})(document.querySelector(".nav"))</script>
<main>{body}</main>

<p class="note" data-nosnippet>AI가 경제 유튜브 영상과 그 요약을 종합한 내용이라 오류가 있을 수 있다. 투자 권유가 아니며, 정확한 내용은 원본 영상에서 확인해야 한다. 영상과 썸네일의 저작권은 각 채널에 있다.</p>
<footer class="sitefoot" data-nosnippet><a href="https://t.me/marketraven" target="_blank" rel="noopener">텔레그램으로 브리핑 받기</a><a href="https://blog.naver.com/marketraven" target="_blank" rel="noopener">블로그</a><a href="{BASE}about/">사이트 소개</a><a href="{BASE}privacy/">개인정보처리방침</a><a href="mailto:{e(CONTACT)}">문의 {e(CONTACT)}</a></footer>
</div>{POP_JS}<button class="totop" type="button" aria-label="맨 위로" title="맨 위로"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="M12 19V5M5 12l7-7 7 7"/></svg></button><script>(function(){{if(/SamsungBrowser/.test(navigator.userAgent))document.documentElement.classList.add("sbr");var b=document.querySelector(".totop");if(!b)return;function f(){{b.classList.toggle("on",scrollY>innerHeight)}}addEventListener("scroll",f,{{passive:true}});f();b.onclick=function(){{scrollTo({{top:0,behavior:"smooth"}})}}}})()</script></body></html>
"""


def write(path, text):
    p = ROOT / path if path.endswith(".xml") else ROOT / path.strip("/") / "index.html"
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists() and p.read_text(encoding="utf-8") == text:
        return False
    p.write_text(text, encoding="utf-8")
    return True


# ---------- 조각 (메인 화면과 같은 모양) ----------
INDEXNOW_KEY = "69e235c2eae363c58eda517c915d347e"  # IndexNow 확인용 키 (사이트 맨 위 69e235c2eae363c58eda517c915d347e.txt 파일과 같아야 한다)

VBYID = {}  # 영상 ID -> 영상 (build에서 채운다)


def speakers_of(v):
    """의견에 붙일 사람들: 출연자 + 이번 영상 제목에 이름이 나온 진행자.
    인포맥스라이브의 김민수처럼 고정 진행자여도 '(김민수, 박현상)'처럼 제목에 이름이 나오면 그 회차에서 의견을 낸 사람이다."""
    mc = _MC.get(v.get("channel") or "", set())
    t = v.get("title") or ""
    ppl = [x.strip() for x in str(v.get("people") or "").replace("·", ",").split(",") if x.strip()]
    ppl = [x for x in ppl if (x.split() or [""])[0] not in mc]
    hs = [x.strip() for x in str(v.get("hosts") or "").replace("·", ",").split(",") if x.strip()]
    hs = [x for x in hs if (x.split() or [""])[0] in t and (x.split() or [""])[0] in expert_names()]
    return list(dict.fromkeys(ppl + hs))


_EXPERT = set()


def expert_names():
    """어느 영상에서든 전문가 직함(대표·이사·센터장 등)이 붙어 나온 이름. 아나운서·앵커·기자처럼 진행만 하는 사람은 들어가지 않는다."""
    if not _EXPERT:
        for v in VBYID.values():
            for x in re.split(r"[,·]", str(v.get("people") or "") + "," + str(v.get("hosts") or "")):
                ws = x.split()
                if len(ws) >= 2 and ROLE_RE.fullmatch(ws[-1]) and not re.fullmatch(r"아나운서|앵커|기자|캐스터|리포터|MC|PD|진행자|특파원", ws[-1]):
                    _EXPERT.add(ws[0])
        _EXPERT.add("")  # 한 번만 계산하게 (빈 이름은 아무와도 안 맞는다)
    return _EXPERT


def who_said(v, nm):
    """AI가 고른 '말한 사람' 이름으로 그 영상의 출연자 칸 한 사람을 찾는다 (직함 붙은 것). 없으면 이름만."""
    for x in re.split(r"[,·]", str(v.get("people") or "") + "," + str(v.get("hosts") or "")):
        if (x.split() or [""])[0] == nm:
            return x.strip()
    return nm


def who(ref, channel, nm=None):
    """엇갈린 시각에 붙는 이름: 채널 · 출연자 (같은 채널 다른 출연자를 구분하려고).
    nm은 브리핑을 만들 때 AI가 고른 '그 의견을 말한 사람'. 있으면 그 사람만 붙인다 (두 사람이 나온 영상에서 이름이 뒤바뀌지 않게)"""
    v = VBYID.get(ref or "") or {}
    ch = channel or v.get("channel") or ""
    same = not channel or not v.get("channel") or channel.split()[0] == str(v.get("channel")).split()[0]  # 연결된 영상의 채널이 다르면 출연자를 붙이지 않는다
    if nm and v and same:
        return ch + " · " + short_person(who_said(v, nm))
    ppl = speakers_of(v) if v else []
    if same and v and (panel_size(v) >= 3 or (panel_size(v) == 2 and DEBATE_RE.search(v.get("title") or ""))):  # 패널 토론: 영상 전체 결론이라 특정 출연자 이름을 붙이지 않는다
        return ch + " · 패널 토론"
    return ch + (" · " + ", ".join(short_person(x) for x in ppl[:2]) if ppl and same else "")


def who_names(ref, channel, nm=None):
    """많이 언급된 종목의 채널 버튼: '채널 · 이름' (직함·소속은 뺀다). 진행자는 빼고 두 명까지, 3명 넘는 패널 토론은 '패널 토론'.
    nm(AI가 고른 말한 사람)이 있으면 그 사람 이름만."""
    v = VBYID.get(ref or "") or {}
    ch = channel or v.get("channel") or ""
    if not v or (channel and v.get("channel") and channel.split()[0] != str(v.get("channel")).split()[0]):
        return ch
    if nm:
        return ch + " · " + nm
    if panel_size(v) >= 3 or (panel_size(v) == 2 and DEBATE_RE.search(v.get("title") or "")):
        return ch + " · 패널 토론"
    ns = [x.split()[0] for x in speakers_of(v) if x.split()]
    ns = [n for n in dict.fromkeys(ns) if re.fullmatch(r"[가-힣]{2,4}", n)]
    return ch + (" · " + ", ".join(ns[:2]) if ns else "")


def dis_sides(d, per=3, nsides=None):
    """엇갈린 시각의 의견을 입장(side)별로 묶는다. 같은 쪽 의견은 한 상자에 들어간다.
    side 표시가 없는 예전 브리핑은 의견마다 상자 하나."""
    groups = {}
    for i, w in enumerate(d.get("views") or []):
        groups.setdefault(w.get("side", "x%d" % i), []).append(w)
    out = [g[:per] for g in groups.values()]
    return out[:nsides] if nsides else out


def dis_html(d, pill, per=3, nsides=None):
    """입장별 상자를 vs로 잇는다. pill(w)는 의견 밑에 붙는 채널·출연자 링크.
    입장 이름(labels)이 있으면 상자 위에 '현금 확보 · 2편'처럼 붙인다."""
    labels = d.get("labels") or []
    cnt = {}
    for w in d.get("views") or []:
        cnt.setdefault(w.get("side"), set()).add(w.get("ref"))

    def head(g):
        sd = g[0].get("side") if g else None
        if isinstance(sd, int) and 0 <= sd < len(labels) and labels[sd]:
            return f'<div class="dvl dvl{sd}"><b>{e(labels[sd])}</b><small>{len(cnt.get(sd) or [])}편</small></div>'
        return ""
    return '<span class="vs">vs</span>'.join(
        '<div class="dv">' + head(g) + "".join(f'<div class="dvi"><span>{e(w.get("view"))}</span>{pill(w)}</div>' for w in g) + "</div>"
        for g in dis_sides(d, per, nsides))


def next_week_html(nx):
    """주간 브리핑 '다음 주 볼 것': 확정 일정 + 유튜브에서 나온 일정, 유튜브가 꼽은 변수"""
    if not nx or not (nx.get("schedule") or nx.get("events") or nx.get("watch")):
        return ""
    sch = [(x.get("날짜"), x.get("일정"), "") for x in nx.get("schedule") or []] + [(x.get("day"), x.get("what"), "유튜브") for x in nx.get("events") or []]

    def key(x):
        m = re.match(r"(\d+)월 (\d+)일", x[0] or "")
        return (int(m.group(1)), int(m.group(2))) if m else (99, 99)
    sch.sort(key=key)
    rows = "".join(f'<li><b>{e(d)}</b><span>{e(w_)}</span>' + (f'<small>{e(t)}</small>' if t else "") + '</li>' for d, w_, t in sch)
    wt = "".join(f'<div class="nwv"><b>{e(x.get("title"))}</b><p>{e(x.get("why"))}</p></div>' for x in nx.get("watch") or [])
    body = ((f'<h3 class="nwh">일정</h3><ul class="nws">{rows}</ul>' if rows else "")
            + (f'<h3 class="nwh">유튜브가 꼽은 변수</h3><div class="nwg">{wt}</div>' if wt else ""))
    return sect("다음 주 볼 것", "", body, "c1", "next")


def first_line(t, n=60):
    """요약의 첫 문장 (미리보기 그림·카드용)"""
    t = re.split(r"(?<=[다요])\.\s*", (t or "").strip())[0].rstrip(".")
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + "…"


def short_topic(b, key="themes", n=32):
    """검색 제목용 짧은 주제: 주제 이름 두 개를 잇는다 (헤드라인 한 문장은 검색 결과에서 잘린다)"""
    ts = [re.sub(r"\s+", " ", (t.get("title") or "")).strip() for t in b.get(key) or [] if t.get("title")]
    out = ""
    for t in ts[:2]:
        nxt = (out + ", " + t) if out else t
        if len(nxt) > n and out:
            break
        out = nxt
    if not out:
        h = (b.get("headline") or "").rstrip(".")
        out = h if len(h) <= n else h[:n].rsplit(" ", 1)[0] + "…"
    return out


def new_brief(b):
    """주제별로 의견이 묶인 새 브리핑인지 (11월 28일 이후 만든 브리핑)"""
    return any("theme" in x for x in (b.get("agreements") or []) + (b.get("disagreements") or []))


def theme_cards(b, F):
    """'유튜브는 어떻게 봤나': 주제 카드마다 모인 의견(공통)과 갈린 의견(vs)을 같이 보여준다."""
    ths = b.get("themes") or []
    groups = [([], []) for _ in ths] + [([], [])]  # 마지막 칸: 주제가 없는 의견

    def gi(x):
        t = x.get("theme", -1)
        return t if isinstance(t, int) and 0 <= t < len(ths) else len(ths)
    for a in b.get("agreements") or []:
        groups[gi(a)][0].append(a)
    for d in b.get("disagreements") or []:
        groups[gi(d)][1].append(d)
    out = ""
    for n, (ags, dgs) in enumerate(groups):
        t = ths[n] if n < len(ths) else {"title": "그 밖의 의견", "refs": []}
        rows = "".join(f'<div class="thr"><span class="thl ag">모인 의견</span><div class="thb thag"><span>{e(a["point"])}</span>{F.rel(a.get("refs"))}</div></div>' for a in ags)
        # 위계: 주제(카드 제목) > '갈린 의견 · 무엇이 갈렸나'(한 줄) > 입장 이름(작은 꼬리표) > 의견 문장
        rows += "".join(f'<div class="thr thrd"><div class="thq"><span class="thl dg">갈린 의견</span><span class="dq">{e(d["topic"])}</span></div><div class="thb"><div class="dis"><div class="dvs">'
                        + dis_html(d, lambda w: F.hv(w.get("ref"), who(w.get("ref"), w.get("channel"), w.get("who")))) + "</div></div></div></div>" for d in dgs)
        if not rows and n < len(ths) and t.get("summary"):
            rows = f'<div class="thr"><div class="thb"><span>{e(t["summary"])}</span></div></div>'
        body = t.get("body") if n < len(ths) else ""
        if body:  # 주제 풀이 글(여러 문장). 예전 브리핑엔 없어서 없으면 예전처럼 의견만 보인다
            body = "".join(f"<p>{e(x)}</p>" for x in body.split("\n") if x.strip())
            out += f'<div class="thc" id="theme-{n + 1}"><div class="thh"><b>{e(t["title"])}</b></div><div class="thbody">{body}</div>{rows}</div>'
        elif rows:
            out += (f'<div class="thc" id="theme-{n + 1}"><div class="thh"><b>{e(t["title"])}</b></div>{rows}</div>')
    return out


class Frag:
    def __init__(self, V):
        self.V, self.tpl, self.n = V, {}, 0

    def vcard(self, v):
        vid = vid_of(v.get("url"))
        return (f'<a class="vc" href="{href("v/" + vid + "/")}"><div class="vl"><div class="vth"><img src="https://img.youtube.com/vi/{e(vid)}/mqdefault.jpg" alt="" loading="lazy"></div>'
                f'<b>{e(v.get("channel"))}</b><small>{e((v.get("date") or "").replace("-", "."))}</small></div>'
                f'<div class="vr"><div class="vt">{e(v.get("title"))}</div><p>{e(v.get("conclusion"))}</p></div></a>')

    def card(self, v):
        """홈·영상 요약 탭과 같은 영상 카드 (키워드와 '상세 요약'은 뺀 작은 판)."""
        vid = vid_of(v.get("url"))
        md = vmood_label(v)
        return (f'<a class="card" href="{href("v/" + vid + "/")}"><div class="thumb"><img src="https://img.youtube.com/vi/{e(vid)}/mqdefault.jpg" alt="" loading="lazy"></div>'
                f'<div class="body"><div class="meta"><b>{e(v.get("channel"))}</b><span>{e((v.get("date") or "").replace("-", "."))}</span>'
                + (f'<span class="md m{e(v.get("mood"))}">{md}</span>' if md else "")
                + f'</div><h2>{e(v.get("title"))}</h2><p>{e(v.get("conclusion"))}</p></div></a>')

    def rel(self, ids, label=None):
        vs = [self.V[i] for i in dict.fromkeys(ids or []) if i in self.V]
        if not vs:
            return ""
        self.n += 1
        key = f"r{self.n}"
        # 6편이 넘으면 나머지는 팝업 안 '더 보기'로 펼친다 (최대 30편)
        rest = vs[6:30]
        self.tpl[key] = ("".join(self.vcard(v) for v in vs[:6])
                         + (f'<div class="relx" hidden>{"".join(self.vcard(v) for v in rest)}</div><button class="relm" type="button">더 보기 (+{len(rest)})</button>' if rest else ""))
        return f'<button class="rel" data-t="{key}">{e(label or f"관련 영상 {len(vs)}")}</button>'

    def hv(self, ref, label=None):
        v = self.V.get(ref)
        if not v:
            return f'<span class="hv">{e(label)}</span>' if label else ""
        key = "v" + ref
        self.tpl[key] = self.vcard(v)
        return f'<button class="hv" data-t="{key}">{e(label or v.get("channel"))}</button>'

    def templates(self):
        return "".join(f'<template id="{k}">{h}</template>' for k, h in self.tpl.items())


def sect(title, n, body, c, sid="", tag="h2"):
    return (f'<div class="bsec"{f" id={chr(34)}{sid}{chr(34)}" if sid else ""}><{tag} class="bt {c}">{title}{f'<span class="cn">{n}</span>' if n != "" else ""}</{tag}><div class="bsb">{body}</div></div>') if body else ""


def note_box(notes, key):
    n = (notes or {}).get(key)
    return f'<p class="enote"><b>편집자 한마디</b>{e(n)}<small class="eby">— <a href="{href("about/")}">마켓레이븐 운영자</a></small></p>' if n else ""


def kp_list(items):
    return f'<ul class="kp">{"".join(f"<li>{e(k)}</li>" for k in items or [])}</ul>' if items else ""


# ---------- 홈 대시보드 ----------
CLEAR_NUM = ("지수", "금리", "환율", "국채", "유가", "WTI", "브렌트", "금 가격", "금값", "은 가격", "구리", "달러", "엔화", "위안",
             "CPI", "PCE", "PPI", "물가", "실업", "고용", "GDP", "성장률", "신용잔고", "예탁금", "지급준비금", "비트코인", "VIX",
             "수출", "PMI", "M2", "외국인 순매도", "외국인 순매수", "순매수", "순매도", "시가총액")


def num_fits(label, note):
    """지표 이름과 설명이 맞는지 가볍게 확인한다. 외국인 매매 이름인데 설명에 외국인이 없으면 잘못 붙은 것으로 본다."""
    if "외국인" in label and not re.search(r"외국|외인", note or ""):
        return False
    if "기관" in label and "기관" not in (note or ""):
        return False
    if "개인" in label and not re.search(r"개인|개미", note or ""):
        return False
    return True


# 지표마다 말이 되는 값의 범위. 자막을 잘못 알아듣거나 다른 지표 값이 붙은 경우(예: 브이코스피 50이 '코스피 지수 50'으로)를 거른다.
# 지수·환율은 '수준'으로 적힌 값(숫자만, '선', '원')만 따진다. %·포인트·상승/하락이 붙은 값은 '변동폭'이라 그대로 둔다.
# 목표·전망·과거 값은 범위를 따지지 않고, 범위 밖이라도 다른 채널 2곳 이상이 같은 값을 말하면 실제 값으로 보고 넣는다.
NUM_RANGE = [
    (re.compile(r"^코스피\s*(지수)?$"), 2000, 15000, "lvl"),
    (re.compile(r"^코스닥\s*(지수)?$"), 500, 2000, "lvl"),
    (re.compile(r"^나스닥"), 10000, 40000, "lvl"),
    (re.compile(r"^S&P\s*500"), 3000, 10000, "lvl"),
    (re.compile(r"^다우"), 20000, 70000, "lvl"),
    (re.compile(r"원/달러|원·달러|원달러"), 1000, 1800, "lvl"),
    (re.compile(r"달러\s*인덱스"), 80, 130, "lvl"),
    (re.compile(r"VIX"), 5, 100, "lvl"),
    (re.compile(r"국채 금리|국고채 금리"), 0, 10, "pct"),
]
NUM_CHG = re.compile(r"[%％]|bp|포인트|pt|상승|하락|오르|올라|올랐|내리|내렸|떨어|급등|급락|빠졌|밀렸|넘게|^\s*[+\-−–]")
NUM_MOVE = re.compile(r"상승|하락|올랐|내렸|올라|내려|떨어|급등|급락|빠졌|밀렸|뛰었|반등")
NUM_FUT = re.compile(r"목표|전망|간다|갈 것|갈 수|도달|예상|예측|시나리오|당시|과거|역사적")
NUM_VOL = re.compile(r"브이코스피|VKOSPI|V-KOSPI|변동성\s*지수", re.I)


def num_val(label, val):
    """범위 검사 대상인 지표면 (지표 범위, 값 숫자)를, 아니면 None을 돌려준다."""
    label, v = (label or "").strip(), (val or "").strip()
    for rx, lo, hi, kind in NUM_RANGE:
        if not rx.search(label):
            continue
        if kind == "pct":
            if "%" not in v or re.search(r"bp|상승|하락|오르|내리|^\s*[+\-−–]", v):
                return None
        elif NUM_CHG.search(v) or re.search(r"[만억조]", v):
            return None
        m = re.search(r"\d[\d,]*(?:\.\d+)?", v)
        return (lo, hi, float(m.group().replace(",", ""))) if m else None
    return None


def num_ok(label, val, note="", kind="", seen=None):
    """지표 이름에 비해 말이 안 되는 값이면 False (화면에 그 지표 값으로 올리지 않는다).
    seen: {(지표, 값 숫자): 그 값을 말한 채널 수} — 범위 밖이라도 2곳 이상이면 넣는다."""
    label = (label or "").strip()
    if re.match(r"^(코스피|코스닥)", label) and "변동성" not in label and NUM_VOL.search((note or "") + " " + (val or "")):
        return False  # 변동성 지수 얘기에 코스피 지수 이름이 붙은 경우
    r = num_val(label, val)
    if not r:
        return True
    lo, hi, x = r
    if lo <= x <= hi or kind in ("전망", "과거") or NUM_FUT.search(note or ""):
        return True
    if x < lo and NUM_MOVE.search(note or ""):
        return True  # 설명에 오르내림이 있으면 수준이 아니라 변동폭일 수 있다 (예: 환율 13원)
    return (seen or {}).get((label, x), 0) >= 2


def num_seen(videos):
    """범위 밖 값을 몇 개 채널이 말했는지 센다 (여러 곳이 같은 값을 말하면 실제 값으로 본다)."""
    ch = {}
    for v in videos:
        for n in v.get("numbers") or []:
            if len(n) >= 4:
                r = num_val(n[3], n[1])
                if r:
                    ch.setdefault(((n[3] or "").strip(), r[2]), set()).add(v.get("channel"))
    return {k: len(c) for k, c in ch.items()}


NUM_UP = re.compile(r"상승|올랐|오른|올라|급등|반등|돌파|치솟|뛰었|최고치|고점")
NUM_DN = re.compile(r"하락|내렸|내린|떨어|급락|밀렸|빠졌|추락|최저|저점")


def num_dir(label, val, note):
    """지수·금리·환율·가격 같은 지표만, 설명에 오르내림이 한쪽으로만 나오면 화살표를 단다 (둘 다 나오거나 전망이면 달지 않는다)."""
    if not re.search(r"지수|금리|환율|유가|가격|금값|국채|달러|비트코인|WTI|브렌트", label):
        return ""
    v = (val or "").strip()
    if re.match(r"^\+\s*\d", v):
        return "up"
    if re.match(r"^[-−–]\s*\d", v):
        return "dn"
    if re.search(r"전망|예상|목표|가능성|우려", note or ""):
        return ""
    u, d = bool(NUM_UP.search(note or "")), bool(NUM_DN.search(note or ""))
    return "up" if u and not d else "dn" if d and not u else ""


def num_key(v):
    t = re.sub(r"[\s,]", "", v or "")
    return re.sub(r"(\d)\.0(?=\D|$)", r"\1", t)


# ---------- 브리핑 공유 이미지 (카톡·검색 미리보기용, 1200x630) ----------
def og_image(name, kicker, headline, foot):
    """og/<name>.png 를 만들고 사이트 주소를 돌려준다. 글꼴이나 Pillow가 없으면 None (공통 이미지를 쓴다)."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return None
    font, logo = ROOT / "scripts" / "og-font.otf", ROOT / "scripts" / "og-logo.png"
    if not font.exists():
        return None
    out = ROOT / "og" / f"{name}.png"
    out.parent.mkdir(exist_ok=True)
    F = lambda s: ImageFont.truetype(str(font), s)
    im = Image.new("RGB", (1200, 630), "white")
    dr = ImageDraw.Draw(im)
    x0 = 64
    if logo.exists():
        lg = Image.open(logo).convert("RGBA")
        lg = lg.resize((int(lg.width * 70 / lg.height), 70))
        im.paste(lg, (x0, 46), lg)
        dr.text((x0 + lg.width + 16, 56), "Market Raven", font=F(40), fill="#14181f")
    dr.text((x0, 176), kicker, font=F(40), fill="#E07A5F")  # 사이트 강조색(코랄)

    def wrap(text, f, width):
        lines, cur = [], ""
        for w in (text or "").split(" "):
            t_ = (cur + " " + w).strip()
            if dr.textlength(t_, font=f) <= width:
                cur = t_
                continue
            if cur:
                lines.append(cur)
            cur = ""
            for ch in w:  # 한 단어가 너무 길면 글자 단위로 자른다
                if dr.textlength(cur + ch, font=f) > width:
                    lines.append(cur)
                    cur = ""
                cur += ch
        if cur:
            lines.append(cur)
        return lines
    for size in (68, 60, 52):
        f = F(size)
        lines = wrap(headline, f, 1200 - x0 * 2)
        if len(lines) <= 3:
            break
    lines = lines[:3]
    y = 250
    for ln in lines:
        dr.text((x0, y), ln, font=f, fill="#253F86")  # 사이트 제목색(남색)
        y += int(size * 1.32)
    dr.text((x0, 532), foot, font=F(30), fill="#5d6573")
    site = SITE.split("//")[-1]
    dr.text((1200 - x0 - dr.textlength(site, font=F(30)), 532), site, font=F(30), fill="#5d6573")
    dr.rectangle([0, 612, 1200, 630], fill="#253F86")
    im.save(out, optimize=True)
    return url(f"og/{name}.png")


def og_brief(name, kicker, dis, agree, moods, foot):
    """브리핑 링크 미리보기 그림 (1200x630): 갈린 쟁점이면 'A vs B' + 편수, 없으면 가장 많이 모인 의견. 아래에 긍정·중립·부정 막대."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return None
    font, logo = ROOT / "scripts" / "og-font.otf", ROOT / "scripts" / "og-logo.png"
    if not font.exists():
        return None
    out = ROOT / "og" / f"{name}.png"
    out.parent.mkdir(exist_ok=True)
    F = lambda s: ImageFont.truetype(str(font), s)
    NAVY, CORAL, INK, SUB = "#253F86", "#E07A5F", "#14181f", "#5d6573"
    im = Image.new("RGB", (1200, 630), "white")
    dr = ImageDraw.Draw(im)
    x0, W = 64, 1200
    if logo.exists():
        lg = Image.open(logo).convert("RGBA")
        lg = lg.resize((int(lg.width * 56 / lg.height), 56))
        im.paste(lg, (x0, 40), lg)
        dr.text((x0 + lg.width + 14, 46), "Market Raven", font=F(34), fill=INK)
    kw = dr.textlength(kicker, font=F(34))
    dr.text((W - x0 - kw, 48), kicker, font=F(34), fill=CORAL)

    def fit(text, sizes, width):
        for sz in sizes:
            if dr.textlength(text, font=F(sz)) <= width:
                return sz
        return sizes[-1]
    if dis:
        dr.text((x0, 140), "오늘 유튜브가 갈린 곳 · " + (dis.get("topic") or ""), font=F(36), fill=SUB)
        la, lb = dis["labels"]
        na = len({w.get("ref") for w in dis.get("views") or [] if w.get("side") == 0})
        nb = len({w.get("ref") for w in dis.get("views") or [] if w.get("side") == 1})
        vsw = 120
        half = (W - x0 * 2 - vsw) // 2
        sz = min(fit(la, (110, 96, 84, 72, 62, 54), half), fit(lb, (110, 96, 84, 72, 62, 54), half))
        y = 215 + (110 - sz) // 2
        dr.text((x0 + (half - dr.textlength(la, font=F(sz))) / 2, y), la, font=F(sz), fill=NAVY)
        dr.text((x0 + half + (vsw - dr.textlength("vs", font=F(64))) / 2, y + (sz - 64) * 0.55), "vs", font=F(64), fill=CORAL)
        dr.text((x0 + half + vsw + (half - dr.textlength(lb, font=F(sz))) / 2, y), lb, font=F(sz), fill=NAVY)
        for cx, n in ((x0 + half / 2, na), (x0 + half + vsw + half / 2, nb)):
            t_ = f"{n}편"
            dr.text((cx - dr.textlength(t_, font=F(34)) / 2, 360), t_, font=F(34), fill=SUB)
    else:
        dr.text((x0, 140), "오늘 유튜브가 입을 모은 것", font=F(36), fill=SUB)
        txt_ = agree.get("point") or ""
        lines, cur = [], ""
        f = F(62)
        for w_ in txt_.split(" "):
            t_ = (cur + " " + w_).strip()
            if dr.textlength(t_, font=f) <= W - x0 * 2 or not cur:
                cur = t_
            else:
                lines.append(cur)
                cur = w_
        lines.append(cur)
        y = 210
        for ln in lines[:3]:
            dr.text((x0, y), ln, font=f, fill=NAVY)
            y += 80
        dr.text((x0, min(y + 6, 440)), f"{len(agree.get('refs') or [])}편이 같은 의견", font=F(32), fill=SUB)
    # 분위기 막대
    tot = sum(moods.values())
    if tot:
        bx, by, bw, bh = x0, 470, W - x0 * 2, 36
        cols = {"낙관": "#2f9e6b", "중립": "#9aa1ad", "비관": "#d9485f"}
        lab = {"낙관": "긍정", "중립": "중립", "비관": "부정"}
        xx = bx
        for k in ("낙관", "중립", "비관"):
            n = moods.get(k, 0)
            if not n:
                continue
            ww = bw * n / tot
            dr.rectangle([xx, by, xx + ww - 3, by + bh], fill=cols[k])
            t_ = f"{lab[k]} {n}"
            if ww > dr.textlength(t_, font=F(24)) + 16:
                dr.text((xx + 12, by + 4), t_, font=F(24), fill="white")
            xx += ww
    dr.text((x0, 540), foot, font=F(28), fill=SUB)
    site = SITE.split("//")[-1]
    dr.text((W - x0 - dr.textlength(site, font=F(28)), 540), site, font=F(28), fill=SUB)
    dr.rectangle([0, 612, W, 630], fill=NAVY)
    im.save(out, optimize=True)
    return url(f"og/{name}.png")


# ---------- RSS (네이버 서치어드바이저 등록용) ----------
def write_rss(man):
    from email.utils import format_datetime

    def when(s):
        try:
            return format_datetime(datetime.datetime.fromisoformat(s[:16] if "T" in s else s + "T09:00").replace(tzinfo=KST))
        except Exception:
            return ""
    items = []
    for d, m in man["brief"].items():
        items.append((d + "T23:00", f"{sdate(d)} {blabel(d)}: {m.get('headline') or ''}", url(f"brief/{d}/"), m.get("desc") or ""))
    for w, m in man["week"].items():
        items.append(((m.get("end") or w) + "T23:30", f"{sdate(w)}~{sdate(m.get('end'))} 주간 시장 브리핑: {m.get('headline') or ''}", url(f"week/{w}/"), m.get("desc") or ""))
    for k, m in man["video"].items():
        items.append((m.get("ts") or (m.get("date") or "") + "T12:00", f"{short_title(m.get('title'))} 요약" + (f" | {m.get('ch')}" if m.get("ch") else ""), url(f"v/{k}/"), m.get("desc") or ""))
    items.sort(key=lambda x: x[0], reverse=True)
    body = "".join(f"<item><title>{e(tt)}</title><link>{e(ln)}</link><guid isPermaLink=\"true\">{e(ln)}</guid><description>{e(ds)}</description><pubDate>{when(ts)}</pubDate></item>\n"
                   for ts, tt, ln, ds in items[:60])
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom"><channel>\n'
           f"<title>{e(SITE_NAME)}</title><link>{e(url(''))}</link><description>{e(TAGLINE)}. 경제 유튜브 영상 요약과 매일 시장 브리핑.</description><language>ko</language>"
           f'<atom:link href="{e(url("rss.xml"))}" rel="self" type="application/rss+xml"/>\n' + body + "</channel></rss>\n")
    (ROOT / "rss.xml").write_text(xml, encoding="utf-8")


def temp_of(vs):
    """유튜브 온도: 긍정 100, 중립 50, 부정 0으로 놓고 평균을 낸다 (0~100). 영상이 5편 미만이면 None."""
    # 5단계(mood5)가 있으면 100/75/50/25/0, 예전 3단계만 있으면 긍정 75 · 중립 50 · 부정 25로 본다
    S5 = {"강한긍정": 100, "약한긍정": 75, "중립": 50, "약한부정": 25, "강한부정": 0}
    S3 = {"낙관": 75, "중립": 50, "비관": 25}
    c = [S5[v["mood5"]] if v.get("mood5") in S5 else S3[v["mood"]] for v in vs if v.get("mood5") in S5 or v.get("mood") in S3]
    if len(c) < 5:
        return None
    return round(sum(c) / len(c))


def temp_word(t):
    return "매우 차가움" if t < 20 else "차가움" if t < 40 else "미지근함" if t < 60 else "따뜻함" if t < 80 else "뜨거움"


def temp_color(t):
    """온도에 따라 파랑 -> 회색 -> 주황 -> 빨강으로 부드럽게 바뀌는 색"""
    stops = [(0, (47, 95, 208)), (35, (110, 140, 205)), (50, (150, 146, 138)), (65, (230, 150, 85)), (100, (214, 51, 79))]
    t = max(0, min(100, t))
    for (a, ca), (b, cb) in zip(stops, stops[1:]):
        if t <= b:
            k = (t - a) / (b - a)
            return "#%02x%02x%02x" % tuple(round(x + (y - x) * k) for x, y in zip(ca, cb))
    return "#d6334f"


def temp_history(videos):
    """날짜별 온도 (videos.js + archive.json). {날짜: (온도, 영상 수)}"""
    allv = list(videos)
    try:
        seen = {vid_of(v.get("url")) for v in allv}
        allv += [v for v in json.loads((ROOT / "archive.json").read_text(encoding="utf-8")) if vid_of(v.get("url")) not in seen]
    except Exception:
        pass
    by = {}
    for v in allv:
        if v.get("date"):
            by.setdefault(v["date"], []).append(v)
    out = {}
    for d, vs in by.items():
        t = temp_of(vs)
        if t is not None:
            out[d] = (t, len(vs))
    return out


def temp_chart(points):
    """최근 30일 온도 꺾은선 (SVG). points: [(날짜, 온도)]"""
    """날짜별 막대. 막대마다 그날 온도에 맞는 색이다 (HTML 막대라 화면 폭에 맞춰 늘고 준다)"""
    if len(points) < 2:
        return ""
    bars = "".join(f'<i style="height:{max(4, t)}%;background:{temp_color(t)}" class="{"now" if i == len(points) - 1 else ""}" title="{e(sdate(d)) if i < len(points) - 1 else "지금"} {t}도"></i>'
                   for i, (d, t) in enumerate(points))
    return (f'<div class="tchart"><div class="tbars" role="img" aria-label="최근 유튜브 온도 추이"><b class="tmid"></b>{bars}</div>'
            f'<div class="tcl"><small>{e(sdate(points[0][0]))}</small><small>점선 50도</small><small>지금</small></div></div>')


def build_dash(recent, briefs, weekly, digests, man):
    now = datetime.datetime.now(KST)
    since = (now - datetime.timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M")
    yday = (now - datetime.timedelta(days=1)).strftime("%Y-%m-%d")
    # 최근 24시간 영상 (올라온 시각이 없는 예전 데이터는 날짜로 대신 판단)
    day = [v for v in recent if (v.get("ts") or "") >= since or (not v.get("ts") and (v.get("date") or "") >= yday)]
    if len(day) < 3:  # 너무 적으면 최근 영상 10편으로 채운다
        day = recent[:10]
    b = max(briefs, key=lambda x: x["date"]) if briefs else None
    blocks = []

    def hd(title, color, meta="", more=""):
        return (f'<div class="dhd"><h2 class="bt {color}">{title}</h2>' + (f'<span class="dmeta">{meta}</span>' if meta else "")
                + (f'<a class="dmore" href="{more[0]}">{more[1]} →</a>' if more else "") + "</div>")

    # 0) 유튜브 온도: 최근 24시간 영상 분위기를 숫자 하나로 (긍정 100 · 중립 50 · 부정 0의 평균)
    prev_since0 = (now - datetime.timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M")
    yday20 = (now - datetime.timedelta(days=2)).strftime("%Y-%m-%d")
    prev0 = [v for v in recent if v not in day and ((v.get("ts") or "") >= prev_since0 or (not v.get("ts") and yday20 <= (v.get("date") or "") < yday))]
    # 온도 기준은 텔레그램 채널 글·스레드 초안과 같다: 오늘 날짜에 올라온 영상(5편 이상일 때), 비교는 그 전 날짜.
    # 이른 아침처럼 오늘 영상이 적으면 최근 24시간으로 잰다.
    hist = temp_history(recent)
    today_s = now.strftime("%Y-%m-%d")
    tvs = [v for v in recent if v.get("date") == today_s]
    if today_s in hist and hist[today_s][1] >= 5:
        tnow, basis = hist[today_s][0], "오늘 올라온"
    else:
        tnow, basis, tvs = temp_of(day), "최근 24시간", day
    prev_d = max((d for d, (t, n) in hist.items() if d < today_s and n >= 5), default=None)
    tprev = hist[prev_d][0] if prev_d else None
    temp_block = ""
    if tnow is not None:
        past = sorted((d, t) for d, (t, n) in hist.items() if d < today_s and n >= 5)[-60:]
        chg = ""
        if tprev is not None:
            dd = tnow - tprev
            pw = "어제" if prev_d == (now.date() - datetime.timedelta(days=1)).isoformat() else f"{int(prev_d[5:7])}월 {int(prev_d[8:10])}일"
            chg = (f'<p class="tchg up">▲ {pw}보다 {dd}도 올랐다</p>' if dd >= 3 else f'<p class="tchg dn">▼ {pw}보다 {-dd}도 내렸다</p>' if dd <= -3
                   else f'<p class="tchg">― {pw}{"와" if pw == "어제" else "과"} 비슷하다 ({tprev}도)</p>')
        rec = ""
        if len(past) >= 3:
            hi = next((d for d, t in reversed(past) if t >= tnow), None)
            lo = next((d for d, t in reversed(past) if t <= tnow), None)
            if hi is None and len(past) >= 7:
                rec = f"최근 {len(past)}일 중 가장 뜨겁다"
            elif lo is None and len(past) >= 7:
                rec = f"최근 {len(past)}일 중 가장 차갑다"
            elif hi and (now.date() - datetime.date.fromisoformat(hi)).days >= 4 and (past[-1][1] < tnow):
                rec = f"{int(hi[5:7])}월 {int(hi[8:10])}일 이후 가장 뜨겁다"
            elif lo and (now.date() - datetime.date.fromisoformat(lo)).days >= 4 and (past[-1][1] > tnow):
                rec = f"{int(lo[5:7])}월 {int(lo[8:10])}일 이후 가장 차갑다"
        mc0 = {"낙관": 0, "중립": 0, "비관": 0}
        for v in tvs:
            if v.get("mood") in mc0:
                mc0[v["mood"]] += 1
        ML0 = {"낙관": "긍정", "중립": "중립·관망", "비관": "부정"}
        segs0 = "".join(f'<a class="mseg m{k}" style="flex:{n}" href="{BASE}#videos/mood/{quote(k)}" title="{ML0[k]} {n}편"><b>{ML0[k]}</b><span>{n}</span></a>'
                        for k, n in mc0.items() if n)
        pts = [(d, t) for d, t in past[-13:]] + [(today_s, tnow)]  # 최근 2주
        temp_block = ('<section class="dblk dtemp">' + hd("유튜브 온도", "c1", f"{basis} 경제 유튜브 {sum(mc0.values())}편의 분위기", (href("about/") + "#temp", "온도는 이렇게 잰다"))
                      + f'<div class="tmain"><div class="tnum" style="--tc:{temp_color(tnow)}"><b>{tnow}<span>도</span></b><em>{temp_word(tnow)}</em></div>'
                      + f'<div class="tdesc">{chg}' + (f'<p class="trec">{rec}</p>' if rec else "") + '</div>'
                      + temp_chart(pts) + '</div></section>')
        blocks.append(temp_block + event_banner(man, now) + tg_cta())

    # 1) 지금 시장은
    if b:
        bl = href("brief/" + b["date"] + "/")
        themes = "".join(f'<a class="dth" href="{bl}#theme-{n + 1}">{e(t["title"])}</a>' for n, t in enumerate((b.get("themes") or [])[:3]))
        wk_line = ""
        if weekly:
            w = max(weekly, key=lambda x: x["week"])
            this_mon = (now.date() - datetime.timedelta(days=now.weekday())).isoformat()
            lab = "이번 주 흐름" if w["week"] == this_mon else "지난주 흐름"
            wk_line = (f'<div class="dfoot"><div class="dwk"><b>{lab}</b><span>{e(w.get("headline"))}</span></div>'
                       f'<a class="dmore" href="{href("week/" + w["week"] + "/")}">주간 브리핑 보기 →</a></div>')
        blocks.append(
            f'<section class="dblk dmkt">' + hd("지금 시장은", "c1", f'{e(kdate(b["date"]))} 기준 · 영상 {e(b.get("count"))}편 종합 · {now:%H:%M} 갱신', (bl, "브리핑 전문 보기"))
            + f'<p class="dhl">{e(b.get("headline"))}</p>{kp_list(b.get("keypoints"))}'
            + (f'<div class="dths"><small>핵심 주제</small>{themes}</div>' if themes else "")
            + wk_line + "</section>")

    # 2) 채널들의 시장 판단: 영상 단위 분위기(어제와 비교) + 주요 쟁점 1개
    parts = []
    prev_since = (now - datetime.timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M")
    yday2 = (now - datetime.timedelta(days=2)).strftime("%Y-%m-%d")
    prev = [v for v in recent if v not in day and ((v.get("ts") or "") >= prev_since or (not v.get("ts") and yday2 <= (v.get("date") or "") < yday))]

    def moods(vs):
        c = {"낙관": 0, "중립": 0, "비관": 0}
        for v in vs:
            if v.get("mood") in c:
                c[v["mood"]] += 1
        return c

    ML = {"낙관": "긍정", "중립": "중립·관망", "비관": "부정"}  # 데이터 이름 -> 화면에 보이는 이름
    mc, pc = moods(day), moods(prev)
    tot, ptot = sum(mc.values()), sum(pc.values())
    if tot >= 5:
        # 칸이 너무 좁으면(전체의 15% 미만) 이름은 빼고 숫자만 (모바일에서 '부/정'처럼 세로로 깨지지 않게)
        segs = "".join(f'<a class="mseg m{k}{" sm" if n / tot < .15 else ""}" style="flex:{n}" href="{BASE}#videos/mood/{quote(k)}" title="{ML[k]} {n}편">'
                       + ("" if n / tot < .15 else f"<b>{ML[k]}</b>") + f'<span>{n}</span></a>'
                       for k, n in mc.items() if n)
        trend = ""
        if ptot >= 5:
            score = (mc["낙관"] - mc["비관"]) / tot
            pscore = (pc["낙관"] - pc["비관"]) / ptot
            d = score - pscore
            trend = ("어제보다 긍정 쪽으로 기울었다" if d >= 0.15 else "어제보다 부정 쪽으로 기울었다" if d <= -0.15 else "어제와 비슷한 분위기다")
            arrow = "▲" if d >= 0.15 else "▼" if d <= -0.15 else "―"
            trend = f'<p class="mtrend"><span class="ma">{arrow}</span>{trend} <small>어제 긍정 {pc["낙관"]} · 중립 {pc["중립"]} · 부정 {pc["비관"]}</small></p>'
        parts.append(f'<div class="dj"><h3>최근 24시간 영상 {tot}편의 분위기 <small>막대를 누르면 해당 영상만 본다</small></h3><div class="mbar">{segs}</div>{trend}</div>')
    # 쟁점이 많은 날은 쟁점 위주, 적은 날은 공통된 의견을 더 띄운다 (쟁점 2 -> 공통 1, 쟁점 1 -> 공통 3, 쟁점 0 -> 공통 4)
    dgs = (b.get("disagreements") or [])[:2] if b else []
    ags = sorted((b.get("agreements") or []) if b else [], key=lambda a: -len(a.get("refs") or []))[:{2: 1, 1: 3, 0: 4}[len(dgs)]]
    if dgs:
        dhtml = ""
        for d in dgs:
            boxes = dis_html(d, lambda w: f'<a class="dvc" href="{BASE}#v/{e(w.get("ref"))}">{e(who(w.get("ref"), w.get("channel"), w.get("who")))}</a>', per=2, nsides=2)
            dhtml += f'<div class="dis"><b class="dq">{e(d["topic"])}</b><div class="dvs">{boxes}</div></div>'
        parts.append(f'<div class="dj"><h3>주요 쟁점</h3>{dhtml}</div>')
    if ags:
        bl_ = href("brief/" + b["date"] + "/")
        rows = "".join(f'<a class="dag" href="{bl_}#{"views" if new_brief(b) else "agree"}"><span>{e(a["point"])}</span><small>{len(a.get("refs") or [])}편</small></a>' for a in ags)
        parts.append(f'<div class="dj"><h3>공통된 의견</h3><div class="dags">{rows}</div></div>')
    if parts:
        more = (href("brief/" + b["date"] + "/") + ("#views" if new_brief(b) else "#agree" if b.get("agreements") else "#disagree"), "채널 의견 전체 보기") if b else ""
        blocks.append('<section class="dblk">' + hd("채널들의 시장 판단", "c3", "유튜브는 지금 시장을 이렇게 본다", more) + "".join(parts) + "</section>")

    # 3) 많이 언급된 종목 TOP6
    tb = {}
    for v in day:
        seen = set()
        for row in v.get("stocks") or []:
            if len(row) < 2 or not norm(row[1]) or norm(row[1]) in seen:
                continue
            seen.add(norm(row[1]))
            t = tb.setdefault(norm(row[1]), {"name": canon_stock(row[1]), "n": 0, "ch": set(), "notes": [], "tones": []})
            t["n"] += 1
            t["tones"].append(row[3] if len(row) > 3 else "")
            t["ch"].add(v.get("channel"))
            if len(row) > 2 and row[2]:
                t["notes"].append(row[2])
    dig = {}
    for d in digests.values():
        k = norm(d.get("name"))
        if k not in dig or (d.get("updated") or "") > (dig[k].get("updated") or ""):
            dig[k] = d
    tone_of = {k: d.get("tone") for k, d in dig.items()}
    for bb in sorted(briefs, key=lambda x: x["date"]):  # 최근 브리핑의 그날 평가가 있으면 그걸 쓴다
        for x in bb.get("stocks") or []:
            if x.get("tone"):
                tone_of[norm(x["name"])] = x["tone"]

    def first_sentence(t):
        t = (t or "").strip()
        m = re.match(r"(.+?[다요]\.)(\s|$)", t)
        return m.group(1) if m else t

    top = sorted(tb.items(), key=lambda kv: (-kv[1]["n"], -len(kv[1]["ch"]), kv[1]["name"]))[:6]
    if top:
        cells = ""
        for k, t in top:
            tone, tg_, tb_ = tone_label(t["tones"])  # 최근 24시간 언급 기준 (종목 목록 '일간'과 같은 계산)
            s_ = slug(t["name"])
            link = href("stock/" + quote(s_) + "/") if s_ in man["stock"] else href("stock/?q=" + quote(t["name"]))
            # 카드 한 줄: 종목 종합의 짧은 한 줄(card) → 없으면 요약 첫 문장을 단어 단위로 줄인다 (문장 중간에서 잘리지 않게)
            line = (dig[k].get("card") or first_line(dig[k].get("summary"), 44)) if k in dig else first_line(t["notes"][0] if t["notes"] else "", 44)
            cells += (f'<a class="dstk" href="{link}"><span class="dsn"><b>{e(t["name"])}</b>'
                      + (f'<span class="tone t{e(tone)}" title="최근 24시간 긍정 {tg_} · 부정 {tb_}">{e(tone)}</span>' if tone else "")
                      + '</span><small>' + (" · ".join(f'<span>{k} {n}편</span>' for k, n in (("긍정", tg_), ("부정", tb_)) if n) or f'<span>영상 {t["n"]}편</span>') + '</small>'
                      + (f'<p>{e(line)}</p>' if line else "") + "</a>")
        blocks.append('<section class="dblk">' + hd("많이 언급된 종목", "c4", f"최근 24시간 · 영상 {len(day)}편", (href("stock/"), "종목 페이지로"))
                      + f'<div class="dgrid">{cells}</div></section>')

    # 4) 숫자로 본 시장: 지표 이름이 분명한 것만 (화면에서는 출연자 칸 다음에 온다)
    num_at = len(blocks)
    nb = {}
    seen_ = num_seen(day)
    for v in day:
        for n in v.get("numbers") or []:
            if len(n) < 4:
                continue
            label = (n[3] or "").strip()
            if not label or label in NUM_ETC or not any(c in label for c in CLEAR_NUM) or "불명확" in n[1]:  # 지표 탭에서 '기타'로 빼는 것(시가총액 등)은 홈에도 안 올린다
                continue
            if not num_fits(label, n[2]):  # 이름이 잘못 붙은 숫자 (예: 비트코인 ETF 유출액에 '외국인 순매도')
                continue
            if not num_ok(label, n[1], n[2], n[4] if len(n) > 4 else "", seen_):  # 지표 이름에 비해 말이 안 되는 값 (예: 코스피 지수 50)
                continue
            g = nb.setdefault(label, {"vals": {}, "n": 0})
            g["n"] += 1
            g["vals"].setdefault(num_key(n[1]), []).append((n, v))
    groups = sorted(nb.items(), key=lambda kv: -kv[1]["n"])
    # 급증: 최근 24시간 언급이 평소(그 전 7일 하루 평균)보다 크게 는 지표 3개를 먼저, 그다음 언급 순 3개 (겹치면 다음 순위로)
    day_ids = {vid_of(v.get("url")) for v in day}
    d0 = max((v.get("date") or "" for v in day), default=datetime.datetime.now(KST).date().isoformat())
    b_from = (datetime.date.fromisoformat(d0) - datetime.timedelta(days=7)).isoformat()
    base = label_day_counts([v for k, v in VBYID.items() if k not in day_ids and b_from <= (v.get("date") or "") < d0], b_from)
    surge = []
    for label, g in groups:
        avg = sum(base.get(label, {}).values()) / 7
        if g["n"] >= 3 and g["n"] >= 2 * max(avg, 1):
            surge.append((g["n"] / max(avg, 1), label, avg))
    surge = sorted(surge, key=lambda x: (-x[0], -nb[x[1]]["n"]))[:3]
    if sum(sum(d.values()) for d in base.values()) / 7 < 0.3 * sum(g["n"] for g in nb.values()):
        surge = []  # 비교할 지난 7일 기록이 거의 없으면 급증을 따지지 않는다
    hot = {lb: avg for _, lb, avg in surge}
    pick = [(lb, nb[lb]) for _, lb, _ in surge] + [(lb, g) for lb, g in groups if lb not in hot][:3]
    keep = len(pick) if len(groups) >= 3 else 0
    num_block = ""
    if keep:
        cards = ""
        for label, g in pick:
            vk, lst = max(g["vals"].items(), key=lambda kv: len(kv[1]))
            n, v = lst[0]
            vid = vid_of(v.get("url"))
            # 카드의 주인공은 '어떤 지표가 화제였나'다. 지표 이름을 제목으로, 언급된 값과 설명은 그 아래로
            dr = num_dir(label, n[1], n[2])
            arrow = '<i class="up">▲</i>' if dr == "up" else '<i class="dn">▼</i>' if dr == "dn" else ""
            pill = (f'<span class="cnt hot" title="평소 하루 {hot[label]:.1f}번 언급">급증 · {g["n"]}번</span>' if label in hot
                    else f'<span class="cnt">{g["n"]}번 언급</span>' if g["n"] > 1 else "")
            cards += (f'<a class="dnum{" dhot" if label in hot else ""}" href="{BASE}#numbers/{quote(label)}"><div class="dnh"><b>{e(label)}</b>'
                      + pill + f'</div><span class="dnv">{arrow}{e(n[1])}</span><p>{e(n[2])}</p></a>')
        sub_ = "최근 24시간 · " + ("평소보다 급증한 지표와 많이 언급된 지표" if hot else "영상에서 언급된 수치") + " · 실시간 시세 아님"
        blocks.append('<section class="dblk">' + hd("숫자로 본 시장", "c2", sub_, (BASE + "#numbers", "지표 전체 보기"))
                      + f'<div class="dgrid">{cards}</div></section>')

    # 4-1) 요즘 자주 나온 출연자: 최근 7일, 출연자 페이지가 있는 사람만
    wk_cut = (now - datetime.timedelta(days=7)).strftime("%Y-%m-%d")
    pp = {}
    for v in recent:
        if (v.get("date") or "") < wk_cut:
            continue
        for nm in guests_of(v):
            if nm in (man or {}).get("people", {}):
                x = pp.setdefault(nm, {"n": 0, "vs": []})
                x["n"] += 1
                x["vs"].append(v)
    for x in pp.values():
        x["vs"].sort(key=lambda v: (v.get("ts") or v.get("date") or ""), reverse=True)
        x["last"] = x["vs"][0]
    # 딱지 비교용: 그 전 7일(8~14일 전)에 나온 영상. 하루짜리 흔들림이 아니라 주 단위로 시각이 바뀌었는지 본다
    wk_cut2 = (now - datetime.timedelta(days=14)).strftime("%Y-%m-%d")
    pp_prev = {}
    for v in VBYID.values():
        if wk_cut2 <= (v.get("date") or "") < wk_cut:
            for nm in guests_of(v):
                if nm in pp:
                    pp_prev.setdefault(nm, []).append(v)
    top_p = sorted(pp.items(), key=lambda kv: (-kv[1]["n"], -(int((kv[1]["last"].get("date") or "0").replace("-", "") or 0))))[:6]
    if len(top_p) >= 3:
        cards = ""
        for nm, x in top_p:
            lv, role = x["last"], man["people"][nm].get("role") or ""
            # 한 줄은 출연자 페이지의 '최근 시각'과 같게 (아직 안 만들어졌으면 최근 영상 결론),
            # 딱지는 지난주(8~14일 전) → 최근(최근 3일, 그동안 영상이 없으면 7일) 영상들의 분위기. 점수 평균이라 긍정·부정이 같은 수로 갈리면 중립이 된다
            pv = _PVIEWS.get(nm) or {}
            fresh = vid_of(lv.get("url")) in (pv.get("rids") or (pv.get("key") or [])[:2])
            lpv = person_view(lv, nm)
            txt_ = pv["recent"] if fresh and pv.get("recent") else (lpv[0] if lpv else lv.get("conclusion"))

            d3 = (now - datetime.timedelta(days=3)).strftime("%Y-%m-%d")
            rm = person_mood([w for w in x["vs"] if (w.get("date") or "") >= d3] or x["vs"], nm)
            pm = person_mood(pp_prev.get(nm) or [], nm)
            tag = lambda m_: f'<span class="md m{e(m_)}">{MOOD_LABEL.get(m_)}</span>' if MOOD_LABEL.get(m_) else ""
            marks = (f'<span class="dppm"><small>지난주</small>{tag(pm)}<i>→</i><small>최근</small>{tag(rm)}</span>' if tag(pm) and tag(rm)
                     else f'<span class="dppm"><small>최근</small>{tag(rm)}</span>' if tag(rm) else "")
            same_day = {w.get("channel") for w in x["vs"] if w.get("date") == lv.get("date")} - {lv.get("channel")}
            more_ch = f" 외 {len(same_day)}" if same_day else ""
            cards += (f'<a class="dpp" href="{href("people/" + quote(nm) + "/")}"><div class="dpph"><b>{e(nm)}</b>'
                      + (f'<small>{e(role)}</small>' if role else "") + f'<span class="dppn">{x["n"]}편</span></div>'
                      + f'<p>{e(txt_)}</p>' + f'<div class="dppf">{marks}<span class="dppw">{e(sdate(lv.get("date")))} · {e(lv.get("channel"))}{more_ch}</span></div></a>')
        blocks.insert(num_at, '<section class="dblk">' + hd("요즘 자주 나온 출연자", "c1", "최근 7일 · 지난주 → 최근 시각", (href("people/"), "출연자 전체 보기"))
                      + f'<div class="dppg">{cards}</div></section>')

    # 5) 최신 영상: 카드 모양은 영상 요약 탭과 같다 (화면에서 채운다)
    # 화면에서 다시 그리지만, 자바스크립트를 못 읽는 검색엔진도 영상 페이지 링크를 따라가게 미리 채워 둔다
    def hcard(i, v):
        vid = vid_of(v.get("url"))
        md = vmood_label(v)
        tit = f'<a class="clink" href="{href("v/" + vid + "/")}">{e(v.get("title"))}</a>' if vid else e(v.get("title"))
        return (f'<article class="card" data-i="{i}"><div class="thumb">' + (f'<img src="https://img.youtube.com/vi/{e(vid)}/mqdefault.jpg" alt="" loading="lazy">' if vid else "")
                + f'</div><div class="body"><div class="meta"><b>{e(v.get("channel"))}</b><span>{e((v.get("date") or "").replace("-", "."))}</span>'
                + (f'<span class="md m{e(v.get("mood"))}">{md}</span>' if md else "")
                + f'</div><h2>{tit}</h2><p>{e(v.get("conclusion"))}</p></div></article>')
    blocks.append('<section class="dblk dlatest">' + hd("최근 영상", "c1", "", (BASE + "#videos", "영상 요약 전체 보기"))
                  + '<div class="grid" id="hgrid">' + "".join(hcard(i, v) for i, v in enumerate(recent[:6])) + '</div></section>')

    # 팝업에서 출연자 이름을 출연자 페이지로 잇기 위해, 페이지가 있는 출연자 목록을 넘겨 준다
    blocks.append("<script>window.PEOPLE=" + json.dumps(sorted((man or {}).get("people", {})), ensure_ascii=False) + ";</script>")
    html_ = "<!--DASH:START-->\n" + "\n".join(blocks) + "\n<!--DASH:END-->"
    p = ROOT / "index.html"
    try:
        t = p.read_text(encoding="utf-8")
    except Exception:
        return 0
    if "<!--DASH:START-->" not in t:
        print("index.html에 대시보드 자리(<!--DASH:START-->)가 없어서 홈을 만들지 않았다.")
        return 0
    t2 = re.sub(r"<!--DASH:START-->.*?<!--DASH:END-->", lambda m: html_, t, flags=re.S)
    if t2 == t:
        return 0
    p.write_text(t2, encoding="utf-8")
    return 1


NUM_GUESS = [["신용잔고","신용잔고"],["반대매매","반대매매"],["코스피","코스피 지수"],["코스닥","코스닥 지수"],["나스닥","나스닥 지수"],["S&P","S&P500 지수"],["다우","다우 지수"],["닛케이","닛케이 지수"],["필라델피아","필라델피아 반도체 지수"],["10년","미국 10년물 국채 금리"],["국채","미국 국채 금리"],["기준금리","미국 기준금리"],["달러 인덱스","달러 인덱스"],["환율","원/달러 환율"],["유가","국제유가"],["WTI","국제유가"],["비트코인","비트코인 가격"],["CPI","물가"],["물가","물가"],["실업","고용 지표"],["고용","고용 지표"],["GDP","GDP 성장률"],["PER","PER·PBR"],["PBR","PER·PBR"],["목표가","목표 주가"],["시가총액","시가총액"],["영업이익","기업 실적"],["매출","기업 실적"],["실적","기업 실적"],["상승률","주가 등락률"],["하락폭","주가 등락률"],["급락","주가 등락률"],["급등","주가 등락률"]]
NUM_ETC = ("기타", "주가 등락률", "기업 실적", "목표 주가", "PER·PBR", "시가총액", "기업가치")


def num_guess(note, val, label):
    """지표 탭(index.html)의 guess()와 같은 규칙으로 숫자의 지표 이름을 정한다."""
    def flow(who):
        if re.match(r"^\s*-", val or ""):
            return who + " 순매도"
        a = re.findall(r"순매도|매도|팔았|팔고|순매수|매수|사들", note or "")
        return who + ((" 순매도" if re.search(r"도|팔", a[-1]) else " 순매수") if a else " 매매")
    m = re.match(r"^(외국인|기관|개인) 순매매$", label or "")
    if m:
        return flow(m.group(1))
    if label and label != "기타":
        return label
    t = (note or "") + " " + (val or "")
    w = re.search(r"(외국인|기관|개인)[^.]{0,40}(매도|매수|순매)", t)
    if w:
        return flow(w.group(1))
    return next((l for k, l in NUM_GUESS if k in t), "기타")


def label_day_counts(vs, since):
    """{지표 이름: {날짜: 언급 수}} (since 이후, 지표 탭과 같은 이름 규칙)"""
    H = {}
    for v in vs:
        d = v.get("date") or ""
        if d < since:
            continue
        for n in v.get("numbers") or []:
            if len(n) < 3:
                continue
            lb = num_guess(n[2], n[1], n[3] if len(n) > 3 else "")
            H.setdefault(lb, {})
            H[lb][d] = H[lb].get(d, 0) + 1
    return H


def vsort(vs):
    """영상 목록을 올라온 시각 순(최신 먼저)으로. 홈 최근 영상(미리 채운 것)과 vlite.js가 같은 순서여야 카드 번호가 맞는다."""
    return sorted(vs, key=lambda v: v.get("ts") or v.get("date") or "", reverse=True)


def write_light_videos():
    """홈이 처음에 받는 영상 데이터를 가볍게: 상세 요약(parts, 전체의 절반)을 뺀 vlite.js와, 팝업을 열 때 받는 vparts.js로 나눈다.
    원본 videos.js는 그대로 둔다 (요약 저장·페이지 만들기는 계속 videos.js를 쓴다)."""
    vs = vsort(read_const(ROOT / "videos.js", "VIDEOS", []))
    if not vs:
        return
    lite, parts = [], {}
    for v in vs:
        w = {k: x for k, x in v.items() if k != "parts"}
        vid = vid_of(v.get("url"))
        if v.get("parts") and vid:
            parts[vid] = v["parts"]
        lite.append(w)
    js = lambda o: json.dumps(o, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    (ROOT / "vlite.js").write_text("const VIDEOS=" + js(lite) + ";\n", encoding="utf-8")
    (ROOT / "vparts.js").write_text("window.VPARTS=" + js(parts) + ";\n", encoding="utf-8")
    # 지표 탭의 '지난주·지난달 대비'와 급증 계산용: 사이트 데이터(최신 240편)보다 오래된 영상의 지표 언급 수만 날짜별로 (최근 62일)
    ids = {vid_of(v.get("url")) for v in vs}
    since = (datetime.datetime.now(KST).date() - datetime.timedelta(days=62)).isoformat()
    old = [v for k, v in VBYID.items() if k not in ids]
    # 지표마다 '요즘 왜 많이 나오나' 한 줄 (summarize.py가 state.json에 만들어 둔 것)
    try:
        why = (json.loads((ROOT / "state.json").read_text(encoding="utf-8")).get("nmwhy") or {}).get("items") or {}
    except Exception:
        why = {}
    (ROOT / "nmhist.js").write_text("window.NMHIST=" + js(label_day_counts(old, since)) + ";window.NMWHY=" + js(why) + ";\n", encoding="utf-8")


# ---------- 사이트 소개, 개인정보처리방침 ----------
INFO_DATE = "2026-12-13"


def build_info_pages():
    try:
        chans = [c.get("name") for c in json.loads((ROOT / "channels.json").read_text(encoding="utf-8")) if c.get("name")]
    except Exception:
        chans = []
    ch_list = "".join(f"<li>{e(c)}</li>" for c in chans) or "<li>채널 목록을 불러오지 못했다.</li>"
    mail = f'<a href="mailto:{e(CONTACT)}">{e(CONTACT)}</a>'

    def doc(title, sections):
        return ('<div class="brief infodoc"><h1 style="margin-top:0">' + e(title) + "</h1>"
                + "".join(f'<h2 class="bt c1">{h}</h2>{b}' for h, b in sections) + "</div>")

    about = doc("사이트 소개", [
        ("어떤 곳인가", f"<p>{e(SITE_NAME)}은 인기 경제 유튜브 채널의 영상을 요약하고, 여러 채널의 이야기를 하루와 한 주 단위로 모아 비교해 보여 주는 곳이다. "
                    "경제 유튜브는 하루에도 수십 편이 올라와 다 볼 수가 없다. 그래서 오늘 여러 채널이 무엇에 같은 말을 했고 무엇에서 의견이 갈렸는지, 몇 분 안에 파악할 수 있게 만드는 게 목표다.</p>"),
        ("운영자", "<p>경제 유튜브를 매일 챙겨 보는 개인 투자자가 2026년 11월부터 운영하고 있다. 코로나 시기에 주식을 처음 시작했고, 투자 공부는 대부분 경제 유튜브로 했다. 지금도 출퇴근길과 주말마다 챙겨 보는 채널이 있다. "
                 "그러다 보니 영상 하나하나보다 '여러 사람이 같은 날 어떻게 다르게 보는지'가 더 궁금해져서 이 사이트를 만들었다. "
                 "주간 브리핑과 일부 일간 브리핑에는 운영자가 직접 쓴 '편집자 한마디'가 붙는다.</p>"),
        ("여기서만 볼 수 있는 것", "<ul class=\"kp\"><li><b>공통된 시각과 엇갈린 시각</b>: 같은 날 여러 채널이 한 말을 나란히 놓고, 어디서 같고 어디서 갈렸는지 정리한다.</li>"
                             "<li><b>종목별 의견 비교</b>: 한 종목을 두고 채널마다 어떻게 봤는지, 언급이 언제 늘고 줄었는지 보여 준다. 최근 한 달 동안 그 종목에 있었던 일(지난 이슈)과 출연자들이 말한 목표주가 같은 숫자도 모은다. 숫자는 그 영상의 실제 발언에 같은 숫자가 있는 것만 싣는다.</li>"
                             "<li><b>출연자별 발언 기록</b>: 자주 나오는 전문가가 최근 어떤 말을 해 왔는지 날짜순으로 모은다.</li>"
                             "<li><b>숫자·지표 모음</b>: 방송에서 나온 지수, 금리, 환율 같은 숫자를 지표별로 모아 추이를 본다.</li></ul>"),
        ("유튜브 온도란", "<p id=\"temp\">경제 유튜브들이 지금 시장을 얼마나 낙관하는지를 0~100도로 나타낸 숫자다. 그날 올라온 영상마다(아침처럼 그날 영상이 5편이 안 되면 최근 24시간 영상) 앞으로의 전망과 권하는 행동을 보고 강한 긍정·약한 긍정·중립·약한 부정·강한 부정 다섯 단계로 나눈 뒤, "
                    "100·75·50·25·0점으로 놓고 평균을 낸다. 화면의 긍정·중립·부정 표시는 이 다섯 단계를 세 단계로 묶은 것이다. 50도보다 높으면 낙관하는 영상이 더 많다는 뜻이다.</p>"
                    "<ul class=\"kp\"><li>영상 수만 세며, 채널 크기나 조회수로 가중치를 주지 않는다.</li><li>영상이 5편 미만이면 온도를 내지 않는다.</li>"
                    "<li>유튜브의 분위기일 뿐 시장 예측이 아니다. 유튜브가 한쪽으로 크게 쏠렸을 때를 알아차리는 참고 지표로 보면 된다.</li></ul>"),
        ("긍정·중립·부정은 이렇게 나눈다", "<p>영상마다, 그리고 영상에서 다룬 종목마다 AI가 출연자의 말을 읽고 앞으로를 어떻게 보는지 나눈다.</p>"
                    "<ul class=\"kp\"><li><b>긍정</b>: 매수·보유를 권하거나 상승, 저평가, 실적 개선을 말한 경우.</li>"
                    "<li><b>부정</b>: 매도·비중 축소를 권하거나 하락, 고평가, 위험을 강조한 경우.</li>"
                    "<li><b>중립</b>: 예시로 이름만 나왔거나, 좋고 나쁨을 비슷하게 말했거나, 판단을 미룬 경우.</li></ul>"
                    "<p>종목 페이지의 긍정·부정 숫자는 영상 하나당 한 번만 센다. 같은 영상에서 여러 번 말해도 한 번이다.</p>"),
        ("다루는 채널", f"<ul class=\"kp\">{ch_list}</ul><p>구독자가 많고 꾸준히 영상을 올리는 경제·투자 채널을 고른다. 3분이 안 되는 짧은 영상과 경제·투자와 관련 없는 영상은 제외한다. 채널은 앞으로 늘어날 수 있다.</p>"),
        ("볼 수 있는 것", "<ul class=\"kp\"><li><b>홈</b>: 지금 시장 요약, 채널들의 분위기와 쟁점, 많이 언급된 종목과 숫자를 한눈에 본다.</li>"
                     "<li><b>브리핑</b>: 하루와 한 주의 영상을 종합한 시장 브리핑이다.</li>"
                     "<li><b>영상 요약</b>: 영상마다 한 줄 결론, 장면별 핵심 내용, 언급된 종목과 숫자를 정리하고, 해당 장면으로 바로 가는 시간 링크를 단다.</li>"
                     "<li><b>종목</b>: 여러 영상에서 언급된 종목을 모아 채널들의 시각을 비교한다.</li>"
                     "<li><b>출연자</b>: 여러 번 출연한 전문가의 최근 발언을 모아 본다.</li>"
                     "<li><b>숫자·지표</b>: 영상에서 언급된 지표와 수치를 모아 본다.</li></ul>"),
        ("AI와 운영자가 하는 일", "<p>새 영상은 2시간마다 자동으로 찾아 Google의 AI(Gemini)로 요약하고, 브리핑과 종목 정리도 AI가 영상 요약들을 모아 만든다. "
                           "운영자는 다룰 채널과 요약 기준을 정하고, 잘못된 요약이나 이름 표기를 바로잡고, 브리핑에 직접 쓴 의견을 덧붙인다.</p>"),
        ("원본 존중과 저작권", "<ul class=\"kp\"><li>영상의 자막이나 대사를 그대로 옮기지 않고, 내용을 짧게 요약한다.</li>"
                           "<li>모든 요약에는 채널 이름과 원본 영상 링크를 달고, 영상은 YouTube 공식 플레이어로 보여 준다.</li>"
                           "<li>영상과 썸네일의 저작권은 각 채널에 있다. 채널이 삭제를 요청하면 바로 내린다.</li></ul>"),
        ("꼭 알아 둘 점", "<ul class=\"kp\"><li>AI가 만든 요약이라 내용이 틀리거나 빠질 수 있다. 중요한 내용은 원본 영상에서 확인해야 한다.</li>"
                      "<li>이 사이트의 내용은 투자 권유가 아니다. 숫자는 영상 속 출연자가 말한 것이며 실시간 시세가 아니다.</li></ul>"),
        ("함께 보는 곳", '<p>매일 브리핑은 <a href="https://t.me/marketraven" target="_blank" rel="noopener">텔레그램 채널</a>로도 받아 볼 수 있다. 사이트에 쌓인 내용 중 하나를 골라 깊게 들여다보는 글은 <a href="https://blog.naver.com/marketraven" target="_blank" rel="noopener">네이버 블로그</a>에 쓴다.</p>'),
        ("문의와 오류 신고", f"<p>잘못된 요약, 삭제 요청, 제안은 {mail}로 보내 주면 확인하고 고친다.</p>"
                          "<ul class=\"kp\"><li>요약이 원본 영상과 다르면 원본에 맞게 고치고, 고칠 수 없으면 요약을 내린다.</li>"
                          "<li>숫자나 출연자 이름·소속이 틀리면 바로잡고, 같은 실수가 반복되지 않게 정리 기준을 고친다.</li>"
                          "<li>채널이 요청하면 그 채널의 요약을 사이트에서 내린다.</li></ul>"),
    ])
    privacy = doc("개인정보처리방침", [
        ("1. 수집하는 개인정보", "<p>이 사이트는 회원가입이나 로그인 기능이 없고, 방문자의 이름·연락처 같은 개인정보를 직접 수집하지 않는다.</p>"),
        ("2. 자동으로 기록될 수 있는 정보", "<p>사이트는 GitHub Pages에서 운영된다. GitHub는 보안과 서비스 운영을 위해 방문자의 IP 주소 등 접속 기록을 남길 수 있으며, "
                                   "이는 GitHub의 개인정보 정책을 따른다. 운영자는 이 기록을 따로 받거나 보관하지 않는다.</p>"),
        ("3. 외부에서 불러오는 콘텐츠", "<p>영상 썸네일은 YouTube(Google) 서버에서, 글꼴은 jsDelivr에서, 화면 위쪽의 해외 시세 띠는 TradingView에서 불러온다. 영상 요약 페이지에는 YouTube 플레이어가 들어 있어, 페이지를 열거나 영상을 재생하면 YouTube가 쿠키를 쓰고 접속 정보를 받을 수 있다. "
                                 "이 부분에는 YouTube(Google)의 개인정보 정책이, 시세 띠에는 TradingView의 개인정보 정책이 적용된다.</p>"),
        ("4. 쿠키와 브라우저 저장 공간", "<p>방문 통계를 위해 Google 애널리틱스 쿠키를 쓴다(5번 참고). 그 밖에 화면 설정 같은 편의 기능을 위해 브라우저 저장 공간을 쓸 수 있으나, 그 내용은 방문자의 브라우저에만 남고 운영자에게 전송되지 않는다. 쿠키는 브라우저 설정에서 거부하거나 지울 수 있다.</p>"),
        ("5. 방문 통계와 광고", "<p>이 사이트는 방문자 수와 많이 본 페이지를 파악하기 위해 Google 애널리틱스를 쓴다. Google 애널리틱스는 쿠키로 방문한 페이지, 머문 시간, 대략적인 지역, 기기와 브라우저 종류 같은 정보를 모으며, "
                             "운영자는 개인을 알아볼 수 없는 통계 형태로만 본다. 수집된 정보는 Google의 정책에 따라 처리된다. 수집을 원하지 않으면 "
                             '<a href="https://tools.google.com/dlpage/gaoptout" target="_blank" rel="noopener">Google 애널리틱스 차단 브라우저 부가기능</a>을 쓰거나 쿠키를 거부하면 된다.</p>'
                             "<p>앞으로 Google 애드센스(광고)를 도입할 수 있다. 도입하면 Google을 비롯한 제3자 공급업체가 쿠키를 사용해 방문자의 이 사이트 및 다른 사이트 방문 기록을 바탕으로 광고를 게재할 수 있다. 맞춤 광고는 "
                             '<a href="https://adssettings.google.com" target="_blank" rel="noopener">Google 광고 설정</a>에서 끌 수 있다. 도입할 때 이 문서를 고친다.</p>'),
        ("6. 문의", f"<p>개인정보와 관련한 문의는 {mail}로 보내 주면 된다.</p>"),
        ("7. 시행일", f"<p>이 방침은 {e(kdate(INFO_DATE))}부터 적용한다. 내용이 바뀌면 이 페이지에 알린다.</p>"),
    ])
    n = write("about", page("about/", "사이트 소개", f"{SITE_NAME}은 인기 경제 유튜브 채널의 영상을 AI가 요약하고 하루와 한 주 단위로 종합해 보여 주는 곳이다.", about, kind="list", nav_on=""))
    n += write("privacy", page("privacy/", "개인정보처리방침", f"{SITE_NAME}의 개인정보처리방침이다.", privacy, kind="list", nav_on=""))
    return n


# ---------- 영상별 개별 페이지 ----------
MOOD_LABEL = {"낙관": "긍정", "중립": "중립", "비관": "부정"}


def vmood_label(v):
    """영상 딱지 이름. 출연자 의견이 반반으로 갈린 영상은 '혼재'."""
    return "혼재" if v.get("mixed") else MOOD_LABEL.get(v.get("mood"))


SPK3 = {"강한긍정": "낙관", "약한긍정": "낙관", "중립": "중립", "약한부정": "비관", "강한부정": "비관"}


def spk_tag(v, nm):
    """출연자 이름 옆 작은 딱지 (출연자별 판단을 따로 저장한 새 영상만)."""
    if not v.get("pm"):
        return ""
    m = next((SPK3.get(x[2]) for x in v.get("speakers") or [] if len(x) > 2 and x[0] == nm), None)
    return f'<span class="pmd m{m}">{MOOD_LABEL[m]}</span>' if m else ""


def related_videos(v, pool, n=4):
    """같은 종목(가장 중요), 같은 키워드, 같은 날 다른 채널을 기준으로 이어서 볼 영상을 고른다."""
    me = vid_of(v.get("url"))
    stocks = {norm(r[1]) for r in v.get("stocks") or [] if len(r) > 1 and norm(r[1])}
    tags = set(v.get("tags") or [])
    d0 = v.get("date") or ""
    try:
        day0 = datetime.date.fromisoformat(d0)
    except Exception:
        day0 = None
    scored = []
    for k, w in pool.items():
        if k == me:
            continue
        sc = 3 * len(stocks & {norm(r[1]) for r in w.get("stocks") or [] if len(r) > 1}) + len(tags & set(w.get("tags") or []))
        if w.get("date") == d0 and w.get("channel") != v.get("channel"):
            sc += 1
        if sc <= 0:
            continue
        try:
            gap = abs((datetime.date.fromisoformat(w.get("date")) - day0).days) if day0 else 30
        except Exception:
            gap = 30
        if gap > 14:
            continue
        scored.append((sc - gap * 0.15, w.get("date") or "", w))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [w for _, _, w in scored[:n]]


# 언급된 종목·숫자가 많으면 앞에서 몇 개만 보이고 '더 보기'로 접는다 (PC 6개, 모바일 4개)
MORE_JS = ('document.querySelectorAll("[data-more]").forEach(function(box){var lim=matchMedia("(max-width:600px)").matches?4:6,'
           'it=[].slice.call(box.children);if(it.length<=lim)return;it.slice(lim).forEach(function(x){x.hidden=true});'
           'var b=document.createElement("button");b.type="button";b.className="nmore";b.textContent="더 보기 (+"+(it.length-lim)+")";'
           'b.onclick=function(){it.forEach(function(x){x.hidden=false});b.remove()};box.after(b)});')


def kw_bold(x):
    """'시총 증발: 설명…' 처럼 앞에 붙은 짧은 키워드는 굵게"""
    x = x or ""
    m = re.search(r"[:：]", x)
    if m and 0 < m.start() < 40:
        return f"<b>{e(x[:m.start() + 1])}</b> {e(x[m.start() + 1:].strip())}"
    return e(x)


def same_day_compare(vid, v, b, F):
    """같은 날 다른 채널은: 이 영상 의견은 위에 요약돼 있으니 빼고, 다른 채널 의견만 상자로 짧게 보여 준다.
    자세한 비교는 브리핑으로 넘긴다."""
    if not b:
        return ""
    out = []
    for x in b.get("disagreements") or []:
        vs = x.get("views") or []
        if any(w.get("ref") == vid for w in vs):
            others = [w for w in vs if w.get("ref") != vid][:2]
            if others:
                out.append(f'<b class="dq">{e(x["topic"])}</b><div class="sdc">'
                           + "".join(f'<div class="dv"><span>{e(w["view"])}</span>{F.hv(w.get("ref"), who(w.get("ref"), w.get("channel"), w.get("who")))}</div>' for w in others)
                           + "</div>")
    for a in b.get("agreements") or []:
        refs = list(dict.fromkeys(a.get("refs") or []))
        if vid in refs and len(refs) > 1:
            out.append(f'<b class="dq">공통된 시각</b><div class="sdc"><div class="dv agv"><span>{e(a["point"])}</span>{F.rel([r for r in refs if r != vid])}</div></div>')
            break
    if not out:
        return ""
    return sect("같은 날 다른 채널은", "", "".join(out[:3]) + f'<p class="vnote" data-nosnippet><a href="{href("brief/" + b["date"] + "/")}">이날 브리핑에서 전체 비교 보기 →</a></p>', "c3")


def build_video_pages(V, man, briefs, stock_slug, mark, people_set=()):
    bmap = {b["date"]: b for b in briefs}
    brief_dates = {b["date"] for b in briefs} | set(man["brief"])
    changed = 0
    for vid, v in V.items():
        F = Frag(V)
        yt = f"https://www.youtube.com/watch?v={vid}"

        def tlink(t):
            return f'<a class="tm" href="{yt}&t={secs(t)}s" data-s="{secs(t)}" target="_blank" rel="noopener">▶ {e(t)}</a>' if t else ""

        mood = vmood_label(v)
        parts = "".join(
            f'<h2 class="bt c1">{e(p_.get("t"))}</h2><div class="bsb">'
            + "".join(f'<p class="vrow vpt"><span>{kw_bold(x)}</span><span class="rt">{tlink(t)}</span></p>' for t, x in p_.get("items") or []) + "</div>"
            for p_ in v.get("parts") or [])
        # 같은 종목이 여러 번 나오면 한데 모으고, 종목 이름은 첫 줄에만 쓴다
        sgrp = {}
        for r in v.get("stocks") or []:
            if len(r) > 1:
                sgrp.setdefault(norm(r[1]), []).append(r)
        stocks = "".join(
            f'<p class="vrow"><b class="vsn">'
            + ("" if j else (f'<a href="{href("stock/" + quote(stock_slug[norm(r[1])]) + "/")}">{e(r[1])}</a>' if norm(r[1]) in stock_slug else e(r[1])))
            + f'</b><span>{e(r[2] if len(r) > 2 else "")}</span><span class="rt">{tlink(r[0])}</span></p>'
            for rs in sgrp.values() for j, r in enumerate(rs))
        nums = "".join(
            # 지표 이름과 숫자를 왼쪽에, 영상에서 어떤 맥락으로 나왔는지를 오른쪽에
            (lambda lb: f'<p class="vrow vnum"><span class="vsn">' + (f'<b>{e(lb)}</b><small>{e(r[1])}</small>' if lb != "기타" else f'<b>{e(r[1])}</b>')
             + f'</span><span>{e(r[2])}</span><span class="rt">{tlink(r[0])}</span></p>')(num_guess(r[2], r[1], r[3] if len(r) > 3 else ""))
            for r in v.get("numbers") or [] if len(r) > 2)
        tags = "".join(f'<a class="vkw" href="{BASE}#videos/kw/{quote(t)}">#{e(t)}</a>' for t in v.get("tags") or [])
        rel = related_videos(v, V)[:3]
        d = v.get("date") or ""
        gs = guests_of(v)
        plinks = ", ".join(
            (f'<a class="plk" href="{href("people/" + quote(nm) + "/")}">{e(p_.strip())}</a>' if nm in people_set else e(p_.strip())) + spk_tag(v, nm)
            for p_ in (v.get("people") or "").split(",") if p_.strip() for nm in [(p_.strip().split() or [""])[0]])
        # 시간 버튼을 누르면 새 창 대신 위쪽 플레이어가 그 시간부터 재생한다 (Ctrl·⌘ 클릭은 새 창)
        seek_js = ('<script>document.addEventListener("click",function(e){var a=e.target.closest&&e.target.closest(".vpage a.tm[data-s]");'
                   'if(!a||e.ctrlKey||e.metaKey||e.shiftKey||e.button)return;var f=document.querySelector(".vhero iframe");if(!f)return;e.preventDefault();'
                   f'f.src="https://www.youtube.com/embed/{vid}?start="+a.dataset.s+"&autoplay=1&rel=0";'
                   'var top=document.querySelector(".vtop");if(top)top.scrollIntoView({behavior:"smooth",block:"start"});});'
                   # 다른 페이지의 시간 링크(…/v/영상/#t=초, 예전 링크는 ?t=초)로 들어오면 그 시간부터 재생할 준비를 하고 플레이어로 스크롤.
                   # #t= 를 쓰는 건 검색엔진이 # 뒤를 무시해서, 시간마다 다른 주소로 읽으러 오지 않게 하려는 것이다
                   '(function(){var t=parseInt((location.hash.match(/^#t=(\\d+)/)||[])[1]||new URLSearchParams(location.search).get("t")||"",10);if(!(t>0))return;var f=document.querySelector(".vhero iframe");'
                   f'if(f){{f.removeAttribute("loading");f.src="https://www.youtube.com/embed/{vid}?start="+t+"&autoplay=1&rel=0";}}'
                   'var top=document.querySelector(".vtop");if(top)setTimeout(function(){top.scrollIntoView({block:"start"})},50);})();'
                   + MORE_JS + '</script>')
        body = (f'<div class="brief vpage">'
                + f'<div class="vtop"><div class="vmeta"><b>{e(v.get("channel"))}</b><span>{e(kdate(d))}</span>'
                + (f'<a href="{href("brief/" + d + "/")}">이날 {blabel(d)} →</a>' if d in brief_dates else "") + '<button class="vshr" data-share type="button">공유</button>' + f'</div><h1 class="vh1">{e(v.get("title"))}</h1>'
                + f'<div class="vhero"><iframe src="https://www.youtube.com/embed/{e(vid)}?rel=0" title="{e(v.get("title"))}" loading="lazy" allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture" allowfullscreen></iframe></div>'
                + f'<div class="vbtns"><a class="vyt" href="{yt}" target="_blank" rel="noopener">▶ 유튜브에서 보기</a><button class="vshr2" data-share type="button">공유</button></div></div>'
                + f'<div class="digest"><div class="dh"><b>한 줄 결론</b>' + (f'<span class="md m{e(v.get("mood"))}">{e(mood)}</span>' if mood else "")
                + (f'<span>출연 {plinks}</span>' if v.get("people") else "") + f'</div><p>{e(v.get("conclusion"))}</p></div>'
                + (f'<div class="bsec">{parts}</div>' if parts else "")
                + same_day_compare(vid, v, bmap.get(d), F)
                + sect("언급된 종목", len(sgrp), stocks and f'<div data-more>{stocks}</div>', "c4")
                + sect("언급된 숫자", len(v.get("numbers") or []), nums and f'<div data-more>{nums}</div><p class="vnote" data-nosnippet>영상 속 출연자가 말한 수치이며 실시간 시세가 아니다.</p>', "c2")
                + (f'<div class="vtags">{tags}</div>' if tags else "")
                + sect("이어서 볼 영상", len(rel), rel and '<div class="grid bvgrid rvgrid">' + "".join(F.card(w) for w in rel) + "</div>", "")
                + "</div>" + F.templates() + seek_js)
        items = [x for p_ in v.get("parts") or [] for _, x in p_.get("items") or []]
        # 검색 결과 설명: '채널 영상 요약'이 앞에 오게 해서 검색어와 맞추고, 결론과 핵심 내용을 잇는다
        desc = desc_of(f"{v.get('channel')} 영상 요약." + (f" 출연 {', '.join(gs[:2])}." if gs else ""), v.get("conclusion"), *items[:2])
        # 유튜브 제목을 그대로 쓰면 원본 영상과 겨루게 된다. '출연자 직함: 결론 요약 | 채널' 모양으로 쓴다
        st_ = short_title(v.get("title"))
        rl_ = [nm + (f" {split_role(role_of(nm, [v]))[0]}" if split_role(role_of(nm, [v]))[0] else "") for nm in gs[:2]]
        core = re.split(r"(?<=[다요])[.。]\s*|,\s*|으며\s|하며\s|지만\s", (v.get("conclusion") or "").strip())[0].rstrip(".")
        core = v.get("hook") or (core if len(core) <= 28 else core[:28].rsplit(" ", 1)[0] + "…")
        title = (f"{' · '.join(rl_)}: " if rl_ else "") + (f"{core} 영상 요약" if core else f"{st_} 요약") + f' | {v.get("channel")}'
        c = write(f"v/{vid}", page(f"v/{vid}/", title, desc, body, date=d, nav_on="videos", tab_title=title, image=f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg", extra_ld=video_ld(v, vid), noindex=VIDEO_NOINDEX,
                                   crumb=(" · ".join(gs[:2]) or v.get("channel") or "") + " 영상 요약"))
        changed += c
        mark("video", vid, c, {"title": (v.get("title") or "")[:80], "date": d, "ts": v.get("ts") or "", "ch": v.get("channel") or "", "desc": desc})
    return changed


# ---------- 출연자 페이지 ----------
# 영상 제목에 이름이 나온 사람만 출연자로 본다 (진행자·앵커는 보통 제목에 이름이 없다).
# 제목에 이름이 나온 영상이 2편 이상이면 출연자 페이지를 만든다 (1편짜리는 내용이 얇아 만들지 않는다).
PEOPLE_MIN = 2
# 내용이 얇은 페이지는 사이트에는 두되 검색엔진에는 색인하지 말라고 표시한다 (사이트맵에서도 뺀다)
THIN_STOCK = 6   # 언급 영상이 이보다 적은 종목 페이지는 검색에서 뺀다. 그 이상이어도 심층 정리가 만들어진 종목만 내놓는다 (noindex·사이트맵 제외)
THIN_PEOPLE = 6  # 출연 영상이 이보다 적은 출연자 페이지도 같은 방식으로 검색에서 뺀다
# 영상 한 편 요약 페이지(/v/)는 검색에서 뺀다. 구글이 '유튜브 영상 요약본'이 수백 개인 사이트로 보고 사이트 전체를 낮게 평가해서다.
# 페이지는 그대로 보이고 링크도 살아 있다. 검색은 여러 채널을 모은 브리핑·종목·출연자·특집 페이지에 집중시킨다. 다시 열려면 False로.
VIDEO_NOINDEX = True
THIN_BRIEF = 4   # 종합한 영상이 이보다 적은 일간 브리핑
ROLE_RE = re.compile(r"(대표이사|대표|부사장|사장|회장|단장|교수|기자|센터장|본부장|연구위원|전문위원|위원장|위원|애널리스트|이코노미스트|팀장|부장|실장|소장|원장|이사|전무|상무|박사|작가|변호사|세무사|회계사|PD|CIO|CEO|파트너|매니저|수석|부대표|운용역|트레이더)")


# 채널 대표 출연자: 제목에 이름이 없어도 그 채널 영상 대부분에 나오는 사람 (예: 체슬리TV의 박세익 대표)
# 자동으로 찾지만, 꼭 넣거나 빼야 할 사람은 아래에 직접 적는다.
CHANNEL_FALLBACK = {"채국장": ["채국장"], "에디": ["에디"], "미주은": ["미주은"], "소수몽키": ["소수몽키"], "전인구경제연구소": ["전인구"], "김작가": ["김작가"]}  # 다른 출연자가 없을 때만 출연자로 치는 채널 주인
CHANNEL_MAIN = {"체슬리TV": ["박세익"], "증시각도기TV": ["곽상준"], "채국장": ["채국장"], "전인구경제연구소": ["전인구"], "김작가": ["김작가"], "에디": ["에디"], "미주은": ["미주은"], "소수몽키": ["소수몽키"]}      # 채널 이름(일부만 맞아도 된다): [출연자] (항상 출연자로 본다)
NOT_GUEST = {"진행자", "앵커", "기자"}        # 출연자로 보지 않을 이름 (진행자 등)
MAIN_SHARE, MAIN_MIN = 0.5, 3                 # 채널 영상의 절반 이상, 3편 이상에 나오고 어느 제목에든 이름이 한 번은 나온 사람
_MAIN = {}
_MC = {}   # 채널별 진행자 (summarize.py가 영상의 hosts 칸에 옮겨 둔 이름). 예전 영상에 남아 있어도 출연자로 치지 않는다


def _names(v):
    return [n for n in ((p_.strip().split() or [""])[0] for p_ in (v.get("people") or "").split(",")) if re.fullmatch(r"[가-힣]{2,4}", n)]


def find_channel_main(V):
    """채널마다 대표 출연자를 찾는다. 결과는 guests_of 가 쓴다."""
    from collections import Counter
    by_ch, in_title = {}, set()
    for v in V.values():
        by_ch.setdefault(v.get("channel") or "", []).append(v)
        for n in _names(v):
            if n in (v.get("title") or ""):
                in_title.add(n)
    _MAIN.clear()
    _MC.clear()
    for v in V.values():
        for x in (v.get("hosts") or "").split(","):
            n = (x.strip().split() or [""])[0]
            if n:
                _MC.setdefault(v.get("channel") or "", set()).add(n)
    for ch, vs in by_ch.items():
        c = Counter(n for v in vs for n in set(_names(v)))
        main = [n for n, k in c.items() if k >= MAIN_MIN and k / len(vs) >= MAIN_SHARE and n in in_title and n not in NOT_GUEST
                and n not in _MC.get(ch, set())]
        main += [n for k, ns in CHANNEL_MAIN.items() if k.lower() in ch.lower().replace(" ", "") for n in ns if n not in main]
        if main:
            _MAIN[ch] = set(main)
    if _MAIN:
        print("채널 대표 출연자: " + ", ".join(f"{ch}({'·'.join(sorted(ns))})" for ch, ns in _MAIN.items()))


def guests_of(v):
    """출연자 목록: 영상 제목에 이름이 들어간 사람 + 그 채널의 대표 출연자."""
    t = v.get("title") or ""
    main = _MAIN.get(v.get("channel") or "", set())
    mc = _MC.get(v.get("channel") or "", set())
    out = []
    for nm in _names(v):
        if (nm in t or nm in main) and nm not in NOT_GUEST and nm not in mc and nm not in out:
            out.append(nm)
    # 진행자형 채널 주인(채국장 등)은 다른 출연자가 있으면 빼고, 혼자 나온 영상에서만 출연자로 친다
    fb = {n for k, ns in CHANNEL_FALLBACK.items() if k in (v.get("channel") or "").replace(" ", "") for n in ns}
    if fb and any(n not in fb for n in out):
        out = [n for n in out if n not in fb]
    return out


P_S5 = {"강한긍정": 100, "약한긍정": 75, "중립": 50, "약한부정": 25, "강한부정": 0}
P_S3 = {"낙관": 75, "중립": 50, "비관": 25}


def person_view(v, nm):
    """이 영상에서 이 사람의 의견: (한 줄, 점수) 또는 None. summarize.py의 person_view와 같은 규칙.
    출연자별 의견이 있으면 그것, 출연자 3명 이상 패널 토론인데 이 사람 의견을 못 가렸으면 None, 그 밖에는 영상 결론."""
    for x in v.get("speakers") or []:
        if x and x[0] == nm:
            return x[1], P_S5.get(x[2])
    n_ = panel_size(v)
    if (n_ >= 3 or (n_ == 2 and DEBATE_RE.search(v.get("title") or ""))) and not (nm in _MAIN.get(v.get("channel") or "", set()) and not any(k in (v.get("channel") or "").replace(" ", "") for k in CHANNEL_FALLBACK)):
        return None  # (자기 채널 방송을 이끄는 박세익·곽상준은 여러 명이 나와도 영상 결론을 그 사람 시각으로 본다)
    return v.get("conclusion"), P_S5.get(v.get("mood5"), P_S3.get(v.get("mood")))


DEBATE_RE = re.compile(r"\bvs\b|VS|Vs|토론|맞짱|격돌|대결|끝장|반박|정반대|의견\s?충돌")


def panel_size(v):
    """출연자 칸에 적힌 사람 수 (진행자 제외). summarize.py의 panel_size와 같은 규칙.
    채국장·전인구처럼 자기 채널에서 게스트를 부르면 진행자가 되는 사람은, 다른 출연자가 있을 때 세지 않는다."""
    mc = _MC.get(v.get("channel") or "", set())
    ns = [x.strip().split()[0] for x in re.split(r"[,·]", str(v.get("people") or "")) if x.strip()]
    ns = [n for n in ns if n not in mc]
    chn = (v.get("channel") or "").replace(" ", "")
    fb = {n for k, hs in CHANNEL_FALLBACK.items() if k in chn for n in hs}
    if fb and any(n not in fb for n in ns):
        ns = [n for n in ns if n not in fb]
    return len(ns)


def person_mood(vs, nm):
    """여러 영상에서 이 사람 의견의 분위기 (점수 평균: 62.5 이상 낙관, 37.5 이하 비관)"""
    c = [x[1] for x in (person_view(v, nm) for v in vs) if x and x[1] is not None]
    if not c:
        return ""
    t = sum(c) / len(c)
    return "낙관" if t >= 62.5 else "비관" if t <= 37.5 else "중립"


def mood_of(vs):
    """여러 영상을 묶은 분위기: 온도와 같은 점수의 평균으로 정한다 (62.5 이상 긍정, 37.5 이하 부정, 그 사이 중립).
    긍정 2편·부정 2편처럼 갈리면 중립이 된다."""
    t = temp_of(vs) if len(vs) >= 5 else None
    if t is None:
        S5 = {"강한긍정": 100, "약한긍정": 75, "중립": 50, "약한부정": 25, "강한부정": 0}
        S3 = {"낙관": 75, "중립": 50, "비관": 25}
        c = [S5[v["mood5"]] if v.get("mood5") in S5 else S3[v["mood"]] for v in vs if v.get("mood5") in S5 or v.get("mood") in S3]
        if not c:
            return ""
        t = sum(c) / len(c)
    return "낙관" if t >= 62.5 else "비관" if t <= 37.5 else "중립"


ORG_END = r"(자산운용|운용|투자자문|자문|증권|은행|금융|연구소|연구원|리서치|파트너스|캐피탈|그룹|대학교|대학|자산|투자|인베스트먼트|컨설팅|홀딩스|코리아|경제|TV|tv|아카데미|랩|Lab|LAB|센터|협회|재단|회계법인|법인|경제연구소|어드바이저스|에셋|에쿼티|매니지먼트)$"


def tone_label(tones):
    """종목 분위기 딱지: 언급마다 매긴 긍정·부정 수로 정한다 (홈·종목 페이지·종목 목록 모두 이 계산 하나를 쓴다).
    긍정+부정 중 60% 이상인 쪽, 그 사이면 혼재, 중립뿐이면 중립. 돌려주는 값: (딱지, 긍정 수, 부정 수)"""
    g, b = tones.count("긍정"), tones.count("부정")
    if g + b == 0:
        return ("중립" if tones.count("중립") else ""), g, b
    return ("긍정" if g / (g + b) >= 0.6 else "부정" if b / (g + b) >= 0.6 else "혼재"), g, b


TG_URL = "https://t.me/marketraven"


def tg_cta():
    """텔레그램 채널 구독 안내 (홈 온도 아래, 브리핑 맨 아래)"""
    return (f'<a class="tgcta" href="{TG_URL}" target="_blank" rel="noopener" data-nosnippet>'
            '<span class="tgi" aria-hidden="true"><svg viewBox="0 0 24 24" width="20" height="20"><path fill="currentColor" d="M21.9 4.3 18.6 19.8c-.2 1.1-.9 1.4-1.8.9l-5-3.7-2.4 2.3c-.3.3-.5.5-1 .5l.4-5.1 9.3-8.4c.4-.4-.1-.6-.6-.2L6 13.3 1.1 11.8c-1.1-.3-1.1-1.1.2-1.6L20.5 2.8c.9-.3 1.7.2 1.4 1.5Z"/></svg></span>'
            '<span class="tgt"><b>경제 유튜브가 오늘 장을 어떻게 보는지, 텔레그램으로 받아보세요</b>'
            '<small>' + ' · '.join(f'<span>{x}</span>' for x in ('아침 장 시작 전', '점심 시황', '저녁 브리핑')) + '</small></span><em>구독 →</em></a>')


def split_role(role):
    """'IBK투자증권 부장' → ('부장', 'IBK투자증권'), '대표' → ('대표', '')"""
    ps = (role or "").split()
    return (ps[-1], " ".join(ps[:-1])) if ps else ("", "")


def role_of(name, vids):
    """제목에서 '소속 이름 직함' 꼴을 찾아 가장 흔한 것을 고른다. 예: 체슬리투자자문 최일호 부사장 → '체슬리투자자문 부사장'"""
    from collections import Counter
    c, orgs = Counter(), {}
    for v in vids:
        t = re.sub(r"[\[\]()|/·,\"'“”‘’]", " ", v.get("title") or "")
        m = re.search(r"(\S+)?\s*" + re.escape(name) + r"\s*(\S+)?", t)
        if not m:
            continue
        before, after = (m.group(1) or ""), (m.group(2) or "")
        role = ROLE_RE.match(after).group(1) if after and ROLE_RE.match(after) else ""
        org = before if before and re.fullmatch(r"[가-힣A-Za-z0-9&]{2,15}", before) and not before.endswith(("다", "요", "까", "의", "는", "가")) and role else ""
        if org and not re.search(ORG_END, org):  # '라이브', '특집' 같은 말이 소속으로 잡히지 않게, 회사·기관 이름처럼 끝나는 것만
            org = ""
        if role:
            c[role] += 1
            if org:
                orgs.setdefault(role, Counter())[org] += 1
    if not c:
        return ""
    role = c.most_common(1)[0][0]
    # 직함만 나온 제목이 더 많아도, 소속이 한 번이라도 나왔으면 소속을 붙인다 (예: '전무' -> '체슬리투자자문 전무')
    org = orgs[role].most_common(1)[0][0] if role in orgs else ""
    return (org + " " + role).strip()


def role_from_people(name, vids):
    """영상별 출연자 칸('한상희 한화투자증권 리서치센터 센터장')에서 이 사람의 직함을 고른다.
    돌려주는 값: (짧은 것, 전체) 예: ('한화투자증권 센터장', '한화투자증권 리서치센터 센터장'). 없으면 None.
    목록·카드에는 짧은 것(회사 + 직함), 출연자 페이지 맨 위에는 전체를 쓴다."""
    from collections import Counter
    c, full = Counter(), {}
    for v in vids:
        for p_ in re.split(r"[,·]", str(v.get("people") or "")):
            ws = p_.split()
            if len(ws) < 2 or ws[0] != name or not ROLE_RE.fullmatch(ws[-1]):
                continue
            rest = ws[1:]
            short = rest[-1] if len(rest) == 1 else (" ".join(rest) if len(rest) == 2 else rest[0] + " " + rest[-1])
            c[short] += 1
            full.setdefault(short, Counter())[" ".join(rest)] += 1
    if not c:
        return None
    # 직함만 적힌 영상이 더 많아도, 소속까지 적힌 게 있으면 그걸 고른다 (예: '대표' 5번, 'MP파트너스 대표' 2번 → 'MP파트너스 대표')
    withorg = [k for k in c if " " in k]
    short = max(withorg, key=lambda k: c[k]) if withorg else c.most_common(1)[0][0]
    return short, full[short].most_common(1)[0][0]


def short_person(x):
    """출연자 칸 한 사람을 짧게: '한상희 한화투자증권 리서치센터 센터장' → '한상희 한화투자증권 센터장'"""
    ws = x.split()
    return " ".join([ws[0], ws[1], ws[-1]]) if len(ws) >= 4 and ROLE_RE.fullmatch(ws[-1]) else x


_PVIEWS = {}  # people.json: 출연자별 최근/이전 시각
_ROLE_FIX = {}  # 운영자가 텔레그램 '소속: 이름 = 소속 직함'으로 보정한 것 (notes.js의 role:이름)


def load_events():
    """events.json: summarize.py가 만든 이벤트 설정(conf)과 AI 정리(before/after)"""
    try:
        return json.loads((ROOT / "events.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def event_hits(conf, V):
    """이벤트 관련 말이 나온 영상: [(영상, [(시각, 문장)…])] 최신순"""
    kw = re.compile(conf["kw"], re.I)
    out = []
    for v in V.values():
        d = v.get("date") or ""
        if d < conf["start"] or d > conf.get("until", "9999"):
            continue
        hs = [("", v.get("conclusion"))] if kw.search(v.get("conclusion") or "") else []
        hs += [(it[0], it[1]) for pt in v.get("parts") or [] for it in pt.get("items") or [] if len(it) > 1 and kw.search(it[1] or "")]
        if hs:
            out.append((v, hs))
    out.sort(key=lambda x: (x[0].get("ts") or x[0].get("date") or ""), reverse=True)
    return out


def dday(conf, now):
    w = datetime.datetime.fromisoformat(conf["when"]).replace(tzinfo=KST)
    n = (w.date() - now.date()).days
    return "오늘 발표" if n == 0 else f"D-{n}" if n > 0 else "발표 끝"


def event_banner(man, now):
    """홈 띠: 발표 10일 전부터 끝난 뒤 며칠까지 이벤트 페이지로 안내"""
    out = ""
    for slug_, ev in load_events().items():
        conf, m = ev.get("conf") or {}, (man.get("event") or {}).get(slug_)
        if not conf or not m:
            continue
        w = datetime.datetime.fromisoformat(conf["when"]).replace(tzinfo=KST)
        if not (w - datetime.timedelta(days=10) <= now <= datetime.datetime.fromisoformat(conf.get("until", conf["when"][:10]) + "T23:59").replace(tzinfo=KST)):
            continue
        out += (f'<a class="evban" href="{href("q/" + slug_ + "/")}"><span class="evd">{e(dday(conf, now))}</span>'
                f'<b>{e(conf["question"])}</b><small>영상 {m.get("n")}편 정리 →</small></a>')
    return out


def build_event_pages(V, man, today):
    """이벤트 질문 페이지: /q/<slug>/ ('12월 FOMC, 경제 유튜브는 금리를 어떻게 보나')"""
    man.setdefault("event", {})
    changed = 0
    now = datetime.datetime.now(KST)
    for slug_, ev in load_events().items():
        conf = ev.get("conf")
        if not conf:
            continue
        hits = event_hits(conf, V)
        if len(hits) < 3:
            continue
        F = Frag(V)
        after = now.strftime("%Y-%m-%dT%H:%M") >= conf["when"]
        chans = {v.get("channel") for v, _ in hits}
        dd = sorted(v.get("date") or "" for v, _ in hits)

        def groups(gs, cls):
            tot = sum(len([i for i in g.get("ids") or [] if i in V]) for g in gs) or 1
            out = ""
            for g in gs:
                ids = [i for i in g.get("ids") or [] if i in V]
                if not ids:
                    continue
                # 근거: 영상마다 왜 그렇게 봤는지 한 줄 + 누가(영상 미리보기) + 그 말이 나온 시각
                rs = [r for r in g.get("reasons") or [] if r.get("id") in V and r.get("text")]
                rl = "".join(f'<li><span>{e(r["text"])}</span><span class="evrw">{F.hv(r["id"], who(r["id"], V[r["id"]].get("channel")))}'
                             + (f'<a class="tm" href="https://www.youtube.com/watch?v={e(r["id"])}&t={secs(r["t"])}s" target="_blank" rel="noopener">▶ {e(r["t"])}</a>' if secs(r.get("t")) else "")
                             + '</span></li>' for r in rs)
                cited = {r["id"] for r in rs}
                rest = [i for i in ids if i not in cited]
                if rl:
                    names = list(dict.fromkeys(who(i, V[i].get("channel")) for i in rest))
                    whos = (f'<p class="evrest">그 밖에 {e(", ".join(names[:3]))}' + (f' 외 {len(names) - 3}편' if len(names) > 3 else "") + '</p>') if names else ""
                    body = f'<ul class="evr">{rl}</ul>{whos}'
                else:  # 근거가 아직 없는 예전 형식
                    body = '<div class="evw">' + "".join(F.hv(i, who(i, V[i].get("channel"))) for i in ids[:4]) + (f'<small> 외 {len(ids) - 4}편</small>' if len(ids) > 4 else "") + '</div>'
                out += (f'<div class="evg {cls}"><div class="evh"><b>{e(g.get("label"))}</b><span>{len(ids)}편</span></div>'
                        f'<div class="evbar"><i style="width:{round(len(ids) / tot * 100)}%"></i></div>'
                        f'<p>{e(g.get("note"))}</p>{body}</div>')
            return out

        def digest_html(dg, head_exp, head_imp, head_watch):
            if not dg:
                return ""
            h = f'<div class="digest"><div class="dh"><b>한눈에</b><span>영상 {len(dg.get("ids") or [])}편 종합 · {e(sdate(dg.get("at", "")[:10]))} 정리</span></div><p>{e(dg.get("summary"))}</p></div>'
            h += sect(head_exp, "", groups(dg.get("expect") or [], "ex"), "c1", tag="h2")
            h += sect(head_imp, "", groups(dg.get("impact") or [], "im"), "c3", tag="h2")
            if dg.get("watch"):
                h += sect(head_watch, "", "<ul class=\"evwl\">" + "".join(f"<li>{e(x)}</li>" for x in dg["watch"]) + "</ul>", "c2", tag="h2")
            return h
        t = conf["title"]
        aft = digest_html(ev.get("after"), f"{t} 결과, 유튜브는 어떻게 받아들였나", "발표 뒤 증시 전망", "앞으로 볼 것") if after else ""
        bef = digest_html(ev.get("before"), f"{t} 결정, 유튜브는 뭐라고 예상했나" if after else f"{t} 결정, 유튜브는 뭐라고 예상하나",
                          f"{t}, 증시에는 어떻게 작용한다고 보나", f"{t} 발표 때 볼 것")
        if after and aft:
            bef = f'<details class="evold"><summary>발표 전 예상 보기</summary>{bef}</details>' if bef else ""
        # 날짜별 언급 영상 수
        per = {}
        for v, _ in hits:
            per[v.get("date")] = per.get(v.get("date"), 0) + 1
        days = [(now.date() - datetime.timedelta(days=i)).isoformat() for i in range(13, -1, -1)]
        mx = max([per.get(x, 0) for x in days] + [1])
        wd = conf["when"][:10]
        trend = ('<div class="strend">' + "".join(f'<span title="{e(sdate(x))} {per.get(x, 0)}편" style="height:{max(4, round(per.get(x, 0) / mx * 100))}%"'
                                                + (' class="evday"' if x == wd else "") + '></span>' for x in days)
                 + f'</div><div class="strl"><small>{e(sdate(days[0]))}</small><small>날짜별 언급 영상 수</small><small>{e(sdate(days[-1]))}</small></div>')
        # 최근 언급
        rows = ""
        for v, hs in hits[:20]:
            vid = vid_of(v.get("url"))
            tm_, tx = next(((a, b) for a, b in hs if a), hs[0])
            tl = f' <a class="tm" href="{href("v/" + vid + "/")}#t={secs(tm_)}">▶ {e(tm_)}</a>' if tm_ else ""
            rows += (f'<div class="evq"><p>{e(tx)}</p><small>{e(sdate(v.get("date")))} · {F.hv(vid, who(vid, v.get("channel")))}{tl}</small></div>')
        n_ = len(hits)
        q = conf["question"]
        body = (f'<div class="brief"><div class="bhead"><b>이벤트</b><span>{e(conf.get("when_text"))}</span></div>'
                f'<h1 class="sh1"><span class="evd evh1">{e(dday(conf, now))}</span>{e(q)}</h1>'
                f'<p class="pmeta">경제 유튜브 {len(chans)}개 채널, 영상 {n_}편에서 {e(t)} 얘기가 나왔다 ({e(sdate(dd[0]))}~{e(sdate(dd[-1]))})</p>'
                + aft + bef
                + sect(f"{t} 언급 추이", "", trend, "c2", tag="h2")
                + sect("최근 언급", min(n_, 20), f'<div class="evqs">{rows}</div>', "c4", tag="h2")
                + "</div>" + F.templates())
        ttl = f"{t} 전망 {conf['when'][:4]}: 경제 유튜브 {len(chans)}곳은 금리를 어떻게 보나 ({mdk(dd[-1])})" if not after else f"{t} 결과와 반응: 경제 유튜브 {len(chans)}곳은 어떻게 받아들였나 ({mdk(dd[-1])})"
        dg = ev.get("after") if after and ev.get("after") else ev.get("before") or {}
        desc = desc_of(f"{q}. 경제 유튜브 영상 {n_}편의 예상과 증시 영향 해석을 모았다.", dg.get("summary"))
        ogq = og_image(f"q-{slug_}", f"{dday(conf, now)} · {t}", q, f"경제 유튜브 {len(chans)}곳 · 영상 {n_}편 정리")
        c = write(f"q/{slug_}", page(f"q/{slug_}/", ttl, desc, body, date=dd[-1], nav_on="brief", image=ogq, crumb=f"{t} 전망"))
        man["event"][slug_] = {"title": q, "n": n_, "lastmod": today if c or slug_ not in man["event"] else man["event"][slug_].get("lastmod", today)}
        changed += c
    return changed


def build_people_pages(V, man, stock_slug, mark, today):
    _ROLE_FIX.update({k[5:]: v for k, v in read_const(ROOT / "notes.js", "NOTES", {}).items() if k.startswith("role:") and v})
    try:
        _PVIEWS.update(json.loads((ROOT / "people.json").read_text(encoding="utf-8")))
    except Exception:
        pass
    by = {}
    for vid, v in V.items():
        for nm in guests_of(v):
            by.setdefault(nm, []).append(v)
    people = {nm: sorted(vs, key=lambda v: (v.get("date") or "", v.get("ts") or ""), reverse=True)
              for nm, vs in by.items() if len(vs) >= PEOPLE_MIN}
    changed = 0
    rows = []
    for nm, vs in people.items():
        # 직함: 텔레그램 '소속:'으로 보정한 것 → 영상별 출연자 칸(설명란 근거) → 제목에서 찾은 것 순서
        # role은 목록·카드·제목용 짧은 것, role_full은 출연자 페이지 맨 위에 쓰는 전체
        # 소속이 붙은 쪽을 먼저 쓴다 (영상 칸에는 '박세익 전무'뿐이어도 제목에 '체슬리투자자문'이 나왔으면 그걸 쓴다).
        # 제목에서 '자산운용'처럼 회사 이름 없이 업종 말만 잡힌 건 소속으로 치지 않는다
        pr_ = None if _ROLE_FIX.get(nm) else role_from_people(nm, vs)
        ro_ = role_of(nm, vs)
        if split_role(ro_)[1] and re.fullmatch(ORG_END, split_role(ro_)[1]):
            ro_ = split_role(ro_)[0]
        if _ROLE_FIX.get(nm):
            role = role_full = _ROLE_FIX[nm]
        elif pr_ and " " in pr_[0]:
            role, role_full = pr_
        elif " " in ro_:
            role = role_full = ro_
        else:
            role = (pr_[0] if pr_ else "") or ro_
            role_full = (pr_[1] if pr_ else "") or role
        last = vs[0]
        chans = list(dict.fromkeys(v.get("channel") for v in vs if v.get("channel")))
        moods = {}
        for v in vs:
            k = MOOD_LABEL.get(person_mood([v], nm))  # 패널 토론에서 이 사람 의견을 못 가린 영상은 세지 않는다
            if k:
                moods[k] = moods.get(k, 0) + 1
        # 이 사람이 나온 영상에서 많이 나온 종목
        sc = {}
        for v in vs:
            for r in {norm(r[1]): r[1] for r in v.get("stocks") or [] if len(r) > 1}.values():
                sc[r] = sc.get(r, 0) + 1
        top = sorted(sc.items(), key=lambda x: -x[1])[:10]

        # 많이 말한 3개는 가장 최근 한 줄 평가와 같이, 나머지는 칩으로. 누르면 이 사람이 그 종목에 대해 한 말이 그 자리에 펼쳐진다
        def says(s_):
            out_, k_ = "", 0
            for v in vs:
                if k_ >= 3:  # 종목마다 최근 3번만 (전부 넣으면 영상 페이지 문장을 되풀이하게 된다)
                    break
                for r in v.get("stocks") or []:
                    if len(r) > 2 and norm(r[1]) == norm(s_) and r[2]:
                        tn = r[3] if len(r) > 3 else ""
                        vid_ = vid_of(v.get("url"))
                        tl = f' <a class="tm" href="{href("v/" + vid_ + "/")}#t={secs(r[0])}">▶ {e(r[0])}</a>' if r[0] and vid_ else ""
                        out_ += (f'<li><span class="st s{e(tn)}" title="{e(tn)}"></span><div><p>{e(r[2])}</p>'
                                 f'<small>{e(sdate(v.get("date")))} · {e(v.get("channel"))}{tl}</small></div></li>')
                        k_ += 1
                        break
            link = f'<a class="link" href="{href("stock/" + quote(stock_slug[norm(s_)]) + "/")}">{e(s_)} 종목 페이지 보기 →</a>' if norm(s_) in stock_slug else ""
            return f'<div class="psay" id="say{len(top_ids)}" hidden><ul>{out_}</ul>{link}</div>'
        top_ids = []
        cards3, panels3 = "", ""
        for s_, n in top[:3]:
            # 한 줄은 '긍정/부정'이 분명한 가장 최근 발언을 먼저 고른다 (그냥 언급만 한 줄보다 그 사람의 판단이 보이게)
            hits = [(v, r) for v in vs for r in v.get("stocks") or [] if len(r) > 2 and norm(r[1]) == norm(s_) and r[2]]
            lv, rr = next(((v, r) for v, r in hits if len(r) > 3 and r[3] in ("긍정", "부정")), hits[0] if hits else (None, None))
            note = rr[2] if rr else ""
            tn_ = rr[3] if rr and len(rr) > 3 and rr[3] in ("긍정", "부정") else ""
            panels3 += says(s_)
            cards3 += (f'<button class="pstk" data-say="say{len(top_ids)}"><div class="pskh"><b>{e(s_)}</b><small>{n}편에서 언급 ▾</small></div>'
                       + (f'<p>' + (f'<span class="tone t{tn_}">{tn_}</span> ' if tn_ else "") + f'{e(note)}</p><small class="psd">{e(sdate(lv.get("date")))} · {e(lv.get("channel"))}</small>' if note else "") + '</button>')
            top_ids.append(s_)
        chips, panels4 = "", ""
        for s_, n in top[3:]:
            panels4 += says(s_)
            chips += f'<button class="pchip" data-say="say{len(top_ids)}">{e(s_)} <small>{n}</small></button>'
            top_ids.append(s_)
        stk_html = (f'<div class="pstks">{cards3}</div>{panels3}' if cards3 else "") + (f'<div class="pchipw">{chips}</div>{panels4}' if chips else "")

        # 시각 변화: summarize.py가 만든 people.json (최근 1~2편 / 그 전 3~4편)
        pv = _PVIEWS.get(nm) or {}

        def seg(ids):
            ws = [V[i] for i in ids if i in V and person_view(V[i], nm)]
            if not ws:
                return "", "", 0
            mm = person_mood(ws, nm)
            ds = sorted(w.get("date") or "" for w in ws)
            rng = sdate(ds[0]) if ds[0] == ds[-1] else f"{sdate(ds[0])}~{sdate(ds[-1])}"
            return mm, rng, len(ws)

        def vbox(lab, txt, ids, cls):
            mm, rng, n = seg(ids)
            ml = MOOD_LABEL.get(mm)
            return (f'<div class="pvb {cls}"><div class="pvh"><b>{lab}</b>' + (f'<span class="md m{e(mm)}">{ml}</span>' if ml else "")
                    + f'<small>{e(rng)} · {n}편</small></div><p>{e(txt)}</p></div>')
        if pv.get("recent"):
            ks = pv.get("key") or []
            rids, pids = pv.get("rids") or ks[:2], pv.get("pids") or ks[2:6]
            view_html = ('<div class="pview">' + (vbox("이전 시각", pv["prev"], pids, "old") + '<span class="pva">→</span>' if pv.get("prev") else "")
                         + vbox("최근 시각", pv["recent"], rids, "new") + '</div>'
                         + (f'<p class="pvc">{e(pv["change"])}</p>' if pv.get("change") else ""))
        else:
            lp_ = next((v for v in vs if person_view(v, nm)), None)  # 이 사람 의견을 가릴 수 있는 가장 최근 영상
            lpm = person_mood([lp_], nm) if lp_ else ""
            view_html = (f'<div class="digest"><div class="dh"><b>최근 시각</b><span>{e(sdate(lp_.get("date")))} · {e(lp_.get("channel"))}</span>'
                         + (f'<span class="md m{e(lpm)}">{MOOD_LABEL.get(lpm)}</span>' if MOOD_LABEL.get(lpm) else "")
                         + f'</div><p>{e(person_view(lp_, nm)[0])}</p></div>') if lp_ else ""
        def prow(v):
            pv_ = person_view(v, nm)
            pm_ = person_mood([v], nm)
            txt = pv_[0] if pv_ else v.get("conclusion")
            tag = "" if pv_ else '<span class="md mpanel" title="여러 명이 나온 토론이라 이 사람의 의견만 따로 가리지 못했다. 아래는 영상 전체 결론이다.">패널 토론</span>'
            return (f'<a class="prow" href="{href("v/" + vid_of(v.get("url")) + "/")}"><div class="prm"><b>{e(sdate(v.get("date")))}</b><span>{e(v.get("channel"))}</span>'
                    + (f'<span class="md m{e(pm_)}">{MOOD_LABEL.get(pm_)}</span>' if MOOD_LABEL.get(pm_) else tag)
                    + f'</div><p class="prt">{e(short_title(v.get("title")))}</p><p class="prc">{'<span class="pall">영상 전체 결론</span>' if not pv_ else ""}{e(txt)}</p></a>')
        recs = "".join(prow(v) for v in vs[:8])  # 최근 8편만. 나머지는 영상 요약 탭에서 모아 본다
        if len(vs) > 8:
            recs += f'<a class="sall" href="{BASE}#videos/person/{quote(nm)}">{e(nm)} 출연 영상 {len(vs)}편 모두 보기 →</a>'
        mtxt = " · ".join(f"{k} {moods[k]}" for k in ("긍정", "중립", "부정") if moods.get(k))
        lm = MOOD_LABEL.get(last.get("mood"))
        body = (f'<div class="brief"><div class="bhead"><b>출연자</b><span>출연 영상 {len(vs)}편 · 마지막 출연 {e(sdate(last.get("date")))}</span>'
                f'<a class="link" href="{href("people/")}">전체 출연자 →</a></div>'
                f'<h1 class="ph1">{e(nm)}' + (f' <small>{e(role_full)}</small>' if role_full else "") + '</h1>'
                f'<p class="pmeta">{e(", ".join(chans[:6]))}' + (f' · 영상 분위기 {e(mtxt)}' if mtxt else "") + f' · <a href="{BASE}#videos/person/{quote(nm)}">영상 요약에서 모아 보기 →</a></p>'
                + sect("시각 변화", "", view_html, "c1")
                + sect("자주 말한 종목", len(top), stk_html, "c4")
                + sect("최근 출연", "", f'<div class="plog">{recs}</div>', "c1")
                + "</div>")
        md = f"{int(last.get('date')[5:7])}월 {int(last.get('date')[8:10])}일" if last.get("date") else ""
        # 검색에서 '이름 직함'으로 많이 찾아서 제목에 직함(소속)을 붙인다: '박근형 부장(IBK투자증권) 최근 전망 정리: …'
        rt_, ro_ = split_role(role)
        who_ = nm + (f" {rt_}" if rt_ else "") + (f"({ro_})" if ro_ else "")
        title = f"{who_} 최근 전망 정리: 경제 유튜브 출연 {len(vs)}회 요약" + (f" ({md})" if md else "")
        desc = desc_of(f"{nm}{(' ' + role) if role else ''}의 최근 경제 유튜브 출연({', '.join(chans[:3])}) {len(vs)}회를 날짜순으로 요약했다.",
                       f"최근 시각: {last.get('conclusion') or ''}")
        rv_ = (_PVIEWS.get(nm) or {}).get("recent") or (person_view(last, nm) or [last.get("conclusion")])[0] or ""
        ogp = og_image("people-" + hashlib.md5(nm.encode()).hexdigest()[:10], f"{who_} · 경제 유튜브 출연 {len(vs)}회", rv_, "최근 시각 · " + (sdate(last.get("date")) or ""))
        pthin = len(vs) < THIN_PEOPLE
        c = write(f"people/{nm}", page(f"people/{quote(nm)}/", title, desc, body, date=last.get("date"), nav_on="people", image=ogp, noindex=pthin, crumb=f"{nm} 최근 전망"))
        changed += c
        mark("people", nm, c, {"name": nm, "role": role, "n": len(vs), "last": last.get("date") or "", "one": (last.get("conclusion") or "")[:90], "thin": pthin})
    for k in [k for k in man["people"] if k not in people]:
        del man["people"][k]
    # 목록에서 빠진 출연자 페이지(폴더는 남아 있는 것)는 예전 내용이 검색에 걸리지 않게 검색 제외 안내 페이지로 바꿔 둔다
    pdir = ROOT / "people"
    if pdir.is_dir():
        for d_ in pdir.iterdir():
            if d_.is_dir() and d_.name not in people and (d_ / "index.html").exists():
                changed += write(f"people/{d_.name}", f'<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><title>{e(d_.name)}</title>'
                                 f'<meta name="robots" content="noindex,follow"></head><body><a href="{href("people/")}">출연자 목록으로 이동</a></body></html>')
    # 전체 출연자 목록
    items = sorted(man["people"].items(), key=lambda x: (x[1].get("last", ""), x[1].get("n", 0)), reverse=True)
    lis = "".join(
        f'<li data-name="{e(nm)}"><a href="{href("people/" + quote(nm) + "/")}"><b>{e(nm)}</b>'
        + (f' <small class="prl">{e(m.get("role"))}</small>' if m.get("role") else "")
        + f'<span>{e(m.get("one"))}</span><em>{m.get("n")}회 · {e(sdate(m.get("last")))}</em></a></li>' for nm, m in items)
    pjs = """<script>
(()=>{const q=document.getElementById("pq"),rows=[...document.querySelectorAll("li[data-name]")];if(!q)return;
q.addEventListener("input",()=>{const k=q.value.replace(/\\s/g,"");rows.forEach(li=>{li.hidden=!!k&&!li.dataset.name.includes(k)})})})();
</script>"""
    pbody = ('<h1 class="sr">출연자</h1><div class="vbar"><input id="pq" type="search" placeholder="출연자 이름 검색" aria-label="출연자 검색"></div>'
             f'<p class="nhint">경제 유튜브에 {PEOPLE_MIN}번 이상 출연한 전문가를 최근 출연 순으로 모았다. 이름을 누르면 그 사람이 최근 한 말을 날짜순으로 볼 수 있다.</p>'
             f'<div class="nkhd"><span>출연자</span><small>{len(items)}명</small></div><ul class="plist nks ppl">{lis}</ul>' + pjs)
    changed += write("people", page("people/", "경제 유튜브 출연자별 최근 전망 모아보기", "경제 유튜브에 자주 나오는 전문가들이 최근 어떤 말을 했는지 출연자별로 모았다.", pbody, kind="list", nav_on="people"))
    return changed, people


# ---------- 페이지 만들기 ----------
def build():
    videos = read_const(ROOT / "videos.js", "VIDEOS", [])
    try:
        videos = videos + json.loads((ROOT / "archive.json").read_text(encoding="utf-8"))
    except Exception:
        pass
    V = {vid_of(v.get("url")): v for v in videos if vid_of(v.get("url"))}
    VBYID.update(V)
    briefs = read_const(ROOT / "briefs.js", "BRIEFS", [])
    weekly = read_const(ROOT / "briefs.js", "WEEKLY", [])
    digests = read_const(ROOT / "stocks.js", "STOCKSUM", {})
    notes = read_const(ROOT / "notes.js", "NOTES", {})
    try:
        man = json.loads(MANIFEST.read_text(encoding="utf-8"))
    except Exception:
        man = {}
    for k in ("brief", "week", "stock", "video", "people"):
        man.setdefault(k, {})
    today = datetime.datetime.now(KST).strftime("%Y-%m-%d")
    changed = 0

    stock_slug = {norm(d.get("name")): slug(canon_stock(d.get("name"))) for d in digests.values()}
    for s_, m in man["stock"].items():
        if canon_stock(m.get("name")) == m.get("name"):
            stock_slug.setdefault(norm(m.get("name")), s_)

    def stock_name(name):
        s_ = stock_slug.get(norm(name))
        return f'<a href="{href("stock/" + quote(s_) + "/")}" style="color:inherit">{e(name)}</a>' if s_ else e(name)

    def mark(kind, key, c, extra):
        old = man[kind].get(key)
        man[kind][key] = dict(extra, lastmod=today if c or not old else old.get("lastmod", today))

    # 일간 브리핑
    all_dates = sorted(set(man["brief"]) | {b["date"] for b in briefs})
    week_keys = set(man["week"]) | {w["week"] for w in weekly}
    for b in briefs:
        d, F = b["date"], Frag(V)
        i = all_dates.index(d)
        # 날짜 칩은 3개: 최신 날이면 앞의 두 날 + 이날, 아니면 전날 + 이날 + 다음 날. 나머지는 '다른 날'(브리핑 모아보기)
        near = all_dates[max(0, i - 2): i + 1] if i == len(all_dates) - 1 else all_dates[max(0, i - 1): i + 2]
        dates = ("".join(f'<a href="{href("brief/" + x + "/")}" class="{"on" if x == d else ""}">{e(sdate(x))}</a>' for x in near)
                 + f'<a class="oth" href="{href("brief/")}">다른 날 ›</a>')
        wk = (datetime.date.fromisoformat(d) - datetime.timedelta(days=datetime.date.fromisoformat(d).weekday())).isoformat()
        wk = wk if wk in week_keys else max((x for x in week_keys if x < wk), default="")  # 이 주 주간 브리핑이 아직 없으면 가장 최근 주간 브리핑
        vids = [V[x] for x in b.get("sources") or [] if x in V]

        def scount(s, vids=vids):  # 이날 종합한 영상 중 실제로 그 종목을 언급한 영상 수
            k = norm(s.get("name"))
            n = sum(1 for v in vids if any(len(r) > 1 and norm(r[1]) == k for r in v.get("stocks") or []))
            return max(n, len({m.get("ref") for m in s.get("mentions") or []})) if vids else s.get("count", "")
        th = "".join(f'<div class="tcard" id="theme-{n + 1}"><b>{e(t["title"])}</b><p>{e(t["summary"])}</p>{F.rel(t.get("refs"))}</div>' for n, t in enumerate(b.get("themes") or []))
        ag = "".join(f'<div class="mrow"><span>{e(a["point"])}</span>{F.rel(a.get("refs"))}</div>' for a in b.get("agreements") or [])
        dg = "".join(f'<div class="dis"><b class="dq">{e(x["topic"])}</b><div class="dvs">'  # 홈과 같은 모양: 테두리 상자 vs 테두리 상자
                     + dis_html(x, lambda w: F.hv(w.get("ref"), who(w.get("ref"), w.get("channel"), w.get("who"))))
                     + "</div></div>" for x in b.get("disagreements") or [])
        sk = "".join(f'<div class="sk"><div class="skh"><b>{stock_name(s["name"])}</b><small>{scount(s)}편에서 언급</small></div>'
                     + "".join(f'<div class="mrow"><span>{e(m["view"])}</span>{F.hv(m.get("ref"), who_names(m.get("ref"), m.get("channel"), m.get("who")))}</div>' for m in (s.get("mentions") or [])[:4])
                     + "</div>" for s in b.get("stocks") or [])
        body = (f'<div class="bpre"><div class="bpt"><b>{blabel(d)}</b><span>{e(kdate(d))} · 영상 {b.get("count", len(vids))}편 종합</span></div>'
                f'<div class="bpl"><span class="bdates">{dates}</span><span class="bact">'
                + (f'<a class="link" href="{href("week/" + wk + "/")}">주간 브리핑 →</a>' if wk else "")
                + f'<button class="link shr bsh" data-share type="button">{SHARE_ICON}공유하기</button>'
                + f'<a class="link btg" href="https://t.me/marketraven" target="_blank" rel="noopener">{TG_ICON}텔레그램으로 받기</a></span></div></div>'
                f'<div class="brief"><h1 class="bh1">{e(b.get("headline"))}</h1>'
                + ((sect("오늘 있었던 일", "", kp_list(b.get("keypoints")), "c1", "facts") + note_box(notes, d)
                    + sect("유튜브는 어떻게 봤나", "", theme_cards(b, F), "c1", "views").replace("</h2>", f'<small class="btm">영상 {b.get("count", len(vids))}편 · 주제별 판단과 전망</small></h2>', 1))
                   if new_brief(b) else
                   (kp_list(b.get("keypoints")) + note_box(notes, d)
                    + sect("핵심 주제", len(b.get("themes") or []), th and f'<div class="tgrid">{th}</div>', "c1", "themes")
                    + sect("공통된 시각", len(b.get("agreements") or []), ag, "c2", "agree")
                    + sect("엇갈린 시각", len(b.get("disagreements") or []), dg, "c3", "disagree")))
                + sect("많이 언급된 종목", len(b.get("stocks") or []), sk and f'<div class="skg">{sk}</div>', "c4")
                + sect("종합한 영상", len(vids), vids and '<div class="grid bvgrid" data-more>' + "".join(F.card(v) if j < 6 else F.card(v).replace('<a class="card"', '<a hidden class="card"', 1) for j, v in enumerate(vids)) + "</div>"
                       + (f'<button class="nmore" type="button" onclick="this.previousElementSibling.querySelectorAll(\'[hidden]\').forEach(x=>x.hidden=false);this.remove()">더 보기 (+{len(vids) - 6})</button>' if len(vids) > 6 else ""), "")
                + tg_cta()
                + '<p class="bnote" data-nosnippet>\'관련 영상\'이나 채널 이름을 누르면 근거가 된 영상을 볼 수 있다.</p></div>'
                + F.templates())
        dd_ = datetime.date.fromisoformat(d)
        kick_ = f"{dd_.month}.{dd_.day:02d} ({WD[dd_.weekday()]}) {blabel(d)}"
        foot_ = f"경제 유튜브 영상 {b.get('count') or ''}편 종합"
        # 링크 미리보기 그림: 제목(헤드라인)을 되풀이하지 않고, 그날 유튜브가 어디서 갈렸는지(없으면 무엇에 모였는지)와 분위기 막대를 보여준다
        mc_ = {"낙관": 0, "중립": 0, "비관": 0}
        for v in vids:
            if v.get("mood") in mc_:
                mc_[v["mood"]] += 1
        dl_ = next((x for x in b.get("disagreements") or [] if len(x.get("labels") or []) == 2), None)
        ag_ = sorted(b.get("agreements") or [], key=lambda a: -len(a.get("refs") or []))
        ogi = (og_brief(f"brief-{d}", kick_, dl_, (ag_[0] if ag_ else None), mc_, foot_) if (dl_ or ag_) and new_brief(b) else None) \
            or og_image(f"brief-{d}", kick_, b.get("headline") or "", foot_)
        bdesc = desc_of(*(b.get("keypoints") or []))
        if is_weekend(d):
            seo_t = f"{mdk(d)}({WD[datetime.date.fromisoformat(d).weekday()]}) 주말 증시 정리: {short_topic(b)}"
            seo_d = desc_of(f"주말에 올라온 경제 유튜브 {b.get('count', len(vids))}편으로 지난주 증시를 정리하고 다음 주 전망을 모았다.", *(b.get("keypoints") or []))
        else:
            seo_t = f"{mdk(d)} 증시 요약: {short_topic(b)} · 유튜브 {b.get('count', len(vids))}편"
            seo_d = desc_of(f"{mdk(d)} 경제 유튜브 {b.get('count', len(vids))}편으로 본 오늘 증시 흐름과 전망.", *(b.get("keypoints") or []))
        thin = (b.get("count") or len(vids)) < THIN_BRIEF
        c = write(f"brief/{d}", page(f"brief/{d}/", seo_t, seo_d, body, date=d, nav_on="brief", image=ogi, noindex=thin, crumb=f"{mdk(d)} 증시 요약", edited=bool(notes.get(d))))
        changed += c
        mark("brief", d, c, {"headline": b.get("headline"), "count": b.get("count"), "desc": bdesc, "thin": thin})

    # 주간 브리핑
    for w in weekly:
        ws = w["week"]
        fl = "".join(f'<dt>{e(sdate(f["date"]))}({WD[datetime.date.fromisoformat(f["date"]).weekday()]})</dt><dd>{e(f["point"])}'
                     + (f' <a class="link" href="{href("brief/" + f["date"] + "/")}">브리핑 →</a>' if f["date"] in man["brief"] else "") + "</dd>"
                     for f in w.get("flow") or [])
        rc = "".join(f'<div class="tcard"><b>{e(r["title"])}</b><p>{e(r["summary"])}</p><small>{len(r.get("dates") or [])}일 등장 · '
                     + ", ".join(f'<a href="{href("brief/" + x + "/")}">{e(sdate(x))}</a>' if x in man["brief"] else e(sdate(x)) for x in r.get("dates") or [])
                     + "</small></div>" for r in w.get("recurring") or [])
        sw = "".join(f'<div class="sk"><div class="skh"><b>{stock_name(s["name"])}</b><small>{s.get("videos")}편 · {len(s.get("days") or [])}일</small></div><p>{e(s["note"])}</p></div>'
                     for s in w.get("stocks") or [])
        body = (f'<div class="bpre"><div class="bpt"><b>주간 브리핑</b><span>{e(kdate(ws))} ~ {e(kdate(w.get("end")))} · 영상 {w.get("videos", "")}편 종합</span></div>'
                f'<div class="bpl"><span class="bdates"><a class="oth" href="{href("brief/")}#weekly">다른 주 ›</a></span><span class="bact">'
                f'<button class="link shr bsh" data-share type="button">{SHARE_ICON}공유하기</button>'
                f'<a class="link btg" href="https://t.me/marketraven" target="_blank" rel="noopener">{TG_ICON}텔레그램으로 받기</a></span></div></div>'
                f'<div class="brief"><h1 class="bh1">{e(w.get("headline"))}</h1>{kp_list(w.get("keypoints"))}{note_box(notes, "week:" + ws)}'
                + sect("하루하루의 흐름", len(w.get("flow") or []), fl and f'<dl class="tl">{fl}</dl>', "c1")
                + sect("이번 주 반복된 주제", len(w.get("recurring") or []), rc and f'<div class="tgrid">{rc}</div>', "c2")
                + sect("이번 주 많이 언급된 종목", len(w.get("stocks") or []), sw and f'<div class="skg">{sw}</div>', "c4")
                + next_week_html(w.get("next"))
                + tg_cta()
                + '</div>')
        a_, z_ = datetime.date.fromisoformat(ws), datetime.date.fromisoformat(w.get("end") or ws)
        ogi = og_image(f"week-{ws}", f"{a_.month}.{a_.day:02d}~{z_.month}.{z_.day:02d} 주간 시장 브리핑", w.get("headline") or "", f"경제 유튜브 영상 {w.get('videos') or ''}편 종합")
        wdesc = desc_of(*(w.get("keypoints") or []))
        seo_w = desc_of(f"{wkk(ws)}({sdate(ws)}~{sdate(w.get('end'))}) 경제 유튜브 {w.get('videos', '')}편으로 정리한 이번 주 증시와 다음 주 전망.", *(w.get("keypoints") or []))
        c = write(f"week/{ws}", page(f"week/{ws}/", f"{wkk(ws)} 증시 정리와 다음 주 전망: {short_topic(w, key='recurring')}",
                                     seo_w, body, date=w.get("gen_date") or ws, nav_on="brief", image=ogi, crumb=f"{wkk(ws)} 증시 정리", edited=bool(notes.get("week:" + ws))))
        changed += c
        mark("week", ws, c, {"headline": w.get("headline"), "end": w.get("end"), "videos": w.get("videos"), "desc": wdesc})

    # 종목 페이지: 2편 이상에서 언급된 모든 종목 (종합 정리가 있으면 맨 위에 보여 준다)
    table = {}
    for v in V.values():
        for row in v.get("stocks") or []:
            if len(row) >= 3 and norm(row[1]):
                t = table.setdefault(norm(row[1]), {"names": {}, "items": []})
                t["names"][row[1]] = t["names"].get(row[1], 0) + 1
                t["items"].append((v, row))
    dig_by = {}
    for d in digests.values():  # 같은 종목의 종합이 여러 개면(예전 별칭 이름으로 만든 것) 최신 것을 쓴다
        k = norm(d.get("name"))
        if k not in dig_by or (d.get("updated") or "", d.get("count") or 0) > (dig_by[k].get("updated") or "", dig_by[k].get("count") or 0):
            dig_by[k] = d
    # 종목 심층 정리 (자주 나온 이야기·나온 숫자·지난 이슈·시각이 바뀐 사람): summarize.py가 매주 만든다
    # 예전 방식(v가 2보다 작은 것)으로 만든 정리는 보여 주지 않는다. 새 방식으로 다시 만들어질 때까지 그 종목은 검색에서도 빠진다
    deep_by = {norm(x.get("name")): x for x in read_const(ROOT / "stockdeep.js", "STOCKDEEP", {}).values() if x.get("name") and (x.get("v") or 1) >= 2}
    # 같이 언급된 종목: 같은 영상에서 함께 나온 종목 수
    vstocks = {}
    for k_, t_ in table.items():
        for v_, _ in t_["items"]:
            vstocks.setdefault(vid_of(v_.get("url")), set()).add(k_)
    brief_days = {}
    for b in briefs:
        for s in b.get("stocks") or []:
            brief_days.setdefault(norm(s["name"]), set()).add(b["date"])

    def tm(v, t):
        vid = vid_of(v.get("url"))
        return f'<a class="tm" href="{href("v/" + vid + "/")}#t={secs(t)}">▶ {e(t)}</a>' if t and vid else ""

    for k, t in table.items():
        vids_ = {vid_of(v.get("url")) for v, _ in t["items"]}
        if len(vids_) < 2 and k not in dig_by:
            continue  # 한 편에서만 나온 종목은 내용이 얇아서 페이지를 만들지 않는다
        d = dig_by.get(k)
        name = canon_stock(d.get("name") if d else max(t["names"], key=t["names"].get))
        s_, F = slug(name), Frag(V)
        ms = sorted(t["items"], key=lambda x: x[0].get("date", ""), reverse=True)
        chans = {v.get("channel") for v, _ in ms}
        last = ms[0][0].get("date", "") if ms else ""
        # 날짜별로 묶고, 처음 6개만 보이게 (나머지는 '더 보기')
        # (예전 날짜별 언급 목록은 영상 요약 문장을 되풀이해서 뺐다. 아래 '최근 언급' 8줄만 둔다)
        # 최근 14일 언급 추이 (날짜별 영상 수)
        end_d = datetime.datetime.now(KST).date()
        per = {}  # 날짜 -> {영상: 이 종목에 대한 판정}
        for v, r in ms:
            per.setdefault(v.get("date"), {}).setdefault(vid_of(v.get("url")), r[3] if len(r) > 3 else "")
        days = [(end_d - datetime.timedelta(days=i)).isoformat() for i in range(13, -1, -1)]
        mx = max([len(per.get(x, {})) for x in days] + [1])

        def col(x):
            tv = list(per.get(x, {}).values())
            if not tv:
                return f'<span class="z" title="{e(sdate(x))} 0편" style="height:4%"></span>'
            c = {k: tv.count(k) for k in ("부정", "중립", "긍정", "")}
            tip = f"{sdate(x)} {len(tv)}편 · " + " · ".join(f"{k or '판정 전'} {n}" for k, n in c.items() if n)
            segs = "".join(f'<i class="s{k}" style="flex:{n}"></i>' for k, n in c.items() if n)
            return f'<span title="{e(tip)}" style="height:{max(6, round(len(tv) / mx * 100))}%">{segs}</span>'
        trend = ('<div class="strend stk">' + "".join(col(x) for x in days)
                 + f'</div><div class="strl"><small>{e(sdate(days[0]))}</small><small>최근 14일 언급 영상 수</small><small>{e(sdate(days[-1]))}</small></div>'
                 + '<div class="slg"><span><i class="s긍정"></i>긍정</span><span><i class="s중립"></i>중립</span><span><i class="s부정"></i>부정</span><small>이 종목을 어떻게 봤는지 기준</small></div>')
        bd = [x for x in sorted(brief_days.get(k, set()), reverse=True) if x in man["brief"]]
        # 최근 언급은 8개만 (영상 요약 문장을 여러 페이지에 되풀이하지 않게). 전체는 영상 목록에서 본다
        latest = "".join(
            f'<p class="srow"><span><i class="st s{e(r[3] if len(r) > 3 else "")}" title="{e(r[3] if len(r) > 3 else "판정 전")}"></i>'
            f'<small class="sdt">{e(sdate(v.get("date")))}</small> {e(r[2])}</span>'
            f'<span class="rt">{F.hv(vid_of(v.get("url")), who(vid_of(v.get("url")), v.get("channel")))}</span></p>'
            for v, r in ms[:8])
        latest = latest and (f'<div class="slist">{latest}</div>'
                             + (f'<a class="sall" href="{BASE}#videos/q/{quote(name)}">{e(name)} 언급 영상 더 보기 →</a>' if len(vids_) > 8 else ""))
        # 이 페이지에만 있는 정리: 최근 7일과 그 전 7일의 분위기 비교, 많이 다룬 채널
        c7_ = (end_d - datetime.timedelta(days=6)).isoformat()
        _, tg7_, tb7_ = tone_label([t_ for x, m_ in per.items() if (x or "") >= c7_ for t_ in m_.values()])
        p7a, p7b = (end_d - datetime.timedelta(days=13)).isoformat(), (end_d - datetime.timedelta(days=7)).isoformat()
        _, pg7, pb7 = tone_label([t_ for x, m_ in per.items() if p7a <= (x or "") <= p7b for t_ in m_.values()])
        n7 = sum(len(m_) for x, m_ in per.items() if (x or "") >= c7_)
        p7n = sum(len(m_) for x, m_ in per.items() if p7a <= (x or "") <= p7b)
        chc = {}
        for v, _ in ms:
            if (v.get("date") or "") >= p7a:
                chc[v.get("channel")] = chc.get(v.get("channel"), 0) + 1
        topc = sorted(chc.items(), key=lambda x: -x[1])[:3]
        shift = ""
        if n7 or p7n:
            shift = ('<div class="sshift">'
                     f'<div><small>최근 7일</small><b>{n7}편</b><span>긍정 {tg7_} · 부정 {tb7_}</span></div>'
                     f'<div><small>그 전 7일</small><b>{p7n}편</b><span>긍정 {pg7} · 부정 {pb7}</span></div>'
                     + (f'<div class="wide"><small>최근 2주 많이 다룬 채널</small><span>{e(", ".join(f"{c_} {n_}편" for c_, n_ in topc))}</span></div>' if topc else "")
                     + '</div>')
        # 분위기 딱지: 최근 7일 언급의 긍정·부정 수 (영상 하나에 한 번). 종목 목록 '주간'과 같은 계산
        c7 = (end_d - datetime.timedelta(days=6)).isoformat()
        tone, tg7, tb7 = tone_label([t_ for x, m_ in per.items() if (x or "") >= c7 for t_ in m_.values()])
        # 긍정적으로 본 이유 · 부정적으로 본 이유: 종목 종합을 만들 때 AI가 언급들에서 근거만 골라 쓴 것 (출처 영상을 붙인다)
        # 검색에서 '[종목] 하락 이유', '[종목] 주가 전망'으로 많이 들어와서 질문 모양 소제목으로 둔다
        def why_col(side, cls, head, none):
            ps = ""
            for r in (d or {}).get(side) or []:
                vs_ = [V[i] for i in r.get("ids") or [] if i in V]
                src = (f'<small>{e(sdate(max(v.get("date") or "" for v in vs_)))} · '
                       + "".join(F.hv(vid_of(v.get("url")), who(vid_of(v.get("url")), v.get("channel"))) for v in vs_[:2]) + '</small>') if vs_ else ""
                ps += f'<p>{F.rel(r.get("ids"), f"{len(vs_)}편") if len(vs_) > 1 else ""}{e(r.get("text"))}{src}</p>'
            return f'<div class="{cls}"><h3>{head}</h3>' + (ps or f'<p class="wn">{none}</p>') + '</div>'
        why_html = ""
        if d and (d.get("up") or d.get("down")):
            why_html = ('<div class="why">' + why_col("up", "wu", "▲ 긍정적으로 본 이유", "최근 언급 중 긍정적으로 본 근거가 없다.")
                        + why_col("down", "wd", "▼ 부정적으로 본 이유", "최근 언급 중 부정적으로 본 근거가 없다.") + '</div>')
        # 종합이 실제로 읽은 언급의 편수와 기간 (예전 종합은 최근 12편을 읽었다)
        used_ = [V[i] for i in (d or {}).get("used") or sorted((d or {}).get("ids") or [], key=lambda i: (V.get(i) or {}).get("date") or "", reverse=True)[:12] if i in V]
        ud_ = sorted(v.get("date") or "" for v in used_)
        span_ = (f"{sdate(ud_[0])}~{sdate(ud_[-1])}" if ud_[0] != ud_[-1] else sdate(ud_[0])) if ud_ else ""
        dig_lab = (("최근 7일 · " if (d or {}).get("win") == 7 else "최근 ") + f"언급 {len(used_)}편 종합" + (f" ({span_})" if span_ else "")) if used_ else f"영상 {(d or {}).get('count')}편"
        dig = (f'<div class="digest"><div class="dh"><b>종합</b><span>{e(dig_lab)} · {e(sdate((d or {}).get("updated")))} 정리</span></div><p>{e((d or {}).get("summary"))}</p>'
               + ("<ul>" + "".join(f"<li>{e(p)}</li>" for p in d.get("points") or []) + "</ul>" if d.get("points") else "") + "</div>") if d else ""
        # 이 페이지만의 보강 (summarize.py가 매주 만든다): 지난 이슈(언급 추이 아래), 나온 숫자(긍정·부정 의견 아래), 같이 언급된 종목(맨 아래)
        dp = deep_by.get(k) or {}
        def src1(ids):
            vs_ = [V[i] for i in ids or [] if i in V]
            return (f'<small>{e(sdate(vs_[0].get("date")))} · ' + F.hv(vid_of(vs_[0].get("url")), who(vid_of(vs_[0].get("url")), vs_[0].get("channel"))) + '</small>') if vs_ else ""
        nums_html = "".join(f'<p>{e(x.get("text"))}{src1(x.get("ids"))}</p>' for x in dp.get("numbers") or [] if x.get("text") and src1(x.get("ids")))
        nums_html = nums_html and (f'<div class="why one"><div>{nums_html}</div></div>'
                                   '<p class="bnote" data-nosnippet>영상 속 출연자가 말한 숫자다. 확인되지 않은 주장이 섞여 있을 수 있다.</p>')
        iss_html = "".join(f'<p><b>{e(x.get("when"))}{" · " + e(x["title"]) if x.get("title") else ""}</b>{e(x.get("text"))}'
                           + (f'<small><a href="{href("brief/" + x["brief"] + "/")}">{e(sdate(x["brief"]))} 브리핑 보기</a></small>' if x.get("brief") in man["brief"] else "") + '</p>'
                           for x in dp.get("issues") or [] if x.get("text"))
        iss_html = iss_html and f'<div class="why one sis"><div><h3>지난 이슈 <small>최근 한 달 · {e(sdate(dp.get("updated")))} 정리</small></h3>{iss_html}</div></div>'
        co = {}
        for vi in vids_:
            for k2 in vstocks.get(vi, ()):
                if k2 != k:
                    co[k2] = co.get(k2, 0) + 1
        cos = []
        for k2, n_ in sorted(co.items(), key=lambda x: -x[1]):
            nm2 = canon_stock(max(table[k2]["names"], key=table[k2]["names"].get))
            if slug(nm2) in man["stock"] and slug(nm2) != s_ and nm2 not in [c_[0] for c_ in cos]:
                cos.append((nm2, n_))
            if len(cos) >= 8:
                break
        co_html = ('<div class="chips">' + "".join(f'<a href="{href("stock/" + quote(slug(nm2)) + "/")}">{e(nm2)} <small>{n_}편</small></a>' for nm2, n_ in cos) + '</div>') if cos else ""
        body = (f'<div class="brief"><div class="bhead"><b>종목</b><span>영상 {len(vids_)}편 · {len(chans)}채널 · 마지막 언급 {e(sdate(last))}</span>'
                f'<a class="link" href="{href("stock/")}">전체 종목 →</a></div>'
                f'<h1 class="sh1">{e(name)}{f" <span class=\"tone t{e(tone)}\" style=\"font-size:.8rem;vertical-align:5px\" title=\"최근 7일 긍정 {tg7} · 부정 {tb7}\">{e(tone)}</span><small class=\"tper\">최근 7일</small>" if tone else ""}'
                f'<a class="nvl" href="{e(price_link(name))}" target="_blank" rel="noopener">현재 시세 보러가기 ↗</a></h1>'
                + (sect(f"{e(name)} 주가 전망, 유튜브는 지금 어떻게 보나", "", dig, "c1", tag="h2") if dig else "")
                + sect(f"{e(name)} 주가 전망, 긍정 의견과 부정 의견", "", why_html, "c3", tag="h2")
                + (sect(f"{e(name)} 목표주가와 나온 숫자", "", nums_html, "c1", tag="h2") if nums_html else "")
                + sect(f"{e(name)} 언급 추이", "", shift + trend + iss_html, "c2", tag="h2")
                + sect(f"최근 {e(name)} 언급", "", latest, "c4", tag="h2")
                + sect("이 종목이 나온 브리핑", len(bd), bd and '<div class="chips">' + "".join(f'<a href="{href("brief/" + x + "/")}">{e(sdate(x))}</a>' for x in bd) + "</div>", "c1")
                + (sect("같이 언급된 종목", "", co_html, "c4") if co_html else "")
                + "</div>" + F.templates())
        desc = desc_of(f"경제 유튜브 {len(chans)}개 채널이 본 {name} 주가 전망과 긍정·부정 의견의 이유.", *([d.get("summary"), *(d.get("points") or [])] if d else [r[2] for _, r in ms[:3]]))
        thin = not dp.get("issues") or len(vids_) < THIN_STOCK  # 이 페이지만의 정리(지난 이슈)가 있는 종목만 검색에 내놓는다
        # 링크 미리보기 그림: 종목마다 (공유될 때 '삼성전자 · 최근 7일 긍정 6 · 부정 2'가 보이게)
        ogs = None if thin else og_image("stock-" + hashlib.md5(s_.encode()).hexdigest()[:10], f"{name} 주가 전망 · 경제 유튜브 {len(chans)}곳",
                                         first_line((d or {}).get("summary")) or (ms[0][1][2] if ms else name),
                                         f"최근 7일 분위기 {tone or '-'} · 긍정 {tg7} · 부정 {tb7}")
        c = write(f"stock/{s_}", page(f"stock/{quote(s_)}/", f"{name} 주가 전망 {((d or {}).get('updated') or last or '')[:4]}: 경제 유튜브 {len(chans)}곳 의견 정리 ({mdk((d or {}).get('updated') or last)})", desc, body,
                                      date=(d or {}).get("updated") or last, nav_on="stocks", noindex=thin, image=ogs, crumb=f"{name} 주가 전망"))
        changed += c
        # 종목 목록의 순위용: 이번 주·지난주 언급 영상 수, 14일 추이, 한 줄 요약
        # 기간별 순위 데이터: 일간(최근 24시간 vs 그 전 24시간), 주간(7일 vs 7일), 월간(30일 vs 30일). [이번 기간 영상 수, 지난 기간 영상 수, 날짜별 막대]
        now_ = datetime.datetime.now(KST)
        t24, t48 = (now_ - datetime.timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M"), (now_ - datetime.timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M")

        def dset(n):
            return [(end_d - datetime.timedelta(days=i)).isoformat() for i in range(n - 1, -1, -1)]

        def cnt(pred):
            return len({vid_of(v.get("url")) for v, _ in ms if pred(v)})
        tsof = lambda v: v.get("ts") or ((v.get("date") or "") + "T00:00")
        dd7, dd30 = dset(14), dset(60)
        per_ = {"day": [cnt(lambda v: tsof(v) >= t24), cnt(lambda v: t48 <= tsof(v) < t24), [len(per.get(x, ())) for x in dset(7)]],
                "week": [cnt(lambda v: (v.get("date") or "") >= dd7[7]), cnt(lambda v: dd7[0] <= (v.get("date") or "") < dd7[7]), [len(per.get(x, ())) for x in dd7]],
                "month": [cnt(lambda v: (v.get("date") or "") >= dd30[30]), cnt(lambda v: dd30[0] <= (v.get("date") or "") < dd30[30]), [len(per.get(x, ())) for x in dd30[30:]]]}
        wk, pw = per_["week"][0], per_["week"][1]
        one = re.split(r"(?<=다\.)\s", (d.get("summary") or "").strip())[0] if d and d.get("summary") else (ms[0][1][2] if ms and len(ms[0][1]) > 2 else "")
        def ptone(pred):  # 기간 안 언급의 분위기 딱지 (영상 하나에 한 번)
            seen_t, tl = set(), []
            for v, r in ms:
                i_ = vid_of(v.get("url"))
                if pred(v) and i_ not in seen_t:
                    seen_t.add(i_)
                    tl.append(r[3] if len(r) > 3 else "")
            return tone_label(tl)[0]
        tones_ = {"day": ptone(lambda v: tsof(v) >= t24), "week": ptone(lambda v: (v.get("date") or "") >= dd7[7]),
                  "month": ptone(lambda v: (v.get("date") or "") >= dd30[30])}
        mark("stock", s_, c, {"name": name, "tone": tone, "tones": tones_, "count": len(vids_), "channels": len(chans), "last": last,
                              "w": wk, "p": pw, "per": per_, "one": one, "thin": thin})

    # 영상별 개별 페이지 (검색에 걸리게)
    find_channel_main(V)
    pc = {}
    for v in V.values():
        for nm in guests_of(v):
            pc[nm] = pc.get(nm, 0) + 1
    people_set = {nm for nm, n in pc.items() if n >= PEOPLE_MIN}
    changed += build_video_pages(V, man, briefs, stock_slug, mark, people_set)
    c_, _ = build_people_pages(V, man, stock_slug, mark, today)
    changed += c_
    changed += build_event_pages(V, man, today)

    # 예전에 별칭 이름(예: 하이닉스)으로 만든 종목 페이지는 정식 이름 페이지로 넘기고 목록에서 뺀다
    for s_, m in list(man["stock"].items()):
        c_ = canon_stock(m.get("name"))
        if c_ != m.get("name") and slug(c_) != s_:
            to = href("stock/" + quote(slug(c_)) + "/")
            changed += write(f"stock/{s_}", f'<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><title>{e(c_)}</title>'
                             f'<link rel="canonical" href="{SITE}/stock/{quote(slug(c_))}/"><meta name="robots" content="noindex">'
                             f'<meta http-equiv="refresh" content="0; url={to}"></head><body><a href="{to}">{e(c_)} 페이지로 이동</a></body></html>')
            del man["stock"][s_]

    # 모아보기
    def listing(path, title, desc, items, nav_on="home", extra="", script=""):
        body = f'<div class="brief"><h1 style="margin-top:0">{title}</h1>{extra}' + (f'<ul class="plist" id="plist">{items}</ul>' if items else '<div class="empty">아직 없다.</div>') + "</div>" + script
        return write(path, page(path + "/", title, desc, body, kind="list", nav_on=nav_on))

    # 브리핑 탭: 일간 브리핑 목록, 그 아래 주간 브리핑 목록
    def day_li(d, m):
        x = datetime.date.fromisoformat(d)
        return (f'<li><a class="bli" href="{href("brief/" + d + "/")}"><span class="bld"><b>{x.month}.{x.day:02d}</b><small>{x.year} · {WD[x.weekday()]}</small></span>'
                f'<span class="blt"><b>{e(m.get("headline"))}</b><small>영상 {e(m.get("count"))}편 종합</small></span></a></li>')

    def week_li(w, m):
        a_, b_ = datetime.date.fromisoformat(w), datetime.date.fromisoformat(m.get("end") or w)
        return (f'<li><a class="bli" href="{href("week/" + w + "/")}"><span class="bld wk"><b>{a_.month}.{a_.day:02d}~</b><small>~{b_.month}.{b_.day:02d}</small></span>'
                f'<span class="blt"><b>{e(m.get("headline"))}</b><small>영상 {e(m.get("videos"))}편 종합</small></span></a></li>')

    dl = "".join(day_li(d, m) for d, m in sorted(man["brief"].items(), reverse=True))
    wl = "".join(week_li(w, m) for w, m in sorted(man["week"].items(), reverse=True))
    body = (f'<div class="brief"><h1 style="margin-top:0">시장 브리핑</h1>'
            f'<h2 class="bt c1">일간 브리핑<span class="cn">{len(man["brief"])}</span></h2>'
            + (f'<ul class="plist blist">{dl}</ul>' if dl else '<div class="empty">아직 없다.</div>')
            + (f'<div class="bsec" id="weekly"><h2 class="bt c2">주간 브리핑<span class="cn">{len(man["week"])}</span></h2><ul class="plist blist">{wl}</ul></div>' if wl else "")
            + "</div>")
    changed += write("brief", page("brief/", "오늘 증시 요약·주간 증시 전망 모아보기", "경제 유튜브 채널들의 영상을 하루, 한 주 단위로 종합한 증시 요약과 전망 브리핑 목록이다.", body, kind="list", nav_on="brief"))
    changed += listing("week", "주간 시장 브리핑", "경제 유튜브 채널들의 한 주 흐름을 종합한 주간 브리핑 목록이다.",
                       "".join(f'<li><a href="{href("week/" + w + "/")}"><b>{e(m.get("headline"))}</b><small>{e(sdate(w))} ~ {e(sdate(m.get("end")))} · 영상 {e(m.get("videos"))}편</small></a></li>'
                               for w, m in sorted(man["week"].items(), reverse=True)), nav_on="brief")
    # 종목 탭: 이번 주 언급 순위 (지난주 대비 순위 변동, 14일 추이, 한 줄 요약). 최근 2주 언급이 없는 종목은 아래 '그 밖의 종목'
    stock_bar = '<div class="vbar"><input id="sq" type="search" placeholder="종목 이름 검색" aria-label="종목 검색"></div>'
    stock_js = """<script>
(()=>{const q=document.getElementById("sq"),rows=[...document.querySelectorAll("[data-name]")];
const p=new URLSearchParams(location.search).get("q");if(p)q.value=p;
const nk=s=>s.replace(/[\\s·・\\-_.()（）]/g,"").toUpperCase();
function f(){const k=nk(q.value);let n=0;rows.forEach(li=>{const ok=!k||nk(li.dataset.name).includes(k);li.hidden=!ok||(!k&&li.hasAttribute("data-x")&&!li.parentElement.classList.contains("open"));if(ok)n++});
document.querySelectorAll(".smore").forEach(b=>b.hidden=!!k);
let em=document.getElementById("sempty");if(!em){em=document.createElement("div");em.id="sempty";em.className="empty";em.textContent="조건에 맞는 종목이 없다.";q.parentNode.after(em)}em.hidden=n>0}
q.addEventListener("input",f);document.querySelectorAll(".smore").forEach(b=>b.onclick=()=>{b.previousElementSibling.classList.add("open");b.remove();f()});f()})();
</script>"""
    items_ = list(man["stock"].items())
    PERS = {"day": ("일간", "최근 24시간", "전날 대비", 7), "week": ("주간", "이번 주", "지난주 대비", 14), "month": ("월간", "최근 30일", "지난달 대비", 30)}

    def pv(m, mode):
        x = (m.get("per") or {}).get(mode)
        return x if x else [0, 0, [0] * PERS[mode][3]]

    def ranked_of(mode):
        return sorted([x for x in items_ if pv(x[1], mode)[0] + pv(x[1], mode)[1] > 0],
                      key=lambda x: (-pv(x[1], mode)[0], -pv(x[1], mode)[1], -(x[1].get("count") or 0), x[1].get("name") or ""))

    def rank_html(mode):
        rk_ = ranked_of(mode)
        prev = [s_ for s_, m in sorted([x for x in rk_ if pv(x[1], mode)[1] > 0], key=lambda x: -pv(x[1], mode)[1])]
        mxb = max([max(pv(m, mode)[2] or [0]) for _, m in rk_] + [1])

        def move(s_, j):
            if s_ not in prev:
                return '<span class="nkd new">NEW</span>'
            k = prev.index(s_)
            return f'<span class="nkd up">▲{k - j}</span>' if k > j else f'<span class="nkd dn">▼{j - k}</span>' if k < j else '<span class="nkd">–</span>'

        def bars(b):
            return f'<span class="nkt" title="최근 {len(b)}일 언급">' + "".join(f'<i style="height:{max(14, round(n / mxb * 100)) if n else 6}%"{"" if n else " class=z"}></i>' for n in b) + "</span>"

        return "".join(
            f'<div class="nk" data-name="{e(m.get("name"))}"{" data-x hidden" if j >= 30 else ""}><a class="nkh nkl" href="{href("stock/" + quote(s_) + "/")}"><span class="nkr">{j + 1}{move(s_, j)}</span>'
            f'<span class="nkm"><b>{e(m.get("name"))}' + (lambda tn: f' <span class="tone t{e(tn)}">{e(tn)}</span>' if tn else "")((m.get("tones") or {}).get(mode, m.get("tone")))
            + f'</b><small>{e(m.get("one") or "")}</small></span><span class="nkc"><b>{pv(m, mode)[0]}편</b></span>{bars(pv(m, mode)[2])}</a></div>'
            for j, (s_, m) in enumerate(rk_))

    def head(mode):
        n, cur, prv, nb = PERS[mode]
        chips = "".join(f'<button class="chip" data-per="{k}" aria-pressed="{str(k == mode).lower()}">{v[0]}</button>' for k, v in PERS.items())
        return f'<div class="nkhd"><span>화제 종목</span><small>{cur} 언급 순 · {prv} 순위 · 최근 {nb}일 추이</small><div class="chips nper">{chips}</div></div>'

    # 기간 버튼: 세 기간의 순위를 미리 만들어 두고 버튼으로 바꿔 보여 준다 (검색엔진은 기본인 주간을 읽는다)
    panels = "".join(f'<div class="sper" data-p="{k}"{"" if k == "week" else " hidden"}>{head(k)}' + (f'<div class="nks sks">{rank_html(k)}</div>' + (f'<button class="nmore smore" type="button">더 보기 (+{len(ranked_of(k)) - 30})</button>' if len(ranked_of(k)) > 30 else "") if rank_html(k) else f'<div class="empty">{PERS[k][1]} 동안 언급된 종목이 없다.</div>') + "</div>" for k in PERS)
    in_any = {s_ for k in PERS for s_, _ in ranked_of(k)}
    rest = sorted([x for x in items_ if x[0] not in in_any], key=lambda x: (x[1].get("last") or ""), reverse=True)
    rs = "".join(f'<li data-name="{e(m.get("name"))}"><a href="{href("stock/" + quote(s_) + "/")}"><b>{e(m.get("name"))}</b>'
                 f'<small>영상 {e(m.get("count"))}편{" · 마지막 언급 " + sdate(m.get("last")) if m.get("last") else ""}</small></a></li>' for s_, m in rest)
    # 일간·주간·월간 버튼 (검색 스크립트의 'input' 연결 바로 뒤에 붙인다. 붙일 자리를 못 찾으면 빌드를 멈춰 바로 알 수 있게 한다)
    _k = "q.addEventListener(\"input\",f);"
    assert _k in stock_js, "종목 탭 스크립트에서 기간 버튼을 붙일 자리를 찾지 못했다"
    stock_js = stock_js.replace(_k, _k + "document.addEventListener(\"click\",e=>{const b=e.target.closest&&e.target.closest(\"[data-per]\");if(!b)return;"
                                "document.querySelectorAll(\".sper\").forEach(x=>x.hidden=x.dataset.p!==b.dataset.per);"
                                "document.querySelectorAll(\"[data-per]\").forEach(x=>x.setAttribute(\"aria-pressed\",x.dataset.per===b.dataset.per))});", 1)
    # 숫자·지표 탭과 같은 모양: 검색창, 안내 한 줄, 순위 카드 (큰 흰 박스로 감싸지 않는다)
    sbody = ('<h1 class="sr">종목</h1>' + stock_bar
             + '<p class="nhint">경제 유튜브 영상에서 언급된 종목을 모았다. 종목을 누르면 채널별 시각과 종합 정리를 볼 수 있다.</p>' + panels
             + (f'<div class="netc"><div class="nkhd"><span>그 밖의 종목</span><small>최근 2주 동안 언급이 없는 종목 {len(rest)}개</small></div>'
                f'<ul class="plist nks sother">{rs}</ul></div>' if rs else "")
             + stock_js)
    changed += write("stock", page("stock/", "종목별 주가 전망: 경제 유튜브 의견 모아보기", "삼성전자, SK하이닉스, 엔비디아 등 경제 유튜브에서 많이 언급된 종목의 전망을 이번 주 언급 순위로 모으고, 채널들의 시각을 정리했다.", sbody, kind="list", nav_on="stocks"))

    # 홈 대시보드: index.html 의 <!--DASH:START--> ~ <!--DASH:END--> 사이를 미리 만든 화면으로 채운다 (검색에 잡히게)
    changed += build_dash(vsort(read_const(ROOT / "videos.js", "VIDEOS", [])), briefs, weekly, digests, man)
    write_light_videos()

    # 사이트 소개, 개인정보처리방침
    changed += build_info_pages()

    # 없는 주소로 들어왔을 때 보이는 페이지 (GitHub Pages는 맨 위 404.html을 쓴다)
    nf = page("404.html", "페이지를 찾을 수 없다", "주소가 바뀌었거나 없는 페이지다.",
              '<div class="brief nf"><h1 class="bh1">페이지를 찾을 수 없다</h1><p>주소가 바뀌었거나 아직 만들어지지 않은 페이지다. 아래에서 찾던 내용을 다시 찾아볼 수 있다.</p>'
              f'<div class="nfl"><a href="{BASE}">홈</a><a href="{href("brief/")}">오늘 브리핑</a><a href="{href("stock/")}">종목</a><a href="{href("people/")}">출연자</a><a href="{BASE}#videos">영상 요약</a></div></div>',
              kind="list", noindex=True)
    if not (ROOT / "404.html").exists() or (ROOT / "404.html").read_text(encoding="utf-8") != nf:
        (ROOT / "404.html").write_text(nf, encoding="utf-8")

    # 사이트맵
    urls = [(url(""), today), (url("brief/"), today), (url("week/"), today), (url("stock/"), today), (url("about/"), INFO_DATE), (url("privacy/"), INFO_DATE)]
    urls += [(url(f"brief/{d}/"), m.get("lastmod", today)) for d, m in man["brief"].items() if not m.get("thin")]
    urls += [(url(f"week/{w}/"), m.get("lastmod", today)) for w, m in man["week"].items()]
    urls += [(url(f"stock/{quote(s_)}/"), m.get("lastmod", today)) for s_, m in man["stock"].items() if not m.get("thin")]
    # 영상 페이지는 최근 90일 것만 사이트맵에 넣는다 (새 영상은 빨리 알리고, 오래된 영상까지 쌓여 사이트맵이 끝없이 커지지 않게). 오래된 것도 링크로는 계속 찾아간다.
    v_cut = (datetime.date.fromisoformat(today) - datetime.timedelta(days=90)).isoformat()
    if not VIDEO_NOINDEX:  # 영상 페이지를 검색에서 뺀 동안은 사이트맵에도 넣지 않는다
        urls += [(url(f"v/{k}/"), m.get("lastmod", today)) for k, m in man["video"].items() if (m.get("date") or "") >= v_cut]
    urls += [(url("people/"), today)] + [(url(f"people/{quote(k)}/"), m.get("lastmod", today)) for k, m in man["people"].items() if not m.get("thin")]
    urls += [(url(f"q/{k}/"), m.get("lastmod", today)) for k, m in (man.get("event") or {}).items()]
    print(f"검색에 내놓는 페이지: 종목 {sum(1 for m in man['stock'].values() if not m.get('thin'))}/{len(man['stock'])}개, "
          f"출연자 {sum(1 for m in man['people'].values() if not m.get('thin'))}/{len(man['people'])}개, "
          f"영상 {'0 (검색 제외 중)' if VIDEO_NOINDEX else len(man['video'])}, 사이트맵 주소 {len(urls)}개")
    write_rss(man)
    # IndexNow: 지난번 사이트맵과 비교해 새로 생겼거나 날짜가 바뀐 주소만 모아 둔다 (배포 뒤 --indexnow로 Bing·네이버에 알린다)
    old_sm = {}
    try:
        old_sm = dict(re.findall(r"<loc>([^<]+)</loc><lastmod>([^<]+)</lastmod>", (ROOT / "sitemap.xml").read_text(encoding="utf-8")))
    except Exception:
        pass
    fresh = [u for u, lm in urls if old_sm.get(html.escape(u)) != lm]
    (ROOT / ".indexnow_urls.txt").write_text("\n".join(fresh[:5000]) + "\n", encoding="utf-8")
    (ROOT / f"{INDEXNOW_KEY}.txt").write_text(INDEXNOW_KEY, encoding="utf-8")
    (ROOT / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                                      + "".join(f"<url><loc>{html.escape(u)}</loc><lastmod>{lm}</lastmod></url>\n" for u, lm in urls) + "</urlset>\n", encoding="utf-8")
    MANIFEST.write_text(json.dumps(man, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"개별 페이지: 일간 {len(man['brief'])}개, 주간 {len(man['week'])}개, 종목 {len(man['stock'])}개, 영상 {len(man['video'])}개 (이번에 바뀐 페이지 {changed}개)")
    return changed


def indexnow():
    """배포가 끝난 뒤 실행한다: 이번에 바뀐 주소를 IndexNow(Bing 등)와 네이버에 알린다."""
    import urllib.request
    try:
        urls_ = [u for u in (ROOT / ".indexnow_urls.txt").read_text(encoding="utf-8").split("\n") if u.strip()]
    except Exception:
        urls_ = []
    if not urls_:
        print("IndexNow: 새로 알릴 주소가 없다")
        return
    host = SITE.split("//")[-1].strip("/")
    body = json.dumps({"host": host, "key": INDEXNOW_KEY, "keyLocation": f"{SITE.rstrip('/')}/{INDEXNOW_KEY}.txt", "urlList": urls_}).encode()
    for ep in ("https://api.indexnow.org/indexnow", "https://searchadvisor.naver.com/indexnow"):
        try:
            req = urllib.request.Request(ep, data=body, headers={"Content-Type": "application/json; charset=utf-8"})
            with urllib.request.urlopen(req, timeout=30) as r:
                print(f"IndexNow {ep.split('/')[2]}: {len(urls_)}개 주소 알림 → 응답 {r.status}")
        except Exception as e:
            print(f"IndexNow {ep.split('/')[2]} 실패: {str(e)[:150]}")


if __name__ == "__main__":
    if "--indexnow" in sys.argv:
        indexnow()
    else:
        build()
