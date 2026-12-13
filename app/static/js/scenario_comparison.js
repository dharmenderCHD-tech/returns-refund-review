const scenarioSelect = document.querySelector("#comparison-scenario");
const customerSelect = document.querySelector("#comparison-customer");
const messageInput = document.querySelector("#comparison-message");
const runButton = document.querySelector("#run-comparison");
const state = document.querySelector("#comparison-state");
const results = document.querySelector("#comparison-results");

function setState(message, kind = "") {
  state.textContent = message;
  state.className = `field-hint${kind ? ` ${kind}` : ""}`;
}

function addFact(container, label, value) {
  const item = document.createElement("div");
  const title = document.createElement("span");
  title.textContent = label;
  const detail = document.createElement("strong");
  detail.textContent = value || "Not recorded";
  item.append(title, detail);
  container.append(item);
}

function reviewLink(item) {
  const params = new URLSearchParams({
    order_id: item.order_id,
    scenario: scenarioSelect.value,
    scenario_case_id: item.case_id,
  });
  if (item.customer_unique_id) params.set("customer_unique_id", item.customer_unique_id);
  return `/review-request?${params}`;
}

function renderCase(item, index) {
  const card = document.createElement("article");
  card.className = "panel-card comparison-card";
  const header = document.createElement("div");
  header.className = "comparison-card-head";
  const heading = document.createElement("div");
  const title = document.createElement("h3");
  title.textContent = index === 0 ? "Scenario A" : "Scenario B";
  const orderId = document.createElement("div");
  orderId.className = "case-id";
  orderId.textContent = item.order_id;
  const category = document.createElement("div");
  category.className = "case-product";
  category.textContent = item.product_category || "Category unavailable";
  heading.append(title, orderId, category);
  const badge = document.createElement("span");
  badge.className = `status-pill decision-${item.outcome.toLowerCase()}`;
  badge.textContent = item.outcome.replaceAll("_", " ");
  header.append(heading, badge);
  const facts = document.createElement("div");
  facts.className = "comparison-facts";
  addFact(facts, "Category", item.product_category);
  addFact(facts, "Purchase date", item.purchase_date);
  addFact(facts, "Delivery date", item.delivery_date);
  addFact(facts, "Simulated request", item.evaluated_on);
  addFact(facts, "Policy version", item.policy_version);
  addFact(facts, "Customer", item.customer_unique_id);
  const reason = document.createElement("p");
  reason.className = "comparison-reason";
  reason.textContent = (item.reasons || []).join(" ");
  const clauses = document.createElement("div");
  clauses.className = "clause-list";
  (item.clauses || []).slice(0, 2).forEach((clause) => {
    const source = document.createElement("div");
    source.className = "clause-item";
    const citation = document.createElement("strong");
    citation.textContent = `§ ${clause.clause_key} ${clause.title}`;
    const body = document.createElement("p");
    body.textContent = clause.body;
    source.append(citation, body);
    clauses.append(source);
  });
  const link = document.createElement("a");
  link.className = "button button-secondary";
  link.href = reviewLink(item);
  link.textContent = "Review this order";
  card.append(header, facts, reason, clauses, link);
  return card;
}

function renderDifferences(cases) {
  const body = document.querySelector("#changed-inputs");
  body.replaceChildren();
  const differenceRows = [
    ["Delivery date", (item) => item.delivery_date || "Not recorded"],
    ["Product category", (item) => item.product_category || "Not recorded"],
    ["Simulated request date", (item) => item.evaluated_on],
    ["Rule result", (item) => item.outcome.replaceAll("_", " ")],
  ];
  let count = 0;
  if (cases.length >= 2) {
    differenceRows.forEach(([label, valueFor]) => {
      const firstValue = valueFor(cases[0]);
      const secondValue = valueFor(cases[1]);
      if (firstValue === secondValue) return;
      count += 1;
      const row = document.createElement("tr");
      [label, firstValue, secondValue, label === "Rule result" ? "Outcome differs" : "Input differs"].forEach((value) => {
        const cell = document.createElement("td");
        cell.textContent = value;
        row.append(cell);
      });
      body.append(row);
    });
  }
  if (!count) {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 4;
    cell.className = "table-empty";
    cell.textContent = cases.length >= 2
      ? "The paired cases have no differing values in these comparison fields."
      : "A paired comparison is unavailable for this selection.";
    row.append(cell);
    body.append(row);
  }
  document.querySelector("#changed-count").textContent = `${count} changed input${count === 1 ? "" : "s"}`;
}

function renderOptions(options) {
  const container = document.querySelector("#scenario-options");
  container.replaceChildren();
  options.forEach((item) => {
    const row = document.createElement("div");
    row.className = "scenario-option";
    const label = document.createElement("span");
    label.textContent = item.label;
    const link = document.createElement("a");
    link.className = "button button-secondary";
    link.href = reviewLink(item);
    link.textContent = `Review ${item.order_id}`;
    row.append(label, link);
    container.append(row);
  });
  if (!options.length) {
    const empty = document.createElement("p");
    empty.className = "empty-note";
    empty.textContent = "No individual cases are available for this scenario and customer.";
    container.append(empty);
  }
}

function renderComparison(data) {
  results.classList.remove("d-none");
  document.querySelector("#shared-message-preview").textContent = messageInput.value.trim();
  const provenance = data.policy_provenance;
  document.querySelector("#comparison-provenance").textContent = provenance
    ? `${provenance.simulation_name} v${provenance.simulation_version}, derived from ${provenance.base_policy_name} v${provenance.base_policy_version}. This is a fictional simulation, not an Olist seller policy.`
    : data.summary;
  const casesContainer = document.querySelector("#comparison-cases");
  casesContainer.replaceChildren();
  const cases = data.comparison_cases || [];
  if (cases.length) {
    cases.slice(0, 2).forEach((item, index) => casesContainer.append(renderCase(item, index)));
  } else {
    const unavailable = document.createElement("article");
    unavailable.className = "panel-card scenario-unavailable";
    const title = document.createElement("h2");
    title.textContent = data.title || "Comparison unavailable";
    const message = document.createElement("p");
    message.textContent = data.summary || "There are no comparable source records for this selection.";
    unavailable.append(title, message);
    casesContainer.append(unavailable);
  }
  renderDifferences(cases);
  renderOptions(data.cases || []);
  setState(data.summary, data.available ? "" : "text-warning");
}

async function loadCustomers() {
  try {
    const response = await fetch("/api/olist-customers");
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Unable to load Olist customers.");
    data.customers.forEach((customer) => {
      const option = document.createElement("option");
      option.value = customer.customer_unique_id;
      const location = [customer.customer_city, customer.customer_state].filter(Boolean).join(", ");
      option.textContent = `Customer ${customer.customer_unique_id} · ${location || "Location not recorded"} · ${customer.order_count} orders`;
      customerSelect.append(option);
    });
  } catch (error) {
    setState(error.message || "Unable to load Olist customers.", "text-danger");
  }
}

async function runComparison() {
  if (!messageInput.value.trim()) {
    setState("Enter a shared customer message before comparing.", "text-danger");
    messageInput.focus();
    return;
  }
  runButton.disabled = true;
  runButton.textContent = "Comparing…";
  setState("Evaluating available source records…");
  const params = new URLSearchParams({
    scenario: scenarioSelect.value,
    customer_message: messageInput.value.trim(),
  });
  if (customerSelect.value) params.set("customer_unique_id", customerSelect.value);
  try {
    const response = await fetch(`/api/scenario-options?${params}`);
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Unable to run this comparison.");
    renderComparison(data);
  } catch (error) {
    setState(error.message || "Unable to run this comparison.", "text-danger");
  } finally {
    runButton.disabled = false;
    runButton.textContent = "Run comparison";
  }
}

runButton.addEventListener("click", runComparison);
document.querySelector("#reset-comparison").addEventListener("click", () => {
  scenarioSelect.value = "delivery-date";
  customerSelect.value = "";
  messageInput.value = messageInput.defaultValue;
  results.classList.add("d-none");
  setState("Scenario results use actual Olist order facts and the explicitly fictional SIM-30D policy.");
  runComparison();
});

loadCustomers().then(runComparison);
