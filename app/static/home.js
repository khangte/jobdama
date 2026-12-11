// 공고 담기 화면: 공고 링크 입력과 접수 목록
(function () {
  if (!document.getElementById("job-form")) return;  // 아래는 공고 붙여넣기 화면 전용
  const input = document.getElementById("url");
  const hint = document.getElementById("hint");
  const form = document.getElementById("job-form");
  const URL_RE = /https?:\/\/[^\s<>"']+/g;

  function showHint(message, error = false) {
    hint.textContent = message;
    hint.dataset.error = String(error);
  }

  function refresh() {
    if (window.htmx) htmx.trigger(document.body, "job-submitted");
  }

  async function submitOne(url) {
    try {
      const res = await fetch("/api/v1/jobs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url }),
      });
      if (!res.ok) showHint("접수 실패: 서버 응답 " + res.status, true);
    } catch (e) {
      showHint("접수 실패: 서버에 연결할 수 없음", true);
    }
    refresh();
  }

  function submitText(text) {
    if (input.disabled) return;
    const trimmed = (text || "").trim();
    if (!trimmed) return;
    const urls = trimmed.match(URL_RE) || [trimmed];
    input.value = "";
    input.focus({ preventScroll: true });
    showHint(urls.length > 1 ? urls.length + "개 링크 접수" : "접수됨");
    urls.forEach(submitOne);
  }

  input.addEventListener("paste", (e) => {
    const text = (e.clipboardData || window.clipboardData).getData("text");
    e.preventDefault();
    submitText(text);
  });

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    submitText(input.value);
  });

  // 한글 조합 확정 Enter를 공고 접수로 처리하지 않는다.
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.isComposing) e.preventDefault();
  });

  // 같은 결과로 목록을 다시 그려 키보드 포커스를 잃지 않도록 한다.
  let lastJobsHTML = null;
  document.addEventListener("htmx:beforeSwap", (e) => {
    if (e.detail.target.id !== "jobs" || e.detail.xhr.status !== 200) return;
    const html = e.detail.xhr.responseText;
    if (html === lastJobsHTML) e.detail.shouldSwap = false;
    else lastJobsHTML = html;
  });

  // 저장한 공고의 마감 확인과 Notion 마감일 고치기. 결과는 서버가 카드에 그리므로 목록을 다시 받는다
  let deadlineFocus = null;
  document.addEventListener("click", async (e) => {
    const button = e.target.closest(".deadline-check, .deadline-update");
    if (!button || button.disabled) return;
    const card = button.closest("[data-job-id]");
    const update = button.classList.contains("deadline-update");
    const label = button.textContent;
    const error = card.querySelector(".deadline-error");
    button.disabled = true;
    button.textContent = update ? "고치는 중" : "확인 중";
    error.hidden = true;
    try {
      const res = await fetch(`/api/v1/jobs/${card.dataset.jobId}/${update ? "deadline" : "deadline-check"}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: update ? JSON.stringify({ deadline: button.dataset.deadline }) : undefined,
      });
      if (res.ok) {
        deadlineFocus = card.dataset.jobId;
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
    if (e.detail.target.id !== "jobs" || !deadlineFocus) return;
    document.querySelector(`[data-job-id="${deadlineFocus}"] .deadline-result`)?.focus({ preventScroll: true });
    deadlineFocus = null;
  });

  // 다른 창에서 돌아오면 바로 붙여넣을 수 있도록 포커스 복귀
  window.addEventListener("focus", () => {
    if (!input.disabled && document.activeElement === document.body) input.focus({ preventScroll: true });
  });
})();
