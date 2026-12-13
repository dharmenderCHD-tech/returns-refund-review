const policyRows = [...document.querySelectorAll(".policy-row")];
const policySearch = document.querySelector("#policy-search");
const emptyMessage = document.querySelector("#policy-empty");
let activePolicyFilter = "all";

function showPolicy(row) {
  policyRows.forEach((item) => {
    const active = item === row;
    item.classList.toggle("selected", active);
    item.setAttribute("aria-pressed", String(active));
  });
  document.querySelectorAll("[data-policy-detail]").forEach((detail) => {
    detail.classList.toggle("d-none", detail.dataset.policyDetail !== row.dataset.policyId);
  });
}

function filterPolicies() {
  const search = policySearch.value.trim().toLowerCase();
  let visible = 0;
  policyRows.forEach((row) => {
    const statusMatches = activePolicyFilter === "all" || row.dataset.policyStatus === activePolicyFilter;
    const textMatches = !search || row.dataset.search.includes(search);
    const show = statusMatches && textMatches;
    row.classList.toggle("d-none", !show);
    if (show) visible += 1;
  });
  emptyMessage.classList.toggle("d-none", visible > 0);
  if (visible && !policyRows.some((row) => !row.classList.contains("d-none") && row.classList.contains("selected"))) {
    showPolicy(policyRows.find((row) => !row.classList.contains("d-none")));
  } else if (!visible) {
    document.querySelectorAll("[data-policy-detail]").forEach((detail) => detail.classList.add("d-none"));
  }
}

policyRows.forEach((row) => row.addEventListener("click", () => showPolicy(row)));
policySearch.addEventListener("input", filterPolicies);
document.querySelectorAll("[data-status-filter]").forEach((button) => {
  button.addEventListener("click", () => {
    activePolicyFilter = button.dataset.statusFilter;
    document.querySelectorAll("[data-status-filter]").forEach((item) => {
      const active = item === button;
      item.classList.toggle("active", active);
      item.setAttribute("aria-pressed", String(active));
    });
    filterPolicies();
  });
});
