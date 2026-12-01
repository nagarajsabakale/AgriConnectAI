import { useCallback, useEffect, useState } from 'react'
import { apiRequest } from './api.js'
import './Rewards.css'

function pointsLabel(points) {
  const value = Number(points) || 0
  return `${value > 0 ? '+' : ''}${value} points`
}

function dateLabel(value) {
  if (!value) return 'Date unavailable'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? 'Date unavailable' : date.toLocaleString()
}

export default function Rewards({ token, onError }) {
  const [summary, setSummary] = useState(null)
  const [transactions, setTransactions] = useState(null)
  const [policy, setPolicy] = useState([])
  const [page, setPage] = useState(1)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const refresh = useCallback(async (nextPage = page) => {
    setLoading(true)
    setError('')
    try {
      const [totals, history, rules] = await Promise.all([
        apiRequest('/rewards/summary', { token }),
        apiRequest(`/rewards/transactions?page=${nextPage}&per_page=10`, { token }),
        apiRequest('/rewards/policy', { token }),
      ])
      setSummary(totals)
      setTransactions(history)
      setPolicy(rules.activities || [])
      setPage(nextPage)
    } catch (reason) {
      setError(reason.message || 'Rewards could not be loaded. Please try again.')
      onError(reason)
    } finally {
      setLoading(false)
    }
  }, [onError, page, token])

  useEffect(() => { refresh(1) }, [token])

  return (
    <main className="page-wrap rewards-page">
      <section className="market-hero farmer-hero">
        <div><span className="eyebrow">Farmer workspace</span><h1>Your effort,<br /><em>clearly counted.</em></h1><p>Review the points earned from eligible activity on AgriConnect.</p></div>
      </section>
      {error && <div className="inline-error" role="alert">{error}<button className="button button-quiet" onClick={() => refresh(page)}>Try again</button></div>}
      <section className="reward-summary-grid" aria-label="Points summary">
        <article className="panel reward-balance"><span className="eyebrow">Available points</span><strong>{loading && !summary ? '…' : summary?.balance ?? 0}</strong><p>Internal demo reward credits. They are not money.</p></article>
        <article className="panel reward-total"><span className="eyebrow">Total earned</span><strong>{loading && !summary ? '…' : summary?.total_earned ?? 0}</strong><p>Points recorded as ledger credits.</p></article>
        <article className="panel reward-total"><span className="eyebrow">Total redeemed</span><strong>{loading && !summary ? '…' : summary?.total_redeemed ?? 0}</strong><p>Points recorded as ledger debits.</p></article>
      </section>
      <section className="market-section">
        <div className="section-heading"><div><span className="eyebrow">Auditable activity</span><h2>Reward history</h2></div><button className="button button-outline" onClick={() => refresh(page)} disabled={loading}>Refresh</button></div>
        {loading && !transactions ? <div className="loading-state" role="status">Loading reward activity…</div> : transactions?.items?.length ? <>
          <div className="reward-activity-list">{transactions.items.map(item => <article className="panel reward-activity" key={item.id}>
            <div><strong>{item.reason}</strong><small>{item.transaction_type === 'EARN' ? 'Earned' : 'Redeemed'} · {dateLabel(item.created_at)}</small></div>
            <b className={item.points > 0 ? 'reward-positive' : 'reward-negative'}>{pointsLabel(item.points)}</b>
          </article>)}</div>
          {transactions.pages > 1 && <div className="reward-pagination"><button className="button button-outline" disabled={page <= 1 || loading} onClick={() => refresh(page - 1)}>Previous</button><span>Page {page} of {transactions.pages}</span><button className="button button-outline" disabled={page >= transactions.pages || loading} onClick={() => refresh(page + 1)}>Next</button></div>}
        </> : <div className="empty-state panel"><h3>No reward activity yet</h3><p>Eligible activity will appear here after it is recorded.</p></div>}
      </section>
      <section className="market-section reward-policy-section">
        <div className="section-heading"><div><span className="eyebrow">Transparent rules</span><h2>How to earn points</h2></div></div>
        <div className="reward-policy-list">{policy.map(rule => <article className="panel reward-policy" key={rule.key}>
          <div><strong>{rule.activity}</strong><p>{rule.condition}</p></div><span className={rule.enabled ? 'policy-points' : 'policy-disabled'}>{rule.enabled ? `${rule.points} points` : 'Not enabled'}</span>
        </article>)}</div>
      </section>
      <aside className="future-redemption panel"><span className="eyebrow">Coming later</span><h2>Equipment and farm supplies</h2><p>Reward opportunities may connect to the upcoming Equipment Marketplace. Points cannot currently be exchanged for products, and no fulfilment is available.</p></aside>
      <p className="reward-disclaimer">Points are internal demo reward credits. They have no cash value and do not represent a completed trade or payment.</p>
    </main>
  )
}
