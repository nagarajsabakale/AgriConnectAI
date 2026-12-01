import { useEffect, useMemo, useState } from 'react'
import { apiRequest } from './api.js'

const money = (value) => value == null ? '—' : `₹${Number(value).toLocaleString('en-IN', { maximumFractionDigits: 2 })}`
const queryString = (values) => {
  const query = new URLSearchParams()
  Object.entries(values).forEach(([key, value]) => { if (value) query.set(key, value) })
  return query.toString()
}

function PriceChart({ title, items }) {
  const sorted = [...items].sort((a, b) => a.arrival_date.localeCompare(b.arrival_date))
  if (!sorted.length) return <section className="market-chart panel"><h3>{title}</h3><p className="market-muted">No matching observed prices to chart.</p></section>
  const values = sorted.map((item) => Number(item.modal_price))
  const lo = Math.min(...values), hi = Math.max(...values), span = hi - lo || 1
  const points = values.map((v, i) => `${20 + i * 360 / Math.max(1, values.length - 1)},${150 - ((v - lo) / span) * 120}`).join(' ')
  return <section className="market-chart panel"><h3>{title}</h3><svg viewBox="0 0 400 180" role="img" aria-label={`${title}, modal price in rupees per quintal`}>
    <line x1="20" y1="150" x2="380" y2="150" stroke="#cbd5c5"/><polyline points={points} fill="none" stroke="#317447" strokeWidth="3" strokeLinejoin="round"/>
    {sorted.map((item, i) => <circle key={`${item.id}-${i}`} cx={20 + i * 360 / Math.max(1, values.length - 1)} cy={150 - ((Number(item.modal_price) - lo) / span) * 120} r="3.5" fill="#317447"><title>{item.arrival_date}: {money(item.modal_price)}/quintal</title></circle>)}
    <text x="20" y="172">{sorted[0].arrival_date}</text><text x="325" y="172">{sorted.at(-1).arrival_date}</text><text x="20" y="18">₹/quintal · observed</text>
  </svg></section>
}

function MarketComparisonChart({ items }) {
  if (!items.length) return <section className="market-chart panel"><h3>Market comparison</h3><p className="market-muted">Choose a commodity with comparable observations in multiple markets.</p></section>
  const maximum = Math.max(...items.map((item) => Number(item.modal_price)), 1)
  return <section className="market-chart panel"><h3>Latest comparable modal prices by market</h3><div className="market-bars" role="img" aria-label="Market comparison modal prices in rupees per quintal">{items.map((item) => <div className="market-bar-row" key={item.market}><span title={`${item.market}, ${item.district}`}>{item.market}</span><div><i style={{ width: `${Math.max(2, Number(item.modal_price) / maximum * 100)}%` }} /></div><strong>{money(item.modal_price)}</strong></div>)}</div><small className="market-muted">Same commodity and unit; only observations within seven days are compared.</small></section>
}

export default function MarketIntelligence({ token, role, onError }) {
  const [summary, setSummary] = useState(null)
  const [locations, setLocations] = useState({ states: [], districts: [], markets: [] })
  const [commodities, setCommodities] = useState([])
  const [filters, setFilters] = useState({ commodity: '', state: '', district: '', market: '', start_date: '', end_date: '' })
  const [items, setItems] = useState([])
  const [trends, setTrends] = useState(null)
  const [comparison, setComparison] = useState([])
  const [recommendations, setRecommendations] = useState(null)
  const [expectedPrice, setExpectedPrice] = useState('')
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')

  async function loadOptions() {
    const [s, c, l] = await Promise.all([
      apiRequest('/market-intelligence/summary', { token }),
      apiRequest('/market-intelligence/commodities', { token }),
      apiRequest('/market-intelligence/locations', { token }),
    ])
    setSummary(s); setCommodities(c); setLocations(l)
  }

  async function loadData(next = filters) {
    setLoading(true); setError('')
    try {
      const query = queryString(next)
      const [prices, trend, recs] = await Promise.all([
        apiRequest(`/market-intelligence/prices?${query}`, { token }),
        apiRequest(`/market-intelligence/trends?${query}`, { token }),
        next.commodity ? apiRequest(`/market-intelligence/recommendations?${query}`, { token }) : Promise.resolve(null),
      ])
      setItems(prices.items || []); setTrends(trend); setRecommendations(recs)
      const available = locations.markets.filter((x) => (!next.state || x.state === next.state) && (!next.district || x.district === next.district) && (!next.market || x.market === next.market))
      const marketNames = [...new Set(available.map((x) => x.market))].slice(0, 10)
      if (next.commodity && marketNames.length) {
        const compared = await apiRequest(`/market-intelligence/compare?${queryString({ commodity: next.commodity, markets: marketNames.join(',') })}`, { token })
        setComparison(compared.items || [])
      } else setComparison([])
    } catch (reason) { setError(reason.message || 'Could not load market observations.'); onError(reason) }
    finally { setLoading(false) }
  }

  useEffect(() => { loadOptions().catch((reason) => { setError(reason.message); onError(reason); setLoading(false) }) }, [token])
  useEffect(() => { if (summary !== null) loadData() }, [summary])

  const stateChoices = locations.states
  const districtChoices = useMemo(() => [...new Set(locations.markets.filter((x) => !filters.state || x.state === filters.state).map((x) => x.district))].sort(), [locations, filters.state])
  const marketChoices = locations.markets.filter((x) => (!filters.state || x.state === filters.state) && (!filters.district || x.district === filters.district))
  async function sync() {
    setBusy(true); setMessage(''); setError('')
    try { const result = await apiRequest('/market-intelligence/sync', { token, method: 'POST', body: {} }); setMessage(`Sync completed: ${result.records_upserted} observations imported or updated.`); await loadOptions(); await loadData() }
    catch (reason) { setError(reason.message || 'Official market data synchronization failed.'); onError(reason) }
    finally { setBusy(false) }
  }

  return <main className="page-wrap market-intelligence-page">
    <section className="market-hero"><div><span className="eyebrow">Observed agricultural prices</span><h1>Market intelligence,<br/><em>grounded in mandi data.</em></h1><p>Compare reported modal prices and historical observations. These figures do not include selling costs or guarantee a final price.</p></div></section>
    {error && <div className="inline-error" role="alert">{error}</div>}{message && <div className="inline-success" role="status">{message}</div>}
    <section className="market-stats" aria-label="Market data summary">
      {[['Commodities', summary?.commodities_count], ['Markets', summary?.markets_count], ['Observations', summary?.observations], ['Latest arrival', summary?.latest_data_date || 'Unavailable']].map(([label, value]) => <article className="panel market-stat" key={label}><span className="eyebrow">{label}</span><strong>{value ?? '—'}</strong></article>)}
    </section>
    <div className="market-source-note panel"><strong>Source and freshness</strong><p>Source: data.gov.in Agmarknet-derived daily market prices. Values shown only after official records are imported. Normalized unit: ₹/quintal. Last successful sync: {summary?.last_successful_sync ? new Date(summary.last_successful_sync).toLocaleString() : 'none recorded'}. Data status: {summary?.sync_status || 'loading'}. Demand indicators are unavailable because this price resource does not provide reliable arrival volumes.</p>{role === 'ADMIN' && <button className="button button-outline" onClick={sync} disabled={busy}>{busy ? 'Synchronizing…' : 'Sync official data'}</button>}</div>
    <section className="panel market-filter-panel"><div className="section-heading"><div><span className="eyebrow">Explore observations</span><h2>Filter market prices</h2></div></div>
      <form className="market-filters" onSubmit={(e) => { e.preventDefault(); const next = { ...filters, expected_price: expectedPrice }; setFilters(next); loadData(next) }}>
        <label>Commodity<select value={filters.commodity} onChange={(e) => setFilters({ ...filters, commodity: e.target.value })}><option value="">All available</option>{commodities.map((c) => <option key={c.id} value={c.name}>{c.name}</option>)}</select></label>
        <label>State<select value={filters.state} onChange={(e) => setFilters({ ...filters, state: e.target.value, district: '', market: '' })}><option value="">All states</option>{stateChoices.map((x) => <option key={x}>{x}</option>)}</select></label>
        <label>District<select value={filters.district} onChange={(e) => setFilters({ ...filters, district: e.target.value, market: '' })}><option value="">All districts</option>{districtChoices.map((x) => <option key={x}>{x}</option>)}</select></label>
        <label>Market<select value={filters.market} onChange={(e) => setFilters({ ...filters, market: e.target.value })}><option value="">All markets</option>{marketChoices.map((x) => <option key={`${x.state}-${x.district}-${x.market}`} value={x.market}>{x.market} · {x.district}</option>)}</select></label>
        <label>From<input type="date" value={filters.start_date} onChange={(e) => setFilters({ ...filters, start_date: e.target.value })}/></label><label>To<input type="date" value={filters.end_date} onChange={(e) => setFilters({ ...filters, end_date: e.target.value })}/></label>
        <label>Expected price (₹/quintal)<input type="number" min="0" step="0.01" value={expectedPrice} onChange={(e) => setExpectedPrice(e.target.value)} placeholder="Optional"/></label>
        <button className="button button-primary" disabled={loading}>Search prices</button><button type="button" className="button button-outline" onClick={() => { const empty = { commodity: '', state: '', district: '', market: '', start_date: '', end_date: '' }; setFilters(empty); setExpectedPrice(''); loadData(empty) }}>Clear filters</button>
      </form>
    </section>
    <section className="market-section"><div className="section-heading"><div><span className="eyebrow">Reported mandi prices</span><h2>Price observations</h2></div><span className="market-unit">All prices in ₹/quintal</span></div>
      {loading ? <div className="loading-state" role="status">Loading market observations…</div> : items.length ? <div className="market-table-wrap"><table className="market-table"><thead><tr><th>Commodity</th><th>Market</th><th>Location</th><th>Min</th><th>Max</th><th>Modal</th><th>Arrival date</th></tr></thead><tbody>{items.map((row) => <tr key={row.id}><td>{row.commodity}{row.variety ? <small>{row.variety}</small> : null}</td><td>{row.market}</td><td>{row.district}, {row.state}</td><td>{money(row.min_price)}</td><td>{money(row.max_price)}</td><td><strong>{money(row.modal_price)}</strong></td><td>{row.arrival_date}</td></tr>)}</tbody></table></div> : <div className="empty-state panel"><h3>No market records available</h3><p>There are no imported observations for these filters. An administrator can synchronize data when official API access is configured.</p></div>}
    </section>
    <div className="market-chart-grid"><PriceChart title="Historical modal price trend" items={filters.commodity && filters.market ? (trends?.observations || []) : []}/><MarketComparisonChart items={comparison}/></div>
    {!filters.market && <p className="market-muted">Select one commodity and one market to calculate a historical trend without mixing market records.</p>}
    {trends && trends.count > 0 && <section className="panel market-analysis"><h3>Historical reading</h3><p>{trends.method} Average observed modal price: {money(trends.average_modal_price)}. Trend: <strong>{trends.trend.replace('_', ' ')}</strong>{trends.change_percent != null ? ` (${trends.change_percent}%)` : ''}.</p></section>}
    <section className="panel market-analysis"><span className="eyebrow">Price-based comparison</span><h2>Selling market suggestions</h2>{recommendations?.items?.length ? <><div className="market-recommendations">{recommendations.items.map((r) => <article key={`${r.market}-${r.arrival_date}`}><strong>{r.market} · {r.district}, {r.state}</strong><span>{money(r.modal_price)}/quintal · {r.arrival_date}</span><small>{r.reason} Source: {r.source}. {r.price_difference_from_expected != null ? `Difference from your expected price: ${money(r.price_difference_from_expected)}/quintal.` : ''}</small></article>)}</div><p className="market-muted">{recommendations.limitations}</p></> : <p className="market-muted">Select a commodity and search to compare available records. Suggestions are based only on observed modal prices; transport, quality, fees and other costs can change the outcome.</p>}</section>
  </main>
}
