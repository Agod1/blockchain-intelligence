(function(){
  const API_BASE = '/api';
  const addressEl = document.getElementById('address');
  const directionEl = document.getElementById('direction');
  const currencyEl = document.getElementById('currency');
  const sinceEl = document.getElementById('since');
  const untilEl = document.getElementById('until');
  const runBtn = document.getElementById('runBtn');
  const errEl = document.getElementById('error');
  const tableBody = document.getElementById('tableBody');
  const ctx = document.getElementById('barChart').getContext('2d');
  let chart;

  function setError(msg){ errEl.textContent = msg || ''; }

  async function fetchCurrencies(){
    try{
      const res = await fetch(`${API_BASE}/currencies`);
      const json = await res.json();
      const list = json.currencies || [];
      currencyEl.innerHTML = '<option value="">All</option>' + list.map(c => `<option value="${c}">${c}</option>`).join('');
    }catch(e){ /* noop */ }
  }

  function renderChart(items){
    const labels = items.map(d => d.counterparty + (d.attribution.label ? ` (${d.attribution.label})` : ''));
    const totals = items.map(d => d.total_amount);
    if(chart) chart.destroy();
    chart = new Chart(ctx, {
      type: 'bar',
      data: { labels, datasets: [{ label: 'Total Amount', data: totals }] },
      options: { indexAxis: 'y', responsive: true, scales: { x: { beginAtZero: true } }, plugins: { legend: { display: false } } }
    });
  }

  function renderTable(items){
    if(!items.length){
      tableBody.innerHTML = `<tr class="muted-row"><td colspan="7" class="center">No results</td></tr>`;
      return;
    }
    tableBody.innerHTML = items.map(d => `
      <tr>
        <td>${d.counterparty}</td>
        <td>${d.attribution.label ?? '-'}</td>
        <td>${d.attribution.address_type ?? '-'}</td>
        <td>${d.tx_count}</td>
        <td>${d.direction_breakdown.inbound_sum}</td>
        <td>${d.direction_breakdown.outbound_sum}</td>
        <td>${d.currency ?? '-'}</td>
      </tr>
    `).join('');
  }

  async function run(){
    const address = (addressEl.value || '').trim();
    if(!address){ setError('Enter an address'); return; }
    setError('');
    const params = new URLSearchParams({ address, direction: directionEl.value });
    if(currencyEl.value) params.set('currency', currencyEl.value);
    if(sinceEl.value) params.set('since', sinceEl.value);
    if(untilEl.value) params.set('until', untilEl.value);
    try{
      runBtn.disabled = true; runBtn.textContent = 'Loading...';
      const res = await fetch(`${API_BASE}/counterparties?` + params.toString());
      if(!res.ok){
        const j = await res.json().catch(()=>({}));
        throw new Error(j.error || `HTTP ${res.status}`);
      }
      const json = await res.json();
      const items = json.items || [];
      renderChart(items);
      renderTable(items);
    }catch(e){ setError(e.message || 'Failed to fetch'); }
    finally{ runBtn.disabled = false; runBtn.textContent = 'Run'; }
  }

  runBtn.addEventListener('click', run);
  fetchCurrencies();
})();