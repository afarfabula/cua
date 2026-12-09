import {api, fill, node, status} from "./common.js";

function postCard(post) {
  return node("article", {class: "post"},
    node("div", {class: "byline"}, post.author,
      node("span", {class: "votes"}, `${post.votes} 人赞同`)),
    node("h3", {}, post.title),
    node("p", {}, post.body));
}

function alertCard(alert) {
  return node("article", {class: "alert-card"},
    node("p", {class: "byline"}, `Day ${alert.day} · ${alert.author}`),
    node("h3", {}, alert.title),
    node("p", {}, alert.body));
}

function chartCard(chart) {
  return node("figure", {class: "panel chart"},
    node("figcaption", {}, node("h3", {}, chart.title), node("p", {}, chart.summary)),
    node("a", {href: chart.image, target: "_blank", rel: "noopener", "aria-label": `查看原图：${chart.title}`},
      node("img", {src: chart.image, alt: chart.title, width: "1000", height: "600"})));
}

async function refreshAlerts() {
  try {
    const {alerts} = await api("/api/alerts");
    fill("alerts", alerts.length ? alerts.map(alertCard) :
      [node("p", {class: "empty"}, "开幕晨间暂无新增反馈。首日发布后，这里会更新值班记录。")]);
  } catch (error) {
    status(error.message, true);
  }
}

async function start() {
  try {
    const [{posts}, {charts}] = await Promise.all([api("/api/posts"), api("/api/charts")]);
    fill("posts", posts.map(postCard));
    fill("charts", charts.map(chartCard));
  } catch (error) {
    status(error.message, true);
  }
  await refreshAlerts();
  window.setInterval(refreshAlerts, 5000);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) refreshAlerts();
  });
}

start();
