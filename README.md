# 채용 큐 — Android / AOSP

잡코리아 · 사람인 · 원티드에서 Kotlin/안드로이드/모바일/AOSP 채용 공고를 모아
GitHub Pages로 보여주는 보드. GitHub Actions가 **4시간마다** `update_jobs.py`를
실행해 마감된 공고를 거르고 페이지를 다시 배포한다.

## 동작
- `update_jobs.py` — 세 사이트를 직접 조회해 `index.html` 생성 (파이썬 stdlib만, 의존성 없음)
- 마감일이 지난 공고는 제외, 마감 임박순 정렬
- 생성된 페이지는 열 때마다 JS로 D-day를 다시 계산

## 로컬 실행
```bash
python3 update_jobs.py   # index.html 생성
```

## 검색어 변경
`update_jobs.py` 상단 `KEYWORDS` 수정.

## 배포
`.github/workflows/update.yml` — cron `0 */4 * * *` + 수동 실행(workflow_dispatch).
Pages 소스는 **GitHub Actions**.
