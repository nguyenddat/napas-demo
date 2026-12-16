const currency = new Intl.NumberFormat("vi-VN", { style: "currency", currency: "VND" });
const date = new Intl.DateTimeFormat("vi-VN", { dateStyle: "short", timeZone: "Asia/Ho_Chi_Minh" });
const money = (value) => currency.format(BigInt(value));
const byId = (id) => document.getElementById(id);
const refresh = byId("refresh");
const tabs = Array.from(document.querySelectorAll('[role="tab"]'));
const batchSelect = byId("batch-select");
const batchDate = (batch) => date.format(new Date(batch.business_date));
let batchesById = new Map();
let selectedBatch;

function activateTab(active) {
  for (const tab of tabs) {
    const selected = tab === active;
    tab.setAttribute("aria-selected", String(selected));
    tab.tabIndex = selected ? 0 : -1;
    byId(tab.getAttribute("aria-controls")).hidden = !selected;
  }
}

function setBadge(element, label, tone) {
  element.textContent = label;
  element.className = `badge ${tone}`;
  return element;
}

function settlementStatus(element, state) {
  const settled = state === "SETTLED_LOCAL";
  return setBadge(element, settled ? "Đã quyết toán" : "Chờ quyết toán", settled ? "good" : "warn");
}

function row(values, numeric = []) {
  const element = document.createElement("tr");
  values.forEach((value, index) => {
    const cell = element.insertCell();
    if (numeric.includes(index)) cell.className = "number";
    if (value instanceof Node) cell.append(value);
    else cell.textContent = value;
  });
  return element;
}

function totals(positions) {
  let debit = 0n;
  let credit = 0n;
  for (const position of Object.values(positions)) {
    const net = BigInt(position);
    if (net < 0n) debit -= net;
    if (net > 0n) credit += net;
  }
  return { debit, credit };
}

function renderBatchDetail(batch) {
  byId("batch-detail").hidden = !batch;
  byId("detail-empty").hidden = Boolean(batch);
  if (!batch) return;
  selectedBatch = batch.id;
  batchSelect.value = batch.id;
  byId("detail-heading").textContent = `Kỳ ${batch.cycle_number} · ${batchDate(batch)}`;
  byId("detail-meta").textContent = `${batch.transaction_count} lệnh`;
  settlementStatus(byId("detail-status"), batch.state);
  const settled = batch.state === "SETTLED_LOCAL";
  byId("debit-heading").textContent = settled ? "Ghi Nợ" : "Phải trả ròng";
  byId("credit-heading").textContent = settled ? "Ghi Có" : "Phải thu ròng";

  const positions = Object.entries(batch.positions).sort(([first], [second]) => first.localeCompare(second));
  byId("positions").replaceChildren(...positions.map(([bank, position]) => {
    const net = BigInt(position);
    return row([bank, net < 0n ? money(-net) : "—", net > 0n ? money(net) : "—"], [1, 2]);
  }));
  const { debit, credit } = totals(batch.positions);
  byId("batch-totals").replaceChildren(row(["Tổng", money(debit), money(credit)], [1, 2]));
  const balanced = debit === credit;
  setBadge(byId("batch-balance"), balanced ? "Nợ và Có cân bằng" : "Nợ và Có lệch", balanced ? "good" : "bad");
  const reference = byId("settlement-reference");
  reference.hidden = !batch.settlement_reference;
  reference.textContent = batch.settlement_reference ? `Tham chiếu quyết toán ${batch.settlement_reference}` : "";
}

function renderBatches(batches) {
  batchesById = new Map(batches.map((batch) => [batch.id, batch]));
  const active = batchesById.get(selectedBatch) ?? batches[0];
  byId("batches").hidden = !active;
  byId("batches-empty").hidden = Boolean(active);
  byId("period-picker").hidden = !active;
  batchSelect.replaceChildren(...batches.map((batch) =>
    new Option(`Kỳ ${batch.cycle_number} · ${batchDate(batch)}`, batch.id)
  ));
  const list = byId("batches").querySelector("tbody");
  list.replaceChildren(...batches.map((batch) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "period";
    button.textContent = `Kỳ ${batch.cycle_number}`;
    button.setAttribute("aria-label", `Mở kỳ ${batch.cycle_number}, ngày ${batchDate(batch)}`);
    button.addEventListener("click", () => {
      renderBatchDetail(batch);
      activateTab(byId("detail-tab"));
      byId("detail-title").focus();
    });
    const { debit, credit } = totals(batch.positions);
    const badge = settlementStatus(document.createElement("span"), batch.state);
    return row([button, batchDate(batch), batch.transaction_count, money(debit), money(credit), badge], [2, 3, 4]);
  }));
  renderBatchDetail(active);
}

function renderLedger({ audit, batches }) {
  byId("account-total").textContent = money(audit.account_total);
  byId("funding-total").textContent = money(audit.funding_total);
  byId("balance-difference").textContent = money(audit.balance_difference);
  const balanced = audit.balanced && BigInt(audit.balance_difference) === 0n;
  const accountRows = audit.account_balances.map(({ bank, balance }) => row([bank, money(balance)], [1]));
  const checked = accountRows.length > 0 || !balanced;
  setBadge(byId("audit-status"), !checked ? "Chưa có dữ liệu" : balanced ? "Khớp sổ" : "Cần đối soát",
    !checked ? "" : balanced ? "good" : "bad");
  const issues = byId("audit-issues");
  issues.hidden = balanced;
  issues.textContent = `Sổ có sai lệch. ${audit.issues.join(" · ")}`;
  byId("accounts-empty").hidden = accountRows.length > 0;
  byId("accounts").hidden = accountRows.length === 0;
  byId("accounts").querySelector("tbody").replaceChildren(...accountRows);
  renderBatches(batches);
}

async function loadLedger() {
  refresh.disabled = true;
  const overview = byId("overview");
  const status = byId("status");
  const error = byId("error");
  status.hidden = false;
  error.hidden = true;
  try {
    const response = await fetch("/api/overview", { cache: "no-store", signal: AbortSignal.timeout(16000) });
    if (!response.ok) throw new Error();
    renderLedger(await response.json());
    overview.hidden = false;
  } catch {
    overview.hidden = true;
    error.textContent = "Chưa tải được sổ quyết toán. Hãy thử làm mới.";
    error.hidden = false;
  } finally {
    status.hidden = true;
    refresh.disabled = false;
  }
}

refresh.addEventListener("click", loadLedger);
batchSelect.addEventListener("change", () => renderBatchDetail(batchesById.get(batchSelect.value)));
for (const [index, tab] of tabs.entries()) {
  tab.addEventListener("click", () => activateTab(tab));
  tab.addEventListener("keydown", (event) => {
    const nextIndex = {
      ArrowLeft: (index + tabs.length - 1) % tabs.length,
      ArrowRight: (index + 1) % tabs.length,
      Home: 0,
      End: tabs.length - 1,
    }[event.key];
    if (nextIndex === undefined) return;
    event.preventDefault();
    activateTab(tabs[nextIndex]);
    tabs[nextIndex].focus();
  });
}
void loadLedger();
