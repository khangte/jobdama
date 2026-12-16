// 자동 담기 화면: 결과 페이지 나누기, 담기 실행·중지, 담기 조건 폼
(function () {
  let saveSettings = null;  // 조건 폼이 있는 화면에서 아래 설정 블록이 채운다
  let settingsDirty = () => false;
  // #collect는 htmx가 통째로 교체하므로, 폼에 직접 달지 않고 문서에서 받아 이벤트의 현재 폼을 쓴다
  const collectDesktop = window.matchMedia("(min-width: 1100px)");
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
    // 번호와 이전·다음에 공통으로 쓰는 접근 가능한 버튼을 만든다.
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

  function renderCollectPagination() {
    // 폴링 조각 밖에 둔 페이지 상태를 현재 목록에 다시 적용한다.
    const root = document.getElementById("collect");
    if (!root) return;
    const scope = JSON.stringify([root.dataset.collectStatus, root.dataset.collectRun]);
    if (collectScope !== null && collectScope !== scope) collectPage = 1;
    collectScope = scope;
    const items = [...root.querySelectorAll("[data-collect-item]")];
    const host = root.querySelector("[data-collect-pagination]");
    if (!host) return;
    const focused = host.contains(document.activeElement) ? document.activeElement.dataset.collectFocus : null;
    if (!collectDesktop.matches) {
      items.forEach((item) => { item.hidden = false; });
      host.hidden = true;
      host.replaceChildren();
      return;
    }
    const pages = Math.max(1, Math.ceil(items.length / 10));
    collectPage = Math.max(1, Math.min(collectPage, pages));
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
    for (let page = Math.max(1, collectPage - 4); page <= Math.min(pages, collectPage + 4); page++) {
      const button = collectPageButton(String(page), page, `page-${page}`, false, page === collectPage);
      button.style.gridColumn = String(page - collectPage + 5);
      numbers.append(button);
    }
    nav.append(collectPageButton("이전", collectPage - 1, "prev", collectPage === 1), numbers,
      collectPageButton("다음", collectPage + 1, "next", collectPage === pages));
    host.replaceChildren(info, nav);
    host.hidden = false;
    if (focused) focusCollectPage(host, focused);
  }

  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-collect-page]");
    if (!button || button.disabled || !collectDesktop.matches) return;
    const next = Number(button.dataset.collectPage);
    if (next === collectPage) return;
    collectPage = next;
    renderCollectPagination();
  });
  let historyOpen = false;
  // 사유를 고르거나 풀면 바뀐 목록이 화면 밖에 있으므로, 교체 뒤 목록 쪽으로 옮기고 포커스도 그리로 보낸다
  let reasonJump = false;
  document.addEventListener("click", (event) => {
    if (event.target.closest?.(".skip-reasons a, .reason-note a")) reasonJump = true;
  });
  document.addEventListener("htmx:beforeSwap", (event) => {
    if (event.detail.target?.id !== "collect") return;
    collectPageFocus = document.activeElement.closest?.(".collect-pagination")
      ? document.activeElement.dataset.collectFocus : null;
    historyOpen = Boolean(document.querySelector(".run-history")?.open);  // 2초 폴링 교체에도 펼친 기록을 유지
  });
  document.addEventListener("htmx:afterSwap", (event) => {
    if (event.target.id !== "collect" && event.detail.target?.id !== "collect") return;
    renderCollectPagination();
    const history = document.querySelector(".run-history");
    if (history) history.open = historyOpen;
    restoreRunPreset();
    if (reasonJump) {
      reasonJump = false;
      const spot = document.querySelector(".reason-note") || document.querySelector('.filter-list [aria-current="page"]');
      spot?.focus({ preventScroll: true });
      spot?.closest(".run-results")?.scrollIntoView({ block: "start", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    }
    if (collectPageFocus && document.activeElement === document.body) {
      const host = document.querySelector("[data-collect-pagination]");
      if (host && !host.hidden) focusCollectPage(host, collectPageFocus);
    }
    collectPageFocus = null;
  });
  collectDesktop.addEventListener("change", renderCollectPagination);
  renderCollectPagination();

  // 실행 조건: 보관한 조건으로 이번 실행만 돌린다. 2초 폴링 교체에도 고른 값을 유지한다
  let runPreset = "";
  function cronLine() {
    // cron은 %를 줄바꿈으로 읽어 \%로, 셸 작은따옴표 안의 '는 '\''로 바꾼다
    const body = JSON.stringify({ preset: runPreset }).replace(/'/g, "'\\''").replace(/%/g, "\\%");
    return `30 9 * * * curl -fsS -X POST ${location.origin}/api/v1/collect -H 'Content-Type: application/json' -d '${body}'`;
  }
  function restoreRunPreset(names) {
    // names를 주면 목록을 다시 그린다. 실행 중(잠김)에는 서버가 그린 값을 그대로 둔다
    const select = document.getElementById("run-preset");
    if (!select || select.disabled) return;
    if (names) select.replaceChildren(new Option("현재 설정", ""), ...names.map((name) => new Option(name, name)));
    select.value = [...select.options].some((o) => o.value === runPreset) ? runPreset : "";
    runPreset = select.value;
    const cron = document.getElementById("run-cron");
    cron.hidden = !runPreset;
    cron.title = runPreset ? cronLine() : "";
  }
  restoreRunPreset();
  document.addEventListener("change", (e) => {
    if (e.target.id !== "run-preset") return;
    runPreset = e.target.value;
    restoreRunPreset();
  });
  document.addEventListener("click", async (e) => {
    const button = e.target.closest("#run-cron");
    if (!button) return;
    try {
      await navigator.clipboard.writeText(cronLine());
      button.textContent = "복사했어요";
    } catch {
      button.textContent = "복사 실패";
    }
    setTimeout(() => { button.textContent = "cron 복사"; }, 2000);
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
          body: JSON.stringify({ dry_run: dryRun, trigger: "screen", ...(preset && { preset }) }),
        });
        if (res.status === 202) {
          collectPage = 1;
          started = true;  // 조각 교체가 버튼 상태를 정한다
          return window.htmx && htmx.trigger(document.body, "collect-started");
        }
        errorMessage = { 404: "보관한 조건을 찾지 못했어요. 목록을 다시 확인하세요.", 409: "이미 담는 중이에요.", 503: "Notion이 연결되지 않았어요." }[res.status] || "요청 실패: 서버 응답 " + res.status;
      }
    } catch {
      errorMessage = "서버에 연결할 수 없어요. 잠시 후 다시 시도해 주세요.";
    } finally {
      collectPending = false;
      // 새 조각의 실행 중·미연결 상태는 유지하고, 직접 잠근 원래 버튼만 복구한다.
      if (!started && document.getElementById("collect-run") === runButton) runButton.disabled = false;
    }
    // 저장·실행을 기다리는 동안 필터나 폴링으로 교체된 현재 조각에 표시한다.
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
  // 제외·실패한 공고를 선별 없이 공고 담기 경로로 다시 보낸다
  document.addEventListener("click", async (e) => {
    const button = e.target.closest("[data-retry-url]");
    if (!button || button.disabled) return;
    const label = button.querySelector("[data-retry-label]") || button;
    button.disabled = true;
    try {
      const res = await fetch("/api/v1/jobs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: button.dataset.retryUrl }),
      });
      if (res.ok) {
        label.textContent = "공고 담기에 접수했어요";
        return;
      }
      label.textContent = "다시 시도 (서버 응답 " + res.status + ")";
    } catch {
      label.textContent = "다시 시도 (서버 연결 실패)";
    }
    button.disabled = false;
  });
  const settingsForm = document.getElementById("settings-form");
  if (settingsForm) {
    const settingsPanel = document.getElementById("collect-settings");
    const settingsToggle = document.getElementById("collect-settings-toggle");
    function openSettingsPanel() {
      // 접힌 조건을 다시 보여 주고 토글 상태를 맞춘다.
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
    document.querySelector('a[href="#settings-form"]').addEventListener("click", openSettingsPanel);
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
    // select는 그대로 두어 저장·불러오기·모바일 화면이 지금처럼 select 값을 쓴다.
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
        max_per_site: field("max_per_site").value,  // 문자열 그대로 보내 2.5·2e1도 서버가 거른다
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
        if (settingsForm.querySelector('#words-details [aria-invalid="true"]')) document.getElementById("words-details").open = true;
        const group = first.closest("[data-filter-group]");
        if (group) openFilter(group);
        // 태블릿 이상에서는 select가 숨어 있어 상자 안 고른 항목으로 포커스를 옮긴다
        const target = first.matches("fieldset") ? first.querySelector("input") : first;
        (target.offsetParent ? target : settingsForm.querySelector(`input[name="pick-${target.name}"]:checked`) || target).focus();
      }
    }

    let baseline = JSON.stringify(payload());  // 마지막으로 불러오거나 저장한 값

    function refreshWords() {
      // 접힌 영역에서도 현재 단어 개수를 확인하게 한다.
      const title = words(field("title_exclude_words").value).length;
      const body = words(field("body_signal_words").value).length;
      document.getElementById("words-counts").textContent =
        `공고명 제외 ${title}개 · ${body ? `본문 신호 ${body}개` : "본문 신호 검사 안 함"}`;
      document.getElementById("words-counts-wide").textContent =
        `공고명 제외 ${title}개 · ${body ? `본문 신호 ${body}개` : "본문 신호 검사 안 함"}`;
      updateBar();
    }

    function updateBar() {
      // 접힌 조건 줄에 지금 값을 요약한다. 무관(빈 값)인 조건은 뺀다
      const pick = (name) => { const text = field(name).selectedOptions[0]?.textContent || ""; return text === "무관" ? "" : text; };
      const career = [pick("career_min"), pick("career_max")].filter(Boolean).join(" ~ ");
      const sites = settingsForm.querySelectorAll('input[name="sites"]:checked').length;
      const parts = [words(field("keywords").value).join(", "), pick("job"), [pick("region"), field("region_words").value.trim()].filter(Boolean).join(" "), career,
        pick("education"), pick("employment"), pick("salary"), `${sites}개 사이트`].filter(Boolean);
      document.getElementById("settings-bar-text").textContent = [...new Set(parts)].join(" · ");
      document.getElementById("settings-bar-dirty").hidden = !settingsDirty();
    }

    let saving = null;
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
        controls.forEach((control) => { control.disabled = false; });
        if (res.ok) {
          fill(data.settings);
          if (picked in presets && !(await presetRequest("PUT", "", { name: picked, settings: data.settings }))) {
            showSummary("현재 조건은 저장했지만 보관한 조건은 저장하지 못했어요. 다시 저장해 주세요.");
            return false;
          }
          baseline = loaded = JSON.stringify(payload());
          refreshWords();
          document.getElementById("settings-problem")?.remove();
          note.textContent = picked in presets
            ? `현재 조건과 '${picked}' 조건을 저장했어요. 다음 담기부터 적용돼요.`
            : "저장했어요. 다음 담기부터 적용돼요.";
          presetNote.textContent = "";
          return true;
        }
        if (res.status === 422) {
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

    settingsForm.addEventListener("submit", (e) => {
      e.preventDefault();
      saveSettings();
    });
    const onEdit = () => {
      refreshFilterValues();
      refreshWords();
      note.textContent = settingsDirty() ? "저장하지 않은 변경이 있어요. 담기 실행 시 함께 저장돼요." : "";
      presetNote.textContent = "";
    };
    settingsForm.addEventListener("input", onEdit);
    settingsForm.addEventListener("change", onEdit);

    document.getElementById("defaults-button").addEventListener("click", () => {
      clearErrors();
      fill(JSON.parse(document.getElementById("settings-defaults").textContent));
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
    function pick(name) {
      picked = name in presets || name === DEFAULT ? name : "";
      presetSelect.value = picked;
      presetDelete.hidden = !(picked in presets);
    }
    function renderPresets(selected) {
      const group = document.createElement("optgroup");
      group.label = "보관한 조건";
      group.append(...Object.keys(presets).map((name) => new Option(name, name)));
      presetSelect.replaceChildren(new Option("고르세요", ""), new Option("기본값", DEFAULT), ...(group.children.length ? [document.createElement("hr"), group] : []));
      pick(selected);
    }
    const askDialog = document.getElementById("ask-dialog");
    const askName = document.getElementById("ask-name");
    const askError = document.getElementById("ask-error");
    function ask({ title, copy, ok, danger = false, name = null }) {
      // 모달로 묻는다. 확인이면 true(이름 칸이 있으면 이름), 취소·Esc면 null.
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
      }
      return false;
    }
    presetSelect.addEventListener("change", async (e) => {
      e.stopPropagation();  // 폼의 onEdit가 안내 문구를 덮지 않게 한다
      const name = presetSelect.value;
      if (!name) { pick(""); presetNote.textContent = ""; return; }
      if (JSON.stringify(payload()) !== loaded && !(await ask({
        title: "고친 내용을 덮을까요?", copy: "폼에서 고친 내용은 사라져요.", ok: "불러오기" }))) { pick(picked); return; }
      clearErrors();
      fill(name === DEFAULT ? JSON.parse(document.getElementById("settings-defaults").textContent) : presets[name]);
      refreshWords();
      loaded = JSON.stringify(payload());
      pick(name);
      presetNote.textContent = `${name === DEFAULT ? "기본값" : `'${name}' 조건`}을 불러왔어요. 저장해야 다음 담기에 적용돼요.`;
    });
    document.getElementById("preset-save").addEventListener("click", async () => {
      const name = await ask({ title: "조건 보관", copy: "보관만 하고, 실행 조건은 바뀌지 않아요.",
        ok: "보관", name: picked in presets ? picked : "" });
      if (!name) return;
      if (presets[name] && !(await ask({ title: "같은 이름이 있어요", copy: `보관한 '${name}' 조건을 지금 조건으로 바꿀까요?`, ok: "바꾸기" }))) return;
      if (await presetRequest("PUT", "", { name, settings: payload() })) {
        loaded = JSON.stringify(payload());
        renderPresets(name);
        note.textContent = `'${name}' 이름으로 보관했어요. 다음 담기에 쓰려면 저장하세요.`;
        presetNote.textContent = "";
      }
    });
    presetDelete.addEventListener("click", async () => {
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
