(() => {
  const button = document.getElementById("freqtrade-check");
  const status = document.getElementById("freqtrade-status");
  const rows = document.getElementById("freqtrade-rows");
  async function check() {
    button.disabled = true;
    status.textContent = "正在检查本机 Freqtrade…";
    try {
      const response = await fetch("/api/freqtrade/status", {cache: "no-store"});
      if (!response.ok) throw new Error("状态接口不可用");
      const data = await response.json();
      const health = data.connection.health.status;
      const auth = data.connection.authentication.status;
      status.textContent = `服务：${health} · 认证：${auth} · 数据文件：${data.coverage.items.length}`;
      rows.replaceChildren(...data.coverage.items.map(item => {
        const tr = document.createElement("tr");
        for (const value of [item.source, item.market, item.pair, item.timeframe,
          item.first_utc, item.last_utc, item.rows, item.missing_candles,
          item.duplicates, item.misaligned_intervals]) {
          const td = document.createElement("td");
          td.textContent = value ?? "—";
          tr.append(td);
        }
        return tr;
      }));
    } catch (error) { status.textContent = error.message; }
    finally { button.disabled = false; }
  }
  button.addEventListener("click", check);
  document.getElementById("freqtrade-module").addEventListener("toggle", event => {
    if (event.target.open) check();
  });
})();
