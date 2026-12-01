import { useEffect, useState } from 'react'
import { API_BASE, apiRequest } from './api.js'
import './Transactions.css'

function queryString(period, start, end) {
  const params = new URLSearchParams({ period })
  if (period === 'custom') { params.set('start_date', start); params.set('end_date', end) }
  return params.toString()
}

export default function Transactions({ token, role, onError }) {
  const [invoices, setInvoices] = useState([])
  const [report, setReport] = useState(null)
  const [period, setPeriod] = useState('monthly')
  const [startDate, setStartDate] = useState('')
  const [endDate, setEndDate] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState('')

  async function load(nextPeriod = period) {
    setLoading(true)
    setError('')
    try {
      const [invoiceData, reportData] = await Promise.all([
        apiRequest('/invoices', { token }),
        apiRequest('/transactions/report?' + queryString(nextPeriod, startDate, endDate), { token }),
      ])
      setInvoices(invoiceData.items || [])
      setReport(reportData)
    } catch (reason) {
      setError(reason.message || 'Transaction information could not be loaded.')
      if (reason.status === 401 || reason.status === 403) onError(reason)
    } finally { setLoading(false) }
  }

  useEffect(() => { load('monthly') }, [token, role])

  async function download(url, name) {
    setBusy(name)
    setError('')
    try {
      const response = await fetch(`${API_BASE}${url}`, { headers: { Authorization: `Bearer ${token}` } })
      if (!response.ok) {
        const payload = await response.json().catch(() => ({}))
        throw Object.assign(new Error(payload.message || `Download failed (${response.status}).`), { status: response.status })
      }
      const blob = await response.blob()
      const objectUrl = URL.createObjectURL(blob)
      const anchor = document.createElement('a')
      anchor.href = objectUrl
      anchor.download = name
      document.body.appendChild(anchor)
      anchor.click()
      anchor.remove()
      window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000)
    } catch (reason) {
      setError(reason.message || 'The document could not be downloaded.')
      if (reason.status === 401 || reason.status === 403) onError(reason)
    } finally { setBusy('') }
  }

  function submit(event) {
    event.preventDefault()
    load(period)
  }

  const summary = report?.summary
  const heading = role === 'BUYER' ? 'Purchase history' : role === 'FARMER' ? 'Sales history' : 'Platform transactions'

  return <main className="page-wrap transaction-workspace">
    <section className="market-hero transaction-hero"><div><span className="eyebrow">Verified transactions and invoices</span><h1>{heading}<br /><em>Clear records, safely saved.</em></h1><p>Completed value includes only server-verified paid transactions. Simulator records are excluded.</p></div></section>
    {error && <div className="inline-error" role="alert">{error}</div>}
    <section className="transaction-panel panel">
      <div className="transaction-heading"><div><span className="eyebrow">Transaction report</span><h2>Activity and totals</h2></div><form className="report-filters" onSubmit={submit}>
        <label>Period<select value={period} onChange={event => setPeriod(event.target.value)}><option value="daily">Daily</option><option value="weekly">Weekly</option><option value="monthly">Monthly</option><option value="custom">Custom range</option></select></label>
        {period === 'custom' && <><label>From<input type="date" value={startDate} onChange={event => setStartDate(event.target.value)} required /></label><label>Through<input type="date" value={endDate} onChange={event => setEndDate(event.target.value)} required /></label></>}
        <button className="button button-primary" disabled={loading}>{loading ? 'Loading…' : 'Apply'}</button>
      </form></div>
      {report && <>
        <p className="transaction-period">{report.period_label}</p>
        <div className="transaction-summary">
          <article><span>Transactions</span><strong>{summary.transaction_count}</strong></article>
          <article><span>Verified paid</span><strong>{summary.verified_paid_count}</strong></article>
          <article><span>Verified paid value</span><strong>INR {summary.verified_paid_value}</strong></article>
          <article><span>Live paid value</span><strong>INR {summary.live_paid_value}</strong></article>
          <article><span>Pending / review</span><strong>{summary.pending_count}</strong></article>
          <article><span>Failed</span><strong>{summary.failed_count}</strong></article>
          <article><span>Expired</span><strong>{summary.expired_count}</strong></article>
        </div>
        <div className="transaction-actions"><button className="button button-outline" disabled={busy !== ''} onClick={() => download(`/transactions/export.csv?${queryString(period, startDate, endDate)}`, `agriconnect-transactions-${report.start_date}-${report.end_date}.csv`)}>Download CSV</button><button className="button button-outline" disabled={busy !== ''} onClick={() => download(`/transactions/export.pdf?${queryString(period, startDate, endDate)}`, `agriconnect-transactions-${report.start_date}-${report.end_date}.pdf`)}>Download PDF</button></div>
        {report.items.length ? <div className="transaction-table-wrap"><table className="transaction-table"><thead><tr><th>Date</th><th>Invoice / reference</th><th>{role === 'BUYER' ? 'Farmer' : 'Buyer'}</th><th>Crop and quantity</th><th>Amount</th><th>Payment status</th></tr></thead><tbody>{report.items.map(row => <tr key={row.payment_id}><td>{row.activity_date}</td><td>{row.invoice_number || row.payment_reference}{row.invoice_id && <button className="text-button invoice-download" onClick={() => download(`/invoices/${row.invoice_id}/pdf`, `${row.invoice_number}.pdf`)} disabled={busy !== ''}>PDF invoice</button>}</td><td>{role === 'BUYER' ? row.farmer_name : row.buyer_name}</td><td>{row.crop_name} · {row.quantity} {row.quantity_unit}</td><td>{row.currency} {row.amount}</td><td><span className={`payment-badge payment-${row.status.toLowerCase()}`}>{row.display_status}</span>{row.environment === 'SANDBOX' && <small className="transaction-sandbox">Sandbox · no real transfer</small>}</td></tr>)}</tbody></table></div> : <div className="transaction-empty">No payment records in this date range.</div>}
      </>}
    </section>

    <section className="transaction-panel panel">
      <div className="transaction-heading"><div><span className="eyebrow">Immutable paid snapshots</span><h2>Invoice history</h2></div><span className="invoice-count">{invoices.length} invoices</span></div>
      {loading ? <div className="transaction-empty">Loading invoices…</div> : invoices.length ? <div className="invoice-list">{invoices.map(invoice => <article className="invoice-row" key={invoice.id}><div><strong>{invoice.invoice_number}</strong><span>{invoice.snapshot.document_label}</span><span>{invoice.snapshot.crop.name} · {invoice.snapshot.quantity} {invoice.snapshot.quantity_unit} · INR {invoice.snapshot.total_amount}</span><small>Buyer: {invoice.snapshot.buyer.name} · Farmer: {invoice.snapshot.farmer.name}</small></div><button className="button button-outline" disabled={busy !== ''} onClick={() => download(`/invoices/${invoice.id}/pdf`, `${invoice.invoice_number}.pdf`)}>{busy === `${invoice.invoice_number}.pdf` ? 'Preparing…' : 'Download invoice PDF'}</button></article>)}</div> : <div className="transaction-empty"><h3>No final invoices yet</h3><p>Final invoices appear automatically after the gateway verifies a payment as paid.</p></div>}
    </section>
  </main>
}
