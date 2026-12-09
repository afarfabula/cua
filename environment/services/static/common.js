export function node(tag, attributes = {}, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) element.setAttribute(name, value);
  element.append(...children.flat().filter(child => child !== null && child !== undefined));
  return element;
}

export function fill(id, ...contents) {
  document.getElementById(id).replaceChildren(...contents.flat());
}

export async function api(path, payload) {
  const options = payload === undefined ? {} : {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(payload),
  };
  const response = await fetch(path, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "无法读取服务。");
  return result;
}

export function status(message, error = false) {
  const target = document.getElementById("status");
  target.textContent = message;
  target.classList.toggle("error", error);
}
