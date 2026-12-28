function filterCareerGroups(event) {
  /* 선택한 분류의 카드만 보여 주고 전체 분류를 다시 표시할 수 있게 한다. */
  const button = event.target.closest("button[data-group]");
  if (!button) return;
  const selectedGroup = button.dataset.group;

  holdScroll(); // 목록을 줄이기 전에 높이를 잡아야 화면이 밀려 올라가지 않는다
  for (const filter of event.currentTarget.querySelectorAll("button[data-group]")) {
    filter.setAttribute("aria-pressed", filter === button);
  }
  for (const section of document.querySelectorAll(".career-groups section")) {
    section.hidden = selectedGroup !== "" && section.getAttribute("aria-labelledby") !== selectedGroup;
  }
  // 고른 분류의 제목이 화면 위로 지나갔으면 빈 화면이 보이지 않게 제목부터 보여 준다
  const section = selectedGroup && document.getElementById(selectedGroup).parentElement;
  if (section && section.getBoundingClientRect().top < document.querySelector(".topbar").offsetHeight) section.scrollIntoView();
}

document.querySelector(".career-filters").addEventListener("click", filterCareerGroups);
