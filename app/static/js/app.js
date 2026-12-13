const form = document.querySelector("#review-form");
const csrfToken = document.querySelector('meta[name="csrf-token"]').content;
const orderInput = document.querySelector("#order-id");
const suggestions = document.querySelector("#order-suggestions");
const orderSearchStatus = document.querySelector("#order-search-status");
const customerMessage = document.querySelector("#customer-message");
const responseInput = document.querySelector("#final-response");
const outcomeSelect = document.querySelector("#review-outcome");
const saveButtons = [
  document.querySelector("#save-recommendation"),
  document.querySelector("#save-outcome"),
];
let activeReview = null;
let searchTimer = null;
let searchController = null;
let responseOptimizationController = null;
let activeOption = -1;

const scenario = {
  id: form.dataset.scenarioId || null,
  caseId: form.dataset.scenarioCaseId || null,
  customerId: form.dataset.customerUniqueId || null,
};

function setAlert(element, message, kind = "") {
  element.textContent = message;
  element.className = `inline-alert${kind ? ` ${kind}` : ""}`;
  element.classList.remove("d-none");
}

function hideAlert(element) {
  element.classList.add("d-none");
}

function addFact(container, label, value) {
  const item = document.createElement("div");
  item.className = "fact-item";
  const heading = document.createElement("span");
  heading.textContent = label;
  const content = document.createElement("strong");
  content.textContent = value || "Not recorded";
  item.append(heading, content);
  container.append(item);
}

function renderOrder(order) {
  const container = document.querySelector("#order-card");
  container.replaceChildren();
  const facts = order.source === "olist"
    ? [
      ["Order ID", order.order_id],
      ["Order status", order.order_status],
      ["Customer ID", order.customer_unique_id],
      ["Customer city", order.customer_city],
      ["Customer state", order.region],
      ["Product category", order.product_category],
      ["Purchase date", order.purchase_date],
      ["Delivered", order.delivery_date],
      ["Item condition", "Assumed unused (simulation)"],
      ["Channel", "Not recorded in Olist"],
      ["Order value", "Not recorded in Olist"],
    ]
    : [
      ["Order ID", order.order_id],
      ["Customer", order.customer_name],
      ["Product", order.product_name],
      ["Category", order.product_category],
      ["Purchase date", order.purchase_date],
      ["Delivered", order.delivery_date],
      ["Region / channel", `${order.region} / ${order.channel}`],
      ["Item condition", order.item_condition],
      ["Order value", order.order_total ? `$${order.order_total}` : null],
    ];
  facts.forEach(([label, value]) => addFact(container, label, value));
}

function renderPolicy(data) {
  const policy = data.policy;
  const summary = document.querySelector("#policy-summary");
  summary.replaceChildren();
  if (policy) {
    const name = document.createElement("strong");
    name.textContent = `${policy.name} · v${policy.version}`;
    summary.append(name);
    [policy.region && `${policy.region} / ${policy.channel}`, policy.return_window_days && `${policy.return_window_days}-day window`]
      .filter(Boolean)
      .forEach((value) => {
        const chip = document.createElement("span");
        chip.className = "policy-chip";
        chip.textContent = value;
        summary.append(chip);
      });
    document.querySelector("#policy-version-badge").textContent = `v${policy.version}`;
    document.querySelector("#policy-effective").textContent =
      `Effective ${policy.effective_from}${policy.effective_to ? ` – ${policy.effective_to}` : " onward"}`;
  } else {
    const message = document.createElement("span");
    message.textContent = data.policy_message || "No applicable policy was selected.";
    summary.append(message);
    document.querySelector("#policy-version-badge").textContent = data.policy_status || "No policy";
    document.querySelector("#policy-effective").textContent = "";
  }

  const visibleClauses = document.querySelector("#evidence-list");
  const additionalClauses = document.querySelector("#evidence-extra");
  visibleClauses.replaceChildren();
  additionalClauses.replaceChildren();
  (data.clauses || []).forEach((clause, index) => {
    const item = document.createElement("article");
    item.className = "clause-item";
    const title = document.createElement("strong");
    title.textContent = `§ ${clause.clause_key} ${clause.title}`;
    const body = document.createElement("p");
    body.textContent = clause.body;
    item.append(title, body);
    (index < 2 ? visibleClauses : additionalClauses).append(item);
  });
  if (!data.clauses?.length) {
    const empty = document.createElement("p");
    empty.className = "empty-note";
    empty.textContent = "No supporting clauses were retrieved for this policy match.";
    visibleClauses.append(empty);
  }
  const details = document.querySelector("#evidence-details");
  details.classList.toggle("d-none", (data.clauses || []).length <= 2);
  document.querySelector("#evidence-count").textContent = `${Math.max(0, data.clauses.length - 2)} more`;
}

function renderReasons(reasons) {
  const list = document.querySelector("#decision-reasons");
  list.replaceChildren();
  (reasons || []).forEach((reason) => {
    const item = document.createElement("li");
    item.textContent = reason;
    list.append(item);
  });
}

function renderAssessment(consistent, issues = []) {
  const container = document.querySelector("#draft-consistency");
  container.replaceChildren();
  const summary = document.createElement("strong");
  summary.textContent = consistent
    ? "Draft is consistent with the policy recommendation."
    : "Draft may conflict with the policy recommendation.";
  container.append(summary);
  if (issues.length) {
    const list = document.createElement("ul");
    issues.forEach((issue) => {
      const item = document.createElement("li");
      item.textContent = issue;
      list.append(item);
    });
    container.append(list);
  }
  container.className = `draft-assessment ${consistent ? "consistent" : "inconsistent"}`;
  container.classList.remove("d-none");
}

function renderHistory(entries) {
  const container = document.querySelector("#audit-history");
  container.replaceChildren();
  if (!entries?.length) {
    const empty = document.createElement("p");
    empty.className = "empty-note";
    empty.textContent = "No reviews have been recorded for this order.";
    container.append(empty);
    return;
  }
  entries.forEach((entry) => {
    const article = document.createElement("article");
    article.className = "audit-entry";
    const head = document.createElement("div");
    head.className = "audit-entry-head";
    const badge = document.createElement("span");
    badge.className = `status-pill decision-${entry.outcome.toLowerCase()}`;
    badge.textContent = entry.outcome.replaceAll("_", " ");
    const meta = document.createElement("span");
    meta.className = "audit-meta";
    meta.textContent = `${entry.reviewer} · ${new Date(entry.created_at).toLocaleString()}`;
    head.append(badge, meta);
    article.append(head);
    if (entry.override_reason) {
      const reason = document.createElement("p");
      reason.className = "audit-meta";
      reason.textContent = `Override: ${entry.override_reason}`;
      article.append(reason);
    }
    const response = document.createElement("p");
    response.className = "audit-response";
    response.textContent = entry.final_response;
    article.append(response);
    container.append(article);
  });
}

function setReviewEnabled(enabled) {
  responseInput.disabled = !enabled;
  outcomeSelect.disabled = !enabled;
  document.querySelector("#reviewer-name").disabled = !enabled;
  document.querySelector("#override-reason").disabled = !enabled;
  saveButtons.forEach((button) => { button.disabled = !enabled; });
}

function updateReasonRequirement() {
  const requiresReason = activeReview && outcomeSelect.value !== activeReview.recommendation;
  document.querySelector("#reason-required").classList.toggle("d-none", !requiresReason);
}

function renderReview(data) {
  responseOptimizationController?.abort();
  activeReview = data;
  document.querySelector("#case-reference").textContent = `Request #${data.request_id}`;
  document.querySelector("#review-request-id").value = data.request_id || "";
  renderOrder(data.order);
  renderPolicy(data);
  const result = document.querySelector("#decision-result");
  result.className = `decision-result decision-${data.recommendation.toLowerCase()}`;
  document.querySelector("#decision-badge").textContent = data.recommendation.replaceAll("_", " ");
  document.querySelector("#decision-summary").textContent = data.reasons?.[0] || "No decision reason was returned.";
  renderReasons(data.reasons);
  responseInput.value = data.response;
  document.querySelector("#response-count").textContent = `${responseInput.value.length.toLocaleString()} / 2,500`;
  document.querySelector("#response-source").textContent = data.response_source === "openai"
    ? "AI-assisted draft"
    : data.response_source === "simulation"
      ? "Hypothetical simulation"
      : "Deterministic template";
  document.querySelector("#response-source").className = "status-pill status-neutral";
  const warning = document.querySelector("#draft-notice");
  if (data.response_warning) {
    warning.textContent = data.response_warning;
    warning.classList.remove("d-none");
  } else {
    warning.classList.add("d-none");
  }
  if (
    data.openai_configured
    && data.status !== "completed"
    && data.source !== "olist"
    && data.response
  ) {
    void optimizeResponse(data);
  }
  const simulation = document.querySelector("#review-simulation-notice");
  if (data.simulation_notice) {
    simulation.textContent = data.simulation_notice;
    simulation.classList.remove("d-none");
  } else {
    simulation.classList.add("d-none");
  }
  renderAssessment(data.draft_consistent, data.draft_issues);
  outcomeSelect.replaceChildren();
  (data.outcomes || []).forEach((outcome) => {
    const option = document.createElement("option");
    option.value = outcome;
    option.textContent = outcome.replaceAll("_", " ");
    outcomeSelect.append(option);
  });
  outcomeSelect.value = data.recommendation;
  document.querySelector("#save-recommendation").textContent =
    data.recommendation === "APPROVE" ? "Approve recommendation" : "Record recommendation";
  renderHistory(data.history);
  setReviewEnabled(data.status !== "completed");
  const reviewStatus = document.querySelector(".status-draft, .status-verified");
  if (reviewStatus) {
    reviewStatus.textContent = data.status === "completed" ? "Review saved" : "Draft review";
    reviewStatus.className = `status-pill ${data.status === "completed" ? "status-verified" : "status-draft"}`;
  }
  updateReasonRequirement();
  document.querySelector("#reviewer-name").value = "";
  document.querySelector("#override-reason").value = "";
  hideAlert(document.querySelector("#save-state"));
}

async function optimizeResponse(data) {
  const originalResponse = data.response;
  responseOptimizationController = new AbortController();
  const { signal } = responseOptimizationController;
  try {
    const response = await fetch("/api/optimize-response", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken },
      body: JSON.stringify({
        response: originalResponse,
        recommendation: data.recommendation,
      }),
      signal,
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Unable to optimize the draft.");
    if (
      signal.aborted
      || activeReview !== data
      || responseInput.value !== originalResponse
    ) return;
    responseInput.value = result.response;
    document.querySelector("#response-count").textContent =
      `${responseInput.value.length.toLocaleString()} / 2,500`;
    document.querySelector("#response-source").textContent =
      result.response_source === "openai" ? "AI-assisted draft" : "Deterministic template";
    if (result.response_warning) {
      const warning = document.querySelector("#draft-notice");
      warning.textContent = result.response_warning;
      warning.classList.remove("d-none");
    } else {
      document.querySelector("#draft-notice").classList.add("d-none");
    }
  } catch (error) {
    if (error.name === "AbortError" || activeReview !== data) return;
    const warning = document.querySelector("#draft-notice");
    warning.textContent = error.message || "Unable to optimize the draft; the original response was retained.";
    warning.classList.remove("d-none");
  }
}

function markEvaluationStale() {
  if (!activeReview) return;
  activeReview = null;
  setReviewEnabled(false);
  setAlert(
    document.querySelector("#request-state"),
    "The request details changed. Run the review again before recording a decision.",
    "warning",
  );
}

function closeSuggestions() {
  suggestions.hidden = true;
  orderInput.setAttribute("aria-expanded", "false");
  orderInput.removeAttribute("aria-activedescendant");
  activeOption = -1;
}

function renderSuggestions(orders) {
  suggestions.replaceChildren();
  orders.forEach((order, index) => {
    const option = document.createElement("button");
    option.type = "button";
    option.className = "suggestion-option";
    option.id = `order-option-${index}`;
    option.setAttribute("role", "option");
    option.setAttribute("aria-selected", "false");
    option.textContent = order.label;
    option.addEventListener("click", () => {
      orderInput.value = order.order_id;
      closeSuggestions();
      orderSearchStatus.textContent = `Selected ${order.label}`;
      orderInput.focus();
    });
    suggestions.append(option);
  });
  suggestions.hidden = orders.length === 0;
  orderInput.setAttribute("aria-expanded", String(orders.length > 0));
  orderSearchStatus.textContent = orders.length
    ? `${orders.length} matching order${orders.length === 1 ? "" : "s"} found.`
    : "No matching orders. You can enter an order ID directly.";
}

async function searchOrders() {
  const query = orderInput.value.trim();
  if (query.length < 2) {
    closeSuggestions();
    orderSearchStatus.textContent = "Enter at least two characters to search.";
    return;
  }
  searchController?.abort();
  searchController = new AbortController();
  orderSearchStatus.textContent = "Searching demo and Olist orders…";
  try {
    const response = await fetch(`/api/orders?q=${encodeURIComponent(query)}`, {
      signal: searchController.signal,
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Unable to search orders.");
    renderSuggestions(data.orders);
  } catch (error) {
    if (error.name === "AbortError") return;
    closeSuggestions();
    orderSearchStatus.textContent = error.message || "Unable to search orders.";
  }
}

async function evaluateRequest(event) {
  event.preventDefault();
  hideAlert(document.querySelector("#request-state"));
  const orderId = orderInput.value.trim();
  const message = customerMessage.value.trim();
  if (!orderId || !message) {
    setAlert(document.querySelector("#request-state"), "Enter both an order ID and the customer's message.", "warning");
    return;
  }
  const button = document.querySelector("#find-order");
  button.disabled = true;
  button.querySelector(".button-label").textContent = "Evaluating…";
  button.querySelector(".spinner").classList.remove("d-none");
  closeSuggestions();
  try {
    const payload = {
      order_id: orderId,
      customer_message: message,
    };
    if (scenario.id && scenario.caseId) {
      payload.scenario_id = scenario.id;
      payload.scenario_case_id = scenario.caseId;
      if (scenario.customerId) payload.customer_unique_id = scenario.customerId;
    }
    const requestId = document.querySelector("#review-request-id").value;
    if (requestId) payload.review_request_id = Number(requestId);
    const response = await fetch("/api/review", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Unable to review this request.");
    renderReview(data);
    setAlert(
      document.querySelector("#request-state"),
      data.source === "olist"
        ? "Olist simulation completed. The result is hypothetical and awaiting a human decision."
        : "Policy evaluation completed. The request is awaiting a human decision.",
      "success",
    );
  } catch (error) {
    setAlert(document.querySelector("#request-state"), error.message || "The review could not be completed.", "danger");
  } finally {
    button.disabled = false;
    button.querySelector(".button-label").textContent = "Find order";
    button.querySelector(".spinner").classList.add("d-none");
  }
}

async function saveReview(outcome) {
  if (!activeReview) return;
  hideAlert(document.querySelector("#save-state"));
  const reviewer = document.querySelector("#reviewer-name").value.trim();
  const overrideReason = document.querySelector("#override-reason").value.trim();
  const finalResponse = responseInput.value.trim();
  if (!reviewer || !finalResponse) {
    setAlert(document.querySelector("#save-state"), "Enter a reviewer name and final customer response.", "warning");
    return;
  }
  if (outcome !== activeReview.recommendation && !overrideReason) {
    setAlert(document.querySelector("#save-state"), "An override reason is required when the outcome differs from the recommendation.", "warning");
    document.querySelector("#override-reason").focus();
    return;
  }
  const payload = {
    review_request_id: activeReview.request_id,
    order_id: activeReview.order.order_id,
    source: activeReview.source,
    scenario_id: activeReview.scenario_id,
    scenario_case_id: activeReview.scenario_case_id,
    customer_unique_id: activeReview.order.customer_unique_id,
    customer_message: customerMessage.value.trim(),
    reviewer,
    outcome,
    override_reason: overrideReason,
    final_response: finalResponse,
  };
  saveButtons.forEach((button) => { button.disabled = true; });
  try {
    const response = await fetch("/reviews", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Unable to save the review.");
    renderAssessment(data.draft_consistent, data.draft_issues);
    setAlert(
      document.querySelector("#save-state"),
      `${data.message} Audit record #${data.audit.id}.`,
      data.draft_consistent ? "success" : "warning",
    );
    saveButtons.forEach((button) => { button.disabled = true; });
    const status = document.querySelector(".status-draft");
    status.textContent = "Review saved";
    status.classList.remove("status-draft");
    status.classList.add("status-verified");
    document.querySelector("#review-request-id").value = "";
    const historyResponse = await fetch(
      `/reviews/${encodeURIComponent(activeReview.order.order_id)}?source=${encodeURIComponent(activeReview.source)}`,
    );
    if (historyResponse.ok) renderHistory(await historyResponse.json());
  } catch (error) {
    setAlert(document.querySelector("#save-state"), error.message || "The review could not be saved.", "danger");
    saveButtons.forEach((button) => { button.disabled = false; });
  }
}

async function loadPendingRequest(requestId) {
  try {
    const response = await fetch(`/api/review-requests/${encodeURIComponent(requestId)}`);
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Unable to load the pending request.");
    orderInput.value = data.order.order_id;
    customerMessage.value = data.customer_message || customerMessage.value;
    renderReview(data);
    setAlert(document.querySelector("#request-state"), "Saved evaluation loaded from the review queue.", "success");
  } catch (error) {
    setAlert(document.querySelector("#request-state"), error.message || "Unable to load the pending request.", "danger");
  }
}

orderInput.addEventListener("input", () => {
  const linkedOrderId = form.dataset.orderId.trim().toUpperCase();
  if (scenario.caseId && orderInput.value.trim().toUpperCase() !== linkedOrderId) {
    scenario.id = null;
    scenario.caseId = null;
    scenario.customerId = null;
  }
  markEvaluationStale();
  window.clearTimeout(searchTimer);
  searchTimer = window.setTimeout(searchOrders, 180);
});
customerMessage.addEventListener("input", () => {
  document.querySelector("#message-count").textContent = `${customerMessage.value.length.toLocaleString()} / 2,000`;
  markEvaluationStale();
});
responseInput.addEventListener("input", () => {
  if (!activeReview) return;
  const assessment = document.querySelector("#draft-consistency");
  assessment.textContent = "Edited draft has not been checked yet. It will be assessed against the policy result when saved.";
  assessment.className = "draft-assessment unverified";
  document.querySelector("#response-count").textContent = `${responseInput.value.length.toLocaleString()} / 2,500`;
});
outcomeSelect.addEventListener("change", updateReasonRequirement);
form.addEventListener("submit", evaluateRequest);
document.querySelector("#save-recommendation").addEventListener("click", () => {
  if (activeReview) saveReview(activeReview.recommendation);
});
document.querySelector("#save-outcome").addEventListener("click", () => saveReview(outcomeSelect.value));
orderInput.addEventListener("keydown", (event) => {
  const options = suggestions.querySelectorAll('[role="option"]');
  if (event.key === "Escape") {
    closeSuggestions();
  } else if (event.key === "ArrowDown" && options.length) {
    event.preventDefault();
    activeOption = (activeOption + 1) % options.length;
    options.forEach((option, index) => option.setAttribute("aria-selected", String(index === activeOption)));
    orderInput.setAttribute("aria-activedescendant", options[activeOption].id);
  } else if (event.key === "Enter" && activeOption >= 0) {
    event.preventDefault();
    options[activeOption].click();
  }
});
document.addEventListener("click", (event) => {
  if (!event.target.closest(".order-search")) closeSuggestions();
});
document.querySelector("#message-count").textContent =
  `${customerMessage.value.length.toLocaleString()} / 2,000`;
setReviewEnabled(false);

if (form.dataset.requestId) {
  loadPendingRequest(form.dataset.requestId);
} else if (orderInput.value) {
  form.requestSubmit();
}
