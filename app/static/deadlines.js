// 마감 확인 화면: 진행 중 공고 일괄 확인과 모두 종료 처리
(function () {
  // 진행 중 공고 일괄 마감 확인: 결과는 서버가 그린다
  let sweepFocus = false;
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
  document.addEventListener("click", async (e) => {
    const button = e.target.closest("#deadlines-stop");
    if (!button || button.disabled) return;
    const error = document.getElementById("deadlines-error");
    button.disabled = true;
    error.hidden = true;
    try {
      const res = await fetch("/api/v1/deadlines/stop", { method: "POST" });
      if (res.ok || res.status === 409) {  // 409: 그 사이 끝났으니 결과를 보여 준다
        button.textContent = "중지하는 중";
        sweepFocus = true;
        return refreshDeadlines();
      }
      error.textContent = "중지하지 못했어요: 서버 응답 " + res.status;
    } catch {
      error.textContent = "서버에 연결할 수 없어요. 잠시 후 다시 시도해 주세요.";
    }
    error.hidden = false;
    button.disabled = false;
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
    if (e.detail.target.id !== "deadlines" || !sweepFocus || !e.detail.xhr.responseText.includes('id="deadlines-status"')) return;
    document.getElementById("deadlines-status").focus({ preventScroll: true });
    sweepFocus = false;
  });

  // 마감 공고 모두 종료 처리: 기존 종료 처리를 한 건씩 차례로 부른다. 삭제는 일괄로 하지 않는다
  const pendingEnds = () => [...document.querySelectorAll("#deadlines .deadline-end:not(:disabled)")]
    .map((b) => b.closest("[data-job-id]").dataset.jobId);
  function showBulk(text) {
    const status = document.getElementById("deadlines-bulk");
    if (status) status.textContent = text;
    return status;
  }
  let bulkRunning = false;  // 모두 종료 처리 중. 목록 교체를 막는다
  let bulkResult = "";
  let locked = [];
  function lockDeadlineButtons() {
    const open = [...document.querySelectorAll("#deadlines-check, #deadlines-end-all, .deadline-actions button")].filter((b) => !b.disabled);
    open.forEach((b) => { b.disabled = true; });
    locked.push(...open);
  }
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
})();
