// 모든 화면 공통: Notion 연결 상태 버튼, popover, 연결/해제 dialog.
// htmx가 뒤로 가기에서 body를 다시 그리고 #collect를 교체하므로, 문서에서 받아 그때의 요소를 찾아 쓴다
(function () {
  const $ = (id) => document.getElementById(id);
  let connectOpener = null;
  let stale = false;  // 연결 상태가 바뀌었는데 새로고침을 취소한 상태
  function closePopover() {
    const popover = $("connection-popover");
    if (popover) popover.hidden = true;
    $("status-button").setAttribute("aria-expanded", "false");
  }
  function openConnect(opener) {
    connectOpener = opener;
    $("connect-error").hidden = true;
    $("connect-dialog").showModal();
    $("token").focus();
  }
  // 저장하지 않은 조건이 있으면 새로고침 경고를 취소할 수 있다. 그때는 상태 버튼으로 다시 새로고침한다
  function reloadForNotion() {
    stale = true;
    $("status-label").textContent = "새로고침해 주세요";
    window.location.reload();
  }
  async function recheck(button) {
    const error = button.closest(".connection-form, .popover").querySelector(".error");
    button.disabled = true;
    error.hidden = true;
    try {
      const res = await fetch("/api/v1/recheck", { method: "POST" });
      if (!res.ok) throw new Error();
      reloadForNotion();
    } catch {
      button.disabled = false;
      error.textContent = "연결을 점검하지 못했어요. 잠시 후 다시 시도해 주세요.";
      error.hidden = false;
      error.focus();
    }
  }
  document.addEventListener("click", (e) => {
    const button = e.target.closest("button");
    const popover = $("connection-popover");
    if (!e.target.closest(".status-wrap")) closePopover();
    if (!button) return;
    if (button.matches("#status-button, #connect-open, .composer-connect, [data-open-connect]")) {
      if (stale) return window.location.reload();
      if ($("connect-dialog")) return openConnect(button);
      popover.hidden = !popover.hidden;
      button.setAttribute("aria-expanded", String(!popover.hidden));
      if (!popover.hidden) $("disconnect-open").focus();
    } else if (button.id === "disconnect-open") {
      closePopover();
      $("disconnect-error").hidden = true;
      $("disconnect-dialog").showModal();
    } else if (button.dataset.close) {
      $(button.dataset.close).close();
    } else if (button.id === "token-toggle") {
      const token = $("token");
      const show = token.type === "password";
      token.type = show ? "text" : "password";
      button.textContent = show ? "숨기기" : "표시";
      button.setAttribute("aria-pressed", String(show));
    } else if (button.id === "recheck") {
      recheck(button);
    }
  });
  document.addEventListener("keydown", (e) => {
    const popover = $("connection-popover");
    if (e.key === "Escape" && popover && !popover.hidden) {
      closePopover();
      $("status-button").focus();
    }
  });
  document.addEventListener("focusin", (e) => {
    const popover = $("connection-popover");
    if (popover && !popover.hidden && !e.target.closest(".status-wrap")) closePopover();
  });
  // dialog의 cancel, close는 버블링하지 않아 캡처 단계에서 받는다
  document.addEventListener("cancel", (e) => {
    if (e.target.matches("dialog") && e.target.querySelector('[aria-busy="true"]')) e.preventDefault();
  }, true);
  document.addEventListener("close", (e) => {
    if (e.target.id === "connect-dialog") {
      e.target.querySelector("form").reset();
      $("token").type = "password";
      $("token-toggle").textContent = "표시";
      $("token-toggle").setAttribute("aria-pressed", "false");
      // 연 버튼이 htmx 교체로 사라졌으면 상태 버튼으로
      (connectOpener?.isConnected ? connectOpener : $("status-button")).focus({ preventScroll: true });
    }
    if (e.target.id === "disconnect-dialog") $("status-button").focus({ preventScroll: true });
  }, true);
  document.addEventListener("submit", async (e) => {
    const notionForm = e.target;
    if (!notionForm.matches("form[data-notion-action]")) return;
    e.preventDefault();
    if (notionForm.getAttribute("aria-busy") === "true") return;
    const connecting = notionForm.dataset.notionAction === "connect";
    const errorBox = $(connecting ? "connect-error" : "disconnect-error");
    const values = Object.fromEntries(Array.from(new FormData(notionForm), ([key, value]) => [key, value.trim()]));
    errorBox.hidden = true;
    if (connecting && Object.values(values).some((value) => !value || /\s/.test(value))) {
      errorBox.textContent = "토큰과 DB 링크 또는 ID를 공백 없이 입력해 주세요.";
      errorBox.hidden = false;
      errorBox.focus();
      return;
    }
    const controls = notionForm.querySelectorAll("input, button");
    const submit = notionForm.querySelector('[type="submit"]');
    const label = submit.textContent;
    notionForm.setAttribute("aria-busy", "true");
    controls.forEach((control) => { control.disabled = true; });
    submit.textContent = connecting ? "연결 확인 중…" : "해제 중…";
    try {
      const res = await fetch(notionForm.action, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: connecting ? JSON.stringify(values) : undefined,
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(data.problems?.join(", ") || (res.status === 422
          ? "입력값을 확인해 주세요. 토큰과 DB 링크 또는 ID는 공백 없이 입력해 주세요."
          : "요청 실패: 서버 응답 " + res.status));
      }
      notionForm.reset();
      notionForm.closest("dialog").close();
      reloadForNotion();
    } catch (error) {
      errorBox.textContent = error instanceof TypeError ? "서버에 연결할 수 없어요. 잠시 후 다시 시도해 주세요." : error.message;
      errorBox.hidden = false;
      errorBox.focus();
    } finally {
      notionForm.removeAttribute("aria-busy");
      controls.forEach((control) => { control.disabled = false; });
      submit.textContent = label;
    }
  });
})();

// 목록이 줄어도 화면이 밀려 올라가지 않게, 지금 보는 위치까지 페이지 높이를 남긴다. 위로 올라가면 남는 높이도 함께 줄어든다.
function holdScroll() {
  const main = document.querySelector("main");
  const rest = document.body.offsetHeight - main.offsetHeight;
  main.style.minHeight = `${Math.ceil(scrollY + innerHeight - rest)}px`;
}

addEventListener("scroll", () => {
  if (document.querySelector("main")?.style.minHeight) holdScroll();
}, { passive: true });
