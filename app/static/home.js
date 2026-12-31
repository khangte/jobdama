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

  // 저장한 공고 카드를 확인하거나 처리하면(deadline-actions.js) 목록을 다시 받는다. 같은 HTML이어도 다시 그려 버튼 상태를 되돌린다
  document.addEventListener("jobs-stale", () => {
    lastJobsHTML = null;
    refresh();
  });

  // 다른 창에서 돌아오면 바로 붙여넣을 수 있도록 포커스 복귀
  window.addEventListener("focus", () => {
    if (!input.disabled && document.activeElement === document.body) input.focus({ preventScroll: true });
  });
})();
