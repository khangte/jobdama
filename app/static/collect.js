// 자동 담기 화면의 결과 페이지, 담기 실행과 중지, 조건 편집을 관리한다.
(function () {
  // 자동 담기 화면의 이벤트와 교체되는 화면 상태를 연결한다.
  let saveSettings = null;  // 조건 폼이 있는 화면에서 아래 설정 블록이 채운다
  let hasUnsaved = () => false;
  // 뒤로/앞으로 가기는 주소가 먼저 바뀌어, 새로 고침 경고를 취소하면 주소만 어긋난다. htmx보다 먼저 물어보고 취소하면 방문 기록을 되돌린다.
  // shortcut: Navigation API가 없는 브라우저는 주소가 어긋난 채 남는다
  let leaving = false;
  if (window.navigation) {
    let shownIndex = navigation.currentEntry.index;
    let returning = false;
    document.addEventListener("htmx:pushedIntoHistory", () => { shownIndex = navigation.currentEntry.index; });
    window.addEventListener("popstate", (e) => {
      if (returning) {
        returning = false;
        e.stopImmediatePropagation();
      } else if (!e.state?.htmx) {
        shownIndex = navigation.currentEntry.index;
      } else if (hasUnsaved()) {
        e.stopImmediatePropagation();
        if (window.confirm("저장하지 않은 조건이 있어요. 저장하지 않고 이동할까요?")) {
          leaving = true;
          location.reload();
          return;
        }
        returning = true;
        history.go(shownIndex - navigation.currentEntry.index);
      }
    }, true);  // capture: htmx의 window.onpopstate보다 먼저 받는다
  }
  let settingsDirty = () => false;
  // #collect는 htmx가 통째로 교체하므로, 폼에 직접 달지 않고 문서에서 받아 이벤트의 현재 폼을 쓴다
  const collectDesktop = window.matchMedia("(min-width: 1100px)");
  const collectPaged = window.matchMedia("(min-width: 481px)");  // 결과 페이지 나누기는 태블릿부터
  let collectPage = 1;
  let collectScope = null;
  let collectPageFocus = null;

  function focusCollectPage(host, key) {
    // 조각 교체나 번호 행 재생성 뒤에도 키보드 위치를 유지한다.
    const target = host.querySelector(`[data-collect-focus="${key}"]`);
    const button = target && !target.disabled ? target : host.querySelector('[aria-current="page"]');
    button?.focus({ preventScroll: true });
  }

  function collectPageButton(label, page, key, disabled = false, current = false) {
    // 번호와 이전, 다음에 공통으로 쓰는 접근 가능한 버튼을 만든다.
    const button = document.createElement("button");
    button.type = "button";
    button.className = "page-button";
    button.textContent = label;
    button.dataset.collectPage = String(page);
    button.dataset.collectFocus = key;
    button.disabled = disabled;
    button.setAttribute("aria-label", key === "prev" ? "이전 페이지" : key === "next" ? "다음 페이지" : `${page}페이지`);
    if (current) button.setAttribute("aria-current", "page");
    return button;
  }

  function pageSlots(current, pages) {
    // 현재 쪽이 늘 가운데인 9칸. 0은 빈칸, null은 생략 표시라 이전과 다음 자리가 움직이지 않는다.
    const slots = Array.from({ length: 9 }, (_, i) => current - 4 + i).map((page) => (page >= 1 && page <= pages ? page : 0));
    if (current - 4 > 1) slots.splice(0, 2, 1, null);
    if (current + 4 < pages) slots.splice(7, 2, null, pages);
    return slots;
  }

  function renderCollectPagination() {
    // 폴링 조각 밖에 둔 페이지 상태를 현재 목록에 다시 적용한다.
    const root = document.getElementById("collect");
    if (!root) return;
    const scope = JSON.stringify([root.dataset.collectStatus, root.dataset.collectRun]);
    const pageKey = "collect-page:" + scope;  // 필터, 사유, 실행마다 따로 기억한다
    if (collectScope !== scope) {
      // 뒤로/앞으로 가기와 새로 고침으로 다시 연 화면만 보던 쪽을 되살린다
      const reopened = collectScope === null && performance.getEntriesByType("navigation")[0]?.type !== "navigate";
      collectPage = (reopened && Number(sessionStorage.getItem(pageKey))) || 1;
    }
    collectScope = scope;
    const items = [...root.querySelectorAll("[data-collect-item]")];
    const host = root.querySelector("[data-collect-pagination]");
    if (!host) return;
    const focused = host.contains(document.activeElement) ? document.activeElement.dataset.collectFocus : null;
    if (!collectPaged.matches) {
      items.forEach((item) => { item.hidden = false; });
      host.hidden = true;
      host.replaceChildren();
      return;
    }
    const pages = Math.max(1, Math.ceil(items.length / 10));
    collectPage = Math.max(1, Math.min(collectPage, pages));
    sessionStorage.setItem(pageKey, collectPage);
    const first = (collectPage - 1) * 10;
    items.forEach((item, index) => { item.hidden = index < first || index >= first + 10; });
    if (pages === 1) {
      host.hidden = true;
      host.replaceChildren();
      return;
    }
    const info = document.createElement("p");
    info.className = "pagination-info";
    info.textContent = `${items.length}개 중 ${first + 1}–${Math.min(first + 10, items.length)}번째, ${collectPage} / ${pages} 페이지`;
    const nav = document.createElement("nav");
    nav.className = "pagination-controls";
    nav.setAttribute("aria-label", "공고별 결과 페이지 이동");
    const numbers = document.createElement("div");
    numbers.className = "pagination-numbers";
    for (const page of pageSlots(collectPage, pages)) {
      if (!page) {
        const gap = document.createElement("span");
        gap.className = "pagination-gap";
        gap.textContent = page === null ? "⋯" : "";
        gap.setAttribute("aria-hidden", "true");
        numbers.append(gap);
      } else numbers.append(collectPageButton(String(page), page, `page-${page}`, false, page === collectPage));
    }
    nav.append(collectPageButton("이전", collectPage - 1, "prev", collectPage === 1), numbers,
      collectPageButton("다음", collectPage + 1, "next", collectPage === pages));
    host.replaceChildren(info, nav);
    host.hidden = false;
    if (focused) focusCollectPage(host, focused);
  }

  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-collect-page]");
    if (!button || button.disabled || !collectPaged.matches) return;
    const next = Number(button.dataset.collectPage);
    if (next === collectPage) return;
    collectPage = next;
    // 페이지마다 목록 높이가 달라도 누른 페이지네이션은 화면의 같은 자리에 둔다
    const host = button.closest("[data-collect-pagination]");
    const top = host.getBoundingClientRect().top;
    holdScroll();
    renderCollectPagination();
    window.scrollBy({ top: host.getBoundingClientRect().top - top, behavior: "instant" });
  });
  let historyOpen = false;
  // 사유를 고르거나 풀면 화면은 그대로 두고, 교체로 사라진 포커스만 결과 쪽으로 옮긴다
  let reasonJump = false;
  document.addEventListener("click", (event) => {
    if (event.target.closest?.(".skip-reasons a, .reason-note a")) reasonJump = true;
  });
  document.addEventListener("htmx:beforeSwap", (event) => {
    if (event.detail.target?.id !== "collect") return;
    holdScroll();
    collectPageFocus = document.activeElement.closest?.(".collect-pagination")
      ? document.activeElement.dataset.collectFocus : null;
    historyOpen = Boolean(document.querySelector(".run-history")?.open);  // 2초 폴링 교체에도 펼친 기록을 유지
    keepRunChecks();
  });
  document.addEventListener("htmx:afterSwap", (event) => {
    if (event.target.id !== "collect" && event.detail.target?.id !== "collect") return;
    renderCollectPagination();
    const history = document.querySelector(".run-history");
    if (history) history.open = historyOpen;
    restoreRunPreset();
    restoreRunChecks();
    paintRetries();
    if (reasonJump) {
      reasonJump = false;
      const spot = document.querySelector(".reason-note") || document.querySelector('.filter-list [aria-current="page"]');
      spot?.focus({ preventScroll: true });
    }
    if (collectPageFocus && document.activeElement === document.body) {
      const host = document.querySelector("[data-collect-pagination]");
      if (host && !host.hidden) focusCollectPage(host, collectPageFocus);
    }
    collectPageFocus = null;
  });
  collectPaged.addEventListener("change", renderCollectPagination);
  renderCollectPagination();

  // 실행 체크박스: 교체 뒤에도 고른 값을 유지한다. 미리보기가 몰래 풀리면 실제로 저장된다.
  // 실행 중(disabled)에는 서버가 그린 값을 두고, 고른 값은 덮지 않는다
  const runChecks = {};
  function keepRunChecks() {
    document.querySelectorAll("#collect-form input[type=checkbox]:not(:disabled)").forEach((box) => { runChecks[box.name] = box.checked; });
  }
  function restoreRunChecks() {
    document.querySelectorAll("#collect-form input[type=checkbox]:not(:disabled)").forEach((box) => { box.checked = Boolean(runChecks[box.name]); });
  }

  // 실행 조건: 보관한 조건으로 이번 실행만 돌린다. 2초 폴링 교체에도 고른 값을 유지한다
  let runPreset = "";
  let runPresetNames = [];
  let renderConditionSummary = null;
  function restoreRunPreset(names) {
    // 실행 전에는 사용자가 고른 값, 실행 중에는 서버가 실행한 조건을 양쪽 선택 상자에 표시한다.
    if (names) runPresetNames = names;
    const select = document.getElementById("run-preset");
    if (!select) return;
    if (!select.disabled) {
      syncRunPresetOptions(select, runPresetNames);
      runPreset = runPresetNames.includes(runPreset) ? runPreset : "";
      select.value = runPreset;
    }
    const conditions = document.getElementById("conditions-preset");
    const activePreset = select.disabled ? select.dataset.runningPreset || select.value : select.value;
    if (conditions) {
      syncRunPresetOptions(conditions, activePreset && !runPresetNames.includes(activePreset)
        ? [...runPresetNames, activePreset] : runPresetNames);
      conditions.value = activePreset;
      conditions.disabled = select.disabled;
    }
    // 이름이 길어 잘리면 마우스를 올려 전체를 본다
    for (const box of [select, conditions]) if (box) box.title = box.selectedOptions[0]?.textContent || "";
    renderConditionSummary?.(activePreset);
  }
  function syncRunPresetOptions(select, names) {
    // 같은 옵션은 유지해 폴링 중에도 열린 선택 상자가 닫히지 않게 한다.
    if (select.options.length === names.length + 1 &&
      names.every((name, index) => select.options[index + 1].value === name)) return;
    select.replaceChildren(new Option("현재 설정", ""), ...names.map((name) => new Option(name, name)));
  }
  document.addEventListener("change", (e) => {
    if (!["run-preset", "conditions-preset"].includes(e.target.id)) return;
    runPreset = e.target.value;
    restoreRunPreset();
  });

  let collectPending = false;
  document.addEventListener("submit", async (e) => {
    const collectForm = e.target.closest("#collect-form");
    if (!collectForm) return;
    e.preventDefault();
    const runButton = document.getElementById("collect-run");
    if (collectPending || runButton.disabled) return;
    collectPending = true;
    const dryRun = collectForm.elements.dry_run.checked;
    const recheck = collectPaged.matches && collectForm.elements.recheck_skipped.checked;
    const presetSelect = collectForm.elements.preset;
    const preset = presetSelect && !presetSelect.disabled ? presetSelect.value : "";
    let started = false;
    let errorMessage = "";
    document.getElementById("collect-error").hidden = true;
    runButton.disabled = true;
    try {
      if (!preset && settingsDirty() && !(await saveSettings())) {
        errorMessage = "조건을 저장하지 못해 담기를 시작하지 않았어요.";
      } else {
        const res = await fetch("/api/v1/collect", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ dry_run: dryRun, trigger: "screen", ...(preset && { preset }), ...(recheck && { recheck_skipped: true }) }),
        });
        if (res.status === 202) {
          collectPage = 1;
          started = true;  // 조각 교체가 버튼 상태를 정한다
          // 다시 확인은 이번 실행에만 쓴다. 기다리는 동안 교체된 현재 조각에서 푼다
          const box = document.querySelector("#collect-form [name=recheck_skipped]");
          if (box) box.checked = runChecks.recheck_skipped = false;
          return window.htmx && htmx.trigger(document.body, "collect-started");
        }
        errorMessage = { 404: "보관한 조건을 찾지 못했어요. 목록을 다시 확인하세요.", 409: "이미 담는 중이에요.", 503: "Notion이 연결되지 않았어요." }[res.status] || "요청 실패: 서버 응답 " + res.status;
      }
    } catch {
      errorMessage = "서버에 연결할 수 없어요. 잠시 후 다시 시도해 주세요.";
    } finally {
      collectPending = false;
      // 새 조각의 상태는 유지하고 직접 잠근 원래 버튼만 복구한다.
      if (!started && document.getElementById("collect-run") === runButton) runButton.disabled = false;
    }
    // 저장과 실행을 기다리는 동안 필터나 폴링으로 교체된 현재 조각에 표시한다.
    const error = document.getElementById("collect-error");
    if (error) {
      error.textContent = errorMessage;
      error.hidden = false;
    }
  });
  document.addEventListener("click", async (e) => {
    const stopButton = e.target.closest("#collect-stop");
    if (!stopButton || stopButton.disabled) return;
    stopButton.disabled = true;
    let errorMessage = "";
    try {
      const res = await fetch("/api/v1/collect/stop", { method: "POST" });
      if (res.status === 202 || res.status === 409) return window.htmx && htmx.trigger(document.body, "collect-started");
      errorMessage = "중지하지 못했어요: 서버 응답 " + res.status;
    } catch {
      errorMessage = "서버에 연결할 수 없어요. 잠시 후 다시 시도해 주세요.";
    }
    if (document.getElementById("collect-stop") === stopButton) stopButton.disabled = false;
    const error = document.getElementById("collect-error");
    if (error) {
      error.textContent = errorMessage;
      error.hidden = false;
    }
  });
  // 제외되거나 실패한 공고를 공고 담기 경로로 다시 보낸다.
  // 조각을 다시 받아도 버튼에 접수 상태와 결과가 남도록 URL별로 기억한다
  const retries = new Map();
  function paintRetries() {
    document.querySelectorAll("[data-retry-url]").forEach((button) => {
      const state = retries.get(button.dataset.retryUrl);
      if (!state) return;
      button.disabled = state.busy;
      (button.querySelector("[data-retry-label]") || button).textContent = state.text;
    });
  }
  function setRetry(url, text, busy = false) {
    retries.set(url, { text, busy });
    paintRetries();
  }
  async function followRetry(url, job) {
    // 끝날 때까지 최근 접수 목록을 확인한다. 목록에서 사라졌거나 다섯 번 연속 실패하면 멈춘다
    const id = job.id;
    let misses = 0;
    while (job?.status === "처리 중") {
      setRetry(url, "처리 중", true);
      await new Promise((resolve) => setTimeout(resolve, 2000));
      try {
        const res = await fetch("/api/v1/jobs");
        if (!res.ok) throw new Error(res.status);
        job = (await res.json()).find((j) => j.id === id);
        misses = 0;
      } catch {
        if (++misses >= 5) job = null;
      }
    }
    if (!job) return setRetry(url, "결과를 확인하지 못했어요. 공고 담기에서 확인해 주세요.");
    if (["저장 완료", "부분 저장", "이미 있음"].includes(job.status)) return setRetry(url, job.status, true);
    const message = job.display_message || job.message;
    setRetry(url, `다시 시도 (${job.status}${message ? ": " + message : ""})`);
  }
  document.addEventListener("click", async (e) => {
    const button = e.target.closest("[data-retry-url]");
    if (!button || button.disabled) return;
    const url = button.dataset.retryUrl;
    setRetry(url, "처리 중", true);
    try {
      const res = await fetch("/api/v1/jobs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url }),
      });
      if (res.ok) return followRetry(url, await res.json());
      setRetry(url, "다시 시도 (서버 응답 " + res.status + ")");
    } catch {
      setRetry(url, "다시 시도 (서버 연결 실패)");
    }
  });
  // #collect 요청(폴링, 필터)이 실패하면 알린다. 다음에 성공하면 조각이 통째로 바뀌어 문구도 사라진다
  function onCollectLost(e) {
    const root = document.getElementById("collect");
    if (e.detail.target?.id !== "collect" || !window.matchMedia("(min-width: 481px)").matches) return;
    const error = document.getElementById("collect-error");
    if (e.detail.elt !== root) {  // 필터, 제외 사유: 자동으로 다시 시도하지 않는다
      error.textContent = "서버에 연결할 수 없어요. 잠시 후 다시 시도해 주세요.";
      error.hidden = false;
      return;
    }
    if (error.hidden) {  // 이미 떠 있는 다른 오류 문구는 그대로 둔다
      error.textContent = "서버와 연결이 끊겼어요. 다시 연결하고 있어요.";
      error.hidden = false;
    }
    // 폴링하지 않는 조각(실행 시작 직후의 갱신 실패)은 직접 다시 받는다
    if (!root.getAttribute("hx-trigger").includes("every")) setTimeout(() => htmx.trigger(document.body, "collect-started"), 2000);
  }
  document.addEventListener("htmx:sendError", onCollectLost);
  document.addEventListener("htmx:responseError", onCollectLost);
  const settingsForm = document.getElementById("settings-form");
  if (settingsForm) {
    const settingsPanel = document.getElementById("collect-settings");
    const settingsToggle = document.getElementById("collect-settings-toggle");
    const settingsDialog = document.getElementById("settings-dialog");
    const editorButton = document.getElementById("settings-open");
    const closeButton = document.getElementById("settings-close");
    const cancelButton = document.getElementById("settings-cancel");
    const saveButton = document.getElementById("save-button");
    const defaultsButton = document.getElementById("defaults-button");
    const presetSaveButton = document.getElementById("preset-save");
    const wordsDetails = document.getElementById("words-details");
    const sitesPanel = settingsForm.querySelector(".sites-panel");
    const settingsTools = settingsForm.querySelector(".settings-tools");
    const conditionsStatus = document.getElementById("conditions-status");
    const keepRequired = settingsForm.elements.exclude_unless_required.closest(".field");
    const matchKeyword = settingsForm.elements.keyword_match.closest(".field");
    const excludeWords = settingsForm.elements.body_exclude_words.closest(".field");
    let editorSnapshot = null;
    let narrowWordsOpen = wordsDetails.open;
    function openSettingsPanel() {
      // 접힌 조건을 다시 보여 주고 토글 상태를 맞춘다.
      if (collectDesktop.matches) {
        showEditor();
        return;
      }
      settingsPanel.classList.remove("collapsed");
      settingsToggle?.setAttribute("aria-expanded", "true");
      setFolded(false);
    }
    function setFolded(folded) {
      // 태블릿 이상의 조건 줄: 접으면 요약 한 줄만, 펼치면 조건 폼 전체
      settingsPanel.classList.toggle("is-folded", folded);
      document.getElementById("settings-edit").setAttribute("aria-expanded", String(!folded));
      if (folded) openFilter(null);
    }
    document.getElementById("settings-edit").addEventListener("click", () => setFolded(!settingsPanel.classList.contains("is-folded")));
    // 조건 접기 버튼은 템플릿에서 주석 처리돼 없을 수 있다.
    settingsToggle?.addEventListener("click", () => {
      const collapsed = settingsPanel.classList.toggle("collapsed");
      settingsToggle.setAttribute("aria-expanded", String(!collapsed));
    });
    document.querySelector('a[href="#settings-form"]')?.addEventListener("click", openSettingsPanel);
    const SELECTS = ["job", "region", "career_min", "career_max", "education", "employment", "salary", "sort"];
    const WORDS = ["title_exclude_words", "body_signal_words", "body_exclude_words", "my_skills"];
    const GROUPS = ["synonyms", "job_labels"];  // 한 줄이 한 묶음이라 쉼표를 풀지 않는다
    const NUMBERS = ["fit_top_count", "fit_high_count", "fit_mid_count"];
    const CHECKS = ["keyword_match", "exclude_unless_required"];
    const summary = document.getElementById("settings-error");
    const note = document.getElementById("settings-status");
    const presetNote = document.getElementById("preset-status");
    const field = (name) => settingsForm.elements[name];
    const lines = (text) => text.split("\n").map((w) => w.trim()).filter(Boolean);  // 한 줄 = 한 항목, 쉼표 묶음은 서버가 나눈다
    const words = (text) => text.split(/[\n,]/).map((w) => w.trim()).filter(Boolean);

    function clearErrors() {
      // 이전 저장의 필드 오류와 결과 안내를 비운다.
      summary.hidden = true;
      note.textContent = "";
      settingsForm.querySelectorAll(".field-error").forEach((el) => { el.hidden = true; el.textContent = ""; });
      settingsForm.querySelectorAll("[aria-invalid]").forEach((el) => { el.removeAttribute("aria-invalid"); el.removeAttribute("aria-describedby"); });
    }

    // 조건 버튼 상자(태블릿 이상): 선택 상자마다 고르는 목록을 만들고, 고르면 원래 select 값을 바꾼다.
    // 저장, 불러오기, 모바일 화면에서 같은 select 값을 쓴다.
    const filterGroups = [...settingsForm.querySelectorAll("[data-filter-group]")];
    SELECTS.forEach((name) => {
      const select = field(name);
      const title = document.createElement("p");
      title.className = "option-title";
      title.setAttribute("aria-hidden", "true");
      title.textContent = settingsForm.querySelector(`label[for="${name}"]`).textContent;
      const list = document.createElement("div");
      list.className = "option-list";
      list.setAttribute("role", "radiogroup");
      list.setAttribute("aria-label", title.textContent);
      [...select.options].forEach((option) => {
        const row = document.createElement("label");
        row.className = "option-item";
        const radio = document.createElement("input");
        radio.type = "radio";
        radio.name = "pick-" + name;  // payload()는 이 이름을 읽지 않는다
        radio.value = option.value;
        radio.addEventListener("change", () => {
          select.value = radio.value;
          select.dispatchEvent(new Event("change", { bubbles: true }));
        });
        row.append(radio, option.textContent);
        list.append(row);
      });
      select.closest(".filter-control").after(title, list);
    });
    function openFilter(group) {
      // 상자는 하나만 연다. 화면 오른쪽을 넘으면 버튼 오른쪽 끝에 맞춘다.
      filterGroups.forEach((g) => {
        const on = g === group;
        g.classList.toggle("open", on);
        g.querySelector(".filter-chip").setAttribute("aria-expanded", String(on));
        const panel = g.querySelector(".filter-panel");
        panel.classList.remove("flip");
        if (on) panel.classList.toggle("flip", panel.getBoundingClientRect().right > document.documentElement.clientWidth - 16);
      });
    }
    filterGroups.forEach((g) => {
      g.querySelector(".filter-chip").addEventListener("click", () => openFilter(g.classList.contains("open") ? null : g));
    });
    document.addEventListener("click", (e) => { if (!e.target.closest("[data-filter-group]")) openFilter(null); });
    settingsForm.addEventListener("keydown", (e) => {
      const group = e.key === "Escape" && e.target.closest(".filter-group.open");
      if (!group) return;
      e.preventDefault();  // 편집 창까지 닫지 않는다
      openFilter(null);
      group.querySelector(".filter-chip").focus();
    });

    function refreshFilterValues() {
      // 필터 버튼에 선택한 항목의 이름을 표시하고, 상자 목록의 선택을 select 값에 맞춘다.
      SELECTS.forEach((name) => {
        document.getElementById("value-" + name).textContent = field(name).selectedOptions[0]?.textContent || "";
        settingsForm.querySelectorAll(`input[name="pick-${name}"]`).forEach((r) => { r.checked = r.value === field(name).value; });
      });
      filterGroups.forEach((g) => {
        const parts = [...g.querySelectorAll("select, input[type=search]")]
          .map((el) => (el.tagName === "SELECT" ? el.selectedOptions[0]?.textContent : el.value.trim()) || "")
          .filter(Boolean);
        g.querySelector(".chip-value").textContent = parts.join(g.dataset.join);
      });
    }
    refreshFilterValues();

    function fill(cfg) {
      // 저장된 조건이나 기본값을 입력 요소에 채운다.
      settingsForm.querySelectorAll('input[name="sites"]').forEach((box) => { box.checked = cfg.sites.includes(box.value); });
      field("keywords").value = cfg.keywords.join(", ");
      field("region_words").value = cfg.region_words.join(", ");
      field("max_per_site").value = cfg.max_per_site;
      SELECTS.forEach((name) => { field(name).value = cfg[name] ?? ""; });
      refreshFilterValues();
      WORDS.forEach((name) => { field(name).value = words(cfg[name].join("\n")).join("\n"); });
      GROUPS.forEach((name) => { field(name).value = cfg[name].join("\n"); });
      CHECKS.forEach((name) => { field(name).checked = cfg[name]; });
      NUMBERS.forEach((name) => { field(name).value = cfg[name]; });
    }

    function payload() {
      // 화면의 입력값을 설정 API 본문으로 만든다.
      const body = {
        sites: [...settingsForm.querySelectorAll('input[name="sites"]:checked')].map((box) => box.value),
        keywords: words(field("keywords").value),
        region_words: words(field("region_words").value),
        max_per_site: field("max_per_site").value,  // 소수나 지수 표기는 서버가 거른다.
      };
      SELECTS.forEach((name) => { body[name] = field(name).value; });
      [...WORDS, ...GROUPS].forEach((name) => { body[name] = lines(field(name).value); });
      CHECKS.forEach((name) => { body[name] = field(name).checked; });
      NUMBERS.forEach((name) => { body[name] = field(name).value; });
      return body;
    }

    function showFieldError(name, message) {
      // 필드 오류 문구와 접근성 속성을 함께 표시한다.
      const box = document.getElementById("err-" + name);
      if (!box) return false;
      box.textContent = message;
      box.hidden = false;
      const target = name === "sites" ? document.getElementById("sites-field") : field(name);
      target.setAttribute("aria-invalid", "true");
      target.setAttribute("aria-describedby", box.id);
      return true;
    }

    function showSummary(message) {
      // 저장 실패 요약을 알림 영역에 표시한다.
      openSettingsPanel();
      summary.textContent = message;
      summary.hidden = false;
    }

    function showValidation(detail) {
      // 422 응답의 오류를 필드에 붙이고 첫 오류로 포커스를 옮긴다.
      detail.forEach((d) => { showFieldError(d.type, d.msg) || showFieldError(d.loc[d.loc.length - 1], d.msg); });
      const named = detail.find((d) => d.type === "preset_name");  // 이름 오류는 붙일 필드가 없어 요약에 띄운다
      showSummary(named ? named.msg : "입력값을 확인하세요.");
      const first = settingsForm.querySelector('[aria-invalid="true"]');
      if (first) {
        // 첫 오류가 접힌 칸 밖에 있어도 안쪽 오류가 가려지지 않게 연다
        if (settingsForm.querySelector('#words-details [aria-invalid="true"]')) wordsDetails.open = true;
        const group = first.closest("[data-filter-group]");
        if (group && !collectDesktop.matches) openFilter(group);
        // 태블릿에서는 선택 상자 안에서 고른 항목으로 포커스를 옮긴다.
        const target = first.matches("fieldset") ? first.querySelector("input") : first;
        (target.offsetParent ? target : settingsForm.querySelector(`input[name="pick-${target.name}"]:checked`) || target).focus();
      }
    }

    let baseline = JSON.stringify(payload());  // 마지막으로 불러오거나 저장한 값

    function refreshWords() {
      // 접힌 영역에서도 현재 단어 개수를 확인하게 한다.
      const title = words(field("title_exclude_words").value).length;
      const body = words(field("body_signal_words").value).length;
      const counts = `공고명 제외 ${title}개 / ${body ? `본문 신호 ${body}개` : "본문 신호 검사 안 함"}`;
      document.getElementById("words-counts").textContent = counts;
      document.getElementById("words-counts-wide").textContent = counts;
      updateBar();
    }

    function updateBar() {
      // 접힌 조건 줄에 지금 값을 요약한다. 무관(빈 값)인 조건은 뺀다
      const pick = (name) => { const text = field(name).selectedOptions[0]?.textContent || ""; return text === "무관" ? "" : text; };
      const career = [pick("career_min"), pick("career_max")].filter(Boolean).join(" ~ ");
      const sites = settingsForm.querySelectorAll('input[name="sites"]:checked').length;
      const parts = [words(field("keywords").value).join(", "), pick("job"), [pick("region"), field("region_words").value.trim()].filter(Boolean).join(" "), career,
        pick("education"), pick("employment"), pick("salary"), `${sites}개 사이트`].filter(Boolean);
      document.getElementById("settings-bar-text").textContent = [...new Set(parts)].join(" / ");
      document.getElementById("settings-bar-dirty").hidden = !settingsDirty();
    }

    let saving = null;
    let presetPending = false;
    async function persistSettings() {
      // 저장 중 입력을 잠가 응답이 새 입력을 덮지 않게 하고 성공 여부를 반환한다.
      clearErrors();
      const controls = settingsForm.querySelectorAll("input, select, textarea, button");
      const body = JSON.stringify(payload());
      settingsForm.setAttribute("aria-busy", "true");
      controls.forEach((control) => { control.disabled = true; });
      try {
        const res = await fetch("/api/v1/collect/settings", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body,
        });
        const data = (res.ok || res.status === 422) ? await res.json() : null;
        if (res.ok) {
          fill(data.settings);
          baseline = loaded = JSON.stringify(payload());
          refreshWords();
          document.getElementById("settings-problem")?.remove();
          conditionsStatus.textContent = "";
          if (editorSnapshot) editorSnapshot = captureEditor();
          if (hasPreset(picked) && !(await presetRequest("PUT", "", { name: picked, settings: data.settings }))) {
            restoreRunPreset();
            showSummary("현재 조건은 저장했지만 보관한 조건은 저장하지 못했어요. 다시 저장해 주세요.");
            return false;
          }
          restoreRunPreset();
          note.textContent = hasPreset(picked)
            ? `현재 조건과 '${picked}' 조건을 저장했어요. 다음 담기부터 적용돼요.`
            : "저장했어요. 다음 담기부터 적용돼요.";
          presetNote.textContent = "";
          return true;
        }
        if (res.status === 422) {
          controls.forEach((control) => { control.disabled = false; });
          showValidation(data.detail || []);
        } else {
          showSummary({ 403: "다른 사이트에서 온 요청이라 저장하지 않았어요.", 500: "설정을 저장하지 못했어요." }[res.status] || "요청 실패: 서버 응답 " + res.status);
        }
      } catch {
        showSummary("서버에 연결할 수 없어요. 잠시 후 다시 시도해 주세요.");
      } finally {
        controls.forEach((control) => { control.disabled = false; });
        settingsForm.removeAttribute("aria-busy");
      }
      return false;
    }
    saveSettings = () => {
      // 저장과 실행이 겹쳐도 진행 중인 저장 하나의 결과를 함께 기다린다.
      if (!saving) saving = persistSettings().finally(() => { saving = null; });
      return saving;
    };
    settingsDirty = () => JSON.stringify(payload()) !== baseline;
    updateBar();

    settingsForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (presetPending || !(await saveSettings())) return;
      if (settingsDialog.open) {
        conditionsStatus.textContent = note.textContent;
        finishEditor(false);
      }
    });
    const onEdit = () => {
      refreshFilterValues();
      refreshWords();
      note.textContent = settingsDirty()
        ? (settingsDialog.open ? "저장하지 않은 변경이 있어요." : "저장하지 않은 변경이 있어요. 담기 실행 시 함께 저장돼요.") : "";
      presetNote.textContent = "";
    };
    settingsForm.addEventListener("input", onEdit);
    settingsForm.addEventListener("change", onEdit);

    const defaults = JSON.parse(document.getElementById("settings-defaults").textContent);
    defaultsButton.addEventListener("click", () => {
      if (presetPending) return;
      clearErrors();
      fill(defaults);
      if (settingsDialog.open) {
        loaded = JSON.stringify(payload());
        pick(DEFAULT);
        presetNote.textContent = "";
      }
      refreshWords();
      note.textContent = "기본값을 불러왔어요. 저장해야 적용돼요.";
    });

    // 불러올 조건: 기본값과 보관한 조건을 고르면 폼만 채운다. 실행 조건은 저장을 눌러야 바뀐다.
    const DEFAULT = " default";  // 앞 공백 때문에 보관 이름(앞뒤 공백 제거)과 겹치지 않는다
    let presets = JSON.parse(document.getElementById("settings-presets").textContent);
    const presetSelect = document.getElementById("preset-select");
    const presetDelete = document.getElementById("preset-delete");
    let picked = "";
    let loaded = JSON.stringify(payload());  // 마지막으로 불러오거나 저장한 폼 값. 이후 고친 내용을 덮기 전에 묻는다
    function hasPreset(name) {
      // 객체의 속성과 같은 이름으로 보관한 조건도 이름 그대로 찾는다.
      return Object.hasOwn(presets, name);
    }
    function pick(name) {
      // 편집 중인 조건과 삭제 버튼을 같은 상태로 맞춘다.
      picked = hasPreset(name) || name === DEFAULT ? name : "";
      presetSelect.value = picked;
      presetDelete.hidden = !hasPreset(picked);
    }
    function renderPresets(selected) {
      // 바뀐 보관 목록을 편집 상자에 표시한다.
      const group = document.createElement("optgroup");
      group.label = "보관한 조건";
      group.append(...Object.keys(presets).map((name) => new Option(name, name)));
      presetSelect.replaceChildren(new Option(collectDesktop.matches ? "현재 설정" : "고르세요", ""), new Option("기본값", DEFAULT), ...(group.children.length ? [document.createElement("hr"), group] : []));
      pick(selected);
    }
    const valueLabels = Object.fromEntries(SELECTS.map((name) => [name,
      Object.fromEntries([...field(name).options].map((option) => [option.value, option.textContent]))]));
    const siteNames = Object.fromEntries([...settingsForm.querySelectorAll('input[name="sites"]')].map((box) => [
      box.value, box.parentElement.querySelector("[data-site-name]").textContent,
    ]));
    const conditionValues = [...document.querySelectorAll("[data-condition]")];
    const conditionSites = document.getElementById("conditions-sites");
    const conditionMax = document.getElementById("conditions-max");
    const conditionWords = document.getElementById("conditions-word-counts");
    renderConditionSummary = (name) => {
      // 저장된 조건으로 요약 카드와 교체된 실행 패널을 갱신한다.
      const config = hasPreset(name) ? presets[name] : JSON.parse(baseline);
      const [min, max] = ["career_min", "career_max"].map((key) => valueLabels[key][config[key]] || "");
      const career = min && max ? (min === max ? min : `${min} ~ ${max}`) : min ? `${min} 이상` : max ? `${max} 이하` : "무관";
      const region = config.region_words.length && config.region === "any" ? "" : valueLabels.region[config.region];
      const values = {
        keywords: config.keywords.join(", ") || "전체",
        job: valueLabels.job[config.job],
        region: [region, config.region_words.join(", ")].filter(Boolean).join(" "),
        career,
        employment: valueLabels.employment[config.employment],
        salary: config.salary === "any" ? "전체" : valueLabels.salary[config.salary],
        sort: valueLabels.sort[config.sort],
      };
      for (const value of conditionValues) value.textContent = values[value.dataset.condition];
      const sites = config.sites.map((key) => siteNames[key] || key);
      conditionSites.replaceChildren(...sites.map((name) => {
        const chip = document.createElement("li");
        chip.textContent = name;
        return chip;
      }));
      conditionMax.textContent = `각 최대 ${config.max_per_site}건`;
      const [titleCount, signalCount, excludeCount] = ["title_exclude_words", "body_signal_words", "body_exclude_words"]
        .map((key) => words(config[key].join("\n")).length);
      conditionWords.textContent = `제목 제외 ${titleCount}개　필수 ${signalCount}개　본문 제외 ${excludeCount}개`;
      const runName = document.getElementById("run-preset-name");
      const runSites = document.getElementById("run-sites");
      const runMax = document.getElementById("run-max-links");
      if (runName) runName.textContent = name || "현재 설정";
      if (runSites) runSites.textContent = sites.join(", ");
      if (runMax) runMax.textContent = `최대 ${sites.length * Number(config.max_per_site)}건`;
    };
    function captureEditor() {
      // 취소하면 편집 전 폼과 안내를 복원할 수 있게 기억한다.
      return { config: payload(), picked, loaded, note: note.textContent, presetNote: presetNote.textContent };
    }
    function showEditor() {
      // 요약 카드가 가리키는 조건을 폼에서 편집한다.
      if (settingsDialog.open) return;
      editorSnapshot = captureEditor();
      clearErrors();
      presetNote.textContent = "";
      const name = document.getElementById("conditions-preset").value;
      if (hasPreset(name)) fill(presets[name]);
      loaded = JSON.stringify(payload());
      pick(name);
      refreshWords();
      settingsDialog.showModal();
      settingsDialog.scrollTop = 0;
      closeButton.focus({ preventScroll: true });
    }
    function finishEditor(restore) {
      // 취소한 입력을 복원하고 편집 버튼으로 포커스를 돌린다.
      if (restore && editorSnapshot) {
        fill(editorSnapshot.config);
        loaded = editorSnapshot.loaded;
        pick(editorSnapshot.picked);
        clearErrors();
        note.textContent = editorSnapshot.note;
        presetNote.textContent = editorSnapshot.presetNote;
        refreshWords();
      }
      editorSnapshot = null;
      settingsDialog.close();
      if (collectDesktop.matches) editorButton.focus({ preventScroll: true });
    }
    async function cancelEditor() {
      // 저장 중에는 편집 창을 유지한다. 고친 내용이 있으면 버릴지 묻는다
      if (saving || presetPending || askDialog.open) return;
      if (JSON.stringify(payload()) !== loaded && !(await ask({
        title: "고친 내용을 버릴까요?", copy: "저장하지 않은 조건은 사라져요.", ok: "버리기", danger: true }))) return;
      if (settingsDialog.open) finishEditor(true);  // 묻는 사이에 화면 폭이 바뀌면 폼을 그대로 둔다
    }
    function syncSettingsEditor() {
      // 하나의 폼을 화면 폭에 맞는 위치에 옮기고 입력값을 유지한다.
      openFilter(null);
      presetSelect.options[0].textContent = collectDesktop.matches ? "현재 설정" : "고르세요";
      if (collectDesktop.matches) {
        narrowWordsOpen = wordsDetails.open;
        wordsDetails.open = true;
        wordsDetails.after(sitesPanel);
        matchKeyword.before(keepRequired);
        settingsTools.append(defaultsButton, presetSaveButton);
        settingsDialog.append(settingsForm);
      } else {
        const wasOpen = settingsDialog.open;
        if (wasOpen) finishEditor(false);
        settingsDialog.before(settingsForm);
        sitesPanel.after(wordsDetails);
        excludeWords.after(keepRequired);
        saveButton.before(presetSaveButton, defaultsButton);
        wordsDetails.open = narrowWordsOpen;
        if (wasOpen) {
          openSettingsPanel();
          document.getElementById("settings-edit").focus({ preventScroll: true });
        }
      }
    }
    editorButton.addEventListener("click", showEditor);
    closeButton.addEventListener("click", cancelEditor);
    cancelButton.addEventListener("click", cancelEditor);
    settingsDialog.addEventListener("cancel", (e) => {
      e.preventDefault();
      cancelEditor();
    });
    // Chromium은 cancel을 거듭 막으면 창을 강제로 닫으므로 Esc는 keydown에서 먼저 막는다
    document.addEventListener("keydown", (e) => {
      if (e.key !== "Escape" || e.defaultPrevented || e.isComposing || !settingsDialog.open || askDialog.open) return;
      e.preventDefault();
      if (!e.repeat) cancelEditor();
    });
    hasUnsaved = () => settingsDialog.open
      ? JSON.stringify(payload()) !== loaded || JSON.stringify(editorSnapshot?.config) !== baseline
      : settingsDirty();
    window.addEventListener("beforeunload", (e) => {
      if (!leaving && hasUnsaved()) e.preventDefault();
    });
    collectDesktop.addEventListener("change", syncSettingsEditor);
    restoreRunPreset(Object.keys(presets));
    if (collectDesktop.matches) syncSettingsEditor();
    if (location.hash === "#settings-form") openSettingsPanel();
    const askDialog = document.getElementById("ask-dialog");
    const askName = document.getElementById("ask-name");
    const askError = document.getElementById("ask-error");
    function ask({ title, copy, ok, danger = false, name = null }) {
      // 모달로 묻는다. 확인이면 true(이름 칸이 있으면 이름), 취소나 Esc면 null.
      document.getElementById("ask-title").textContent = title;
      document.getElementById("ask-copy").textContent = copy;
      const okButton = document.getElementById("ask-ok");
      okButton.textContent = ok;
      okButton.className = danger ? "danger" : "primary";
      document.getElementById("ask-field").hidden = name === null;
      askName.value = name ?? "";
      askError.hidden = true;
      askName.removeAttribute("aria-invalid");
      askDialog.returnValue = "";  // close()는 이전 값을 남기므로 비운다
      const opener = document.activeElement;
      askDialog.showModal();
      (name !== null ? askName : danger ? document.getElementById("ask-cancel") : okButton).focus();
      return new Promise((resolve) => askDialog.addEventListener("close", () => {
        opener?.focus({ preventScroll: true });  // 창을 연 요소로 포커스를 돌려준다
        resolve(askDialog.returnValue !== "ok" ? null : name === null ? true : askName.value.trim());
      }, { once: true }));
    }
    askDialog.querySelector("form").addEventListener("submit", (e) => {
      if (document.getElementById("ask-field").hidden || askName.value.trim()) return;
      e.preventDefault();
      askError.textContent = "이름을 입력하세요.";
      askError.hidden = false;
      askName.setAttribute("aria-invalid", "true");
      askName.focus();
    });
    async function presetRequest(method, path, body) {
      // 성공하면 새 목록을 반영하고 true, 실패하면 요약에 사유를 띄우고 false.
      clearErrors();
      presetPending = true;
      try {
        const res = await fetch("/api/v1/collect/presets" + path, {
          method,
          headers: { "Content-Type": "application/json" },
          body: body && JSON.stringify(body),
        });
        const data = await res.json().catch(() => null);
        if (res.ok) { presets = data.presets; restoreRunPreset(Object.keys(presets)); return true; }
        if (res.status === 422) showValidation(data.detail || []);
        else showSummary(data?.problems?.[0] || "요청 실패: 서버 응답 " + res.status);
      } catch {
        showSummary("서버에 연결할 수 없어요. 잠시 후 다시 시도해 주세요.");
      } finally {
        presetPending = false;
      }
      return false;
    }
    presetSelect.addEventListener("change", async (e) => {
      e.stopPropagation();  // 폼의 onEdit가 안내 문구를 덮지 않게 한다
      const name = presetSelect.value;
      if (presetPending) { pick(picked); return; }
      if (!name && !settingsDialog.open) { pick(""); presetNote.textContent = ""; return; }
      if (JSON.stringify(payload()) !== loaded && !(await ask({
        title: "고친 내용을 덮을까요?", copy: "폼에서 고친 내용은 사라져요.", ok: "불러오기" }))) { pick(picked); return; }
      clearErrors();
      fill(name ? (name === DEFAULT ? defaults : presets[name]) : JSON.parse(baseline));
      refreshWords();
      loaded = JSON.stringify(payload());
      pick(name);
      presetNote.textContent = name ? `${name === DEFAULT ? "기본값" : `'${name}' 조건`}을 불러왔어요. 저장해야 다음 담기에 적용돼요.` : "";
    });
    presetSaveButton.addEventListener("click", async () => {
      if (presetPending) return;
      const name = await ask({ title: "조건 보관", copy: "보관만 하고, 실행 조건은 바뀌지 않아요.",
        ok: "보관", name: hasPreset(picked) ? picked : "" });
      if (!name) return;
      if (hasPreset(name) && !(await ask({ title: "같은 이름이 있어요", copy: `보관한 '${name}' 조건을 지금 조건으로 바꿀까요?`, ok: "바꾸기" }))) return;
      if (await presetRequest("PUT", "", { name, settings: payload() })) {
        loaded = JSON.stringify(payload());
        renderPresets(name);
        note.textContent = `'${name}' 이름으로 보관했어요. 다음 담기에 쓰려면 저장하세요.`;
        presetNote.textContent = "";
      }
    });
    presetDelete.addEventListener("click", async () => {
      if (presetPending) return;
      const name = picked;
      if (!(await ask({ title: "보관한 조건을 지울까요?", copy: `'${name}' 조건을 목록에서만 지워요.`, ok: "지우기", danger: true }))) return;
      if (await presetRequest("DELETE", "/" + encodeURIComponent(name))) {
        renderPresets("");
        presetNote.textContent = `'${name}' 조건을 지웠어요.`;
        presetSelect.focus({ preventScroll: true });
      }
    });
  }
})();
