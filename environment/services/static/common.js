export const $ = (id) => document.getElementById(id);

export async function api(path, data) {
  const response = await fetch(path, data === undefined ? {} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(data),
  });
  const result = await response.json();
  if (!response.ok) {
    throw new Error(typeof result.detail === "string" ? result.detail : JSON.stringify(result.detail));
  }
  return result;
}

export function element(tag, text, attributes = {}) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  return node;
}

export function message(text, isError = false) {
  $("feedback").textContent = text;
  $("feedback").dataset.error = isError;
}

export function handle(work) {
  return async (event) => {
    try {
      await work(event);
    } catch (error) {
      message(error.message, true);
    }
  };
}

export function table(node, headings, rows) {
  const head = element("thead");
  const header = element("tr");
  header.append(...headings.map((label) => element("th", label, {scope: "col"})));
  head.append(header);
  const body = element("tbody");
  for (const values of rows) {
    const row = element("tr");
    for (const value of values) {
      const cell = element("td");
      cell.append(value);
      row.append(cell);
    }
    body.append(row);
  }
  node.replaceChildren(head, body);
}

export function metrics(result) {
  const fields = {
    net_cardio: "心内净收益", net_neuro: "神经净收益", net_metab: "代谢净收益",
    overtime_loss: "超时折损", cancel_loss: "退号折损", probe_cost: "预检成本",
    total_net_revenue: "全周净收益",
  };
  const list = element("dl", undefined, {class: "metrics"});
  for (const [key, label] of Object.entries(fields)) {
    const item = element("div");
    item.append(element("dt", label), element("dd", result[key]));
    list.append(item);
  }
  return list;
}
