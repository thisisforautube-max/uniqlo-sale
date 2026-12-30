#!/usr/bin/env python3
"""유니클로 KR 공홈 가격인하 + 4910 쿠폰가 비교 → PWA data.json

수집 범위
---------
- 한국 유니클로 공홈 세일(가격인하·기간한정) 상품 중 **남성·공용·여성**(유니클로·GU 포함)
- 각 상품에 `brand`("UNIQLO"/"GU")를 기록 — GU 상품은 공홈 세일 피드에 `GU...` 이름으로 함께 올라오고 상세 breadcrumbs의 subcategory가 GU
- 남성·공용: 사이즈 **상의 L / 하의 82(32)·S·M·L 표기 하의는 M·L / 잡화 아무 사이즈** 실재고 보유 품번만
- 여성(WOMEN): 사이즈 무관, 재고 있는 사이즈가 1개 이상인 모든 품번
- 각 품번이 구매 가능한 전체 사이즈 목록(재고 있는 사이즈 이름, 중복 제거, 사이즈 순)을 `sizes`에 저장
- 품절이거나 기준 사이즈(L 등)가 품절이어도 4910(브랜드 2421, 17% 쿠폰가)에 공홈 인하가보다 더 싼 상품이 있으면 목록에 포함(사이즈는 실제 재고 있는 것만, 완전 품절이면 []) — GU 상품은 제외
- 크로켓·재고 수량 표기는 넣지 않음
- 상품 링크는 실제 재고 있는 컬러·사이즈 코드와 가격그룹을 붙인 주소:
  https://www.uniqlo.com/kr/ko/products/E{품번}-000/{가격그룹}?colorDisplayCode={컬러}&sizeDisplayCode={사이즈}
  (남성·공용은 L/32·M·L/FREE 우선, 여성은 대표 컬러의 재고 있는 대표 사이즈 우선)
- 4910(브랜드 2421)에서 같은 품번이 공홈 인하가보다 더 싼 경우만(17% 쿠폰가 기준) 작은 초록 링크용 o4910 표시 — 4910 비교는 유니클로 전용이므로 GU 상품은 건너뜀(o4910=null)
  6자리 품번으로 더 싼 게 없으면 상품명으로 보수적 보조 매칭(정규화 제목 완전 일치 + 키즈/성별/다른 품번 상품명 확인). 예: KR 492179 ↔ JP 486177
- 인하 전 가격: 공홈 l2s의 이전 가격(`includePreviousPrice=true` → base, 현재가는 promo)이 현재가보다 비싸면 그 값을 우선 사용하고, 없으면 price_ref.json·전일 스냅샷으로 보완
- 전일 최종 스냅샷(prev_day_snapshot.json) 대비 신규 가격인하 / 추가 인하 / 품절(내려감) 계산
- 품절(내려감) 항목은 현재 판매가·재고를 유니클로 API로 가볍게 확인(상세 1 + l2s 1회):
  할인이 끝나 가격이 오른 경우 reason=sale_ended + prev_price/current_price,
  재고는 있지만 가격 그대로(기준 사이즈 빠짐)는 reason=size_out,
  재고·판매 없음은 reason=sold_out, 확인 실패는 reason=unknown

실행
----
    python3 scrape.py                 # 03:00 KST: data.json만 갱신 (전일 최종 스냅샷 유지)
    python3 scrape.py --finalize-day  # 15:00 KST: data.json 갱신 + prev_day_snapshot.json 갱신
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import sys
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import requests
from PIL import Image

# ---------------------------------------------------------------------------
# 상수
# ---------------------------------------------------------------------------
OUT_DIR = Path(__file__).resolve().parent
THUMB_DIR = OUT_DIR / "thumbs"
CACHE_DIR = OUT_DIR / ".cache"
CACHE_TTL = 1800  # 30분 내 응답은 재사용 (로컬 재실행·중단 복구용)


def _cache_path(url: str) -> Path:
    h = hashlib.sha1(url.encode("utf-8")).hexdigest()[:24]
    return CACHE_DIR / f"{h}.json"


def _cache_get(url: str) -> Optional[Dict[str, Any]]:
    p = _cache_path(url)
    try:
        if p.exists() and time.time() - p.stat().st_mtime < CACHE_TTL:
            return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        pass
    return None


def _cache_put(url: str, data: Dict[str, Any]) -> None:
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        _cache_path(url).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

UQ_BASE = "https://www.uniqlo.com/kr/api/commerce/v5/ko"
UQ_PRODUCT_PAGE = "https://www.uniqlo.com/kr/ko/products"

K4910_BRAND = "2421"
K4910_HOME = f"https://www.4910.kr/brand/{K4910_BRAND}"
K4910_SEARCH_API = f"https://api.a-bly.com/aglo/api/brands/{K4910_BRAND}/goods/"
K4910_GOODS = "https://www.4910.kr/goods/{sno}"

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": UA,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "ko-KR,ko;q=0.9",
}
HTML_HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ko-KR,ko;q=0.9",
}

KST = ZoneInfo("Asia/Seoul")
THUMB_SIZE = 160
THUMB_QUALITY = 74

# 가격 그룹 후보 (대부분 00, 일부 상품은 01 이상에 다른 사이즈 가격대가 있음)
PRICE_GROUPS = ["00", "01", "02", "03"]

KIND_ORDER = ["상의", "하의", "잡화"]
BUCKET_ORDER = ["아우터", "니트", "셔츠·티", "이너웨어", "하의", "원피스", "잡화"]

# 사이즈 정렬 순서(표시용) — 문자 사이즈 → 숫자 사이즈 → FREE/ONE SIZE → 기타
LETTER_SIZE_ORDER = [
    "3XS", "XXS", "XS", "S", "M", "L", "XL", "XXL", "2XL", "3XL", "4XL", "5XL",
]
FREE_SIZE_WORDS = ("FREE", "ONESIZE", "NOSIZE")
# 여성 상품 링크에 우선 사용할 대표 사이즈(재고 있는 것 중)
WOMEN_SIZE_PREF = ["M", "L", "S", "XL", "FREE", "ONESIZE"]

# 잡화 판별 키워드 (분류명·상품명 공통)
ACC_WORDS = (
    "액세서리", "양말", "장갑", "글러브", "스카프", "머플러", "목도리", "비니",
    "스톨", "모자", "가방", "벨트", "이어머프", "귀도리", "슬리퍼", "양갑",
)
BOTTOM_WORDS = ("팬츠", "진(청바지)", "쇼츠", "레깅스", "타이즈", "스커트", "커버롤")

# 4910: 쿠폰가가 적용된 '프리미엄 브랜드' 상품만 비교 (17% 쿠폰)
K4910_MIN_RATIO = 0.83   # 쿠폰가 ≈ 판매가 × 0.83 (반올림)
K4910_MAX_DETAIL = 4     # 품번당 상세 조회 최대 건수

# 4910: 품번이 달라도 같은 상품인 경우(예: KR 492179 ↔ JP 486177, 공홈 한 상품에 품번 여러 개)를 위한 이름 보조 매칭
K4910_NAME_LIMIT = 100       # 이름 검색 후보 최대 수 (판매가 낮은 순)
K4910_NAME_MIN_CORE = 4      # 정규화한 상품명이 이보다 짧으면 이름 매칭 생략 (예: '부츠')

# 4910 이름 매칭 정규화: 판매자 제목의 띄어쓰기·마케팅 문구·표기 차이를 흡수한다.
_K4910_SQUARE_BRACKETS = re.compile(r"\[[^\]]*\]")
_K4910_NON_TOKEN = re.compile(r"[^0-9a-z가-힣]+")
_K4910_CODE = re.compile(r"(?<!\d)\d{6}(?!\d)")
_K4910_NCOLOR = re.compile(r"\d+\s*컬러")
_K4910_VARIANTS = (
    ("자켓", "재킷"),
    ("카디건", "가디건"),
    ("플리스", "후리스"),
    ("파크", "파카"),
)
_K4910_GENERIC_TOKENS = {
    "유니클로", "유니크로", "uniqlo",
    "가격인하", "한정특가", "한정세일", "특가", "세일",
    "남녀공용", "남녀", "남성", "여성", "공용", "우먼", "맨즈", "남자", "여자", "unisex",
    "패딩", "경량", "점퍼", "아우터",
    "재팬", "일본", "정품",
    "무료배송", "당일발송", "당일배송", "국내배송", "해외배송", "새상품", "미착용",
    "컬러", "색상",
    "겨울", "가을", "봄", "여름", "간절기",
}
_K4910_KIDS_RE = re.compile(r"키즈|아동|유아|베이비|걸즈|주니어|남아|여아|초등|kids|baby|girls|boys")
_K4910_WOMEN_RE = re.compile(r"여성|여자|우먼|\bwomen\b|\bwoman\b")
_K4910_MEN_RE = re.compile(r"남성|남자|맨즈|\bmen\b|\bman\b")


def k4910_norm(s: str) -> str:
    """4910 제목·유니클로 상품명을 비교용 문자열로 정규화.
    - 대괄호 [...] 내용은 판매자 마케팅 문구라 제거, 소괄호 () 내용은 품목 구분자(패턴·기장 등)라 토큰으로 유지
    - 6자리 품번, '5컬러', 일반 판매 문구/성별/계절 단어는 제거
    - 자켓↔재킷 등 흔한 표기 차이를 통일
    """
    s = unicodedata.normalize("NFKC", s).lower()
    s = _K4910_SQUARE_BRACKETS.sub(" ", s)
    s = _K4910_NON_TOKEN.sub(" ", s)
    s = _K4910_CODE.sub(" ", s)
    s = _K4910_NCOLOR.sub(" ", s)
    toks = [t for t in s.split() if t not in _K4910_GENERIC_TOKENS]
    out = "".join(toks)
    for a, b in _K4910_VARIANTS:
        out = out.replace(a, b)
    return out


def k4910_name_query(name: str) -> str:
    """4910 이름 검색에 넣을 검색어 (괄호 내용·끝의 단일 변형 문자 A/B/C/D 제외)."""
    s = unicodedata.normalize("NFKC", name).lower()
    s = _K4910_SQUARE_BRACKETS.sub(" ", s)
    s = re.sub(r"[()\[\]{}]", " ", s)
    s = _K4910_CODE.sub(" ", s)
    s = _K4910_NCOLOR.sub(" ", s)
    toks = [t for t in s.split() if t not in _K4910_GENERIC_TOKENS]
    while len(toks) > 1 and re.fullmatch(r"[a-d]", toks[-1]):
        toks.pop()
    return " ".join(toks)


def _k4910_title_gender_conflict(product_gender: str, text: str) -> bool:
    """후보 제목이 상품 성별과 명백히 반대 성별을 말하면 True. (남녀공용/양쪽 표기는 충돌 아님)"""
    t = text.lower()
    has_w = bool(_K4910_WOMEN_RE.search(t))
    has_m = bool(_K4910_MEN_RE.search(t))
    if has_w and has_m:
        return False
    if product_gender == "MEN" and has_w:
        return True
    if product_gender == "WOMEN" and has_m:
        return True
    return False

_tls = threading.local()
_print_lock = threading.Lock()


def log(*a: Any, **kw: Any) -> None:
    with _print_lock:
        print(*a, flush=True, **kw)


# ---------------------------------------------------------------------------
# 네트워크 유틸 (스레드별 세션 + 간격 제한 + 재시도)
# ---------------------------------------------------------------------------
class RateLimiter:
    def __init__(self, interval: float) -> None:
        self.interval = interval
        self.lock = threading.Lock()
        self.last = 0.0

    def wait(self) -> None:
        with self.lock:
            now = time.monotonic()
            d = self.last + self.interval - now
            if d > 0:
                time.sleep(d)
            self.last = time.monotonic()


def get_session() -> requests.Session:
    s = getattr(_tls, "session", None)
    if s is None:
        s = requests.Session()
        s.headers.update(HEADERS)
        _tls.session = s
    return s


def fetch_json(url: str, limiter: RateLimiter, tries: int = 4, timeout: int = 30) -> Optional[Dict[str, Any]]:
    cached = _cache_get(url)
    if cached is not None:
        return cached
    last = ""
    for attempt in range(tries):
        limiter.wait()
        try:
            r = get_session().get(url, timeout=timeout)
            if r.status_code == 200:
                try:
                    data = r.json()
                    _cache_put(url, data)
                    return data
                except ValueError:
                    last = "not json"
            elif r.status_code in (403, 429, 503):
                last = f"HTTP {r.status_code}"
                time.sleep(4.0 + attempt * 6.0)
                continue
            else:
                last = f"HTTP {r.status_code}"
        except Exception as e:  # noqa: BLE001
            last = repr(e)[:120]
        time.sleep(1.0 + attempt * 1.5)
    log(f"  [fetch fail] {url} ({last})", file=sys.stderr)
    return None


def fetch_text(url: str, limiter: RateLimiter, tries: int = 3, timeout: int = 30) -> Optional[str]:
    last = ""
    for attempt in range(tries):
        limiter.wait()
        try:
            r = get_session().get(url, timeout=timeout, headers=HTML_HEADERS)
            if r.status_code == 200 and len(r.text) > 500:
                return r.text
            last = f"HTTP {r.status_code}"
        except Exception as e:  # noqa: BLE001
            last = repr(e)[:120]
        time.sleep(1.0 + attempt * 1.5)
    log(f"  [text fail] {url} ({last})", file=sys.stderr)
    return None


def fetch_bytes(url: str, limiter: RateLimiter, tries: int = 3, timeout: int = 30) -> Optional[bytes]:
    for attempt in range(tries):
        limiter.wait()
        try:
            r = get_session().get(url, timeout=timeout, headers={"User-Agent": UA})
            if r.status_code == 200 and len(r.content) > 300:
                return r.content
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.8 + attempt * 1.2)
    return None


# ---------------------------------------------------------------------------
# 유니클로 KR 세일 피드
# ---------------------------------------------------------------------------
def fetch_sale_rows(limiter: RateLimiter) -> List[Dict[str, Any]]:
    """flagCodes=discount,limitedOffer 세일 상품 전체(가격그룹별 행 포함)."""
    rows: List[Dict[str, Any]] = []
    for off in range(0, 1200, 100):
        url = (
            f"{UQ_BASE}/products?limit=100&offset={off}&withPrices=true"
            f"&flagCodes=discount,limitedOffer&httpFailure=true"
        )
        d = fetch_json(url, limiter)
        if not d or d.get("status") != "ok":
            break
        items = d["result"].get("items") or []
        if not items:
            break
        rows.extend(items)
        log(f"  sale feed offset {off} +{len(items)} (total {len(rows)})")
        if len(items) < 100:
            break
    return rows


def flag_names(obj: Dict[str, Any]) -> List[str]:
    flags = ((obj or {}).get("flags") or {}).get("priceFlags") or []
    return [f.get("name") or "" for f in flags]


def parse_cut_date(flags: List[str]) -> Optional[str]:
    """'2026/12/22부터 가격인하' → '2026-12-22'. 기간한정·가격인하 모두."""
    best = None
    for f in flags:
        m = re.search(r"(\d{4})/(\d{1,2})/(\d{1,2})", f or "")
        if m:
            d = f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
            if best is None or d > best:
                best = d
    return best


def group_sale_candidates(items: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """세일 피드 행 → 상품(productId)별 후보. 남성·공용·여성, 유니클로·GU 포함."""
    out: Dict[str, Dict[str, Any]] = {}
    for it in items:
        pid = it.get("productId") or ""
        name = it.get("name") or ""
        gender = it.get("genderName") or ""
        if gender not in ("MEN", "UNISEX", "WOMEN"):
            continue
        pg = str(it.get("priceGroup") or "00")
        base = ((it.get("prices") or {}).get("base") or {}).get("value")
        rep = it.get("representativeColorDisplayCode")
        imgs = ((it.get("images") or {}).get("main") or {})
        img = (imgs.get(rep) or next(iter(imgs.values()), {}) or {}).get("image")
        flags = flag_names(it.get("representative"))
        rec = out.setdefault(pid, {
            "pid": pid,
            "code": (re.match(r"E(\d{6})", pid) or [None, ""])[1] if re.match(r"E(\d{6})", pid) else pid,
            "name": name,
            "brand": "GU" if name.upper().startswith("GU") else "UNIQLO",
            "gender": gender,
            "rep": rep,
            "img": img,
            "groups": {},
            "flags": [],
        })
        if pg not in rec["groups"]:
            rec["groups"][pg] = {"price": base}
        for f in flags:
            if f and f not in rec["flags"]:
                rec["flags"].append(f)
        if not rec["img"] and img:
            rec["img"] = img
    return out


# ---------------------------------------------------------------------------
# 분류: 상의 / 하의 / 잡화 + 카테고리 버킷
# ---------------------------------------------------------------------------
def classify(bc: Dict[str, Any], name: str) -> Tuple[str, str, str]:
    """returns (kind, bucket, category_label)"""
    cls = ((bc.get("class") or {}).get("locale") or "").strip()
    cat = ((bc.get("category") or {}).get("locale") or "").strip()
    sub = ((bc.get("subcategory") or {}).get("locale") or "").strip()
    labels = " ".join([cls, cat, sub, name])

    # 잡화: 양말·장갑·스카프·비니·스톨·가방 등
    if cls == "액세서리" or any(w in labels for w in ACC_WORDS):
        kind = "잡화"
    elif cls == "팬츠" or any(w in labels for w in BOTTOM_WORDS) or re.search(r"(팬츠|쇼츠|타이즈|스커트|커버롤)\s*(\(|$)", name):
        kind = "하의"
    else:
        kind = "상의"

    if kind == "잡화":
        bucket = "잡화"
    elif "원피스" in " ".join([cat, sub, name]):
        bucket = "원피스"
    elif kind == "하의":
        bucket = "하의"
    elif "아우터" in cls or "아우터" in cat or "재킷" in cls or "코트" in cat:
        bucket = "아우터"
    elif "니트" in cls or "니트" in cat or "가디건" in cls:
        bucket = "니트"
    elif "이너웨어" in cls or "히트텍" in cat:
        bucket = "이너웨어"
    elif ("셔츠" in cls or "티셔츠" in cls or "스웨트" in cls or "후리스" in cls
          or "셔츠" in cat or "UT" in cat or "스웨트" in cat):
        bucket = "셔츠·티"
    elif "이너웨어" in name:
        bucket = "이너웨어"
    elif re.search(r"(니트|스웨터|가디건|카디건|풀오버)", name):
        bucket = "니트"
    elif re.search(r"(재킷|코트|파카|블루종|다운|패딩|베스트|바람막이)", name):
        bucket = "아우터"
    else:
        bucket = "셔츠·티"
    label = cat or cls or kind
    return kind, bucket, label


def norm_size_name(s: str) -> str:
    return re.sub(r"\s+", "", str(s or "")).upper()


def size_sort_key(name: str) -> Tuple[int, float, str]:
    """문자 사이즈(3XS→5XL) → 숫자 사이즈(26cm·64·82·100…) → FREE/ONE SIZE → 기타."""
    raw = str(name or "").strip()
    n = norm_size_name(raw)
    if n in LETTER_SIZE_ORDER:
        return (0, float(LETTER_SIZE_ORDER.index(n)), "")
    if n in FREE_SIZE_WORDS:
        return (0, float(len(LETTER_SIZE_ORDER)), "")
    m = re.match(r"^(\d+(?:\.\d+)?)\s*(CM|MM|IN|INCH|인치)?$", raw, re.I)
    if m:
        return (1, float(m.group(1)), (m.group(2) or "").upper())
    return (2, 0.0, n)


def women_size_rank(name: str) -> Tuple[int, Tuple[int, float, str]]:
    """여성 상품 링크용 대표 사이즈 순위(작을수록 우선)."""
    n = norm_size_name(name)
    if n in WOMEN_SIZE_PREF:
        return (WOMEN_SIZE_PREF.index(n), size_sort_key(name))
    return (len(WOMEN_SIZE_PREF), size_sort_key(name))


def size_priority(kind: str, size_names: List[str]) -> Optional[List[str]]:
    """찾을 사이즈 이름 우선순위. None이면 아무 사이즈(잡화)."""
    names = [norm_size_name(x) for x in size_names]
    if kind == "잡화":
        return None
    if kind == "상의":
        return ["L"]
    # 하의
    if "L" in names and ("S" in names or "M" in names):
        return ["L", "M"]           # S·M·L 표기 하의는 M·L
    return ["32", "82"]             # 허리 인치/센티 표기


def size_match(name: str, targets: List[str]) -> bool:
    n = norm_size_name(name)
    for t in targets:
        t = norm_size_name(t)
        if n == t:
            return True
        # '82', '82cm', '32인치', '32inch', '32~33' 등
        if re.match(rf"^{re.escape(t)}(CM|IN|INCH|인치|~|-|\()", n):
            return True
    return False


# ---------------------------------------------------------------------------
# 상품 상세(가격그룹·재고) 수집
# ---------------------------------------------------------------------------
def fetch_group_detail(pid: str, pg: str, limiter: RateLimiter) -> Optional[Dict[str, Any]]:
    url = f"{UQ_BASE}/products/{pid}/price-groups/{pg}?withPrices=true"
    d = fetch_json(url, limiter)
    if not d or d.get("status") != "ok":
        return None
    return d.get("result") or {}


def fetch_group_l2s(pid: str, pg: str, limiter: RateLimiter) -> Optional[List[Dict[str, Any]]]:
    url = (
        f"{UQ_BASE}/products/{pid}/price-groups/{pg}/l2s"
        f"?withPrices=true&withStocks=true&includePreviousPrice=true&httpFailure=true"
    )
    d = fetch_json(url, limiter)
    if not d or d.get("status") != "ok":
        return None
    r = d.get("result") or {}
    rows = []
    for l2 in r.get("l2s") or []:
        lid = str(l2.get("l2Id"))
        st = (r.get("stocks") or {}).get(lid) or {}
        pr = (r.get("prices") or {}).get(lid) or {}
        base = (pr.get("base") or {}).get("value")
        promo = (pr.get("promo") or {}).get("value")
        rows.append({
            "l2Id": lid,
            "color": ((l2.get("color") or {}).get("displayCode") or ""),
            "size": ((l2.get("size") or {}).get("displayCode") or ""),
            "qty": st.get("quantity") or 0,
            "status": st.get("statusCode") or "",
            "base": base,
            "promo": promo,
            "flags": flag_names(l2),
            "sales": l2.get("sales", True),
        })
    return rows


def parse_pid_pg(g: Dict[str, Any]) -> Tuple[str, str]:
    """품절 항목의 url에서 상품ID(E123456-000)와 가격그룹을 꺼낸다."""
    url = g.get("url") or ""
    m = re.search(r"/products/(E\d+-\d+)/(\d+)", url)
    if m:
        return m.group(1), m.group(2)
    code = str(g.get("code") or "")
    return (f"E{code}-000" if code else ""), "00"


def check_gone_status(g: Dict[str, Any], limiter: RateLimiter) -> Dict[str, Any]:
    """목록에서 내려간(gone) 항목의 현재 판매가·재고 확인 (상품 상세 1회 + l2s 1회).

    reason
      - sale_ended : 재고 있음 + 현재가 > 이전가 (할인 종료·가격 상승)
      - size_out   : 재고 있지만 다른 사이즈만 남음(현재가가 이전가와 같거나 낮음)
      - sold_out   : 재고 없음/판매 종료
      - unknown    : 확인 실패 (지어내지 않음)
    """
    prev_price = g.get("price")
    prev_price = int(prev_price) if prev_price is not None else None
    pid, pg = parse_pid_pg(g)
    out: Dict[str, Any] = {
        "reason": "unknown", "prev_price": prev_price, "current_price": None,
        "in_stock": None, "current_sizes": [],
    }
    if not pid:
        return out

    detail = fetch_group_detail(pid, pg, limiter)
    rows = fetch_group_l2s(pid, pg, limiter)
    if detail is None and rows is None:
        return out

    # 현재 판매가: 상품 상세 prices.promo → base
    cur: Optional[int] = None
    prices = (detail or {}).get("prices") or {}
    for key in ("promo", "base"):
        v = (prices.get(key) or {}).get("value")
        if v:
            cur = int(v)
            break
    if cur is None:
        for r in (rows or []):
            rp = r.get("promo") or r.get("base")
            if rp:
                cur = int(rp)
                break

    sizes = {str(s.get("displayCode")): (s.get("name") or "")
             for s in ((detail or {}).get("sizes") or [])}
    buyable_sizes: Dict[str, str] = {}
    for r in (rows or []):
        ok = ((r.get("qty") or 0) > 0 and r.get("status") != "STOCK_OUT"
              and r.get("sales") is not False)
        if not ok:
            continue
        sname = sizes.get(r.get("size"), "")
        key = norm_size_name(sname)
        if key and key not in buyable_sizes:
            buyable_sizes[key] = str(sname).strip()

    out["current_price"] = cur
    if cur is None:
        return out
    out["in_stock"] = bool(buyable_sizes)
    out["current_sizes"] = sorted(buyable_sizes.values(), key=size_sort_key)
    if buyable_sizes:
        if prev_price is not None and cur > prev_price:
            out["reason"] = "sale_ended"
        else:
            out["reason"] = "size_out"
    else:
        out["reason"] = "sold_out"
    return out


def process_product(cand: Dict[str, Any], limiter: RateLimiter, price_ref: Dict[str, int],
                    prev_products: Dict[str, Dict[str, Any]], prev_cap: Optional[str]) -> Optional[Dict[str, Any]]:
    pid = cand["pid"]
    code = cand["code"]
    groups = cand["groups"]
    pg_list = sorted(groups.keys())

    # 1) 대표 가격그룹 상세 → breadcrumbs(분류)·사이즈명
    #    세일 피드에 여러 가격그룹이 있으면 첫 그룹부터 정보 수집
    detail0 = None
    for pg in pg_list:
        detail0 = fetch_group_detail(pid, pg, limiter)
        if detail0:
            main_pg = pg
            break
    if not detail0:
        log(f"  [skip] {code} {cand['name']} — 가격그룹 조회 실패")
        return None

    sizes = {str(s.get("displayCode")): (s.get("name") or "") for s in (detail0.get("sizes") or [])}
    colors = {str(c.get("displayCode")): (c.get("name") or "") for c in (detail0.get("colors") or [])}
    bc = detail0.get("breadcrumbs") or {}
    kind, bucket, cat_label = classify(bc, cand["name"])
    # 브랜드: GU 상품은 상세 breadcrumbs의 subcategory.locale이 'GU' (또는 이름이 GU로 시작)
    sub_locale = str(((bc.get("subcategory") or {}).get("locale") or "")).strip().upper()
    brand = "GU" if (cand.get("brand") == "GU" or sub_locale == "GU") else "UNIQLO"
    is_women = cand["gender"] == "WOMEN"
    # 여성은 사이즈 무관(재고만 있으면 포함). 남성·공용은 기존 사이즈 필터 유지
    targets = None if is_women else size_priority(kind, list(sizes.values()))

    # 2) 세일 피드에 표시된 가격그룹의 l2(재고) 수집
    l2_groups: Dict[str, List[Dict[str, Any]]] = {}
    for pg in pg_list:
        rows = fetch_group_l2s(pid, pg, limiter)
        if rows:
            l2_groups[pg] = rows

    def is_buyable(r: Dict[str, Any]) -> bool:
        if (r.get("qty") or 0) <= 0:
            return False
        if r.get("status") in ("STOCK_OUT",) or r.get("sales") is False:
            return False
        return True

    def collect_offers() -> List[Dict[str, Any]]:
        offers = []
        for pg, rows in l2_groups.items():
            for r in rows:
                sname = sizes.get(r["size"], "")
                if not sname:
                    continue
                if targets is not None and not size_match(sname, targets):
                    continue
                if not is_buyable(r):
                    continue
                price = r.get("promo") or r.get("base")
                if not price:
                    continue
                offers.append({
                    "pg": pg, "l2Id": r["l2Id"], "color": r["color"], "size_code": r["size"],
                    "size_name": sname, "qty": r["qty"], "price": price,
                    "base": r.get("base"),
                    "flags": r["flags"] or cand["flags"],
                })
        return offers

    # 구매 가능한 전체 사이즈(모든 가격그룹·컬러에서 재고 있는 사이즈, 중복 제거, 사이즈 순)
    def collect_sizes() -> List[str]:
        seen: Dict[str, str] = {}
        for pg, rows in l2_groups.items():
            for r in rows:
                if not is_buyable(r):
                    continue
                sname = sizes.get(r["size"], "")
                if not sname:
                    continue
                key = norm_size_name(sname)
                if key and key not in seen:
                    seen[key] = str(sname).strip()
        return sorted(seen.values(), key=size_sort_key)

    offers = collect_offers()

    if not offers:
        # 재고가 없거나(완전 품절) 기준 사이즈(L 등)가 품절이어도, 4910에 공홈 인하가보다 더 싼
        # 상품이 있으면 목록에 남길 수 있게 후보 레코드를 만들어 둔다. 4910 비교는 3) 단계에서
        # 하며, 더 싸지 않으면 버린다. GU 상품은 4910 비교 대상이 아니라 바로 제외한다.
        if brand == "GU" or not l2_groups:
            return None
        all_rows = [r for rows_ in l2_groups.values() for r in rows_]
        price_vals: List[int] = []
        for r in all_rows:
            v = r.get("promo") or r.get("base")
            if v:
                price_vals.append(int(v))
        if not price_vals:
            dpr = detail0.get("prices") or {}
            for key in ("promo", "base"):
                v = (dpr.get(key) or {}).get("value")
                if v:
                    price_vals.append(int(v))
                    break
        if not price_vals:
            for g_ in groups.values():
                if g_.get("price"):
                    price_vals.append(int(g_["price"]))
        if not price_vals:
            return None
        price = min(price_vals)

        # 실제 재고가 있는 사이즈(기준 사이즈 무관) — 완전 품절이면 []
        size_list = collect_sizes()
        buyable: List[Dict[str, Any]] = []
        for pg_, rows_ in l2_groups.items():
            for r in rows_:
                sname = sizes.get(r["size"], "")
                if not sname or not is_buyable(r):
                    continue
                pv = r.get("promo") or r.get("base")
                if not pv:
                    continue
                buyable.append({"pg": pg_, "color": r["color"], "size_code": r["size"],
                                "size_name": sname, "qty": r["qty"], "price": int(pv)})
        if buyable:
            # 링크용: 대표 컬러 → 최저가 → 대표 사이즈(M·L·S·XL…) → 재고 많은 순
            buyable.sort(key=lambda o: (
                0 if (cand.get("rep") and o["color"] == cand["rep"]) else 1,
                o["price"], women_size_rank(o["size_name"]), -o["qty"], o["color"],
            ))
            b_ = buyable[0]
            pg_ = b_["pg"]
            size_name = b_["size_name"]
            url = (
                f"{UQ_PRODUCT_PAGE}/{cand['pid']}/{pg_}"
                f"?colorDisplayCode={b_['color']}&sizeDisplayCode={b_['size_code']}"
            )
        else:
            pg_ = main_pg
            size_name = ""
            url = f"{UQ_PRODUCT_PAGE}/{cand['pid']}/{pg_}"

        # 인하 전 가격: l2s includePreviousPrice의 base가 현재가보다 비싸면 그 값을 우선 사용
        api_base: Optional[int] = None
        for r in all_rows:
            b = r.get("base")
            if b is not None and int(b) > price:
                api_base = max(api_base or 0, int(b))
        old: Optional[int] = None
        if api_base is not None and api_base > price:
            old = api_base
        if old is None:
            prev = prev_products.get(code)
            if prev:
                prev_price = prev.get("price")
                if prev_price and price < int(prev_price):
                    old = int(prev_price)
                elif prev.get("old"):
                    old = int(prev["old"])
        if old is None:
            ref = price_ref.get(code)
            if ref and int(ref) > price:
                old = int(ref)
        if old is not None and old <= price:
            old = None
        saving = (old - price) if old else None
        discount = round(saving / old * 100.0, 1) if old else None

        flags: List[str] = []
        for r in all_rows:
            if r.get("flags"):
                flags = r["flags"]
                break
        if not flags:
            flags = cand["flags"]
        cut_date = parse_cut_date(flags)

        return {
            "code": code,
            "pid": pid,
            "name": cand["name"],
            "brand": brand,
            "gender": cand["gender"],
            "kind": kind,
            "bucket": bucket,
            "category": cat_label,
            "size": size_name,
            "sizes": size_list,
            "old": old,
            "price": price,
            "discount": discount,
            "saving": saving,
            "url": url,
            "img": cand.get("img") or "",
            "thumb": f"thumbs/{code}.jpg",
            "flags": flags,
            "cut_date": cut_date,
            "o4910": None,
            "_pg": pg_, "_oos": True,
        }

    # 3) 링크용 대표 사이즈 선택
    #    남성·공용: 사이즈 우선순위(상의 L / 하의 L→M 또는 32·82 / 잡화 아무거나) + 대표 컬러 우선
    #    여성: 대표 컬러 + 재고 있는 대표 사이즈(M·L·S·XL 우선) + 가격그룹 우선
    def offer_rank(o: Dict[str, Any]) -> Tuple[Any, ...]:
        rep_hit = 0 if (cand.get("rep") and o["color"] == cand["rep"]) else 1
        if is_women:
            return (rep_hit, o["price"], women_size_rank(o["size_name"]), -o["qty"], o["color"])
        if targets is None:
            pri = 0
        else:
            pri = next((i for i, t in enumerate(targets) if size_match(o["size_name"], [t])), 99)
        # 가장 싼 가격그룹 우선(같은 사이즈가 여러 가격그룹에 있을 때)
        return (pri, rep_hit, o["price"], -o["qty"])

    offers.sort(key=offer_rank)
    best = offers[0]
    size_list = collect_sizes()

    # 같은 사이즈의 재고 보유 컬러가 여럿이면 대표 컬러 우선(위 rank에서 처리), 링크용 색·사이즈 코드
    pg = best["pg"]
    price = int(best["price"])
    # pid(E{품번}-000/-001)를 그대로 써서 같은 6자리 품번의 -001 변형 상품도 올바른 페이지로 연결
    url = (
        f"{UQ_PRODUCT_PAGE}/{cand['pid']}/{pg}"
        f"?colorDisplayCode={best['color']}&sizeDisplayCode={best['size_code']}"
    )

    # 4) 인하 전 가격과 할인율
    #    공홈 l2s의 이전 가격(includePreviousPrice=true → base, 현재가는 promo)이 현재가보다 비싸면
    #    그것을 '인하 전'으로 쓴다(공홈 상품 페이지에 취소선으로 보이는 가격. GU처럼 기준표에 없는 품번도 채워짐).
    #    API가 이전 가격을 주지 않으면 기존처럼 이전 스냅샷/가격 기준표로 계산한다.
    old: Optional[int] = None
    api_base = best.get("base")
    if api_base is not None and int(api_base) > price:
        old = int(api_base)
    if old is None:
        prev = prev_products.get(code)
        if prev:
            prev_price = prev.get("price")
            if prev_price and price < int(prev_price):
                old = int(prev_price)                     # 추가 인하 → 직전 가격이 인하 전
            elif prev.get("old"):
                old = int(prev["old"])
        if old is None:
            ref = price_ref.get(code)
            if ref and int(ref) > price:
                old = int(ref)
    if old is not None and old <= price:
        old = None
    discount = None
    saving = None
    if old:
        saving = old - price
        discount = round(saving / old * 100.0, 1)

    flags = best["flags"]
    cut_date = parse_cut_date(flags)

    return {
        "code": code,
        "pid": pid,
        "name": cand["name"],
        "brand": brand,
        "gender": cand["gender"],
        "kind": kind,
        "bucket": bucket,
        "category": cat_label,
        "size": best["size_name"],
        "sizes": size_list,
        "old": old,
        "price": price,
        "discount": discount,
        "saving": saving,
        "url": url,
        "img": cand.get("img") or "",
        "thumb": f"thumbs/{code}.jpg",
        "flags": flags,
        "cut_date": cut_date,
        "o4910": None,
        "_pg": pg, "_color": best["color"], "_size_code": best["size_code"],
    }


# ---------------------------------------------------------------------------
# 4910: 같은 품번이 공홈 인하가보다 싼 경우만
# ---------------------------------------------------------------------------
class K4910:
    def __init__(self, uq_limiter: Optional[RateLimiter] = None) -> None:
        self.sess: Optional[requests.Session] = None
        self.token: Optional[str] = None
        self.limiter = RateLimiter(0.45)
        self.uq_limiter = uq_limiter or RateLimiter(0.35)

    def ensure_token(self, force: bool = False) -> bool:
        if self.token and not force:
            return True
        s = requests.Session()
        s.headers.update(HTML_HEADERS)
        try:
            self.limiter.wait()
            r = s.get(K4910_HOME, timeout=25)
            tok = s.cookies.get("ably-anonymous-token")
            if r.status_code == 200 and tok:
                self.sess = s
                self.token = tok
                return True
        except Exception:  # noqa: BLE001
            pass
        return False

    def api_headers(self) -> Dict[str, str]:
        return {
            "X-Anonymous-Token": self.token or "",
            "Origin": "https://www.4910.kr",
            "Referer": "https://www.4910.kr/",
            "Accept": "application/json, text/plain, */*",
        }

    def search(self, code: str) -> List[Dict[str, Any]]:
        ck = f"k4910_search_{code}"
        cached = _cache_get(ck)
        if cached is not None:
            return cached.get("items") or []
        if not self.ensure_token():
            return []
        params = {
            "brand": K4910_BRAND, "member_gender": "ALL", "sorting_type": "LATEST",
            "limit": 20, "query": code,
        }
        for attempt in range(2):
            self.limiter.wait()
            try:
                r = self.sess.get(K4910_SEARCH_API, params=params, headers=self.api_headers(), timeout=25)
                if r.status_code == 200:
                    d = r.json()
                    out = []
                    pat = re.compile(rf"(?<!\d){re.escape(code)}(?!\d)")
                    for gl in d.get("goods_list") or []:
                        it = gl.get("item") or {}
                        nm = it.get("name") or ""
                        an = ((gl.get("logging") or {}).get("analytics") or {})
                        if not pat.search(nm):
                            continue
                        if "빈티지" in nm or "구제" in nm:
                            continue
                        price = an.get("SALES_PRICE")
                        if not price:
                            continue
                        out.append({
                            "sno": it.get("sno"),
                            "name": nm,
                            "price": int(price),
                            "market": an.get("MARKET_NAME") or "",
                            "closed": (gl.get("render") or {}).get("data", {}).get("closed_reason"),
                        })
                    _cache_put(ck, {"items": out})
                    return out
                if r.status_code in (401, 403):
                    self.ensure_token(force=True)
            except Exception:  # noqa: BLE001
                pass
            time.sleep(1.0)
        return []

    def search_name(self, query: str) -> List[Dict[str, Any]]:
        """상품명 검색 (판매가 낮은 순, 최대 K4910_NAME_LIMIT개). 품번 검색과 다른 캐시 키를 쓴다."""
        ck = f"k4910_nsearch_{query}"
        cached = _cache_get(ck)
        if cached is not None:
            return cached.get("items") or []
        if not self.ensure_token():
            return []
        params = {
            "brand": K4910_BRAND, "member_gender": "ALL", "sorting_type": "LOW_PRICE",
            "limit": K4910_NAME_LIMIT, "query": query,
        }
        for attempt in range(2):
            self.limiter.wait()
            try:
                r = self.sess.get(K4910_SEARCH_API, params=params, headers=self.api_headers(), timeout=25)
                if r.status_code == 200:
                    d = r.json()
                    out = []
                    for gl in d.get("goods_list") or []:
                        it = gl.get("item") or {}
                        nm = it.get("name") or ""
                        an = ((gl.get("logging") or {}).get("analytics") or {})
                        if "빈티지" in nm or "구제" in nm:
                            continue
                        price = an.get("SALES_PRICE")
                        if not price:
                            continue
                        out.append({
                            "sno": it.get("sno"),
                            "name": nm,
                            "price": int(price),
                            "market": an.get("MARKET_NAME") or "",
                            "closed": (gl.get("render") or {}).get("data", {}).get("closed_reason"),
                        })
                    _cache_put(ck, {"items": out})
                    return out
                if r.status_code in (401, 403):
                    self.ensure_token(force=True)
            except Exception:  # noqa: BLE001
                pass
            time.sleep(1.0)
        return []

    def lookup_kr_code(self, code: str) -> Optional[Dict[str, str]]:
        """후보 제목에 적힌 6자리 품번을 유니클로 KR에서 찾아 상품명·성별을 확인한다.
        같은 상품의 다른 품번이면 같은 이름이 나오고, 다른 상품이면 다른 이름이 나온다.
        KR에 없는 품번(일본 전용 등)이면 None."""
        ck = f"uq_code_lookup_{code}"
        cached = _cache_get(ck)
        if cached is not None:
            return cached.get("item")
        item: Optional[Dict[str, str]] = None
        try:
            url = f"{UQ_BASE}/products?q={code}&limit=10&withPrices=true"
            d = fetch_json(url, self.uq_limiter)
            if d and d.get("status") == "ok":
                for it in (d.get("result") or {}).get("items") or []:
                    nm = it.get("name") or ""
                    if nm:
                        item = {"name": nm, "gender": it.get("genderName") or "",
                                "product_id": it.get("productId") or ""}
                        break
            if item is None:
                for pg in ("00", "01"):
                    det = fetch_group_detail(f"E{code}-000", pg, self.uq_limiter)
                    if det and det.get("name"):
                        item = {"name": det.get("name"), "gender": det.get("genderName") or "",
                                "product_id": det.get("productId") or ""}
                        break
        except Exception as e:  # noqa: BLE001
            log(f"  [4910 code lookup err] {code} {e}", file=sys.stderr)
        _cache_put(ck, {"item": item})
        return item

    def _name_ok(self, p_name: str, p_gender: str, p_code: str, cand: Dict[str, Any]) -> bool:
        """이름 보조 매칭 후보 검증 — 보수적으로 같은 상품임이 확실할 때만 True."""
        core = k4910_norm(p_name)
        if len(core) < K4910_NAME_MIN_CORE:
            return False
        cname = cand.get("name") or ""
        # 1) 정규화 제목이 상품명과 정확히 같아야 함 (추가 수식어·다른 패턴/기장/콜라보가 붙으면 제외)
        if k4910_norm(cname) != core:
            return False
        # 2) 키즈/베이비 상품 제외
        if _K4910_KIDS_RE.search(cname.lower()) and not _K4910_KIDS_RE.search(p_name.lower()):
            return False
        # 3) 남성/여성 충돌 제외 (UNISEX는 어느 쪽 표기도 허용)
        if _k4910_title_gender_conflict(p_gender, cname):
            return False
        # 4) 제목에 적힌 6자리 품번이 유니클로 KR에서 다른 상품명·다른 성별로 확인되면 제외
        bare = _K4910_SQUARE_BRACKETS.sub(" ", cname)
        for c in set(_K4910_CODE.findall(bare)):
            if c == p_code:
                continue
            info = self.lookup_kr_code(c)
            if not info:
                continue
            if k4910_norm(info.get("name") or "") != core:
                return False
            og = (info.get("gender") or "").upper()
            if og == "KIDS":
                return False
            if p_gender == "MEN" and og == "WOMEN":
                return False
            if p_gender == "WOMEN" and og == "MEN":
                return False
        return True

    def detail(self, sno: int) -> Optional[Dict[str, Any]]:
        ck = f"k4910_goods_{sno}"
        cached = _cache_get(ck)
        if cached is not None:
            return cached
        html = fetch_text(K4910_GOODS.format(sno=sno), self.limiter)
        if not html:
            return None
        i = html.find('id="__NEXT_DATA__"')
        if i < 0:
            return None
        s = html.find(">", i) + 1
        e = html.find("</script>", s)
        try:
            d = json.loads(html[s:e])
            queries = d["props"]["serverQueryClient"]["queries"]
            data = queries[0]["state"]["data"]
            g = data["goods"]
            ex = data.get("extra_discount") or {}
            rec = {
                "sno": sno,
                "price": g.get("price"),
                "name": g.get("name"),
                "soldout": bool(g.get("is_soldout")),
                "market": ((g.get("market") or {}).get("name") or ""),
                "extra_price": ex.get("discounted_price"),
                "lead": (data.get("delivery_info") or {}).get("sent_average"),
            }
            _cache_put(ck, rec)
            return rec
        except Exception:  # noqa: BLE001
            return None

    def _cheapest_from(self, cands: List[Dict[str, Any]], official_price: int) -> Optional[Dict[str, Any]]:
        if not cands:
            return None
        # 쿠폰(17%)를 적용해도 공홈가 이상이면 볼 필요 없음
        cands = [c for c in cands if c["price"] * K4910_MIN_RATIO < official_price]
        if not cands:
            return None
        cands.sort(key=lambda c: c["price"])
        best = None
        for c in cands[:K4910_MAX_DETAIL]:
            det = self.detail(c["sno"])
            if not det:
                continue
            if det.get("soldout"):
                continue
            raw = det.get("price") or c["price"]
            eff = det.get("extra_price")
            if not eff:
                eff = raw  # 쿠폰 없음
            eff = int(eff)
            if eff >= official_price:
                continue
            rec = {
                "price": eff,
                "raw": int(raw),
                "url": K4910_GOODS.format(sno=c["sno"]),
                "market": det.get("market") or c["market"],
                "lead": det.get("lead"),
            }
            if best is None or rec["price"] < best["price"]:
                best = rec
        return best

    def cheapest(self, code: str, official_price: int, name: str = "", gender: str = "") -> Optional[Dict[str, Any]]:
        """공홈 인하가보다 싼 4910 최저 쿠폰가 상품. 없으면 None.
        1) 같은 품번(6자리)으로 먼저 찾고, 2) 더 싼 게 없으면 상품명으로 보수적 보조 매칭."""
        best = self._cheapest_from(self.search(code), official_price)
        if best is not None:
            return best
        if not name:
            return None
        core = k4910_norm(name)
        if len(core) < K4910_NAME_MIN_CORE:
            return None
        query = k4910_name_query(name)
        if not query:
            return None
        name_cands = [c for c in self.search_name(query)
                      if self._name_ok(name, gender or "", code, c)]
        return self._cheapest_from(name_cands, official_price)


# ---------------------------------------------------------------------------
# 썸네일
# ---------------------------------------------------------------------------
def make_thumb_bytes(raw: bytes) -> Optional[bytes]:
    try:
        im = Image.open(io.BytesIO(raw)).convert("RGB")
        w, h = im.size
        im.thumbnail((THUMB_SIZE, THUMB_SIZE), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=THUMB_QUALITY, optimize=True)
        return buf.getvalue()
    except Exception:  # noqa: BLE001
        return None


def ensure_thumbs(products: List[Dict[str, Any]], gone: List[Dict[str, Any]], limiter: RateLimiter) -> None:
    THUMB_DIR.mkdir(parents=True, exist_ok=True)
    todo = []
    for p in products:
        path = THUMB_DIR / f"{p['code']}.jpg"
        if path.exists():
            continue
        if p.get("img"):
            todo.append((p["code"], p["img"]))
    for g in gone:
        path = THUMB_DIR / f"{g['code']}.jpg"
        if path.exists():
            continue
        if g.get("img"):
            todo.append((g["code"], g["img"]))
    if not todo:
        return

    def work(item: Tuple[str, str]) -> None:
        code, img = item
        raw = fetch_bytes(img, limiter)
        if not raw:
            return
        jpg = make_thumb_bytes(raw)
        if jpg:
            (THUMB_DIR / f"{code}.jpg").write_bytes(jpg)

    with ThreadPoolExecutor(max_workers=3) as ex:
        list(ex.map(work, todo))
    log(f"  thumbs saved: {len(todo)}")


def prune_thumbs(keep_codes: List[str]) -> None:
    keep = set(keep_codes)
    if not THUMB_DIR.exists():
        return
    for f in THUMB_DIR.glob("*.jpg"):
        if f.stem not in keep:
            try:
                f.unlink()
            except OSError:
                pass


# ---------------------------------------------------------------------------
# 스냅샷 / 특이사항
# ---------------------------------------------------------------------------
def snapshot_map(snap: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    if not snap:
        return {}
    prods = snap.get("products")
    if isinstance(prods, list):
        return {str(p.get("code")): p for p in prods if p.get("code")}
    if isinstance(prods, dict):
        return prods
    return {}


def prev_label(snap: Optional[Dict[str, Any]]) -> str:
    if not snap:
        return ""
    return snap.get("label") or snap.get("captured_at") or ""


def make_snapshot(products: List[Dict[str, Any]], now: datetime, final: bool = False) -> Dict[str, Any]:
    label = f"{now.month}/{now.day} {now:%H:%M} " + ("최종" if final else "기준")
    return {
        "captured_at": f"{now:%Y-%m-%d %H:%M} KST",
        "captured_at_iso": now.isoformat(timespec="seconds"),
        "label": label,
        "count": len(products),
        "products": {
            p["code"]: {
                "code": p["code"], "name": p["name"], "brand": p.get("brand") or "UNIQLO",
                "price": p["price"], "old": p["old"],
                "discount": p["discount"], "gender": p["gender"], "kind": p["kind"],
                "bucket": p["bucket"], "sizes": p.get("sizes") or [],
                "thumb": p["thumb"], "img": p["img"], "url": p["url"],
            }
            for p in products
        },
    }


def slim_special(p: Dict[str, Any], extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    out = {
        "code": p["code"], "name": p["name"], "brand": p.get("brand") or "UNIQLO",
        "gender": p["gender"], "kind": p["kind"],
        "bucket": p["bucket"], "price": p["price"], "old": p.get("old"), "discount": p.get("discount"),
        "sizes": p.get("sizes") or [],
        "thumb": p.get("thumb"), "img": p.get("img"), "url": p.get("url"),
        "o4910": p.get("o4910"),
    }
    if extra:
        out.update(extra)
    return out


# ---------------------------------------------------------------------------
# 메인
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# 특이사항 '추가됨' 시각 (specials_updated_at)
# ---------------------------------------------------------------------------
SPECIAL_ADDED_CATS = ("new", "drops", "ups", "rises", "coupons")


def specials_added_keys(specials: Optional[Dict[str, Any]]) -> set:
    """'추가' 성격의 특이사항(신규·인하·인상·쿠폰) 항목 식별 키 집합. 품절(gone)은 제외."""
    keys = set()
    if not isinstance(specials, dict):
        return keys
    for cat in SPECIAL_ADDED_CATS:
        items = specials.get(cat)
        if not isinstance(items, list):
            continue
        for it in items:
            if not isinstance(it, dict):
                continue
            ident = None
            for f in ("code", "id", "asin", "no", "goodsNo", "name"):
                if it.get(f) not in (None, ""):
                    ident = str(it.get(f))
                    break
            if ident is not None:
                keys.add(f"{cat}:{ident}")
    return keys


def specials_updated_at_for(
    specials: Dict[str, Any],
    old_data: Optional[Dict[str, Any]],
    prev_label_now: str,
    now: datetime,
) -> str:
    """특이사항 상단 '추가됨' 한 줄에 쓸 시각 (KST 'YYYY-MM-DD HH:MM KST').

    - 직전 data.json과 같은 전일 스냅샷 주기(prev_label 동일)에서 추가 특이사항 키가
      새로 생기지 않았으면 직전 specials_updated_at을 유지한다.
    - 새 항목(신규·추가 인하·인상·쿠폰)이 하나라도 새로 생기면 지금 수집 시각으로 갱신한다.
    - 추가 특이사항이 없으면 빈 문자열(화면에서 줄을 그리지 않음).
    """
    cur = specials_added_keys(specials)
    if not cur:
        return ""
    old = old_data if isinstance(old_data, dict) else {}
    same_cycle = str(old.get("prev_label") or "") == str(prev_label_now or "")
    old_keys = specials_added_keys(old.get("specials")) if same_cycle else set()
    prev_stamp = str(old.get("specials_updated_at") or "").strip() if same_cycle else ""
    stamp = now.astimezone(KST).strftime("%Y-%m-%d %H:%M KST")
    if cur - old_keys:
        return stamp
    return prev_stamp or stamp


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="유니클로 가격인하 PWA 데이터 수집")
    ap.add_argument("--finalize-day", action="store_true",
                    help="15:00 KST 최종 실행: prev_day_snapshot.json을 이번 수집본으로 갱신")
    ap.add_argument("--no-4910", action="store_true", help="4910 비교 생략(디버그)")
    args = ap.parse_args(argv)

    now = datetime.now(KST)
    log(f"[uniqlo-pwa] collect start {now:%Y-%m-%d %H:%M:%S} KST (finalize={args.finalize_day})")

    prev_path = OUT_DIR / "prev_day_snapshot.json"
    prev_snap = None
    if prev_path.exists():
        try:
            prev_snap = json.loads(prev_path.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            log(f"prev_day_snapshot.json 읽기 실패: {e}", file=sys.stderr)
    prev_products = snapshot_map(prev_snap)
    p_label = prev_label(prev_snap)

    # 직전 data.json — specials_updated_at(특이사항 추가 시각) 유지·비교용
    data_path = OUT_DIR / "data.json"
    old_data: Optional[Dict[str, Any]] = None
    if data_path.exists():
        try:
            old_data = json.loads(data_path.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            log(f"data.json 읽기 실패: {e}", file=sys.stderr)

    price_ref: Dict[str, int] = {}
    ref_path = OUT_DIR / "price_ref.json"
    if ref_path.exists():
        try:
            price_ref = {str(k): int(v) for k, v in json.loads(ref_path.read_text(encoding="utf-8")).items()
                         if str(k).isdigit() and isinstance(v, (int, float))}
        except Exception as e:  # noqa: BLE001
            log(f"price_ref.json 읽기 실패: {e}", file=sys.stderr)

    limiter = RateLimiter(0.35)   # 유니클로 API 호출 간격(초) — 차단 방지

    # 1) 세일 피드
    log("1) 유니클로 KR 세일 피드 수집")
    rows = fetch_sale_rows(limiter)
    log(f"   세일 행 {len(rows)}개")
    cands = group_sale_candidates(rows)
    n_wcand = sum(1 for c in cands.values() if c["gender"] == "WOMEN")
    n_gcand = sum(1 for c in cands.values() if c.get("brand") == "GU")
    log(f"   남성·공용·여성 후보 품번 {len(cands)}개 (여성 {n_wcand}개 · GU {n_gcand}개)")
    if not cands:
        log("세일 후보가 없어 종료합니다.", file=sys.stderr)
        return 1

    # 2) 상품별 재고·가격그룹·분류
    log("2) 상품별 가격그룹·재고 확인")
    products: List[Dict[str, Any]] = []
    oos_candidates: List[Dict[str, Any]] = []   # 품절·기준 사이즈 품절 — 4910이 더 싸면 유지
    plist = sorted(cands.values(), key=lambda c: c["code"])

    def work(c: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        try:
            return process_product(c, limiter, price_ref, prev_products, p_label)
        except Exception as e:  # noqa: BLE001
            log(f"  [err] {c.get('code')} {e}", file=sys.stderr)
            return None

    # 유니클로 API 부하를 줄이기 위해 워커 2개만
    with ThreadPoolExecutor(max_workers=2) as ex:
        for i, rec in enumerate(ex.map(work, plist), 1):
            if rec:
                if rec.get("_oos"):
                    oos_candidates.append(rec)
                else:
                    products.append(rec)
            if i % 20 == 0:
                log(f"   checked {i}/{len(plist)} (kept {len(products)} · 품절후보 {len(oos_candidates)})")

    log(f"   재고·사이즈 조건 통과 {len(products)}개 · 품절/기준사이즈 품절 후보 {len(oos_candidates)}개")

    # 3) 4910 비교
    if not args.no_4910:
        log("3) 4910 같은 품번(또는 같은 상품명) 최저 쿠폰가 비교")
        k = K4910(limiter)
        for i, p in enumerate(products, 1):
            # 4910 브랜드 2421 비교는 유니클로 전용 — GU 상품은 같은 품번이 잘못 매칭되지 않게 건너뜀
            if p.get("brand") == "GU":
                p["o4910"] = None
                continue
            try:
                p["o4910"] = k.cheapest(p["code"], p["price"], p["name"], p.get("gender") or "")
            except Exception as e:  # noqa: BLE001
                log(f"  [4910 err] {p['code']} {e}", file=sys.stderr)
                p["o4910"] = None
            if i % 25 == 0:
                log(f"   4910 checked {i}/{len(products)}")
        n4910 = sum(1 for p in products if p.get("o4910"))
        log(f"   4910 더 싼 품번 {n4910}개 (GU {sum(1 for p in products if p.get('brand') == 'GU')}개는 4910 비교 제외)")

        # 품절이거나 기준 사이즈(L 등)가 품절이어도 4910에 더 싼 상품이 있으면 목록에 포함
        # (UNIQLO만 · GU는 4910 비교 대상이 아니라 후보에도 없음)
        kept_oos: List[Dict[str, Any]] = []
        if oos_candidates:
            n_try = 0
            log(f"   품절·기준사이즈 품절 후보 {len(oos_candidates)}개 4910 비교")
            for i, p in enumerate(oos_candidates, 1):
                if p.get("brand") == "GU":
                    continue
                n_try += 1
                try:
                    o = k.cheapest(p["code"], p["price"], p["name"], p.get("gender") or "")
                except Exception as e:  # noqa: BLE001
                    log(f"  [4910 err] {p['code']} {e}", file=sys.stderr)
                    o = None
                if o and o["price"] < p["price"]:
                    p["o4910"] = o
                    kept_oos.append(p)
                if i % 25 == 0:
                    log(f"   품절 후보 4910 checked {i}/{len(oos_candidates)} (kept {len(kept_oos)})")
            products.extend(kept_oos)
            log(f"   4910이 더 싸서 유지한 품절/사이즈품절 {len(kept_oos)}개 (비교 {n_try}개)")
            for p in kept_oos:
                log(f"    + {p['code']} {p['name']} KR {p['price']:,}원 → 4910 {p['o4910']['price']:,}원 · 사이즈 {','.join(p['sizes']) or '품절'}")
        n4910 = sum(1 for p in products if p.get("o4910"))
        log(f"   4910 더 싼 품번 합계 {n4910}개 (품절 유지 {len(kept_oos)}개 포함)")

    # 정리: 정렬 (할인율 높은순 → 가격 낮은순 → 품번)
    products.sort(key=lambda p: (
        0 if p["discount"] is not None else 1,
        -(p["discount"] or 0), p["price"], p["code"],
    ))

    # 4) 특이사항 (전일 최종 스냅샷 대비) — 기준 스냅샷이 없으면(첫 실행) 비워 둠
    cur_codes = {p["code"] for p in products}
    sp_new, sp_drops, sp_gone = [], [], []
    if prev_snap is not None:
        for p in products:
            prev = prev_products.get(p["code"])
            if not prev:
                sp_new.append(slim_special(p))
            else:
                prev_price = prev.get("price")
                if prev_price and p["price"] < int(prev_price):
                    d = slim_special(p, {
                        "old_price": int(prev_price),
                        "old_discount": prev.get("discount"),
                    })
                    sp_drops.append(d)
        for code, g in prev_products.items():
            if code in cur_codes:
                continue
            sp_gone.append({
                "code": code, "name": g.get("name") or "", "brand": g.get("brand") or "UNIQLO",
                "gender": g.get("gender") or "",
                "kind": g.get("kind") or "", "bucket": g.get("bucket") or "",
                "price": g.get("price"), "old": g.get("old"), "discount": g.get("discount"),
                "sizes": g.get("sizes") or [],
                "thumb": g.get("thumb") or f"thumbs/{code}.jpg", "img": g.get("img") or "",
                "url": g.get("url") or "",
            })
        # 내려간 이유: 현재 판매가·재고를 유니클로 API로 확인 (실패하면 unknown)
        log(f"   품절(내려감) {len(sp_gone)}개 현재 가격·재고 확인")
        for i, g in enumerate(sp_gone, 1):
            try:
                g.update(check_gone_status(g, limiter))
            except Exception as e:  # noqa: BLE001
                log(f"  [gone err] {g.get('code')} {e}", file=sys.stderr)
                g.update({"reason": "unknown", "prev_price": g.get("price"),
                          "current_price": None, "in_stock": None, "current_sizes": []})
            if i % 10 == 0:
                log(f"   gone checked {i}/{len(sp_gone)}")
        rc: Dict[str, int] = {}
        for g in sp_gone:
            rc[g.get("reason") or "unknown"] = rc.get(g.get("reason") or "unknown", 0) + 1
        log(f"   품절 사유: {rc}")
        sp_new.sort(key=lambda x: (-(x.get("discount") or 0), x.get("price") or 0))
        sp_drops.sort(key=lambda x: (-(x.get("discount") or 0), x.get("price") or 0))
        sp_gone.sort(key=lambda x: (x.get("name") or ""))

    # 5) 썸네일
    log("4) 썸네일 확인")
    ensure_thumbs(products, sp_gone, limiter)
    for p in products:
        if not (THUMB_DIR / f"{p['code']}.jpg").exists():
            p["thumb"] = ""
    for g in sp_gone:
        if not (THUMB_DIR / f"{g['code']}.jpg").exists():
            g["thumb"] = ""

    # 6) data.json 저장
    clean_products = []
    for p in products:
        q = {k: v for k, v in p.items() if not k.startswith("_")}
        clean_products.append(q)

    counts = {
        "total": len(clean_products),
        "men": sum(1 for p in clean_products if p["gender"] == "MEN"),
        "unisex": sum(1 for p in clean_products if p["gender"] == "UNISEX"),
        "women": sum(1 for p in clean_products if p["gender"] == "WOMEN"),
        "uniqlo": sum(1 for p in clean_products if (p.get("brand") or "UNIQLO") == "UNIQLO"),
        "gu": sum(1 for p in clean_products if p.get("brand") == "GU"),
        "with4910": sum(1 for p in clean_products if p.get("o4910")),
        "discount_known": sum(1 for p in clean_products if p.get("discount") is not None),
    }
    payload = {
        "generated_at": f"{now:%Y-%m-%d %H:%M} KST",
        "generated_at_iso": now.isoformat(timespec="seconds"),
        "prev_label": p_label,
        "count": len(clean_products),
        "counts": counts,
        "products": clean_products,
        "specials_updated_at": specials_updated_at_for(
            {"new": sp_new, "drops": sp_drops, "gone": sp_gone}, old_data, p_label, now),
        "specials": {"new": sp_new, "drops": sp_drops, "gone": sp_gone},
    }
    (OUT_DIR / "data.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    log(f"data.json 저장: {counts}")

    # 7) 전일 최종 스냅샷
    if args.finalize_day or prev_snap is None:
        snap = make_snapshot(clean_products, now, final=args.finalize_day)
        prev_path.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
        log(f"prev_day_snapshot.json 갱신: {snap['captured_at']} ({snap['count']}개)")
    else:
        log(f"prev_day_snapshot.json 유지: {p_label} (최종 실행 --finalize-day에서 갱신)")

    # 썸네일 정리 (현재 목록 + 품절 참고만 유지)
    keep = [p["code"] for p in clean_products] + [g["code"] for g in sp_gone]
    prune_thumbs(keep)

    log(f"[uniqlo-pwa] done — {len(clean_products)}개 (유니클로 {counts['uniqlo']} · GU {counts['gu']} · 남성 {counts['men']} · 공용 {counts['unisex']} · 여성 {counts['women']} · 4910 더쌈 {counts['with4910']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
