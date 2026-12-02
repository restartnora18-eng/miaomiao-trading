(() => {
  const panel = document.getElementById('dry-run-module');
  const form = document.getElementById('dry-run-form');
  const status = document.getElementById('dry-run-status');
  const details = document.getElementById('dry-run-details');
  const stop = document.getElementById('dry-run-stop');
  const render = (data) => {
    const job = data.job;
    status.textContent = job ? `状态 ${job.state} · 内存 ${job.memory_mb || 0} MB` : '尚无模拟交易任务';
    stop.disabled = !job || !['starting', 'running'].includes(job.state);
    if (!job) { details.textContent = ''; return; }
    const positions = job.positions || [];
    const trades = job.trades?.trades || [];
    const profit = job.profit || {};
    const balances = job.balance?.currencies || [];
    const signal = positions.map(p => `${p.pair} ${p.enter_tag || p.exit_reason || '持仓中'}`).join(' · ');
    details.textContent = `策略信号 ${signal || '暂无'}\n模拟持仓 ${positions.length}\n交易记录 ${trades.length}\n账户权益 ${balances.map(x => `${x.currency}: ${x.balance}`).join(' · ') || '等待数据'}\n收益变化 ${profit.profit_closed_coin ?? '等待数据'}`;
  };
  async function refresh() {
    if (!panel.open) return;
    try { const response = await fetch('/api/dry-run', {cache:'no-store'}); render(await response.json()); }
    catch { status.textContent = '模拟交易状态暂不可用'; }
  }
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const request = Object.fromEntries(new FormData(form));
    for (const name of ['wallet', 'allocation', 'stoploss']) request[name] = Number(request[name]);
    try {
      const response = await fetch('/api/dry-run', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(request)});
      const result = await response.json();
      if (!response.ok) throw new Error(result.error);
      render(result);
    } catch (error) { status.textContent = error.message; }
  });
  stop.addEventListener('click', async () => {
    const response = await fetch('/api/dry-run/stop', {method:'POST'});
    const result = await response.json();
    if (response.ok) render(result); else status.textContent = result.error;
  });
  panel.addEventListener('toggle', refresh);
  setInterval(refresh, 3000);
})();
