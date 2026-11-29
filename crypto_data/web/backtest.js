(() => {
  const form = document.getElementById("backtest-form");
  const settings = document.getElementById("backtest-settings");
  const navigation = document.getElementById("backtest-strategies");
  const status = document.getElementById("backtest-status");
  const results = document.getElementById("backtest-results");
  const names = new Map([
    ["SMA001", "双均线趋势跟踪"],
    ["CB001", "唐奇安通道突破"],
    ["SR001", "支撑阻力突破"]
  ]);
  const symbols = ["BTCUSDT", "ETHUSDT", "XRPUSDT", "LTCUSDT"];
  const reports = new Map();
  let selected = names.keys().next().value;
  let selectedMarket;
  let parameters;

  const metrics = [
    ["gross_return_pct", "毛收益率", "%", 3, true],
    ["net_return_pct", "净收益率", "%", 3, true],
    ["drawdown_pct", "最大回撤", "%", 3],
    ["sharpe", "夏普比率（日频年化）", "", 3],
    ["win_rate", "胜率", "%", 2],
    ["payoff", "盈亏比", "", 3],
    ["trades", "交易次数（已平仓）", "", 0],
    ["average_holding_minutes", "平均持仓（分钟）", "", 1],
    ["final_equity", "期末资金（USDT）", "", 2],
    ["total_fees", "手续费（USDT）", "", 4],
    ["slippage_cost", "滑点成本（USDT）", "", 4]
  ];

  function node(tag, text, className) {
    const element = document.createElement(tag);
    if (text != null) element.textContent = text;
    if (className) element.className = className;
    return element;
  }

  function renderNavigation() {
    const buttons = [...names].map(([code, name]) => {
      const button = node("button", null, "bt-strategy");
      button.type = "button";
      button.dataset.strategy = code;
      button.setAttribute("aria-pressed", String(code === selected));
      button.setAttribute("aria-controls", results.id);
      button.append(node("strong", code), node("span", name));
      return button;
    });
    navigation.replaceChildren(...buttons);
  }

  navigation.addEventListener("click", event => {
    const button = event.target.closest("button[data-strategy]");
    if (!button || button.dataset.strategy === selected) return;
    selected = button.dataset.strategy;
    for (const item of navigation.querySelectorAll("button")) {
      item.setAttribute("aria-pressed", String(item === button));
    }
    renderResults();
  });

  function summarize(segment) {
    const stats = segment.stats;
    if (stats.gross_return_pct != null) return stats;

    // SMA001 reports execution prices and fees per fill. Use the matching
    // candle opens to display the same cost breakdown as the other strategies.
    const trades = segment.trades ?? [];
    const positions = segment.open_position ? [...trades, segment.open_position] : trades;
    const opens = new Map((segment.kline ?? []).map(bar => [bar.time, bar.open]));
    let fees = 0;
    let slippage = 0;
    let holding = 0;
    for (const trade of positions) {
      fees += trade.entry_fee + (trade.exit_fee ?? 0);
      slippage += trade.quantity * Math.abs(trade.entry_price - opens.get(trade.entry_time));
      if (trade.exit_time == null) continue;
      slippage += trade.quantity * Math.abs(trade.exit_price - opens.get(trade.exit_time));
      holding += (trade.exit_time - trade.entry_time) / 60;
    }
    const gross = stats.return_pct
      + 100 * (fees + slippage - segment.funding_paid_net) / parameters.initial;
    return {
      ...stats,
      gross_return_pct: gross,
      net_return_pct: stats.return_pct,
      total_fees: fees,
      slippage_cost: slippage,
      average_holding_minutes: trades.length ? holding / trades.length : null
    };
  }

  function comparisonTable(label, bySymbol) {
    const segments = symbols.map(symbol => bySymbol.get(symbol)?.segments.find(s => s.label === label));
    const reference = segments.find(Boolean);
    const section = node("section", null, "bt-comparison");
    const heading = node("div", null, "bt-table-heading");
    heading.append(node("h3", label));
    if (reference) {
      heading.append(node("span", reference.start.slice(0, 10) + " 至 " + reference.end.slice(0, 10) + " UTC"));
    }
    const table = node("table");
    table.setAttribute("aria-label", label + "四币种回测指标");
    const header = table.createTHead().insertRow();
    for (const title of ["评价指标", ...symbols.map(symbol => symbol.slice(0, -4))]) {
      const cell = node("th", title);
      cell.scope = "col";
      header.append(cell);
    }

    const summaries = segments.map(segment => segment && summarize(segment));
    const body = table.createTBody();
    for (const [key, title, unit, digits, color] of metrics) {
      const row = body.insertRow();
      const labelCell = node("th", title);
      labelCell.scope = "row";
      row.append(labelCell);
      for (const summary of summaries) {
        const value = summary?.[key];
        const css = color && Number.isFinite(value) ? value > 0 ? "bt-positive" : value < 0 ? "bt-negative" : "" : "";
        const text = Number.isFinite(value)
          ? value.toLocaleString("zh-CN", {maximumFractionDigits: digits}) + unit
          : "—";
        row.append(node("td", text, css));
      }
    }
    const scroller = node("div", null, "scroll");
    scroller.append(table);
    section.append(heading, scroller);
    return section;
  }

  function renderResults() {
    const report = reports.get(selected);
    if (!report) {
      results.replaceChildren(node("p", "运行回测后查看四币种对照。", "bt-empty"));
      return;
    }
    const title = node("div", null, "bt-result-title");
    title.append(node("h2", selected + " " + names.get(selected)),
      node("span", selectedMarket === "spot" ? "Binance 现货" : "Binance USDT 永续"));
    const grid = node("div", null, "bt-comparisons");
    const bySymbol = new Map(report.results.map(item => [item.symbol, item]));
    grid.append(comparisonTable("样本内", bySymbol), comparisonTable("样本外", bySymbol));
    results.replaceChildren(title, grid);
  }

  const midnight = new Date();
  midnight.setUTCHours(0, 0, 0, 0);
  for (const [field, days] of [["end", 0], ["split", 2], ["start", 5]]) {
    form.elements[field].value = new Date(+midnight - days * 86400000).toISOString().slice(0, 10);
  }
  renderNavigation();
  renderResults();

  form.addEventListener("submit", async event => {
    event.preventDefault();
    const button = form.querySelector("button");
    const raw = new FormData(form);
    for (const key of ["threshold", "allocation", "fee_rate", "slippage", "sr_buffer"]) {
      raw.set(key, Number(raw.get(key)) / 100);
    }
    const query = new URLSearchParams(raw);
    query.set("include_sr", "1");
    button.disabled = true;
    status.classList.remove("error");
    status.textContent = "正在读取四币种行情并运行回测…";
    try {
      const response = await fetch("/api/cb001?" + query, {method: "POST"});
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "回测请求失败");
      const available = [data, ...Object.values(data)].filter(
        item => item && typeof item.strategy === "string" && Array.isArray(item.results)
      );
      if (!available.length) throw new Error("回测未返回策略结果");
      reports.clear();
      for (const item of available) {
        reports.set(item.strategy, item);
        if (!names.has(item.strategy)) names.set(item.strategy, item.name || item.strategy);
      }
      if (!reports.has(selected)) selected = available[0].strategy;
      parameters = data.parameters;
      selectedMarket = data.market;
      renderNavigation();
      renderResults();
      settings.open = false;
      status.textContent = "回测完成 · " + reports.size + " 条策略";
    } catch (error) {
      status.classList.add("error");
      status.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });
})();
