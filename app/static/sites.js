// 분류 버튼: 고른 분류만 보여 주고, "전체"는 모두 보여 준다.
document.querySelector(".career-filters").addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  holdScroll(); // 목록을 줄이기 전에 높이를 잡아야 화면이 밀려 올라가지 않는다
  for (const other of event.currentTarget.querySelectorAll("button")) other.setAttribute("aria-pressed", other === button);
  for (const section of document.querySelectorAll(".career-groups section")) {
    section.hidden = button.dataset.group !== "" && section.getAttribute("aria-labelledby") !== button.dataset.group;
  }
});
