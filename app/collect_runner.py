"""자동 담기 실행기.

사이트 목록 → 후보 링크 → 한 건씩 JobService.run_one(선별·중복 판정·저장) 순서로 돌린다.
목록은 사이트 순서대로 받고, 공고 상세는 사이트끼리 동시에(같은 사이트 안에서는 한 건씩) 처리한다.
끝나면 결과를 JSON 파일에 원자적으로 써서 재시작 뒤에도 마지막 결과를 보여 준다.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import logging
import os
from itertools import zip_longest
from datetime import datetime, timedelta
from pathlib import Path

from app.collection import filters
from app.collection.collect_config import CollectConfig, load_config, load_presets, save_config, save_presets, write_json
from app.collection.collector import Collector, Fetcher
from app.collection.fetcher import FetchError
from app.collection.listing import ListingSource, build_sources, extract_links
from app.collection.urls import UnsupportedURL, normalize
from app.models import KST, JobStatus
from app.parsers.common import today_kst
from app.service import JobService, Screening

log = logging.getLogger(__name__)

BLOCK_MARKERS = ("봇 확인", "HTTP 403", "HTTP 429")  # 상세 실패 메시지에 있으면 그 사이트를 바로 중단
MAX_CONSECUTIVE_FETCH_FAILURES = 3
HISTORY_KEPT = 30  # 실행 기록에 남길 최근 실행 수
SKIPPED_KEPT_DAYS = 30  # 선별에서 제외한 공고를 다시 받지 않는 기간
# 선별 결과를 바꾸지 않는 설정. 여기 없는 항목은 새로 생긴 것까지 조건 구분에 들어간다
_NOT_SCREENING = {"sites", "max_per_site", "sort", "job_labels", "my_skills",
                  "fit_top_count", "fit_high_count", "fit_mid_count"}
INCRUIT_HTTP_520_ERROR = "인크루트 공고를 가져오지 못해 이 사이트의 수집을 중단했어요 (HTTP 520)."
_LEGACY_INCRUIT_ERROR = "인크루트 접속 인증 필요: 브라우저로 인크루트 공고를 열어 휴대폰 인증을 한 뒤 다시 담기를 실행하세요."


class AlreadyRunning(Exception):
    """이미 수집이 실행 중."""


class NotionNotReady(Exception):
    """노션이 연결되지 않아 수집할 수 없음."""


def _update_site_errors(run: dict) -> None:
    """이전 실행 기록의 인크루트 오류를 확인된 응답 코드로 표시한다."""
    for site in run["sites"]:
        if isinstance(site, dict) and site.get("error") == _LEGACY_INCRUIT_ERROR:
            site["error"] = INCRUIT_HTTP_520_ERROR


def load_last(path: Path) -> dict | None:
    """마지막 실행 결과 파일을 읽는다. 없거나 깨졌으면 None."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        log.warning("수집 결과 파일을 읽지 못함 %s: %s", path, e)
        return None
    if not (isinstance(data, dict) and isinstance(data.get("items"), list) and isinstance(data.get("sites"), list)
            and data.get("started_at")):
        log.warning("수집 결과 파일 형식이 맞지 않음 %s", path)
        return None
    _update_site_errors(data)
    return data


def load_history(path: Path) -> list[dict]:
    """실행 기록 파일(최근 실행 요약 목록, 최신 먼저)을 읽는다. 없거나 깨졌으면 빈 목록, 형식이 틀린 항목은 버린다."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as e:
        log.warning("실행 기록 파일을 읽지 못함 %s: %s", path, e)
        return []
    history = [r for r in data if isinstance(r, dict) and r.get("started_at") and isinstance(r.get("sites"), list)] if isinstance(data, list) else []
    for run in history:
        _update_site_errors(run)
    return history


def condition_key(cfg: CollectConfig) -> str:
    """선별 결과에 영향을 주는 설정의 해시. 제외 기억을 조건별로 나눈다."""
    text = json.dumps(cfg.model_dump(exclude=_NOT_SCREENING), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _unexpired(entry: dict) -> bool:
    """제외 기억 항목이 아직 유효한지."""
    return datetime.fromisoformat(entry["at"]) > datetime.now(KST) - timedelta(days=SKIPPED_KEPT_DAYS)


def _valid_skip(entry: object) -> bool:
    """제외 기억 항목의 형식이 맞는지."""
    if not (isinstance(entry, dict) and isinstance(entry.get("at"), str) and isinstance(entry.get("reason"), str)
            and isinstance(entry.get("keywords"), list) and all(isinstance(k, str) for k in entry["keywords"])):
        return False
    try:
        return datetime.fromisoformat(entry["at"]).tzinfo is not None
    except ValueError:
        return False


def load_skipped(path: Path) -> dict[str, dict[str, dict]]:
    """제외 기억 파일({조건 키: {URL: 항목}})을 읽는다. 없거나 깨졌으면 빈 dict, 형식이 틀린 항목은 버린다."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        log.warning("제외 기억 파일을 읽지 못함 %s: %s", path, e)
        return {}
    if not isinstance(data, dict):
        log.warning("제외 기억 파일 형식이 맞지 않음 %s", path)
        return {}
    return {key: {url: e for url, e in entries.items() if _valid_skip(e)}
            for key, entries in data.items() if isinstance(entries, dict)}


def run_summary(run: dict) -> dict:
    """실행 결과에서 공고 목록을 뺀 요약. 실행 기록에 남긴다."""
    keep = ("name", "candidates", "saved", "exists", "skipped", "failed", "error")
    return {**{k: run.get(k) for k in ("started_at", "finished_at", "trigger", "preset", "dry_run", "error", "stopped")},
            "sites": [{k: site.get(k) for k in keep} for site in run["sites"]]}


def _now() -> str:
    """KST 현재 시각 ISO 문자열."""
    return datetime.now(KST).isoformat(timespec="seconds")


class CollectRunner:
    """한 번에 하나의 수집 실행을 관리한다."""

    def __init__(self, service: JobService, fetcher: Fetcher, result_path: Path, config_path: Path, *,
                 sources: tuple[ListingSource, ...] | None = None, screen=None):
        """sources·screen은 테스트용 덮어쓰기다. 주면 저장된 설정으로 만든 값보다 우선한다."""
        self._service = service
        self._fetcher = fetcher
        self._path = result_path
        self._config_path = config_path
        self._sources = sources
        self._screen = screen
        self.config, self.config_problem = load_config(config_path)
        self._presets_path = config_path.with_name("collect_presets.json")
        self.presets = load_presets(self._presets_path)  # 이름 → 저장한 조건. 불러오기만 하고 실행 조건은 바꾸지 않는다
        self._collector = Collector(fetcher, None, skip_body_sites=("catch",))  # 브라우저 재시도 없음: 봇 확인 화면을 우회하지 않는다
        self._last = load_last(result_path)
        self._history_path = result_path.with_name("collect_history.json")
        # 기록 파일이 생기기 전의 마지막 결과도 첫 기록으로 보여 준다
        self.history = load_history(self._history_path) or ([run_summary(self._last)] if self._last else [])
        self._skipped_path = result_path.with_name("collect_skipped.json")
        self._skipped = load_skipped(self._skipped_path)
        self._current: dict | None = None
        self._task: asyncio.Task | None = None
        self._stop = False

    def update_config(self, cfg: CollectConfig) -> None:
        """설정을 파일에 먼저 저장하고 성공하면 메모리를 바꾼다. 저장이 실패하면 OSError를 올리고 이전 설정을 유지한다."""
        save_config(self._config_path, cfg)
        self.config, self.config_problem = cfg, None

    def put_preset(self, name: str, cfg: CollectConfig) -> None:
        """조건을 이름으로 저장한다(같은 이름은 덮어쓴다). 파일 저장이 실패하면 OSError를 올리고 목록을 유지한다."""
        presets = {**self.presets, name: cfg}
        save_presets(self._presets_path, presets)
        self.presets = presets

    def delete_preset(self, name: str) -> None:
        """저장한 조건을 지운다. 파일 저장이 실패하면 OSError를 올리고 목록을 유지한다."""
        presets = {k: v for k, v in self.presets.items() if k != name}
        save_presets(self._presets_path, presets)
        self.presets = presets

    @property
    def running(self) -> bool:
        """수집이 실행 중인지."""
        return self._task is not None and not self._task.done()

    @property
    def stopping(self) -> bool:
        """중지를 요청했고 아직 끝나지 않았는지."""
        return self.running and self._stop

    def stop(self) -> bool:
        """지금 처리 중인 공고까지만 끝내고 멈추도록 요청한다. 실행 중이 아니면 False.

        저장 도중 취소하면 노션 쓰기 결과를 알 수 없으므로 task를 취소하지 않고 공고 사이에서 멈춘다.
        """
        if not self.running:
            return False
        self._stop = True
        return True

    def start(self, trigger: str, dry_run: bool, preset: str | None = None) -> None:
        """백그라운드 실행을 시작한다. 실행 중이면 AlreadyRunning, 노션 미연결이면 NotionNotReady.

        preset을 주면 그 보관한 조건으로 돌고 self.config는 바꾸지 않는다. 없는 이름이면 KeyError.
        """
        cfg = self.config if preset is None else self.presets[preset]
        if self.running:
            raise AlreadyRunning
        if not self._service.notion_ready:
            raise NotionNotReady
        self._current = {"started_at": _now(), "finished_at": None, "trigger": trigger, "preset": preset,
                         "dry_run": dry_run, "error": None, "stopped": False, "sites": [], "items": []}
        self._stop = False
        # 지금의 설정을 실행에 고정한다: 실행 중 update_config는 다음 실행부터 적용된다
        self._task = asyncio.create_task(self._run(self._current, cfg))

    async def wait(self) -> None:
        """현재 실행이 끝날 때까지 기다린다."""
        if self._task:
            await asyncio.wait([self._task])

    def snapshot(self) -> dict | None:
        """실행 중이면 지금까지의 상태, 아니면 마지막 결과(없으면 None)."""
        return copy.deepcopy(self._current if self.running else self._last)

    async def aclose(self) -> None:
        """실행 중이면 취소하고 기다린다. 취소된 실행은 파일을 쓰지 않아 이전 결과가 남는다."""
        if self.running:
            self._task.cancel()
            await asyncio.wait([self._task])

    # ------------------------------------------------------------ 실행
    async def _run(self, run: dict, cfg: CollectConfig) -> None:
        """전체 사이트를 돌고 결과를 기록한다. 예상 못 한 오류는 실행 오류로 남기고 끝낸다."""
        tasks: list[asyncio.Task] = []
        key = condition_key(cfg)
        known_skips = self._skipped.get(key, {})
        new_skips: dict[str, dict] = {}  # 취소된 실행의 것이 남지 않도록 끝날 때 합친다
        try:
            seen: set[str] = set()
            try:
                stored = await self._service.store.stored_urls()
            except Exception as e:  # 못 읽으면 공고마다 하는 중복 확인에 맡긴다
                log.warning("저장한 공고 URL 목록을 읽지 못함: %s", e)
                stored = {}
            sources = self._sources if self._sources is not None else build_sources(cfg)
            for source in sources:
                if self._stop:
                    break
                site, urls = await self._list_site(run, source, seen, stored, cfg, known_skips)
                tasks.append(asyncio.create_task(self._process_site(run, site, urls, cfg, new_skips)))
            await asyncio.gather(*tasks)
        except asyncio.CancelledError:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self._current = None
            raise
        except Exception as e:
            log.exception("수집 실행 오류")
            run["error"] = type(e).__name__
            await asyncio.gather(*tasks, return_exceptions=True)  # 이미 시작한 사이트는 끝까지 처리한다
        order = {site["key"]: i for i, site in enumerate(run["sites"])}
        run["items"].sort(key=lambda item: order[item["site"]])  # 섞여 쌓인 결과를 사이트별로 모은다
        run["stopped"] = self._stop
        run["finished_at"] = _now()
        self._last, self._current = run, None
        try:
            self._write(run)
        except OSError:
            log.exception("수집 결과 파일 쓰기 실패")
        self.history = [run_summary(run), *self.history][:HISTORY_KEPT]
        try:
            write_json(self._history_path, self.history)
        except OSError:
            log.exception("실행 기록 파일 쓰기 실패")
        if not run["dry_run"]:
            self._save_skipped(key, new_skips)

    def _save_skipped(self, key: str, new_skips: dict[str, dict]) -> None:
        """이번에 제외한 공고를 합치고, 모든 조건에서 만료된 항목을 지운 뒤 저장한다."""
        merged = {**self._skipped, key: {**self._skipped.get(key, {}), **new_skips}}
        pruned = {k: {url: e for url, e in entries.items() if _unexpired(e)} for k, entries in merged.items()}
        self._skipped = {k: entries for k, entries in pruned.items() if entries}
        try:
            write_json(self._skipped_path, self._skipped)
        except OSError:
            log.exception("제외 기억 파일 쓰기 실패")

    def _screening(self, run: dict, cfg: CollectConfig, keywords: tuple[str, ...]) -> Screening:
        """공고 한 건의 선별 설정. keywords는 그 공고를 찾은 검색어들이다."""
        screen = self._screen or (lambda p: filters.screen(p, today_kst(), cfg, keywords))
        return Screening(screen, self._collector, run["dry_run"])

    async def _candidates(self, source: ListingSource, site: dict, seen: set[str], stored: dict,
                          cfg: CollectConfig, skips: dict) -> tuple[list[tuple[str, tuple[str, ...]]], list[str]]:
        """목록 페이지를 받아 (새 후보, 이미 저장한 URL)을 돌려준다. 새 후보는 (URL, 그 공고를 찾은 검색어들)이고
        저장한 것과 이전에 제외한 것을 뺀 뒤 앞에서 상한까지다(이전에 제외한 수는 site['remembered']). 실패하면 site['error']를 채우고, 일부 페이지만 실패했으면 받은 링크는 유지한다."""
        by_keyword: dict[str, list[str]] = {}  # 검색어별 링크(같은 검색어의 여러 페이지는 이어 붙인다)
        for page in source.pages:
            try:
                if page.body is None:
                    html, _ = await self._fetcher.fetch(page.url, source.site)
                else:
                    html, _ = await self._fetcher.fetch(page.url, source.site, body=page.body, content_type=page.content_type)
                by_keyword.setdefault(page.keyword, []).extend(extract_links(source.site.key, html, (cfg.career_min, cfg.career_max), page.keyword))
            except (FetchError, ValueError) as e:
                site["error"] = str(e)  # 일부 페이지만 실패했으면 받은 링크는 그대로 처리한다
        # 검색어 하나가 상한을 다 채우지 않도록 검색어별로 번갈아 하나씩 섞는다
        rows = zip_longest(*([(link, kw) for link in found] for kw, found in by_keyword.items()))
        links = [x for row in rows for x in row if x is not None]
        if not links:
            if not site["error"]:
                site["error"] = "공고 링크 0건"
            return [], []
        found: dict[str, dict[str, None]] = {}  # URL → 검색어(순서 유지 집합)
        for link, keyword in links:
            try:
                url = normalize(link).url
            except UnsupportedURL:
                continue
            if url not in seen:  # seen은 앞선 사이트·목록에서 넘긴 URL
                # 자소설닷컴은 요청 하나에 검색어 전체를 "\n"으로 이어 담는다
                found.setdefault(url, {}).update(dict.fromkeys(k for k in keyword.split("\n") if k))
        seen.update(found)
        fresh = []
        for url, kws in found.items():
            if url in stored:
                continue
            skip = skips.get(url)
            # 그때 없던 검색어로 찾았으면 이번에는 통과할 수 있어 다시 본다
            if skip and _unexpired(skip) and set(kws) <= set(skip["keywords"]):
                site["remembered"] += 1
            else:
                fresh.append((url, tuple(kws)))
        return fresh[:cfg.max_per_site], [url for url in found if url in stored]

    async def _list_site(self, run: dict, source: ListingSource, seen: set[str], stored: dict,
                         cfg: CollectConfig, skips: dict) -> tuple[dict, list[tuple[str, tuple[str, ...]]]]:
        """한 사이트의 목록을 받아 이미 저장한 공고를 기록하고 (사이트 집계, 처리할 후보)를 돌려준다."""
        key = source.site.key
        site = {"key": key, "name": source.site.name, "candidates": 0, "saved": 0, "exists": 0,
                "skipped": 0, "failed": 0, "remembered": 0, "error": None}
        run["sites"].append(site)
        urls, known = await self._candidates(source, site, seen, stored, cfg, skips)
        site["candidates"] = len(urls) + len(known)
        site["exists"] = len(known)
        status = JobStatus.EXISTS
        for url in known:
            title, notion_url = stored[url]
            run["items"].append({
                "site": key, "title": title or url, "company": None, "status": status.value, "css": status.css,
                "group": status.group, "message": "같은 공고 URL의 항목이 이미 있음", "notion_url": notion_url, "url": url})
        return site, urls

    async def _process_site(self, run: dict, site: dict, urls: list[tuple[str, tuple[str, ...]]],
                            cfg: CollectConfig, new_skips: dict[str, dict]) -> None:
        """한 사이트의 후보를 한 건씩 처리한다. 차단·연속 실패면 남은 후보를 처리하지 않는다."""
        key = site["key"]
        failures = 0
        for url, keywords in urls:
            if self._stop:
                return
            job = await self._service.run_one(url, self._screening(run, cfg, keywords))
            site[job.status.group] += 1
            # "확인 불가"는 다음에 판단할 수 있을지 몰라 기억하지 않는다
            if job.status is JobStatus.SKIPPED and "확인 불가" not in job.message:
                new_skips[url] = {"at": _now(), "reason": job.message, "keywords": list(keywords)}
            run["items"].append({
                "site": key, "title": job.title or job.normalized_url or job.input_url, "company": job.company, "status": job.status.value,
                "css": job.status.css, "group": job.status.group, "message": job.message,
                "notion_url": job.notion_url, "url": job.normalized_url or job.input_url})
            failures = failures + 1 if job.status is JobStatus.FETCH_FAILED else 0
            if job.status is JobStatus.FETCH_FAILED and key == "incruit" and "HTTP 520" in job.message:
                site["error"] = INCRUIT_HTTP_520_ERROR
                return
            if job.status is JobStatus.FETCH_FAILED and (
                    any(m in job.message for m in BLOCK_MARKERS) or failures >= MAX_CONSECUTIVE_FETCH_FAILURES):
                site["error"] = f"차단·연속 실패로 중단: {job.message}"
                return

    def _write(self, run: dict) -> None:
        """같은 폴더의 임시 파일에 쓴 뒤 교체해, 쓰다 끊겨도 이전 결과가 깨지지 않게 한다."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_name(self._path.name + ".tmp")
        tmp.write_text(json.dumps(run, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._path)
