#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
채용 공고 수집기 — 잡코리아 / 사람인 / 원티드 / 링크드인
=========================================================
실행할 때마다 네 사이트를 직접 조회해 Kotlin/안드로이드/모바일/AOSP 공고를
모아 index.html 을 새로 생성한다.

- 마감된 공고(마감일이 오늘 이전)는 제외
- 정렬은 "등록일(게시일) 최신순" — 등록일을 못 구한 공고는 맨 뒤
- D-day 는 "실행 시점의 오늘 날짜" 기준으로 계산
- 생성된 HTML 에도 JS 를 심어, 파일을 '열 때마다' D-day 가 다시 계산되고
  그 사이 마감일이 지난 공고는 자동으로 '마감' 처리된다.

의존성 없음(파이썬 표준 라이브러리만). 실행:  python3 update_jobs.py
"""

import json
import re
import sys
import html
import urllib.parse
import urllib.request
from datetime import date, datetime
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser

# ─── 설정 ──────────────────────────────────────────────────────────────────
KEYWORDS = ["안드로이드", "AOSP", "모바일 개발자", "Kotlin"]
# 링크드인은 영문 검색이 유효 → 별도 키워드
LINKEDIN_KEYWORDS = ["Android Developer", "AOSP", "Kotlin", "Mobile Developer"]
# Kotlin 검색은 백엔드(Kotlin+Spring)가 섞이므로, 아래 단어가 제목에 있어야 채택
RELEVANT = re.compile(r"안드로이드|android|aosp|모바일|mobile|\baos\b|kotlin", re.I)
# 단, 명백한 백엔드/서버 공고는 제외(안드로이드 단어가 없을 때만 적용)
ANDROIDISH = re.compile(r"안드로이드|android|aosp|모바일|mobile|\baos\b", re.I)

OUTFILE = "index.html"
TIMEOUT = 20
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36")
TODAY = date.today()


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA,
                                               "Accept-Language": "ko-KR,ko;q=0.9"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return r.read().decode("utf-8", "ignore")


# ─── 마감일 텍스트 → date 파싱 ──────────────────────────────────────────────
ONGOING = re.compile(r"상시|수시|채용\s*시|충원|채용시|편성|마감일\s*없")


def parse_deadline(text):
    """반환: ('date', date) | ('ongoing', None) | ('closed', None) | ('unknown', None)"""
    if not text:
        return ("unknown", None)
    t = text.strip()
    if "오늘마감" in t:
        return ("date", TODAY)
    if "내일마감" in t:
        return ("date", date.fromordinal(TODAY.toordinal() + 1))
    if ONGOING.search(t):
        return ("ongoing", None)
    if re.search(r"^마감|마감$|마감됨|접수마감", t) and "마감일" not in t:
        return ("closed", None)
    m = re.search(r"D-(\d+)", t)
    if m:
        return ("date", date.fromordinal(TODAY.toordinal() + int(m.group(1))))
    # YYYY.MM.DD / YYYY-MM-DD
    m = re.search(r"(20\d\d)[.\-/](\d{1,2})[.\-/](\d{1,2})", t)
    if m:
        y, mo, d = map(int, m.groups())
        try:
            return ("date", date(y, mo, d))
        except ValueError:
            return ("unknown", None)
    # ~ MM/DD  (연도 없음 → 가장 가까운 미래 연도로 보정)
    m = re.search(r"(\d{1,2})/(\d{1,2})", t)
    if m:
        mo, d = int(m.group(1)), int(m.group(2))
        for y in (TODAY.year, TODAY.year + 1):
            try:
                cand = date(y, mo, d)
            except ValueError:
                continue
            if cand >= TODAY:
                return ("date", cand)
        return ("unknown", None)
    return ("unknown", None)


# ─── 등록일(게시일) 텍스트 → date ───────────────────────────────────────────
def parse_posted(text):
    """'2026-07-15' / '2026.07.15' / '등록일 26/07/21' → date | None (미래 날짜는 버림)"""
    if not text:
        return None
    t = text.strip()
    m = re.search(r"(20\d\d)[.\-/](\d{1,2})[.\-/](\d{1,2})", t)
    if not m:
        # YY/MM/DD (사람인 job_day)
        m2 = re.search(r"\b(\d{2})[.\-/](\d{1,2})[.\-/](\d{1,2})\b", t)
        if not m2:
            return None
        y, mo, d = 2000 + int(m2.group(1)), int(m2.group(2)), int(m2.group(3))
    else:
        y, mo, d = map(int, m.groups())
    try:
        p = date(y, mo, d)
    except ValueError:
        return None
    return None if p > TODAY else p


# ─── 원티드 (JSON API) ──────────────────────────────────────────────────────
def fetch_wanted(keyword):
    q = urllib.parse.quote(keyword)
    url = (f"https://www.wanted.co.kr/api/v4/jobs?country=kr"
           f"&job_sort=job.latest_order&years=-1&locations=all&query={q}&limit=40")
    out = []
    try:
        data = json.loads(get(url)).get("data", [])
    except Exception as e:
        print(f"  [wanted] {keyword} 실패: {e}", file=sys.stderr)
        return out
    for j in data:
        title = (j.get("position") or "").strip()
        if not RELEVANT.search(title) and not ANDROIDISH.search(title):
            continue
        comp = (j.get("company") or {}).get("name", "").strip()
        loc = j.get("address", {}).get("location", "") or ""
        out.append({
            "source": "wanted", "id": str(j.get("id")),
            "title": title, "company": comp, "location": loc.strip(),
            "url": f"https://www.wanted.co.kr/wd/{j.get('id')}",
            # 원티드 API 는 진행 중 공고만 반환(마감 미노출) → 상시 취급
            "kind": "ongoing", "deadline": None, "posted": None,
        })
    return out


def wanted_posted(it):
    """원티드 목록 API 에는 등록일이 없다 → 상세 페이지 JSON-LD datePosted 로 보강."""
    try:
        h = get(it["url"])
    except Exception:
        return it
    m = re.search(r'"datePosted"\s*:\s*"(\d{4}-\d{2}-\d{2})"', h)
    if m:
        it["posted"] = parse_posted(m.group(1))
    return it


# ─── 사람인 (검색 HTML) ─────────────────────────────────────────────────────
class SaraminParser(HTMLParser):
    """item_recruit 블록 단위로 title/company/location/deadline 추출."""
    def __init__(self):
        super().__init__()
        self.items = []
        self.cur = None
        self.capture = None        # 'company' | 'loc' | 'date'
        self.depth = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class", "")
        if tag == "div" and "item_recruit" in cls:
            self.cur = {"id": a.get("value", ""), "title": "", "company": "",
                        "location": [], "datetext": "", "daytext": ""}
            self.depth = 1
            return
        if self.cur is None:
            return
        if tag == "div":
            self.depth += 1
        if tag == "a" and "title" in a and "job_tit" in self._parent_cls:
            pass
        # 제목: <h2 class="job_tit"><a title="...">
        if tag == "h2" and "job_tit" in cls:
            self._inh2 = True
        if tag == "a" and getattr(self, "_inh2", False) and not self.cur["title"]:
            self.cur["title"] = html.unescape(a.get("title", "")).strip()
            if a.get("href"):
                m = re.search(r"rec_idx=(\d+)", a["href"])
                if m:
                    self.cur["id"] = m.group(1)
        if tag == "strong" and "corp_name" in cls:
            self.capture = "company"
        if tag == "div" and "job_condition" in cls:
            self.capture = "loc"
        if tag == "span" and "date" in cls.split():
            self.capture = "date"
        # 등록일/수정일: <span class="job_day">등록일 26/07/21</span>
        if tag == "span" and "job_day" in cls.split():
            self.capture = "day"

    def handle_endtag(self, tag):
        if tag == "h2":
            self._inh2 = False
        if self.cur is None:
            return
        if tag in ("strong", "span") and self.capture in ("company", "date", "day"):
            self.capture = None
        if tag == "div":
            self.depth -= 1
            if self.capture == "loc":
                self.capture = None
            if self.depth <= 0:
                # 블록 종료
                self.cur["location"] = " ".join(self.cur["location"][:2])
                self.items.append(self.cur)
                self.cur = None

    def handle_data(self, data):
        if self.cur is None or not self.capture:
            return
        s = data.strip()
        if not s:
            return
        if self.capture == "company" and not self.cur["company"]:
            self.cur["company"] = s
        elif self.capture == "loc":
            if s not in ("·", "|"):
                self.cur["location"].append(s)
        elif self.capture == "date":
            self.cur["datetext"] += s
        elif self.capture == "day":
            self.cur["daytext"] += s

    @property
    def _parent_cls(self):
        return ""


def fetch_saramin(keyword):
    q = urllib.parse.quote(keyword)
    url = (f"https://www.saramin.co.kr/zf_user/search/recruit?searchType=search"
           f"&searchword={q}&recruitSort=relation&recruitPageCount=50")
    out = []
    try:
        h = get(url)
    except Exception as e:
        print(f"  [saramin] {keyword} 실패: {e}", file=sys.stderr)
        return out
    p = SaraminParser()
    p.feed(h)
    for it in p.items:
        title = it["title"]
        if not title or not it["id"]:
            continue
        if not RELEVANT.search(title):
            continue
        kind, dl = parse_deadline(it["datetext"])
        if kind == "closed":
            continue
        if kind == "date" and dl < TODAY:
            continue
        out.append({
            "source": "saramin", "id": it["id"],
            "title": title, "company": it["company"].strip() or "—",
            "location": it["location"].strip(),
            "url": f"https://www.saramin.co.kr/zf_user/jobs/relay/view?rec_idx={it['id']}",
            "kind": kind, "deadline": dl,
            "posted": parse_posted(it.get("daytext", "")),
        })
    return out


# ─── 잡코리아 (검색 → 상세 og 태그) ─────────────────────────────────────────
def jobkorea_ids(keyword):
    q = urllib.parse.quote(keyword)
    url = f"https://www.jobkorea.co.kr/Search/?stext={q}&tabType=recruit"
    try:
        h = get(url)
    except Exception as e:
        print(f"  [jobkorea] 검색 {keyword} 실패: {e}", file=sys.stderr)
        return []
    seen, ids = set(), []
    for m in re.finditer(r"GI_Read/(\d+)", h):
        if m.group(1) not in seen:
            seen.add(m.group(1))
            ids.append(m.group(1))
    return ids


def jobkorea_detail(gid):
    url = f"https://www.jobkorea.co.kr/Recruit/GI_Read/{gid}"
    try:
        h = get(url)
    except Exception:
        return None
    mt = re.search(r'<meta property="og:title" content="([^"]+)"', h)
    md = re.search(r'<meta property="og:description" content="([^"]*)"', h)
    if not mt:
        return None
    raw = html.unescape(mt.group(1))           # "회사 채용 - 제목 | 잡코리아"
    raw = re.sub(r"\s*\|\s*잡코리아\s*$", "", raw)
    company, title = "", raw
    m = re.match(r"(.+?)\s*채용\s*-\s*(.+)$", raw)
    if m:
        company, title = m.group(1).strip(), m.group(2).strip()
    desc = html.unescape(md.group(1)) if md else ""
    kind, dl = parse_deadline(desc)
    if kind == "unknown":  # 본문에서 한 번 더 시도
        m2 = re.search(r"마감일\s*[:：]?\s*(20\d\d[.\-]\d\d[.\-]\d\d)", h)
        if m2:
            kind, dl = parse_deadline(m2.group(1))
    # 지역
    loc = ""
    m = re.search(r"(서울|경기|인천|부산|대구|대전|광주|울산|세종|강원|충북|충남|전북|전남|경북|경남|제주)\s?\S{0,8}", desc)
    if m:
        loc = m.group(0).strip()
    # 등록일: 상세 페이지의 JobPosting JSON-LD
    mp = re.search(r'"datePosted"\s*:\s*"(\d{4}-\d{2}-\d{2})"', h)
    posted = parse_posted(mp.group(1)) if mp else None
    return {"source": "jobkorea", "id": gid, "title": title, "company": company or "—",
            "location": loc, "url": url, "kind": kind, "deadline": dl, "posted": posted}


def fetch_jobkorea(keywords):
    ids, seen = [], set()
    for kw in keywords:
        for gid in jobkorea_ids(kw)[:25]:
            if gid not in seen:
                seen.add(gid)
                ids.append(gid)
    out = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        for r in ex.map(jobkorea_detail, ids):
            if not r or not RELEVANT.search(r["title"]):
                continue
            if r["kind"] == "closed":
                continue
            if r["kind"] == "date" and r["deadline"] < TODAY:
                continue
            out.append(r)
    return out


# ─── 링크드인 (게스트 검색 API → HTML 조각) ────────────────────────────────
def _li_field(block, pattern):
    m = re.search(pattern, block, re.S)
    return html.unescape(m.group(1)).strip() if m else ""


def fetch_linkedin(keyword, location="South Korea"):
    """게스트 seeMoreJobPostings API 는 로그인 없이 카드 HTML 을 반환한다."""
    out = []
    q = urllib.parse.quote(keyword)
    loc = urllib.parse.quote(location)
    for start in (0, 25):
        url = ("https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/"
               f"search?keywords={q}&location={loc}&start={start}")
        try:
            h = get(url)
        except Exception as e:
            print(f"  [linkedin] {keyword} start={start} 실패: {e}", file=sys.stderr)
            break
        blocks = re.split(r"<li>", h)[1:]
        if not blocks:
            break
        for b in blocks:
            m = re.search(r"jobPosting:(\d+)", b)
            if not m:
                continue
            jid = m.group(1)
            title = _li_field(b, r'base-search-card__title">\s*(.*?)\s*</h3>')
            title = re.sub(r"\s+", " ", title).strip()
            if not title or not RELEVANT.search(title):
                continue
            company = _li_field(b, r'hidden-nested-link"[^>]*>\s*(.*?)\s*</a>') \
                or _li_field(b, r'base-search-card__subtitle">\s*(.*?)\s*</h4>')
            company = re.sub(r"\s+", " ", company).strip() or "—"
            location_txt = _li_field(b, r'job-search-card__location">\s*(.*?)\s*</span>')
            location_txt = re.sub(r"\s+", " ", location_txt).strip()
            href = _li_field(b, r'base-card__full-link[^>]*href="([^"]+)"')
            href = href.split("?")[0] or f"https://www.linkedin.com/jobs/view/{jid}"
            posted = _li_field(b, r'listdate[^>]*datetime="(\d{4}-\d{2}-\d{2})"')
            out.append({
                "source": "linkedin", "id": jid,
                "title": title, "company": company,
                "location": location_txt, "url": href,
                # 링크드인 게스트 API 는 진행 중 공고만 노출 → 상시 취급, 게시일 표기
                "kind": "ongoing", "deadline": None, "posted": parse_posted(posted),
            })
    return out


# ─── 정렬 & 렌더 ────────────────────────────────────────────────────────────
def sort_key(it):
    # 등록일(게시일) 최신순 → 등록일을 못 구한 공고는 맨 뒤(마감 임박 순)
    posted = it.get("posted")
    if posted:
        return (0, -posted.toordinal(), 0)
    if it["kind"] == "date" and it["deadline"]:
        return (1, 0, it["deadline"].toordinal())
    return (1, 0, 10 ** 7)


def row_html(it):
    title = html.escape(it["title"])
    comp = html.escape(it["company"])
    loc = html.escape(it["location"] or "")
    src = it["source"]
    srcname = {"jobkorea": "JOBKOREA", "saramin": "SARAMIN",
               "wanted": "WANTED", "linkedin": "LINKEDIN"}[src]
    if it["kind"] == "date" and it["deadline"]:
        iso = it["deadline"].isoformat()
        ddate = it["deadline"].strftime("%m/%d")
        data = f' data-deadline="{iso}"'
        badge = f'<span class="dday" data-dday><small>~{ddate}</small></span>'
        dl_txt = it["deadline"].strftime("%Y.%m.%d")
    elif it["kind"] == "ongoing":
        data = ' data-ongoing="1"'
        badge = '<span class="dday g">상시<small>OPEN</small></span>'
        dl_txt = "상시 채용중"
    else:
        data = ' data-unknown="1"'
        badge = '<span class="dday">?<small>확인필요</small></span>'
        dl_txt = "마감일 확인 필요"
    # 등록일(정렬 기준) — 해가 바뀐 공고는 연도까지 표기
    posted = it.get("posted")
    if posted:
        fmt = "%y.%m.%d" if posted.year != TODAY.year else "%m.%d"
        data += f' data-posted="{posted.isoformat()}"'
        posted_html = f'<span class="posted">등록 {posted.strftime(fmt)}</span>'
    else:
        posted_html = '<span class="posted n">등록일 미확인</span>'
    loc_html = f'<span class="loc">{loc}</span>' if loc else ""
    return f"""      <li class="row"{data}>
        {badge}
        <span class="ttl"><a href="{it['url']}" target="_blank" rel="noopener">{title}</a></span>
        <span class="meta"><span class="co">{comp}</span>{loc_html}</span>
        <span class="right"><span class="src {src[:2]}">{srcname}</span><span class="deadline">{posted_html}<span class="sep">·</span><span data-dltxt>{dl_txt}</span></span></span>
      </li>"""


def section_html(no, name, meta, items):
    rows = "\n".join(row_html(it) for it in items) or '      <li class="row"><span class="meta">조회된 공고가 없습니다.</span></li>'
    return f"""  <section class="track">
    <div class="track-head">
      <span class="track-no">{no}</span>
      <h2 class="track-title">{name} <span class="cnt">{len(items)}</span></h2>
      <span class="track-meta">{meta}</span>
    </div>
    <ul class="rows">
{rows}
    </ul>
  </section>"""


PAGE = """<title>채용 큐 · Android/AOSP · {stamp}</title>
<style>
  :root{{
    --ground:#E7EAEE;--surface:#FFFFFF;--surface-2:#F4F6F8;--text:#161B22;--muted:#5B6675;--line:#D5DAE0;
    --accent:#4338CA;--urgent:#DC2626;--warn:#C2410C;--ok:#15803D;
    --mono:ui-monospace,"SF Mono","JetBrains Mono",Menlo,monospace;
    --sans:-apple-system,"Apple SD Gothic Neo","Pretendard",system-ui,"Segoe UI",sans-serif;
  }}
  *{{box-sizing:border-box;}} html{{-webkit-text-size-adjust:100%;}}
  body{{margin:0;background:var(--ground);color:var(--text);font-family:var(--sans);line-height:1.5;font-feature-settings:"tnum" 1;padding:clamp(20px,5vw,64px) clamp(16px,4vw,40px);}}
  .wrap{{max-width:980px;margin:0 auto;}}
  .eyebrow{{font-family:var(--mono);font-size:12px;letter-spacing:.18em;text-transform:uppercase;color:var(--muted);margin:0 0 14px;display:flex;align-items:center;gap:10px;flex-wrap:wrap;}}
  .eyebrow .dot{{width:7px;height:7px;border-radius:50%;background:var(--ok);box-shadow:0 0 0 4px rgba(21,128,61,.14);}}
  h1{{font-size:clamp(34px,7vw,62px);line-height:1.02;margin:0;font-weight:800;letter-spacing:-.03em;}}
  h1 b{{color:var(--accent);}}
  .lede{{margin:18px 0 0;max-width:62ch;color:var(--muted);font-size:clamp(15px,2vw,17px);}}
  .stats{{display:flex;flex-wrap:wrap;gap:8px;margin:26px 0 4px;}}
  .stat{{font-family:var(--mono);font-size:12.5px;background:var(--surface);border:1px solid var(--line);border-radius:999px;padding:7px 13px;display:inline-flex;align-items:center;gap:7px;}}
  .stat .sw{{width:8px;height:8px;border-radius:2px;}}
  .track{{margin-top:clamp(40px,6vw,72px);}}
  .track-head{{display:flex;align-items:baseline;gap:14px;border-bottom:2px solid var(--text);padding-bottom:10px;margin-bottom:2px;}}
  .track-no{{font-family:var(--mono);font-size:13px;color:var(--accent);font-weight:600;}}
  .track-title{{font-size:clamp(19px,3vw,24px);font-weight:750;letter-spacing:-.02em;margin:0;}}
  .track-title .cnt{{font-family:var(--mono);font-size:14px;color:var(--muted);font-weight:500;}}
  .track-meta{{font-family:var(--mono);font-size:12px;color:var(--muted);margin-left:auto;}}
  ul.rows{{list-style:none;margin:0;padding:0;}}
  li.row{{display:grid;grid-template-columns:64px 1fr auto;gap:6px 18px;align-items:center;padding:15px 8px 15px 4px;border-bottom:1px solid var(--line);transition:background .12s ease;}}
  li.row:hover{{background:var(--surface);}}
  li.row.closed{{opacity:.4;}} li.row.closed .ttl a{{text-decoration:line-through;}}
  .dday{{grid-row:1/3;font-family:var(--mono);font-weight:700;font-size:14px;text-align:center;padding:8px 0;border-radius:8px;border:1px solid var(--line);background:var(--surface-2);color:var(--muted);line-height:1.1;}}
  .dday small{{display:block;font-size:9px;font-weight:500;letter-spacing:.05em;opacity:.7;}}
  .dday.r{{color:var(--urgent);border-color:rgba(220,38,38,.35);background:rgba(220,38,38,.07);}}
  .dday.a{{color:var(--warn);border-color:rgba(194,65,12,.35);background:rgba(194,65,12,.07);}}
  .dday.g{{color:var(--ok);border-color:rgba(21,128,61,.3);background:rgba(21,128,61,.06);}}
  .dday.x{{color:var(--muted);}}
  .ttl{{font-weight:650;font-size:16px;letter-spacing:-.01em;}}
  .ttl a{{color:inherit;text-decoration:none;background:linear-gradient(var(--accent),var(--accent)) left bottom/0 1.5px no-repeat;transition:background-size .2s;}}
  .ttl a:hover,.ttl a:focus-visible{{background-size:100% 1.5px;color:var(--accent);outline:none;}}
  .meta{{grid-column:2;font-size:13.5px;color:var(--muted);display:flex;flex-wrap:wrap;gap:6px 12px;align-items:center;}}
  .meta .co{{color:var(--text);font-weight:600;}}
  .meta .loc::before{{content:"·";margin-right:8px;color:var(--line);}}
  .right{{grid-column:3;grid-row:1/3;display:flex;flex-direction:column;align-items:flex-end;gap:7px;}}
  .src{{font-family:var(--mono);font-size:10.5px;letter-spacing:.08em;padding:3px 8px;border-radius:5px;font-weight:600;}}
  .src.jo{{background:#FCEEE6;color:#b4500f;}} .src.sa{{background:#E9F3EC;color:#15803d;}} .src.wa{{background:#EAF1FB;color:#1d4ed8;}} .src.li{{background:#E3EEF9;color:#0a66c2;}}
  .deadline{{font-family:var(--mono);font-size:11.5px;color:var(--muted);white-space:nowrap;display:flex;gap:6px;align-items:center;}}
  .posted{{color:var(--text);font-weight:600;}} .posted.n{{color:var(--muted);font-weight:400;}}
  .deadline .sep{{color:var(--line);}}
  footer{{margin-top:48px;font-family:var(--mono);font-size:12px;color:var(--muted);line-height:1.8;border-top:1px solid var(--line);padding-top:20px;}}
  footer b{{color:var(--text);}}
  @media (max-width:560px){{li.row{{grid-template-columns:54px 1fr;}}.right{{grid-column:1/3;grid-row:auto;flex-direction:row;align-items:center;padding-left:62px;}}.meta{{grid-column:2;}}}}
  @media (prefers-reduced-motion:reduce){{*{{transition:none!important;}}}}
</style>

<div class="wrap">
  <header>
    <p class="eyebrow"><span class="dot"></span>채용 큐 · <span id="stamp">{stamp}</span> 생성 · 마감 제외</p>
    <h1>진행 중인<br>Android · AOSP 공고 <b id="total">{total}</b>건</h1>
    <p class="lede">잡코리아·사람인·원티드·링크드인을 직접 조회해 모은 Kotlin/안드로이드/모바일/AOSP 포지션. <b>등록일 최신순</b> 정렬이며, 이 페이지를 열 때마다 오늘 날짜 기준으로 D-day가 다시 계산되고 마감된 공고는 흐리게 처리됩니다.</p>
    <div class="stats">
      <span class="stat"><span class="sw" style="background:var(--accent)"></span>최근 7일 등록 <b id="s-new">0</b></span>
      <span class="stat"><span class="sw" style="background:var(--urgent)"></span>임박 D-7 이내 <b id="s-urgent">0</b></span>
      <span class="stat"><span class="sw" style="background:var(--ok)"></span>여유·상시 <b id="s-open">0</b></span>
      <span class="stat">잡코리아 {n_jk}</span>
      <span class="stat">사람인 {n_sa}</span>
      <span class="stat">원티드 {n_wt}</span>
      <span class="stat">링크드인 {n_li}</span>
    </div>
  </header>

{sections}

  <footer>
    <b>생성</b> {stamp} · <b>출처</b> 잡코리아 · 사람인 · 원티드 · 링크드인<br>
    <b>정렬</b> 등록일(게시일) 최신순 — 등록일을 확인하지 못한 공고는 각 섹션 맨 뒤에 마감 임박 순으로 배치.<br>
    등록일 출처는 잡코리아·원티드 상세 페이지의 구조화 데이터, 사람인 검색 결과의 등록일/수정일, 링크드인 카드의 게시일.<br>
    마감일은 기업 사정으로 조기 마감·변경될 수 있음 · 갱신하려면 <b>python3 update_jobs.py</b> 재실행.
  </footer>
</div>

<script>
// 페이지를 열 때마다 오늘 기준으로 D-day 재계산
(function(){{
  var today = new Date(); today.setHours(0,0,0,0);
  var urgent = 0, open = 0, live = 0, fresh = 0;
  document.querySelectorAll('li.row').forEach(function(li){{
    var badge = li.querySelector('.dday'); if(!badge) return;
    // 등록일 기준 최근 7일 집계
    var pIso = li.getAttribute('data-posted');
    if(pIso){{
      var pd = new Date(pIso+'T00:00:00');
      if(Math.round((today - pd)/86400000) <= 7) fresh++;
    }}
    if(li.hasAttribute('data-ongoing')){{ open++; live++; return; }}
    if(li.hasAttribute('data-unknown')){{ return; }}
    var iso = li.getAttribute('data-deadline'); if(!iso) return;
    var dl = new Date(iso+'T00:00:00');
    var days = Math.round((dl - today)/86400000);
    var small = badge.querySelector('small');
    var smallTxt = small ? small.outerHTML : '';
    badge.classList.remove('r','a','g','x');
    if(days < 0){{
      li.classList.add('closed'); badge.classList.add('x');
      badge.innerHTML = '마감' + smallTxt;
      var dt = li.querySelector('[data-dltxt]'); if(dt) dt.textContent = '마감됨';
    }} else {{
      live++;
      if(days <= 7){{ badge.classList.add('r'); urgent++; }}
      else if(days <= 14){{ badge.classList.add('a'); open++; }}
      else {{ badge.classList.add('g'); open++; }}
      badge.innerHTML = (days===0?'D-DAY':'D-'+days) + smallTxt;
    }}
  }});
  var e;
  if(e=document.getElementById('s-new')) e.textContent = fresh;
  if(e=document.getElementById('s-urgent')) e.textContent = urgent;
  if(e=document.getElementById('s-open')) e.textContent = open;
  if(e=document.getElementById('total')) e.textContent = live;
}})();
</script>
"""


def build():
    print(f"기준일 {TODAY} — 세 사이트 조회 중...")
    jk = fetch_jobkorea(KEYWORDS)
    print(f"  잡코리아 {len(jk)}건")
    sa, seen = [], set()
    for kw in KEYWORDS:
        for it in fetch_saramin(kw):
            if it["id"] not in seen:
                seen.add(it["id"]); sa.append(it)
    print(f"  사람인 {len(sa)}건")
    wt, seen = [], set()
    for kw in KEYWORDS:
        for it in fetch_wanted(kw):
            if it["id"] not in seen:
                seen.add(it["id"]); wt.append(it)
    if wt:  # 목록 API 에 등록일이 없어 상세 페이지로 보강
        with ThreadPoolExecutor(max_workers=8) as ex:
            wt = list(ex.map(wanted_posted, wt))
    print(f"  원티드 {len(wt)}건")
    li, seen = [], set()
    for kw in LINKEDIN_KEYWORDS:
        for it in fetch_linkedin(kw):
            if it["id"] not in seen:
                seen.add(it["id"]); li.append(it)
    print(f"  링크드인 {len(li)}건")

    for lst in (jk, sa, wt, li):
        lst.sort(key=sort_key)

    sections = "\n\n".join([
        section_html("01", "잡코리아", "jobkorea · 등록일 최신순", jk),
        section_html("02", "사람인", "saramin · 등록일 최신순", sa),
        section_html("03", "원티드", "wanted · 등록일 최신순", wt),
        section_html("04", "링크드인", "linkedin · 게시일 최신순", li),
    ])
    total = len(jk) + len(sa) + len(wt) + len(li)
    stamp = datetime.now().strftime("%Y.%m.%d %H:%M")
    page = PAGE.format(stamp=stamp, total=total,
                       n_jk=len(jk), n_sa=len(sa), n_wt=len(wt), n_li=len(li),
                       sections=sections)
    with open(OUTFILE, "w", encoding="utf-8") as f:
        f.write(page)
    print(f"\n→ {OUTFILE} 생성 완료 (총 {total}건)")


if __name__ == "__main__":
    build()
