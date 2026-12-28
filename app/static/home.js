// 공고 담기 화면: 공고 링크 입력과 접수 목록
(function () {
  if (!document.getElementById("job-form")) return;  // 아래는 공고 붙여넣기 화면 전용
  const input = document.getElementById("url");
  const hint = document.getElementById("hint");
  const form = document.getElementById("job-form");
  const URL_RE = /https?:\/\/[^\s<>"']+/g;
  const BARE_RE = /^(?!(?!www\.)(?:[\p{L}\p{N}_-]+\.)+(?:js|jsx|tsx|json|html|css|hwp|hwpx|pdf|txt|doc|docx|xls|xlsx|ppt|pptx|csv|png|jpg|jpeg|gif)$)(?:\/\/)?(?:[\p{L}\p{N}_-]+\.)+\p{L}{2,}(?::\d+)?(?:[/?#]\S*)?$/iu;  // 프로토콜 없는 주소(wanted.co.kr/wd/1). Node.js, resume.pdf 같은 한 낱말은 뺀다(urls.py와 같은 목록)
  const isLink = (text) => /^https?:\/\//.test(text) || BARE_RE.test(text);
  // 입력칸에서 링크만 남긴다. 지금 보내거나 다시 붙일 링크는 뺀다
  const otherLinks = (urls) => input.value.split(/\s+/).filter((t) => isLink(t) && !urls.includes(t));

  // 왼쪽 단계 안내: 링크를 접수하면 2단계, 끝나면 3단계까지 채우고 2초 뒤 1단계로. 실패하면 2단계를 빨갛게 두고 다음 접수 때 되돌린다
  const steps = [...document.querySelectorAll("#submit-steps li")];
  const PHASES = {
    idle: ["is-active", "", ""],
    fetching: ["is-done", "is-active", ""],
    done: ["is-done", "is-done", "is-done"],
    failed: ["is-done", "is-failed", ""],
  };
  let phase = "idle";
  let submitFailed = false;
  let pending = 0;  // 접수 요청이 서버에 가는 중인 수. 이 동안 목록에 새 공고가 없어 끝난 것으로 오해하지 않는다
  let resetTimer = null;
  function setPhase(next) {
    phase = next;
    clearTimeout(resetTimer);
    steps.forEach((li, i) => {
      li.className = PHASES[next][i];
      if (PHASES[next][i] === "is-active" || PHASES[next][i] === "is-failed") li.setAttribute("aria-current", "step");
      else li.removeAttribute("aria-current");
    });
    if (next === "done") resetTimer = setTimeout(() => setPhase("idle"), 2000);
  }
  function syncSteps() {
    if (phase !== "fetching" || pending) return;
    if (document.querySelector("#jobs .job.processing")) return;
    setPhase(document.querySelector("#jobs .job")?.classList.contains("failed") ? "failed" : "done");
  }
  document.addEventListener("htmx:afterSwap", (e) => { if (e.detail.target.id === "jobs") syncSteps(); });
  if (steps.length && document.querySelector("#jobs .job.processing")) setPhase("fetching");  // 처리 중인 공고가 있는 채로 열었을 때

  function showHint(message, error = false) {
    hint.textContent = message;
    hint.dataset.error = String(error);
  }

  function refresh() {
    if (window.htmx) htmx.trigger(document.body, "job-submitted");
  }

  async function submitOne(url) {
    pending++;
    let failure = "";
    try {
      const res = await fetch("/api/v1/jobs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url }),
      });
      if (!res.ok) failure = "접수 실패: 서버 응답 " + res.status;
    } catch (e) {
      failure = "접수 실패: 서버에 연결할 수 없음";
    }
    if (failure) {
      submitFailed = true;
      showHint(failure, true);
      // 실패한 링크는 다시 보낼 수 있게 되돌린다. 그 사이 입력한 값은 지우지 않고 뒤에 붙인다
      input.value = [...input.value.split(/\s+/).filter((t) => t && t !== url), url].join(" ");
    }
    pending--;
    if (submitFailed && !pending) { submitFailed = false; setPhase("failed"); }  // 목록에 새 공고가 없어 단계가 멈추지 않게
    refresh();
  }

  function submitText(text) {
    if (input.disabled) return;
    const trimmed = (text || "").trim();
    if (!trimmed) return;
    const tokens = trimmed.split(/\s+/);
    const onlyLinks = tokens.every(isLink);
    // 글이 섞였으면 프로토콜 없는 것은 www.로 시작하거나 경로에 번호가 있을 때만 링크로 본다(Vue.js/React는 뺀다)
    const urls = tokens.flatMap((t) => t.match(URL_RE) ||
      (BARE_RE.test(t) && (onlyLinks || /^www\./i.test(t) || /[^/]\/.*\d/.test(t)) ? [t] : []));
    if (!urls.length) {
      if (window.matchMedia("(min-width: 481px)").matches) {
        showHint("공고 링크가 아니에요. 링크를 확인해 주세요.", true);
        return false;
      }
      urls.push(trimmed);
    }
    input.value = otherLinks(urls).join(" ");  // 접수에 실패해 남은 링크는 새로 붙여넣어도 지우지 않는다
    input.focus({ preventScroll: true });
    showHint(urls.length > 1 ? urls.length + "개 링크 접수" : "접수됨");
    setPhase("fetching");
    urls.forEach(submitOne);
  }

  input.addEventListener("paste", (e) => {
    const text = (e.clipboardData || window.clipboardData).getData("text");
    if (submitText(text) !== false) return e.preventDefault();
    // 링크가 아니면 입력칸에 그대로 붙인다. 다만 남아 있는 링크에 글이 붙어 깨지지 않게 안내만 한다
    const kept = input.value.slice(0, input.selectionStart) + input.value.slice(input.selectionEnd);
    if (kept.split(/\s+/).some(isLink)) e.preventDefault();
  });

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    submitText(input.value);
  });

  // 한글 조합 확정 Enter를 공고 접수로 처리하지 않는다.
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.isComposing) e.preventDefault();
  });

  // 실패한 공고 다시 보내기(481px 이상). 목록이 그대로인 접수 실패에는 버튼을 되살린다
  document.addEventListener("click", (e) => {
    const button = e.target.closest(".job-retry");
    if (!button || button.disabled) return;
    button.disabled = true;
    input.focus({ preventScroll: true });  // 목록이 다시 그려져도 포커스를 잃지 않게
    showHint("접수됨");
    setPhase("fetching");
    submitOne(button.dataset.url).then(() => { button.disabled = false; });
  });

  // 같은 결과로 목록을 다시 그려 키보드 포커스를 잃지 않도록 한다.
  let lastJobsHTML = null;
  document.addEventListener("htmx:beforeSwap", (e) => {
    if (e.detail.target.id !== "jobs" || e.detail.xhr.status !== 200) return;
    const html = e.detail.xhr.responseText;
    if (html === lastJobsHTML) e.detail.shouldSwap = false;
    else lastJobsHTML = html;
  });

  // 진행 중 공고 일괄 마감 확인: 결과는 서버가 그린다
  let sweepFocus = false;
  function refreshDeadlines() {
    if (window.htmx) htmx.trigger(document.body, "deadlines-changed");
  }
  document.addEventListener("click", async (e) => {
    const button = e.target.closest("#deadlines-check");
    if (!button || button.disabled) return;
    const error = document.getElementById("deadlines-error");
    button.disabled = true;
    error.hidden = true;
    try {
      const res = await fetch("/api/v1/deadlines/check", { method: "POST" });
      if (res.ok || res.status === 409) {  // 409: 다른 창에서 이미 시작했으니 그 진행 상황을 보여 준다
        sweepFocus = true;
        return refreshDeadlines();
      }
      const data = await res.json().catch(() => null);
      error.textContent = data?.problems?.[0] || "요청 실패: 서버 응답 " + res.status;
    } catch {
      error.textContent = "서버에 연결할 수 없어요. 잠시 후 다시 시도해 주세요.";
    }
    error.hidden = false;
    button.disabled = false;
    button.focus({ preventScroll: true });
  });
  // 실행 중 폴링은 진행 글자만 바꿔 포커스와 role="status" 요소를 그대로 둔다
  document.addEventListener("htmx:beforeSwap", (e) => {
    if (e.detail.target.id !== "deadlines" || e.detail.xhr.status !== 200) return;
    const now = document.querySelector("#deadlines [data-running]");
    const next = new DOMParser().parseFromString(e.detail.xhr.responseText, "text/html").querySelector("[data-running]");
    if (!now || !next) return;
    e.detail.shouldSwap = false;
    if (now.textContent !== next.textContent) now.textContent = next.textContent;
  });
  document.addEventListener("htmx:afterSwap", (e) => {
    if (e.detail.target.id !== "deadlines" || !sweepFocus) return;
    document.getElementById("deadlines-status").focus({ preventScroll: true });
    sweepFocus = false;
  });

  // 저장한 공고의 마감 확인, Notion 마감일 고치기, 마감 공고의 종료 처리와 삭제. 결과는 서버가 카드에 그리므로 목록을 다시 받는다
  let deadlineFocus = null;
  let bulkRunning = false;  // 모두 종료 처리 중. 개별 버튼과 목록 교체를 막는다
  let bulkResult = "";
  function ask(id, copy) {
    const dialog = document.getElementById(id + "-dialog");
    document.getElementById(id + "-copy").textContent = copy;
    dialog.returnValue = "";  // close()는 이전 값을 남기므로 비운다
    dialog.showModal();
    return new Promise((resolve) => dialog.addEventListener("close", () => resolve(dialog.returnValue === "ok"), { once: true }));
  }
  document.addEventListener("click", async (e) => {
    let button = e.target.closest(".deadline-check, .deadline-update, .deadline-end, .deadline-trash");
    if (!button || button.disabled || bulkRunning) return;
    let card = button.closest("[data-job-id]");
    const update = button.classList.contains("deadline-update");
    const close = button.matches(".deadline-end") ? "end" : button.matches(".deadline-trash") ? "trash" : null;
    if (close === "trash") {
      const title = card.querySelector(".job-title").textContent.trim();
      if (!(await ask("trash", `'${title}' 공고를 Notion 휴지통으로 보내요. 30일 안에는 복구할 수 있어요.`))) return;
      // 확인 창이 열린 사이에 목록이 다시 그려졌으면 새 카드의 버튼으로 이어 간다
      if (!card.isConnected) {
        card = document.querySelector(`[data-job-id="${card.dataset.jobId}"]`);
        button = card?.querySelector(".deadline-trash");
        if (!button) return;
      }
    }
    const label = button.textContent;
    const error = card.querySelector(".deadline-error");
    button.disabled = true;
    button.textContent = close ? "처리 중" : update ? "고치는 중" : "확인 중";
    error.hidden = true;
    try {
      const res = await fetch(`/api/v1/jobs/${card.dataset.jobId}/${close ? "close" : update ? "deadline" : "deadline-check"}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: close ? JSON.stringify({ action: close }) : update ? JSON.stringify({ deadline: button.dataset.deadline }) : undefined,
      });
      if (res.ok) {
        deadlineFocus = card.dataset.jobId;
        if (card.closest("#deadlines")) return refreshDeadlines();
        lastJobsHTML = null;  // 같은 HTML이어도 다시 그려 버튼 상태를 되돌린다
        return refresh();
      }
      const data = await res.json().catch(() => null);
      error.textContent = data?.problems?.[0] || "요청 실패: 서버 응답 " + res.status;
    } catch {
      error.textContent = "서버에 연결할 수 없어요. 잠시 후 다시 시도해 주세요.";
    }
    error.hidden = false;
    button.disabled = false;
    button.textContent = label;
  });
  document.addEventListener("htmx:afterSwap", (e) => {
    if (!["jobs", "deadlines"].includes(e.detail.target.id) || !deadlineFocus) return;
    // 다른 목록이 먼저 다시 그려졌으면 그 공고가 있는 목록을 기다린다
    const result = e.detail.target.querySelector(`[data-job-id="${deadlineFocus}"] .deadline-result`);
    if (!result) return;
    result.focus({ preventScroll: true });
    deadlineFocus = null;
  });

  // 마감 공고 모두 종료 처리: 기존 종료 처리를 한 건씩 차례로 부른다. 삭제는 일괄로 하지 않는다
  const pendingEnds = () => [...document.querySelectorAll("#deadlines .deadline-end:not(:disabled)")]
    .map((b) => b.closest("[data-job-id]").dataset.jobId);
  function showBulk(text) {
    const status = document.getElementById("deadlines-bulk");
    if (status) status.textContent = text;
    return status;
  }
  let locked = [];
  function lockDeadlineButtons() {
    const open = [...document.querySelectorAll("#deadlines-check, #deadlines-end-all, .deadline-actions button")].filter((b) => !b.disabled);
    open.forEach((b) => { b.disabled = true; });
    locked.push(...open);
  }
  // 처리 중에 다시 그려진 #jobs 버튼도 잠근다
  document.addEventListener("htmx:afterSwap", (e) => {
    if (e.detail.target.id === "jobs" && bulkRunning) lockDeadlineButtons();
  });
  window.addEventListener("beforeunload", (e) => {
    if (bulkRunning) e.preventDefault();  // 떠나면 남은 종료 처리가 멈춘다
  });
  document.addEventListener("click", async (e) => {
    const button = e.target.closest("#deadlines-end-all");
    if (!button || button.disabled || bulkRunning) return;
    const asked = pendingEnds();
    if (!asked.length || !(await ask("end-all", `마감된 ${asked.length}건의 Notion 지원 단계를 "종료"로 바꿔요. 원문 마감일이 다르면 마감일도 함께 고쳐요.`))) return;
    // 확인 창이 열린 사이에 목록이 바뀌었으면, 확인받은 공고 중 아직 남은 것만 처리한다
    const ids = pendingEnds().filter((id) => asked.includes(id));
    if (!ids.length) {
      showBulk("목록이 바뀌어 처리하지 않았어요. 다시 확인해 주세요.")?.focus({ preventScroll: true });
      return;
    }
    bulkRunning = true;
    lockDeadlineButtons();
    let done = 0, failed = 0, reason = "", disconnected = false;
    for (const id of ids) {
      const status = showBulk(`${done + failed + 1}/${ids.length}건 처리 중`);
      if (!done && !failed) status?.focus({ preventScroll: true });  // 잠근 버튼에서 포커스를 잃지 않게
      try {
        const res = await fetch(`/api/v1/jobs/${id}/close`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ action: "end" }),
        });
        if (res.ok) { done++; continue; }
        const data = await res.json().catch(() => null);
        reason ||= data?.problems?.[0] || "서버 응답 " + res.status;
        disconnected = res.status === 503;
      } catch {
        reason ||= "서버에 연결할 수 없어요.";
      }
      failed++;
      if (disconnected) break;
    }
    bulkRunning = false;
    locked.forEach((b) => { b.disabled = false; });
    locked = [];
    const left = ids.length - done - failed;
    bulkResult = `종료 처리 성공 ${done}건, 실패 ${failed}건` +
      (left ? `. Notion 연결이 끊겨 남은 ${left}건은 처리하지 않았어요.` : "") + (reason ? ` (${reason})` : "");
    showBulk(bulkResult);
    refreshDeadlines();
  });
  document.addEventListener("htmx:beforeSwap", (e) => {
    if (e.detail.target.id === "deadlines" && bulkRunning) e.detail.shouldSwap = false;  // 진행 표시와 잠금을 지킨다
  });
  document.addEventListener("htmx:afterSwap", (e) => {
    if (e.detail.target.id !== "deadlines" || !bulkResult) return;
    const status = showBulk(bulkResult);
    if (document.activeElement === document.body) status?.focus({ preventScroll: true });
    bulkResult = "";
  });

  // 다른 창에서 돌아오면 바로 붙여넣을 수 있도록 포커스 복귀
  window.addEventListener("focus", () => {
    if (!input.disabled && document.activeElement === document.body) input.focus({ preventScroll: true });
  });
})();
