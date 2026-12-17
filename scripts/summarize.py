#!/usr/bin/env python3
"""유튜브 영상을 제미나이로 요약해서 videos.js에 추가한다.

사용법
  python scripts/summarize.py <영상주소> [<영상주소> ...]   (주소를 직접 준다)
  python scripts/summarize.py                                (주소 없이 실행하면 channels.json의 채널에서 새 영상을 찾아 요약한다)
필요한 것: 환경변수 GEMINI_API_KEY (GitHub 비밀 저장 공간에서 넣어 준다)
"""
import datetime
import json
import os
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

# 모델 이름은 여기(또는 워크플로 파일의 GEMINI_MODEL)에서 바꾼다.
try:
    sys.stdout.reconfigure(line_buffering=True)  # 로그가 바로바로 보이게 한다
except Exception:
    pass

MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.6-flash")
CALL_TIMEOUT = int(os.environ.get("GEMINI_TIMEOUT", "200"))  # 제미나이 응답을 기다리는 최대 시간(초)
STATS = []   # (모델, 결과) 기록. 결과는 ok / busy / dead
DEAD = set()  # 이번 실행에서 쓸 수 없다고 확인된 모델
MODEL_STATS = {}  # 모델별 누적 기록 (state.json의 models). 잘 되는 모델을 먼저 쓰는 데 쓴다

DATA = Path(__file__).resolve().parent.parent / "videos.js"
HEADER = "/* 영상 목록. 자동화(scripts/summarize.py)가 갱신하는 파일이다. 직접 고칠 때는 JSON 형식을 지킨다. */\n"
TIME_RE = re.compile(r"^\d{1,2}:\d{2}(:\d{2})?$")
ID_RE = re.compile(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{11})")

# 숫자 지표 이름 목록 (프롬프트와 canon_label이 같이 쓴다)
NUM_LABELS = ["코스피 지수", "코스닥 지수", "나스닥 지수", "S&P500 지수", "다우 지수", "닛케이 지수", "필라델피아 반도체 지수",
              "원/달러 환율", "엔/달러 환율", "달러 인덱스", "미국 10년물 국채 금리", "미국 2년물 국채 금리", "미국 국채 금리",
              "한국 국고채 금리", "미국 기준금리", "한국 기준금리", "외국인 순매도", "외국인 순매수", "기관 순매도", "기관 순매수",
              "개인 순매도", "개인 순매수", "신용잔고",
              "반대매매", "고객예탁금", "비트코인 가격", "금 가격", "국제유가", "물가", "고용 지표", "GDP 성장률",
              "PER·PBR", "기업 실적", "목표 주가", "주가 등락률", "시가총액", "수출"]

PROMPT = """너는 한국 경제·투자 유튜브 영상을 요약하는 편집자다. 영상을 보고 아래 규칙대로 JSON으로만 답해라.

규칙
- 문체는 모두 '~다'로 통일한다.
- 한자는 쓰지 않는다. 자막에 한자어가 나와도 한글로 쓴다(예: 枯渴 → 고갈, 現金 → 현금). 꼭 필요한 영어 약어(AI, HBM, FOMC 등)는 그대로 써도 된다.
- people: 영상에 직접 나와 말하는 사람의 이름을 쉼표로 적는다. 제목·설명에 '이름 + 직함'(예: 김현우 소장)으로 나온 표기를 그대로 따르고, 이름을 줄이거나 자르지 않는다(자막은 이름을 잘못 받아 적는 일이 많다). 따옴표 안의 말이나 '이렇게', '오늘' 같은 일반 단어는 이름이 아니다. 모르면 빈 문자열.
- hook: 이 영상의 핵심 주장을 검색 제목처럼 짧게 쓴 한 구절. 공백 포함 22자 이내, 명사형이나 짧은 구로 끝낸다(예: '코스피 바닥 확인 중, 섹터 트레이딩 유효'). 유튜브 제목을 베끼지 않는다.
- speakers: 출연자가 여러 명이면, 누가 어떤 의견을 말했는지 출연자별로 쓴다.
  - 진행자가 이름을 부르고 넘기는 대목('○○ 위원님은 어떻게 보세요?'), 자기소개, '앞서 ○○님 말씀처럼' 같은 흐름으로 말한 사람을 확실히 알 수 있을 때만 쓴다.
  - name은 people에 적은 이름 중 하나여야 한다. 진행자는 쓰지 않는다.
  - view는 그 사람이 한 말만으로 쓴 결론 한 문장(공백 포함 50자 안팎). 다른 출연자의 말을 섞지 않는다.
  - mood는 그 사람 의견의 분위기를 mood와 같은 다섯 단계로 쓴다.
  - 누가 말했는지 조금이라도 헷갈리면 그 사람은 빼라. 틀리게 붙이는 것보다 비워 두는 게 낫다. 출연자가 한 명이거나 확실한 사람이 없으면 빈 목록.
- conclusion: 영상의 핵심 결론. 짧게 쓴다. 공백 포함 55자 안팎으로, 최대 두 문장까지 허용한다. 한 문장에 정보를 여러 개 쉼표로 이어 붙이지 말고 핵심 하나만 담는다.
  - 출연자가 여러 명이고 의견이 갈리면, 한 사람 의견만 쓰지 말고 각자의 의견을 모두 담아 종합한다(예: '홍선애는 FOMC 전 반등을, 이권희·장우진은 추가 조정을 본다'). 이때는 공백 포함 70자까지 허용한다.
- vtype: 이 영상이 '의견' 영상인지 '뉴스' 영상인지 쓴다.
  - 의견: 출연자가 시장·종목을 어떻게 보는지, 앞으로 어떻게 될지, 어떻게 대응할지를 말한다. 시황 해설이라도 출연자의 판단이 들어가면 의견이다.
  - 뉴스: 있었던 일(지수 등락, 발표, 사건, 일정)을 전하는 데 그치고 출연자의 판단이나 전망이 거의 없다. 앵커가 소식을 읽어 주는 뉴스 브리핑, 지표 발표 속보 같은 것이다.
  - 애매하면 의견으로 쓴다.
- economic: 이 영상의 중심 내용이 경제·주식·투자·산업·부동산·재테크이면 true, 아니면 false다. 경제 채널 영상이어도 교육, 사회 사건, 건강, 재난, 경제 얘기가 거의 없는 정치·안보 등이 중심이면 false다.
- mood: 출연자가 '앞으로' 시장을 어떻게 보고, 지금 어떻게 대응하라고 권하는지를 '강한긍정', '약한긍정', '중립', '약한부정', '강한부정' 중 하나로 쓴다. 지금 장이 폭락 중이라는 '현재 상황'은 기준이 아니다.
  - 강한긍정: 상승을 확신하고 적극 매수·비중 확대를 권한다. 조건이나 경계가 거의 없다.
  - 약한긍정: 반등·상승을 기대하지만 조건을 붙이거나 분할 매수·보유 정도를 권한다. (예: "급락했지만 손절하지 말고 분할 매수할 때다")
  - 중립: 관망·확인 후 대응을 권하거나, 긍정과 부정 근거를 비슷하게 말하거나, 출연자끼리 의견이 갈리거나, 시장 전망이 아닌 내용이다. (예: "1월까지 기다리며 반등 신호를 확인하라")
  - 약한부정: 추가 하락을 경계하고 비중 축소·현금 확보를 권하지만, 큰 폭락까지 말하지는 않는다. (예: "반등이 와도 현금 비중을 늘려 둬라")
  - 강한부정: 큰 하락·위기를 경고하고 적극 매도나 대피를 권한다.
  - 긍정 쪽으로 쏠리지 않게 주의한다. '분할 매수하되 조심하라'처럼 긍정과 경계가 섞이면 강한긍정이 아니라 약한긍정, 경계가 더 크면 중립이나 약한부정이다.
- tags: 키워드 3개. '하락장', '외국인수급', '반도체', '금리', '환율'처럼 짧고 흔한 말을 우선 쓴다.
- parts: 영상 내용을 주제별로 2~4개 파트로 나눈다. 파트 제목(title)은 네가 정한다. 각 파트에 핵심 항목을 3~4개 넣는다. 항목 text는 '소제목: 설명' 형식으로 쓴다. 출연자의 전망이나 의견은 '~라고 본다', '~라고 주장한다'처럼 출연자의 말이라는 것이 드러나게 쓴다.
- 항목 설명은 영상을 안 본 사람이 읽고 '무엇이, 왜, 얼마나'를 알 수 있게 구체적으로 쓴다. 영상에 나온 숫자, 종목·기업·인물 이름, 근거를 넣는다.
  나쁜 예: '시장 악재: AI 투자 확대에 대한 노이즈가 커졌다고 본다.' (무슨 노이즈인지 모른다)
  좋은 예: '시장 악재: 오픈AI의 데이터센터 투자 축소설이 돌면서 AI 투자 사이클이 꺾이는 것 아니냐는 우려가 커졌다고 본다.'
  '중요하다고 본다', '불확실성이 커졌다', '보수적으로 대응해야 한다'처럼 어느 영상에나 쓸 수 있는 말만으로 항목을 채우지 않는다. 그런 결론이면 왜 그렇게 보는지 근거를 함께 쓴다.
- 항목마다 설명 끝맺음을 '~라고 본다'로만 반복하지 말고 '~라고 설명한다', '~라고 지적한다', '~라고 전망한다'처럼 내용에 맞게 쓴다.
- stocks: 중요하게 다룬 종목 최대 7개. name에는 종목명만 쓰고 괄호로 다른 이름을 덧붙이지 않는다. 줄임말이나 영어 대신 한국에서 흔히 쓰는 정식 이름을 쓴다(예: 하이닉스→SK하이닉스, 삼전→삼성전자, NVIDIA→엔비디아, 증권사 앱에 표시되는 종목명 기준). note에는 출연자가 그 종목에 대해 어떤 평가를 했는지(긍정, 부정, 이유)를 한 줄로 쓴다. '언급됐다'만 쓰지 않는다. tone에는 출연자가 이 종목의 앞으로를 어떻게 보는지 '긍정', '중립', '부정' 중 하나를 쓴다(영상 전체 분위기가 아니라 이 종목에 대한 시각. 매수·보유 권유나 상승 전망은 긍정, 매도·비중 축소나 하락 전망은 부정, 예시로 언급만 했거나 판단을 유보하면 중립).
- numbers: 가장 중요한 숫자 4~5개만. label은 그 숫자가 가리키는 지표 이름이다. 다음 목록에 맞는 게 있으면 반드시 그 이름을 글자 그대로 쓴다: {NUM_LABELS}. 목록에 없으면 짧은 명사구로 쓰고, 지표라고 하기 어려우면 '기타'로 쓴다. 숫자가 금액이면 그 금액의 주체 기준으로 고른다(예: 외국인이 판 금액은 코스피 지수가 아니라 외국인 순매도, 산 금액은 외국인 순매수). 외국인 순매도·순매수는 외국인 투자자가 한국 증시에서 사고판 금액에만 쓴다. ETF 자금 유출입, 서학개미(국내 개인)의 해외주식 매수처럼 주체가 다르면 그 주체에 맞는 이름을 쓴다(예: 비트코인 ETF 자금 유출). value는 영상에서 말한 단위와 기준 그대로 적고, 단위나 기준이 분명하지 않으면 '(단위 불명확)'을 붙인다. note는 그 숫자가 '무엇의' 숫자인지 주어를 밝히고, 출연자가 왜 이 숫자를 꺼냈는지와 그것으로 어떤 판단·해석을 했는지까지 담아 한두 문장(공백 포함 60자 안팎)으로 쓴다. 숫자 카드만 따로 떼어 봐도 이 영상에서 그 숫자가 어떤 의미였는지 알 수 있게 쓴다. '~를 나타낸다', '~의 수치다'처럼 숫자의 정의만 적는 문장은 쓰지 않는다.
  나쁜 예: label '나스닥 지수', value '0.45%', note '나스닥 지수 전일 등락률을 나타낸다.' (정의만 있고 왜 나왔는지 없다)
  좋은 예: label '나스닥 지수', value '0.45%', note '나스닥이 전날 0.45% 오르는 데 그쳐 반도체 반등이 아직 약하다는 근거로 들었다.'
  나쁜 예: value '2.894조 달러', note '10월 28일 기준 저점을 기록한 후 회복세로 전환되었다고 설명한다.' (무엇이 2.894조 달러인지 없다)
  좋은 예: label '미국 지급준비금', value '2.894조 달러', note '미국 은행들의 지급준비금이 10월 28일 이 수준에서 바닥을 찍고 회복 중이라고 설명한다.'
  label은 가능한 한 구체적인 지표 이름으로 쓰고, 정말 지표로 묶을 수 없을 때만 '기타'로 쓴다.
  kind는 그 숫자의 성격을 '현재', '전망', '과거' 중 하나로 쓴다. 지금 시점의 수치나 최근 실적이면 현재, 앞으로의 예상·목표·목표가면 전망, 지난 기록이나 비교용 과거 수치면 과거다.
- time: 해당 내용이 영상에서 나오는 시간. 링크나 주소 없이 '분:초' 글자만 적는다. 예: 06:34 (1시간이 넘으면 1:05:30). 확실하지 않으면 빈 문자열로 둔다.
- 영상에 없는 내용은 쓰지 않는다. 네가 아는 정보로 영상 내용의 사실 여부를 판단하거나 정정하지 않는다. 추측하지 않는다.
"""


# ---------- 제한 시간 ----------
def run_with_timeout(fn, seconds):
    """fn을 실행하되 seconds초 안에 안 끝나면 TimeoutError를 낸다."""
    box = {}

    def target():
        try:
            box["v"] = fn()
        except BaseException as e:
            box["e"] = e

    t = threading.Thread(target=target, daemon=True)
    t.start()
    t.join(seconds)
    if t.is_alive():
        raise TimeoutError(f"{seconds}초 안에 응답이 없다")
    if "e" in box:
        raise box["e"]
    return box["v"]


def model_rate(m):
    c = MODEL_STATS.get(m, {})
    return (c.get("ok", 0) + 1) / (c.get("ok", 0) + c.get("busy", 0) + 2)


# ---------- 제미나이 호출 (이 함수만 외부 라이브러리를 쓴다) ----------
def is_lite(m):
    return "lite" in (m or "")


# ---------- 자막(스크립트) 시험 ----------
def fetch_transcript(vid):
    """유튜브 자막을 가져온다. [(시작초, 글)] 목록. 실패하면 예외를 낸다."""
    from youtube_transcript_api import YouTubeTranscriptApi
    langs = ["ko", "en"]
    try:  # 새 버전
        got = YouTubeTranscriptApi().fetch(vid, languages=langs)
        return [(float(x.start), x.text) for x in got]
    except AttributeError:  # 옛 버전
        got = YouTubeTranscriptApi.get_transcript(vid, languages=langs)
        return [(float(x["start"]), x["text"]) for x in got]


class NoSubs(Exception):
    """자막이 아직 없거나 꺼져 있다 (로봇 의심과 다르다)"""


def proxy_on():
    return bool(os.environ.get("PROXY_USER") and os.environ.get("PROXY_PASS"))


def fetch_transcript_proxy(vid):
    """가정용 주소 프록시(Webshare)를 거쳐 자막만 가볍게 받는다 (12월 7일). [(시작초, 글)]
    GitHub 서버 주소는 유튜브가 막아서, 자막 요청만 일반 가정집 인터넷 주소를 거친다. 쿠키는 쓰지 않는다."""
    from youtube_transcript_api import YouTubeTranscriptApi
    from youtube_transcript_api.proxies import WebshareProxyConfig
    user = re.sub(r"-rotate$", "", os.environ["PROXY_USER"].strip())  # 라이브러리가 '-rotate'를 알아서 붙인다
    pw = os.environ["PROXY_PASS"].strip()
    try:
        pc = WebshareProxyConfig(proxy_username=user, proxy_password=pw, retries_when_blocked=3)
    except TypeError:
        pc = WebshareProxyConfig(proxy_username=user, proxy_password=pw)
    try:
        got = YouTubeTranscriptApi(proxy_config=pc).fetch(vid, languages=["ko", "en"])
        return [(float(x.start), x.text) for x in got]
    except Exception as ex:
        name = type(ex).__name__
        if name in ("NoTranscriptFound", "TranscriptsDisabled"):
            raise NoSubs(name)
        if name in ("RequestBlocked", "IpBlocked"):
            raise BotCheck(f"프록시 주소도 막혔다 ({name})")
        raise


def parse_json3(raw):
    """유튜브 자막(json3 형식)을 [(시작초, 글)]로 바꾼다."""
    data = json.loads(raw)
    out = []
    for ev in data.get("events") or []:
        text = "".join(sg.get("utf8", "") for sg in ev.get("segs") or []).replace("\n", " ").strip()
        if text:
            out.append((ev.get("tStartMs", 0) / 1000, text))
    return out


MEMBERS_RE = re.compile(r"members[- ]only|join this channel|channel's members|회원 전용|멤버십 전용|BADGE_STYLE_TYPE_MEMBERS_ONLY", re.I)


class MembersOnly(Exception):
    """채널 회원(멤버십)만 볼 수 있는 영상"""


class BotCheck(Exception):
    """유튜브가 '로봇이 아닌지 로그인해서 확인하라'고 막은 경우. 방법을 바꿔 다시 두드리면 더 오래 막히니 바로 멈춘다."""


BOT_RE = re.compile(r"Sign in to confirm|not a bot|confirm you.re not", re.I)


class _YLog:
    """yt-dlp가 남기는 경고를 모아 둔다 (실패 원인을 로그에 보여 주기 위해)"""
    def __init__(self):
        self.msgs = []

    def debug(self, m):
        pass

    def info(self, m):
        pass

    def warning(self, m):
        self.msgs.append(str(m))

    def error(self, m):
        self.msgs.append(str(m))


def fetch_transcript_ytdlp(vid, cookiefile=""):
    """yt-dlp로 자막을 가져온다. 쿠키 파일이 있으면 로그인한 상태로 요청한다.
    자막 목록이 비어 오면 유튜브에 요청하는 방식(웹, 모바일 웹, TV 등)을 바꿔 가며 다시 시도한다."""
    import yt_dlp
    reasons = []
    for client in [None] + [c.strip() for c in os.environ.get("YTDLP_CLIENTS", "").split(",") if c.strip()]:
        log = _YLog()
        opts = {"skip_download": True, "quiet": True, "no_warnings": False, "ignore_no_formats_error": True, "logger": log}
        if cookiefile:
            opts["cookiefile"] = cookiefile
        if client:
            opts["extractor_args"] = {"youtube": {"player_client": [client]}}
        name = client or "기본"
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(f"https://www.youtube.com/watch?v={vid}", download=False)
                pools = [("수동 자막", info.get("subtitles") or {}), ("자동 자막", info.get("automatic_captions") or {})]
                for kind, pool in pools:
                    for lang in ("ko", "ko-orig", "ko-KR"):
                        for f in pool.get(lang) or []:
                            if f.get("ext") == "json3" and f.get("url"):
                                try:
                                    raw = ydl.urlopen(f["url"]).read().decode("utf-8")
                                except Exception as e:
                                    reasons.append(f"{name}: 자막 내용 받기 실패({str(e)[:60]})")
                                    continue
                                lines = parse_json3(raw)
                                if lines:
                                    return lines, f"{kind}({lang}, {name})"
                langs = sorted(set(pools[0][1]) | {k for k in pools[1][1] if k.startswith(("ko", "en"))})
                hint = ""
                joined = " ".join(log.msgs)
                if BOT_RE.search(joined):
                    raise BotCheck(f"{name}: 로그인 확인 요구 (유튜브가 로봇으로 의심했다. 다른 방법은 시도하지 않는다)")
                if "Sign in" in joined or "cookies" in joined.lower():
                    hint = " / 로그인 확인 요구(쿠키 문제일 수 있다)"
                reasons.append(f"{name}: 영상 형식 {len(info.get('formats') or [])}개, 자막 {', '.join(langs) or '없음'}{hint}")
        except BotCheck:
            raise
        except Exception as e:
            if MEMBERS_RE.search(str(e)) or MEMBERS_RE.search(" ".join(log.msgs)):
                raise MembersOnly("회원전용 영상")
            if BOT_RE.search(str(e)) or BOT_RE.search(" ".join(log.msgs)):
                raise BotCheck(f"{name}: 로그인 확인 요구 (유튜브가 로봇으로 의심했다. 다른 방법은 시도하지 않는다)")
            reasons.append(f"{name}: {str(e).splitlines()[0][:80] if str(e) else type(e).__name__}")
    raise RuntimeError("한국어 자막을 못 받았다 → " + " | ".join(reasons)[:400])


def mmss(sec):
    sec = int(sec)
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60:02d}:{sec % 60:02d}"


PROMPT = PROMPT.replace("{NUM_LABELS}", ", ".join(NUM_LABELS))
TRANSCRIPT_PROMPT = PROMPT.replace("영상을 보고 아래 규칙대로", "아래 자막(대본)을 읽고 아래 규칙대로") + """
- 입력은 영상의 자동 자막이다. 각 줄 앞의 [분:초]가 그 말이 나온 시간이다. time에는 이 시간을 쓴다.
- 자동 자막이라 종목명, 숫자, 사람 이름이 소리 나는 대로 잘못 적혀 있을 수 있다. 문맥으로 분명할 때만 바로잡고, 애매하면 그 항목을 쓰지 않는다.

자막:
"""


def transcript_test(target=""):
    """GitHub 서버에서 자막을 가져올 수 있는지, 자막으로 요약하면 품질이 어떤지 시험한다. 사이트에는 아무것도 저장하지 않는다."""
    videos = load()
    if target:
        vids = [video_id(target)] if video_id(target) else []
    else:
        vids = [video_id(v["url"]) for v in videos[:3]]
    print("자막 가져오기 시험 (사이트에는 저장하지 않는다)")
    cookie = os.environ.get("YT_COOKIES_FILE", "")
    if cookie and not (os.path.exists(cookie) and os.path.getsize(cookie) > 50):
        cookie = ""
    methods = [("기본(쿠키 없음)", lambda v: (fetch_transcript(v), "youtube-transcript-api"))]
    methods.append(("yt-dlp + 쿠키" if cookie else "yt-dlp(쿠키 없음)", lambda v: fetch_transcript_ytdlp(v, cookie)))
    print("쿠키: " + ("있음 (GitHub 비밀값 YOUTUBE_COOKIES)" if cookie else "없음"))
    got = None
    for name, fn in methods:
        print(f"\n[방법] {name}")
        for n, vid in enumerate(vids):
            if n:
                time.sleep(5)  # 클라우드 서버에서 연달아 요청하면 유튜브가 막기 쉬워서 간격을 둔다
            try:
                lines, how = fn(vid)
                chars = sum(len(t) for _, t in lines)
                print(f"  성공: {vid} | {how} | 자막 {len(lines)}줄, {chars}자 | 첫 줄: {lines[0][1][:40] if lines else ''}")
                if got is None and lines:
                    got = (vid, lines)
            except Exception as e:
                print(f"  실패: {vid} | {type(e).__name__}: {str(e).splitlines()[0][:200] if str(e) else ''}")
    if not got:
        print("\n결과: 어떤 방법으로도 자막을 못 가져왔다.")
        return 0
    vid, lines = got
    text = "\n".join(f"[{mmss(st)}] {t}" for st, t in lines)
    print(f"\n자막으로 요약해 본다: {vid} (자막 {len(text)}자)")
    t0 = time.time()
    out = call_json(TRANSCRIPT_PROMPT + text, summary_schema, "TRANSCRIPT_MODELS", "gemini-3.6-flash,gemini-3.5-flash,gemini-4-hydrogen,gemini-3.7-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite", 180)
    print(f"  걸린 시간: {time.time() - t0:.0f}초")
    old = next((v for v in videos if video_id(v["url"]) == vid), None)

    def show(label, conclusion, parts, stocks, numbers):
        print(f"\n===== {label} =====")
        print(f"결론: {conclusion}")
        for p in parts:
            print(f"[{p['t']}]")
            for t, x in p["items"]:
                print(f"  {t:>6} {x}")
        print("종목: " + " / ".join(f"{s[1]}({s[2]})" for s in stocks))
        print("숫자: " + " / ".join(f"{n[1]} - {n[2]}" for n in numbers))

    try:
        new = clean(out, f"https://www.youtube.com/watch?v={vid}", "", "", "")
        show("자막으로 만든 요약", new["conclusion"], new["parts"], new["stocks"], new["numbers"])
    except Exception as e:
        print(f"  자막 요약 정리 실패: {e}")
    if old:
        show(f"지금 사이트의 요약 (영상으로 만든 것, {old.get('model', '모델 기록 없음')})", old.get("conclusion"), old.get("parts") or [], old.get("stocks") or [], old.get("numbers") or [])
    return 0


SLOT_NAMES = ("저녁(17~24시)", "새벽(0~7시)", "오전(7~12시)", "오후(12~17시)")


def budget_window(now):
    """영상 예산의 '하루'와 지금까지 쓸 수 있는 누적 시간(초)을 돌려준다.
    하루는 오후 5시에 시작하고, 시간대별 몫(SLOT_BUDGET_MIN)을 차례로 더한다. 앞 시간대에서 안 쓴 몫은 뒤로 넘어간다."""
    k = now.astimezone(KST) - datetime.timedelta(hours=17)
    day = k.strftime("%Y-%m-%d")
    h = k.hour  # 0~6: 17~24시, 7~13: 0~7시, 14~18: 7~12시, 19~23: 12~17시
    idx = 0 if h < 7 else 1 if h < 14 else 2 if h < 19 else 3
    slots = [int(x) for x in os.environ.get("SLOT_BUDGET_MIN", "170,0,200,100").split(",")][:4]
    slots += [0] * (4 - len(slots))
    return "17시~" + day, sum(slots[:idx + 1]) * 60, SLOT_NAMES[idx]  # 예전(자정 기준) 기록과 이름이 겹치지 않게 앞에 붙인다


def summary_schema():
    from pydantic import BaseModel

    class Item(BaseModel):
        time: str
        text: str

    class SPart(BaseModel):
        title: str
        items: list[Item]

    class Stock(BaseModel):
        time: str
        name: str
        note: str
        tone: str

    class Num(BaseModel):
        time: str
        label: str
        value: str
        note: str
        kind: str

    class Speaker(BaseModel):
        name: str
        view: str
        mood: str

    class Summary(BaseModel):
        people: str
        conclusion: str
        economic: bool
        vtype: str
        mood: str
        tags: list[str]
        parts: list[SPart]
        stocks: list[Stock]
        numbers: list[Num]
        speakers: list[Speaker]
        hook: str

    return Summary


# 채널마다 거의 매번 나오는 고정 출연자. 제목에 이름이 없을 때 자막만 듣고 이름을 틀리게 적는 걸 막는다
CHANNEL_FALLBACK = {"채국장", "에디", "미주은", "소수몽키", "전인구경제연구소", "김작가"}  # 다른 출연자가 없을 때만 주인을 출연자로 침
CHANNEL_HOSTS = {"전인구경제연구소": "전인구", "김작가": "김작가", "증시각도기TV": "곽상준", "체슬리TV": "박세익", "채국장": "채국장", "에디": "에디", "미주은": "미주은", "소수몽키": "소수몽키"}
# 진행자: 영상 제목에 이름이 나와도 출연자(의견을 말하는 사람)가 아니다. 출연자 목록에서 빼고 따로 둔다.
# 직접 적은 이름 + 자동으로 찾은 이름(그 채널 영상 여러 편에 나오는데 제목에서 한 번도 직함 없이만 나온 사람)
MC_NAMES = {"삼프로TV": ["김동환", "이진우", "정영진", "서동주", "여도은", "홍선애", "명민준", "박가영", "권다영", "서수진"]}
MC_ROLE = re.compile(r"(대표|부사장|사장|회장|단장|교수|기자|센터장|본부장|위원|애널리스트|이코노미스트|팀장|부장|실장|소장|원장|이사|전무|상무|박사|작가|변호사|세무사|회계사|PD|CIO|CEO|파트너|매니저|수석|과장|차장|연구원|편집장|운용역|트레이더|전문가|의원|장관|총재)")


def meta_note(title, channel, desc=""):
    """요약할 때 같이 넘기는 참고 정보. 제목·채널·설명 표기는 정확하니 이름 표기는 이쪽을 따르게 한다."""
    if not (title or channel):
        return ""
    return ("\n참고 정보 (영상 제목, 채널 이름, 영상 설명은 정확한 표기다)\n"
            f"- 채널: {channel}\n- 제목: {title}\n"
            + (f"- 영상 설명(앞부분): {desc[:400]}\n" if desc else "")
            + "- 출연자 이름은 제목·설명에 '이름 + 직함'으로 나온 표기를 그대로 쓴다. 자막에서 들린 이름보다 이쪽이 정확하다.\n"
            "- 사람 이름, 회사·종목 이름이 제목에 나오면 자막이나 소리보다 제목 표기를 따른다. people에는 제목에 나온 출연자 이름 표기를 그대로 쓴다.\n"
            + next((f"- 이 채널의 고정 출연자는 {h}이다. 자막에서 비슷하게 들리는 이름이 나오면 {h}으로 적는다.\n"
                    for k, h in CHANNEL_HOSTS.items() if k.lower() in (channel or "").lower().replace(" ", "")), "")
            + next((f"- {', '.join(ns)}은(는) 이 채널의 진행자다. 진행자의 질문이나 맞장구는 출연자 의견으로 요약하지 말고, 출연자(게스트)가 한 말을 중심으로 요약한다.\n"
                    for k, ns in MC_NAMES.items() if k.lower() in (channel or "").lower().replace(" ", "")), ""))


_HANGUL_NAME = re.compile(r"[가-힣]{2,4}")


def fix_people(people, title):
    """출연자 이름을 영상 제목 표기에 맞춘다. 자동 자막 때문에 '최일호'가 '최로'처럼 잘못 들어가는 걸 바로잡는다.
    제목에 같은 이름이 있으면 그대로, 성이 같은 이름이 제목에 하나뿐이면 그 이름으로 바꾼다."""
    if not people or not title:
        return people
    cands = {w for w in re.split(r"[^가-힣]+", title) if len(w) == 3}  # 한국 이름은 대부분 세 글자
    out = []
    for p_ in [x.strip() for x in people.split(",") if x.strip()]:
        nm = p_.split()[0]
        if nm in title or not _HANGUL_NAME.fullmatch(nm):
            out.append(p_)
            continue
        same = sorted(c for c in cands if c[0] == nm[0] and c != nm)
        out.append(p_.replace(nm, same[0], 1) if len(same) == 1 else p_)
    return ", ".join(dict.fromkeys(out))


# 출연자 이름 검증: AI가 뽑은 이름을 제목·설명·자막에서 근거를 찾아 확인한다.
# - 따옴표 안의 말, 흔한 일반 단어는 이름이 아니다 ('이렇게 시작하세요'의 '이렇게')
# - 제목·설명에 '이름 + 직함'으로 나온 더 긴 이름이 있으면 그걸로 고친다 ('김현' → '김현우 소장'의 '김현우')
# - 근거(제목·설명에 나옴, 자막에서 직함·호칭과 함께 나옴, 채널 고정 출연자, 전에도 여러 번 나온 사람)가 없으면 뺀다
PERSON_ROLE = re.compile(MC_ROLE.pattern[:-1] + r"|아나운서|앵커|MC|님|씨)")
NAME_STOP = set("""이렇게 그렇게 저렇게 이런 그런 저런 이것 그것 저것 여기 거기 저기 지금 오늘 내일 어제 진짜 정말 이제 바로 결국 그냥 다시 먼저 모두 우리 여러분
지금은 오늘은 이번 다음 올해 내년 작년 주식 시장 증시 코스피 코스닥 투자 경제 금리 환율 반도체 미국 한국 중국 일본 전망 분석 긴급 속보 단독 특집 라이브 생방송
돈 부자 개미 고수 형님 선생님 대표님 박사님 소장님 기자님 사회초년생 직장인 초보""".split())
KNOWN_PEOPLE = set()  # 전에 여러 영상에 나온 출연자 (실행 시작 때 채운다)
FEED_DESC = {}  # 이번 실행에서 채널 목록(RSS·API)으로 받은 영상 설명 {영상 ID: 설명}


def _quoted(text):
    return {w for q in re.findall(r"['\"‘’“”「」『』](.{1,20}?)['\"‘’“”「」『』]", text or "") for w in re.findall(r"[가-힣]{2,}", q)}


def name_cands(text):
    """'김현우 소장', '임민소 아나운서'처럼 직함·호칭이 붙어 나온 이름들."""
    # 이름은 앞뒤가 끊긴 2~4글자, 바로 뒤에 직함이 오거나 소속 한 단어를 사이에 두고 직함이 온다 ('이지환 오로라투자자문 대표')
    pat = r"(?<![가-힣])([가-힣]{2,4})(?=(?![가-힣])\s*(?:[가-힣A-Za-z0-9&]+\s*)?(?:" + PERSON_ROLE.pattern + r"))"  # 겹쳐도 다 찾게 뒤쪽은 미리보기로
    return {m.group(1) for m in re.finditer(pat, text or "") if m.group(1) not in NAME_STOP}


def check_people(people, title, desc="", transcript="", channel="", strict=True):
    """strict=False: 예전 영상처럼 설명·자막이 없을 때. 일반 단어·따옴표 속 말만 빼고 나머지는 그대로 둔다."""
    src = f"{title} {desc}"
    cands = name_cands(src)
    quoted = _quoted(title) | _quoted(desc)
    host = next((h for k, h in CHANNEL_HOSTS.items() if k.lower() in (channel or "").lower().replace(" ", "")), "")
    out = []
    for p_ in [x.strip() for x in re.split(r"[,·]", people or "") if x.strip()]:
        nm = (p_.split() or [""])[0]
        if nm in NAME_STOP or (nm in quoted and nm not in cands):
            continue
        longer = sorted(c for c in cands | name_cands(transcript[:20000]) if c != nm and c.startswith(nm))
        if len(longer) == 1:
            p_, nm = p_.replace(nm, longer[0], 1), longer[0]
        ok = (not strict or nm in cands or nm == host or nm in src or nm in KNOWN_PEOPLE
              or (transcript and re.search(re.escape(nm) + r"\s*(?:" + PERSON_ROLE.pattern + r")", transcript)))
        if ok:
            out.append(p_)
    if not out:  # AI가 못 찾았거나 다 빠졌으면 제목에 직함과 함께 나온 이름을 쓴다
        out = sorted(c for c in name_cands(title) if len(c) == 3)  # 한국 이름은 대부분 세 글자 (회사 이름이 섞이지 않게)
    return ", ".join(dict.fromkeys(out))


def build_known_people(videos):
    from collections import Counter
    # 출연자와 진행자 둘 다 센다 (진행자로 옮겨진 사람도 다음 영상에서 이름이 빠지지 않게: 그래야 다시 진행자로 분리된다)
    c = Counter(n for v in videos for n in {(x.strip().split() or [""])[0] for x in re.split(r"[,·]", (v.get("people") or "") + "," + (v.get("hosts") or "")) if x.strip()})
    KNOWN_PEOPLE.clear()
    KNOWN_PEOPLE.update(n for n, k in c.items() if k >= 3 and n not in NAME_STOP)


def video_desc(vid):
    """영상 설명을 읽는다. 이번 실행에서 받은 채널 목록 → 유튜브 공식 API(키가 있으면) → 영상 페이지 순서로 시도한다."""
    if FEED_DESC.get(vid):
        return FEED_DESC[vid]
    key = os.environ.get("YOUTUBE_API_KEY", "")
    if key:
        try:
            d = json.loads(http_get(f"https://www.googleapis.com/youtube/v3/videos?part=snippet&id={vid}&key={key}"))
            items = d.get("items") or []
            if items:
                return " ".join((items[0]["snippet"].get("description") or "").split())[:600]
        except Exception:
            pass
    try:
        html = http_get(f"https://www.youtube.com/watch?v={vid}&hl=ko", timeout=15)
        m = re.search(r'"shortDescription":"((?:[^"\\]|\\.)*)"', html)
        return json.loads('"' + m.group(1) + '"')[:600] if m else ""
    except Exception:
        return ""


def people_recheck(videos, state, limit=15):
    """이미 저장된 영상의 출연자 이름을 영상 설명으로 다시 확인한다.
    제목에도 없고 전에 나온 적도 없는 이름(잘렸거나 잘못 뽑혔을 수 있는 이름)이 있는 영상만, 한 번씩만 본다.
    설명에 '김현우 소장'이 있으면 '김현'을 '김현우'로 늘린다."""
    state.pop("pcheck", None)  # 처음 버전은 설명을 못 읽어도 '확인함'으로 적어 버렸다. 그 기록은 버리고 새로 확인한다
    done = state.setdefault("pcheck2", {})
    cut = (datetime.datetime.now(KST) - datetime.timedelta(days=60)).strftime("%Y-%m-%d")
    n = fixed = 0
    for v in videos:
        if n >= limit:
            break
        vid = video_id(v.get("url") or "")
        if not vid or done.get(vid) == 1 or (v.get("date") or "") < cut or not v.get("people"):
            continue
        title = v.get("title") or ""
        host = next((h for k, h in CHANNEL_HOSTS.items() if k.lower() in (v.get("channel") or "").lower().replace(" ", "")), "")
        names = [(x.strip().split() or [""])[0] for x in re.split(r"[,·]", v["people"]) if x.strip()]
        if all(nm in title or nm in KNOWN_PEOPLE or nm == host for nm in names):
            done[vid] = 1  # 다 근거가 있다
            continue
        n += 1
        desc = (state.get("vdesc") or {}).get(vid) or video_desc(vid)
        if not desc:  # 이번엔 설명을 못 읽었다. 세 번까지는 다음 실행에서 다시 해 본다
            done[vid] = (done.get(vid, 0) or 0) - 1
            if done[vid] <= -3:
                done[vid] = 1
            continue
        done[vid] = 1
        new = check_people(v["people"], title, desc, "", v.get("channel") or "", strict=False)
        if new and new != v["people"]:
            print(f"  출연자 이름을 영상 설명으로 바로잡았다: {v['people']} → {new} ({title[:30]})")
            v["people"] = new
            fixed += 1
    return fixed


def find_mcs(videos):
    """채널별 진행자 이름 모음. 직접 적은 이름 + 자동 판단."""
    from collections import Counter
    by = {}
    for v in videos:
        by.setdefault(v.get("channel") or "", []).append(v)
    out = {}
    for ch, vs in by.items():
        mc = set(n for k, ns in MC_NAMES.items() if k.lower().replace(" ", "") in ch.lower().replace(" ", "") for n in ns)
        c, role = Counter(), set()
        for v in vs:
            t = v.get("title") or ""
            for n in {(x.strip().split() or [""])[0] for x in ((v.get("people") or "") + "," + (v.get("hosts") or "")).split(",")}:
                if re.fullmatch(r"[가-힣]{2,4}", n) and n in t:
                    c[n] += 1
                    if re.search(re.escape(n) + r"\s*(\S+\s*)?" + MC_ROLE.pattern, t):
                        role.add(n)
        main = {h for k, h in CHANNEL_HOSTS.items() if k.lower() in ch.lower().replace(" ", "")}
        mc |= {n for n, k in c.items() if k >= 5 and k / max(len(vs), 1) >= 0.25 and n not in role and n not in main}
        if mc:
            out[ch] = mc
    return out


def split_hosts(videos):
    """출연자 목록에서 진행자를 빼서 hosts 칸으로 옮긴다 (이미 옮긴 건 그대로)."""
    mcs, n = find_mcs(videos), 0
    for v in videos:
        mc = mcs.get(v.get("channel") or "", set())
        if not mc or not v.get("people"):
            continue
        ps = [x.strip() for x in v["people"].split(",") if x.strip()]
        keep = [x for x in ps if (x.split() or [""])[0] not in mc]
        moved = [x for x in ps if x not in keep]
        if moved:
            v["people"] = ", ".join(keep)
            v["hosts"] = ", ".join(dict.fromkeys([x.strip() for x in (v.get("hosts") or "").split(",") if x.strip()] + moved))
            n += 1
    if n:
        print(f"진행자를 출연자에서 뺐다: {n}편 (" + ", ".join(f"{ch}: {'·'.join(sorted(ns))}" for ch, ns in mcs.items()) + ")")
    return n


def fix_people_all(videos):
    n = 0
    build_known_people(videos)
    for v in videos:
        old = v.get("people") or ""
        new = fix_people(old, v.get("title") or "")
        if new:  # 예전에 잘못 들어간 일반 단어·따옴표 속 말을 뺀다 (설명·자막이 없으니 제목과 이전 기록으로만 확인)
            new = check_people(new, v.get("title") or "", "", "", v.get("channel") or "", strict=False) or new
        if not new.strip():  # 출연자를 못 찾았으면 그 채널의 고정 출연자로 (예: 채국장 채널은 채국장)
            new = next((h for k, h in CHANNEL_HOSTS.items() if k.lower() in (v.get("channel") or "").lower().replace(" ", "")), "")
        if new and new != old:
            v["people"] = new
            n += 1
    if n:
        print(f"출연자 이름을 영상 제목 표기에 맞췄다: {n}편")
    return n


FPS_OK = [True]  # 영상 프레임 수 줄이기 설정이 받아들여지는지 (거절되면 이번 실행에서는 끈다)


def video_part(types, video_url):
    """영상을 넘길 때 화면을 몇 초에 한 장 볼지 정한다. 소리는 그대로 다 듣는다."""
    fps = float(os.environ.get("VIDEO_FPS", "0.2") or 0)
    if fps and FPS_OK[0]:
        try:
            return types.Part(file_data=types.FileData(file_uri=video_url), video_metadata=types.VideoMetadata(fps=fps))
        except Exception:
            FPS_OK[0] = False
    return types.Part(file_data=types.FileData(file_uri=video_url))


def call_gemini(video_url, allow_lite=True, transcript=None, title="", channel="", desc=""):
    """영상을 요약한다. transcript(자막 글)가 있으면 영상 대신 자막을 읽고 요약한다.
    allow_lite가 False면 품질이 낮은 lite 모델은 쓰지 않는다."""
    from google import genai
    from google.genai import types

    Summary = summary_schema()
    meta = meta_note(title, channel, desc)
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    # 모델을 차례로 한 번씩 시도한다. 한 모델이 바쁘면 바로 다음 모델로 넘어가고, 전부 바쁘면 잠깐 쉬었다가 처음부터 다시 돌린다.
    fallbacks = os.environ.get("GEMINI_FALLBACKS", "gemini-3.5-flash,gemini-4-hydrogen,gemini-3.7-flash,gemini-3.6-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite")
    models = [MODEL] + [m.strip() for m in fallbacks.split(",") if m.strip() and m.strip() != MODEL]
    # 일반 flash 모델을 먼저(그 안에서는 성공률이 높은 순), lite 모델은 맨 뒤에 둔다. lite는 빠르지만 요약이 얕다.
    models.sort(key=lambda m: (is_lite(m), -model_rate(m)))
    if not allow_lite:
        models = [m for m in models if not is_lite(m)]
    permanent = ("NOT_FOUND", "PERMISSION_DENIED", "INVALID_ARGUMENT", "UNAUTHENTICATED")
    slow = set()  # 이번 영상에서 응답이 멈춘 모델
    last = None
    for rnd in range(3):
        for model in models:
            if model in DEAD or model in slow:
                continue

            def ask(model=model):
                return client.models.generate_content(
                    model=model,
                    contents=(TRANSCRIPT_PROMPT.replace("\n자막:\n", meta + "\n자막:\n") + transcript) if transcript else types.Content(
                        parts=[
                            video_part(types, video_url),
                            types.Part(text=PROMPT + meta),
                        ]
                    ),
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=Summary,
                        temperature=0.2,
                    ),
                )

            wait_s = cfg("TEXT_TIMEOUT_SEC", 120) if transcript else CALL_TIMEOUT  # 자막(글)은 영상보다 훨씬 빨리 끝나야 정상이다
            try:
                print(f"  [{model}] 요청 보냄 (최대 {wait_s}초 기다림)")
                resp = run_with_timeout(ask, wait_s)
                out = json.loads(resp.text)
                STATS.append((model, "ok"))
                print(f"  사용한 모델: {model}")
                return out
            except TimeoutError as e:
                last = e
                slow.add(model)
                STATS.append((model, "busy"))
                print(f"  [{model}] {e} -> 이 영상에서는 다음 모델로 넘어간다")
            except Exception as e:
                last = e
                if FPS_OK[0] and "INVALID_ARGUMENT" in str(e) and os.environ.get("VIDEO_FPS", "0.2") not in ("", "0"):
                    FPS_OK[0] = False  # 프레임 수 설정을 거절했다. 설정 없이 다시 시도한다 (모델을 버리지 않는다)
                    STATS.append((model, "busy"))
                    print(f"  [{model}] 프레임 수 줄이기 설정이 거절돼서 끄고 다시 시도한다: {str(e)[:100]}")
                    continue
                if any(c in str(e) for c in permanent):
                    DEAD.add(model)  # 모델 이름이 없거나 권한이 없다. 이번 실행 동안은 다시 안 쓴다
                    STATS.append((model, "dead"))
                    print(f"  [{model}] 쓸 수 없는 모델: {str(e)[:120]}")
                else:
                    STATS.append((model, "busy"))
                    print(f"  [{model}] 바쁨/오류: {str(e)[:120]}")
                    if "quota" in str(e).lower():
                        slow.add(model)  # 그 모델의 사용 한도를 다 썼다. 이번 영상에서는 다시 묻지 않는다
        if all(m in DEAD or m in slow for m in models):
            break
        if rnd < 2:
            wait = 30 * (rnd + 1)
            print(f"  모든 모델이 바빠서 {wait}초 쉰다 ({rnd + 1}/3)")
            time.sleep(wait)
    raise RuntimeError(f"제미나이 호출 실패(UNAVAILABLE): {last}")


# ---------- 영상 정보(제목, 채널, 날짜) ----------
def http_get(url, timeout=20):
    req = urllib.request.Request(
        url, headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "ko,en;q=0.8"}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:200].replace("\n", " ")
        raise RuntimeError(f"HTTP {e.code} {e.reason}: {body}") from None


def get_meta(vid):
    url = f"https://www.youtube.com/watch?v={vid}"
    o = json.loads(
        http_get("https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(url, safe=""))
    )
    title = (o.get("title") or "").strip()
    channel = (o.get("author_name") or "").strip()
    date = ""
    try:
        html = http_get(url)
        for pat in (
            r'itemprop="uploadDate"\s+content="(\d{4}-\d{2}-\d{2})',
            r'"uploadDate":"(\d{4}-\d{2}-\d{2})',
            r'"publishDate":"(\d{4}-\d{2}-\d{2})',
        ):
            m = re.search(pat, html)
            if m:
                date = m.group(1)
                break
    except Exception:
        pass
    if not date:  # 날짜를 못 읽으면 오늘(한국 시간) 날짜를 쓴다
        kst = datetime.timezone(datetime.timedelta(hours=9))
        date = datetime.datetime.now(kst).strftime("%Y-%m-%d")
    return title, channel, date


# ---------- 점검과 정리 ----------
def clean(s, vid_url, title, channel, date, desc="", transcript=""):
    def tm(t):
        t = (t or "").strip()
        return t if TIME_RE.match(t) else ""  # 형식이 틀리면 시간을 비운다

    parts = []
    for p in s.get("parts") or []:
        items = [[tm(i.get("time")), (i.get("text") or "").strip()]
                 for i in p.get("items") or [] if (i.get("text") or "").strip()]
        if items:
            parts.append({"t": (p.get("title") or "").strip(), "items": items})
    conclusion = (s.get("conclusion") or "").strip()
    if not conclusion or not parts:
        raise ValueError("요약에 결론이나 주제별 내용이 비어 있다")

    stocks = [[tm(x.get("time")), canon_stock(x.get("name")), (x.get("note") or "").strip()]
              + ([x["tone"].strip()] if (x.get("tone") or "").strip() in STONES else [])
              for x in (s.get("stocks") or [])[:7] if (x.get("name") or "").strip()]
    numbers = [[tm(x.get("time")), (x.get("value") or "").strip(), (x.get("note") or "").strip(), canon_label((x.get("label") or "").strip()[:20] or "기타", x.get("value") or "", x.get("note") or "")]
               + ([x["kind"]] if x.get("kind") in ("현재", "전망", "과거") else [])
               for x in (s.get("numbers") or [])[:6] if (x.get("value") or "").strip()]
    tags = [t.strip() for t in (s.get("tags") or []) if t.strip()][:3]

    entry = {"url": vid_url, "channel": ch_name(channel), "date": date, "title": title}
    ppl = check_people(fix_people((s.get("people") or "").strip(), title), title, desc, transcript or "", channel)
    if ppl:
        entry["people"] = ppl
    entry.update({"conclusion": conclusion, "tags": tags, "parts": parts,
                  "stocks": stocks, "numbers": numbers})
    set_mood(entry, s.get("mood"))
    if (s.get("hook") or "").strip():
        entry["hook"] = s["hook"].strip()[:40]  # 영상 요약 페이지 검색 제목용 한 구절
    # 출연자별 의견 (자막에서 말한 사람을 확실히 알 수 있었던 것만): [이름, 한 줄 의견, 분위기 5단계]
    names_ = [x.strip() for x in re.split(r"[,·]", entry.get("people") or "") if x.strip()]
    spk = []
    for x in s.get("speakers") or []:
        nm_, vw_, md_ = (x.get("name") or "").strip(), (x.get("view") or "").strip(), (x.get("mood") or "").strip().replace(" ", "")
        nm_ = next((n for n in names_ if n.split()[0] == nm_.split()[0]), "") if nm_ else ""
        if nm_ and vw_ and md_ in MOOD5 and nm_ not in [y[0] for y in spk]:
            spk.append([nm_.split()[0], vw_, md_])
    if len(names_) >= 2 and spk:
        entry["speakers"] = spk
        entry["pm"] = 1  # 화면에서 출연자 이름 옆에 각자의 긍정·부정 딱지를 단다 (이 방식이 생긴 뒤 요약한 영상만)
        panel_mood(entry)
    if (s.get("vtype") or "").strip() == "뉴스":
        entry["fact"] = True  # 사실 전달 영상: 사이트 집계(온도·브리핑)에 넣지 않고 news.json으로 보낸다
    return entry


# ---------- 종목 언급마다 긍정·중립·부정 (stocks 줄의 네 번째 칸) ----------
STONES = ("긍정", "중립", "부정")

STONE_PROMPT = """아래는 경제 유튜브 영상에서 종목에 대해 한 말을 한 줄씩 정리한 것이다.
각 줄마다 출연자가 그 종목의 앞으로를 어떻게 보는지 '긍정', '중립', '부정' 중 하나로 매겨라.
- 긍정: 매수·보유를 권하거나 상승·저평가·실적 개선을 말한다.
- 부정: 매도·비중 축소를 권하거나 하락·고평가·리스크를 강조한다.
- 중립: 예시로 언급만 했거나, 좋고 나쁨이 비슷하거나, 판단을 유보한다.
items에 id와 tone을 담아라.

자료(JSON):
"""


def stone_schema():
    from pydantic import BaseModel

    class It(BaseModel):
        id: str
        tone: str

    class Out(BaseModel):
        items: list[It]
    return Out


def stone_backfill(vs, limit):
    """판정이 없는 종목 언급에 긍정·중립·부정을 붙인다 (최근 영상부터, 싼 모델로 40줄씩). 바뀐 줄 수를 돌려준다."""
    rows = [r for v in sorted(vs, key=lambda v: v.get("date") or "", reverse=True)
            for r in v.get("stocks") or [] if len(r) == 3 and (r[2] or "").strip()][:limit]
    done = 0
    for i in range(0, len(rows), 40):
        part = rows[i:i + 40]
        data = [{"id": str(k), "종목": r[1], "평가": r[2]} for k, r in enumerate(part)]
        try:
            out = call_json(STONE_PROMPT + json.dumps(data, ensure_ascii=False), stone_schema, "THREADS_MODELS",
                            "gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-3.6-flash,gemini-3.5-flash", 120)
        except Exception as e:
            print(f"  종목 판정 실패: {str(e)[:120]}")
            continue
        for it in out.get("items") or []:
            try:
                r = part[int(it.get("id"))]
            except Exception:
                continue
            t = (it.get("tone") or "").strip()
            if t in STONES and len(r) == 3:
                r.append(t)
                done += 1
    return done


# 분위기 5단계. 화면의 긍정·중립·부정 딱지는 3단계(mood)를 쓰고, 유튜브 온도는 5단계(mood5)로 계산한다
MOOD5 = {"강한긍정": "낙관", "약한긍정": "낙관", "중립": "중립", "약한부정": "비관", "강한부정": "비관"}


def panel_mood(v):
    """출연자 의견이 긍정과 부정으로 갈린 영상: 영상 딱지를 다수 쪽으로 단다. 같은 수면 '혼재'(온도 계산에서는 중립)."""
    sp = [x[2] for x in v.get("speakers") or [] if len(x) > 2 and x[2] in MOOD5]
    pos = [m for m in sp if MOOD5[m] == "낙관"]
    neg = [m for m in sp if MOOD5[m] == "비관"]
    v.pop("mixed", None)
    if len(sp) < 2 or not pos or not neg:
        return  # 의견이 한쪽으로 모였거나 한 명뿐이면 AI가 준 영상 분위기를 그대로 둔다
    if len(pos) == len(neg):
        v["mood5"], v["mood"], v["mixed"] = "중립", "중립", True
    else:
        side = pos if len(pos) > len(neg) else neg
        strong = all(m.startswith("강한") for m in side)
        m = ("강한" if strong else "약한") + ("긍정" if side is pos else "부정")
        v["mood5"], v["mood"] = m, MOOD5[m]


def set_mood(v, m):
    """AI가 준 분위기를 저장한다. 5단계면 mood5와 mood(3단계)를 같이, 예전 3단계면 mood만. 바뀌면 True."""
    m = (m or "").replace(" ", "").strip()
    m = {"낙관": "낙관", "비관": "비관"}.get(m, m)
    if m in MOOD5:
        old = (v.get("mood5"), v.get("mood"))
        v["mood5"], v["mood"] = m, MOOD5[m]
        return old != (v["mood5"], v["mood"])
    if m in ("낙관", "중립", "비관") and m != v.get("mood"):
        v["mood"] = m
        return True
    return False


# ---------- videos.js 읽기/쓰기 ----------
def load():
    if not DATA.exists():
        return []
    s = DATA.read_text(encoding="utf-8")
    s = s[s.index("const VIDEOS=") + len("const VIDEOS="):]
    return json.loads(s[s.index("["): s.rindex("]") + 1])


def save(videos):
    keep = int(os.environ.get("MAX_KEEP", "240"))  # 사이트에는 최신 영상만 남기고 나머지는 archive.json으로 옮긴다
    # 올라온 시각 순(최신 먼저)으로 맞춘다. 요약한 순서대로 맨 앞에 넣으면, 늦게 처리한 옛 영상(긴 영상, 막혔다가 다시 받은 영상)이 맨 위로 올라온다
    videos.sort(key=lambda v: v.get("ts") or v.get("date") or "", reverse=True)
    if len(videos) > keep:
        old, videos = videos[keep:], videos[:keep]
        write_json(ARCHIVE, read_json(ARCHIVE, []) + old)
    DATA.write_text(
        HEADER + "const VIDEOS=" + json.dumps(videos, ensure_ascii=False, indent=1) + ";\n",
        encoding="utf-8",
    )


def video_id(url):
    m = ID_RE.search(url or "")
    return m.group(1) if m else None


# ---------- 자동 모드: 채널의 새 영상을 찾아서 요약 ----------
ROOT = DATA.parent
CHANNELS = ROOT / "channels.json"
STATE = ROOT / "state.json"
ARCHIVE = ROOT / "archive.json"
NS = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015", "media": "http://search.yahoo.com/mrss/"}
KST = datetime.timezone(datetime.timedelta(hours=9))


def cfg(name, default):
    return int(os.environ.get(name, default))


def read_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def write_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def resolve_channel_id(handle):
    html = http_get("https://www.youtube.com/" + handle.lstrip("/"))
    for pat in (
        r'"externalId":"(UC[\w-]{22})"',
        r'rel="canonical" href="https://www\.youtube\.com/channel/(UC[\w-]{22})"',
        r'"channelId":"(UC[\w-]{22})"',
    ):
        m = re.search(pat, html)
        if m:
            return m.group(1)
    return ""


def parse_feed(xml):
    root = ET.fromstring(xml.encode("utf-8"))
    author = (root.findtext("a:author/a:name", default="", namespaces=NS) or "").strip()
    out = []
    for e in root.findall("a:entry", NS):
        link = e.find("a:link", NS)
        href = link.get("href", "") if link is not None else ""
        try:
            ts = datetime.datetime.fromisoformat((e.findtext("a:published", default="", namespaces=NS) or "").replace("Z", "+00:00"))
        except Exception:
            continue
        out.append({
            "id": e.findtext("yt:videoId", default="", namespaces=NS),
            "title": (e.findtext("a:title", default="", namespaces=NS) or "").strip(),
            "published": ts,
            "short": "/shorts/" in href,
            "desc": " ".join((e.findtext("media:group/media:description", default="", namespaces=NS) or "").split())[:500],
        })
    return author, out  # 피드는 최신순


def parse_iso_duration(v):
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", v or "")
    if not m:
        return 0
    d, h, mi, sec = [int(x or 0) for x in m.groups()]
    return d * 86400 + h * 3600 + mi * 60 + sec


def fetch_via_api(cid, key):
    """유튜브 공식 API(YouTube Data API)로 최근 영상을 가져온다. 길이와 생방송 여부도 같이 온다."""
    base = "https://www.googleapis.com/youtube/v3/"
    pl = json.loads(http_get(f"{base}playlistItems?part=contentDetails&maxResults=15&playlistId=UU{cid[2:]}&key={key}"))
    ids = [i["contentDetails"]["videoId"] for i in pl.get("items", [])]
    if not ids:
        return "", []
    vd = json.loads(http_get(f"{base}videos?part=contentDetails,snippet&id={','.join(ids)}&key={key}"))
    meta = {v["id"]: v for v in vd.get("items", [])}
    author, out = "", []
    for vid in ids:  # 재생목록은 최신순
        v = meta.get(vid)
        if not v:
            continue
        sn = v["snippet"]
        author = author or sn.get("channelTitle", "")
        live = sn.get("liveBroadcastContent", "none")
        out.append({
            "id": vid,
            "title": sn.get("title", "").strip(),
            "published": datetime.datetime.fromisoformat(sn["publishedAt"].replace("Z", "+00:00")),
            "short": False,
            "desc": " ".join((sn.get("description") or "").split())[:300],
            "length": parse_iso_duration(v["contentDetails"].get("duration", "")),
            "live": live == "live",
            "upcoming": live == "upcoming",
        })
    return author, out


def fetch_entries(cid):
    """채널의 최근 영상 목록. 공식 API 키가 있으면 먼저 쓰고, 안 되면 RSS 주소를 여러 방법으로 시도한다."""
    key = os.environ.get("YOUTUBE_API_KEY", "")
    if key:
        try:
            return fetch_via_api(cid, key)
        except Exception as e:
            print(f"  공식 API 실패: {str(e)[:200]}")
    plan = [
        (f"channel_id={cid}", 3),         # 일반 채널 피드
        (f"playlist_id=UULF{cid[2:]}", 2),  # 쇼츠·생방송을 뺀 업로드 목록
        (f"playlist_id=UU{cid[2:]}", 1),    # 전체 업로드 목록
    ]
    last = None
    for query, tries in plan:
        for i in range(tries):
            try:
                return parse_feed(http_get("https://www.youtube.com/feeds/videos.xml?" + query))
            except Exception as e:
                last = e
                print(f"  피드 실패 ({query.split('=')[0]}, {i + 1}/{tries}): {str(e)[:120]}")
                if i < tries - 1:
                    time.sleep(15)
    raise RuntimeError(f"목록을 가져오지 못했다: {str(last)[:120]}")


_WARNED = set()


def warn_once(key, msg):
    if key not in _WARNED:
        _WARNED.add(key)
        print(msg)


def get_info(vid):
    try:
        html = http_get(f"https://www.youtube.com/watch?v={vid}")
    except Exception as e:
        warn_once("http", f"  영상 길이 확인 실패(영상 페이지를 못 읽음): {str(e)[:100]}")
        return {}
    length = 0
    m = re.search(r'"lengthSeconds":\s*"(\d+)"', html)
    if m:
        length = int(m.group(1))
    if not length:
        m = re.search(r'itemprop="duration"\s+content="(PT[^"]+)"', html)
        if m:
            length = parse_iso_duration(m.group(1))
    if not length:
        m = re.search(r'"approxDurationMs":\s*"(\d+)"', html)
        if m:
            length = int(m.group(1)) // 1000
    if not length:
        warn_once("parse", "  영상 길이를 페이지에서 찾지 못했다. (유튜브 화면 구조가 다르거나 접근이 제한됨) 이 경우 영상마다 30분으로 계산한다. 정확하게 하려면 YOUTUBE_API_KEY를 쓰는 편이 좋다.")
    return {"length": length, "live": '"isLive":true' in html, "upcoming": '"isUpcoming":true' in html,
            "members": "BADGE_STYLE_TYPE_MEMBERS_ONLY" in html or '"isMembersOnly":true' in html}


# ---------- 주제 분류: 제목만 보고 경제 관련 영상인지 가려낸다 ----------
TOPIC_PROMPT = """너는 경제·투자 유튜브 채널의 영상을 분류하는 편집자다. 아래 영상들의 제목(과 설명 일부)만 보고, 각 영상이 다음 주제에 해당하는지 판단해라.

해당 주제: 경제(거시경제, 금리, 환율, 물가, 무역), 주식, 투자(코인·채권·펀드 포함), 산업·기업 분석, 부동산, 재테크(저축, 연금, 세금, 대출 등).

참고: 이 채널들은 모두 경제·투자 전문 채널이다. 제목이 "이번엔 진짜 다르다", "지금 당장 확인하세요"처럼 궁금증을 끄는 문구이거나,
사람 이름·인터뷰 형식이라서 경제 단어가 안 보여도 대부분 경제·투자 이야기다. 그런 영상은 해당한다.

규칙
- {rule}
- 정치·외교·안보 이야기라도 제목이나 설명에 환율, 관세, 증시, 산업 영향처럼 경제적 관점이 분명히 드러나면 해당한다.
- 음식, 여행, 건강, 연예, 사회 이슈, 일상, 안보 자체를 다루는 영상은 경제적 관점이 분명하지 않으면 해당하지 않는다.
- reason에는 판단 근거를 한 줄로 쓴다.
- 입력의 id를 그대로 돌려준다. 모든 영상에 대해 답한다.

영상 목록(JSON):
"""


def call_gemini_text(prompt):
    from google import genai
    from google.genai import types
    from pydantic import BaseModel

    class Verdict(BaseModel):
        id: str
        related: bool
        reason: str

    class Verdicts(BaseModel):
        items: list[Verdict]

    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    models = [m.strip() for m in os.environ.get("TOPIC_MODELS", "gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-3.6-flash").split(",") if m.strip()]
    last = None
    for rnd in range(2):
        for model in models:
            if model in DEAD:
                continue
            try:
                resp = run_with_timeout(
                    lambda m=model: client.models.generate_content(
                        model=m, contents=prompt,
                        config=types.GenerateContentConfig(response_mime_type="application/json", response_schema=Verdicts, temperature=0)),
                    90)
                return json.loads(resp.text)
            except Exception as e:
                last = e
                if any(c in str(e) for c in ("NOT_FOUND", "PERMISSION_DENIED", "INVALID_ARGUMENT", "UNAUTHENTICATED")):
                    DEAD.add(model)
        if rnd == 0:
            time.sleep(20)
    raise RuntimeError(f"주제 분류 호출 실패: {str(last)[:150]}")


def classify(items):
    """{영상id: (경제 관련 여부, 이유)}를 돌려준다. 호출이 실패하면 None."""
    strict = cfg("TOPIC_STRICT", 1)
    rule = ("경제·투자 이야기가 중심일 것으로 보이면 related=true로 한다. 제목이 궁금증을 끄는 문구라서 주제를 알 수 없을 때도 true로 한다. 대신 교육·입시, 사회 사건·사고, 건강·의료, 재난, 연예, 일상, 경제 얘기가 없는 정치·안보·역사처럼 경제가 아닌 주제가 제목에 드러나면 경제 채널 영상이어도 false로 한다." if strict
            else "분명히 해당하지 않을 때만 false로 한다. 애매하면 true로 한다.")
    payload = [{"id": e["id"], "channel": e["channel"], "title": e["title"], "description": e.get("desc", "")} for e in items]
    try:
        data = call_gemini_text(TOPIC_PROMPT.replace("{rule}", rule) + json.dumps(payload, ensure_ascii=False))
    except Exception as ex:
        print(f"  {ex}")
        return None
    return {str(i.get("id")): (bool(i.get("related")), str(i.get("reason", ""))[:80]) for i in data.get("items", [])}


# 같은 종목을 다르게 부르는 이름들. 왼쪽이 사이트에 쓸 이름, 오른쪽이 같은 종목으로 볼 다른 이름이다.
# 새로 발견하면 여기에 한 줄 추가하면 된다.
STOCK_ALIAS = {
    "SK하이닉스": ["하이닉스", "SK하닉", "하닉", "SK hynix", "Hynix"],
    "삼성전자": ["삼전", "Samsung Electronics", "삼성전자우"],
    "엔비디아": ["NVIDIA", "엔비디아(NVIDIA)", "NVDA"],
    "테슬라": ["Tesla", "TSLA"],
    "애플": ["Apple", "AAPL"],
    "마이크로소프트": ["Microsoft", "MS", "MSFT"],
    "구글": ["알파벳", "Alphabet", "Google", "GOOGL"],
    "메타": ["Meta", "메타플랫폼스", "페이스북"],
    "아마존": ["Amazon", "AMZN"],
    "TSMC": ["대만반도체", "타이완반도체", "TSMC(대만)"],
    "브로드컴": ["Broadcom", "AVGO"],
    "마이크론": ["Micron", "마이크론테크놀로지"],
    "팔란티어": ["Palantir", "PLTR", "팔란티어 테크놀로지스", "팔란티어테크놀로지스"],
    "코어위브": ["CoreWeave"],
    "오라클": ["Oracle"],
    "넷플릭스": ["Netflix"],
    "AMD": ["에이엠디"],
    "현대차": ["현대자동차"],
    "기아": ["기아차"],
    "LG에너지솔루션": ["LG엔솔", "엔솔"],
    "삼성바이오로직스": ["삼성바이오", "삼바"],
    "한화에어로스페이스": ["한화에어로"],
    "네이버": ["NAVER"],
    "POSCO홀딩스": ["포스코홀딩스", "포스코"],
    # 영상마다 표기가 달라 종목 페이지가 둘로 쪼개지던 것들 (12월 점검)
    "앤트로픽": ["앤스로픽", "엔트로픽", "앤쓰로픽", "Anthropic"],
    "오픈AI": ["OpenAI", "오픈에이아이"],
    "크라우드스트라이크": ["CrowdStrike"],
    "삼성SDS": ["삼성에스디에스"],
    "스트래티지": ["스트레티지", "마이크로스트래티지", "마이크로스트레티지", "MicroStrategy", "MSTR"],
    "로보티즈": ["로보티지"],
    "코스트코": ["코스트코 홀세일", "Costco"],
    "델 테크놀로지스": ["델", "Dell", "델테크놀로지"],
}
_ALIAS_KEY = {}


def _key(n):
    return re.sub(r"[\s·・\-_.()（）]", "", n or "").upper()


# ---------- 숫자 지표 이름 통일 ----------
# 같은 지표가 영상마다 다른 이름으로 붙는 걸 막는다. 프롬프트에도 이 목록을 준다.



def canon_label(label, value="", note=""):
    """지표 이름을 NUM_LABELS 기준으로 맞춘다. 맞출 수 없으면 원래 이름을 그대로 둔다."""
    lab = re.sub(r"\s+", " ", (label or "").strip()) or "기타"
    val = value or ""
    t = lab + " " + (note or "")
    money = bool(re.search(r"[조억만천]\s*원|억\s*달러|원$", val))
    if re.fullmatch(r"\s*\d{4}\s*년(도)?\s*", val):
        return "기타"
    if lab in NUM_LABELS:
        base = lab
    else:
        base = None
    # 투자 주체별 매매: 이름에 들어 있거나, 금액 숫자인데 설명이 매도·매수 얘기면
    if re.search(r"코드", lab):
        return "기타"
    def flow(who):
        # 순매도와 순매수는 정반대 얘기라 따로 둔다. 이름 → 값의 부호 → 설명 순으로 판단
        lb = lab.replace("매매", "")
        if re.search(r"매수", lb) and not re.search(r"매도", lb):
            return f"{who} 순매수"
        if re.search(r"매도", lb) and not re.search(r"매수", lb):
            return f"{who} 순매도"
        if re.match(r"\s*-", val):
            return f"{who} 순매도"
        # 설명 문장에서 마지막에 나오는 매도/매수 표현을 본다 (한국어는 주된 동사가 문장 끝에 온다)
        acts = re.findall(r"순매도|매도|팔았|팔고|순매수|매수|사들", note or "")
        if acts:
            return f"{who} 순매도" if acts[-1] in ("순매도", "매도", "팔았", "팔고") else f"{who} 순매수"
        return f"{who} 매매"
    for who in ("외국인", "기관", "개인"):
        if who in lab and re.search(r"매도|매수|매매|순매", lab + (note or "")):
            return flow(who)
    if money and not re.search(r"외국인|기관|개인|신용|예탁|시가총액", lab):
        for who in ("외국인", "기관", "개인"):
            if re.search(who + r"[^.]{0,12}(순매도|순매수|매도한|매수한|매도 금액|매수 금액)", note or ""):
                return flow(who)
    if base == "미국 국채 금리":
        if re.search(r"10\s*년", note or ""):
            return "미국 10년물 국채 금리"
        if re.search(r"2\s*년", note or ""):
            return "미국 2년물 국채 금리"
    if base:
        if base.endswith("가격") and not re.search(r"달러|원|\$|불", val):
            return "기타"
        return base
    rules = [
        (r"신용\s*(잔고|융자)|신용잔고", "신용잔고"), (r"반대매매", "반대매매"), (r"예탁금", "고객예탁금"),
        (r"(한국|국고채).*(금리|국채)|국고채", "한국 국고채 금리"),
        (r"2년(물|만기)?.*(국채|금리|수익률)", "미국 2년물 국채 금리"),
        (r"10년(물|만기)?.*(국채|금리|수익률)|(국채|금리|수익률).*10년", "미국 10년물 국채 금리"),
        (r"^미국 국채 금리$", "미국 국채 금리"),
        (r"국채.*(금리|수익률)|채권\s*금리", "미국 국채 금리"),
        (r"(한국|한은).*기준\s*금리", "한국 기준금리"), (r"기준\s*금리|정책\s*금리|FOMC|연준.*금리", "미국 기준금리"),
        (r"달러\s*인덱스", "달러 인덱스"), (r"엔.*(환율|달러)|달러.*엔", "엔/달러 환율"), (r"환율|원/달러|원·달러|원달러", "원/달러 환율"),
        (r"필라델피아|SOX", "필라델피아 반도체 지수"), (r"코스피", "코스피 지수"), (r"코스닥", "코스닥 지수"),
        (r"나스닥", "나스닥 지수"), (r"S&P|에스앤피", "S&P500 지수"), (r"다우", "다우 지수"), (r"닛케이", "닛케이 지수"),
        (r"비트코인", "비트코인 가격"), (r"금\s*(가격|값|시세)|금값", "금 가격"), (r"유가|WTI|브렌트|원유", "국제유가"),
        (r"CPI|PCE|PPI|소비자\s*물가|생산자\s*물가|물가|인플레", "물가"), (r"고용|비농업|실업", "고용 지표"), (r"GDP|성장률", "GDP 성장률"),
        (r"PER|PBR|밸류에이션", "PER·PBR"), (r"목표\s*(주가|가)", "목표 주가"), (r"시가\s*총액|시총", "시가총액"),
        (r"수출", "수출"),
    ]
    for pat, name in rules:
        if re.search(pat, lab):
            if name == "미국 국채 금리" and re.search(r"10\s*년", note or ""):
                return "미국 10년물 국채 금리"
            if name.endswith("가격") and not re.search(r"달러|원|\$|불", val):
                return "기타"
            if name.endswith("지수") and money:
                break  # 지수 이름이 붙었지만 금액이면 지수 값이 아니다
            return name
    if re.search(r"실적|영업이익|매출|순이익|EPS", lab):
        if re.search(r"%", val) and re.search(r"주가.*(급등|급락|상승|하락|등락)", note or ""):
            return "주가 등락률"
        return "기업 실적"
    if re.search(r"등락률|상승률|하락률|급등|급락", lab):
        return "주가 등락률"
    return lab


def canon_numbers(videos):
    """저장된 영상들의 숫자 지표 이름을 통일한다. 바뀐 개수를 돌려준다."""
    n = 0
    for v in videos:
        for row in v.get("numbers") or []:
            if len(row) >= 4:
                c = canon_label(row[3], row[1], row[2])
                if c != row[3]:
                    row[3], n = c, n + 1
    return n


def canon_stock(n):
    """종목 이름을 사이트에서 쓰는 정식 이름으로 바꾼다."""
    if not _ALIAS_KEY:
        for main_name, others in STOCK_ALIAS.items():
            for o in [main_name] + others:
                _ALIAS_KEY[_key(o)] = main_name
    n = (n or "").strip()
    base = re.sub(r"\s*[(（][^)）]*[)）]\s*", "", n).strip() or n  # 괄호 속 덧붙인 이름은 뗀다
    return _ALIAS_KEY.get(_key(n)) or _ALIAS_KEY.get(_key(base)) or n


def norm_name(n):
    """종목 이름을 비교하기 쉽게 정리한다. (별칭을 정식 이름으로 바꾸고, 공백과 기호를 없애고 대문자로)"""
    return _key(canon_stock(n))


def canon_all(videos):
    """저장된 영상들의 종목 이름을 정식 이름으로 맞춘다. 바뀐 개수를 돌려준다."""
    n = 0
    for v in videos:
        for row in v.get("stocks") or []:
            if len(row) >= 2:
                c = canon_stock(row[1])
                if c != row[1]:
                    row[1], n = c, n + 1
    return n


# ---------- 직접 쓰는 한마디 코멘트 (notes.js) ----------
NOTES = ROOT / "notes.js"


def load_notes():
    try:
        return _read_const(NOTES.read_text(encoding="utf-8"), "NOTES") or {}
    except Exception:
        return {}


def save_notes(n):
    NOTES.write_text("/* 직접 쓰는 한마디 코멘트. 키: 날짜(일간), week:월요일날짜(주간), 영상ID. 자동화로 바꾸거나 직접 고칠 수 있다. */\nconst NOTES=" +
                     json.dumps(n, ensure_ascii=False, indent=1) + ";\n", encoding="utf-8")


def week_start(date_str):
    d = datetime.date.fromisoformat(date_str)
    return d - datetime.timedelta(days=d.weekday())  # 그 주의 월요일


def norm_note_key(k):
    k = (k or "").strip()
    today = datetime.datetime.now(KST).date()
    if k in ("오늘", "today"):
        return today.isoformat()
    if k in ("어제", "yesterday"):
        return (today - datetime.timedelta(days=1)).isoformat()
    if k in ("주간", "이번주", "week"):  # 날짜 없이 '주간'만 쓰면 가장 최근 주간 브리핑(없으면 이번 주)에 단다
        weekly = load_weekly()
        return "week:" + (weekly[0]["week"] if weekly else week_start(today.isoformat()).isoformat())
    m = re.fullmatch(r"(?:주간|week)[: ]?(\d{4}-\d{2}-\d{2})", k)
    if m:
        return "week:" + week_start(m.group(1)).isoformat()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", k):
        return k
    return video_id(k) or (k if re.fullmatch(r"[A-Za-z0-9_-]{11}", k) else None)


def set_note(key, text):
    k = norm_note_key(key)
    if not k:
        print(f"코멘트를 달 대상을 알 수 없다: '{key}'. note_key 칸에는 날짜(2026-11-14), 오늘, 주간(가장 최근 주), 주간:날짜, 영상 주소 중 하나를 쓴다.")
        print("(주간 브리핑을 '만들려면' note_key가 아니라 첫 번째 칸(urls)에 주간 이라고 쓴다.)")
        return 1
    notes = load_notes()
    text = (text or "").strip()
    if text:
        notes[k] = text
        print(f"코멘트를 저장했다: {k} -> {text[:60]}")
    elif k in notes:
        del notes[k]
        print(f"코멘트를 지웠다: {k}")
    else:
        print("지울 코멘트가 없다.")
    save_notes(notes)
    return 0


# ---------- 종합 브리핑: 그날의 영상 요약들을 모아 교차 분석 ----------
BRIEFS = ROOT / "briefs.js"
BRIEF_PROMPT = """너는 한국 경제 유튜브 영상들의 요약을 종합하는 편집자다. 아래 영상 요약들을 읽고 하루치 종합 브리핑을 JSON으로 만들어라.

규칙
- 문장은 짧게 쓴다. 한 문장에 정보를 여러 개 이어 붙이지 않는다.
- 아래 영상 요약에 있는 내용만 쓴다. 네가 아는 정보로 사실 여부를 판단하거나 내용을 보태지 않는다.
- 전망이나 의견은 '~라고 본다', '~라고 주장한다'처럼 출연자의 말이라는 것이 드러나게 쓴다. 특정 종목을 사거나 팔라고 권하는 표현은 쓰지 않는다.
- 문체는 모두 '~다'로 통일한다. 숫자는 영상에서 말한 단위와 기준 그대로 쓰고, 단위가 불명확하면 '(단위 불명확)'을 붙인다.
- refs와 ref에는 근거가 된 영상 번호(입력의 n)를 넣는다. 입력에 있는 번호만 쓴다.
- headline: 오늘 영상들을 관통하는 시장 분위기를 공백 포함 40자 이내의 짧은 한 문장으로 쓴다. '~했으나 ~했다'처럼 두 문장을 이어 붙이지 말고 핵심 하나만 담는다.
- 칸마다 역할이 다르다. 같은 내용을 여러 칸에 되풀이하지 않는다.
  - keypoints는 '오늘 무슨 일이 있었나'(사실), themes·agreements·disagreements는 '유튜브들이 그걸 어떻게 봤나'(판단과 전망)다.
- keypoints: 오늘 있었던 사실 3~4줄. 지수·수급·발표·사건·숫자처럼 일어난 일만 쓴다. 평가, 전망, 권유는 넣지 않는다. 각 줄은 공백 포함 30자 안팎의 짧은 문장 하나이고 정보를 하나씩만 담는다(예: '한국은행 기준금리 25bp 인상', '외국인 선물 대량 매도에 반도체 대형주 조정').
- themes: 영상들이 의견을 낸 주제 2~4개. title은 주제 이름만 짧게(공백 포함 15자 이내, 예: '반도체', '금리', '비AI 순환매', '환율'). summary는 이 주제를 유튜브들이 어떻게 봤는지 공백 포함 60자 안팎 한 문장. keypoints의 사실을 다시 쓰지 않는다. refs는 이 주제를 다룬 영상 번호 전부.
  - body는 이 주제를 처음 보는 사람이 읽고 이해할 수 있게 풀어 쓴 짧은 글이다. 2~3문장, 공백 포함 150자 안팎(200자를 넘기지 않는다). 무슨 일이었는지, 유튜브들이 왜 그렇게 봤는지(근거나 숫자 하나), 다음에 무엇을 확인해야 한다고 했는지를 담는다. 아래 agreements·disagreements의 문장을 그대로 옮기지 않고, 그 의견들이 나온 배경과 이유를 쓴다. 어려운 말(숏커버링, PBR 등)이 나오면 짧게 풀어 준다. 문단은 나누지 않는다.
  - 각 theme에는 아래 agreements나 disagreements가 최소 하나 붙어야 한다. 붙일 의견이 없는 주제는 만들지 않는다.
- agreements: 둘 이상의 영상이 공통으로 내린 판단이나 전망 2~5개. point는 공백 포함 40자 안팎의 한 문장, refs는 2개 이상(그 판단을 한 영상 전부).
  - 사실은 넣지 않는다. '외국인 순매도가 급락을 이끌었다'는 사실이라 keypoints로 가고, '실적 대비 과매도 구간이다', '충격은 제한적이다'처럼 평가·전망만 넣는다.
  - theme에는 이 의견이 속한 themes의 번호(0부터)를 쓴다.
- disagreements: 영상들이 서로 반대되는 결론을 낸 주제 0~2개. 없으면 빈 목록. 가장 크게 엇갈리고 투자 판단에 중요한 주제를 맨 앞에 둔다.
  - 진짜로 맞서는 것만 넣는다: 같은 질문(예: 지금 사야 하나, 금리가 내려가나)에 한쪽은 A, 다른 쪽은 반대인 B라고 답한 경우. 관점만 조금 다르거나 서로 보완하는 의견, 같은 방향인데 말만 다른 의견은 넣지 않는다.
  - sides는 정확히 2개(서로 반대되는 입장). 같은 방향의 의견은 같은 side의 views에 모은다. 각 side에 views 1~3개.
  - 각 side의 label은 그 side의 views가 공통으로 말하는 입장을 공백 포함 10자 이내로 줄인 말이다(예: '현금 확보', '분할 매수', '추가 하락 경계', '바닥 통과'). 낱말을 잘라 줄이지 않고, 두 label만 봐도 무엇이 맞서는지 처음 보는 사람도 알 수 있게 쓴다('현금'이 아니라 '현금 확보').
  - label은 그 side의 views 하나하나에 모두 맞아야 한다. 한 의견에만 맞는 말을 고르지 않는다. 예: '투매보다 보유'와 '대형주 비중 확대'가 같은 side면 '공격적 대응'(보유는 공격적이 아니다)이 아니라 '매도 자제'처럼 둘 다 품는 말을 쓴다.
  - topic은 무엇을 두고 갈렸는지 짧게(예: '반등 지속 여부', '연내 금리 인하'). 각 view는 공백 포함 45자 안팎의 한 문장(view, ref, who).
  - who에는 그 의견을 실제로 말한 사람의 이름을 그 영상의 speakers 중에서 골라 하나만 쓴다. 한 영상에 여러 사람이 나와 서로 다른 말을 했으면 그 의견을 말한 사람을 정확히 고른다(요약에 '김OO는 ~, 박OO는 ~'처럼 나뉘어 있으면 그대로 따른다). 영상 전체 결론이라 한 사람을 고를 수 없거나 확실하지 않으면 빈칸으로 둔다.
  - theme에는 이 쟁점이 속한 themes의 번호(0부터)를 쓴다.
- stocks: 둘 이상의 영상에서 언급된 종목 최대 8개. name과 mentions(각각 view: 그 영상에서의 평가나 맥락을 공백 포함 45자 안팎의 한 문장으로, ref, who: 위 disagreements의 who와 같은 규칙). 한 영상에서만 나온 종목은 넣지 않는다. tone에는 이날 영상들의 전반적인 시각을 긍정, 부정, 혼재, 중립 중 하나로 쓴다.

영상 요약(JSON):
"""


def call_json(prompt, make_schema, models_env, default_models, timeout):
    from google import genai
    from google.genai import types

    schema = make_schema()
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    models = [m.strip() for m in os.environ.get(models_env, default_models).split(",") if m.strip()]
    last = None  # 모델은 정해 준 순서대로 쓴다 (글 정리 작업은 lite를 먼저, 브리핑은 좋은 모델을 먼저)
    for rnd in range(2):
        for model in models:
            if model in DEAD:
                continue
            try:
                resp = run_with_timeout(
                    lambda m=model: client.models.generate_content(
                        model=m, contents=prompt,
                        config=types.GenerateContentConfig(response_mime_type="application/json", response_schema=schema, temperature=0.3)),
                    timeout)
                print(f"  사용한 모델: {model}")
                return json.loads(resp.text)
            except Exception as e:
                last = e
                if any(c in str(e) for c in ("NOT_FOUND", "PERMISSION_DENIED", "INVALID_ARGUMENT", "UNAUTHENTICATED")):
                    DEAD.add(model)
        if rnd == 0:
            time.sleep(20)
    raise RuntimeError(f"호출 실패: {str(last)[:150]}")


def brief_schema():
    from pydantic import BaseModel

    class Theme(BaseModel):
        title: str
        summary: str
        body: str
        refs: list[int]

    class Agree(BaseModel):
        point: str
        refs: list[int]
        theme: int

    class View(BaseModel):
        view: str
        ref: int
        who: str  # 그 의견을 말한 사람 (영상의 speakers 중 하나, 모르면 빈칸)

    class Side(BaseModel):
        views: list[View]
        label: str  # views를 다 쓴 뒤에 그 의견들을 줄인 말 (순서가 거꾸로면 label과 의견이 뒤바뀌는 일이 있었다)

    class Disagree(BaseModel):
        topic: str
        sides: list[Side]
        theme: int

    class StockB(BaseModel):
        name: str
        tone: str
        mentions: list[View]

    class Brief(BaseModel):
        headline: str
        keypoints: list[str]
        themes: list[Theme]
        agreements: list[Agree]
        disagreements: list[Disagree]
        stocks: list[StockB]

    return Brief


def build_brief(date, vids):
    payload = []
    for n, v in enumerate(vids):
        payload.append({
            "n": n, "channel": v["channel"], "title": v["title"], "conclusion": v["conclusion"],
            # 이 영상에서 말한 사람들 (출연자 + 진행자). 의견마다 누가 말했는지(who) 고르는 데 쓴다
            "speakers": [x for x in dict.fromkeys((y.strip().split() or [""])[0] for y in re.split(r"[,·]", (v.get("people") or "") + "," + (v.get("hosts") or ""))) if re.fullmatch(r"[가-힣]{2,4}", x)],
            "points": [x[1] for p in v.get("parts", []) for x in p["items"]],
            "stocks": [[x[1], x[2]] for x in v.get("stocks", [])],
            "numbers": [[x[1], x[2]] for x in v.get("numbers", [])],
        })
    data = call_json(BRIEF_PROMPT + json.dumps(payload, ensure_ascii=False), brief_schema,
                     "BRIEF_MODELS", "gemini-3.6-flash,gemini-3.5-flash,gemini-4-hydrogen,gemini-3.7-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite", 240)
    ids = [video_id(v["url"]) for v in vids]
    chans = [v["channel"] for v in vids]
    spks = [set(p_["speakers"]) for p_ in payload]

    def spk(m):  # AI가 고른 '말한 사람'이 그 영상에 실제로 나온 사람일 때만 붙인다
        w = (m.get("who") or "").strip().split()
        return {"who": w[0]} if w and isinstance(m.get("ref"), int) and 0 <= m["ref"] < len(spks) and w[0] in spks[m["ref"]] else {}

    def ok(r):
        return isinstance(r, int) and 0 <= r < len(ids)

    def refs(rs):
        return [ids[r] for r in dict.fromkeys(rs or []) if ok(r)]

    def txt(x):
        return (x or "").strip()

    themes, tmap = [], {}  # tmap: AI가 준 주제 번호 -> 실제로 남은 주제 번호
    for i, t in enumerate(data.get("themes") or []):
        if txt(t.get("title")) and txt(t.get("summary")):
            tmap[i] = len(themes)
            themes.append({"title": txt(t.get("title")), "summary": txt(t.get("summary")), "refs": refs(t.get("refs"))})
            if txt(t.get("body")):
                themes[-1]["body"] = txt(t.get("body"))
    def th(x):  # 의견이 속한 주제 번호 (맞지 않으면 -1: 화면에서 '그 밖의 의견'으로 간다)
        return tmap.get(x, -1) if isinstance(x, int) else -1

    agreements = [{"point": txt(a.get("point")), "refs": refs(a.get("refs")), "theme": th(a.get("theme"))}
                  for a in data.get("agreements") or [] if txt(a.get("point")) and len(refs(a.get("refs"))) >= 2]
    agreements.sort(key=lambda a: -len(a["refs"]))
    disagreements = []
    for d in data.get("disagreements") or []:
        # views는 예전처럼 한 줄로 두고, 각 의견이 어느 쪽(side 0/1)인지 붙인다. 같은 쪽 의견은 화면에서 한 상자에 모인다
        views = [{"channel": chans[v["ref"]], "view": txt(v.get("view")), "ref": ids[v["ref"]], "side": si} | spk(v)
                 for si, sd in enumerate((d.get("sides") or [])[:2]) for v in sd.get("views") or [] if ok(v.get("ref")) and txt(v.get("view"))]
        if txt(d.get("topic")) and len({v["side"] for v in views}) == 2 and len({v["ref"] for v in views}) >= 2:
            labels = [txt(sd.get("label"))[:12] for sd in (d.get("sides") or [])[:2]]
            disagreements.append({"topic": txt(d["topic"]), "views": views, "theme": th(d.get("theme"))}
                                 | ({"labels": labels} if all(labels) and len(labels) == 2 else {}))
    stocks = []
    for s_ in data.get("stocks") or []:
        ms = [{"channel": chans[m["ref"]], "view": txt(m.get("view")), "ref": ids[m["ref"]]} | spk(m)
              for m in s_.get("mentions") or [] if ok(m.get("ref")) and txt(m.get("view"))]
        if txt(s_.get("name")) and len({m["ref"] for m in ms}) >= 2:
            tone = s_.get("tone") if s_.get("tone") in ("긍정", "부정", "혼재", "중립") else ""
            nm = canon_stock(txt(s_["name"]))
            cnt = sum(1 for v in vids if any(len(r) > 1 and norm_name(str(r[1])) == norm_name(nm) for r in v.get("stocks") or []))  # 실제로 그 종목을 언급한 영상 수
            stocks.append({"name": nm, "count": max(cnt, len({m["ref"] for m in ms})), "tone": tone, "mentions": ms})
    stocks.sort(key=lambda x: -x["count"])
    kp = [txt(x) for x in data.get("keypoints") or [] if txt(x)][:4]
    if not txt(data.get("headline")) or not kp or not themes:
        raise ValueError("브리핑에 헤드라인, 핵심 줄, 주제가 비어 있다")
    return {"date": date, "count": len(vids), "sources": ids, "headline": txt(data["headline"]),
            "keypoints": kp, "themes": themes, "agreements": agreements,
            "disagreements": disagreements, "stocks": stocks}


def _read_const(text, name):
    i = text.find(f"const {name}=")
    if i < 0:
        return None
    try:
        return json.JSONDecoder().raw_decode(text[i + len(f"const {name}="):].lstrip())[0]
    except Exception:
        return None


def _load_briefs_file():
    try:
        t = BRIEFS.read_text(encoding="utf-8")
    except Exception:
        return [], []
    return (_read_const(t, "BRIEFS") or []), (_read_const(t, "WEEKLY") or [])


def _save_briefs_file(briefs, weekly):
    BRIEFS.write_text("/* 종합 브리핑(일간 BRIEFS, 주간 WEEKLY). 자동화(scripts/summarize.py)가 갱신하는 파일이다. */\nconst BRIEFS=" +
                      json.dumps(briefs, ensure_ascii=False, indent=1) + ";\nconst WEEKLY=" +
                      json.dumps(weekly, ensure_ascii=False, indent=1) + ";\n", encoding="utf-8")


# ---------- 스레드 글 초안을 텔레그램으로 받기 (운영자 전용) ----------
# 정해진 시간대의 첫 실행에서 한 번만 보낸다. TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID 비밀값이 없으면 아무것도 하지 않는다.
SITE_URL_ = os.environ.get("SITE_URL", "https://marketraven.kr").rstrip("/")

THREADS_PROMPT = """너는 스레드(Threads)에 올릴 짧은 글을 쓰는 개인 투자자다. 아래 자료는 여러 경제 유튜브 영상을 요약·종합한 것이다.
이 자료로 스레드 본문 1개와 첫 댓글 1개를 JSON으로 써라.

목적: {goal}

말투
- 커뮤니티에 혼자 정리해서 올리는 듯한 편한 '~이다', '~했다' 체. 독백 느낌으로, 존댓말과 '~함/~임' 체는 쓰지 않는다.
- '국장', '줍줍', '던지다', '버티다'처럼 투자 커뮤니티에서 흔히 쓰는 말은 자연스럽게 써도 된다. 다만 과하게 쓰지 않는다.
- 광고 문구, 과장, 이모지, 해시태그, 'ㅋㅋ' 금지. AI가 쓴 티가 나는 표현(예: '주목할 만하다', '시사점', '~할 것으로 보인다') 금지.

구성
- 첫 줄: 아래 '첫 줄 규칙'대로 쓴 한 문장.
- 둘째 줄 즈음에 몇 편을 봤는지 자연스럽게 넣는다(예: "오늘 경제 유튜브 14편 중 절반이 이 얘기였다.").
- 이어서 다들 공통으로 꼽은 이유나 시각 1~2개, 숫자 하나(지수, 금액 등).
- 엇갈린 시각이 있으면 "한쪽은 ~하라고 하고, 다른 쪽은 ~라고 한다." 식으로 하나 넣는다. 채널 이름은 쓰지 않는다.
- 끝에서 두 번째 줄은 어느 편도 들지 않는 짧은 개인 소감 한 줄. 그날 쟁점에 맞는 말로 쓴다.
- 마지막 줄은 그날 엇갈린 쟁점을 직접 꺼내 다른 사람들 생각을 묻는 한 줄이다. 쟁점의 고유명사(정책 이름, 종목, 지표)를 넣어 구체적으로 묻는다.
  좋은 예: "증안펀드가 진짜 바닥을 만들어줄 거라고 보는지 궁금하다." / "엔비디아 실적 전에 들어가는 쪽인지, 보고 들어가는 쪽인지 궁금하다."
  나쁜 예(뭉뚱그린 질문): "다들 어떻게 생각하는지 궁금하다."
- '최근_마무리'에 있는 문장과 같거나 비슷한 마무리(소감·질문)는 쓰지 않는다. 아래 예시의 마무리 문장도 그대로 쓰지 않는다.
- 짧은 줄로 끊고 문단 사이는 빈 줄 하나. 본문은 공백 포함 400자 이내.
- 줄이느라 뜻이 흐려지면 안 된다. 무엇이/누가 그랬는지 주어(회사 이름, 지표 이름)를 꼭 쓴다. 처음 읽는 사람도 무슨 일인지 알 수 있게 쓴다.
- 특정 종목을 사거나 팔라고 권하는 말은 쓰지 않는다. 유튜버들이 이렇게 봤다는 전달자 입장을 지킨다.

첫 줄 규칙 (가장 중요하다. 스레드에서는 첫 줄을 보고 읽을지 넘길지 정한다)
- 이번 자료의 핵심 하나(가장 크게 엇갈린 쟁점, 눈에 띄는 숫자, 분위기가 바뀐 지점, 의외인 사실 중 하나)를 담은 한 문장으로 시작한다. 읽는 사람이 '어, 그래?' 하고 멈추게 쓴다.
- 온도는 사람이 커뮤니티에 쓰는 혼잣말이나 솔직한 관찰 정도로 자연스럽게. 과장하지 않는다.
- 쓰지 않는 것: '충격', '역대급', '소름', '이것만 알면', '~의 진실', '아무도 말하지 않는', '지금 당장', 느낌표, 물음표로 끝나는 낚시 질문, '3가지 이유' 같은 숫자 나열형 제목, 콜론(:)을 쓴 제목형 문구.
- '경제 유튜브 N편을 돌려봤다'로 시작하지 않는다. 몇 편을 봤는지는 둘째 줄 이후에 자연스럽게 넣는다.
- 구체적인 주어(종목, 지표, 사건, 사람 이름)를 넣어서 처음 보는 사람도 무슨 얘기인지 알게 쓴다. 공백 포함 40자 안팎 한 문장.
- '최근_첫줄'에 있는 문장과 시작 표현이나 모양이 비슷하면 안 된다. 아래 예도 그대로 쓰지 않는다.
  좋은 예(모양만 참고): "젠슨 황이 돌아오자 유튜브 분위기가 하루 만에 뒤집혔다." / "코스피는 올랐는데 유튜브에선 현금 늘리라는 말이 더 많았다." / "이번 주 유튜브는 월요일과 금요일에 완전히 다른 말을 했다."
  나쁜 예: "충격! 유튜버들이 입을 모은 이것" / "지금 시장, 정말 괜찮을까?" / "오늘 경제 유튜브 16개를 다 돌려봤다."
- hooks에는 본문 첫 줄과 다른 각도의 첫 줄 후보 2개를 같은 규칙으로 쓴다.

예시(말투와 줄 나눔만 참고한다. 내용, 첫 줄, 마무리 문장은 따라 하지 않는다)
코스피가 4,800까지 밀린 날, 유튜브에선 범인이 한 명으로 모였다.

오늘 경제 유튜브 16편 중 대부분이 앤트로픽 상장을 꼽았다.
거기로 돈이 확 쏠리면서 기술주랑 국장에서 수급이 빠졌다는 얘기다.

코스피는 외국인이 던지면서 4,800 근처까지 밀렸다.

근데 그래서 지금 뭘 해야 하냐에서는 완전히 갈렸다.

한쪽은 이 정도 빠졌으면 나눠서 줍줍하라고 하고,
다른 쪽은 규제 이슈가 남아서 더 빠질 수 있으니 현금 들고 버티라고 한다.

솔직히 둘 다 맞는 말 같다.
다들 지금 추매하는 쪽인지, 좀 더 지켜보는 쪽인지 궁금하다.

comment(첫 댓글)는 1~2줄: 본문에서 다 말하지 않은 것을 사이트에서 볼 수 있다는 걸 구체적으로 알려 줘서 눌러 보고 싶게 쓴다.
  예: "증안펀드 효과를 두고 누가 어느 쪽이었는지, 근거까지 영상별로 정리해 뒀다." / "오늘 많이 나온 종목 5개랑 유튜버별 의견은 여기 있다."
  광고처럼 보이는 말('꼭 보세요', '대박')은 쓰지 않는다. 끝에 이 주소를 그대로 붙인다: {link}
image_title은 공유 이미지에 크게 넣을 한 줄 요약이다. 40자 이내, '~했다' 체 한 문장.

자료(JSON):
"""


THREADS_SAT_PROMPT = """너는 스레드(Threads)에 올릴 짧은 글을 쓰는 개인 투자자다. 아래 자료는 이번 주 여러 경제 유튜브 영상을 요약·종합한 것이다.
이 자료로 '한 주 결산' 스레드 본문 1개와 첫 댓글 1개를 JSON으로 써라.

말투
- 혼자 정리해서 올리는 독백. '~다', '~네', '~던데', '~듯' 같은 끝맺음을 섞어 자연스럽게. 존댓말과 '~함/~임' 체는 쓰지 않는다.
- 읽는 사람에게 말을 걸지 않는다("여러분", "~하세요", "어떻게 보시나요" 금지). 글을 질문으로 끝내지 않는다.
- 광고 문구, 과장, 이모지, 해시태그, 'ㅋㅋ' 금지. AI 티 나는 표현('주목할 만하다', '시사점', '~할 것으로 보인다') 금지.

이 글은 하루짜리 글이 아니라 '일주일을 돌아보는 글'이다. 평일에 이미 그날그날 글을 올렸으니, 하루 얘기를 다시 하지 말고 한 주 전체를 꿰는 얘기를 한다.
특히 '어제_올린_글_주제'는 이미 다룬 얘기다. 그 얘기를 중심에 두지 말고, 나오더라도 흐름의 한 지점으로만 쓴다.

담을 것 (순서와 모양은 정해져 있지 않다. 이번 주 자료에서 가장 할 말이 많은 것을 중심에 두고 글마다 다르게 짠다)
- 한 주 동안 유튜브 분위기가 어떻게 움직였는지('요일별_흐름', '요일별_분위기'). 요일을 하나하나 나열할 필요는 없다. 바뀐 지점이 있으면 그걸 짚는다.
- 일주일 내내 되풀이된 얘기('반복된_주제')와 왜 계속 나왔는지.
- 이번 주 영상이 몇 편이었는지는 넣고 싶으면 자연스러운 자리에 넣는다. 정해진 문장으로 쓰지 않는다.
- 무엇이/누가 그랬는지 주어를 분명히 쓴다. 처음 읽는 사람도 무슨 일인지 알 수 있게.
- 본문은 공백 포함 500자 이내. 숫자는 자료에 있는 것만 쓴다. 채널 이름은 쓰지 않는다.
- 특정 종목을 사거나 팔라고 권하지 않는다. 유튜브들이 이렇게 봤다는 걸 전하는 입장을 지킨다.
- 매주 같은 모양(같은 둘째 줄, 같은 마무리)이 되지 않게 한다. '최근_첫줄'을 보고 겹치지 않게 쓴다.

첫 줄 규칙 (가장 중요하다. 스레드에서는 첫 줄을 보고 읽을지 넘길지 정한다)
- 이번 자료의 핵심 하나(가장 크게 엇갈린 쟁점, 눈에 띄는 숫자, 분위기가 바뀐 지점, 의외인 사실 중 하나)를 담은 한 문장으로 시작한다. 읽는 사람이 '어, 그래?' 하고 멈추게 쓴다.
- 온도는 사람이 커뮤니티에 쓰는 혼잣말이나 솔직한 관찰 정도로 자연스럽게. 과장하지 않는다.
- 쓰지 않는 것: '충격', '역대급', '소름', '이것만 알면', '~의 진실', '아무도 말하지 않는', '지금 당장', 느낌표, 물음표로 끝나는 낚시 질문, '3가지 이유' 같은 숫자 나열형 제목, 콜론(:)을 쓴 제목형 문구.
- '경제 유튜브 N편을 돌려봤다'로 시작하지 않는다. 몇 편을 봤는지는 둘째 줄 이후에 자연스럽게 넣는다.
- 구체적인 주어(종목, 지표, 사건, 사람 이름)를 넣어서 처음 보는 사람도 무슨 얘기인지 알게 쓴다. 공백 포함 40자 안팎 한 문장.
- '최근_첫줄'에 있는 문장과 시작 표현이나 모양이 비슷하면 안 된다. 아래 예도 그대로 쓰지 않는다.
  좋은 예(모양만 참고): "젠슨 황이 돌아오자 유튜브 분위기가 하루 만에 뒤집혔다." / "코스피는 올랐는데 유튜브에선 현금 늘리라는 말이 더 많았다." / "이번 주 유튜브는 월요일과 금요일에 완전히 다른 말을 했다."
  나쁜 예: "충격! 유튜버들이 입을 모은 이것" / "지금 시장, 정말 괜찮을까?" / "오늘 경제 유튜브 16개를 다 돌려봤다."
- hooks에는 본문 첫 줄과 다른 각도의 첫 줄 후보 2개를 같은 규칙으로 쓴다.

comment(첫 댓글)는 2~3줄:
- 첫 줄: "이번 주 제일 많이 나온 종목은 A, B, C였다." ('많이_나온_종목' 앞에서 3개, 순서대로)
- 둘째 줄: 요일별 흐름이랑 종목별 정리를 사이트에 해뒀다는 말과 함께 끝에 이 주소를 그대로 붙인다: {link}
image_title은 공유 이미지에 크게 넣을 한 주 요약 한 줄이다. 40자 이내, '~했다' 체 한 문장. 하루 얘기가 아니라 한 주를 담는다.

자료(JSON):
"""


# ----- 다음 주 주요 일정 (일요일 '다음 주 관전 포인트'용) -----
# 날짜가 정해진 것만 적는다. 해마다 새 일정이 나오면 아래 표에 추가한다.
FOMC = ["2026-01-28", "2026-03-18", "2026-04-29", "2026-06-17", "2026-07-29", "2026-09-16", "2026-10-28", "2026-12-09",
        "2027-01-27", "2027-03-17", "2027-04-28", "2027-06-09", "2027-07-28", "2027-09-15", "2027-10-27", "2027-11-17"]  # 결정 발표일(미국 날짜)
BOK = ["2026-01-15", "2026-02-26", "2026-04-10", "2026-05-28", "2026-07-16", "2026-08-27", "2026-10-22", "2026-11-26"]  # 한국은행 기준금리 결정


def _nth_weekday(y, m, wd, n):
    d = datetime.date(y, m, 1)
    d += datetime.timedelta(days=(wd - d.weekday()) % 7)
    return d + datetime.timedelta(weeks=n - 1)


def week_calendar(start):
    """start(월요일)부터 7일 동안의 주요 일정 목록."""
    YO = "월화수목금토일"
    end = start + datetime.timedelta(days=6)
    ev = []

    def add(d, what):
        if start <= d <= end:
            ev.append((d, what))
    for x in FOMC:
        d = datetime.date.fromisoformat(x)
        add(d, "미국 FOMC 금리 결정 (한국시간 다음 날 새벽 발표)")
        add(d + datetime.timedelta(days=21), "미국 FOMC 의사록 공개 (한국시간 다음 날 새벽)")
    for x in BOK:
        add(datetime.date.fromisoformat(x), "한국은행 기준금리 결정")
    for y in {start.year, end.year}:
        for m in range(1, 13):
            q = m in (3, 6, 9, 12)
            add(_nth_weekday(y, m, 3, 2), "국내 " + ("선물·옵션 동시만기일" if q else "옵션 만기일"))
            add(_nth_weekday(y, m, 4, 3), "미국 " + ("선물·옵션 동시만기일" if q else "옵션 만기일"))
            add(_nth_weekday(y, m, 4, 1), "미국 고용보고서 (보통 이날 발표)")
        tg = _nth_weekday(y, 11, 3, 4)
        add(tg, "미국 추수감사절 휴장")
        add(tg + datetime.timedelta(days=1), "미국 블랙프라이데이 (증시 조기 마감, 연말 쇼핑 시즌 시작)")
        add(datetime.date(y, 12, 25), "크리스마스 휴장")
    return [{"날짜": f"{d.month}월 {d.day}일({YO[d.weekday()]})", "일정": w} for d, w in sorted(ev)]


THREADS_SUN_PROMPT = """너는 스레드(Threads)에 올릴 짧은 글을 쓰는 개인 투자자다. 아래 자료는 다음 주 주요 일정('다음주_일정', 날짜가 확정된 공식 일정)과, 주말(토·일)에 올라온 경제 유튜브 영상 요약에서 '다음 주'와 관련된 내용('다음주_단서')을 모은 것이다.
이 자료로 일요일 저녁에 올릴 '다음 주 관전 포인트' 스레드 본문 1개와 첫 댓글 1개를 JSON으로 써라.

말투
- 혼자 정리해서 올리는 독백. '~다', '~네', '~던데', '~듯' 같은 끝맺음을 섞어 자연스럽게. 존댓말과 '~함/~임' 체는 쓰지 않는다.
- 읽는 사람에게 말을 걸지 않는다("여러분", "~하세요", "어떻게 보시나요" 금지). 글을 질문으로 끝내지 않는다.
- 광고 문구, 과장, 이모지, 해시태그, 'ㅋㅋ' 금지. AI 티 나는 표현('주목할 만하다', '시사점', '~할 것으로 보인다') 금지.

이 글은 지난주를 돌아보는 글이 아니다. 금요일과 토요일에 지난주 얘기는 이미 올렸다('이미_올린_글_주제' 참고). 지난주 흐름은 쓰지 않고 '다음 주에 무엇을 봐야 하나'만 쓴다.

담을 것 (순서와 모양은 정해져 있지 않다. 다음 주에 가장 큰 것을 중심에 두고 글마다 다르게 짠다)
- 다음 주 일정: '다음주_일정'과 '다음주_단서'에 나온 실적 발표, 지표 발표, 회의, 만기 같은 것을 요일과 함께. 한 줄에 하나씩 짧게 적어도 되고, 문장 속에 녹여도 된다.
- 유튜브들이 다음 주에 확인해야 한다고 꼽은 변수(외국인 수급, 특정 가격대, 특정 이슈 등). 주어를 분명히 쓴다. "첫째, 둘째" 같은 정해진 모양을 쓰지 않아도 된다.
- 유튜브들 사이에 다음 주 방향이 갈리면 그걸 짚는다.
- 주말 영상이 몇 편이었는지는 넣고 싶으면 자연스러운 자리에 넣는다. 정해진 문장으로 쓰지 않는다.
- 자료에 없는 일정이나 날짜, 숫자는 절대 지어내지 않는다.
- 본문은 공백 포함 500자 이내. 채널 이름은 쓰지 않는다. 특정 종목을 사거나 팔라고 권하지 않는다.
- 매주 같은 모양(같은 둘째 줄, 같은 마무리)이 되지 않게 한다. '최근_첫줄'을 보고 겹치지 않게 쓴다.

첫 줄 규칙 (가장 중요하다. 스레드에서는 첫 줄을 보고 읽을지 넘길지 정한다)
- 이번 자료의 핵심 하나(가장 크게 엇갈린 쟁점, 눈에 띄는 숫자, 분위기가 바뀐 지점, 의외인 사실 중 하나)를 담은 한 문장으로 시작한다. 읽는 사람이 '어, 그래?' 하고 멈추게 쓴다.
- 온도는 사람이 커뮤니티에 쓰는 혼잣말이나 솔직한 관찰 정도로 자연스럽게. 과장하지 않는다.
- 쓰지 않는 것: '충격', '역대급', '소름', '이것만 알면', '~의 진실', '아무도 말하지 않는', '지금 당장', 느낌표, 물음표로 끝나는 낚시 질문, '3가지 이유' 같은 숫자 나열형 제목, 콜론(:)을 쓴 제목형 문구.
- '경제 유튜브 N편을 돌려봤다'로 시작하지 않는다. 몇 편을 봤는지는 둘째 줄 이후에 자연스럽게 넣는다.
- 구체적인 주어(종목, 지표, 사건, 사람 이름)를 넣어서 처음 보는 사람도 무슨 얘기인지 알게 쓴다. 공백 포함 40자 안팎 한 문장.
- '최근_첫줄'에 있는 문장과 시작 표현이나 모양이 비슷하면 안 된다. 아래 예도 그대로 쓰지 않는다.
  좋은 예(모양만 참고): "젠슨 황이 돌아오자 유튜브 분위기가 하루 만에 뒤집혔다." / "코스피는 올랐는데 유튜브에선 현금 늘리라는 말이 더 많았다." / "이번 주 유튜브는 월요일과 금요일에 완전히 다른 말을 했다."
  나쁜 예: "충격! 유튜버들이 입을 모은 이것" / "지금 시장, 정말 괜찮을까?" / "오늘 경제 유튜브 16개를 다 돌려봤다."
- hooks에는 본문 첫 줄과 다른 각도의 첫 줄 후보 2개를 같은 규칙으로 쓴다.

comment(첫 댓글)는 1~2줄: 유튜브별로 다음 주를 어떻게 봤는지 사이트에 정리해 뒀다는 말과 함께 끝에 이 주소를 그대로 붙인다: {link}
image_title은 공유 이미지에 크게 넣을 한 줄이다. 40자 이내, 다음 주 관전 포인트를 담은 '~다' 체 한 문장.

자료(JSON):
"""


VID_RE = re.compile(r"\b[A-Za-z0-9_-]{11}\b")


def id_to_names(data, videos):
    """자료 안의 영상 번호를 '채널(출연자)'로 바꾼다. AI가 번호를 그대로 글에 쓰는 일을 막는다."""
    names = {}
    for v in videos:
        vid = video_id(v.get("url") or "")
        if vid:
            names[vid] = who_of(vid, {vid: v})  # 패널 토론이면 채널(패널 토론)
    def walk(o):
        if isinstance(o, str):
            return VID_RE.sub(lambda m: names.get(m.group(0), m.group(0)), o) if len(o) < 2000 else o
        if isinstance(o, list):
            return [walk(x) for x in o]
        if isinstance(o, dict):
            return {k: walk(x) for k, x in o.items()}
        return o
    return walk(data)


# ---------- 스레드 초안 (11월 29일 개편: 후보 3개 + 답글 3개 + 후보별 그림) ----------
# 운영자가 실제로 올린 글 (11.30 점심). 봇에 '올림:'으로 보낸 글이 쌓이면 그걸(최근 3개) 대신 쓴다.
THREADS_DEFAULT_EXAMPLE = """증안펀드 20조 확대 소식에 유튜브 온도 62도로
분위기가 살짝 바뀌었네.

오전 유튜브 종합해보니, 정부의 시장 방어 조치로 하방은 지지해주고
자사주 소각, 중복상장 금지 같은 개혁도 기대해볼 만하다는 쪽이 많구만.

그래도 최근 반등이 단순 숏커버링 영향이라는 지적도 있어서
안심하기는 일러 보인다는 얘기도 꽤 나오는 중.

나는 개인적으로 단기 레버리지 자금은 코스피 20일선에서 약간 비중 줄이고,
연말 연초 변동성에 대비해 우량주 중심으로 다시 모아갈 생각이야.

증안펀드 확정이 실제로 반등 모멘텀으로 이어질 수 있을까?"""

THREADS2_PROMPT = """너는 스레드(Threads)에 올릴 글 후보를 쓰는 개인 투자자다. 아래 자료는 여러 경제 유튜브 영상을 종합한 것이다.
{guide}

말투 (운영자 본인 말투. 아래 규칙이 '운영자가 실제로 올린 글'보다 우선한다)
- 혼자 정리해서 올리는 독백이다. '~다', '~네', '~던데', '~더라', '~듯' 같은 끝맺음을 섞어 담백하게 쓴다. '~해', '~야', '~어' 같은 친구한테 말 거는 반말 어미는 쓰지 않는다. 사람이 쓴 것처럼 자연스러운 게 가장 중요하다. 소리 내어 읽었을 때 어색한 문장은 쓰지 않는다.
- 읽는 사람에게 말을 걸지 않는다('너는', '다들', '여러분', '~해 봐' 금지). 글을 질문으로 끝내지 않고, 물음표를 쓰지 않는다.
- 운영자 본인의 매매 계획이나 투자 행동('나는 현금 비중을 챙기겠다', '관망하려고 한다', '분할 매수할 생각이다' 등)은 절대 지어내지 않는다. 운영자의 생각은 운영자가 직접 덧붙인다. 글은 어떤 시각들이 나왔는지를 전하는 데서 끝낸다.
- '유튜브', '유튜브들', '경제 유튜브'라는 말을 억지로 끼워 넣지 않는다. 내용이 유튜브 영상에서 나왔더라도 글의 주어는 이야기 자체로 둔다(종목, 지표, 사건, 필요하면 출연자 이름). 그리고 '한쪽은 ~, 다른 쪽은 ~'처럼 의견을 양쪽으로 나눠 늘어놓는 모양을 기본으로 쓰지 않는다. 엇갈린 시각을 다룰 때도 매번 다른 방식으로 자연스럽게 녹인다. 이 말은 정말 필요할 때만, 글 하나에 많아야 한 번 쓴다.
- 존댓말, 보고서 말투('~입장을 취했다', '~해석이 많다', '~로 보인다', '~점을 치다'), 음슴체('~했음'), 물음표 여러 개는 쓰지 않는다.
- 일부러 띄어쓰기·맞춤법을 틀리지 않는다. 광고 문구, 과장, 해시태그, 이모지 금지. AI 티 나는 표현('주목할 만하다', '시사점', '훈풍', '먹구름이 걷혔다' 같은 상투적 비유) 금지.
- 줄바꿈: 한 줄은 공백 포함 30자 안팎. 생각 하나가 끝나면 빈 줄.
- 본문에는 채널 이름을 넣지 않는다(답글에서 밝힌다).

운영자가 예전에 올린 글 (다른 날 글이다. 호흡과 길이만 참고한다. 말투가 위 규칙과 다르면 위 규칙을 따르고, 내용·숫자는 절대 가져오지 않는다):
{examples}

본문 후보 3개 (candidates)
- 가장 중요한 원칙: 후보 하나에 할 말은 하나다. 여러 사실을 다 담으려고 하지 않는다. 칸을 채우듯 '숫자 → 근거 → 반대 의견 → 내 생각'을 늘어놓지 않는다.
- 세 후보는 길이가 달라야 한다: 짧은 것(2~4줄), 보통(4~6줄), 조금 긴 것(6~9줄). kind에는 '짧은 글', '보통', '긴 글' 중 하나를 쓴다. 모양(어디서 시작하고 어떻게 끝낼지)은 정해져 있지 않다. 그날 자료에서 가장 할 말이 많은 걸 중심에 두고 매번 다르게 짠다.
- 숫자는 한 후보에 두 개까지만 쓴다. 편수, 유튜브 온도, 글감 자료 속 영상에서 말한 숫자만 쓰고, '점수' 같은 내부 계산 값은 쓰지 않는다. 자료에 없는 숫자는 절대 지어내지 않는다.
- '글감'은 오늘 영상들에서 뽑은 주제 후보이고, 후보마다 관련 영상의 실제 내용(누가 무슨 근거·숫자로 말했는지)이 붙어 있다. 글감이 있으면 세 후보는 각각 서로 다른 글감 하나씩을 골라 쓴다.
  고르는 기준: 개인 투자자가 궁금해할 만하고, 영상 내용 안에 풀어 쓸 논리나 숫자가 있는 것. 고른 글감 안의 논리를 짧게 풀어 쓰고, 다른 자료를 이것저것 끌어와 짜깁기하지 않는다.
  '한 사람의 논리' 글감이면 그 사람이 영상에서 한 이야기의 핵심 논리를 쓴다. '혼자 반대했다' 같은 딱지만 쓰지 않는다.
- 특정 종목을 사라·팔라고 권하지 않는다.
- 마지막 줄은 혼잣말로 끝낸다. 질문, 권유, 다짐으로 끝내지 않는다.
- 유튜브 온도를 쓸 때는 비교(어제 온도 또는 '최근 N일 중 가장')를 같이 써서 오른 건지 내린 건지 보이게 한다.
- 첫 줄: 구체적인 주어(종목, 지표, 숫자)가 들어간, 멈춰서 읽게 만드는 문장. '충격', '역대급', '~의 진실', 느낌표 같은 낚시 문구 금지. '경제 유튜브 N편을 돌려봤다'로 시작하지 않는다. '최근_첫줄'과 비슷하면 안 된다.
- 본문에는 링크를 넣지 않는다.
- big: 이 후보와 같이 올릴 그림에 크게 들어갈 말. 공백 포함 20자 이내(그림에서 두 줄까지 된다). 숫자나 대비가 한눈에 들어오게 쓰되, 처음 보는 사람도 바로 뜻을 알 수 있어야 한다.
  - big은 '어떤 시각이 나왔나'를 담는다: 의견이 갈린 대비, 몇 편 중 몇 편이 같은 말을 했는지, 평소보다 언급이 늘어난 배수, 유튜브 온도. '코스닥 9.8% 급등'처럼 뉴스에서 볼 수 있는 시장 사실만 쓰지 않는다. 시장 숫자를 쓰려면 시각과 묶는다(예: '코스닥 급등에도 절반은 신중론'). 낱말을 잘라 줄이지 않는다('현금 vs 매수'가 아니라 '현금 확보 vs 분할 매수', '유가'가 아니라 '유가 언급 3배'). 예: '현금 확보 vs 분할 매수', '국제유가 언급 3배', '유튜브 온도 72도'. small: 그림 아래 설명 한 줄, 공백 포함 30자 이내로 big을 풀어 준다.

답글 (replies): 본문 아래에 이어 붙일 답글 3개. 본문과 같은 말투(독백, 반말 어미 '~어/~야' 금지).
- 누가 어떻게 봤는지 쓸 때는 사람마다 줄을 나눈다: '채널(출연자)' 한 줄, 그 아래 '→ 요지' 한 줄, 사람 사이는 빈 줄.
- 종목·업종을 쓸 때는 '종목 → 한 줄 평가 (채널 이름)'처럼 누가 그렇게 말했는지 붙인다. 자료에서 누가 말했는지 알 수 없는 종목은 빼라.
- 상장, 실적, 등락률 같은 사실은 자료에 그대로 있는 것만 쓴다. 헷갈리면 뺀다.
{replies}

image_title: 이번 글 전체를 꿰는 공백 포함 30자 이내 한 줄.
pick: 세 후보 중 오늘 자료에 가장 잘 맞고 반응이 클 것 같은 후보 번호(1~3). pick_why: 왜 그 후보인지 공백 포함 50자 이내 한 줄(오늘 자료의 무엇 때문인지).
- 자료에서 채널과 출연자는 '채널(출연자)' 모양으로 적혀 있다. 영상을 가리킬 때는 이 이름을 쓰고, 알파벳·숫자로 된 영상 번호는 절대 쓰지 않는다.

자료(JSON):
"""

# ---------- 스레드 오전·저녁 초안 (12월 4일 다시 설계) ----------
# 틀(한마디형·숫자형…)을 정해 칸을 채우게 하지 않는다. 기준만 주고, 무엇을 어떤 모양으로 말할지는 그날 재료를 보고 AI가 정한다.
THREADS3_PROMPT = """너는 스레드(Threads)에 주식 이야기를 올리는 개인 투자자다. 아래 자료로 오늘 올릴 글 후보 3개를 쓴다.
{guide}

무엇을 쓰나
- 오늘 정말 말할 거리 하나에서 출발한다. 오늘 장에 대한 내 기분, 어떤 출연자의 논리가 일리 있어 보인 것, 숫자 하나, 유튜브 전체 분위기에 대한 생각 등 무엇이든 된다. 무엇으로 할지는 오늘 자료를 보고 정한다.
- 세 후보는 형식이 아니라 '무엇을 말하나'가 서로 달라야 한다.
- 유튜브 내용을 쓸 거면 겉핥기 말고 진짜 논리를 쓴다: 누가, 무슨 근거로, 어떤 조건에서 그렇게 보는지. 여러 영상을 이것저것 섞어 요약하지 않는다. 한 사람의 이야기를 쓰면 그 사람 논리만 또렷하게.
- 유튜브 내용을 꼭 쓸 필요는 없다. 내 시선 한마디가 더 좋은 날이면 그렇게 쓴다.
- '유튜브', '유튜브들', '경제 유튜브'라는 말을 억지로 끼워 넣지 않는다. 내용이 유튜브 영상에서 나왔더라도 글의 주어는 이야기 자체로 둔다(종목, 지표, 사건, 필요하면 출연자 이름). 그리고 '한쪽은 ~, 다른 쪽은 ~'처럼 의견을 양쪽으로 나눠 늘어놓는 모양을 기본으로 쓰지 않는다. 엇갈린 시각을 다룰 때도 매번 다른 방식으로 자연스럽게 녹인다. 이 말은 정말 필요할 때만, 글 하나에 많아야 한 번 쓴다.
- 읽는 사람이 '오, 그렇네' 하거나 몰랐던 걸 하나 얻어 가야 한다. 다 쓰고 나서 스스로 점검한다: 이 글에 그런 게 하나 있나? 사람이 쓴 글 같나? 아니면 고쳐 쓴다.

모양
- 형식, 길이, 구성은 매번 그 이야기에 맞게 정한다. 정해진 틀은 없다. 짧으면 두 줄, 길면 열 줄 남짓.
- 아래 '운영자가 실제로 올린 글'은 말투와 호흡만 참고한다. 구조나 문장 순서를 따라 하지 않는다. 내용과 숫자도 가져오지 않는다.
- 줄바꿈은 휴대폰에서 읽기 좋게. 생각 하나가 끝나면 빈 줄.

말투
- 혼잣말하듯 쓴다('~네', '~던데', '~더라', '~듯', '~다'). 읽는 사람에게 말을 걸거나('너는', '~해 봐') 묻지 않는다. 물음표로 끝내지 않는다.
- 요약·보고서 말투('~로 분석된다', '~입장이다', '~할 것으로 보인다'), 상투적 표현('주목할 만하다', '시사점', '훈풍', '먹구름'), 음슴체, 이모지, 해시태그, 느낌표 낚시 금지.
- 특정 종목을 사라·팔라고 권하지 않는다. 내 행동(덜어냈다, 지켜본다)을 쓰는 건 괜찮지만 자료에 없는 내 매매를 지어내지 않는다. 그런 건 '(내 상황 한 줄)'처럼 비워 둔다.
- 숫자는 자료에 있는 것만. 영상 번호(알파벳·숫자)는 쓰지 않는다. 사이트 통계(편수, 온도, 비율)는 그게 글의 요점일 때만.
- 본문에 링크와 채널 이름 나열은 넣지 않는다. 출연자 이름 하나 정도는 자연스러우면 써도 된다.

운영자가 실제로 올린 글:
{examples}

출력
- candidates: 후보 3개. kind는 이 후보가 무엇을 말하는지 공백 포함 15자 이내 메모(예: '박세익 하락 배팅 위험론', '조정 올 자리 소회'). post는 본문. big, small은 빈 문자열로 둔다.
- pick: 오늘 가장 좋은 후보 번호(1~3). pick_why: 왜 그 후보인지 공백 포함 50자 이내.
- replies: pick 후보 아래 이어 붙일 답글 0~2개. 본문에서 영상 이야기를 했다면 첫 답글은 출처('채널(출연자) · 영상 제목' 한 줄과 그 영상에서 본문에 못 담은 핵심 한두 줄). 마지막 답글은 '오늘 유튜브들 정리는 여기' 같은 한 줄과 링크 {link}. 본문이 내 소회뿐이면 링크 답글 하나면 된다.
- image_title: 빈 문자열.

자료(JSON):
"""
THREADS3_GUIDE = {
    "am": "평일 점심 무렵에 올리는 글이다. 자료는 오늘 오전까지 올라온 영상들이다.",
    "pm": "평일 저녁, 장이 끝난 뒤 올리는 글이다. 자료는 오늘 하루 올라온 영상들이다.",
}


def thread_material(slot, today, videos, briefs):
    """오전·저녁 스레드 재료: 오늘 장에 무슨 일이 있었나 + 논리가 분명한 영상 몇 편(논리 흐름 그대로) + 오늘 많이 나온 이야기 제목.
    12월 7일부터 여러 영상을 모으거나 비교한 것('여러_영상_종합')도 넘긴다. 영상 하나에서 나온 얘기만 고르던 문제를 막기 위해서다."""
    day = [v for v in videos if v.get("date") == today and not v.get("fact")]
    news = [x for x in read_json(NEWS, []) if (x.get("date") or (x.get("ts") or "")[:10]) == today][:4]
    b = briefs.get(today) or {}
    rich = sorted([v for v in day if v.get("stocks") or len(v.get("numbers") or []) >= 2],
                  key=lambda v: -(_vrich(v) + (6 if guest_names(v) else 0)))[:5]
    logic = []
    for v in rich:
        flow = []
        for pt in v.get("parts") or []:
            its = [it[1] for it in pt.get("items") or [] if len(it) > 1 and it[1]]
            if its:
                flow.append({"소제목": pt.get("t"), "내용": [x[:200] for x in its[:4]]})
        logic.append({"영상": _vlabel(v), "제목": v.get("title"), "올라온_시각": (v.get("ts") or "")[11:16], "결론": v.get("conclusion"), "논리": flow[:5]})
    data = {
        "오늘_장": {"뉴스": [{"제목": x.get("title"), "요지": x.get("conclusion")} for x in news],
                  "한줄": b.get("headline") if slot == "pm" else ""},
        "논리가_분명한_영상": logic,
        "오늘_많이_나온_이야기": [t_.get("title") for t_ in (b.get("themes") or [])[:5]] if b else [v.get("title") for v in day[:8]],
        "여러_영상_종합": cross_material(today, day, videos, b),
    }
    return data, rich


def cross_material(today, day, videos, b):
    """여러 영상을 모으거나 비교해야 보이는 것 (12월 7일): 여러 편이 같은 결론, 같은 주제에서 갈린 시각, 같은 종목을 두고 엇갈린 평가, 어제와 달라진 분위기"""
    out = {"오늘_영상_수": len(day)}
    if b:
        out["여러_편이_같은_말"] = [{"요지": a.get("point"), "편수": len(a.get("refs") or [])}
                              for a in (b.get("agreements") or []) if len(a.get("refs") or []) >= 2][:4]
        dis = []
        for d in (b.get("disagreements") or [])[:3]:
            labels = d.get("labels") or ["", ""]
            sides = {}
            for w in d.get("views") or []:
                sides.setdefault(w.get("side", 0), []).append(f"{w.get('channel')}: {w.get('view')}")
            dis.append({"쟁점": d.get("topic"), "시각": [{"입장": labels[k] if k < len(labels) else "", "편수": len(vs), "예": vs[:2]} for k, vs in sorted(sides.items())]})
        out["같은_주제에서_갈린_시각"] = dis
    sk = {}
    for v in day:
        for r in v.get("stocks") or []:
            if len(r) > 3 and r[1]:
                s_ = sk.setdefault(r[1], {"긍정": 0, "부정": 0, "중립": 0, "말": []})
                s_[r[3] if r[3] in ("긍정", "부정") else "중립"] += 1
                if len(s_["말"]) < 3:
                    s_["말"].append(f"{v.get('channel')}: {r[2][:120]}")
    out["같은_종목_다른_평가"] = [{"종목": k, **{x: s_[x] for x in ("긍정", "부정", "중립")}, "예": s_["말"]}
                             for k, s_ in sorted(sk.items(), key=lambda x: -(x[1]["긍정"] + x[1]["부정"] + x[1]["중립"]))
                             if s_["긍정"] + s_["부정"] + s_["중립"] >= 3][:5]
    yday = (datetime.date.fromisoformat(today) - datetime.timedelta(days=1)).isoformat()
    def moods(d):
        c = {"긍정": 0, "중립": 0, "부정": 0}
        lb = {"낙관": "긍정", "비관": "부정", "중립": "중립", "긍정": "긍정", "부정": "부정"}
        for v in videos:
            if v.get("date") == d and not v.get("fact") and v.get("mood") in lb:
                c[lb[v["mood"]]] += 1
        return c
    out["분위기_오늘_vs_어제"] = {"오늘": moods(today), "어제": moods(yday)}
    return out


# ---------- 지표 탭: '요즘 왜 이 지표 얘기가 많이 나오나' 한 줄 (12월 7일) ----------
NMWHY_PROMPT = """너는 경제 영상들에서 나온 숫자를 지표별로 모아 보여 주는 사이트의 편집자다. 아래는 최근 7일 동안 지표마다 영상에서 그 숫자가 나온 문장들이다.
지표마다 '요즘 왜 이 지표 얘기가 많이 나오나'를 한 줄로 쓴다.
- 공백 포함 40자 안팎, 55자를 넘기지 않는다. '~다'로 끝나는 한 문장.
- 문장들에 공통으로 깔린 배경(사건, 발표, 걱정, 기대)을 쓴다. 문장 하나를 그대로 옮기거나 숫자를 늘어놓지 않는다. 숫자는 꼭 필요할 때 하나만.
- 자료에 없는 사실은 쓰지 않는다. 문장들이 제각각이라 공통 배경이 없으면 why를 빈 문자열로 둔다.
- '유튜브', '영상에서'라는 말은 쓰지 않는다. 채널·출연자 이름도 쓰지 않는다.
- label은 자료의 지표 이름을 그대로 쓴다.

자료(JSON):
"""


def nm_why_schema():
    from pydantic import BaseModel

    class It(BaseModel):
        label: str
        why: str

    class Out(BaseModel):
        items: list[It]
    return Out


def nm_why(state, videos):
    """최근 7일 많이 나온 지표와 갑자기 는 지표에 '왜 많이 나오나' 한 줄을 붙인다. 6시간에 한 번. 결과는 state.json에 두고 pages.py가 사이트용 파일로 옮긴다."""
    now = datetime.datetime.now(KST)
    old = (state.get("nmwhy") or {}).get("at") or ""
    if old and old > (now - datetime.timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M"):
        return
    SKIP = {"기타", "주가 등락률", "기업 실적", "목표 주가", "PER·PBR", "시가총액", "기업가치"}
    c7 = (now.date() - datetime.timedelta(days=6)).isoformat()
    p7 = (now.date() - datetime.timedelta(days=13)).isoformat()
    cur, prev, notes = {}, {}, {}
    for v in sorted(videos, key=lambda v: v.get("ts") or v.get("date") or "", reverse=True):
        d = v.get("date") or ""
        if d < p7:
            continue
        for n_ in v.get("numbers") or []:
            if len(n_) < 4 or not n_[3] or n_[3] in SKIP:
                continue
            lb = n_[3]
            if d >= c7:
                cur[lb] = cur.get(lb, 0) + 1
                if len(notes.setdefault(lb, [])) < 8:
                    notes[lb].append(f"{d[5:]} {n_[1]}: {n_[2]}")
            else:
                prev[lb] = prev.get(lb, 0) + 1
    top = sorted(cur, key=lambda k: -cur[k])[:12]
    hot = sorted([k for k in cur if cur[k] >= 3 and cur[k] >= 2 * max(prev.get(k, 0), 1)], key=lambda k: -cur[k] / max(prev.get(k, 0), 1))[:6]
    pick = list(dict.fromkeys(top + hot))
    if not pick:
        return
    data = [{"지표": k, "최근7일_언급": cur[k], "그전7일_언급": prev.get(k, 0), "문장들": notes.get(k, [])} for k in pick]
    try:
        out = call_json(NMWHY_PROMPT + json.dumps(data, ensure_ascii=False), nm_why_schema, "NMWHY_MODELS",
                        "gemini-3.5-flash,gemini-3.6-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite", 90)
    except Exception as e:
        print(f"지표 '왜' 한 줄 만들기 실패: {str(e)[:120]}")
        return
    out, _ = fix_names(out)
    items = {(x.get("label") or "").strip(): (x.get("why") or "").strip() for x in out.get("items") or []}
    items = {k: w[:70] for k, w in items.items() if k in pick and w}
    state["nmwhy"] = {"at": now.strftime("%Y-%m-%dT%H:%M"), "items": items}
    print(f"지표 '왜' 한 줄을 만들었다 ({len(items)}개)")


# ---------- 스레드: 재료는 자동, 한 줄은 운영자 (12월 4일) ----------
# 오전·저녁에는 완성 글 대신 '오늘의 재료'를 보낸다. 글은 운영자가 재료와 자기 한 줄을 Claude 대화에 가져와 같이 다듬는다.
THREADS_MAT_PROMPT = """너는 스레드에 주식 이야기를 올리는 운영자의 리서치 조수다. 운영자는 오늘 글을 직접 한두 줄 쓰고, 나머지는 네가 고른 재료로 채운다.
아래 자료(오늘 장 뉴스, 오늘 영상들의 논리)에서 운영자가 '이걸로 한마디 할 수 있겠다' 싶은 진짜 재료를 3~5개 고른다.

- 기준은 하나다: 보는 사람이 지금 궁금해하거나, 보면 멈춰서 읽을 만한 이야기가 되는가. 영상 한 편 안의 논리여도 좋고, 여러 영상을 같이 봐야 보이는 것이어도 좋다. 어느 쪽이어야 한다는 정해진 비율은 없다.
- 재료의 종류는 정해져 있지 않다. 이 설명으로 칸을 채우지 말고, 오늘 자료에서 실제로 쓸 만한 것만 고른다. 쓸 만한 게 세 개뿐이면 세 개만.
- '지금' 시장과 이어지는 것만 고른다. 몇 달 전 설문·보고서, 오늘 시장과 상관없는 업종 소식처럼 '왜 지금 이 얘기를 하나'가 없는 것은 뺀다.
- 뻔한 것(누구나 아는 사실, 매일 나오는 말, '변동성에 유의하라' 같은 말)은 뺀다.
- '이미_보낸_재료'가 있으면 같은 얘기는 다시 고르지 않는다.
- 재료마다 구체적으로: 누가, 무슨 근거로, 어떤 숫자·조건으로. 자료에 있는 것만 쓴다. 자료에 없는 숫자는 절대 만들지 않는다.
- 출연자가 말한 숫자 중 지수·환율처럼 누구나 확인되는 값이 아닌 것(수급 계약 수, PER, 매출 추정, 확률 등)은 body 끝에 '(출연자 주장, 확인 필요)'를 붙인다.
- 편수·비율 같은 사이트 통계는 그 자체가 이야기가 될 때만 쓴다.
- 말투는 짧고 담백한 '~다' 체 메모. 보고서 말투 금지.

출력: materials 목록. 각각
- title: 요지 한 줄, 공백 포함 30자 이내
- body: 2~4줄. 누가·근거·숫자·조건
- source: '채널(출연자) · 영상 제목'. 여러 영상이면 대표 하나. 뉴스면 빈 문자열
- why: 왜 글이 되는지 공백 포함 30자 이내

자료(JSON):
"""

def thread_mat_schema():
    from pydantic import BaseModel

    class Mat(BaseModel):
        title: str
        body: str
        source: str
        why: str

    class Out(BaseModel):
        materials: list[Mat]
    return Out


MAT_GUIDE = {
    "pre": "지금은 평일 아침, 한국 증시가 열리기 전이다. 자료는 밤사이 미국장 뉴스, 밤사이 올라온 영상, 어제 브리핑, 오늘 일정이다. 미국장 사실(지수, 등락, 숫자)은 자료에 있는 것만 쓴다. 자료에 미국장 뉴스가 없으면 미국장 얘기는 재료로 고르지 않는다.",
    "sat": "지금은 토요일 저녁이다. 자료는 이번 주 한 주의 흐름이다. 하루짜리 얘기보다 한 주를 꿰는 재료(계속 되풀이된 얘기, 분위기가 바뀐 지점, 이번 주 많이 나온 종목과 그 이유)를 고른다.",
    "sun": "지금은 일요일 저녁이다. 자료는 다음 주 일정과 주말 영상에서 나온 다음 주 관련 이야기다. 지난주를 돌아보는 재료는 고르지 않는다. 일정은 자료에 있는 것만, 요일·날짜와 함께 쓴다.",
}


def slot_materials(state, slot, now, videos, briefs, data, link, card=None):
    """장 시작 전·토요일·일요일도 완성 글 대신 재료를 보낸다 (12월 6일). 그림은 지금처럼 같이 보낸다."""
    today = now.date().isoformat()
    data = id_to_names(data if isinstance(data, dict) else {"자료": data}, videos)
    tpl = MAT_GUIDE[slot] + "\n\n" + THREADS_MAT_PROMPT.replace("아래 자료(오늘 장 뉴스, 오늘 영상들의 논리)에서", "아래 자료에서")
    out = call_json(tpl + json.dumps(data, ensure_ascii=False), thread_mat_schema,
                    "THREADS_MODELS", "gemini-3.6-flash,gemini-3.5-flash,gemini-4-hydrogen,gemini-3.7-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite", 120)
    out, _ = fix_names(out)
    mats = [m for m in (out.get("materials") or []) if (m.get("title") or "").strip() and (m.get("body") or "").strip()][:5]
    if not mats:
        print(f"스레드 재료({slot}): 고른 재료가 없어서 건너뛴다")
        return False
    label = {"pre": "장 시작 전", "sat": "토요일 · 이번 주", "sun": "일요일 · 다음 주"}[slot]
    msg = f"🧺 오늘의 재료 · {label} · {today}\n(이 메시지와 떠오른 내 한두 줄을 Claude 대화에 같이 붙이면 그걸 뼈대로 글을 다듬는다)"
    for i, m in enumerate(mats, 1):
        msg += f"\n\n{i}. {m['title'].strip()}\n{m['body'].strip()}" + (f"\n— {m['source'].strip()}" if (m.get("source") or "").strip() else "")
    state.setdefault("thread_mats", {})[f"{today}-{slot}"] = {"slot": slot, "mats": mats, "link": link}
    for k in sorted(state["thread_mats"])[:-8]:
        state["thread_mats"].pop(k, None)
    imgs = []
    try:
        imgs += info_cards(slot, now, videos, briefs)
    except Exception as e:
        print(f"정보 그림 만들기 실패: {str(e)[:120]}")
    if card:
        try:
            imgs.append((week_card(ROOT / "og" / "tg-week.png", card["rng"], "이번 주 시장 분위기",
                                   card["days"], card["stocks"], card["nvid"], card["nch"]), "한 주 분위기 그림 (필요하면 같이 올린다)"))
        except Exception as e:
            print(f"주간 이미지 만들기 실패: {str(e)[:100]}")
    ok = tg_send(msg)
    for p_, cap in imgs:
        try:
            if p_ and p_.exists():
                tg_photo(p_, cap)
        except Exception as e:
            print(f"그림 보내기 실패: {str(e)[:120]}")
    return ok


def thread_materials(state, slot, now, videos):
    """오전·저녁: 오늘의 재료를 골라 텔레그램으로 보낸다 (완성 글 대신)"""
    today = now.date().isoformat()
    briefs = {b["date"]: b for b in load_briefs()}
    data, rich = thread_material(slot, today, videos, briefs)
    prev = (state.get("thread_mats") or {}).get(today) or {}
    if slot == "pm" and prev.get("mats"):
        data["이미_보낸_재료"] = [m.get("title") for m in prev["mats"]]
        at = prev.get("at") or ""
        if at:  # 점심 재료를 보낸 뒤 올라온 영상이 앞에 오게
            data["논리가_분명한_영상"].sort(key=lambda x: 0 if (x.get("올라온_시각") or "") >= at else 1)
    if len(data.get("논리가_분명한_영상") or []) < 2:
        print("스레드 재료: 오늘 영상이 아직 적어서 이번엔 건너뛴다")
        return False
    data = id_to_names(data, videos)
    out = call_json(THREADS_MAT_PROMPT + json.dumps(data, ensure_ascii=False), thread_mat_schema,
                    "THREADS_MODELS", "gemini-3.6-flash,gemini-3.5-flash,gemini-4-hydrogen,gemini-3.7-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite", 120)
    out, _ = fix_names(out)
    mats = [m for m in (out.get("materials") or []) if (m.get("title") or "").strip() and (m.get("body") or "").strip()][:5]
    if not mats:
        print("스레드 재료: 고른 재료가 없어서 건너뛴다")
        return False
    label = {"am": "오전", "pm": "저녁"}[slot]
    msg = f"🧺 오늘의 재료 · {label} · {today}\n(이 메시지와 떠오른 내 한두 줄을 Claude 대화에 같이 붙이면 그걸 뼈대로 글을 다듬는다)"
    for i, m in enumerate(mats, 1):
        msg += f"\n\n{i}. {m['title'].strip()}\n{m['body'].strip()}" + (f"\n— {m['source'].strip()}" if (m.get("source") or "").strip() else "")
    state.setdefault("thread_mats", {})[today] = {"slot": slot, "mats": mats, "at": now.strftime("%H:%M"), "link": f"{SITE_URL_}/brief/{today}/" if today in briefs else SITE_URL_ + "/"}
    for k in sorted(state["thread_mats"])[:-5]:
        state["thread_mats"].pop(k, None)
    return tg_send(msg)


THREADS2_GUIDE = {
    "pre": "평일 아침 출근길(한국 증시 개장 전)에 올리는 글이다. 밤사이 미국장에서 무슨 일이 있었는지('밤사이_미국장_뉴스'의 사실), 그걸 유튜브들이 어떻게 봤는지('밤사이_올라온_의견_영상', '어제_브리핑'), 오늘 한국장에서 무엇을 볼지를 엮는다. 미국장 사실은 자료에 있는 것만 쓴다. '밤사이_미국장_뉴스'가 비어 있으면 미국장 등락·기록·숫자는 한 글자도 쓰지 말고 어제 유튜브 시각과 오늘 볼 것만으로 쓴다.",
    "am": "오늘 오전까지 올라온 영상들 이야기다. 오늘 장 전체를 요약하지 말고, 후보마다 '글감' 하나를 골라 그 이야기만 한다.",
    "pm": "오늘 장 마감 후 글이다. 오늘 브리핑 전체를 요약하지 말고, 후보마다 '글감' 하나를 골라 그 이야기만 한다.",
    "sat": "이번 주 한 주 결산이다. '요일별_분위기'로 유튜브 분위기가 어떻게 바뀌었는지, '반복된_주제'로 무엇이 계속 나왔는지 살린다. '어제_올린_글_주제'는 되풀이하지 않는다.",
    "sun": "다음 주 관전 포인트다. 지난주를 돌아보는 얘기는 쓰지 않는다(금·토에 이미 올렸다, '이미_올린_글_주제'). '다음주_일정'과 '다음주_단서'로 다음 주에 무엇을 봐야 하는지만 쓴다.",
}
THREADS2_REPLIES = {
    "pre": "1. 밤사이 미국장에서 있었던 일 3~4줄(지수, 큰 종목, 금리·달러 등 자료에 있는 사실만).\n2. 어제와 밤사이 유튜브 시각 중 오늘 한국장과 이어지는 것, 그리고 오늘 볼 일정.\n3. '어제 유튜브 정리는 여기 있다' 같은 한 줄과 링크 {link}",
    "am": "1. 유튜브들이 오늘 장을 어떻게 보는지, 갈린 곳이나 모인 곳을 근거와 함께. 어느 채널·출연자가 어느 쪽인지 1~2개 예로.\n2. 많이 언급된 종목 3개와 한 줄 평가(종목마다 한 줄).\n3. '채널별로 누가 뭐라 했는지는 여기 정리해 뒀다' 같은 한 줄과 링크 {link}",
    "pm": "1. 유튜브들이 어디서 갈렸는지(없으면 무엇에 입을 모았는지) 근거와 함께. 어느 채널·출연자가 어느 쪽인지 1~2개 예로.\n2. 많이 언급된 종목 3개와 한 줄 평가(종목마다 한 줄).\n3. '채널별로 누가 뭐라 했는지는 여기 정리해 뒀다' 같은 한 줄과 링크 {link}",
    "sat": "1. 요일별로 유튜브 분위기가 어떻게 바뀌었는지(월~금 흐름).\n2. 이번 주 많이 나온 종목 3개와 한 줄 평가.\n3. '한 주 정리는 여기 있다' 같은 한 줄과 링크 {link}",
    "sun": "1. 다음 주 일정: '다음주_일정'과 '다음주_단서'에 있는 것만 요일과 함께 한 줄에 하나씩. 자료에 없는 일정과 날짜는 절대 쓰지 않는다.\n2. 유튜브들이 다음 주에 확인해야 한다고 꼽은 변수 2개, 주어를 분명히.\n3. '주말 영상 정리는 여기 있다' 같은 한 줄과 링크 {link}",
}


def threads2_schema():
    from pydantic import BaseModel

    class Cand(BaseModel):
        kind: str
        post: str
        big: str
        small: str

    class Out(BaseModel):
        candidates: list[Cand]
        replies: list[str]
        image_title: str
        pick: int
        pick_why: str
    return Out


T5 = {"강한긍정": 100, "약한긍정": 75, "중립": 50, "약한부정": 25, "강한부정": 0}
T3 = {"낙관": 75, "중립": 50, "비관": 25}


def yt_temp(vs):
    """유튜브 온도 (사이트와 같은 계산). 영상 5편 미만이면 None"""
    c = [T5[v["mood5"]] if v.get("mood5") in T5 else T3[v["mood"]] for v in vs if v.get("mood5") in T5 or v.get("mood") in T3]
    return round(sum(c) / len(c)) if len(c) >= 5 else None


def thread_numbers(videos, now):
    """스레드 초안의 숫자 재료: 유튜브 온도(지금·어제·최근 비교)와 평소보다 언급이 확 늘어난 종목"""
    out = {}
    t, tp, pd_, basis = temp_now(videos, now)
    if t is not None:
        pw = "어제" if pd_ == (now.date() - datetime.timedelta(days=1)).isoformat() else (f"{int(pd_[5:7])}월 {int(pd_[8:10])}일" if pd_ else "")
        out["유튜브_온도"] = {"지금": t, "비교_날짜": pw, "비교_온도": tp,
                          "설명": f"경제 유튜브 {basis} 영상의 낙관 정도(0~100도). 50보다 높으면 낙관이 더 많다. 비교는 '{pw}' 온도다."}
        allv = list(videos) + read_json(ARCHIVE, [])
        by = {}
        for v in allv:
            if v.get("date"):
                by.setdefault(v["date"], []).append(v)
        hist = sorted((d, yt_temp(vs)) for d, vs in by.items() if d < now.date().isoformat())
        hist = [(d, x) for d, x in hist if x is not None][-30:]
        hi = next((d for d, x in reversed(hist) if x >= t), None)
        lo = next((d for d, x in reversed(hist) if x <= t), None)
        if hist and hi is None:
            out["유튜브_온도"]["비교"] = f"최근 {len(hist)}일 중 가장 뜨겁다"
        elif hist and lo is None:
            out["유튜브_온도"]["비교"] = f"최근 {len(hist)}일 중 가장 차갑다"
    # 평소(지난 7일 하루 평균)보다 오늘 언급이 확 늘어난 종목
    today = now.date().isoformat()
    cnt = {}
    for v in videos:
        d = v.get("date") or ""
        for r in v.get("stocks") or []:
            if len(r) > 1 and r[1]:
                cnt.setdefault(r[1], {}).setdefault(d, set()).add(v.get("url"))
    surge = []
    for nm, dd in cnt.items():
        n0 = len(dd.get(today, ()))
        base = sum(len(dd.get((now.date() - datetime.timedelta(days=i)).isoformat(), ())) for i in range(1, 8)) / 7
        if n0 >= 3 and n0 >= 2.5 * max(base, 0.4):
            surge.append({"종목": nm, "오늘_언급_영상": n0, "지난7일_하루평균": round(base, 1)})
    if surge:
        out["갑자기_늘어난_종목"] = sorted(surge, key=lambda x: -x["오늘_언급_영상"])[:3]
    return out


def big_card(out_path, kicker, big, small, foot):
    """스레드용 1080x1350 그림: 숫자나 대비 하나를 아주 크게"""
    from PIL import Image, ImageDraw, ImageFont
    font = ROOT / "scripts" / "og-font.otf"
    if not font.exists() or not (big or "").strip():
        return None
    out_path.parent.mkdir(exist_ok=True)
    F = lambda s: ImageFont.truetype(str(font), s)
    W, H = 1080, 1350
    NAVY, CORAL, INK, SUB = "#253F86", "#E07A5F", "#14181f", "#5d6573"
    im = Image.new("RGB", (W, H), "#ffffff")
    dr = ImageDraw.Draw(im)
    dr.rectangle([0, 0, W, 14], fill=NAVY)
    x0 = 80
    logo = ROOT / "scripts" / "og-logo.png"
    if logo.exists():
        lg = Image.open(logo).convert("RGBA")
        lg = lg.resize((int(lg.width * 64 / lg.height), 64))
        im.paste(lg, (x0, 78), lg)
        dr.text((x0 + lg.width + 16, 86), "Market Raven", font=F(38), fill=INK)
    dr.text((x0, 210), kicker, font=F(44), fill=CORAL)

    def wrap(text, f, width, even=True):
        words, lines, cur = (text or "").split(" "), [], ""
        for w in words:
            t_ = (cur + " " + w).strip()
            if dr.textlength(t_, font=f) <= width or not cur:
                cur = t_
            else:
                lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        if len(lines) == 2 and not even:  # 큰 글씨: 'vs' 앞에서 끊을 수 있으면 거기서, 아니면 앞줄을 꽉 채운다 ('유튜브 온도 / 72도')
            k = next((i for i, w in enumerate(words) if w.lower() == "vs"), 0)
            if k and all(dr.textlength(" ".join(p_), font=f) <= width for p_ in (words[:k], words[k:])):
                lines = [" ".join(words[:k]), " ".join(words[k:])]
        elif len(lines) == 2:  # 설명: 두 줄이면 길이를 비슷하게 나눠서 마지막 낱말 하나만 떨어지지 않게
            ks = [k for k in range(1, len(words)) if words[k - 1][-1:] in ",." and
                  max(dr.textlength(" ".join(words[:k]), font=f), dr.textlength(" ".join(words[k:]), font=f)) <= width]  # 쉼표·마침표 뒤에서 먼저 끊는다
            best = min((max(dr.textlength(" ".join(words[:k]), font=f), dr.textlength(" ".join(words[k:]), font=f)), k)
                       for k in (ks or range(1, len(words))))
            if best[0] <= width:
                lines = [" ".join(words[:best[1]]), " ".join(words[best[1]:])]
        return lines
    # 큰 글씨: 두 줄 안에 들어가는 가장 큰 크기
    for size in (190, 170, 150, 132, 116, 100, 88):
        f = F(size)
        lines = wrap(big, f, W - x0 * 2, even=False)
        if len(lines) <= 2 and all(dr.textlength(l, font=f) <= W - x0 * 2 for l in lines):
            break
    # 큰 글씨는 날짜 줄과 가로줄 사이 한가운데에 놓는다 (글자 실제 높이 기준)
    top_, line_y = 210 + 56, 880
    lh = int(size * 1.18)
    bb = dr.textbbox((0, 0), "가9", font=f)
    block = lh * (len(lines) - 1) + (bb[3] - bb[1])
    y = top_ + (line_y - top_ - block) / 2 - bb[1]
    for ln in lines:
        xx = x0  # 낱말마다 그리고, 'vs'는 강조색으로
        for k, w in enumerate(ln.split(" ")):
            part = ("" if k == 0 else " ") + w
            dr.text((xx, y), part, font=f, fill=CORAL if w.lower() == "vs" else NAVY)
            xx += dr.textlength(part, font=f)
        y += lh
    dr.rectangle([x0, line_y, W - x0, line_y + 6], fill=CORAL)  # 큰 글씨와 설명을 나누는 가로줄
    yy = line_y + 50
    for ln in wrap(small, F(54), W - x0 * 2)[:3]:
        dr.text((x0, yy), ln, font=F(54), fill=INK)
        yy += 74
    dr.text((x0, H - 130), foot, font=F(36), fill=SUB)
    site = SITE_URL_.split("//")[-1]
    dr.text((W - x0 - dr.textlength(site, font=F(36)), H - 130), site, font=F(36), fill=SUB)
    dr.rectangle([0, H - 22, W, H], fill=NAVY)
    im.save(out_path, optimize=True)
    return out_path


def threads_schema():
    from pydantic import BaseModel

    class Post(BaseModel):
        post: str
        comment: str
        image_title: str  # 공유 이미지에 크게 들어갈 한 줄 (40자 이내)
        hooks: list[str]  # 다른 각도의 첫 줄 후보 2개
    return Post


def tg_ok():
    return bool(os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"))


def tg_photo(path, caption="", chat=None, html=False):
    """사진 파일을 텔레그램으로 보낸다 (multipart 업로드). chat을 안 주면 운영자에게 보낸다."""
    import urllib.request
    import uuid
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN", ""), chat or os.environ.get("TELEGRAM_CHAT_ID", "")
    bd = uuid.uuid4().hex
    parts = []
    for k, v in (("chat_id", chat), ("caption", caption[:1024])) + ((("parse_mode", "HTML"),) if html else ()):
        parts.append(f"--{bd}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
    parts.append(f"--{bd}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"image.png\"\r\nContent-Type: image/png\r\n\r\n".encode()
                 + Path(path).read_bytes() + f"\r\n--{bd}--\r\n".encode())
    req = urllib.request.Request(f"https://api.telegram.org/bot{tok}/sendPhoto", data=b"".join(parts),
                                 headers={"Content-Type": f"multipart/form-data; boundary={bd}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode()).get("ok")


NOTE_RE = re.compile(r"^\s*(주간|오늘|일간|어제)\s*[:：]\s*(.*)$", re.S)


def tg_notes(state):
    """운영자가 봇에 보낸 '주간: …' / '오늘: …' 메시지를 편집자 한마디로 저장한다.
    날짜는 메시지를 보낸 시각(한국 시간) 기준이다. 내용에 '삭제'만 쓰면 지운다."""
    if not tg_ok():
        return
    import urllib.request
    tok, me = os.environ["TELEGRAM_BOT_TOKEN"], str(os.environ["TELEGRAM_CHAT_ID"])
    off = int(state.get("tg_offset") or 0)
    try:
        with urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/getUpdates?offset={off + 1}&timeout=0&allowed_updates=%5B%22message%22%5D", timeout=20) as r:
            ups = json.loads(r.read().decode()).get("result") or []
    except Exception as ex:
        print(f"텔레그램 메시지 확인 실패: {str(ex)[:80]}")
        return
    if not ups:
        return
    notes, saved = load_notes(), []
    for u in ups:
        state["tg_offset"] = max(off, int(u.get("update_id") or 0))
        off = state["tg_offset"]
        m = u.get("message") or {}
        if str((m.get("chat") or {}).get("id")) != me:
            continue  # 운영자가 아닌 사람이 보낸 메시지는 무시한다
        # 출연자 소속 보정: '소속: 박세익 = 체슬리투자자문 전무' (지우려면 '= 삭제')
        r_ = re.match(r"^\s*소속\s*[:：]\s*([가-힣]{2,4})\s*[=＝]\s*(.+?)\s*$", m.get("text") or "")
        if r_:
            nm_, rl_ = r_.group(1), r_.group(2).strip()
            if rl_ in ("삭제", "지우기", "지워"):
                notes.pop("role:" + nm_, None)
                saved.append(f"{nm_}의 소속 보정을 지웠다. 제목에서 찾은 소속으로 돌아간다.")
            else:
                notes["role:" + nm_] = rl_[:30]
                saved.append(f"{nm_}의 소속을 '{rl_[:30]}'(으)로 저장했다. 다음 배포 때 출연자 페이지에 붙는다.")
            continue
        # 블로그 초안 다시 받기: '블로그: 2'(지난 초안의 다른 글감 번호) / '블로그: 삼성전자'(직접 정한 주제)
        r_ = re.match(r"^\s*블로그\s*[:：]\s*(.{1,30})\s*$", m.get("text") or "")
        if r_:
            sent_d = datetime.datetime.fromtimestamp(int(m.get("date") or 0), KST).date().isoformat()
            state["blog_req"] = {"q": r_.group(1).strip(), "date": sent_d}
            saved.append(f"블로그 초안을 '{r_.group(1).strip()}'(으)로 다시 만든다. 다음 자동 실행 때 보낸다.")
            continue
        # 잘 된 스레드 글 저장: '올림:' 다음에 실제로 올린 글 (다음 초안의 말투 예시가 된다, 최근 8개)
        r_ = re.match(r"^\s*올림\s*[:：]\s*(.+)$", m.get("text") or "", re.S)
        if r_:
            body_ = r_.group(1).strip()
            if body_ in ("삭제", "지우기", "지워"):
                state["threads_examples"] = (state.get("threads_examples") or [])[:-1]
                saved.append("마지막으로 저장한 스레드 예시를 지웠다.")
            elif len(body_) >= 30:
                sent_d = datetime.datetime.fromtimestamp(int(m.get("date") or 0), KST).date().isoformat()
                state["threads_examples"] = ((state.get("threads_examples") or []) + [{"date": sent_d, "text": body_[:1200]}])[-8:]
                saved.append(f"스레드 글을 말투 예시로 저장했다 (지금 {len(state['threads_examples'])}개, 초안에는 최근 3개를 쓴다).")
            continue
        g = NOTE_RE.match(m.get("text") or "")
        if not g:
            continue
        kind, text = g.group(1), g.group(2).strip()
        sent = datetime.datetime.fromtimestamp(int(m.get("date") or 0), KST).date()
        if kind == "주간":
            ws = week_start(sent.isoformat()).isoformat()
            done = sorted(w["week"] for w in load_weekly() if w.get("week", "") <= ws)
            key, label = "week:" + (ws if ws in done or not done else done[-1]), "주간 브리핑"
        else:
            day = sent - datetime.timedelta(days=1) if kind == "어제" else sent
            key, label = day.isoformat(), f"{day.month}월 {day.day}일 브리핑"
        if text in ("삭제", "지우기", "지워"):
            notes.pop(key, None)
            saved.append(f"{label}의 한마디를 지웠다.")
        elif text:
            notes[key] = text
            saved.append(f"{label}에 한마디를 저장했다. 다음 배포 때 사이트에 붙는다.")
    if saved:
        save_notes(notes)
        print("편집자 한마디: " + " / ".join(saved))
        try:
            tg_send("\n".join(saved))
        except Exception:
            pass


def tg_alert(state, key, text):
    """운영 알림. 같은 key는 한 번만 보낸다."""
    if not tg_ok():
        return
    al = state.setdefault("alerts", {})
    if al.get(key):
        return
    try:
        if tg_send("[Market Raven 알림]\n" + text):
            al[key] = True
            for k in sorted(al)[:-60]:
                al.pop(k, None)
    except Exception as e:
        print(f"알림 보내기 실패: {str(e)[:100]}")


def tg_send(text, chat=None, html=False):
    import urllib.request
    import urllib.parse
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN", ""), chat or os.environ.get("TELEGRAM_CHAT_ID", "")
    q = {"chat_id": chat, "text": text[:4000], "disable_web_page_preview": "false"}
    if html:
        q["parse_mode"] = "HTML"
    data = urllib.parse.urlencode(q).encode()
    with urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/sendMessage", data=data, timeout=20) as r:
        return json.loads(r.read().decode()).get("ok")


def week_card(out_path, rng, head, days, stocks, nvid, nch):
    """토요일 스레드용 세로 이미지(1080x1350): 요일별 유튜브 영상 분위기 막대 + 많이 나온 종목."""
    from pathlib import Path as P_
    from PIL import Image, ImageDraw, ImageFont
    font, logo = ROOT / "scripts" / "og-font.otf", ROOT / "scripts" / "og-logo.png"
    F = lambda n: ImageFont.truetype(str(font), n)
    W, H, x0 = 1080, 1350, 64
    im = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(im)

    def fit(t, f, w):  # 한 줄에 안 들어가면 말줄임
        t = t or ""
        if d.textlength(t, font=f) <= w:
            return t
        while t and d.textlength(t + "…", font=f) > w:
            t = t[:-1]
        return t + "…"

    def wrap(t, f, w):
        L, c = [], ""
        for ch in t or "":
            if d.textlength(c + ch, font=f) > w and c:
                L.append(c)
                c = ""
            c += ch
        return L + [c] if c else L
    if logo.exists():
        lg = Image.open(logo).convert("RGBA")
        lg = lg.resize((int(lg.width * 56 / lg.height), 56))
        im.paste(lg, (x0, 56), lg)
        d.text((x0 + lg.width + 14, 62), "Market Raven", font=F(34), fill="#14181f")
    pill, pf = f"경제 유튜브 {nvid}편 종합", F(28)
    pw = d.textlength(pill, font=pf)
    d.rounded_rectangle([W - x0 - pw - 40, 58, W - x0, 108], radius=25, fill="#14181f")
    d.text((W - x0 - pw - 20, 64), pill, font=pf, fill="white")
    d.text((x0, 160), f"{rng} 이번 주 시장 결산", font=F(36), fill="#e5383b")
    y = 214
    for size in (54, 48, 42):
        L = wrap(head, F(size), W - 2 * x0)
        if len(L) <= 2:
            break
    if len(L) > 2:
        L = [L[0], fit("".join(L[1:]), F(size), W - 2 * x0)]
    for ln in L:
        d.text((x0, y), ln, font=F(size), fill="#14181f")
        y += int(size * 1.3)
    y += 26
    d.text((x0, y), "요일별 유튜브 영상 분위기", font=F(32), fill="#14181f")
    d.text((x0, y + 44), "그날 올라온 경제 유튜브 영상들이 시장을 어떻게 봤는지", font=F(24), fill="#6b7280")
    y += 94
    bx, bw = x0 + 70, W - 2 * x0 - 70 - 90
    step = 96
    for yo, p_, n_, g_, pt in days[:5]:
        t = max(p_ + n_ + g_, 1)
        d.text((x0, y + 2), yo, font=F(32), fill="#14181f")
        cx = bx
        for v, c in ((p_, "#16a34a"), (n_, "#cbd2dc"), (g_, "#e5383b")):
            w = round(bw * v / t)
            if w:
                d.rectangle([cx, y + 6, min(cx + w, bx + bw), y + 34], fill=c)
                cx += w
        d.text((bx + bw + 14, y + 4), f"{p_ + n_ + g_}편", font=F(26), fill="#6b7280")
        if pt:
            d.text((bx, y + 44), fit(pt, F(27), W - x0 - bx), font=F(27), fill="#374151")
        y += step
    lx = bx
    for lab, c in (("긍정", "#16a34a"), ("중립", "#cbd2dc"), ("부정", "#e5383b")):
        d.rectangle([lx, y, lx + 20, y + 20], fill=c)
        d.text((lx + 28, y - 6), lab, font=F(24), fill="#6b7280")
        lx += 120
    y += 44
    d.line([x0, y, W - x0, y], fill="#e5e7eb", width=2)
    y += 30
    if stocks:
        d.text((x0, y), "유튜브 영상에서 많이 나온 종목", font=F(32), fill="#14181f")
        y += 58
        cw = (W - 2 * x0) // 2
        for i, (nm, cnt) in enumerate(stocks[:6]):
            cx_, cy = x0 + (i % 2) * cw, y + (i // 2) * 58
            d.text((cx_, cy), str(i + 1), font=F(32), fill="#e5383b")
            tw = d.textlength(f"{cnt}편", font=F(26))
            d.text((cx_ + 40, cy), fit(nm, F(32), cw - 90 - tw), font=F(32), fill="#14181f")
            d.text((cx_ + cw - 36 - tw, cy + 4), f"{cnt}편", font=F(26), fill="#6b7280")
    d.text((x0, H - 74), f"경제 유튜브 {nch}개 채널 영상을 요약해 모았다 · marketraven.kr", font=F(26), fill="#9aa3af")
    out_path = P_(out_path)
    out_path.parent.mkdir(exist_ok=True)
    im.save(out_path)
    return out_path


def fresh_brief_before_post(state, videos):
    """스레드 초안·채널 글을 보낼 차례면, 오늘 브리핑에 아직 안 들어간 영상이 있을 때 브리핑부터 다시 만든다.
    (브리핑은 새 영상이 3편 늘어야 다시 만들어서, 초안과 홈의 영상 수가 어긋날 수 있었다)"""
    now = datetime.datetime.now(KST)
    today, wd, h = now.date().isoformat(), now.weekday(), now.hour
    slot = "am" if wd < 5 and 11 <= h < 14 else "pm" if wd < 5 and 19 <= h < 23 else ""
    key = f"{today}-{slot}"
    if not slot or (state.get("threads", {}).get(key) and state.get("channel", {}).get(key)):
        return
    vids = [v for v in videos if v.get("date") == today]
    b = next((x for x in load_briefs() if x.get("date") == today), None)
    if len(vids) < cfg("BRIEF_MIN_VIDEOS", 3) or (b and b.get("count", 0) >= len(vids)):
        return
    print(f"보내기 전에 오늘 브리핑을 새로 만든다 (영상 {b.get('count', 0) if b else 0}편 -> {len(vids)}편)")
    try:
        put_brief(build_brief(today, vids))
    except Exception as e:
        print(f"  브리핑 실패, 있는 브리핑으로 보낸다: {str(e)[:150]}")


def wrap_post(t, width=32):
    """AI가 줄을 안 끊고 길게 쓴 경우의 안전장치: 공백 포함 width자를 넘는 줄을 자연스러운 자리('~고 ', '~는데 ', ', ' 등)에서 나눈다."""
    out = []
    for ln in (t or "").strip().split("\n"):
        ln = ln.rstrip()
        while len(ln) > width + 6:
            cut = -1
            for m in re.finditer(r"(?:고|는데|지만|라서|해서|니까|면서|으니|라|며|서|,)\s", ln):
                if 12 <= m.end() <= width + 4:
                    cut = m.end()
            if cut < 0:
                sp = [m.start() for m in re.finditer(r"\s", ln) if 12 <= m.start() <= width + 2]
                cut = sp[-1] + 1 if sp else -1
            if cut < 0:
                break
            out.append(ln[:cut].rstrip())
            ln = ln[cut:].lstrip()
        out.append(ln)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def threads_draft(state, videos, force=""):
    if not tg_ok():
        return
    now = datetime.datetime.now(KST)
    today, wd, h = now.date().isoformat(), now.weekday(), now.hour
    slot = force or ("pre" if pre_window(now) else "am" if wd < 5 and 11 <= h < 14 else "pm" if wd < 5 and 19 <= h < 23 else
                     "sat" if wd == 5 and 18 <= h < 23 else "sun" if wd == 6 and 18 <= h < 23 else "")
    if not slot:
        print(f"스레드 초안: 지금({h}시)은 보낼 시간대가 아니다")
        return
    sent = state.setdefault("threads", {})
    key = f"{today}-{slot}"
    if sent.get(key) and not force:
        print(f"스레드 초안: 이 시간대({slot}) 초안은 이미 보냈다")
        return
    if slot in ("am", "pm"):  # 오전·저녁은 완성 글 대신 '오늘의 재료'
        try:
            if thread_materials(state, slot, now, videos):
                sent[key] = True
                print(f"스레드 재료를 보냈다 ({slot})")
        except Exception as e:
            print(f"스레드 재료 만들기 실패: {str(e)[:120]}")
        return
    print(f"스레드 초안 만드는 중 ({slot})")
    vids = lambda days: [v for v in videos if (v.get("date") or "") >= (now.date() - datetime.timedelta(days=days)).isoformat()]
    slim = lambda vs: [{"채널": v.get("channel") + (f"({', '.join(guest_names(v)[:2])})" if guest_names(v) else ""), "제목": v.get("title"),
                        "결론": v.get("conclusion"), "분위기": v.get("mood"),
                        "종목": [f"{r[1]}: {r[2]}" for r in (v.get("stocks") or [])[:4] if len(r) > 2]} for v in vs[:14]]
    briefs = {b["date"]: b for b in load_briefs()}
    card = None
    if slot == "pre":  # 출근길: 밤사이 미국장(뉴스 채널) + 어제 유튜브 시각 + 오늘 일정
        since = (now - datetime.timedelta(hours=16)).strftime("%Y-%m-%dT%H:%M")
        news = overnight_news(now)
        yb = next((b for d, b in sorted(briefs.items(), reverse=True) if d < today), None)
        if not news and not yb:
            print("스레드 초안(아침): 밤사이 뉴스도 어제 브리핑도 없어서 건너뛴다")
            return
        goal, link = ("", f"{SITE_URL_}/brief/{yb['date']}/" if yb else SITE_URL_ + "/")
        overnight = [v for v in videos if (v.get("ts") or "") >= since]  # 밤사이 올라온 의견 영상 (미국장 채널 등)
        data = {"밤사이_미국장_뉴스": [{"제목": x.get("title"), "결론": x.get("conclusion"),
                                  "내용": [it[1] for pt in (x.get("parts") or []) for it in (pt.get("items") or []) if len(it) > 1][:10]} for x in news[:3]],
                "밤사이_올라온_의견_영상": slim(overnight),
                "어제_브리핑": {k: (yb or {}).get(k) for k in ("headline", "agreements", "disagreements", "count")},
                "오늘_일정": [c for c in week_calendar(week_start(today)) if c.get("날짜", "").startswith(f"{now.month}월 {now.day}일")]}
        data["영상수"] = len(overnight) + len(news)
    elif slot == "am":
        src = [v for v in videos if v.get("date") == today]
        if len(src) < 2:
            print("스레드 초안: 오늘 오전 영상이 아직 적어서 이번엔 건너뛴다")
            return
        goal, link, data = (f"오늘 오전까지 올라온 경제 유튜브 {len(src)}편이 오늘 장을 어떻게 봤는지 전한다.",
                            f"{SITE_URL_}/brief/{today}/" if today in briefs else SITE_URL_ + "/", slim(src))
    elif slot == "pm":
        b = briefs.get(today)
        if not b:
            print("스레드 초안: 오늘 브리핑이 아직 없어서 이번엔 건너뛴다")
            return
        goal, link = (f"오늘 장 마감 후, 경제 유튜브 {b.get('count')}편을 종합한 오늘의 시장 브리핑을 전한다.", f"{SITE_URL_}/brief/{today}/")
        data = {k: b.get(k) for k in ("headline", "keypoints", "agreements", "disagreements", "count")}
        data["stocks"] = [{"name": s.get("name"), "count": s.get("count"), "tone": s.get("tone")} for s in (b.get("stocks") or [])[:5]]
    elif slot == "sat":
        ws = week_start(today).isoformat()
        w = next((x for x in load_weekly() if x.get("week") == ws), None)
        if w:
            goal, link = ("", f"{SITE_URL_}/week/{ws}/")
            YO = "월화수목금토일"
            yo = lambda d: YO[datetime.date.fromisoformat(d).weekday()] + "요일"
            moods = {}
            for v in videos:
                d = v.get("date") or ""
                if ws <= d <= today and v.get("mood"):
                    m = moods.setdefault(d, {"긍정": 0, "중립": 0, "부정": 0})
                    k = {"낙관": "긍정", "중립": "중립", "비관": "부정"}.get(v["mood"])
                    if k:
                        m[k] += 1
            prev = max((d for d in briefs if d < today), default="")
            data = {
                "영상수": w.get("videos"),
                "한줄요약": w.get("headline"),
                "핵심": w.get("keypoints"),
                "요일별_흐름": [{"요일": yo(f["date"]), "내용": f["point"]} for f in w.get("flow") or []],
                "요일별_분위기": [{"요일": yo(d), **moods[d]} for d in sorted(moods)],
                "반복된_주제": [{"주제": r["title"], "내용": r["summary"], "나온_날수": len(r.get("dates") or []),
                              "요일": [yo(d) for d in r.get("dates") or []]} for r in w.get("recurring") or []],
                "엇갈린_쟁점": [d["topic"] for x in sorted(briefs) if x >= ws for d in (briefs[x].get("disagreements") or [])[:1]],
                "많이_나온_종목": [{"종목": s_.get("name"), "영상수": s_.get("videos"), "한줄": s_.get("note")} for s_ in (w.get("stocks") or [])[:5]],
                "어제_올린_글_주제": (briefs.get(prev) or {}).get("headline", ""),
            }
            fp = {f["date"]: f["point"] for f in w.get("flow") or []}
            moods = {dd: m for dd, m in moods.items() if datetime.date.fromisoformat(dd).weekday() < 5}  # 이미지는 평일(월~금)만
            wd_end = max(moods) if moods else today
            card = {"rng": f"{int(ws[5:7])}.{int(ws[8:10])}~{int(wd_end[5:7])}.{int(wd_end[8:10])}",
                    "days": [(YO[datetime.date.fromisoformat(dd).weekday()], m["긍정"], m["중립"], m["부정"], fix_names(fp.get(dd, ""))[0])
                             for dd, m in sorted(moods.items()) if sum(m.values())],
                    "stocks": [(fix_names(s_.get("name"))[0], s_.get("videos")) for s_ in (w.get("stocks") or [])[:6]],
                    "nvid": w.get("videos") or sum(sum(m.values()) for m in moods.values()),
                    "nch": len({v.get("channel") for v in videos if ws <= (v.get("date") or "") <= today})}
        else:
            days = sorted(d for d in briefs if d >= ws)
            if not days:
                print("스레드 초안: 이번 주 브리핑이 없어서 건너뛴다")
                return
            goal, link = ("이번 주 경제 유튜브들이 반복해서 말한 주제를 한 주 결산으로 전한다.", f"{SITE_URL_}/brief/")
            data = [{k: briefs[d].get(k) for k in ("date", "headline", "keypoints")} for d in days]
    else:
        src = vids(1)
        if len(src) < 2:
            print("스레드 초안: 주말 영상이 적어서 건너뛴다")
            return
        # 주말 영상 요약에서 '다음 주'와 관련된 문장만 골라 넘긴다 (지난주 얘기를 되풀이하지 않게)
        CUE = re.compile(r"다음\s?주|이번\s?주|예정|발표|회의|FOMC|CPI|PCE|고용|실적|만기|금통위|연준|파월|의장|지표|일정|변수|지켜|확인|관건|분수령|이벤트|선거|정상회담|상장|IPO")
        clues = []
        for v in src[:20]:
            ss = [it[1] for pt in (v.get("parts") or []) for it in (pt.get("items") or []) if len(it) > 1 and CUE.search(it[1] or "")]
            if ss or CUE.search(v.get("conclusion") or ""):
                clues.append({"결론": v.get("conclusion"), "다음주_관련": ss[:4]})
        if not clues:
            clues = [{"결론": v.get("conclusion"), "다음주_관련": []} for v in src[:12]]
        sat_w = next((x for x in load_weekly() if x.get("week") == week_start(today).isoformat()), None)
        fri = max((d for d in briefs if d < today and datetime.date.fromisoformat(d).weekday() == 4), default="")
        nmon = now.date() + datetime.timedelta(days=7 - now.weekday())
        data = {"영상수": len(src), "다음주_일정": week_calendar(nmon), "다음주_단서": clues,
                "이미_올린_글_주제": [x for x in ((briefs.get(fri) or {}).get("headline"), (sat_w or {}).get("headline")) if x]}
        link = f"{SITE_URL_}/brief/{today}/" if today in briefs else SITE_URL_ + "/"
        goal = ""
    if slot in ("pre", "sat", "sun"):  # 12월 6일: 이 시간대도 완성 글 대신 '오늘의 재료' (글은 운영자의 한 줄로)
        try:
            if slot_materials(state, slot, now, videos, briefs, data, link, card):
                sent[key] = True
                print(f"스레드 재료를 보냈다 ({slot})")
        except Exception as e:
            print(f"스레드 재료 만들기 실패: {str(e)[:120]}")
        return
    new_style = slot in ("am", "pm")  # 오전·저녁은 틀 없이 '말할 거리 하나'로 쓰는 새 방식
    rich = []
    if new_style:
        data, rich = thread_material(slot, today, videos, briefs)
    elif isinstance(data, dict):  # 유튜브 온도와 갑자기 늘어난 종목 (숫자 재료)
        data.update(thread_numbers(videos, now))
    else:
        data = {"자료": data, **thread_numbers(videos, now)}
    recent_end = state.get("threads_endings") or []
    recent_hook = state.get("threads_hooks") or []
    data["최근_마무리"], data["최근_첫줄"] = recent_end, recent_hook
    data = id_to_names(data, videos)  # 영상 번호(예: DYC5VYq1oQ8)를 '채널(출연자)'로 바꿔서 넘긴다
    try:
        exs = [x.get("text") for x in (state.get("threads_examples") or []) if x.get("text")][-3:] or [THREADS_DEFAULT_EXAMPLE]
        if new_style:
            tpl = THREADS3_PROMPT.replace("{guide}", THREADS3_GUIDE[slot]).replace("{examples}", "\n\n---\n\n".join(exs))
        else:
            tpl = (THREADS2_PROMPT.replace("{guide}", THREADS2_GUIDE[slot] + ("\n" + goal if goal else "")).replace("{replies}", THREADS2_REPLIES[slot])
                   .replace("{examples}", "\n\n---\n\n".join(exs)))
        out = call_json(tpl.replace("{link}", link) + json.dumps(data, ensure_ascii=False),
                        threads2_schema, "THREADS_MODELS", "gemini-3.6-flash,gemini-3.5-flash,gemini-4-hydrogen,gemini-3.7-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite", 120)
    except Exception as e:
        print(f"스레드 초안 만들기 실패: {str(e)[:120]}")
        return
    out, _ = fix_names(out)
    cands = [c for c in (out.get("candidates") or []) if (c.get("post") or "").strip()][:3]
    if not cands:
        print("스레드 초안: 후보가 비어서 건너뛴다")
        return
    for c in cands:
        c["post"] = wrap_post(c["post"])
    lines_ = lambda t: [x.strip() for x in (t or "").strip().split("\n") if x.strip()]
    state["threads_endings"] = (recent_end + [lines_(c["post"])[-1] for c in cands])[-6:]
    state["threads_hooks"] = (recent_hook + [lines_(c["post"])[0] for c in cands])[-9:]
    label = {"pre": "평일 아침", "am": "평일 오전", "pm": "평일 저녁", "sat": "토요일", "sun": "일요일"}[slot]
    d_ = now.date()
    kick = {"pre": f"{d_.month}.{d_.day:02d} ({'월화수목금토일'[d_.weekday()]}) 장 시작 전", "am": f"{d_.month}.{d_.day:02d} ({'월화수목금토일'[d_.weekday()]}) 오전 유튜브", "pm": f"{d_.month}.{d_.day:02d} ({'월화수목금토일'[d_.weekday()]}) 유튜브 브리핑",
            "sat": "이번 주 유튜브 결산", "sun": "다음 주 관전 포인트"}[slot]
    n_ = data.get("영상수") or (briefs.get(today) or {}).get("count") or len([v for v in videos if v.get("date") == today]) or ""
    # 1) 바로 올릴 세트: 추천 후보 본문 + 쓸 그림 안내 (그대로 복사해서 올리면 된다)
    # 2) 답글  3) 다른 후보와 오늘의 발견 (마음에 안 들 때 고르는 용)
    pk = out.get("pick") if isinstance(out.get("pick"), int) and 1 <= out.get("pick") <= len(cands) else 1
    best = cands[pk - 1]
    photo_hint = {"pre": "'밤사이 미국장과 오늘 볼 것' 그림", "am": "필요할 때만 (오늘 차트를 직접 찍어 붙이는 게 제일 좋다)", "pm": "필요할 때만 (오늘 차트를 직접 찍어 붙이는 게 제일 좋다)",
                  "sat": "'한 주 분위기' 그림", "sun": "'다음 주 일정' 그림"}[slot]
    msg = (f"✅ 바로 올릴 세트 · {label} · {today}\n(본문 복사 → 사진: {photo_hint} → 아래 답글 순서대로)\n\n{best['post'].strip()}")
    reps = [r.strip() for r in (out.get("replies") or []) if (r or "").strip()][:3]
    rmsg = f"[답글 · {label}]" + "".join(f"\n\n── 답글 {i} ──\n{r}" for i, r in enumerate(reps, 1)) if reps else ""
    alt = f"[마음에 안 들면 · {label}]\n추천 이유: {(out.get('pick_why') or '').strip()}"
    for i, c in enumerate(cands, 1):
        if i != pk:
            alt += f"\n\n━━ 다른 후보 {i} · {c.get('kind') or ''} ━━\n{c['post'].strip()}"
    if rich:
        alt += "\n\n📌 오늘 논리가 분명했던 영상 (직접 쓸 때 참고)" + "".join(f"\n• {_vlabel(v)} — {v.get('title')}" for v in rich[:5])
    alt += "\n\n잘 된 글은 올린 뒤 봇에 '올림:' 다음 줄에 실제로 올린 글을 붙여 보내면 다음 초안부터 말투 예시로 쓴다."
    imgs = []
    for i, c in enumerate(cands, 1):
        if new_style or not (c.get("big") or "").strip():
            continue  # 새 방식은 큰 글씨 그림을 만들지 않는다 (그림은 내용일 때만)
        try:
            p_ = big_card(ROOT / "og" / f"tg-{slot}-{i}.png", kick, fix_names(c.get("big") or "")[0], fix_names(c.get("small") or "")[0],
                          f"경제 유튜브 {n_}편 종합" if n_ else "경제 유튜브 종합")
            if p_:
                imgs.append((p_, f"후보 {i} 그림"))
        except Exception as e:
            print(f"후보 {i} 그림 만들기 실패: {str(e)[:100]}")
    try:  # 정보 그림 (큰 글씨 그림 다음에 보낸다)
        imgs += info_cards(slot, now, videos, briefs)
    except Exception as e:
        print(f"정보 그림 만들기 실패: {str(e)[:120]}")
    if card:
        try:
            imgs.append((week_card(ROOT / "og" / "tg-week.png", card["rng"], fix_names(out.get("image_title") or "")[0],
                                   card["days"], card["stocks"], card["nvid"], card["nch"]), "한 주 분위기 그림 (답글이나 본문에 같이 써도 된다)"))
        except Exception as e:
            print(f"주간 이미지 만들기 실패: {str(e)[:100]}")
    try:
        ok = tg_send(msg)
        if rmsg:
            tg_send(rmsg)
        tg_send(alt)
        for p_, cap in imgs:
            try:
                if p_ and p_.exists():
                    tg_photo(p_, cap)
            except Exception as e:
                print(f"그림 보내기 실패: {str(e)[:120]}")
        if ok:
            sent[key] = True
            for k in sorted(sent)[:-40]:
                sent.pop(k, None)
            print(f"스레드 초안을 텔레그램으로 보냈다 ({label}, 후보 {len(cands)}개)")
    except Exception as e:
        print(f"텔레그램 보내기 실패: {str(e)[:120]}")


# ---------- 오늘의 발견: 영상 수십 편을 다 봐야만 보이는 것 (킥 후보) ----------
# 모든 숫자는 코드가 데이터에서 센다. AI는 이 중에서 고르고 말로 옮기기만 한다.
FEAR_RE = re.compile(r"폭락|위기|공포|경고|붕괴|패닉|급락|추락|최악|버블|거품|박살|대참사|무너|끝났|비상")
HOPE_RE = re.compile(r"폭등|급등|기회|대박|역대급|상승 시작|바닥 찍|랠리|불장|줍줍")
PRO_RE = re.compile(r"증권|투자|자산운용|운용|리서치|은행|캐피탈|파트너스|자문")
MSC = {"강한긍정": 100, "약한긍정": 75, "중립": 50, "약한부정": 25, "강한부정": 0}
MS3 = {"낙관": 75, "중립": 50, "비관": 25}


def _sc(v):
    return MSC.get(v.get("mood5"), MS3.get(v.get("mood")))


def _avg(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _side(s):
    return None if s is None else "긍정" if s >= 62.5 else "부정" if s <= 37.5 else "중립"


def discoveries(day, videos, brief=None, limit=10):
    """day 하루의 '발견 후보' 목록. 각 항목: {kind, text, score, refs}. score가 클수록 센 킥."""
    allv = [v for v in videos if not v.get("news") and v.get("date")]
    today = [v for v in allv if v["date"] == day]
    if len(today) < 4:
        return []
    d0 = datetime.date.fromisoformat(day)
    prior = [v for v in allv if (d0 - datetime.timedelta(days=7)).isoformat() <= v["date"] < day]
    prior14 = [v for v in allv if (d0 - datetime.timedelta(days=14)).isoformat() <= v["date"] < day]
    n = len(today)
    vid = lambda v: video_id(v.get("url") or "")
    name = lambda v: (v.get("channel") or "") + (f"({', '.join(guest_names(v)[:1])})" if guest_names(v) else "")
    out = []

    def add(kind, text, score, refs=()):
        out.append({"kind": kind, "text": text, "score": round(score), "refs": [vid(v) for v in refs][:6]})

    # 1) 유튜브 온도: 최근 2주 중 최고·최저, 하루 사이 큰 변화
    temps = {}
    for v in allv:
        if (d0 - datetime.timedelta(days=14)).isoformat() <= v["date"] <= day:
            temps.setdefault(v["date"], []).append(v)
    tt = {d: yt_temp(vs) for d, vs in temps.items()}
    tt = {d: t for d, t in tt.items() if t is not None}
    t = tt.get(day)
    if t is not None:
        past = [x for d, x in tt.items() if d < day]
        prev_d = max((d for d in tt if d < day), default=None)
        if len(past) >= 5 and t > max(past):
            add("온도", f"유튜브 온도 {t}도, 최근 {len(past) + 1}일 중 가장 높다 (그전 최고 {max(past)}도)", 82)
        elif len(past) >= 5 and t < min(past):
            add("온도", f"유튜브 온도 {t}도, 최근 {len(past) + 1}일 중 가장 낮다 (그전 최저 {min(past)}도)", 82)
        if prev_d and abs(t - tt[prev_d]) >= 10:
            add("온도", f"유튜브 온도가 하루 만에 {tt[prev_d]}도 → {t}도로 {abs(t - tt[prev_d])}도 {'올랐다' if t > tt[prev_d] else '내렸다'}", 70 + min(20, abs(t - tt[prev_d])))

    # 2) 혼자 다른 말: 대부분 한쪽인데 한두 편만 반대
    sides = {"긍정": [], "부정": [], "중립": []}
    for v in today:
        s = _side(_sc(v))
        if s:
            sides[s].append(v)
    for maj, mino in (("긍정", "부정"), ("부정", "긍정")):
        a, b = sides[maj], sides[mino]
        if len(a) >= 6 and 1 <= len(b) <= 2 and len(a) / n >= 0.6:
            add("혼자 반대", f"{n}편 중 {len(a)}편이 {maj}적인데, {mino}적으로 본 건 {' · '.join(name(v) for v in b)} {len(b)}편뿐 "
                f"(결론: {b[0].get('conclusion', '')[:60]})", 88, b)
        if len(a) >= 5 and not b and len(a) / n >= 0.55:
            add("한쪽 쏠림", f"{n}편 중 {mino}적으로 본 영상은 한 편도 없다 ({maj} {len(a)}편, 중립 {len(sides['중립'])}편)", 72)

    # 3) 입장이 바뀐 사람: 지난 2주 평균과 오늘이 반대쪽
    seen = set()
    for v in today:
        for p in guest_names(v):
            if p in seen:
                continue
            seen.add(p)
            mine = [x for x in today if p in guest_names(x) and person_view(x, p)]
            old = [x for x in prior14 if p in guest_names(x) and person_view(x, p)]
            a, b = _avg(person_view(x, p)[1] for x in old), _avg(person_view(x, p)[1] for x in mine)
            if len(old) >= 2 and a is not None and b is not None and _side(a) != _side(b) and abs(a - b) >= 30 and "중립" not in (_side(a), _side(b)):
                add("입장 변화", f"{p}: 지난 2주 출연 {len(old)}편은 {_side(a)}적이었는데 오늘은 {_side(b)}적으로 봤다 (오늘 의견: {(person_view(mine[0], p)[0] or '')[:60]})", 90, mine)

    # 4) 채널 분위기 변화: 지난 7일 평균과 오늘 차이
    chs = {}
    for v in today:
        chs.setdefault(v.get("channel"), []).append(v)
    for ch, vs in chs.items():
        old = [x for x in prior if x.get("channel") == ch]
        a, b = _avg(_sc(x) for x in old), _avg(_sc(x) for x in vs)
        if len(vs) >= 2 and len(old) >= 3 and a is not None and b is not None and abs(a - b) >= 25:
            pos_ = sum(1 for x in vs if _side(_sc(x)) == "긍정")
            add("채널 변화", f"{ch}: 평소보다 분위기가 확 {'밝아졌다' if b > a else '어두워졌다'} (오늘 {len(vs)}편 중 긍정 {pos_}편)", 62 + min(18, abs(a - b) / 2), vs)
    # 가장 낙관적인 채널 vs 가장 비관적인 채널
    cav = sorted(((round(_avg(_sc(x) for x in vs)), ch, vs) for ch, vs in chs.items() if len(vs) >= 2 and _avg(_sc(x) for x in vs) is not None), key=lambda x: x[0])
    if len(cav) >= 3 and cav[-1][0] - cav[0][0] >= 40:
        add("채널 온도차", f"오늘 가장 밝게 본 채널은 {cav[-1][1]}, 가장 어둡게 본 채널은 {cav[0][1]}", 66, cav[-1][2][:1] + cav[0][2][:1])

    # 5) 증권사·운용사 사람 vs 그 밖의 출연자
    pro = [v for v in today if PRO_RE.search(v.get("title") or "") and guest_names(v)]
    rest = [v for v in today if v not in pro]
    a, b = _avg(_sc(v) for v in pro), _avg(_sc(v) for v in rest)
    if len(pro) >= 3 and len(rest) >= 3 and a is not None and b is not None and abs(a - b) >= 15:
        pp_ = sum(1 for x in pro if _side(_sc(x)) == "긍정")
        rp_ = sum(1 for x in rest if _side(_sc(x)) == "긍정")
        add("업계 vs 유튜버", f"증권사·운용사 사람들이 다른 출연자보다 더 {'낙관적이었다' if a > b else '신중했다'} (업계 {len(pro)}편 중 긍정 {pp_}편, 나머지 {len(rest)}편 중 긍정 {rp_}편)", 74 + min(14, abs(a - b) / 2), pro[:2])

    # 6) 제목과 내용이 다르다: 제목은 공포인데 내용은 긍정 (또는 그 반대)
    fear = [v for v in today if FEAR_RE.search(v.get("title") or "")]
    fear_pos = [v for v in fear if _side(_sc(v)) == "긍정"]
    if len(fear) >= 3 and len(fear_pos) >= 2:
        add("제목 vs 내용", f"제목에 '폭락·위기·경고' 같은 말이 들어간 영상 {len(fear)}편 중 {len(fear_pos)}편은 정작 결론이 긍정적이다", 84, fear_pos)
    hope = [v for v in today if HOPE_RE.search(v.get("title") or "")]
    hope_neg = [v for v in hope if _side(_sc(v)) == "부정"]
    if len(hope) >= 3 and len(hope_neg) >= 2:
        add("제목 vs 내용", f"제목에 '기회·급등' 같은 말이 들어간 영상 {len(hope)}편 중 {len(hope_neg)}편은 결론이 오히려 신중하다", 80, hope_neg)

    # 7) 종목: 갑자기 튄 종목, 처음 나온 종목, 의견이 정확히 갈린 종목, 다들 같은 쪽인 종목
    def sk(vs):
        c = {}
        for v in vs:
            for r in v.get("stocks") or []:
                if len(r) > 1:
                    c.setdefault(r[1], {})[vid(v)] = r[3] if len(r) > 3 else ""
        return c
    st, sp = sk(today), sk(prior)
    for s_, m in sorted(st.items(), key=lambda x: -len(x[1])):
        k = len(m)
        old = len(sp.get(s_, {})) / 7
        if k >= 4 and (old == 0 or k / max(old, 0.01) >= 3):
            add("종목 급증", (f"{s_} 얘기가 갑자기 쏟아졌다: 지난주엔 아예 안 나오다 오늘 {k}편" if old == 0
                             else f"{s_} 얘기가 평소의 {round(k / old)}배: 평소 하루 {old:.0f}~{old:.0f}편꼴에서 오늘 {k}편".replace(f"{old:.0f}~{old:.0f}", f"{max(1, round(old))}")), 76 + min(12, k))
        tones = list(m.values())
        g, b_ = tones.count("긍정"), tones.count("부정")
        if g + b_ >= 4 and min(g, b_) >= 2 and min(g, b_) / (g + b_) >= 0.35:
            add("종목 갈림", f"{s_}: 오늘 긍정 {g}편 vs 부정 {b_}편으로 갈렸다", 70 + min(10, g + b_))
        elif k >= 5 and (g == k or b_ == k):
            add("종목 쏠림", f"{s_}: 오늘 언급한 {k}편이 전부 {'긍정' if g == k else '부정'}이다", 68)

    # 8) 키워드(태그) 급증
    tg, tp = {}, {}
    for v in today:
        for x in v.get("tags") or []:
            tg[x] = tg.get(x, 0) + 1
    for v in prior:
        for x in v.get("tags") or []:
            tp[x] = tp.get(x, 0) + 1
    for x, k in sorted(tg.items(), key=lambda y: -y[1])[:8]:
        old = tp.get(x, 0) / 7
        if k >= 4 and (old == 0 or k / max(old, 0.01) >= 3):
            add("키워드 급증", (f"'{x}' 얘기가 갑자기 쏟아졌다: 지난주엔 없다가 오늘 {k}편" if old == 0
                               else f"'{x}' 얘기가 평소의 {round(k / old)}배: 평소 하루 {max(1, round(old))}편꼴에서 오늘 {k}편"), 64 + min(12, k))

    # 9) 바쁜 출연자: 하루에 여러 채널
    cnt = {}
    for v in today:
        for p in guest_names(v):
            cnt.setdefault(p, []).append(v)
    for p, vs in cnt.items():
        if len({v.get("channel") for v in vs}) >= 3:
            add("바쁜 출연자", f"{p}가 오늘 {len({v.get('channel') for v in vs})}개 채널에 나왔다", 55, vs)

    # 10) 오전 vs 오후: 하루 안에서 분위기가 바뀜
    am = [v for v in today if (v.get("ts") or "")[11:13] and (v.get("ts") or "")[11:13] < "13"]
    pm = [v for v in today if (v.get("ts") or "")[11:13] >= "15"]
    a, b = yt_temp(am) if len(am) >= 5 else None, yt_temp(pm) if len(pm) >= 5 else None
    if a is not None and b is not None and abs(a - b) >= 12:
        add("하루 안 변화", f"오전 영상 {len(am)}편은 {a}도, 장 마감 후 {len(pm)}편은 {b}도 — 하루 사이 분위기가 {'밝아졌다' if b > a else '식었다'}", 72)

    # 11) 다들 같은 말 (공통 의견이 영상 절반 가까이)
    if brief:
        for ag in brief.get("agreements") or []:
            r = len(set(ag.get("refs") or []))
            if r >= max(4, n * 0.3):
                add("다들 같은 말", f"{n}편 중 {r}편이 같은 말을 했다: {ag.get('point')}", 60 + min(15, r))
        for d in brief.get("disagreements") or []:
            if len(d.get("labels") or []) == 2:
                c = [len({w.get("ref") for w in d.get("views") or [] if w.get("side") == i}) for i in (0, 1)]
                if min(c) >= 2:
                    tight = abs(c[0] - c[1]) <= 1
                    add("갈린 곳", f"{d.get('topic')}: '{d['labels'][0]}' {c[0]}편 vs '{d['labels'][1]}' {c[1]}편" + (" — 딱 반반" if tight else ""), 68 + (10 if tight else 0))

    # 12) 많이 인용된 숫자 (지표)
    nums = {}
    for v in today:
        for r in v.get("numbers") or []:
            if len(r) > 3 and r[3] and r[3] not in ("기타", "현재"):
                nums.setdefault(r[3], set()).add(vid(v))
    if nums:
        k_, s_ = max(nums.items(), key=lambda x: len(x[1]))
        if len(s_) >= 5:
            add("많이 나온 숫자", f"오늘 가장 많이 인용된 지표는 '{k_}' ({len(s_)}편)", 50)

    # 같은 종류가 너무 많이 몰리지 않게 종류마다 2개까지, 센 순서로
    out.sort(key=lambda x: -x["score"])
    res, per = [], {}
    for x in out:
        if per.get(x["kind"], 0) < 2:
            res.append(x)
            per[x["kind"]] = per.get(x["kind"], 0) + 1
    return res[:limit]


# ---------- 스레드 정보 그림 (1080x1350): 사이트 데이터만으로 그린다 (AI를 부르지 않아 숫자가 틀리지 않는다) ----------

C_NAVY, C_CORAL, C_INK, C_SUB, C_LINE, C_BG2 = "#253F86", "#E07A5F", "#14181f", "#5d6573", "#e3e6ec", "#f4f6fa"
C_TONE = {"긍정": "#2f9e6b", "중립": "#b4bac4", "부정": "#d9485f"}


def card_temp_color(t):
    stops = [(0, (47, 95, 208)), (35, (110, 140, 205)), (50, (150, 146, 138)), (65, (230, 150, 85)), (100, (214, 51, 79))]
    t = max(0, min(100, t))
    for (a, ca), (b, cb) in zip(stops, stops[1:]):
        if t <= b:
            k = (t - a) / (b - a)
            return tuple(round(x + (y - x) * k) for x, y in zip(ca, cb))
    return (214, 51, 79)


class Card:
    W, H, X0 = 1080, 1350, 80

    def __init__(self, root, kicker, title, foot, site="marketraven.kr"):
        from PIL import Image, ImageDraw, ImageFont
        self.font = str(root / "scripts" / "og-font.otf")
        self.ImageFont = ImageFont
        self.im = Image.new("RGB", (self.W, self.H), "#ffffff")
        self.dr = ImageDraw.Draw(self.im)
        dr, x0 = self.dr, self.X0
        dr.rectangle([0, 0, self.W, 14], fill=C_NAVY)
        logo = root / "scripts" / "og-logo.png"
        if logo.exists():
            lg = Image.open(logo).convert("RGBA")
            lg = lg.resize((int(lg.width * 64 / lg.height), 64))
            self.im.paste(lg, (x0, 78), lg)
            dr.text((x0 + lg.width + 16, 86), "Market Raven", font=self.F(38), fill=C_INK)
        dr.text((x0, 196), kicker, font=self.F(40), fill=C_CORAL)
        y = 256
        for ln in self.wrap(title, self.F(64), self.W - 2 * x0)[:2]:
            dr.text((x0, y), ln, font=self.F(64), fill=C_NAVY)
            y += 82
        self.y = y + 28
        dr.text((x0, self.H - 110), foot, font=self.F(32), fill=C_SUB)
        dr.text((self.W - x0 - dr.textlength(site, font=self.F(32)), self.H - 110), site, font=self.F(32), fill=C_SUB)
        dr.rectangle([0, self.H - 22, self.W, self.H], fill=C_NAVY)

    def F(self, s):
        return self.ImageFont.truetype(self.font, s)

    def wrap(self, text, f, width, maxl=9):
        words, lines, cur = (text or "").split(" "), [], ""
        for w in words:
            t_ = (cur + " " + w).strip()
            if self.dr.textlength(t_, font=f) <= width or not cur:
                cur = t_
            else:
                lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        if len(lines) > maxl:
            lines = lines[:maxl]
            while lines[-1] and self.dr.textlength(lines[-1] + "…", font=f) > width:
                lines[-1] = lines[-1][:-1]
            lines[-1] = lines[-1].rstrip(" ,.") + "…"
        return lines

    def save(self, path):
        path.parent.mkdir(exist_ok=True)
        self.im.save(path, optimize=True)
        return path


def short_who(w):
    """'채국장의 코스피2만행 머니버스(채국장)' 같은 긴 이름을 그림용으로 줄인다"""
    return re.sub(r"\s*(TV|티비)?\s*3PROTV", "", w).replace("채국장의 코스피2만행 머니버스", "채국장 머니버스")


def card_sides(root, path, kick, topic, sides, foot):
    """누가 어느 쪽: sides = [(label, n편, [누가...], 대표 의견), (…)]"""
    c = Card(root, kick, topic, foot)
    dr, x0, W = c.dr, c.X0, c.W
    y = c.y
    box_h = (c.H - 150 - y - 60) // 2
    for i, (label, n, who, view) in enumerate(sides[:2]):
        col = C_NAVY if i == 0 else C_CORAL
        top = y + i * (box_h + 60)
        dr.rounded_rectangle([x0, top, W - x0, top + box_h], 28, fill=C_BG2)
        dr.rectangle([x0, top + 24, x0 + 10, top + box_h - 24], fill=col)
        dr.text((x0 + 44, top + 28), label, font=c.F(62), fill=col)
        nt = f"{n}편"
        dr.text((W - x0 - 40 - dr.textlength(nt, font=c.F(50)), top + 36), nt, font=c.F(50), fill=col)
        yy = top + 116
        for ln in c.wrap(f"“{view}”", c.F(38), W - 2 * x0 - 90, maxl=3):
            dr.text((x0 + 44, yy), ln, font=c.F(38), fill=C_INK)
            yy += 50
        ws = " · ".join(short_who(w) for w in who[:3]) + (f" 외 {len(who) - 3}" if len(who) > 3 else "")
        for ln in c.wrap(ws, c.F(32), W - 2 * x0 - 90, maxl=2):
            dr.text((x0 + 44, yy + 8), ln, font=c.F(32), fill=C_SUB)
            yy += 44
        if i == 0:
            dr.text((W / 2, top + box_h + 30), "vs", font=c.F(46), fill=C_CORAL, anchor="mm")
    return c.save(path)


def card_temp(root, path, kick, title, t, prev, hist, foot, prev_word="어제"):
    """유튜브 온도: 큰 숫자 + 0~100 막대 + 최근 날짜별 막대. hist = [(라벨, 온도), …] 마지막이 오늘"""
    c = Card(root, kick, title, foot)
    dr, x0, W = c.dr, c.X0, c.W
    y = c.y + 10
    big = f"{t}도"
    dr.text((x0, y), big, font=c.F(200), fill=card_temp_color(t))
    bw = dr.textlength(big, font=c.F(200))
    if prev is not None:
        d = t - prev
        s1 = f"{prev_word} {prev}도"
        s2 = ("▲ " if d > 0 else "▼ " if d < 0 else "") + (f"{abs(d)}도" if d else "변화 없음")
        dr.text((x0 + bw + 50, y + 70), s1, font=c.F(44), fill=C_SUB)
        dr.text((x0 + bw + 50, y + 128), s2, font=c.F(52), fill=C_CORAL if d > 0 else C_NAVY if d < 0 else C_SUB)
    y += 270
    # 0~100 그라데이션 막대와 지금 위치
    bx0, bx1, bh = x0, W - x0, 26
    for px in range(bx0, bx1):
        dr.line([(px, y), (px, y + bh)], fill=card_temp_color((px - bx0) / (bx1 - bx0) * 100))
    mx = bx0 + (bx1 - bx0) * t / 100
    dr.polygon([(mx - 18, y - 30), (mx + 18, y - 30), (mx, y - 4)], fill=C_INK)
    for v, lab in ((0, "비관 0"), (50, "50"), (100, "100 낙관")):
        tx = bx0 + (bx1 - bx0) * v / 100
        lw = dr.textlength(lab, font=c.F(30))
        dr.text((min(max(tx - lw / 2, bx0), bx1 - lw), y + bh + 12), lab, font=c.F(30), fill=C_SUB)
    y += 120
    # 날짜별 막대
    if hist:
        ch_top, ch_bot = y + 30, c.H - 200
        dr.text((x0, y - 10), "최근 흐름", font=c.F(36), fill=C_INK)
        n = len(hist)
        gap = 14
        bw_ = min(90, ((W - 2 * x0) - gap * (n - 1)) / n)
        tot = bw_ * n + gap * (n - 1)
        sx = x0 + ((W - 2 * x0) - tot) / 2
        mid = ch_bot - (ch_bot - ch_top - 50) * 0.5
        for i, (lab, v) in enumerate(hist):
            bx = sx + i * (bw_ + gap)
            top = ch_bot - (ch_bot - ch_top - 50) * v / 100
            dr.rounded_rectangle([bx, top, bx + bw_, ch_bot], 8, fill=card_temp_color(v))
            vt = str(v)
            fv = c.F(30 if i < n - 1 else 36)
            dr.text((bx + (bw_ - dr.textlength(vt, font=fv)) / 2, top - 42), vt, font=fv, fill=C_INK if i == n - 1 else C_SUB)
            lt = lab
            dr.text((bx + (bw_ - dr.textlength(lt, font=c.F(28))) / 2, ch_bot + 12), lt, font=c.F(28), fill=C_INK if i == n - 1 else C_SUB)
        for px in range(int(sx), int(sx + tot), 18):
            dr.line([(px, mid), (px + 8, mid)], fill="#aab0bb", width=2)
    return c.save(path)


def card_stocks(root, path, kick, title, rows, foot):
    """종목 TOP5: rows = [(이름, n편, {긍정,중립,부정}), …]"""
    c = Card(root, kick, title, foot)
    dr, x0, W = c.dr, c.X0, c.W
    y = c.y + 10
    mx = max(r[1] for r in rows) if rows else 1
    row_h = min(170, (c.H - 260 - y) // max(1, len(rows[:5])))
    for i, (name, n, tone) in enumerate(rows[:5]):
        top = y + i * row_h
        dr.text((x0, top), str(i + 1), font=c.F(56), fill=C_CORAL)
        dr.text((x0 + 70, top), name, font=c.F(56), fill=C_INK)
        nt = f"{n}편"
        dr.text((W - x0 - dr.textlength(nt, font=c.F(48)), top + 6), nt, font=c.F(48), fill=C_NAVY)
        bx0, by = x0 + 70, top + 84
        full = (W - x0 - bx0) * n / mx
        tot = sum(tone.values()) or 1
        xx = bx0
        for k in ("긍정", "중립", "부정"):
            w_ = full * tone.get(k, 0) / tot
            if w_ > 0:
                dr.rectangle([xx, by, xx + w_, by + 34], fill=C_TONE[k])
                if w_ > 70:
                    lab = f"{k} {tone[k]}" if w_ > 150 else str(tone[k])
                    dr.text((xx + 12, by + 1), lab, font=c.F(26), fill="#ffffff")
                xx += w_
    # 범례
    ly = c.H - 175
    xx = x0
    for k in ("긍정", "중립", "부정"):
        dr.rectangle([xx, ly + 8, xx + 26, ly + 34], fill=C_TONE[k])
        dr.text((xx + 36, ly), k, font=c.F(30), fill=C_SUB)
        xx += 150
    dr.text((xx + 10, ly), "영상 하나당 한 번 판정", font=c.F(28), fill=C_SUB)
    return c.save(path)


def card_schedule(root, path, kick, title, sched, watch, foot):
    """다음 주 일정: sched = [(날짜, 일정, 유튜브에서 나온 것인지)], watch = [변수 제목, …]"""
    c = Card(root, kick, title, foot)
    dr, x0, W = c.dr, c.X0, c.W
    # 내용이 적으면 위아래 가운데에 놓는다
    est = sum(max(64, 52 * len(c.wrap(w_, c.F(40), W - x0 - (x0 + 200), maxl=2))) + 34 for _, w_, _ in sched[:6])
    est += (112 + sum(56 * len(c.wrap(wt, c.F(42), W - 2 * x0 - 50, maxl=2)) + 26 for wt in watch[:3])) if watch else 0
    y = c.y + 6 + max(0, (c.H - 170 - c.y - est) // 2)
    for d, what, yt in sched[:6]:
        m = re.match(r"(\d+)월 (\d+)일\s*\((.)\)", d or "")
        chip = f"{m.group(2)}일 {m.group(3)}" if m else (d or "")[:6]
        dr.rounded_rectangle([x0, y, x0 + 170, y + 64], 32, fill=C_NAVY)
        dr.text((x0 + (170 - dr.textlength(chip, font=c.F(32))) / 2, y + 12), chip, font=c.F(32), fill="#ffffff")
        ls = c.wrap(what, c.F(40), W - x0 - (x0 + 200), maxl=2)
        for k, ln in enumerate(ls):
            dr.text((x0 + 200, y + 8 + k * 52), ln, font=c.F(40), fill=C_INK)
        y += max(64, 52 * len(ls)) + 34
    if watch:
        y += 10
        dr.line([(x0, y), (W - x0, y)], fill=C_LINE, width=3)
        y += 34
        dr.text((x0, y), "유튜브가 꼽은 변수", font=c.F(40), fill=C_CORAL)
        y += 68
        for wt in watch[:3]:
            ls = c.wrap(wt, c.F(42), W - 2 * x0 - 50, maxl=2)
            dr.ellipse([x0 + 4, y + 18, x0 + 22, y + 36], fill=C_CORAL)
            for k, ln in enumerate(ls):
                dr.text((x0 + 44, y + k * 56), ln, font=c.F(42), fill=C_INK)
            y += 56 * len(ls) + 26
    return c.save(path)


def card_morning(root, path, kick, us, views, today, foot):
    """아침: 밤사이 미국장 사실 + 어제 유튜브 시각 + 오늘 볼 것. 미국장 자료가 없으면 그 칸은 빠진다."""
    c = Card(root, kick, "", foot)
    dr, x0, W = c.dr, c.X0, c.W
    y = 300

    def sec(title, items, col, font=42, gap=18):
        nonlocal y
        if not items:
            return
        dr.rounded_rectangle([x0, y, x0 + 12, y + 44], 4, fill=col)
        dr.text((x0 + 30, y - 2), title, font=c.F(40), fill=col)
        y += 72
        for it in items:
            ls = c.wrap(it, c.F(font), W - 2 * x0 - 40, maxl=2)
            dr.ellipse([x0 + 2, y + 18, x0 + 18, y + 34], fill=col)
            for k, ln in enumerate(ls):
                dr.text((x0 + 40, y + k * (font + 14)), ln, font=c.F(font), fill=C_INK)
            y += (font + 14) * len(ls) + gap
        y += 40
    sec("밤사이 미국장", us[:4], C_NAVY)
    sec("유튜브는 이렇게 봤다", views[:2], C_SUB, font=38)
    sec("오늘 볼 것", today[:3], C_CORAL)
    return c.save(path)


def info_cards(slot, now, videos, briefs):
    """초안 시간대별 정보 그림. 아침: 밤사이 미국장·오늘 볼 것 / 오전·저녁: 누가 어느 쪽·온도·종목 TOP5 / 일요일: 다음 주 일정"""
    out, today, d_ = [], now.date().isoformat(), now.date()
    kd = f"{d_.month}.{d_.day:02d} ({WD_[d_.weekday()]})"
    og = ROOT / "og"
    allv = [v for v in videos if not v.get("news")]
    if slot == "pre":
        p_ = premarket(now)
        if p_ and (p_.get("us") or p_.get("views") or p_.get("today")):
            yb = p_.get("brief_date")
            yw = "어제" if yb == (d_ - datetime.timedelta(days=1)).isoformat() else (f"{WD_[datetime.date.fromisoformat(yb).weekday()]}요일" if yb else "어제")
            nb = (briefs.get(yb) or {}).get("count")
            foot = (f"{yw} 경제 유튜브 {nb}편" if nb else "경제 유튜브") + (" + 밤사이 미국장 뉴스" if p_.get("us") else "")
            out.append((card_morning(ROOT, og / "tg-info-pre.png", f"{kd} 장 시작 전", p_.get("us") or [], p_.get("views") or [], p_.get("today") or [], foot), "정보 그림 · 밤사이 미국장과 오늘 볼 것"))
    elif slot in ("am", "pm"):
        b = briefs.get(today)
        vs = [v for v in allv if v.get("date") == today]
        if not b or len(vs) < 4:
            return out
        b, _ = fix_names(b)
        vs, _ = fix_names(vs)
        foot = f"경제 유튜브 {len(vs) if slot == 'am' else (b.get('count') or len(vs))}편 종합"
        vmap = {video_id(v.get("url") or ""): v for v in vs}
        dis = next((x for x in b.get("disagreements") or [] if len(x.get("labels") or []) == 2), None)
        if dis:
            sides = []
            for si in (0, 1):
                ws = [w for w in dis.get("views") or [] if w.get("side", 0) == si]
                refs = list(dict.fromkeys(w.get("ref") for w in ws))
                if ws:
                    sides.append((dis["labels"][si], len(refs), [who_of(r, vmap) for r in refs], ws[0].get("view")))
            if len(sides) == 2:
                out.append((card_sides(ROOT, og / f"tg-info-{slot}-1.png", f"{kd} 유튜브는 어떻게 갈렸나", dis.get("topic"), sides, foot), "정보 그림 · 누가 어느 쪽"))
        temps = day_temps(allv)
        temps[today] = yt_temp(vs) if yt_temp(vs) is not None else temps.get(today)
        ds = sorted(x for x in temps if x <= today and temps[x] is not None)[-10:]
        if ds and ds[-1] == today:
            hist = [(f"{int(x[5:7])}.{int(x[8:])}", temps[x]) for x in ds]
            hist[-1] = ("오늘", hist[-1][1])
            out.append((card_temp(ROOT, og / f"tg-info-{slot}-2.png", f"{kd} 유튜브 온도", "경제 유튜브는 오늘 장을 얼마나 낙관했나",
                                  temps[today], temps[ds[-2]] if len(ds) > 1 else None, hist, foot), "정보 그림 · 유튜브 온도"))
        rows = []
        for s_ in (b.get("stocks") or [])[:8]:
            n, c = stock_tones(s_.get("name"), vs)
            if n:
                rows.append((s_.get("name"), n, c))
        rows = sorted(rows, key=lambda r: -r[1])[:5]
        if len(rows) >= 3:
            out.append((card_stocks(ROOT, og / f"tg-info-{slot}-3.png", f"{kd} 많이 나온 종목", "유튜브가 가장 많이 말한 종목 TOP5", rows, foot), "정보 그림 · 종목 TOP5"))
    elif slot == "sun":
        w = next((x for x in load_weekly() if x.get("week") == week_start(today).isoformat()), None)
        nx = (w or {}).get("next") or {}
        sch = [(x.get("날짜"), x.get("일정"), 0) for x in nx.get("schedule") or []] + [(x.get("day"), x.get("what"), 1) for x in nx.get("events") or []]
        def _k(x):
            m = re.match(r"(\d+)월 (\d+)일", x[0] or "")
            return (int(m.group(1)), int(m.group(2))) if m else (99, 99)
        sch = sorted([x for x in sch if x[0] and x[1]], key=_k)
        wt = [x.get("title") for x in nx.get("watch") or [] if x.get("title")]
        if sch or wt:
            nm = d_ + datetime.timedelta(days=4)  # 다음 주 목요일이 속한 달로 센다 (11.30~12.4 주는 '12월 첫째 주')
            wk = (nm.day - 1) // 7 + 1
            out.append((card_schedule(ROOT, og / "tg-info-sun.png", "다음 주 관전 포인트", f"{nm.month}월 {'첫째 둘째 셋째 넷째 다섯째'.split()[min(wk, 5) - 1]} 주, 이것만 보면 된다",
                                      sch, wt, f"경제 유튜브 {(w or {}).get('videos') or ''}편에서 뽑음"), "정보 그림 · 다음 주 일정"))
    return [(p_, c_) for p_, c_ in out if p_]


# ---------- 표기 사전: AI가 자주 틀리게 쓰는 회사·인물 이름을 바로잡는다 ----------
# 영상 제목과 채널 이름은 원본이라 건드리지 않고, 요약·브리핑·종목 종합 글만 고친다. 새로 틀리는 이름이 보이면 여기에 한 줄 추가하면 된다.
NAME_FIX = [("엔트로픽", "앤트로픽"), ("앤비디아", "엔비디아"), ("엔비디어", "엔비디아"), ("팔란티아", "팔란티어"), ("팔란디어", "팔란티어"),
            ("브로드캄", "브로드컴"), ("오픈 AI", "오픈AI"), ("오픈에이아이", "오픈AI"), ("SK 하이닉스", "SK하이닉스"), ("에스케이하이닉스", "SK하이닉스"),
            ("코어 위브", "코어위브"), ("마이크로 소프트", "마이크로소프트"), ("테슬러", "테슬라"), ("슈퍼 마이크로", "슈퍼마이크로"),
            # 자동 자막이 자주 틀리는 출연자 이름
            ("박산주", "곽상준"), ("곽산주", "곽상준"), ("곽상주", "곽상준")]
_FIX_SKIP = {"title", "channel", "url", "id", "ts", "date", "model", "src", "ref", "refs", "sources", "week", "end", "updated"}


def fix_names(o):
    """o 안의 글을 표기 사전대로 고친다. (고친 결과, 바뀐 곳 수)"""
    if isinstance(o, str):
        s = o
        for a, b in NAME_FIX:
            if a in s:
                s = s.replace(a, b)
        return s, int(s != o)
    if isinstance(o, list):
        n, out = 0, []
        for x in o:
            y, k = fix_names(x)
            out.append(y)
            n += k
        return out, n
    if isinstance(o, dict):
        n, out = 0, {}
        for key, x in o.items():
            if key in _FIX_SKIP:
                out[key] = x
                continue
            out[key], k = fix_names(x)
            n += k
        return out, n
    return o, 0


# 채널 이름을 짧게 통일한다 (유튜브에 표시되는 이름 -> 사이트에서 쓰는 이름)
CHANNEL_ALIAS = {"삼프로TV 3PROTV": "삼프로TV", "삼프로TV_3PROTV": "삼프로TV",
                 "미국 주식 채널 - 에디 Eddie": "에디 Eddie", "미국주식으로 은퇴하기 - 미주은": "미주은", "미국주식으로 은퇴하기 미주은": "미주은"}


def ch_name(c):
    return CHANNEL_ALIAS.get((c or "").strip(), c)


def rename_channels(o):
    """o 안의 channel 칸을 CHANNEL_ALIAS대로 바꾼다. 바뀐 곳 수를 돌려준다."""
    n = 0
    if isinstance(o, list):
        for x in o:
            n += rename_channels(x)
    elif isinstance(o, dict):
        for k, x in o.items():
            if k == "channel" and isinstance(x, str) and ch_name(x) != x:
                o[k] = ch_name(x)
                n += 1
            elif isinstance(x, (list, dict)):
                n += rename_channels(x)
    return n


def fix_all(videos):
    """저장된 요약·브리핑·종목 종합의 이름 표기를 고친다."""
    total = rename_channels(videos)
    for i, v in enumerate(videos):
        videos[i], k = fix_names(v)
        total += k
    if total:
        save(videos)
    b, w = _load_briefs_file()
    kc = rename_channels([b, w])
    (b2, w2), k = fix_names([b, w])
    k += kc
    if k:
        _save_briefs_file(b2, w2)
        total += k
    d0 = load_stock_digests()
    kc = rename_channels(d0)
    d, k = fix_names(d0)
    k += kc
    if k:
        save_stock_digests(d)
        total += k
    if total:
        print(f"이름 표기를 바로잡았다: {total}곳 (예: 엔트로픽 -> 앤트로픽)")
    return total


# ---------- 공개 텔레그램 채널에 브리핑 올리기 (구독자용) ----------
# 평일 오전(11시대): 오전 영상들의 한 줄 결론 모음, 평일 저녁(17시대): 그날 일간 브리핑, 토요일 저녁: 주간 브리핑.
# TELEGRAM_CHANNEL(예: @marketraven)이 없으면 하지 않는다.
MORNING_PROMPT = """아래는 오늘 오전에 올라온 경제 유튜브 영상들의 요약이다. 텔레그램 채널에 올릴 '오전 시황'을 만들려고 한다.
영상을 채널별로 나누지 말고, 오늘 장을 보는 '입장'별로 묶어 JSON으로 정리해라.

- headline: 오전 영상들의 큰 흐름을 한 줄로. 40자 이내, '~다' 체. 예: "급락 뒤 '공포에 팔지 말라'가 대세, 반등 시점은 갈렸다"
- groups: 입장 2~3개. 예: "반등 기대 쪽", "신중론 쪽", "관망 쪽". 입장 이름은 내용에 맞게 짧게 붙인다.
  - stance: 입장 이름 (10자 이내)
  - reason: 그 입장의 근거를 한두 문장으로 합쳐서. 무엇이(지표, 정책, 회사) 어떤지 주어를 분명히 쓴다. 70자 이내.
  - who: 그 입장에 해당하는 영상마다 "채널 이름 · 출연자" 한 개씩. 출연자를 모르면 채널 이름만. 같은 영상을 두 입장에 넣지 않는다.
- watch: 오전 영상들에서 '오늘 지켜볼 것'으로 꼽은 일정이나 변수 1~2개를 한 줄로. 없으면 빈 문자열.
- 경제·투자와 관련 없는 영상(부동산 입지 추천, 생활 정보 등)은 groups에 넣지 않는다. 다만 부동산 시장 전망처럼 경제 얘기면 넣어도 된다.
- 자료에 없는 숫자나 일정은 지어내지 않는다. 존댓말 대신 '~다' 체로 쓴다.

자료(JSON):
"""


MOOD_PROMPT = """아래는 경제 유튜브 영상들의 요약이다. 영상마다 출연자가 '앞으로' 시장을 어떻게 보고 어떻게 대응하라고 권하는지 보고 mood를 다시 매겨라.
지금 장이 폭락 중이라는 '현재 상황'은 기준이 아니다.
- 강한긍정: 상승을 확신하고 적극 매수·비중 확대를 권한다. 조건이나 경계가 거의 없다.
- 약한긍정: 반등·상승을 기대하지만 조건을 붙이거나 분할 매수·보유 정도를 권한다. (예: "급락했지만 손절하지 말고 분할 매수할 때다")
- 중립: 관망·확인 후 대응을 권하거나, 긍정과 부정 근거를 비슷하게 말하거나, 출연자끼리 의견이 갈리거나, 시장 전망이 아닌 내용이다. (예: "1월까지 기다리며 반등 신호를 확인하라")
- 약한부정: 추가 하락을 경계하고 비중 축소·현금 확보를 권하지만, 큰 폭락까지 말하지는 않는다. (예: "반등이 와도 현금 비중을 늘려 둬라")
- 강한부정: 큰 하락·위기를 경고하고 적극 매도나 대피를 권한다.
- 긍정 쪽으로 쏠리지 않게 주의한다. '분할 매수하되 조심하라'처럼 긍정과 경계가 섞이면 강한긍정이 아니라 약한긍정, 경계가 더 크면 중립이나 약한부정이다.
items에 영상마다 id와 mood('강한긍정', '약한긍정', '중립', '약한부정', '강한부정' 중 하나)를 담아라.

영상(JSON):
"""


def mood_schema():
    from pydantic import BaseModel

    class Item(BaseModel):
        id: str
        mood: str

    class Moods(BaseModel):
        items: list[Item]
    return Moods


def rejudge_moods(vs):
    """요약(결론과 핵심 내용)만 보고 분위기를 다시 매긴다. 영상을 다시 요약하지 않아 한도를 거의 안 쓴다."""
    changed = 0
    for i in range(0, len(vs), 15):
        part = vs[i:i + 15]
        data = [{"id": str(k), "결론": v.get("conclusion"),
                 "핵심": [it[1] for pt in (v.get("parts") or [])[:3] for it in (pt.get("items") or [])[:2] if len(it) > 1]} for k, v in enumerate(part)]
        try:
            out = call_json(MOOD_PROMPT + json.dumps(data, ensure_ascii=False), mood_schema, "THREADS_MODELS",
                            "gemini-3.6-flash,gemini-3.5-flash,gemini-4-hydrogen,gemini-3.7-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite", 120)
        except Exception as e:
            print(f"분위기 다시 매기기 실패: {str(e)[:120]}")
            continue
        for it in out.get("items") or []:
            try:
                v = part[int(it.get("id"))]
            except Exception:
                continue
            before = v.get("mood5") or v.get("mood")
            if set_mood(v, it.get("mood")):
                print(f"  {before} → {v.get('mood5') or v.get('mood')} | {v.get('channel')} | {(v.get('conclusion') or '')[:40]}")
                changed += 1
    return changed


def morning_schema():
    from pydantic import BaseModel

    class Group(BaseModel):
        stance: str
        reason: str
        who: list[str]

    class Morning(BaseModel):
        headline: str
        groups: list[Group]
        watch: str
    return Morning


def morning_groups(vs):
    data = [{"채널": v.get("channel"), "출연자": v.get("people") or "", "결론": v.get("conclusion"), "분위기": v.get("mood")} for v in vs[:14]]
    try:
        out = call_json(MORNING_PROMPT + json.dumps(data, ensure_ascii=False), morning_schema, "THREADS_MODELS",
                        "gemini-3.6-flash,gemini-3.5-flash,gemini-4-hydrogen,gemini-3.7-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite", 90)
        out, _ = fix_names(out)
        return out if out.get("groups") else None
    except Exception as e:
        print(f"채널 오전 시황 만들기 실패: {str(e)[:120]}")
        return None


def pre_window(now):
    """평일 아침 출근길(7시 35분~8시 59분): 장 시작 전 채널 글과 아침 스레드 초안을 보내는 시간"""
    return now.weekday() < 5 and ((now.hour == 7 and now.minute >= 35) or now.hour == 8)


NEWS = ROOT / "news.json"  # 뉴스(사실 전달) 채널 영상 요약. 사이트에는 안 올리고 아침 '장 시작 전' 글에만 쓴다

PRE_PROMPT = """평일 아침 8시대, 한국 증시가 열리기 전에 텔레그램 채널에 올릴 '장 시작 전' 글의 재료를 써라. 문체는 '~다'로 짧게.
자료
- '밤사이_뉴스': 미국 증시 뉴스 채널 영상 요약(사실 전달). 
- '어제_브리핑': 어제 경제 유튜브 영상들을 종합한 브리핑(공통 의견, 엇갈린 의견).
- '오늘_일정': 오늘 확정된 공식 일정.
쓸 것
- us: 밤사이 미국장에서 있었던 일 3~4줄. 지수 등락, 큰 종목 움직임, 금리·달러·유가, 발표된 지표처럼 '밤사이_뉴스'에 있는 사실만 쓴다. 한 줄은 공백 포함 40자 안팎. 의견이나 전망은 쓰지 않는다. '밤사이_뉴스'가 비어 있으면 빈 목록.
- '어제_브리핑'은 직전 거래일 브리핑이다. 오늘이 월요일이면 '어제' 대신 '금요일'이라고 쓴다.
- views: 어제 유튜브들의 시각 중 오늘 장과 이어지는 것 1~2줄(공백 포함 50자 안팎). 밤사이 미국장 결과와 맞닿는 게 있으면 그걸 고른다(예: '어제 반도체 저평가를 말한 채널이 많았는데, 밤사이 미국 반도체가 올랐다'). 없는 연결을 지어내지 않는다.
- today: 오늘 볼 일정과 변수 1~3줄. '오늘_일정'과 '밤사이_뉴스'에 나온 오늘 일정만. 없으면 빈 목록.
자료(JSON):
"""


def pre_schema():
    from pydantic import BaseModel

    class Out(BaseModel):
        us: list[str]
        views: list[str]
        today: list[str]
    return Out


_PRE_CACHE = {}


def overnight_news(now):
    """아침 글에 쓸 밤사이 뉴스: 뉴스 채널(오선 등) 영상은 16시간 안, 다른 채널의 뉴스성 영상은 전날 저녁 6시 이후만
    (낮에 올라온 국장 마감 뉴스가 '밤사이 미국장'에 섞이지 않게)"""
    nch = {c.get("name") for c in read_json(CHANNELS, []) if c.get("news")}
    since = (now - datetime.timedelta(hours=16)).strftime("%Y-%m-%dT%H:%M")
    eve = (now.date() - datetime.timedelta(days=1)).isoformat() + "T18:00"
    out = []
    for x in read_json(NEWS, []):
        t = x.get("ts") or ""
        is_ch = x.get("news_ch") or any(n and n.replace(" ", "") in (x.get("channel") or "").replace(" ", "") for n in nch)
        if (is_ch and t >= since) or (not is_ch and t >= max(since, eve)):
            out.append(x)
    out.sort(key=lambda x: x.get("ts") or "", reverse=True)  # 최신 먼저, 그다음 뉴스 채널 영상을 앞으로
    out.sort(key=lambda x: not (x.get("news_ch") or any(n and n.replace(" ", "") in (x.get("channel") or "").replace(" ", "") for n in nch)))
    return out


def premarket(now):
    """장 시작 전 글 재료 (같은 실행 안에서는 한 번만 만든다: 채널 글과 아침 스레드 그림이 같이 쓴다)"""
    k = now.date().isoformat()
    if k not in _PRE_CACHE:
        _PRE_CACHE[k] = _premarket(now)
    return _PRE_CACHE[k]


def _premarket(now):
    """장 시작 전 글 재료: 밤사이 뉴스 채널 요약 + 어제 브리핑 + 오늘 일정"""
    news = overnight_news(now)
    yb = next((b for b in load_briefs() if b.get("date") < now.date().isoformat()), None)
    if not news:
        print("채널: 밤사이 뉴스 채널 영상이 없다 -> 미국장 칸은 빼고 어제 시각·오늘 일정만으로 올린다")
        if not yb:
            print("채널: 어제 브리핑도 없어서 장 시작 전 글은 올리지 않는다")
            return None
    cal = [c for c in week_calendar(week_start(now.date().isoformat())) if c.get("날짜", "").startswith(f"{now.month}월 {now.day}일")]
    data = {"밤사이_뉴스": [{"제목": x.get("title"), "결론": x.get("conclusion"),
                         "내용": [it[1] for pt in (x.get("parts") or []) for it in (pt.get("items") or []) if len(it) > 1][:12],
                         "숫자": x.get("numbers")} for x in news[:3]],
            "어제_브리핑": {"헤드라인": (yb or {}).get("headline"), "공통": [a.get("point") for a in (yb or {}).get("agreements") or []][:4],
                        "엇갈림": [{"쟁점": d.get("topic"), "양쪽": d.get("labels")} for d in (yb or {}).get("disagreements") or []][:2]},
            "오늘_일정": cal}
    try:
        out = call_json(PRE_PROMPT + json.dumps(data, ensure_ascii=False), pre_schema, "THREADS_MODELS",
                        "gemini-3.6-flash,gemini-3.5-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite", 120)
    except Exception as e:
        print(f"채널: 장 시작 전 글 만들기 실패: {str(e)[:120]}")
        return None
    out, _ = fix_names(out)
    clean_ = lambda xs: [x.strip() for x in xs or [] if (x or "").strip()]
    return {"us": clean_(out.get("us"))[:4], "views": clean_(out.get("views"))[:2], "today": clean_(out.get("today"))[:3],
            "brief_date": (yb or {}).get("date"), "n": len(news)}


WD_ = "월화수목금토일"


def day_temps(videos):
    """날짜별 유튜브 온도 {날짜: 온도} (홈 온도 막대와 같은 날짜 기준, 뉴스 채널 제외)"""
    by, seen = {}, set()
    for v in list(videos) + read_json(ARCHIVE, []):
        k = video_id(v.get("url") or "") or v.get("title")
        if not v.get("date") or v.get("news") or k in seen:
            continue
        seen.add(k)
        by.setdefault(v["date"], []).append(v)
    return {d: t for d, vs in by.items() if (t := yt_temp(vs)) is not None}


def temp_now(videos, now):
    """사이트 홈·채널 글·스레드가 모두 쓰는 '지금 온도' (기준을 하나로 맞춘다).
    오늘 날짜 영상이 5편 이상이면 오늘 날짜 기준, 아니면 최근 24시간. 비교는 그 전 날짜(영상 5편 이상인 날)의 온도.
    돌려주는 값: (온도, 비교 온도, 비교 날짜, '오늘 올라온' 또는 '최근 24시간')"""
    vs = [v for v in videos if not v.get("news")]
    today = now.date().isoformat()
    tv = [v for v in vs if v.get("date") == today]
    if len(tv) >= 5:
        t, basis = yt_temp(tv), "오늘 올라온"
    else:
        cut = (now - datetime.timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M")
        t, basis = yt_temp([v for v in vs if (v.get("ts") or "") >= cut]), "최근 24시간"
    by = {}
    for v in vs + [x for x in read_json(ARCHIVE, []) if not x.get("news")]:
        if v.get("date") and v["date"] < today:
            by.setdefault(v["date"], {})[video_id(v.get("url") or "") or v.get("title")] = v
    pd_ = max((d for d, m in by.items() if len(m) >= 5), default=None)
    return t, (yt_temp(list(by[pd_].values())) if pd_ else None), pd_, basis


def temp_text(t, tp, prev_word="어제"):
    """'62도 (어제 55도보다 7도 ↑)' 같은 온도 한 줄"""
    if t is None:
        return ""
    if tp is None:
        return f"{t}도"
    d = t - tp
    return f"{t}도 ({prev_word} {tp}도" + (f"보다 {abs(d)}도 {'↑' if d > 0 else '↓'})" if d else "와 같다)")


def who_of(ref, vmap):
    """의견 출처를 '채널(출연자)'로"""
    v = vmap.get(ref) or {}
    ch = v.get("channel") or ""
    g = guest_names(v) if v else []
    if v and (panel_size(v) >= 3 or (panel_size(v) == 2 and DEBATE_RE.search(v.get("title") or ""))):  # 패널 토론: 영상 전체 결론이라 특정 출연자 이름을 붙이지 않는다
        return f"{ch}(패널 토론)"
    return f"{ch}({', '.join(g[:2])})" if g else ch


def stock_tones(name, vs):
    """그날 영상에서 이 종목을 말한 영상 수와 긍정·부정 수 (영상 하나당 한 번)"""
    n, c = 0, {"긍정": 0, "중립": 0, "부정": 0}
    for v in vs:
        rows = [r for r in v.get("stocks") or [] if len(r) > 1 and r[1] == name]
        if rows:
            n += 1
            t = rows[0][3] if len(rows[0]) > 3 else ""
            if t in c:
                c[t] += 1
    return n, c


def brief_lines(b, vs, short=False):
    """브리핑 → 채널 글 몸통 (갈린 곳 · 같은 말 · 종목). AI를 더 부르지 않고 브리핑 자료만으로 만든다."""
    E = lambda x: __import__("html").escape(str(x or ""))
    vmap = {video_id(v.get("url") or ""): v for v in vs}
    lines = []
    dis = next((d for d in b.get("disagreements") or [] if len(d.get("labels") or []) == 2), None) \
        or next(iter(b.get("disagreements") or []), None)
    if dis:
        lines += ["", f"<b>갈린 곳</b> · {E(dis.get('topic'))}"]
        labels = dis.get("labels") or ["한쪽", "다른 쪽"]
        for si, mark in ((0, "🔵"), (1, "🟠")):
            ws = [w for w in dis.get("views") or [] if w.get("side", 0) == si]
            if not ws:
                continue
            refs = list(dict.fromkeys(w.get("ref") for w in ws))
            lines.append(f"{mark} <b>{E(labels[si])}</b> {len(refs)}편")
            lines.append(f"  {E(ws[0].get('view'))}")  # 점심 글도 입장마다 대표 의견 한 줄 (이름표만으로는 무슨 얘긴지 모른다)
            lines.append(f"  — {E(' · '.join(dict.fromkeys(who_of(r, vmap) for r in refs[:3])))}")
    ag = sorted(b.get("agreements") or [], key=lambda a: -len(a.get("refs") or []))
    for a_ in ag[:1 if short or dis else 2]:
        lines += ["", f"<b>다들 같은 말</b> ({len(a_.get('refs') or [])}편)", E(a_.get("point"))]
    if not short:
        st = []
        for s_ in (b.get("stocks") or [])[:3]:
            n, c = stock_tones(s_.get("name"), vs)
            if n:
                tone = " · ".join(f"{k} {c[k]}" for k in ("긍정", "부정") if c[k])
                st.append(f"• {E(s_.get('name'))} {n}편" + (f" ({tone})" if tone else ""))
        if st:
            lines += ["", "<b>많이 나온 종목</b>"] + st
    return lines


def channel_post(state, force="", videos=None, dry=False):
    """텔레그램 채널 글. 평일: 아침 8시대(장 시작 전) · 점심(12~14시, 오전 영상이 5편 이상일 때만) · 저녁(19~23시). 토요일 저녁: 주간.
    dry=True면 올리지 않고 (글, 그림 경로)를 돌려준다(미리보기용)."""
    ch = os.environ.get("TELEGRAM_CHANNEL", "").strip()
    if not dry and not (ch and os.environ.get("TELEGRAM_BOT_TOKEN")):
        return
    import html as H
    now = datetime.datetime.now(KST)
    today, wd, h = now.date().isoformat(), now.weekday(), now.hour
    slot = force or ("pre" if pre_window(now) else "am" if wd < 5 and 12 <= h < 14 else "pm" if wd < 5 and 19 <= h < 23 else "sat" if wd == 5 and 18 <= h < 23 else "")
    if not slot:
        return
    done_ = state.setdefault("channel", {})
    key = f"{today}-{slot}"
    if done_.get(key) and not force and not dry:
        print(f"채널: 이 시간대({slot}) 글은 이미 올렸다")
        return
    E = lambda s: H.escape(str(s or ""))
    d_ = now.date()
    allv = [v for v in (videos if videos is not None else load()) if not v.get("news")]
    temps = day_temps(allv)
    prev_day = lambda d: max((x for x in temps if x < d), default=None)
    img, cap_ok = None, True
    if slot == "pre":
        p_ = premarket(now)
        if not p_:
            return
        yb = p_["brief_date"]
        kick = f"{d_.month}.{d_.day:02d} ({WD_[d_.weekday()]}) 장 시작 전"
        lines = [f"<b>{E(kick)}</b>"]
        # 월요일 아침이면 '어제'가 아니라 '금요일'이다
        yw = "어제" if yb == (d_ - datetime.timedelta(days=1)).isoformat() else (f"{WD_[datetime.date.fromisoformat(yb).weekday()]}요일" if yb else "어제")
        if yb and temps.get(yb) is not None:
            pd = prev_day(yb)
            lines.append(f"🌡 {yw} 유튜브 온도 {E(temp_text(temps[yb], temps.get(pd) if pd else None, '그 전날'))}")
        if p_.get("us"):
            lines += ["", "🇺🇸 <b>밤사이 미국장</b>"] + [f"• {E(x)}" for x in p_["us"]]
        if p_.get("views"):
            lines += ["", f"💬 <b>{yw} 유튜브는 이렇게 봤다</b>"] + [f"• {E(x)}" for x in p_["views"]]
        if p_.get("today"):
            lines += ["", "👀 <b>오늘 볼 것</b>"] + [f"• {E(x)}" for x in p_["today"]]
        link = f"{SITE_URL_}/brief/{yb}/" if yb else f"{SITE_URL_}/"
        lines += ["", f'<a href="{E(link)}">{yw} 브리핑 전체 보기 →</a>']
    elif slot in ("am", "pm"):
        vs = [v for v in allv if v.get("date") == today and v.get("conclusion")]
        need = 5 if slot == "am" else 4
        if len(vs) < need:
            print(f"채널: 오늘 영상이 {len(vs)}편뿐이라 이번엔 올리지 않는다 ({need}편부터 올린다)")
            return
        b = next((x for x in load_briefs() if x.get("date") == today), None)
        if not b:
            print("채널: 오늘 브리핑이 아직 없어서 이번엔 올리지 않는다")
            return
        b, _ = fix_names(b)
        vs, _ = fix_names(vs)
        t, tp_, pd, _ = temp_now(allv, now)
        tline = temp_text(t, tp_, "어제" if pd == (d_ - datetime.timedelta(days=1)).isoformat() else (f"{int(pd[5:7])}월 {int(pd[8:10])}일" if pd else "어제"))
        if slot == "am":
            kick = f"{d_.month}.{d_.day:02d} ({WD_[d_.weekday()]}) 점심 시황"
            lines = [f"<b>{E(kick)}</b>", f"오전 경제 유튜브 {len(vs)}편" + (f" · 온도 {E(tline)}" if tline else ""),
                     "", f"<b>{E(b.get('headline'))}</b>"] + brief_lines(b, vs, short=True)
            lines += ["", f'<a href="{SITE_URL_}/">오늘 영상 요약 보기 →</a>']
        else:
            kick = f"{d_.month}.{d_.day:02d} ({WD_[d_.weekday()]}) 유튜브 브리핑"
            lines = [f"<b>{E(kick)}</b>", f"경제 유튜브 {b.get('count') or len(vs)}편" + (f" · 온도 {E(tline)}" if tline else ""),
                     "", f"<b>{E(b.get('headline'))}</b>"]
            nt = (load_notes().get(today) or "").strip()  # 운영자가 봇에 '오늘: …'로 남긴 한마디
            if nt:
                lines += ["", f"💬 <i>운영자 한마디</i>", E(nt)]
            kp = (b.get("keypoints") or [])[:3]
            if kp:
                lines += ["", "<b>오늘 있었던 일</b>"] + [f"• {E(k)}" for k in kp]
            lines += brief_lines(b, vs)
            lines += ["", f'<a href="{SITE_URL_}/brief/{today}/">전체 브리핑 보기 →</a>']
            try:  # 사이트 브리핑과 같은 링크 미리보기 그림 (A vs B + 분위기 막대)
                import importlib.util
                sp = importlib.util.spec_from_file_location("pages_for_og", ROOT / "scripts" / "pages.py")
                pg = importlib.util.module_from_spec(sp)
                sp.loader.exec_module(pg)
                mc_ = {"낙관": 0, "중립": 0, "비관": 0}
                for v in vs:
                    if v.get("mood") in mc_:
                        mc_[v["mood"]] += 1
                dl_ = next((x for x in b.get("disagreements") or [] if len(x.get("labels") or []) == 2), None)
                ag_ = sorted(b.get("agreements") or [], key=lambda a: -len(a.get("refs") or []))
                if (dl_ or ag_) and pg.og_brief("ch-pm", kick, dl_, (ag_[0] if ag_ else None), mc_, f"경제 유튜브 영상 {b.get('count') or ''}편 종합"):
                    img = ROOT / "og" / "ch-pm.png"
            except Exception as e:
                print(f"채널 이미지 만들기 실패(글만 올린다): {str(e)[:100]}")
    else:
        ws = week_start(today).isoformat()
        w = next((x for x in load_weekly() if x.get("week") == ws), None)
        if not w:
            print("채널: 이번 주 주간 브리핑이 아직 없어서 올리지 않는다")
            return
        w, _ = fix_names(w)
        days = w.get("days") or []
        a_, z_ = datetime.date.fromisoformat(days[0] if days else ws), datetime.date.fromisoformat(days[-1] if days else today)
        kick = f"{a_.month}.{a_.day:02d}~{z_.month}.{z_.day:02d} 주간 브리핑"
        lines = [f"<b>{E(kick)}</b>", f"경제 유튜브 {w.get('videos') or ''}편 종합", "", f"<b>{E(w.get('headline'))}</b>"]
        nt = (load_notes().get("week:" + ws) or "").strip()
        if nt:
            lines += ["", f"💬 <i>운영자 한마디</i>", E(nt)]
        tw = [(d, temps.get(d)) for d in days if temps.get(d) is not None]
        if tw:
            lines += ["", "🌡 <b>이번 주 유튜브 온도</b>",
                      " → ".join(f"{WD_[datetime.date.fromisoformat(d).weekday()]} {x}" for d, x in tw)]
        fl = w.get("flow") or []
        if fl:
            lines += ["", "<b>이번 주 흐름</b>"] + [f"• {WD_[datetime.date.fromisoformat(f['date']).weekday()]} {E(f.get('point'))}" for f in fl if f.get("date")]
        st = [x.get("name") for x in (w.get("stocks") or [])[:5] if x.get("name")]
        if st:
            lines += ["", "<b>많이 나온 종목</b>", E(" · ".join(st))]
        nx = w.get("next") or {}
        sch = [(x.get("날짜"), x.get("일정")) for x in nx.get("schedule") or []] + [(x.get("day"), x.get("what")) for x in nx.get("events") or []]
        def _k(x):
            m = re.match(r"(\d+)월 (\d+)일", x[0] or "")
            return (int(m.group(1)), int(m.group(2))) if m else (99, 99)
        sch = sorted([x for x in sch if x[0] and x[1]], key=_k)[:5]
        if sch:
            lines += ["", "📅 <b>다음 주 일정</b>"] + [f"• {E(d)} {E(x)}" for d, x in sch]
        wt = [x.get("title") for x in nx.get("watch") or [] if x.get("title")][:3]
        if wt:
            lines += ["", "👀 <b>유튜브가 꼽은 다음 주 변수</b>"] + [f"• {E(x)}" for x in wt]
        lines += ["", f'<a href="{SITE_URL_}/week/{ws}/">주간 브리핑 전체 보기 →</a>']
    text = "\n".join(lines)
    if dry:
        return text, img
    try:
        ok = tg_photo(img, text, chat=ch, html=True) if img and img.exists() and len(text) <= 1024 else None
        if not ok:
            if img and img.exists():
                tg_photo(img, "", chat=ch)
            ok = tg_send(text, chat=ch, html=True)
        if ok:
            done_[key] = True
            for k in sorted(done_)[:-40]:
                done_.pop(k, None)
            print(f"텔레그램 채널({ch})에 올렸다: {kick}")
    except Exception as e:
        print(f"채널 올리기 실패: {str(e)[:150]}")


# ---------- 글감 고르기 (블로그·스레드 공통, 12월 4일) ----------
# 사이트의 조각(발견, 딱지, 순위)이 아니라 '영상들 안에 풀어 쓸 이야기가 있느냐'로 주제 후보를 모은다.
# 코드는 후보와 관련 영상의 실제 내용(파트별 발언·숫자)을 모으고, 어떤 글감이 좋은지는 AI가 편집자처럼 고른다.
TOPIC_GENERIC = {"반도체", "코스피", "주식", "증시", "미국증시", "국내증시", "투자", "투자전략", "경제", "시황", "나스닥", "AI"}


def _tnorm(s):
    return re.sub(r"\s+", "", str(s or "")).lower()


def _vlabel(v):
    g = guest_names(v)
    return (v.get("channel") or "") + (f"({', '.join(g[:2])})" if g else "")


def _vrich(v):
    """영상 하나에 풀어 쓸 재료가 얼마나 있는지 (파트 속 발언 수 + 숫자 수)"""
    return sum(len(pt.get("items") or []) for pt in v.get("parts") or []) + 2 * len(v.get("numbers") or [])


def topic_material(v, key="", lines=10):
    """글감 자료로 넘길 영상 하나의 실제 내용. key가 있으면 그 말이 나온 발언을 먼저 넣는다."""
    # 소제목 아래 발언을 묶은 채로 넘긴다 (그 사람이 어떤 순서로 논리를 쌓았는지가 남게). key가 있으면 그 말이 나온 소제목을 앞으로
    flow = []
    for pt in v.get("parts") or []:
        its = [it[1][:180] for it in (pt.get("items") or []) if len(it) > 1 and it[1]]
        if its:
            flow.append((pt.get("t") or "", its))
    if key:
        k = _tnorm(key)
        flow.sort(key=lambda f: 0 if any(k in _tnorm(x) for x in f[1]) or k in _tnorm(f[0]) else 1)
    items, out_flow = 0, []
    for tt, its in flow:
        take = its[:max(1, lines - items)]
        if items >= lines:
            break
        out_flow.append({"소제목": tt, "내용": take})
        items += len(take)
    nums = [f"{n[1]}: {n[2]}" for n in (v.get("numbers") or []) if len(n) > 2 and (not key or _tnorm(key) in _tnorm(n[2] + (n[3] if len(n) > 3 else "")))][:4]
    return {"영상": _vlabel(v), "날짜": v.get("date"), "제목": v.get("title"), "결론": v.get("conclusion"),
            "논리": out_flow, **({"숫자": nums} if nums else {})}


def topic_pool(dates, videos, briefs, prev_days=7, want=""):
    """dates(그날 또는 그 주) 영상들에서 글감 후보를 모은다. 후보마다 관련 영상의 실제 내용이 붙는다.
    want가 있으면 운영자가 직접 지정한 주제 하나만 만든다."""
    dates = sorted(dates)
    byid = {video_id(v.get("url") or ""): v for v in videos}
    day_vs = [v for v in videos if (v.get("date") or "") in dates and not v.get("fact")]
    if not day_vs:
        return []
    pool = []

    def add(kind, title, ids, key="", hint="", lines=10, per=5):
        vs = [byid[i] for i in ids if i in byid][:per]
        if vs:
            pool.append({"kind": kind, "title": title, "hint": hint, "ids": [video_id(v.get("url") or "") for v in vs],
                         "자료": [topic_material(v, key, lines) for v in vs]})

    if want:
        k = _tnorm(want)
        sc = []
        for v in [v for v in videos if (v.get("date") or "") >= (datetime.date.fromisoformat(dates[0]) - datetime.timedelta(days=1)).isoformat()]:
            blob = _tnorm(" ".join([v.get("title") or "", v.get("conclusion") or "", " ".join(v.get("tags") or []),
                                    " ".join(r[1] for r in v.get("stocks") or [] if len(r) > 1),
                                    " ".join(it[1] for pt in v.get("parts") or [] for it in pt.get("items") or [] if len(it) > 1)]))
            c = blob.count(k)
            if c:
                sc.append((c, v))
        sc.sort(key=lambda x: -x[0])
        add("요청", want, [video_id(v.get("url") or "") for _, v in sc[:6]], want, "운영자가 직접 정한 주제", 12, 6)
        return pool
    bs = [briefs[d] for d in dates if d in briefs]
    # 1) 오늘 가장 많이 다룬 이야기 (브리핑 주제 중 관련 영상이 많은 것)
    th = sorted([t for b in bs for t in (b.get("themes") or []) if len(t.get("refs") or []) >= 3], key=lambda t: -len(t.get("refs") or []))
    for t in th[:3]:
        add("많이 다룬 이야기", t.get("title"), t.get("refs") or [], hint=f"영상 {len(t.get('refs') or [])}편이 다뤘다. 요약: {t.get('summary', '')}")
    # 2) 갈린 쟁점: 양쪽이 왜 그렇게 보는지 논리를 따라간다
    for b in bs:
        for dg in (b.get("disagreements") or [])[:2]:
            refs = [x.get("ref") for x in dg.get("views") or [] if x.get("ref")]
            refs += [r for s in dg.get("sides") or [] for r in (s.get("refs") or [])]
            lb = dg.get("labels") or []
            add("갈린 쟁점", dg.get("topic"), list(dict.fromkeys(refs)),
                hint=("양쪽: " + " vs ".join(lb[:2]) + ". " if len(lb) >= 2 else "") + "의견 예: " + " / ".join((x.get("view") or "")[:80] for x in (dg.get("views") or [])[:2]))
    # 3) 한 사람의 논리: 근거와 숫자가 가장 풍부한 영상 (출연자가 있는 영상 먼저)
    # 시장 얘기(종목·숫자)가 있는 영상 중에서 고른다
    rich = sorted([v for v in day_vs if v.get("stocks") or len(v.get("numbers") or []) >= 2],
                  key=lambda v: -(_vrich(v) + (6 if guest_names(v) else 0) + 2 * len(v.get("stocks") or [])))
    for v in rich[:3]:
        add("한 사람의 논리", f"{_vlabel(v)} — {v.get('title')}", [video_id(v.get("url") or "")], hint="이 영상 하나의 논리 흐름을 따라간다", lines=16, per=1)
    # 4) 갑자기 많이 나온 종목 (평소 하루 평균보다 크게 늘어난 것)
    d0 = datetime.date.fromisoformat(dates[0])
    span = max(1, len(dates))
    allv = list(videos) + read_json(ARCHIVE, [])
    base_from = (d0 - datetime.timedelta(days=prev_days * span)).isoformat()
    cnt_now, cnt_base, who = {}, {}, {}
    for v in allv:
        d = v.get("date") or ""
        names = {canon_stock(r[1]) for r in v.get("stocks") or [] if len(r) > 1 and r[1]}
        for n in names:
            if d in dates:
                cnt_now[n] = cnt_now.get(n, 0) + 1
                who.setdefault(n, []).append(video_id(v.get("url") or ""))
            elif base_from <= d < dates[0]:
                cnt_base[n] = cnt_base.get(n, 0) + 1
    surge = []
    for n, c in cnt_now.items():
        avg = cnt_base.get(n, 0) / prev_days
        if c >= 3 and c >= 3 * max(avg, 1):
            surge.append((c / max(avg, 1), n, c, avg))
    for _, n, c, avg in sorted(surge, reverse=True)[:2]:
        add("갑자기 많이 나온 종목", n, who.get(n, []), n, f"이번 {c}편 (평소 하루 {avg:.1f}편)", lines=6)
    # 4-2) 갑자기 많이 나온 지표 (유가, 금리, 환율 같은 것. 영상에서 언급된 숫자의 지표 이름 기준)
    SKIP_LB = {"기타", "주가", "주가 등락률", "등락률", "수익률", "기업 실적", "실적", "매출", "영업이익", "목표 주가", "목표가", "PER·PBR", "시가총액", "기업가치"}
    lb_now, lb_base, lb_who = {}, {}, {}
    for v in allv:
        d = v.get("date") or ""
        lbs = {n_[3] for n_ in v.get("numbers") or [] if len(n_) > 3 and n_[3] and n_[3] not in SKIP_LB}
        for lb in lbs:
            if d in dates:
                lb_now[lb] = lb_now.get(lb, 0) + 1
                lb_who.setdefault(lb, []).append(video_id(v.get("url") or ""))
            elif base_from <= d < dates[0]:
                lb_base[lb] = lb_base.get(lb, 0) + 1
    lsurge = []
    for lb, c in lb_now.items():
        avg = lb_base.get(lb, 0) / prev_days
        if c >= 3 and c >= 3 * max(avg, 1):
            lsurge.append((c / max(avg, 1), lb, c, avg))
    for _, lb, c, avg in sorted(lsurge, reverse=True)[:2]:
        add("갑자기 많이 나온 지표", lb, lb_who.get(lb, []), lb.split()[0], f"이번 {c}편 (평소 하루 {avg:.1f}편)", lines=6)
    # 5) 며칠째 이어지는 이야기: 최근 사흘 연속으로 여러 영상에서 나온 태그 (너무 흔한 태그는 뺀다)
    if span == 1:
        last3 = [(d0 - datetime.timedelta(days=i)).isoformat() for i in range(3)]
        tag_day = {}
        for v in videos:
            d = v.get("date") or ""
            if d in last3:
                for t in v.get("tags") or []:
                    if t and t not in TOPIC_GENERIC:
                        tag_day.setdefault(t, {}).setdefault(d, []).append(v)
        cont = sorted([(sum(len(x) for x in dd.values()), t, dd) for t, dd in tag_day.items()
                       if len(dd) == 3 and all(len(x) >= 2 for x in dd.values())], key=lambda x: -x[0])
        for _, t, dd in cont[:2]:
            ids = [video_id(x.get("url") or "") for d in sorted(dd) for x in dd[d][:2]]
            add("며칠째 이어지는 이야기", t, ids, t, "최근 사흘 연속으로 나온 이야기. 날짜별로 시선이 어떻게 바뀌었는지 본다", lines=6, per=6)
    # 같은 영상들로 겹치는 후보는 하나만 남긴다
    out, seen = [], []
    for p in pool:
        s = set(p["ids"])
        if any(len(s & q) >= max(2, len(s) * 0.8) for q in seen):
            continue
        seen.append(s)
        out.append(p)
    return out[:9]


def pool_for_prompt(pool, lines=None):
    """AI에 넘길 글감 목록 (번호를 붙이고 자료 분량을 맞춘다)"""
    res = []
    for i, p in enumerate(pool, 1):
        mats = p["자료"]
        if lines:
            mats = [{**m, "논리": [{**f, "내용": f["내용"][:2]} for f in m["논리"][:3]]} for m in mats]
        res.append({"번호": i, "종류": p["kind"], "주제": p["title"], "참고": p.get("hint", ""), "관련_영상": mats})
    return res


BLOG_TOPIC_PROMPT = """너는 주식 블로그를 운영하는 개인 투자자다. 아래 '글감'은 {span} 경제 유튜브 영상들에서 뽑은 주제 후보다.
후보마다 관련 영상의 실제 내용(누가, 무슨 근거로, 어떤 숫자로 말했는지)이 붙어 있다.

할 일
1. 편집자처럼 글감을 고른다. 기준: 개인 투자자가 검색해 보거나 궁금해할 만한가, 영상 내용 안에 풀어 쓸 근거(논리, 숫자, 조건)가 충분한가.
   좋은 순서대로 3개를 topics에 적는다. n은 글감 번호, title은 그 글감으로 쓸 블로그 제목 한 줄, why는 왜 읽을 만한지 공백 포함 40자 이내.
2. {which}

글의 원칙
- 종합 브리핑을 줄글로 옮기지 않는다. 한 주제만 깊게 판다. 다른 글감 얘기는 주제와 직접 이어질 때만 한 줄 쓴다.
- 구성은 정해진 순서가 없다. 이 주제에 맞게 정한다. 다만 겉핥기가 아니라 깊이가 있어야 한다: 출연자들이 어떤 근거·숫자·조건으로 그렇게 보는지 논리를 따라가고, 읽는 사람이 이 주제를 이해하는 데 필요한 것(배경, 반대 시각, 무엇이 확인되면 판단이 바뀌는지 등)을 그 주제에 맞는 만큼만 담는다.
- '한 사람의 논리' 글감이면 그 사람이 영상에서 펼친 이야기 순서를 따라가며 풀어 준다. '반대했다', '혼자 강세론' 같은 딱지로 요약하지 않는다.
- 출연자 이름과 채널은 써도 된다(예: '삼프로TV에 나온 박병창 대표는'). 자료에서 누가 말했는지 알 수 없는 말은 특정인에게 붙이지 않는다.
- 숫자·가격·날짜·비율은 글감 자료에 있는 것만 쓴다. 자료에 없는 숫자는 절대 만들지 않는다.
- 운영자가 직접 생각을 채울 자리를 '(여기에 내 생각: ~)' 모양의 한 줄로 1~2곳 남긴다. ~에는 그 자리에서 무엇을 쓰면 좋을지 짧게 적는다(예: '(여기에 내 생각: 5,500을 저항으로 보는지)').
  자리는 글 흐름에 맞춰 정한다. 도입부일 수도, 양쪽 논리를 다 보여 준 뒤일 수도, 글 끝일 수도 있다. 매번 같은 자리에 두지 않는다. 그 자리 앞뒤 문장은 운영자 생각이 들어가도 자연스럽게 이어지게 쓴다.
- 소제목은 글이 길어 읽기 편하게 나눌 필요가 있을 때만 '■ '로 시작하는 한 줄로 넣는다. 개수는 정하지 않는다. 틀에 박힌 소제목('■ 다들 한 얘기', '■ 내 생각') 말고 내용을 말하는 소제목으로.
- Market Raven은 글 안에서 한 번만 자연스럽게 꺼낸다. 예: '나는 요즘 경제 유튜브 수십 편을 요약해서 모아 보는 Market Raven이라는 사이트를 만들어 쓰는데, 이 얘기가 오늘 유난히 많이 걸렸다.' 그 문장 근처나 글 끝에 이 주소를 한 번 붙인다: {link}
- '유튜브', '유튜브들', '경제 유튜브'라는 말을 억지로 끼워 넣지 않는다. 내용이 유튜브 영상에서 나왔더라도 글의 주어는 이야기 자체로 둔다(종목, 지표, 사건, 필요하면 출연자 이름). 그리고 '한쪽은 ~, 다른 쪽은 ~'처럼 의견을 양쪽으로 나눠 늘어놓는 모양을 기본으로 쓰지 않는다. 엇갈린 시각을 다룰 때도 매번 다른 방식으로 자연스럽게 녹인다. 이 말은 정말 필요할 때만, Market Raven을 소개하는 대목 말고는 거의 쓰지 않는다 쓴다.
- 특정 종목을 사거나 팔라고 권하지 않는다.

말투
- '~이다', '~했다' 체. 혼자 정리하는 독백 느낌. 존댓말 금지.
- 사람이 쓴 듯한 자연스러운 표현('~같다', '~라고 생각한다'). 쉬운 말, 짧은 문장.
- AI 티가 나는 표현('주목할 만하다', '시사점', '~할 것으로 보인다', '결론적으로', '입을 모았다', '단단하게 받쳐', '깔끔하게 정리') 금지. 이모지·해시태그 금지.
- 자료 문장을 그대로 베끼지 않고 내 말로 풀어 쓴다.

- body는 빈 줄로 문단을 나눈다. 길이는 공백 포함 {length}.
- title은 주제 키워드를 앞에 둔다(예: '삼성전자 20만원 앞에서 의견이 갈린 이유'). 날짜는 넣지 않거나 맨 뒤에 짧게. '충격', '총정리', '필독' 같은 낚시 문구 금지.

글감(JSON):
"""


def blog_topic_schema():
    from pydantic import BaseModel

    class Topic(BaseModel):
        n: int
        title: str
        why: str

    class Blog(BaseModel):
        topics: list[Topic]
        title: str
        body: str
    return Blog


def blog_from_topics(pool, span, link, length, force_n=0):
    """글감 목록으로 블로그 글 하나를 쓴다. force_n이 있으면 그 글감으로 쓴다."""
    which = (f"{force_n}번 글감 하나로만 블로그 글을 쓴다(운영자가 고른 글감이다). topics는 그대로 좋은 순서 3개를 적는다." if force_n
             else "topics의 첫 번째 글감 하나로만 블로그 글을 쓴다.")
    tpl = BLOG_TOPIC_PROMPT.replace("{span}", span).replace("{which}", which).replace("{link}", link).replace("{length}", length)
    out = call_json(tpl + json.dumps(pool_for_prompt(pool), ensure_ascii=False), blog_topic_schema,
                    "BLOG_MODELS", "gemini-3.6-flash,gemini-3.5-flash,gemini-4-hydrogen,gemini-3.7-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite", 180)
    out, _ = fix_names(out)
    return out


def blog_send(state, label, out, pool, key_date, force_n=0):
    """블로그 초안 메시지: 쓴 글 + 다른 글감 (봇에 '블로그: 2'처럼 보내면 그 글감으로 다시 받는다)"""
    tops = [t for t in (out.get("topics") or []) if isinstance(t.get("n"), int) and 1 <= t["n"] <= len(pool)]
    used = force_n or (tops[0]["n"] if tops else 1)
    head = f"[블로그 초안 · {label} · {key_date}]\n글감: {pool[used - 1]['title']} ({pool[used - 1]['kind']})"
    text = f"{head}\n\n제목: {(out.get('title') or '').strip()}\n\n{(out.get('body') or '').strip()}"
    others = [t for t in tops if t["n"] != used][:3]
    alt = ("[다른 글감]\n" + "\n".join(f"{t['n']}. {t['title']} — {t['why']}" for t in others) if others else "[다른 글감]")
    alt += ("\n\n다른 글감으로 받으려면 봇에 '블로그: 2'처럼 번호를, 직접 정하려면 '블로그: 삼성전자'처럼 주제를 보내면 된다."
            "\n(다음 자동 실행 때 그 주제로 다시 보낸다)")
    state.setdefault("blog_pool", {})[key_date] = {"titles": [[p["kind"], p["title"]] for p in pool], "label": label}
    for k in sorted(state["blog_pool"])[:-6]:
        state["blog_pool"].pop(k, None)
    ok = all(tg_send(text[i:i + 3800]) for i in range(0, len(text), 3800))
    tg_send(alt)
    return ok


# ---------- 블로그용 주간 결산 초안 (운영자 전용, 토요일 저녁 텔레그램) ----------
BLOG_PROMPT = """너는 주식 블로그를 운영하는 개인 투자자다. 아래 자료는 이번 주 여러 경제 유튜브 영상을 종합한 주간 브리핑이다.
이 자료로 네이버·티스토리 블로그에 올릴 '이번 주 경제 유튜브 결산' 글을 JSON으로 써라.

말투
- '~이다', '~했다' 체. 혼자 한 주를 돌아보며 정리하는 독백 느낌으로 쓴다. 존댓말 금지.
- 사람이 쓴 듯한 자연스러운 표현을 쓴다('~같다', '~라고 생각한다', '~인 것 같다'). 쉬운 말로 쓰고, 문장은 짧게 끊는다.
- AI가 쓴 티가 나는 표현(예: '주목할 만하다', '시사점', '~할 것으로 보인다', '결론적으로') 금지. 이모지, 해시태그 금지.
- 자료의 문장을 그대로 베끼지 말고 자기 말로 풀어 쓴다(사이트 글과 같은 문장이 되면 안 된다).

구성 (body는 빈 줄로 문단을 나누고, 소제목은 '■ '로 시작하는 한 줄로 쓴다)
1. 도입 2~3문장: 이번 주 장이 어땠는지 한마디로, 경제 유튜브 몇 편을 봤는지.
2. ■ 이번 주 다들 한 얘기: 반복해서 나온 주제 2~3개를 하나씩 짧은 문단으로.
3. ■ 의견이 갈린 지점: 엇갈린 시각이 있으면 '한쪽은 ~, 다른 쪽은 ~' 식으로. 채널 이름은 써도 된다.
4. ■ 많이 언급된 종목: 종목 3~5개와 왜 자주 나왔는지 한 줄씩.
5. ■ 다음 주에 볼 것: 자료에 나온 일정이나 변수가 있으면 2~3개. 없으면 이 소제목은 빼라.
6. ■ 내 생각: 이 소제목 아래에는 '(여기에 내 생각을 적는다)' 한 줄만 쓴다. 운영자가 직접 채운다.
7. 마지막 문단: 채널별로 누가 뭐라고 했는지는 Market Raven에 정리해 뒀다는 한 문장과 이 주소: {link}

- 특정 종목을 사거나 팔라고 권하지 않는다. 유튜버들이 이렇게 봤다는 전달자 입장을 지킨다.
- body 길이는 공백 포함 1500~2200자.
- title은 검색에 잘 걸리게 날짜와 핵심 키워드를 넣은 한 줄(예: '11월 셋째 주 경제 유튜브 결산 | 앤트로픽 상장, 외국인 매도').

자료(JSON):
"""


def blog_schema():
    from pydantic import BaseModel

    class Blog(BaseModel):
        title: str
        body: str
    return Blog


BLOG_DAY_PROMPT = """너는 주식 블로그를 운영하는 개인 투자자다. 아래 자료는 오늘 여러 경제 유튜브 영상을 종합한 일간 브리핑이다.
이 자료로 네이버 블로그에 올릴 '오늘 경제 유튜브 정리' 글을 JSON으로 써라.

말투
- '~이다', '~했다' 체. 하루 장을 마치고 혼자 정리하는 독백 느낌으로 쓴다. 존댓말 금지.
- 사람이 쓴 듯한 자연스러운 표현을 쓴다('~같다', '~라고 생각한다'). 쉬운 말로, 문장은 짧게 끊는다.
- AI가 쓴 티가 나는 표현('주목할 만하다', '시사점', '~할 것으로 보인다', '결론적으로') 금지. 이모지, 해시태그 금지.
- 자료의 문장을 그대로 베끼지 말고 자기 말로 풀어 쓴다. 무엇이(회사, 지표, 정책) 어떤지 주어를 분명히 쓴다.

구성 (body는 빈 줄로 문단을 나누고, 소제목은 '■ '로 시작하는 한 줄로 쓴다)
1. 도입 2~3문장: 오늘 장 분위기를 한마디로, 경제 유튜브 몇 편을 봤는지.
2. ■ 오늘 다들 한 얘기: 공통된 시각이나 핵심 주제 2개를 짧은 문단으로.
3. ■ 의견이 갈린 지점: 엇갈린 시각 1~2개를 '한쪽은 ~, 다른 쪽은 ~' 식으로. 채널 이름과 출연자는 써도 된다.
4. ■ 오늘 많이 나온 종목: 종목 2~4개와 왜 나왔는지 한 줄씩. 자료에 없으면 이 소제목은 뺀다.
5. ■ 내 생각: 이 소제목 아래에는 '(여기에 내 생각을 적는다)' 한 줄만 쓴다. 운영자가 직접 채운다.
6. 마지막 문단: 영상별로 누가 뭐라고 했는지는 Market Raven에 정리해 뒀다는 한 문장과 이 주소: {link}

- 특정 종목을 사거나 팔라고 권하지 않는다. 유튜버들이 이렇게 봤다는 전달자 입장을 지킨다.
- body 길이는 공백 포함 800~1200자.
- title은 검색에 잘 걸리게 날짜와 핵심 키워드를 넣은 한 줄(예: '11월 23일 증시 정리 | 블랙먼데이, 증안펀드 효과 두고 엇갈린 유튜브').

자료(JSON):
"""


def blog_day_draft(state, force=False, videos=None):
    """평일 밤(21~23시), 그날 영상이 거의 다 모인 뒤에 '한 주제' 블로그 초안을 보낸다. 올릴지는 운영자가 정한다.
    운영자가 봇에 '블로그: 2'(다른 글감 번호)나 '블로그: 삼성전자'(직접 정한 주제)를 보내면 다음 실행 때 그걸로 다시 보낸다."""
    if not tg_ok():
        return
    now = datetime.datetime.now(KST)
    today = now.date().isoformat()
    req = state.get("blog_req") or {}
    has_req = bool(req.get("q")) and req.get("date") == today
    if not force and not has_req and not (now.weekday() < 5 and 21 <= now.hour < 24):
        return
    sent = state.setdefault("blog_day", {})
    if sent.get(today) and not force and not has_req:
        return
    videos = videos if videos is not None else load()
    briefs = {b_["date"]: b_ for b_ in load_briefs()}
    b = briefs.get(today)
    if not has_req and (not b or (b.get("count") or 0) < 4):
        print("블로그 일간 초안: 오늘 브리핑이 아직 없거나 영상이 적어서 건너뛴다")
        return
    q = (req.get("q") or "").strip() if has_req else ""
    force_n = int(q) if q.isdigit() else 0
    pool = topic_pool([today], videos, briefs, want="" if (force_n or not q) else q)
    if not pool:
        print("블로그 일간 초안: 글감을 찾지 못했다" + (f" ('{q}')" if q else ""))
        if q:
            tg_send(f"'{q}' 주제로 오늘 영상에서 찾은 내용이 없어서 블로그 초안을 만들지 못했다.")
            state.pop("blog_req", None)
        return
    if force_n > len(pool):
        force_n = 0
    try:
        out = blog_from_topics(pool, "오늘", f"{SITE_URL_}/brief/{today}/", "1200~1800자", force_n if q else 0)
    except Exception as e:
        print(f"블로그 일간 초안 만들기 실패: {str(e)[:120]}")
        return
    try:
        if blog_send(state, "일간" + (f" · 요청: {q}" if q else ""), out, pool, today, force_n if q else 0):
            sent[today] = True
            state.pop("blog_req", None)
            for k in sorted(sent)[:-20]:
                sent.pop(k, None)
            print("블로그 일간 초안을 텔레그램으로 보냈다")
    except Exception as e:
        print(f"블로그 일간 초안 보내기 실패: {str(e)[:120]}")


def blog_draft(state, force=False, videos=None):
    """토요일 저녁, 이번 주의 '한 주제' 블로그 초안 (주간 결산도 브리핑을 줄글로 옮기지 않고 한 주제를 깊게 판다)"""
    if not tg_ok():
        return
    now = datetime.datetime.now(KST)
    today = now.date().isoformat()
    if not force and not (now.weekday() == 5 and 18 <= now.hour < 23):
        return
    ws = week_start(today).isoformat()
    sent = state.setdefault("blog", {})
    if sent.get(ws) and not force:
        return
    videos = videos if videos is not None else load()
    briefs = {b_["date"]: b_ for b_ in load_briefs()}
    dates = sorted({v.get("date") for v in videos if ws <= (v.get("date") or "") <= today})
    if not dates:
        print("블로그 초안: 이번 주 영상이 아직 없다")
        return
    pool = topic_pool(dates, videos, briefs)
    if not pool:
        print("블로그 초안: 이번 주 글감을 찾지 못했다")
        return
    has_w = any(x.get("week") == ws for x in load_weekly())
    try:
        out = blog_from_topics(pool, "이번 주", f"{SITE_URL_}/week/{ws}/" if has_w else f"{SITE_URL_}/brief/", "1500~2200자")
    except Exception as e:
        print(f"블로그 초안 만들기 실패: {str(e)[:120]}")
        return
    try:
        if blog_send(state, "주간", out, pool, ws):
            sent[ws] = True
            for k in sorted(sent)[:-20]:
                sent.pop(k, None)
            print("블로그 주간 초안을 텔레그램으로 보냈다")
    except Exception as e:
        print(f"블로그 초안 보내기 실패: {str(e)[:120]}")


def load_briefs():
    return _load_briefs_file()[0]


def load_weekly():
    return _load_briefs_file()[1]


def save_briefs(briefs):
    w = load_weekly()
    _save_briefs_file(sorted(briefs, key=lambda b: b["date"], reverse=True)[:cfg("BRIEF_KEEP", 60)], w)


def save_weekly(weekly):
    b = load_briefs()
    _save_briefs_file(b, sorted(weekly, key=lambda x: x["week"], reverse=True)[:26])


def put_brief(brief):
    briefs = [b for b in load_briefs() if b["date"] != brief["date"]]
    briefs.append(brief)
    save_briefs(briefs)


def update_briefs(state, videos):
    """영상이 충분히 모인 날의 브리핑을 만들거나 새 영상이 늘면 다시 만든다. 한 번 실행에 한 개만 만든다."""
    if not cfg("BRIEF", 1):
        return
    today = datetime.datetime.now(KST).strftime("%Y-%m-%d")
    state.setdefault("brief_final", {})
    by_date = {b["date"]: b for b in load_briefs()}
    groups = {}
    for v in videos:
        groups.setdefault(v["date"], []).append(v)
    min_videos, min_new = cfg("BRIEF_MIN_VIDEOS", 3), cfg("BRIEF_MIN_NEW", 3)
    for date in sorted(groups, reverse=True)[:3]:
        vids, b = groups[date], by_date.get(date)
        n, prev = len(vids), (b["count"] if b else 0)
        if n < min_videos:
            continue
        final_due = date < today and not state["brief_final"].get(date) and n > prev
        if not (b is None or n - prev >= min_new or final_due):
            continue
        print(f"종합 브리핑 만드는 중: {date} (영상 {n}편)")
        try:
            put_brief(build_brief(date, vids))
        except Exception as e:
            print(f"  브리핑 실패: {str(e)[:200]}")
            continue
        if date < today:
            state["brief_final"][date] = True
        print("  브리핑 완료")
        return


def force_brief(date):
    if not os.environ.get("GEMINI_API_KEY"):
        print("GEMINI_API_KEY가 없다.")
        return 1
    videos = load()
    date = date or max((v["date"] for v in videos), default="")
    vids = [v for v in videos if v["date"] == date]
    if not vids:
        print(f"{date}에 올라온 영상이 없어서 브리핑을 만들 수 없다.")
        return 0
    try:
        put_brief(build_brief(date, vids))
        print(f"브리핑 완료: {date} (영상 {len(vids)}편)")
    except Exception as e:
        print(f"브리핑 실패: {str(e)[:200]}")
    return 0


# ---------- 주간 브리핑: 일간 브리핑들을 모아 한 주의 흐름을 정리 ----------
WEEK_PROMPT = """너는 한 주 동안의 일간 브리핑들을 모아 '주간 브리핑'을 쓰는 편집자다. 아래 JSON에는 하루 단위 브리핑(days)과, 그 주 영상들에서 언급된 종목 표(stocks)가 있다. 규칙대로 JSON으로 답해라.

규칙
- 문장은 짧게 쓴다. 한 문장에 정보를 여러 개 이어 붙이지 않는다. 문체는 '~다'로 통일한다.
- 입력에 있는 내용만 쓴다. 네가 아는 정보로 사실 여부를 판단하거나 내용을 보태지 않는다. 특정 종목을 사거나 팔라고 권하는 표현은 쓰지 않는다.
- headline: 이번 주 흐름을 공백 포함 45자 안팎의 짧은 한 문장으로 쓴다.
- keypoints: 이번 주 핵심 3~4줄. 각 줄은 공백 포함 40자 안팎의 짧은 문장 하나다.
- flow: 날짜별로 하루 한 줄. date는 입력의 날짜 그대로, point는 40자 안팎의 짧은 문장.
- recurring: 이틀 이상에 걸쳐 이어서 나온 주제 2~4개. title은 짧게, summary는 두 문장 이내, dates는 입력의 날짜 2개 이상.
- stocks: 입력 stocks 표에 있는 종목만. name은 표의 이름 그대로, note는 그 주에 이 종목에 대한 언급이 어떻게 이어졌는지 한 문장.

입력(JSON):
"""


def weekly_schema():
    from pydantic import BaseModel

    class Flow(BaseModel):
        date: str
        point: str

    class Rec(BaseModel):
        title: str
        summary: str
        dates: list[str]

    class SNote(BaseModel):
        name: str
        note: str

    class Week(BaseModel):
        headline: str
        keypoints: list[str]
        flow: list[Flow]
        recurring: list[Rec]
        stocks: list[SNote]

    return Week


def build_weekly(ws, days, videos):
    end = (datetime.date.fromisoformat(ws) + datetime.timedelta(days=6)).isoformat()
    in_week = [v for v in videos if ws <= v.get("date", "") <= end]
    table = {}
    for v in in_week:
        vid = video_id(v["url"])
        for row in v.get("stocks") or []:
            k = norm_name(row[1])
            if k:
                t = table.setdefault(k, {"name": row[1], "vids": set(), "days": set()})
                t["vids"].add(vid)
                t["days"].add(v["date"])
    multi = [t for t in table.values() if len(t["vids"]) >= 2]
    ranked = sorted(multi or sorted(table.values(), key=lambda t: -len(t["vids"]))[:3], key=lambda t: -len(t["vids"]))[:8]
    payload = {
        "days": [{"date": b["date"], "headline": b.get("headline", ""), "keypoints": b.get("keypoints") or [b.get("overview", "")],
                  "themes": [{"title": t["title"], "summary": t["summary"]} for t in b.get("themes", [])],
                  "disagreements": [d["topic"] for d in b.get("disagreements", [])]} for b in days],
        "stocks": [{"name": t["name"], "videos": len(t["vids"]), "days": sorted(t["days"])} for t in ranked],
    }
    data = call_json(WEEK_PROMPT + json.dumps(payload, ensure_ascii=False), weekly_schema,
                     "BRIEF_MODELS", "gemini-3.6-flash,gemini-3.5-flash,gemini-4-hydrogen,gemini-3.7-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite", 240)
    dates = [b["date"] for b in days]

    def txt(x):
        return (x or "").strip()

    def nd(x):
        """모델이 날짜를 '11.13', '11월 13일', '2026/11/13'처럼 써도 입력 날짜로 맞춘다."""
        nums = re.findall(r"\d+", str(x or ""))
        for d in dates:
            y, m, dd = d.split("-")
            if nums[-3:] == [y, m, dd] or [n.zfill(2) for n in nums[-2:]] == [m, dd]:
                return d
        return None

    kp = [txt(x) for x in data.get("keypoints") or [] if txt(x)][:4]
    flow = [{"date": nd(f.get("date")), "point": txt(f.get("point"))} for f in data.get("flow") or [] if nd(f.get("date")) and txt(f.get("point"))]
    flow.sort(key=lambda f: f["date"])
    rec = []
    for r in data.get("recurring") or []:
        ds = sorted({nd(d) for d in r.get("dates") or [] if nd(d)})
        if txt(r.get("title")) and txt(r.get("summary")) and len(ds) >= 2:
            rec.append({"title": txt(r["title"]), "summary": txt(r["summary"]), "dates": ds})
    names = {norm_name(t["name"]): t for t in ranked}
    stocks = []
    for x in data.get("stocks") or []:
        t = names.get(norm_name(x.get("name")))
        if t and txt(x.get("note")):
            stocks.append({"name": t["name"], "videos": len(t["vids"]), "days": sorted(t["days"]), "note": txt(x["note"])})
    stocks.sort(key=lambda x: -x["videos"])
    if not txt(data.get("headline")) or not kp or not (flow or rec):
        raise ValueError(f"주간 브리핑 결과가 부족하다 (헤드라인 {'있음' if txt(data.get('headline')) else '없음'}, 핵심 줄 {len(kp)}개, 흐름 {len(flow)}개, 반복 주제 {len(rec)}개)")
    return {"week": ws, "end": end, "days": dates, "sig": [f"{b['date']}:{b['count']}" for b in days],
            "gen_date": datetime.datetime.now(KST).strftime("%Y-%m-%d"), "videos": len(in_week),
            "headline": txt(data["headline"]), "keypoints": kp, "flow": flow, "recurring": rec[:4], "stocks": stocks[:8]}


def update_weekly(videos, force_date=None):
    if not force_date and not cfg("WEEKLY", 1):
        return
    briefs, weekly = load_briefs(), load_weekly()
    groups = {}
    for b in briefs:
        groups.setdefault(week_start(b["date"]).isoformat(), []).append(b)
    today = datetime.datetime.now(KST).strftime("%Y-%m-%d")
    cur_week = week_start(today).isoformat()
    min_days = 1 if force_date else cfg("WEEKLY_MIN_DAYS", 3)
    targets = [week_start(force_date).isoformat()] if force_date else sorted(groups, reverse=True)[:2]
    for ws in targets:
        days = sorted(groups.get(ws, []), key=lambda b: b["date"])
        if len(days) < min_days:
            continue
        sig = [f"{b['date']}:{b['count']}" for b in days]
        cur = next((w for w in weekly if w["week"] == ws), None)
        if not force_date and cur:
            if cur.get("sig") == sig:
                continue
            if ws == cur_week and cur.get("gen_date") == today:
                continue  # 진행 중인 주는 하루에 한 번만 다시 만든다
        print(f"주간 브리핑 만드는 중: {ws} 주 (일간 브리핑 {len(days)}개)")
        try:
            w = build_weekly(ws, days, videos)
        except Exception as e:
            print(f"  주간 브리핑 실패: {str(e)[:200]}")
            continue
        if cur and cur.get("next"):
            w["next"] = cur["next"]  # 주말에 붙인 '다음 주 볼 것'은 다시 만들어도 남긴다
        weekly = [x for x in weekly if x["week"] != ws] + [w]
        save_weekly(weekly)
        print("  주간 브리핑 완료")
        return


NEXT_PROMPT = """아래는 다음 주 주요 일정('다음주_일정', 확정된 공식 일정)과, 주말에 올라온 경제 유튜브 영상에서 '다음 주'와 관련된 내용('다음주_단서')이다.
주간 브리핑 페이지의 '다음 주 볼 것' 칸에 넣을 내용을 써라.
- events: 유튜브 단서에 나온 다음 주 일정 중 '다음주_일정'에 없는 것(기업 실적 발표, 지표 발표, 행사 등). 날짜가 단서에 분명히 있을 때만 넣는다. day는 '12월 3일(수)'처럼, what은 공백 포함 30자 이내. 없으면 빈 목록. 지어내지 않는다.
- watch: 유튜브들이 다음 주에 확인해야 한다고 꼽은 변수 2~4개. title은 공백 포함 20자 이내(무엇이 어떤지 주어를 분명히, 예: '외국인 매수가 이어지는지'), why는 왜 중요한지 공백 포함 60자 안팎 한 문장. 문체는 '~다'.
자료(JSON):
"""


def next_schema():
    from pydantic import BaseModel

    class Ev(BaseModel):
        day: str
        what: str

    class W(BaseModel):
        title: str
        why: str

    class Out(BaseModel):
        events: list[Ev]
        watch: list[W]
    return Out


NEXT_CUE = re.compile(r"다음\s?주|이번\s?주|예정|발표|회의|FOMC|CPI|PCE|고용|실적|만기|금통위|연준|파월|의장|지표|일정|변수|지켜|확인|관건|분수령|이벤트|선거|정상회담|상장|IPO")


def update_week_next(videos):
    """토·일에 이번 주 주간 브리핑에 '다음 주 볼 것'(공식 일정 + 유튜브가 꼽은 변수)을 붙인다. 주말 영상이 3편 늘 때마다 다시 만든다."""
    now = datetime.datetime.now(KST)
    if now.weekday() < 5:
        return
    ws = week_start(now.date().isoformat()).isoformat()
    weekly = load_weekly()
    w = next((x for x in weekly if x.get("week") == ws), None)
    if not w:
        return
    sat = (week_start(now.date().isoformat()) + datetime.timedelta(days=5)).isoformat()
    src = [v for v in videos if (v.get("date") or "") >= sat]
    old = w.get("next") or {}
    if old and len(src) < (old.get("n") or 0) + 3:
        return
    clues = []
    for v in src[:30]:
        ss = [it[1] for pt in (v.get("parts") or []) for it in (pt.get("items") or []) if len(it) > 1 and NEXT_CUE.search(it[1] or "")]
        if ss or NEXT_CUE.search(v.get("conclusion") or ""):
            clues.append({"채널": v.get("channel"), "결론": v.get("conclusion"), "다음주_관련": ss[:4]})
    nmon = week_start(now.date().isoformat()) + datetime.timedelta(days=7)
    cal = week_calendar(nmon)
    watch, events = [], []
    if clues:
        try:
            out = call_json(NEXT_PROMPT + json.dumps({"다음주_일정": cal, "다음주_단서": clues}, ensure_ascii=False), next_schema, "THREADS_MODELS",
                            "gemini-3.6-flash,gemini-3.5-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite", 120)
            out, _ = fix_names(out)
            watch = [x for x in out.get("watch") or [] if (x.get("title") or "").strip()][:4]
            events = [x for x in out.get("events") or [] if (x.get("what") or "").strip() and (x.get("day") or "").strip()][:5]
        except Exception as e:
            print(f"다음 주 볼 것 만들기 실패: {str(e)[:120]}")
            return
    w["next"] = {"week": nmon.isoformat(), "schedule": cal, "events": events, "watch": watch, "n": len(src),
                 "at": now.strftime("%Y-%m-%dT%H:%M")}
    save_weekly(weekly)
    print(f"주간 브리핑에 '다음 주 볼 것'을 붙였다 (일정 {len(cal) + len(events)}개, 변수 {len(watch)}개)")


def force_weekly(date):
    if not os.environ.get("GEMINI_API_KEY"):
        print("GEMINI_API_KEY가 없다.")
        return 1
    briefs = load_briefs()
    date = date or max((b["date"] for b in briefs), default="")
    if not date:
        print("일간 브리핑이 아직 없어서 주간 브리핑을 만들 수 없다. 먼저 '브리핑'을 실행해라.")
        return 0
    update_weekly(load(), force_date=date)
    return 0


# ---------- 이벤트 질문 페이지 (events.json): 'FOMC, 유튜브는 어떻게 보나' 같은 큰 일정 하나를 모아 본다 ----------
# 새 이벤트는 아래 목록에 한 줄 추가하면 된다. when은 발표 시각(한국 시간), start부터 언급을 모은다.
EVENTS = [
    {"slug": "fomc-2026-12", "title": "12월 FOMC", "question": "12월 FOMC, 경제 유튜브는 금리를 어떻게 보나",
     "when": "2026-12-10T04:00", "when_text": "12월 10일(목) 새벽 4시 발표 · 워시 의장 기자회견 4시 30분 (한국 시간)",
     "start": "2026-11-15", "until": "2026-12-17",
     # 한국은행 금리 얘기가 섞이지 않게 미국 연준을 가리키는 말만 찾는다
     "kw": r"FOMC|연준|파월|워시|점도표|연방기금|페드워치|Fed\b|미국\s?(기준)?금리"},
]
EVENTS_FILE = ROOT / "events.json"

EVENT_PROMPT = """아래는 경제 유튜브 영상들에서 '{title}'과 관련해 나온 말을 영상별로 모은 것이다. n은 영상 번호, who는 채널(출연자)이다.
미국 연준과 관계없는 말(한국은행 금통위 등)은 무시한다. {phase}
- summary: 유튜브들이 이 일정을 어떻게 보는지 두 문장(공백 포함 90자 안팎). 사실을 단정하지 말고 '~라는 시각이 많다'처럼 유튜브의 시각으로 쓴다.
- expect: {expect_rule} 입장마다 label(공백 포함 12자 이내), refs(그렇게 본 영상 n들), note(이 입장을 한 문장으로, 공백 포함 50자 안팎). 2~4개. 해당하는 말이 없는 영상은 넣지 않는다.
  reasons: 이 입장의 근거 2~3개. 읽는 사람이 '왜 그렇게 보는지'를 알 수 있게, 서로 다른 영상에서 하나씩 고른다. 각각:
    ref(그 말을 한 영상 n, refs 안에 있어야 한다), t(그 말 앞에 붙은 [분:초], 없으면 빈 문자열), text(그 영상이 든 구체적인 근거·논리·숫자를 한 문장, 공백 포함 45~75자).
    text는 '~라서 ~라고 본다'처럼 근거와 결론이 함께 보이게 쓴다. note와 같은 말을 되풀이하지 않는다. 자료의 '말'에 있는 내용만 쓴다.
- impact: 증시에 어떻게 작용한다고 보는지 입장별로 묶는다(예: '이미 반영돼 영향 제한', '불확실성 해소로 반등', '추가 하락 위험'). 2~3개. 같은 방식(reasons 포함).
- watch: {watch_rule} 2~4개, 각 한 문장(공백 포함 40자 안팎).
자료에 없는 숫자·확률은 지어내지 않는다. 같은 영상이 여러 입장에 들어가지 않게 한다.

자료:
"""


def event_schema():
    from pydantic import BaseModel

    class Reason(BaseModel):
        ref: int
        t: str
        text: str

    class Grp(BaseModel):
        label: str
        refs: list[int]
        note: str
        reasons: list[Reason]

    class EventDigest(BaseModel):
        summary: str
        expect: list[Grp]
        impact: list[Grp]
        watch: list[str]
    return EventDigest


def event_mentions(ev, videos):
    """이 이벤트와 관련된 말이 나온 영상: [(영상, [(시각, 문장)…])] 최신순"""
    kw = re.compile(ev["kw"], re.I)
    out = []
    for v in videos:
        d = v.get("date") or ""
        if v.get("news") or d < ev["start"] or d > ev.get("until", "9999"):
            continue
        hits = [("", v.get("conclusion"))] if kw.search(v.get("conclusion") or "") else []
        hits += [(it[0], it[1]) for pt in v.get("parts") or [] for it in pt.get("items") or [] if len(it) > 1 and kw.search(it[1] or "")]
        if hits:
            out.append((v, hits[:6]))
    out.sort(key=lambda x: (x[0].get("ts") or x[0].get("date") or ""), reverse=True)
    return out


def update_event_digests(videos):
    """이벤트마다 관련 언급을 AI로 묶는다 (발표 전: 예상 / 발표 뒤: 받아들인 방식). 새 언급이 생기면 6시간에 한 번 다시 만든다."""
    allv = list(videos)
    seen = {video_id(v.get("url") or "") for v in allv}
    allv += [v for v in read_json(ARCHIVE, []) if video_id(v.get("url") or "") not in seen]
    data = read_json(EVENTS_FILE, {})
    now = datetime.datetime.now(KST)
    now_s = now.strftime("%Y-%m-%dT%H:%M")
    gap_s = (now - datetime.timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M")
    for ev in EVENTS:
        d = data.setdefault(ev["slug"], {})
        d["conf"] = ev
        if now_s > ev.get("until", "9999") + "T23:59":
            continue
        ms = event_mentions(ev, allv)
        for phase in ("before", "after"):
            if phase == "after" and now_s < ev["when"]:
                continue
            sel = [(v, h) for v, h in ms if ((v.get("ts") or v.get("date") + "T00:00") < ev["when"]) == (phase == "before")][:40]
            if len(sel) < 3:
                continue
            ids = sorted(video_id(v.get("url") or "") for v, _ in sel)
            old = d.get(phase) or {}
            if old.get("v") == 2 and (old.get("ids") == ids or (old.get("at") or "") > gap_s):  # v2: 입장별 근거(reasons)가 생긴 형식
                continue
            rows = [{"n": i, "날짜": v.get("date"), "who": who_of(video_id(v.get("url") or ""), {video_id(v.get("url") or ""): v}),
                     "말": [(f"[{tm_}] " if tm_ else "") + t for tm_, t in h]} for i, (v, h) in enumerate(sel)]
            if phase == "before":
                ph, er, wr = ("아직 발표 전이다.", "결정 자체를 어떻게 예상하는지 입장별로 묶는다(예: '0.25%p 인상', '동결', '0.5%p 인상').",
                              "발표 때 무엇을 봐야 한다고 했는지")
            else:
                ph, er, wr = ("이미 발표가 끝났다. 아래는 발표 뒤에 올라온 영상이다.", "발표 결과를 어떻게 받아들였는지 입장별로 묶는다(예: '예상대로', '생각보다 매파적', '비둘기파적').",
                              "발표 뒤 앞으로 무엇을 봐야 한다고 했는지")
            prompt = EVENT_PROMPT.replace("{title}", ev["title"]).replace("{phase}", ph).replace("{expect_rule}", er).replace("{watch_rule}", wr)
            print(f"이벤트 정리 중: {ev['title']} ({'발표 전' if phase == 'before' else '발표 뒤'}, 영상 {len(sel)}편)")
            try:
                out = call_json(prompt + json.dumps(rows, ensure_ascii=False), event_schema, "STOCK_MODELS",
                                "gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-3.6-flash", 120)
            except Exception as e:
                print(f"  이벤트 정리 실패: {str(e)[:120]}")
                continue
            vid = [video_id(v.get("url") or "") for v, _ in sel]
            ok_ = lambda i: isinstance(i, int) and 0 <= i < len(vid)
            rsn = lambda rs: [{"id": vid[r["ref"]], "t": (r.get("t") or "").strip("[] "), "text": (r.get("text") or "").strip()}
                              for r in rs or [] if ok_(r.get("ref")) and (r.get("text") or "").strip()][:3]
            grp = lambda xs: [{"label": (g.get("label") or "").strip(), "note": (g.get("note") or "").strip(),
                               "ids": [vid[i] for i in dict.fromkeys(g.get("refs") or []) if ok_(i)], "reasons": rsn(g.get("reasons"))}
                              for g in xs or [] if (g.get("label") or "").strip()]
            d[phase] = {"summary": (out.get("summary") or "").strip(), "expect": grp(out.get("expect"))[:4], "impact": grp(out.get("impact"))[:3],
                        "watch": [w.strip() for w in out.get("watch") or [] if (w or "").strip()][:4], "ids": ids, "at": now_s, "v": 2}
    write_json(EVENTS_FILE, data)


# ---------- 종목 종합 (stocks.js): 여러 영상에서 나온 종목 이야기를 한 번에 정리 ----------
STOCKS = ROOT / "stocks.js"
STOCK_PROMPT = """너는 경제 유튜브 영상들에서 한 종목에 대해 나온 말들을 모아 정리하는 편집자다. 아래 JSON은 종목 이름과, 날짜·채널별 언급(mentions)이다. 규칙대로 JSON으로 답해라.

규칙
- 문체는 '~다'로 통일하고 문장은 짧게 쓴다.
- 입력에 있는 내용만 쓴다. 네가 아는 정보로 판단하거나 보태지 않는다. 사거나 팔라고 권하지 않는다.
- tone: 채널들의 전반적인 시각. 긍정, 부정, 혼재, 중립 중 하나.
- summary: 채널들이 이 종목을 어떻게 보는지 종합한 한두 문장 (공백 포함 90자 이내).
- card: 홈 카드에 들어갈 한 줄. 공백 포함 36자 이내의 완결된 구절로 쓴다(예: '과매도 구간이라 반등 여력이 크다는 시각이 많다'). 잘리지 않게.
- points: 공통으로 나온 이야기나 의견이 갈린 지점 2~3개. 각각 공백 포함 45자 안팎의 한 문장.
- up: 채널들이 이 종목을 긍정적으로 본 근거 0~3개. text는 근거가 드러나는 한 문장(공백 포함 50자 안팎, 예: '메모리 가격 인상으로 실적이 늘 거라고 봤다'). '오른다/떨어진다'로 단정하지 말고 언급에 나온 그대로 쓴다. refs는 그 근거를 말한 언급의 n 번호를 빠짐없이 모두 넣는다(페이지에 '몇 편'으로 보여 준다). 그 근거를 실제로 말하지 않은 언급은 넣지 않는다.
- down: 부정적으로 보거나 걱정한 근거 0~3개. 같은 방식으로 쓴다. '지켜봐야 한다', '확인이 필요하다' 같은 관망 의견도 그 이유가 있으면 여기에 쓴다.
  - 언급에 근거가 실제로 있는 것만 쓴다. 근거 없이 이름만 나온 언급(예: '예시로 언급됐다')은 쓰지 않는다. 해당하는 게 없으면 빈 목록으로 둔다. 억지로 채우지 않는다.

입력(JSON):
"""


def load_stock_digests():
    try:
        return _read_const(STOCKS.read_text(encoding="utf-8"), "STOCKSUM") or {}
    except Exception:
        return {}


def save_stock_digests(d):
    STOCKS.write_text("/* 종목별 종합 정리. 자동화(scripts/summarize.py)가 갱신하는 파일이다. */\nconst STOCKSUM="
                      + json.dumps(d, ensure_ascii=False, indent=1) + ";\n", encoding="utf-8")


def stock_schema():
    from pydantic import BaseModel

    class Reason(BaseModel):
        text: str
        refs: list[int]

    class StockDigest(BaseModel):
        tone: str
        summary: str
        card: str
        points: list[str]
        up: list[Reason]
        down: list[Reason]
    return StockDigest


# ---------- 종목 보강 (stockdeep.js): 지난 이슈 · 나온 숫자 ----------
# 종목 페이지에만 있는 내용을 만든다. 최근 30일 동안 영상 6편 이상에서 나온 종목을 일주일에 한 번 정리한다.
# 이게 만들어진 종목만 검색에 내놓는다 (pages.py). 이슈의 시기('11월 말')는 근거 영상 날짜로 코드가 붙인다.
STOCKDEEP = ROOT / "stockdeep.js"
DEEP_VER = 2  # 2: 이슈는 날짜가 있는 사건만, 숫자는 '무엇'과 '값'을 따로
DEEP_PROMPT = """너는 경제 유튜브 영상들에서 한 종목에 대해 나온 말들을 모아 정리하는 편집자다. 아래 JSON은 종목 이름과 최근 한 달의 언급(mentions: n 번호, 날짜, 채널, 출연자, 그 영상에서 이 종목에 대해 한 말)과 영상 속 숫자(numbers: n 번호는 언급과 같은 영상)다. 규칙대로 JSON으로 답해라.

규칙
- 문체는 '~다'. 입력에 있는 내용만 쓴다. 네가 아는 정보로 보태거나 판단하지 않는다. 사거나 팔라고 권하지 않는다.
- issues: 이 종목에 한 달 동안 '날짜가 있는 사건' 2~4개. 실적 발표, 급등·급락한 날, 계약·인수·투자 발표, 정책·규제 발표, 증권사 목표가 변경처럼 언제 일어났는지 말할 수 있는 일만 고른다.
  - '저평가', '주주환원 기대', 'AI 수요', '외국인 매도'처럼 한 달 내내 이어진 주제나 분위기는 이슈가 아니다. 고르지 않는다.
  - 서로 다른 시기의 사건을 고른다. 같은 사건은 하나로 묶는다.
  - date: 그 사건이 일어났거나 처음 다뤄진 날짜 (YYYY-MM-DD, 언급의 날짜를 보고 정한다).
  - title: 그 사건을 한마디로 (공백 포함 15자 안팎, 예: '메모리 우려에 시총 1,000조 붕괴').
  - text: 두 문장, 합쳐서 공백 포함 110자 안팎. 첫 문장은 무슨 일이 있었는지, 둘째 문장은 출연자들이 그 일을 어떻게 봤는지.
  - refs: 그 사건을 다룬 언급의 n 번호들. date 앞뒤 일주일 안의 언급만 넣는다.
- numbers: 출연자가 이 종목에 대해 말한 구체적인 숫자 0~6개. 목표주가, 매수·매도 가격대, 실적 전망, PER·PBR, 주주환원 규모처럼 이 종목을 판단하는 데 쓰이는 숫자만 고른다. 그날 등락률, 지수 수치, 다른 종목 숫자는 고르지 않는다. 최근 2주 안의 숫자를 먼저 고른다.
  - what: 그 숫자가 무엇인지 (공백 포함 20자 이내, 예: '목표주가', '적정 매수 가격대', '내년 실적 기준 PBR', '주주환원 재원'). 숫자만 다시 쓰지 않는다.
  - value: 숫자와 단위를 입력에 나온 그대로 (예: '50만 원', '0.76배', '24만~25만 원').
  - ref: 그 숫자를 말한 언급의 n 번호 하나.
  - 무엇의 숫자인지 분명하지 않으면 고르지 않는다. 해당하는 숫자가 없으면 빈 목록으로 둔다. 억지로 채우지 않는다.

입력(JSON):
"""


def deep_schema():
    from pydantic import BaseModel

    class Issue(BaseModel):
        date: str
        title: str
        text: str
        refs: list[int]

    class Num(BaseModel):
        what: str
        value: str
        ref: int

    class Deep(BaseModel):
        issues: list[Issue]
        numbers: list[Num]
    return Deep


def load_stock_deep():
    try:
        return _read_const(STOCKDEEP.read_text(encoding="utf-8"), "STOCKDEEP") or {}
    except Exception:
        return {}


def save_stock_deep(d):
    STOCKDEEP.write_text("/* 종목 보강 정리(지난 이슈·나온 숫자). 자동화(scripts/summarize.py)가 매주 갱신하는 파일이다. */\nconst STOCKDEEP="
                         + json.dumps(d, ensure_ascii=False, indent=1) + ";\n", encoding="utf-8")


def when_label(dates):
    """근거 영상 날짜들의 가운데 날짜로 '11월 말', '12월 초' 같은 시기를 붙인다."""
    ds = sorted(d for d in dates if d)
    if not ds:
        return ""
    d = ds[len(ds) // 2]
    m, day = int(d[5:7]), int(d[8:10])
    return f"{m}월 " + ("초" if day <= 10 else "중순" if day <= 20 else "말")


def update_stock_deep(videos, force=False):
    if not force and not cfg("STOCK_DEEP", 1):
        return
    days, min_n, per_run = cfg("DEEP_DAYS", 30), cfg("DEEP_MIN", 6), cfg("DEEP_PER_RUN", 3)
    now = datetime.datetime.now(KST)
    cut = (now - datetime.timedelta(days=days)).strftime("%Y-%m-%d")
    stale = (now - datetime.timedelta(days=cfg("DEEP_REFRESH_DAYS", 7))).strftime("%Y-%m-%dT%H:%M")
    allv = list(videos)
    seen = {video_id(v.get("url") or "") for v in allv}
    allv += [v for v in read_json(ARCHIVE, []) if video_id(v.get("url") or "") not in seen]
    table = {}
    for v in allv:
        if (v.get("date") or "") < cut:
            continue
        vid = video_id(v.get("url") or "")
        for row in v.get("stocks") or []:
            k = norm_name(row[1]) if len(row) > 2 else ""
            if not k:
                continue
            t = table.setdefault(k, {"names": {}, "items": {}})
            t["names"][row[1]] = t["names"].get(row[1], 0) + 1
            t["items"].setdefault(vid, (v, row))
    deep = load_stock_deep()
    todo = []
    for k, t in table.items():
        if len(t["items"]) < min_n:
            continue
        old = deep.get(k)
        if not force and old and old.get("v") == DEEP_VER and (old.get("at") or "") > stale:
            continue  # 정리 방식이 바뀌면(DEEP_VER) 기다리지 않고 다시 만든다
        # 예전 방식으로 만든 정리(화면에 엉성하게 보이는 것)를 가장 먼저, 그다음 정리가 없는 종목, 그다음 언급이 많은 종목
        todo.append((2 if old and old.get("v") != DEEP_VER else 0 if old else 1, len(t["items"]), k, t))
    if not todo:
        return
    todo.sort(reverse=True)
    print(f"종목 보강 정리 대기: {len(todo)}개 (이번에 {min(per_run, len(todo))}개)")
    made = 0
    for _, _, k, t in todo[:per_run if not force else 40]:
        name = max(t["names"], key=t["names"].get)
        items = sorted(t["items"].items(), key=lambda x: (x[1][0].get("date") or ""))
        if len(items) > 70:  # 너무 많으면 한 달 전체에서 고르게 뽑는다
            step = len(items) / 70
            items = [items[int(i * step)] for i in range(70)]
        ment, nums = [], []
        nm_key = re.sub(r"\s+", "", name)
        for n, (vid, (v, row)) in enumerate(items):
            ment.append({"n": n, "date": v.get("date"), "channel": v.get("channel"), "people": (v.get("people") or "")[:40], "says": row[2]})
            for x in v.get("numbers") or []:
                if len(x) >= 3 and nm_key in re.sub(r"\s+", "", (x[2] or "") + (x[3] if len(x) > 3 and x[3] else "")):
                    nums.append({"n": n, "value": x[1], "note": x[2]})
        print(f"종목 보강 정리 만드는 중: {name} (영상 {len(t['items'])}편)")
        try:
            out = call_json(DEEP_PROMPT + json.dumps({"name": name, "mentions": ment, "numbers": nums[:60]}, ensure_ascii=False),
                            deep_schema, "STOCK_MODELS", "gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-3.6-flash", 150)
        except Exception as e:
            print(f"  종목 보강 정리 실패: {str(e)[:120]}")
            break  # 혼잡하면 다음 실행으로 미룬다
        def ok_ref(i):
            return isinstance(i, int) and 0 <= i < len(items)
        issues = []
        D = datetime.date.fromisoformat
        for x in out.get("issues") or []:
            refs = [i for i in dict.fromkeys(x.get("refs") or []) if ok_ref(i)]
            text, title = (x.get("text") or "").strip(), (x.get("title") or "").strip()
            if not (text and title and refs):
                continue
            ds = [items[i][1][0].get("date") or "" for i in refs]
            try:
                day = D((x.get("date") or "").strip()[:10])
            except Exception:
                day = D(sorted(ds)[len(ds) // 2])
            # 사건 날짜 앞뒤 일주일 안의 근거만 인정한다 (한 달 내내 나온 주제가 이슈로 들어오지 않게)
            near = [i for i in refs if abs((D(items[i][1][0].get("date")) - day).days) <= 7]
            if not near or len(near) * 2 < len(refs):
                continue  # 근거가 한 달에 흩어져 있으면 사건이 아니라 주제다
            nds = [items[i][1][0].get("date") for i in near]
            issues.append({"when": when_label([day.isoformat()]), "date": day.isoformat(), "title": title[:30], "text": text,
                           "ids": [items[i][0] for i in near][:30],
                           "brief": min(nds, key=lambda d_: (abs((D(d_) - day).days), d_))})  # 사건 날짜와 가장 가까운 날의 브리핑
        issues.sort(key=lambda x: x["date"], reverse=True)  # 최근 일이 위로
        numbers = []
        for x in out.get("numbers") or []:
            what, val, i = (x.get("what") or "").strip(), (x.get("value") or "").strip(), x.get("ref")
            # '무엇의 숫자인지'가 없거나 숫자만 다시 쓴 것은 버린다
            if not (what and val and ok_ref(i) and re.search(r"\d", val) and re.search(r"[가-힣A-Za-z]{2,}", re.sub(r"[0-9.,~%만억조원배달러]", "", what))):
                continue
            # 숫자를 지어내지 않았는지: 값의 숫자가 그 영상의 언급이나 숫자 목록에 실제로 있어야 한다
            v, row = items[i][1]
            pool = re.sub(r"[\s,]", "", (row[2] or "") + " ".join(str(y[1]) + str(y[2]) for y in v.get("numbers") or [] if len(y) >= 3))
            digs = re.findall(r"\d+(?:\.\d+)?", val.replace(",", ""))
            if digs and all(d_ in pool for d_ in digs):
                numbers.append({"text": f"{what[:20]} {val[:24]}", "ids": [items[i][0]], "date": v.get("date") or ""})
        numbers.sort(key=lambda x: x["date"], reverse=True)  # 최근 숫자가 위로
        recent = [x for x in numbers if x["date"] >= (now - datetime.timedelta(days=21)).strftime("%Y-%m-%d")]
        numbers = recent if len(recent) >= 3 else numbers
        if not issues:
            continue
        deep[k] = {"name": name, "v": DEEP_VER, "issues": issues[:4], "numbers": numbers[:6], "count": len(t["items"]),
                   "updated": now.strftime("%Y-%m-%d"), "at": now.strftime("%Y-%m-%dT%H:%M")}
        save_stock_deep(deep)
        made += 1
    if made:
        print(f"종목 보강 정리 {made}개를 새로 만들었다.")


# ---------- 출연자 시각 변화 (people.json) ----------
PEOPLE_VIEWS = ROOT / "people.json"

PEOPLE_PROMPT = """아래는 경제 유튜브 출연자별로 최근 출연 영상의 결론을 모은 것이다. 사람마다 다음을 써라.
- recent: '최근' 영상들에서 이 사람이 시장과 대응을 어떻게 보는지 한 문장 (공백 포함 60자 안팎).
- prev: '이전' 영상들에서 어떻게 봤는지 한 문장 (공백 포함 60자 안팎). 이전 영상이 없으면 빈 문자열.
- change: 이전과 비교해 시각이 어떻게 달라졌는지 한 줄 (공백 포함 35자 이내). 예: '신중론에서 분할 매수 쪽으로 옮겨갔다', '반도체 비관론을 그대로 유지한다'. 이전 영상이 없으면 빈 문자열.
- 결론에 없는 내용은 지어내지 않는다. 종목이나 지표 이름은 결론에 나온 대로 쓴다. 문체는 '~다'.
items에 사람마다 name, recent, prev, change를 담아라.

자료(JSON):
"""


def people_schema():
    from pydantic import BaseModel

    class P(BaseModel):
        name: str
        recent: str
        prev: str
        change: str

    class Out(BaseModel):
        items: list[P]
    return Out


def guest_names(v):
    """영상 출연자 (진행자는 빼고, 제목에 이름이 있거나 채널 고정 출연자인 사람만)"""
    title, ch = v.get("title") or "", (v.get("channel") or "").replace(" ", "").lower()
    hosts = set(re.split(r"\s*,\s*", v.get("hosts") or ""))
    out = []
    for nm in re.split(r"\s*,\s*", v.get("people") or ""):
        nm = nm.strip()
        if re.fullmatch(r"[가-힣]{2,4}", nm) and nm not in hosts and (nm in title or any(k.lower() in ch and h == nm for k, h in CHANNEL_HOSTS.items())):
            out.append(nm)
    # 채국장·에디처럼 진행자형 채널 주인은 다른 출연자가 있으면 빼고, 혼자 나온 영상에서만 출연자로 친다
    fb = {h for k, h in CHANNEL_HOSTS.items() if k in CHANNEL_FALLBACK and k.lower() in ch}
    if fb and any(n not in fb for n in out):
        out = [n for n in out if n not in fb]
    return out


def person_view(v, nm):
    """이 영상에서 이 사람의 의견: (한 줄, 점수) 또는 None.
    출연자별 의견이 있으면 그것, 출연자가 3명 이상인 패널 토론인데 이 사람 의견을 못 가렸으면 None(남의 말을 이 사람 말로 쓰지 않는다),
    그 밖에는 영상 전체 결론."""
    for x in v.get("speakers") or []:
        if x and x[0] == nm:
            return x[1], MSC.get(x[2])
    n_ = panel_size(v)
    if (n_ >= 3 or (n_ == 2 and DEBATE_RE.search(v.get("title") or ""))) and not is_show_owner(v, nm):
        return None
    return v.get("conclusion"), _sc(v)


# 출연자 2명 영상은 못 가려도 두 사람 의견으로 넣되, 제목부터 맞붙는 토론이면 3명 이상처럼 뺀다
DEBATE_RE = re.compile(r"\bvs\b|VS|Vs|토론|맞짱|격돌|대결|끝장|반박|정반대|의견\s?충돌")


def is_show_owner(v, nm):
    """체슬리TV 박세익, 증시각도기TV 곽상준처럼 자기 채널 방송을 이끄는 사람은 여러 명이 나와도 영상 결론을 그 사람 시각으로 본다"""
    ch = (v.get("channel") or "").lower()
    return any(k.lower() in ch and h == nm for k, h in CHANNEL_HOSTS.items() if k not in CHANNEL_FALLBACK)


def panel_size(v):
    """출연자 칸에 적힌 사람 수 (진행자 제외). 제목에 이름이 없는 토론 영상도 세려고 출연자 칸을 본다.
    채국장·전인구처럼 자기 채널에서 게스트를 부르면 진행자가 되는 사람은, 다른 출연자가 있을 때 세지 않는다."""
    ch = (v.get("channel") or "").lower().replace(" ", "")
    mc = {n for k, ns in MC_NAMES.items() if k.lower().replace(" ", "") in ch for n in ns}
    ns = [x.strip().split()[0] for x in re.split(r"[,·]", v.get("people") or "") if x.strip()]
    ns = [n for n in ns if n not in mc]
    fb = {h for k, h in CHANNEL_HOSTS.items() if k in CHANNEL_FALLBACK and k.lower().replace(" ", "") in ch}
    if fb and any(n not in fb for n in ns):
        ns = [n for n in ns if n not in fb]
    return len(ns)


def split_views(vs):
    """출연 영상(최신순)을 '최근 시각'(마지막 출연일부터 2일)과 '이전 시각'(그 전 5일)으로 나눈다.
    그 5일에 출연이 없으면 그 전 가장 가까운 출연일부터 5일을 쓴다."""
    D = datetime.date.fromisoformat
    last = D(vs[0]["date"])
    rv = [v for v in vs if (last - D(v["date"])).days <= 1]
    older = [v for v in vs if (last - D(v["date"])).days > 1]
    if not older:
        return rv, []
    start = D(older[0]["date"]) if (last - D(older[0]["date"])).days > 6 else last - datetime.timedelta(days=2)
    pv_ = [v for v in older if 0 <= (start - D(v["date"])).days <= 4]
    return rv, pv_


def update_people_views(videos):
    """출연자마다 최근 출연 1~2편(최근 시각)과 그 전 3~4편(이전 시각)을 AI로 한 문장씩 정리한다.
    새 출연이 생긴 사람만 다시 만든다."""
    allv = list(videos)
    seen = {video_id(v.get("url") or "") for v in allv}
    allv += [v for v in read_json(ARCHIVE, []) if video_id(v.get("url") or "") not in seen]
    by = {}
    for v in allv:
        if v.get("conclusion") and v.get("date"):
            for nm in guest_names(v):
                if person_view(v, nm):  # 이 사람 의견을 가릴 수 없는 패널 토론은 시각 정리에서 뺀다
                    by.setdefault(nm, []).append(v)
    views = read_json(PEOPLE_VIEWS, {})
    todo = []
    for nm, vs in by.items():
        if len(vs) < 2:
            continue
        vs.sort(key=lambda v: (v.get("date") or "", v.get("ts") or ""), reverse=True)
        rv, pv_ = split_views(vs)
        key = [video_id(v.get("url") or "") for v in rv + pv_]
        if (views.get(nm) or {}).get("key") == key:
            continue
        todo.append((vs[0].get("date") or "", nm, (rv, pv_), key))
    if not todo:
        return
    todo.sort(reverse=True)  # 최근에 나온 사람부터
    per = cfg("PEOPLE_PER_RUN", 16)
    print(f"출연자 시각 정리 대기: {len(todo)}명 (이번에 {min(per, len(todo))}명)")
    for i in range(0, min(per, len(todo)), 8):
        part = todo[i:i + 8]
        data = [{"name": nm, "최근": [{"날짜": v.get("date"), "결론": person_view(v, nm)[0]} for v in rv[:6]],
                 "이전": [{"날짜": v.get("date"), "결론": person_view(v, nm)[0]} for v in pv_[:8]]} for _, nm, (rv, pv_), _ in part]
        try:
            out = call_json(PEOPLE_PROMPT + json.dumps(data, ensure_ascii=False), people_schema, "THREADS_MODELS",
                            "gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-3.6-flash,gemini-3.5-flash", 120)
        except Exception as e:
            print(f"  출연자 시각 정리 실패: {str(e)[:120]}")
            continue
        got = {(x.get("name") or "").strip(): x for x in out.get("items") or []}
        for _, nm, (rv, pv_), key in part:
            x = got.get(nm)
            if x and (x.get("recent") or "").strip():
                views[nm] = {"key": key, "rids": key[:len(rv)], "pids": key[len(rv):],
                             "recent": x["recent"].strip(), "prev": (x.get("prev") or "").strip() if pv_ else "",
                             "change": (x.get("change") or "").strip() if pv_ else "",
                             "at": datetime.datetime.now(KST).strftime("%Y-%m-%dT%H:%M")}
        write_json(PEOPLE_VIEWS, views)


def update_stock_digests(videos, force=False):
    """최근 30일 동안 2편 이상에서 언급된 종목을 정리한다. 새 언급이 생긴 종목만 다시 만든다."""
    if not force and not cfg("STOCK_DIGEST", 1):
        return
    days, per_run = cfg("STOCK_DAYS", 30), cfg("STOCK_PER_RUN", 4)
    now_s = datetime.datetime.now(KST).strftime("%Y-%m-%dT%H:%M")
    gap_s = (datetime.datetime.now(KST) - datetime.timedelta(hours=cfg("STOCK_REFRESH_HOURS", 6))).strftime("%Y-%m-%dT%H:%M")
    cut = (datetime.datetime.now(KST) - datetime.timedelta(days=days)).strftime("%Y-%m-%d")
    table = {}
    for v in videos:
        if v.get("date", "") < cut:
            continue
        vid = video_id(v.get("url"))
        for row in v.get("stocks") or []:
            k = norm_name(row[1])
            if not k:
                continue
            t = table.setdefault(k, {"names": {}, "items": {}})
            t["names"][row[1]] = t["names"].get(row[1], 0) + 1
            t["items"].setdefault(vid, {"date": v["date"], "channel": v["channel"], "note": row[2]})
    digests = load_stock_digests()
    todo = []
    for k, t in table.items():
        if len(t["items"]) < 2:
            continue
        ids = sorted(t["items"])
        old = digests.get(k)
        if not force and old and old.get("ids") == ids:
            continue
        # 이미 종합이 있는 종목은 6시간에 한 번만 다시 만든다.
        # (전에는 삼성전자처럼 매번 새 언급이 생기는 종목이 자리를 다 차지해서, 현대차 같은 종목은 종합이 영영 안 만들어졌다)
        if not force and old and "card" in old and (old.get("at") or old.get("updated") or "") > gap_s:
            continue  # ('up'이 없는 예전 종합은 오르고 내리는 이유를 채우려고 6시간을 기다리지 않는다)
        new_n = len(set(ids) - set(old.get("ids") or [])) if old else len(ids)
        todo.append((0 if old else 1, new_n, len(ids), k, t, ids))
    todo.sort(reverse=True)  # 종합이 없는 종목 먼저, 그다음 새 언급이 많은 종목
    made = 0
    if todo:
        print(f"종목 종합 대기: {len(todo)}개 (종합이 없는 종목 {sum(1 for x in todo if x[0])}개)")
    for _, _, _, k, t, ids in todo[:per_run if not force else 30]:
        name = max(t["names"], key=t["names"].get)
        # 최근 7일 언급으로 종합한다 (많으면 최신 20편). 7일 안에 2편이 안 되면 최근 12편으로 (페이지에 실제 기간을 적는다)
        allp = sorted(t["items"].items(), key=lambda x: x[1]["date"], reverse=True)
        c7_ = (datetime.datetime.now(KST).date() - datetime.timedelta(days=6)).isoformat()
        pairs = [x for x in allp if x[1]["date"] >= c7_][:20]
        win = 7
        if len(pairs) < 2:
            pairs, win = allp[:12], 0
        items = [dict(x, n=i) for i, (_, x) in enumerate(pairs)]  # n: AI가 근거의 출처를 가리킬 번호
        print(f"종목 종합 만드는 중: {name} (영상 {len(ids)}편)")
        try:
            out = call_json(STOCK_PROMPT + json.dumps({"name": name, "mentions": items}, ensure_ascii=False),
                            stock_schema, "STOCK_MODELS", "gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-3.6-flash", 120)
        except Exception as e:
            print(f"  종목 종합 실패: {str(e)[:120]}")
            break  # 혼잡하면 다음 실행으로 미룬다
        summary = (out.get("summary") or "").strip()
        if not summary:
            continue
        tone = out.get("tone") if out.get("tone") in ("긍정", "부정", "혼재", "중립") else "중립"
        digests[k] = {"name": name, "tone": tone, "summary": summary, "card": (out.get("card") or "").strip()[:50],
                      "points": [p.strip() for p in out.get("points") or [] if p.strip()][:3],
                      **{side: [{"text": r["text"].strip(), "ids": [pairs[i][0] for i in dict.fromkeys(r.get("refs") or []) if isinstance(i, int) and 0 <= i < len(pairs)][:30]}
                                for r in out.get(side) or [] if (r.get("text") or "").strip()][:3] for side in ("up", "down")},
                      "ids": ids, "count": len(ids), "used": [x[0] for x in pairs], "win": win, "updated": datetime.datetime.now(KST).strftime("%Y-%m-%d"), "at": now_s}
        save_stock_digests(digests)
        made += 1
    if made:
        print(f"종목 종합 {made}개를 새로 만들었다.")


def interleave(lists):
    """채널마다 최신 영상부터 한 편씩 번갈아 꺼낸다. (한 채널이 예산을 다 쓰지 않게)"""
    out = []
    for i in range(max((len(l) for l in lists), default=0)):
        for l in lists:
            if i < len(l):
                out.append(l[i])
    return out


def auto():
    if not os.environ.get("GEMINI_API_KEY"):
        print("GEMINI_API_KEY가 없다. GitHub 비밀 저장 공간에 키를 넣었는지 확인해라.")
        return 1
    max_age, max_len = cfg("MAX_AGE_DAYS", 2), cfg("MAX_VIDEO_MIN", 90) * 60
    min_len = cfg("MIN_VIDEO_SEC", 180)
    per_run = cfg("MAX_PER_RUN", 6)
    # 오전(6~12시)에는 그날 장 브리핑을 빨리 채우는 게 중요하다: 한 번에 더 많이, 좋은 모델이 막히면 바로 lite로 요약한다
    # (lite 요약은 오후 3~5시에 한도가 남으면 좋은 모델로 다시 만든다)
    morning = 6 <= datetime.datetime.now(KST).hour < 12
    if morning:
        per_run = max(per_run, cfg("MORNING_PER_RUN", 10))
    deadline = time.time() + cfg("RUN_DEADLINE_MIN", 60) * 60

    channels = read_json(CHANNELS, [])
    if not channels:
        print("channels.json이 없거나 비어 있다.")
        return 1
    state = read_json(STATE, {})
    for k in ("skipped", "failed", "spent", "models", "topic", "brief_final"):
        state.setdefault(k, {})
    MODEL_STATS.update(state["models"])
    now = datetime.datetime.now(datetime.timezone.utc)
    # 영상 예산의 하루는 오후 5시에 시작한다 (구글 무료 한도가 초기화되는 시각에 맞춘다)
    today, budget, slot_name = budget_window(now)
    week_ago = (now.astimezone(KST) - datetime.timedelta(days=7)).strftime("%Y-%m-%d")
    state["spent"] = {d: v for d, v in state["spent"].items() if d.split("~")[-1] >= week_ago and d.startswith("17시~")}
    spent = state["spent"].get(today, 0)
    cookie = os.environ.get("YT_COOKIES_FILE", "")
    if cookie and not (os.path.exists(cookie) and os.path.getsize(cookie) > 50):
        cookie = ""
    print(f"영상 예산: {slot_name} 시간대 | 지금까지 쓸 수 있는 시간 {budget // 60}분 중 {spent // 60}분 사용 | 자막 방식: {'켜짐' if cookie else '꺼짐(쿠키 없음)'}")

    videos = load()
    build_known_people(videos)  # 출연자 이름 검증에 쓰는 "전에도 여러 번 나온 사람" 목록
    arch = read_json(ARCHIVE, [])
    have = {video_id(v.get("url")) for v in videos + arch + read_json(NEWS, [])}
    fixed = canon_all(videos)
    fixed_n = canon_numbers(videos)
    if fixed or fixed_n:
        save(videos)
    fixed_a = canon_all(arch)
    fixed_an = canon_numbers(arch)
    if fixed_a or fixed_an:
        write_json(ARCHIVE, arch)
    if fixed_n or fixed_an:
        print(f"숫자 지표 이름을 통일했다: {fixed_n + fixed_an}곳 (예: 외국인 코스피 순매도액 -> 외국인 순매도)")
    if fixed or fixed_a:
        print(f"종목 이름을 정식 이름으로 맞췄다: {fixed + fixed_a}곳 (예: 하이닉스 -> SK하이닉스)")

    lists, ids_changed = [], False
    for ch in channels:
        if not ch.get("id"):
            try:
                ch["id"] = resolve_channel_id(ch["handle"])
            except Exception as e:
                print(f"채널 ID 찾기 실패: {ch['name']} ({ch['handle']}): {str(e)[:150]}")
                continue
            if not ch["id"]:
                print(f"채널 ID를 못 찾았다: {ch['name']} ({ch['handle']}). channels.json의 id에 직접 넣어야 한다.")
                continue
            ids_changed = True
        try:
            author, entries = fetch_entries(ch["id"])
        except Exception as e:
            print(f"채널 영상 목록 실패: {ch['name']}: {e}")
            continue
        for e_ in entries:  # 이미 요약한 영상도 설명을 모아 둔다 (출연자 이름 다시 확인용)
            if e_.get("id") and e_.get("desc"):
                FEED_DESC[e_["id"]] = e_["desc"]
        print(f"채널 확인: {ch['name']} -> {author} ({ch['id']}), 최근 영상 {len(entries)}편")
        inc = ch.get("title_include") or []  # channels.json에서 제목에 이 말이 들어간 영상만 모으게 할 수 있다 (예: 특정 코너만)
        if inc:
            nk = lambda t: re.sub(r"\s", "", t or "").lower()
            before = len(entries)
            entries = [e for e in entries if any(nk(w) in nk(e["title"]) for w in inc)]
            print(f"  [{ch['name']}] 제목에 {'/'.join(inc)}가 들어간 영상만 본다: {before}편 중 {len(entries)}편")
        win = int(ch.get("max_age_days") or max_age)  # channels.json에서 채널마다 기간을 따로 정할 수 있다
        fresh, known, old = [], 0, 0
        done_n, why = 0, []
        for e in entries:
            if e["id"] in have:
                known += 1
                done_n += 1
                continue
            if e["id"] in state["skipped"]:
                known += 1
                why.append((str(state["skipped"][e["id"]]), e["title"]))
                continue
            if (now - e["published"]).total_seconds() > win * 86400:
                old += 1
                continue
            e["channel"] = author or ch["name"]
            e["news"] = bool(ch.get("news"))  # 뉴스(사실 전달) 채널: 사이트 집계에 넣지 않고 아침 '장 시작 전' 글 재료로만 쓴다
            fresh.append(e)
        cap = int(ch.get("max_per_day") or 0)  # channels.json에서 하루에 요약할 편수를 채널마다 제한할 수 있다 (영상이 많은 채널이 한도를 다 먹지 않게)
        if cap:
            kd = now.astimezone(KST).date()
            done_today = sum(1 for e in entries if e["id"] in have and e["published"].astimezone(KST).date() == kd)
            fresh.sort(key=lambda e: e["published"], reverse=True)
            if len(fresh) > max(0, cap - done_today):
                print(f"  [{ch['name']}] 하루 {cap}편까지만 요약한다 (오늘 {done_today}편 했음): 새 영상 {len(fresh)}편 중 {max(0, cap - done_today)}편만")
                fresh = fresh[:max(0, cap - done_today)]
        newest = max((e["published"] for e in entries), default=None)
        ago = f"{(now - newest).days}일 전" if newest else "알 수 없음"
        groups = {}
        for w, _ in why:
            k = w.split(":")[0].split("(")[0].strip()
            groups[k] = groups.get(k, 0) + 1
        gtxt = f" ({', '.join(f'{k} {n}' for k, n in groups.items())})" if groups else ""
        print(f"  [{ch['name']}] 가장 최근 영상 {ago} | 새 영상 {len(fresh)}편 | 요약함 {done_n}편 | 제외 {len(why)}편{gtxt} | 기간({win}일) 지남 {old}편")
        for w, t in why[:6]:  # 무엇을 왜 뺐는지 제목까지 보여 준다
            print(f"    제외: {w[:40]} | {t[:50]}")
        lists.append(fresh)
    if ids_changed:
        write_json(CHANNELS, channels)
    if not lists:
        print("어느 채널의 영상 목록도 가져오지 못했다. (유튜브 쪽 일시 오류일 수 있다. 다음 실행 때 다시 시도한다.)")

    use_topic = cfg("TOPIC_FILTER", 1)
    if use_topic:
        pending = [e for e in interleave(lists) if not e["short"] and e["id"] not in state["topic"] and e["id"] not in state["skipped"]]
        for i in range(0, len(pending), 30):
            chunk = pending[i:i + 30]
            verdict = classify(chunk)
            if verdict is None:
                print("제목 분류에 실패해서 분류하지 못한 영상은 이번 실행에서 건너뛴다. (다음 실행 때 다시 분류한다)")
                break
            for e in chunk:
                v = verdict.get(e["id"])
                if v is None:
                    continue  # 응답에서 빠진 영상은 다음 실행 때 다시 분류한다
                if v[0]:
                    state["topic"][e["id"]] = True
                else:
                    state["skipped"][e["id"]] = "경제 무관: " + v[1]
                    print(f"경제와 무관해서 제외: [{e['channel']}] {e['title']} ({v[1]})")
        write_json(STATE, state)

    done, bad_streak, flash_down = 0, 0, False
    tr_fail, n_tr, n_vid = 0, 0, 0
    px_fail, px_n = 0, 0  # 프록시 자막: 연속 실패 수, 이번 실행 요청 수
    bot_hits, bot_blocked = 0, False  # 유튜브 로봇 의심: 두 번 연달아 나오면 이번 실행은 자막 요청을 멈춘다
    long_sec = cfg("LONG_VIDEO_MIN", 75) * 60
    order = sorted(interleave(lists), key=lambda e: (e.get("length") or 0) > long_sec)  # 긴 영상은 짧은 영상을 다 처리한 뒤에
    for e in order:
        if done >= per_run or time.time() > deadline:
            print("이번 실행에서 처리할 수 있는 한도에 도달했다.")
            break
        vid = e["id"]
        if state["skipped"].get(vid) == "너무 짧음" and e.get("news") and re.search(r"오늘의\s?요약", e.get("title") or ""):
            state["skipped"].pop(vid)  # 예전 기준(2분)에 걸려 빠졌던 '오늘의 요약' 영상은 다시 본다
        if vid in state["skipped"]:
            continue
        if e["short"]:
            state["skipped"][vid] = "쇼츠"
            continue
        if use_topic and not state["topic"].get(vid):
            continue  # 아직 경제 관련인지 확인되지 않은 영상
        info = {"length": e["length"], "live": e["live"], "upcoming": e["upcoming"]} if "length" in e else get_info(vid)
        if info.get("live") or info.get("upcoming"):
            print(f"생방송 중이거나 예정된 영상이라 다음에 처리한다: {e['title']}")
            continue
        if info.get("members") or re.search(r"회원\s?전용|멤버십\s?전용|\[멤버십\]", e.get("title") or ""):
            state["skipped"][vid] = "회원전용"
            print(f"회원(멤버십) 전용 영상이라 요약하지 않는다: {e['title']}")
            continue
        length = info.get("length") or 0
        # 뉴스 채널은 '오늘의 요약' 같은 몇 분짜리 정리 영상이 핵심 재료라 2분 이상이면 받는다 (쇼츠는 계속 뺀다)
        if e.get("news") and length >= cfg("NEWS_MIN_SEC", 120) and not re.search(r"#\s?shorts", e.get("title") or "", re.I):
            pass
        # 뉴스 채널이 직접 정리해 올리는 '오늘의 요약' 영상은 2분보다 짧아도 받는다 (예: 오선의 【미국 증시 오늘의 요약】. 10시간 생방송 대신 이걸 재료로 쓴다)
        elif e.get("news") and length >= 30 and re.search(r"오늘의\s?요약", e.get("title") or "") and not re.search(r"#\s?shorts", e.get("title") or "", re.I):
            pass
        elif 0 < length < min_len:
            state["skipped"][vid] = "너무 짧음"
            continue
        if length > max(max_len, cfg("MAX_TRANSCRIPT_MIN", 180) * 60):
            state["skipped"][vid] = f"너무 긴 영상({length // 60}분)"
            print(f"너무 길어서 건너뜀({length // 60}분): {e['title']}")
            continue
        est = length or 1800  # 길이를 모르면 30분으로 계산한다
        age_h = (now - e["published"]).total_seconds() / 3600
        lite_ok = age_h >= (cfg("MORNING_LITE_AFTER_HOURS", 0) if morning else cfg("LITE_AFTER_HOURS", 30))  # 좋은 모델이 막혔을 때 lite를 허용할지
        if flash_down and not lite_ok:
            continue  # 좋은 모델이 이번 실행에서 모두 막혔다. 급하지 않은 영상은 다음 실행에 좋은 모델로 요약한다
        url = f"https://www.youtube.com/watch?v={vid}"
        # 1) 자막을 먼저 시도한다. 자막으로 요약하면 영상 예산(하루 8시간)을 쓰지 않는다
        text = None
        tries = state.setdefault("tr_tries", {})
        if proxy_on() and px_fail < 4 and tries.get("p:" + vid, 0) < cfg("PROXY_MAX_TRIES", 3):
            # 0) 프록시로 자막을 먼저 받는다. 같은 영상은 3번까지만 (자막이 아직 안 생긴 새 영상 때문에)
            tries["p:" + vid] = tries.get("p:" + vid, 0) + 1
            px_n += 1
            try:
                lines = fetch_transcript_proxy(vid)
                text = "\n".join(f"[{mmss(st)}] {t}" for st, t in lines)
                px_fail = 0
                if state.get("bot_alerted"):  # 막혔다가 다시 받아졌다: 다음에 막히면 같은 날이라도 다시 알린다
                    state["bot_alerted"] = False
                    state["bot_alert_seq"] = (state.get("bot_alert_seq") or 0) + 1
            except NoSubs:
                print(f"  자막이 아직 없다(프록시): {e['title'][:40]}")
            except Exception as ex:
                px_fail += 1
                print(f"  프록시로 자막을 못 받았다({px_fail}번째): {e['title'][:40]} | {str(ex).splitlines()[0][:200] if str(ex) else type(ex).__name__}")
            time.sleep(3 + random.random() * 3)
        if text is None and cookie and (not proxy_on() or px_fail >= 4) and tr_fail < 5 and not bot_blocked and tries.get(vid, 0) < cfg("TR_MAX_TRIES", 2):
            tries[vid] = tries.get(vid, 0) + 1  # 같은 영상을 실행마다 계속 두드리지 않게 횟수를 센다 (12월 7일)
            for k in list(tries)[:-300]:
                tries.pop(k, None)
            try:
                lines, how = fetch_transcript_ytdlp(vid, cookie)
                text = "\n".join(f"[{mmss(st)}] {t}" for st, t in lines)
                tr_fail, bot_hits = 0, 0
                if state.get("bot_alerted"):
                    state["bot_alerted"] = False
                    state["bot_alert_seq"] = (state.get("bot_alert_seq") or 0) + 1
            except BotCheck as ex:
                tr_fail += 1
                bot_hits += 1
                print(f"  자막을 못 받았다({tr_fail}번째): {e['title'][:40]} | {ex}")
                if bot_hits >= 2:
                    bot_blocked = True
                    print("  유튜브가 연달아 로봇으로 의심했다. 이번 실행은 자막 요청을 멈추고, 막 올라온 영상은 다음 실행으로 넘긴다 (계속 두드리면 더 오래 막힌다)")
            except MembersOnly:
                state["skipped"][vid] = "회원전용"
                print(f"  회원(멤버십) 전용 영상이라 요약하지 않는다: {e['title'][:40]}")
                continue
            except Exception as ex:
                tr_fail += 1
                print(f"  자막을 못 받았다({tr_fail}번째): {e['title'][:40]} | {str(ex).splitlines()[0][:400] if str(ex) else ''}")
                if tr_fail == 5:
                    print("  자막이 5번 연속 실패했다. 이번 실행은 영상 방식으로만 요약한다. (계속 이러면 쿠키가 만료됐을 수 있다)")
            time.sleep(15 + random.random() * 10)  # 자막 요청 사이에 간격을 둔다 (부계정이 봇으로 찍히지 않게, 12월 7일 넓힘)
        if text is None and bot_blocked and age_h < cfg("BOT_WAIT_HOURS", 6):
            # 로봇 의심으로 자막을 못 받은 경우: 영상 방식으로 넘기면 예산만 바닥난다. 6시간 안 된 영상은 다음 실행에서 자막으로 한다
            print(f"  자막이 막혀서 다음 실행으로 넘긴다 (올라온 지 {age_h:.1f}시간): {e['title'][:40]}")
            continue
        if text is None and age_h < cfg("WAIT_SUBS_HOURS", 2) and not (morning and age_h >= 1):
            # 막 올라온 영상은 유튜브 자동 자막이 아직 안 만들어진 경우가 많다. 느리고 비싼 영상 방식 대신 다음 실행에서 자막으로 한다
            # (오전에는 빨리 채우는 게 중요해서 1시간만 기다린다)
            print(f"  자막이 아직 없어서 다음 실행에 자막으로 요약한다 (올라온 지 {age_h:.1f}시간): {e['title'][:40]}")
            continue
        if text is None and length > max_len:  # 자막으로는 긴 영상도 요약하지만, 영상 방식은 너무 긴 영상을 하지 않는다
            print(f"자막이 없고 영상이 길어서({length // 60}분) 영상 방식으로는 하지 않는다: {e['title']}")
            continue
        if text is None and spent + est > budget:
            print(f"영상 예산({slot_name} 시간대)을 넘어서 다음으로 미룬다: {e['title']}")
            continue
        src = "자막" if text else "영상"
        print(f"요약 시작({src}): {e['channel']} | {e['title']} ({est // 60}분)")
        try:
            raw = call_gemini(url, allow_lite=lite_ok, transcript=text, title=e["title"], channel=e["channel"], desc=e.get("desc") or "")
            if raw.get("economic") is False:
                state["skipped"][vid] = "경제 무관(내용 확인)"
                state["topic"].pop(vid, None)
                print(f"  내용을 보니 경제 영상이 아니라서 제외: {e['title']}")
                continue
            entry = clean(raw, url, e["title"], e["channel"], e["published"].astimezone(KST).strftime("%Y-%m-%d"), desc=e.get("desc") or "", transcript=text or "")
            entry["src"] = src
            if e.get("desc"):  # 영상 설명은 출연자 이름을 다시 확인할 때 쓴다 (사이트 데이터가 아니라 state에만 둔다)
                state.setdefault("vdesc", {})[vid] = e["desc"][:500]
            if length:
                entry["dur"] = int(length)  # 영상 길이(초). 검색엔진용 영상 정보(duration)에 쓴다
            entry["model"] = next((m for m, o in reversed(STATS) if o == "ok"), "")  # 어느 모델이 요약했는지 기록
            entry["ts"] = e["published"].astimezone(KST).strftime("%Y-%m-%dT%H:%M")  # 올라온 시각 (홈의 최근 24시간 계산용)
            if e.get("news") or entry.get("fact"):
                # 뉴스 채널 영상과, 다른 채널이라도 사실만 전하는 뉴스 영상은 사이트(videos.js)에 넣지 않고 news.json에 따로 둔다 (최근 10일만)
                # 온도·브리핑은 '유튜브가 어떻게 보나'를 재는 것이라 사실 전달 영상이 섞이면 흐려진다
                if e.get("news"):
                    entry["news_ch"] = True
                nw = [x for x in read_json(NEWS, []) if (x.get("date") or "") >= (now.date() - datetime.timedelta(days=10)).isoformat()]
                write_json(NEWS, [entry] + nw)
                have.add(vid)
                state["failed"].pop(vid, None)
                state["topic"].pop(vid, None)
                done, bad_streak = done + 1, 0
                print(f"  완료({'뉴스 채널' if e.get('news') else '뉴스성 영상으로 판정'}, 사이트에는 안 올림): {e['title']}")
                continue
            videos.insert(0, entry)
            have.add(vid)
            state["failed"].pop(vid, None)
            state["topic"].pop(vid, None)
            if src == "영상":
                spent += est
                state["spent"][today] = spent
                n_vid += 1
            else:
                n_tr += 1
            done, bad_streak = done + 1, 0
            save(videos)
            print(f"  완료: {e['title']}")
        except Exception as ex:
            busy = any(c in str(ex) for c in ("503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED", "응답이 없다"))
            if busy and not lite_ok:
                flash_down = True
                print("  좋은 모델이 모두 바쁘거나 한도에 걸렸다. 급하지 않은 영상은 다음 실행으로 미루고, 기간이 곧 끝나는 영상만 계속 처리한다.")
            else:
                bad_streak += 1
            if busy:
                # 구글이 혼잡해서 생긴 일시적인 실패는 포기 횟수에 세지 않는다. (올라온 지 이틀이 지나면 자연히 대상에서 빠진다)
                print(f"  혼잡으로 실패, 다음 실행 때 다시 시도한다: {str(ex)[:150]}")
            elif MEMBERS_RE.search(str(ex)):
                state["skipped"][vid] = "회원전용"
                state["failed"].pop(vid, None)
                print(f"  회원(멤버십) 전용 영상이라 요약하지 않는다: {e['title'][:40]}")
            else:
                n = state["failed"].get(vid, 0) + 1
                state["failed"][vid] = n
                print(f"  실패({n}번째): {str(ex)[:200]}")
                if n >= 5:
                    state["skipped"][vid] = "요약 5번 실패"
                    state["failed"].pop(vid, None)
        while STATS:
            m, o = STATS.pop()
            c = state["models"].setdefault(m, {"ok": 0, "busy": 0, "dead": 0})
            c[o] += 1
            if c["ok"] + c["busy"] > 40:  # 오래된 기록의 영향이 줄어들게 절반으로 줄인다
                c["ok"], c["busy"] = c["ok"] // 2, c["busy"] // 2
            MODEL_STATS[m] = c
        write_json(STATE, state)
        if bad_streak >= 2:
            print("연속으로 실패해서 이번 실행은 여기서 멈춘다. (구글이 혼잡할 수 있다. 다음 실행 때 다시 시도한다.)")
            break
        time.sleep(5)

    # 이번 실행에서 여유가 남으면 lite 모델로 만든 얕은 요약을 좋은 모델로 다시 만든다 (최근 2일 영상만)
    # 다시 요약은 영상 예산이 초기화되기 직전(오후 3~5시)에, 새 영상을 다 처리하고 남은 여유로만 한다
    redo_cut = (now.astimezone(KST) - datetime.timedelta(days=2)).strftime("%Y-%m-%d")
    redo_time = 15 <= now.astimezone(KST).hour < 17
    for v in [v for v in videos if redo_time and is_lite(v.get("model")) and v.get("date", "") >= redo_cut]:
        if done >= per_run or time.time() > deadline or bad_streak >= 2 or flash_down:
            break
        text = None  # 다시 요약: 프록시가 있으면 자막을 다시 받는다(싸다). 없으면 영상 방식 (쿠키로는 요청하지 않는다)
        if proxy_on() and px_fail < 4:
            px_n += 1
            try:
                text = "\n".join(f"[{mmss(st)}] {t}" for st, t in fetch_transcript_proxy(video_id(v["url"])))
            except Exception:
                px_fail += 1
        if text is None and spent + 1800 > budget:
            break
        print(f"다시 요약(얕은 요약 보완, {'자막' if text else '영상'}): {v['channel']} | {v['title']}")
        try:
            new = clean(call_gemini(v["url"], allow_lite=False, transcript=text, title=v["title"], channel=v["channel"]), v["url"], v["title"], v["channel"], v["date"], transcript=text or "")
            new["src"] = "자막" if text else "영상"
            new["model"] = next((m for m, o in reversed(STATS) if o == "ok"), "")
            for k in ("ts", "mood"):
                if v.get(k) and not new.get(k):
                    new[k] = v[k]
            v.clear()
            v.update(new)
            if not text:
                spent += 1800
                state["spent"][today] = spent
            done += 1
            save(videos)
            print("  완료")
        except Exception as ex:
            bad_streak += 1
            print(f"  실패, 다음에 다시 시도한다: {str(ex)[:150]}")
        time.sleep(5)

    try:
        update_briefs(state, videos)
        update_weekly(videos)
        update_week_next(videos)
        update_stock_digests(videos)
    except Exception as e:
        print(f"브리핑 단계에서 오류: {str(e)[:150]}")
    try:
        update_stock_deep(videos)
    except Exception as e:
        print(f"종목 보강 정리 단계에서 오류: {str(e)[:150]}")
    try:
        update_event_digests(videos)
    except Exception as e:
        print(f"이벤트 정리 단계에서 오류: {str(e)[:150]}")
    try:
        update_people_views(videos)
    except Exception as e:
        print(f"출연자 시각 정리 오류: {str(e)[:150]}")
    try:  # 예전 종목 언급에 긍정·중립·부정을 조금씩 붙인다 (한 번에 하려면 '종목판정' 명령)
        if stone_backfill(videos, cfg("STONE_PER_RUN", 80)):
            save(videos)
    except Exception as e:
        print(f"종목 판정 오류: {str(e)[:150]}")
    try:
        fix_all(videos)
        build_known_people(videos)
        if fix_people_all(videos) + people_recheck(videos, state) + split_hosts(videos):
            save(videos)  # 출연자 이름 보정과 진행자 분리를 저장한다 (전에는 저장이 빠져 매번 다시 고치고 있었다)
    except Exception as e:
        print(f"이름 표기 정리 중 오류: {str(e)[:120]}")
    # 운영 알림: 오래 요약이 없거나 자막이 계속 실패하면 텔레그램으로 알린다
    now_k = datetime.datetime.now(KST)
    if done:
        state["last_ok"] = now_k.strftime("%Y-%m-%dT%H:%M")
    lo = state.get("last_ok")
    if lo and (now_k.replace(tzinfo=None) - datetime.datetime.fromisoformat(lo)).total_seconds() > 16 * 3600:  # 밤사이 새 영상이 없는 시간을 감안해 16시간
        tg_alert(state, "noop-" + lo, f"마지막으로 요약에 성공한 지 16시간이 넘었다 (마지막 성공 {lo}). Actions 로그를 확인해 봐라.")
    # 로봇 의심이 실행 세 번 연달아 이어지면 일시적인 게 아니라 쿠키 문제일 가능성이 크다
    state["bot_runs"] = (state.get("bot_runs") or 0) + 1 if bot_blocked else (0 if n_tr else state.get("bot_runs") or 0)
    if bot_blocked:
        print(f"유튜브 로봇 의심으로 이번 실행의 자막 요청을 멈췄다 (연속 {state['bot_runs']}번째 실행). 보통 몇 시간 지나면 풀린다.")
    if px_n:  # 프록시 사용량 기록 (요금 가늠용. 자막 한 번에 대략 0.3~0.5MB)
        mon = now_k.strftime("%Y-%m")
        pu = state.setdefault("proxy_use", {})
        pu[mon] = pu.get(mon, 0) + px_n
        for k in sorted(state["proxy_use"])[:-3]:
            state["proxy_use"].pop(k, None)
        print(f"프록시 자막 요청: 이번 실행 {px_n}번 · 이번 달 {state['proxy_use'][mon]}번 (대략 {state['proxy_use'][mon] * 0.4:.0f}MB 추정)")
    if px_fail >= 4:
        tg_alert(state, f"proxy-{now_k.date().isoformat()}-{state.get('bot_alert_seq') or 0}", "프록시로 자막을 4번 연속 못 받았다. 웹셰어(webshare.io)에 들어가 남은 용량과 결제 상태를 확인해라. 용량이 남았는데도 계속 이러면 알려 달라.")
        state["bot_alerted"] = True
    if state["bot_runs"] >= 3:
        state["bot_alerted"] = True
        tg_alert(state, f"botrun-{now_k.date().isoformat()}-{state.get('bot_alert_seq') or 0}", f"실행 {state['bot_runs']}번 연달아 유튜브가 자막 요청을 로봇으로 의심해 막았다. 일시적인 차단이 아니라 쿠키 문제일 수 있다. 부계정으로 쿠키를 다시 내보내서 YOUTUBE_COOKIES 비밀값을 바꿔라.")
    if tr_fail >= 5:
        tg_alert(state, "cookie-" + now_k.date().isoformat(), "자막을 5번 연속 못 받았다. 유튜브 쿠키가 만료됐을 수 있다. 부계정으로 쿠키를 다시 내보내서 YOUTUBE_COOKIES 비밀값을 바꿔라.")
    tg_notes(state)
    fresh_brief_before_post(state, videos)
    # 스레드 초안·재료 자동 발송은 12월 17일부터 끈다 (글은 Claude에게 직접 부탁한다).
    # 다시 켜려면 summarize.yml의 env에 THREADS_AUTO: "1"을 넣는다. 텔레그램 채널 글은 이것과 상관없이 그대로 나간다.
    if os.environ.get("THREADS_AUTO") == "1":
        threads_draft(state, videos)
    else:
        print("스레드 초안: 자동 발송은 꺼 두었다")
    try:
        nm_why(state, videos)
    except Exception as e:
        print(f"지표 '왜' 한 줄 실패: {str(e)[:120]}")
    channel_post(state, videos=videos)
    blog_draft(state, videos=videos)
    blog_day_draft(state, videos=videos)
    write_json(STATE, state)
    for m, c in state["models"].items():
        print(f"모델 누적 기록: {m} -> 성공 {c['ok']}, 바쁨 {c['busy']}, 사용불가 {c['dead']}")
    print(f"\n이번 실행: 성공 {done}편 (자막 {n_tr}편 · 영상 {n_vid}편) | 영상 예산 {spent // 60}분 사용 / 지금까지 쓸 수 있는 시간 {budget // 60}분 ({slot_name}, 오후 5시 초기화)")
    return 0


def remove_videos(targets):
    """사이트에서 영상을 지운다. 대상은 영상 주소(또는 ID), 또는 제목에 들어간 단어다. 지운 영상은 다시 요약하지 않는다."""
    videos = load()
    state = read_json(STATE, {})
    state.setdefault("skipped", {})
    removed = []
    for t in targets:
        vid = video_id(t) or (t if re.fullmatch(r"[A-Za-z0-9_-]{11}", t) else None)
        hits = [v for v in videos if video_id(v.get("url")) == vid] if vid else [v for v in videos if t in v.get("title", "")]
        if len(hits) != 1:
            print(f"삭제하지 않았다: '{t}'에 맞는 영상이 {len(hits)}편이라 하나로 정해지지 않는다.")
            for v in hits[:5]:
                print(f"  - {v.get('title')}")
            continue
        v = hits[0]
        videos.remove(v)
        state["skipped"][video_id(v.get("url"))] = "직접 삭제"
        removed.append(v.get("title"))
    if removed:
        save(videos)
        write_json(STATE, state)
    for r in removed:
        print(f"삭제함: {r}")
    print(f"삭제 {len(removed)}편")
    return 0


# ---------- 기존 영상 정리: 긴 결론을 짧게, 숫자에 지표 이름 붙이기 ----------
def tidy_schemas():
    from pydantic import BaseModel

    class Cn(BaseModel):
        id: str
        conclusion: str

    class Cns(BaseModel):
        items: list[Cn]

    class Lb(BaseModel):
        key: str
        label: str

    class Lbs(BaseModel):
        items: list[Lb]

    return Cns, Lbs


def tidy():
    if not os.environ.get("GEMINI_API_KEY"):
        print("GEMINI_API_KEY가 없다.")
        return 1
    Cns, Lbs = tidy_schemas()
    videos = load()
    max_len = cfg("TIDY_MAX_LEN", 70)
    models = ("TIDY_MODELS", "gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-3.6-flash")

    # 1) 긴 결론 다시 쓰기
    longs = [v for v in videos if len(v.get("conclusion", "")) > max_len]
    print(f"결론이 {max_len}자보다 긴 영상: {len(longs)}편")
    changed = 0
    for i in range(0, len(longs), 15):
        chunk = longs[i:i + 15]
        payload = [{"id": video_id(v["url"]), "title": v["title"], "conclusion": v["conclusion"]} for v in chunk]
        prompt = ("아래는 영상 제목과 현재의 한 줄 결론이다. 결론을 읽기 쉽게 다시 쓴다.\n"
                  "규칙: 공백 포함 55자 안팎, 최대 두 문장(한 문장이 자연스러우면 한 문장). 쉼표로 정보를 이어 붙이지 않고 핵심 하나만 담는다. "
                  "현재 결론과 제목에 있는 내용만 쓴다. '~다' 문체. id는 그대로 돌려준다.\n입력(JSON):\n" + json.dumps(payload, ensure_ascii=False))
        try:
            data = call_json(prompt, lambda: Cns, *models, 180)
        except Exception as e:
            print(f"  결론 다시 쓰기 실패: {str(e)[:150]}")
            break
        new = {str(x.get("id")): (x.get("conclusion") or "").strip() for x in data.get("items", [])}
        for v in chunk:
            n = new.get(video_id(v["url"]))
            if n and len(n) < len(v["conclusion"]):
                v["conclusion"] = n
                changed += 1
        save(videos)
    print(f"결론을 줄인 영상: {changed}편")

    # 2) 숫자에 지표 이름 붙이기
    todo = []
    for v in videos:
        for j, n in enumerate(v.get("numbers") or []):
            if len(n) < 4 or not n[3]:
                todo.append((v, j))
    print(f"지표 이름이 없는 숫자: {len(todo)}개")
    labeled = 0
    for i in range(0, len(todo), 40):
        chunk = todo[i:i + 40]
        payload = [{"key": f"{video_id(v['url'])}:{j}", "title": v["title"], "value": v["numbers"][j][1], "note": v["numbers"][j][2]} for v, j in chunk]
        prompt = ("아래는 영상에서 나온 숫자와 그 설명이다. 각 숫자가 가리키는 지표 이름(label)을 짧은 명사구로 붙인다.\n"
                  "규칙: 같은 지표는 항상 같은 이름으로 쓴다(예: 코스닥 지수, 코스피 지수, 미국 국채 금리, 원/달러 환율, 신용잔고, 외국인 순매도). "
                  "지표라고 하기 어려우면 '기타'로 쓴다. key는 그대로 돌려준다.\n입력(JSON):\n" + json.dumps(payload, ensure_ascii=False))
        try:
            data = call_json(prompt, lambda: Lbs, *models, 180)
        except Exception as e:
            print(f"  지표 이름 붙이기 실패: {str(e)[:150]}")
            break
        lab = {str(x.get("key")): (x.get("label") or "").strip()[:20] for x in data.get("items", [])}
        for v, j in chunk:
            n = v["numbers"][j]
            l = lab.get(f"{video_id(v['url'])}:{j}") or "기타"
            v["numbers"][j] = (n[:3] + [l]) if len(n) >= 3 else n
            labeled += 1
        save(videos)
    print(f"지표 이름을 붙인 숫자: {labeled}개")
    return 0


def diagnose():
    """채널별로 최근 영상이 왜 수집되었는지/안 되었는지 보여 준다. (제미나이를 부르지 않는다)"""
    channels = read_json(CHANNELS, [])
    state = read_json(STATE, {})
    skipped, failed, topic = state.get("skipped", {}), state.get("failed", {}), state.get("topic", {})
    have = {video_id(v.get("url")) for v in load() + read_json(ARCHIVE, [])}
    now = datetime.datetime.now(datetime.timezone.utc)
    max_age = cfg("MAX_AGE_DAYS", 2)
    for ch in channels:
        print(f"\n== {ch.get('name')} ({ch.get('handle')}) ==")
        cid = ch.get("id")
        try:
            cid = cid or resolve_channel_id(ch["handle"])
            author, entries = fetch_entries(cid)
        except Exception as e:
            print(f"  영상 목록을 가져오지 못했다: {str(e)[:150]}")
            continue
        if not entries:
            print("  피드가 비어 있다.")
            continue
        newest = (now - entries[0]["published"]).total_seconds() / 3600
        print(f"  채널 이름 {author} | 피드 {len(entries)}편 | 가장 최신 영상: {newest:.0f}시간 전 | 최근 {max_age}일 이내: "
              f"{sum(1 for e in entries if (now - e['published']).total_seconds() <= max_age * 86400)}편")
        for e in entries[:8]:
            hrs = (now - e["published"]).total_seconds() / 3600
            age = f"{hrs:.0f}시간 전" if hrs < 48 else f"{hrs / 24:.0f}일 전"
            vid = e["id"]
            if vid in have:
                st = "요약되어 사이트에 있음"
            elif vid in skipped:
                st = "제외됨: " + skipped[vid]
            elif e["short"]:
                st = "쇼츠라서 제외"
            elif hrs > max_age * 24:
                st = f"올라온 지 {max_age}일이 지나 대상 아님"
            elif vid in failed:
                st = f"요약에 {failed[vid]}번 실패, 다시 시도 예정"
            elif topic.get(vid):
                st = "후보 (주제 통과, 처리 순서 대기)"
            else:
                st = "후보 (아직 주제 판단 전이거나 예산 때문에 대기)"
            print(f"  {age:>8} | {st} | {e['title'][:45]}")
    return 0


# ---------- 실행 ----------
def main(argv):
    if os.environ.get("NOTE_KEY"):
        return set_note(os.environ["NOTE_KEY"], os.environ.get("NOTE_TEXT", ""))
    tokens = [u for u in re.split(r"[\s,]+", " ".join(argv)) if u]
    removals = [t.split(":", 1)[1] for t in tokens if t.startswith(("삭제:", "remove:")) and t.split(":", 1)[1]]
    briefing = [t for t in tokens if t.startswith("브리핑")]
    weekly_t = [t for t in tokens if t.startswith("주간")]
    tidy_t = [t for t in tokens if t == "정리"]
    if tokens == ["종목"]:  # 종목 종합을 지금 전부 다시 만든다
        if not os.environ.get("GEMINI_API_KEY"):
            print("GEMINI_API_KEY가 없다.")
            return 1
        update_stock_digests(load(), force=True)
        return 0
    if tokens and tokens[0].split(":")[0] == "모델시험":  # 무료로 실제 호출이 되는지 짧게 시험한다 (저장 안 함)
        from google import genai
        client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
        arg = tokens[0].split(":", 1)[1] if ":" in tokens[0] else ""
        cands = [m.strip() for m in (arg or "gemini-4-hydrogen,gemini-3.5-flash,gemini-3.6-flash,gemini-3.7-flash").split(",") if m.strip()]
        for m in cands:
            t0 = time.time()
            try:
                r = client.models.generate_content(model=m, contents="한 단어로만 답해라: 맑은 날 하늘 색은?")
                print(f"  {m}: 된다 ({time.time() - t0:.1f}초) -> {(r.text or '').strip()[:20]}")
            except Exception as ex:
                msg = str(ex).splitlines()[0][:160] if str(ex) else type(ex).__name__
                print(f"  {m}: 안 된다 -> {msg}")
        return 0
    if tokens and tokens[0].split(":")[0] == "종목판정":  # 종목 언급마다 긍정·중립·부정을 한 번에 붙인다. 예: 종목판정:30 (최근 30일, 보관 영상 포함)
        days = int(tokens[0].split(":")[1]) if ":" in tokens[0] else 30
        since = (datetime.datetime.now(KST).date() - datetime.timedelta(days=days)).isoformat()
        videos, arch = load(), read_json(ARCHIVE, [])
        n1 = stone_backfill([v for v in videos if (v.get("date") or "") >= since], 4000)
        n2 = stone_backfill([v for v in arch if (v.get("date") or "") >= since], 4000)
        if n1:
            save(videos)
        if n2:
            write_json(ARCHIVE, arch)
        print(f"종목 판정: 최근 {days}일 영상 {n1}줄, 보관 영상 {n2}줄")
        return 0
    if tokens and tokens[0].split(":")[0] == "분위기재판정":  # 최근 영상의 긍정·중립·부정을 새 기준으로 다시 매긴다. 예: 분위기재판정:3 (최근 3일)
        days = int(tokens[0].split(":")[1]) if ":" in tokens[0] else 3
        videos = load()
        arch = read_json(ARCHIVE, [])
        since = (datetime.datetime.now(KST).date() - datetime.timedelta(days=days)).isoformat()
        tgt = [v for v in videos if (v.get("date") or "") >= since]
        tga = [v for v in arch if (v.get("date") or "") >= since and v.get("conclusion")]  # 온도 그래프용 지난 기록도 같이
        changed = rejudge_moods(tgt)
        ca = rejudge_moods(tga) if tga else 0
        if changed:
            save(videos)
        if ca:
            write_json(ARCHIVE, arch)
        print(f"분위기 다시 매기기: 최근 {days}일 영상 {len(tgt)}편 중 {changed}편, 보관 영상 {len(tga)}편 중 {ca}편 바뀌었다")
        return 0
    if tokens == ["모델목록"]:  # 이 API 키로 쓸 수 있는 제미나이 모델을 보여 준다
        from google import genai
        client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
        names = []
        for m in client.models.list():
            acts = getattr(m, "supported_actions", None) or []
            if "generateContent" in acts and "gemini" in (m.name or ""):
                names.append(m.name.replace("models/", ""))
        print("쓸 수 있는 제미나이 모델 (글 만들기 가능):")
        for n in sorted(names):
            print("  " + n)
        return 0
    if any(t == "진단" for t in tokens) and len(tokens) == 1:
        return diagnose()
    if tokens and tokens[0] == "블로그:일간":  # 오늘 브리핑으로 만든 일간 블로그 초안을 지금 받아 본다
        if not tg_ok():
            print("TELEGRAM_BOT_TOKEN 또는 TELEGRAM_CHAT_ID 비밀값이 없다.")
            return 1
        blog_day_draft(read_json(STATE, {}), force=True)
        return 0
    if tokens and tokens[0] == "블로그":  # 블로그용 주간 결산 초안을 지금 텔레그램으로 받아 본다
        if not tg_ok():
            print("TELEGRAM_BOT_TOKEN 또는 TELEGRAM_CHAT_ID 비밀값이 없다.")
            return 1
        blog_draft(read_json(STATE, {}), force=True)
        return 0
    if tokens and tokens[0].split(":")[0] == "채널":  # 텔레그램 채널에 지금 올려 본다. 예: 채널:am (오전 시황) / 채널:pm (오늘 브리핑) / 채널:sat (이번 주 주간)
        st = read_json(STATE, {})
        channel_post(st, force=tokens[0].split(":", 1)[1] if ":" in tokens[0] else "pm")
        write_json(STATE, st)
        return 0
    if tokens and tokens[0].split(":")[0] == "스레드":  # 스레드 초안을 지금 텔레그램으로 보내 본다. 예: 스레드:pm (am·pm·sat·sun)
        slot = tokens[0].split(":", 1)[1] if ":" in tokens[0] else "pm"
        if not (os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID")):
            print("TELEGRAM_BOT_TOKEN 또는 TELEGRAM_CHAT_ID 비밀값이 없다. GitHub 비밀 저장 공간에 넣었는지 확인해라.")
            return 1
        st = read_json(STATE, {})
        threads_draft(st, load(), force=slot if slot in ("am", "pm", "sat", "sun") else "pm")
        return 0
    if tokens and tokens[0].split(":")[0] == "자막테스트":
        return transcript_test(tokens[0].split(":", 1)[1] if ":" in tokens[0] else "")
    if tokens == ["복구"]:  # '경제 무관'으로 빠졌던 영상을 다시 후보로 돌리고 바로 수집을 돌린다
        state = read_json(STATE, {})
        sk, tp = state.setdefault("skipped", {}), state.setdefault("topic", {})
        back = [k for k, why in sk.items() if str(why).startswith("경제 무관")]
        for k in back:
            sk.pop(k, None)
            tp.pop(k, None)
        write_json(STATE, state)
        print(f"'경제 무관'으로 제외됐던 영상 {len(back)}편을 다시 후보로 돌렸다. (올라온 지 {cfg('MAX_AGE_DAYS', 2)}일 안의 영상만 다시 처리된다)")
        return auto()
    urls = [t for t in tokens if not t.startswith(("삭제:", "remove:", "브리핑", "주간")) and t != "정리"]
    if tidy_t and not urls and not removals:
        return tidy()
    if weekly_t and not urls and not removals:
        return force_weekly(weekly_t[0].split(":", 1)[1] if ":" in weekly_t[0] else "")
    if briefing and not urls and not removals:
        return force_brief(briefing[0].split(":", 1)[1] if ":" in briefing[0] else "")
    if removals:
        code = remove_videos(removals)
        if not urls:
            return code
    if not urls:
        return auto()
    if not os.environ.get("GEMINI_API_KEY"):
        print("GEMINI_API_KEY가 없다. GitHub 비밀 저장 공간에 키를 넣었는지 확인해라.")
        return 1

    videos = load()
    have = {video_id(v.get("url")) for v in videos + read_json(ARCHIVE, [])}
    ok, failed = [], []
    for u in urls:
        vid = video_id(u)
        if not vid:
            failed.append((u, "영상 ID를 찾을 수 없는 주소"))
            continue
        if vid in have:
            print(f"이미 있는 영상이라 건너뜀: {vid}")
            continue
        print(f"요약 시작: {vid}")
        try:
            title, channel, date = get_meta(vid)
            summary = call_gemini(f"https://www.youtube.com/watch?v={vid}")
            entry = clean(summary, f"https://www.youtube.com/watch?v={vid}", title, channel, date)
            videos.insert(0, entry)
            have.add(vid)
            ok.append(vid)
            save(videos)  # 한 편 끝날 때마다 저장
            print(f"  완료: {title}")
        except Exception as e:
            failed.append((u, str(e)))
            print(f"  실패: {e}")
        time.sleep(5)

    print(f"\n성공 {len(ok)}편, 실패 {len(failed)}편")
    for u, why in failed:
        print(f"  - {u}: {why}")
    return 1 if failed and not ok else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
