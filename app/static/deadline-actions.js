// 저장한 공고 카드의 마감 확인 동작. 공고 담기와 마감 확인 화면이 함께 쓴다
function refreshDeadlines() {
  if (window.htmx) htmx.trigger(document.body, "deadlines-changed");
}
function ask(id, copy) {
  const dialog = document.getElementById(id + "-dialog");
  document.getElementById(id + "-copy").textContent = copy;
  dialog.returnValue = "";  // close()는 이전 값을 남기므로 비운다
  dialog.showModal();
  return new Promise((resolve) => dialog.addEventListener("close", () => resolve(dialog.returnValue === "ok"), { once: true }));
}
(function () {
  // 저장한 공고의 마감 확인, Notion 마감일 고치기, 마감 공고의 종료 처리와 삭제. 결과는 서버가 카드에 그리므로 목록을 다시 받는다
  let deadlineFocus = null;
  document.addEventListener("click", async (e) => {
    let button = e.target.closest(".deadline-check, .deadline-update, .deadline-end, .deadline-trash");
    if (!button || button.disabled) return;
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
        return document.dispatchEvent(new Event("jobs-stale"));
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
})();
