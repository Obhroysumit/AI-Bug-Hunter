
import { useState, useEffect, useRef, useCallback } from 'react'
import './App.css'

const API_URL = 'https://ai-bug-hunter-api.onrender.com'

function parseAnalysis(value) {
  if (!value) return null
  if (typeof value === 'object') return value

  try {
    return JSON.parse(value)
  } catch {
    return null
  }
}

function App() {
  const [showForm, setShowForm] = useState(false)
  const [bugs, setBugs] = useState([])
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')
  const [screenshot, setScreenshot] = useState(null)

  const [loading, setLoading] = useState(true)
  const [submitting, setSubmitting] = useState(false)

  // Individual bug analysis loading
  const [analyzingIds, setAnalyzingIds] = useState([])
  const analyzingLockRef = useRef(new Set())

  const [copiedId, setCopiedId] = useState(null)
  const [error, setError] = useState('')

  // Code Scanner
  const [code, setCode] = useState('')
  const [language, setLanguage] = useState('Python')
  const [scanResult, setScanResult] = useState(null)
  const [scanId, setScanId] = useState(null)
  const [scanning, setScanning] = useState(false)
  const [scannerError, setScannerError] = useState('')
  const [scannerCopied, setScannerCopied] = useState(false)

  // Scan History
  const [showHistory, setShowHistory] = useState(false)
  const [history, setHistory] = useState([])
  const [historyLoading, setHistoryLoading] = useState(false)
  const [historyError, setHistoryError] = useState('')
  const [selectedScan, setSelectedScan] = useState(null)
  const [detailsLoading, setDetailsLoading] = useState(false)
  const [deletingId, setDeletingId] = useState(null)

  const formRef = useRef(null)

  // Fetch existing bugs
  const fetchBugs = useCallback(async () => {
    setLoading(true)
    setError('')

    try {
      const response = await fetch(`${API_URL}/bugs`)

      if (!response.ok) {
        throw new Error('Unable to fetch bugs')
      }

      const data = await response.json()

      if (!Array.isArray(data)) {
        throw new Error('Invalid backend response')
      }

      setBugs(data.map(bug => ({
        ...bug,
        ai_analysis: parseAnalysis(bug.ai_analysis)
      })))

    } catch (err) {
      console.error(err)
      setError('Backend connection failed. Check Python server.')

    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    fetchBugs()
  }, [fetchBugs])

  // Report new bug
  async function handleSubmit(e) {
    e.preventDefault()

    if (submitting) return

    setSubmitting(true)
    setError('')

    const formData = new FormData()
    formData.append('title', title.trim())
    formData.append('description', description.trim())

    if (screenshot) {
      formData.append('screenshot', screenshot)
    }

    try {
      const response = await fetch(`${API_URL}/report-bug`, {
        method: 'POST',
        body: formData
      })

      const data = await response.json()

      if (!response.ok) {
        throw new Error(data.detail || 'Failed to report bug')
      }

      setBugs(previous => [
        ...previous,
        { ...data.bug, ai_analysis: null }
      ])

      setTitle('')
      setDescription('')
      setScreenshot(null)

      formRef.current?.reset()
      setShowForm(false)

      alert('Bug successfully reported!')

    } catch (err) {
      console.error(err)
      setError(err.message || 'Failed to report bug')

    } finally {
      setSubmitting(false)
    }
  }

  // Analyze individual bug with Gemini AI
  async function handleAnalyze(bugId) {

    // Prevent duplicate requests for the same bug
    if (analyzingLockRef.current.has(bugId)) {
      return
    }

    // Lock only this bug
    analyzingLockRef.current.add(bugId)

    setAnalyzingIds(previous => [...previous, bugId])
    setError('')

    try {
      const response = await fetch(
        `${API_URL}/analyze-bug/${bugId}`,
        { method: 'POST' }
      )

      const data = await response.json()

      if (!response.ok) {
        throw new Error(data.detail || 'AI analysis failed')
      }

      setBugs(previous =>
        previous.map(bug =>
          bug.id === bugId
            ? {
                ...bug,
                status: 'Analyzed',
                ai_analysis: parseAnalysis(data.analysis)
              }
            : bug
        )
      )

      alert(`Bug #${bugId} AI analysis completed!`)

    } catch (err) {
      console.error(err)
      setError(err.message || 'AI analysis failed')

    } finally {

      // Unlock only this bug
      analyzingLockRef.current.delete(bugId)

      setAnalyzingIds(previous =>
        previous.filter(id => id !== bugId)
      )
    }
  }

  // Copy bug fix code
  async function handleCopy(codeText, bugId) {
    if (!codeText) return

    try {
      await navigator.clipboard.writeText(codeText)

      setCopiedId(bugId)

      setTimeout(() => {
        setCopiedId(null)
      }, 2000)

    } catch (err) {
      console.error(err)
      setError('Unable to copy code.')
    }
  }

  // Scan source code
  async function handleScanCode(e) {
    e.preventDefault()

    if (!code.trim()) {
      setScannerError('Please enter code before scanning.')
      return
    }

    if (scanning) return

    setScanning(true)
    setScannerError('')
    setScanResult(null)
    setScanId(null)
    setScannerCopied(false)

    try {
      const formData = new URLSearchParams()

      formData.append('code', code)
      formData.append('language', language)

      const response = await fetch(`${API_URL}/scan-code`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/x-www-form-urlencoded'
        },
        body: formData.toString()
      })

      const data = await response.json()

      if (!response.ok) {
        throw new Error(data.detail || 'Code scanning failed')
      }

      setScanResult(data.result)
      setScanId(data.scan_id)

      fetchHistory()

    } catch (err) {
      console.error(err)
      setScannerError(err.message || 'Unable to scan code.')

    } finally {
      setScanning(false)
    }
  }

  // Copy corrected scanner code
  async function handleCopyScannerCode() {
    if (!scanResult?.corrected_code) return

    try {
      await navigator.clipboard.writeText(
        scanResult.corrected_code
      )

      setScannerCopied(true)

      setTimeout(() => {
        setScannerCopied(false)
      }, 2000)

    } catch (err) {
      console.error(err)
      setScannerError('Unable to copy corrected code.')
    }
  }

  // Fetch all scan history
  const fetchHistory = useCallback(async () => {
    setHistoryLoading(true)
    setHistoryError('')

    try {
      const response = await fetch(`${API_URL}/scan-history`)

      const data = await response.json()

      if (!response.ok) {
        throw new Error(data.detail || 'Unable to load scan history')
      }

      if (!Array.isArray(data)) {
        throw new Error('Invalid history response')
      }

      setHistory(data)

    } catch (err) {
      console.error(err)
      setHistoryError(err.message || 'Unable to load history.')

    } finally {
      setHistoryLoading(false)
    }
  }, [])

  // Open scan history section
  function handleToggleHistory() {
    const nextState = !showHistory

    setShowHistory(nextState)
    setSelectedScan(null)

    if (nextState) {
      fetchHistory()
    }
  }

  // View single scan details
  async function handleViewDetails(id) {
    setDetailsLoading(true)
    setHistoryError('')
    setSelectedScan(null)

    try {
      const response = await fetch(
        `${API_URL}/scan-history/${id}`
      )

      const data = await response.json()

      if (!response.ok) {
        throw new Error(data.detail || 'Unable to fetch scan details')
      }

      setSelectedScan(data)

    } catch (err) {
      console.error(err)
      setHistoryError(err.message || 'Unable to fetch scan details')

    } finally {
      setDetailsLoading(false)
    }
  }

  // Delete individual scan
  async function handleDeleteScan(id) {
    const confirmed = window.confirm(
      `Are you sure you want to delete Scan #${id}?`
    )

    if (!confirmed) return

    setDeletingId(id)
    setHistoryError('')

    try {
      const response = await fetch(
        `${API_URL}/scan-history/${id}`,
        { method: 'DELETE' }
      )

      const data = await response.json()

      if (!response.ok) {
        throw new Error(data.detail || 'Delete failed')
      }

      setHistory(previous =>
        previous.filter(scan => scan.id !== id)
      )

      if (selectedScan?.id === id) {
        setSelectedScan(null)
      }

      alert('Scan history deleted successfully!')

    } catch (err) {
      console.error(err)
      setHistoryError(err.message || 'Delete failed')

    } finally {
      setDeletingId(null)
    }
  }

  // Dashboard counts
  const analyzedCount = bugs.filter(
    bug => bug.status === 'Analyzed'
  ).length

  const waitingCount = bugs.filter(
    bug => bug.status === 'Waiting'
  ).length

  // Severity class
  const getSeverityClass = severity => {
    const value = (severity || 'Medium').toLowerCase()

    if (value === 'critical') return 'critical'
    if (value === 'high') return 'high'
    if (value === 'low') return 'low'

    return 'medium'
  }

  // Format date
  const formatDate = date => {
    if (!date) return 'Date unavailable'

    const parsed = new Date(date)

    if (Number.isNaN(parsed.getTime())) return date

    return parsed.toLocaleString('en-IN', {
      dateStyle: 'medium',
      timeStyle: 'short'
    })
  }

  return (
    <div className="app">

      {/* NAVBAR */}

      <header className="navbar">
        <div className="brand">
          <h2>🐞 AI Bug Hunter</h2>
          <span>AI-Powered Developer Tool</span>
        </div>

        <div className="navbar-status">
          <span className="status-dot"></span>
          AI Agent Ready
        </div>
      </header>

      <main className="container">

        {/* HERO */}

        <section className="hero">
          <span className="hero-tag">
            ✦ Intelligent Bug Detection
          </span>

          <h1>
            Find Bugs. <span>Fix Bugs.</span> Automatically.
          </h1>

          <p className="subtitle">
            Your intelligent AI agent for automatic bug analysis
            and code fix suggestions.
          </p>
        </section>

        {error && (
          <div className="error-message">
            ⚠️ {error}
            <button onClick={() => setError('')}>×</button>
          </div>
        )}

        {/* DASHBOARD */}

        <section className="dashboard">

          <div className="card">
            <div className="card-icon">🐞</div>
            <p>Total Bugs</p>
            <h2>{bugs.length}</h2>
            <span>All reported issues</span>
          </div>

          <div className="card analyzed-card">
            <div className="card-icon">🤖</div>
            <p>Analyzed Bugs</p>
            <h2>{analyzedCount}</h2>
            <span>Processed by AI</span>
          </div>

          <div className="card waiting-card">
            <div className="card-icon">⏳</div>
            <p>Waiting Bugs</p>
            <h2>{waitingCount}</h2>
            <span>Awaiting AI analysis</span>
          </div>

        </section>

        {/* AI CODE SCANNER */}

        <section className="scanner-section">

          <div className="scanner-heading">
            <span className="hero-tag">
              ✦ AI Powered Code Review
            </span>

            <h2>💻 AI Code Scanner</h2>

            <p>
              Scan your source code, detect potential bugs
              and get AI-generated correction suggestions.
            </p>
          </div>

          <form className="scanner-form" onSubmit={handleScanCode}>

            <div className="scanner-toolbar">
              <label htmlFor="language">
                Programming Language
              </label>

              <select
                id="language"
                value={language}
                onChange={e => setLanguage(e.target.value)}
                disabled={scanning}
              >
                <option value="Python">Python</option>
                <option value="Java">Java</option>
                <option value="JavaScript">JavaScript</option>
              </select>
            </div>

            <label htmlFor="code-editor">
              Paste Your Source Code
            </label>

            <textarea
              id="code-editor"
              className="code-editor"
              placeholder="Paste your Python, Java or JavaScript code here..."
              value={code}
              onChange={e => setCode(e.target.value)}
              rows={12}
              spellCheck="false"
              required
              disabled={scanning}
            />

            <div className="scanner-actions">
              <span>{code.length} characters</span>

              <div>
                <button
                  type="button"
                  className="refresh-btn"
                  onClick={() => {
                    setCode('')
                    setScanResult(null)
                    setScanId(null)
                    setScannerError('')
                  }}
                  disabled={scanning}
                >
                  Clear Code
                </button>

                <button
                  type="submit"
                  className="report-btn"
                  disabled={scanning || !code.trim()}
                >
                  {scanning
                    ? '⏳ Scanning...'
                    : '🤖 Scan Code with AI'}
                </button>
              </div>
            </div>

          </form>

          {scannerError && (
            <div className="error-message">
              ⚠️ {scannerError}
            </div>
          )}

          {scanning && (
            <div className="empty-state">
              <h3>🤖 Gemini AI is analyzing your code...</h3>
              <p>Please wait while potential issues are identified.</p>
            </div>
          )}

          {scanResult && (
            <div className="scanner-results">

              <div className="scanner-result-heading">
                <div>
                  <span className="ai-label">
                    GEMINI AI CODE REPORT
                  </span>

                  <h3>🔍 Scan Results</h3>

                  {scanId && <p>Scan ID: #{scanId}</p>}
                </div>

                <span className={`severity-badge ${getSeverityClass(scanResult.severity)}`}>
                  {scanResult.severity || 'Medium'} Severity
                </span>
              </div>

              <div className="scanner-stats">

                <div className="card">
                  <p>Total Issues</p>
                  <h2>
                    {scanResult.total_issues ??
                      scanResult.issues?.length ?? 0}
                  </h2>
                </div>

                <div className="card">
                  <p>Scan Status</p>
                  <h2 className="scanner-status">
                    {scanResult.overall_status || 'Completed'}
                  </h2>
                </div>

              </div>

              <div className="analysis-section">
                <h4>📋 Summary</h4>
                <p>{scanResult.summary}</p>
              </div>

              <div className="analysis-section">
                <h4>🐛 Detected Issues</h4>

                {scanResult.issues?.length > 0 ? (
                  scanResult.issues.map((issue, index) => (
                    <div className="scanner-issue" key={index}>
                      <h4>{index + 1}. {issue.title}</h4>
                      <p>{issue.description}</p>

                      <p>
                        <strong>Code Location:</strong> {issue.line_hint}
                      </p>

                      <p>
                        <strong>Suggestion:</strong> {issue.suggestion}
                      </p>
                    </div>
                  ))
                ) : (
                  <p>✅ No issues detected by AI.</p>
                )}
              </div>

              {scanResult.corrected_code && (
                <div className="analysis-section">

                  <div className="code-heading">
                    <h4>💻 AI Corrected Code</h4>

                    <button
                      className="copy-btn"
                      type="button"
                      onClick={handleCopyScannerCode}
                    >
                      {scannerCopied ? '✓ Copied!' : '📋 Copy Code'}
                    </button>
                  </div>

                  <pre>
                    <code>{scanResult.corrected_code}</code>
                  </pre>

                  <p className="code-disclaimer">
                    ⚠️ AI-generated suggestion. Review and test
                    the code before using it in your project.
                  </p>

                </div>
              )}

            </div>
          )}

        </section>

        {/* SCAN HISTORY */}

        <section className="history-toggle-section">
          <button
            className="report-btn history-toggle-btn"
            onClick={handleToggleHistory}
          >
            {showHistory
              ? '▲ Hide Scan History'
              : '📚 View Scan History'}
          </button>
        </section>

        {showHistory && (
          <section className="scan-history-section">

            <div className="history-heading">
              <div>
                <span className="hero-tag">
                  ✦ Previous Code Scans
                </span>

                <h2>📚 Scan History</h2>

                <p>
                  View and manage your previously scanned code.
                </p>
              </div>

              <button
                className="refresh-btn"
                onClick={fetchHistory}
                disabled={historyLoading}
              >
                {historyLoading ? 'Loading...' : '↻ Refresh History'}
              </button>
            </div>

            {historyError && (
              <div className="error-message">
                ⚠️ {historyError}
              </div>
            )}

            <p className="history-count">
              Total Saved Scans: <strong>{history.length}</strong>
            </p>

            {historyLoading && (
              <div className="empty-state">
                <h3>Loading scan history...</h3>
                <p>Fetching previous scans from database.</p>
              </div>
            )}

            {!historyLoading && history.length === 0 && !historyError && (
              <div className="empty-state">
                <h3>No scan history found</h3>
                <p>Your completed code scans will appear here.</p>
              </div>
            )}

            {!historyLoading && history.length > 0 && (
              <div className="history-list">

                {history.map(scan => {
                  const result = parseAnalysis(scan.result) || {}

                  return (
                    <article className="history-item" key={scan.id}>

                      <div className="history-item-info">

                        <span className="bug-number">
                          SCAN #{scan.id}
                        </span>

                        <h3>
                          {scan.language} Code Scan
                        </h3>

                        <p>
                          {result.summary || 'Code analysis completed.'}
                        </p>

                        <div className="history-meta">
                          <span>
                            📅 {formatDate(scan.created_at)}
                          </span>

                          <span>
                            🐛 Issues: {result.total_issues ?? result.issues?.length ?? 0}
                          </span>

                          <span>
                            Severity: {result.severity || 'N/A'}
                          </span>
                        </div>

                      </div>

                      <div className="history-actions">

                        <button
                          className="analyze-btn"
                          onClick={() => handleViewDetails(scan.id)}
                          disabled={detailsLoading}
                        >
                          {detailsLoading && selectedScan?.id === scan.id
                            ? 'Loading...'
                            : 'View Details'}
                        </button>

                        <button
                          className="history-delete-btn"
                          onClick={() => handleDeleteScan(scan.id)}
                          disabled={deletingId === scan.id}
                        >
                          {deletingId === scan.id
                            ? 'Deleting...'
                            : '🗑 Delete'}
                        </button>

                      </div>

                    </article>
                  )
                })}

              </div>
            )}

            {detailsLoading && (
              <div className="empty-state">
                <h3>Loading scan details...</h3>
              </div>
            )}

            {selectedScan && !detailsLoading && (
              <div className="history-details">

                <div className="history-details-heading">
                  <div>
                    <span className="ai-label">
                      SAVED AI SCAN REPORT
                    </span>

                    <h3>
                      Scan Details #{selectedScan.id}
                    </h3>
                  </div>

                  <button
                    className="refresh-btn"
                    onClick={() => setSelectedScan(null)}
                  >
                    ✕ Close Details
                  </button>
                </div>

                <p>
                  <strong>Language:</strong> {selectedScan.language}
                </p>

                <p>
                  <strong>Date:</strong> {formatDate(selectedScan.created_at)}
                </p>

                <h4>Original Scanned Code</h4>

                <pre>
                  <code>{selectedScan.code}</code>
                </pre>

                <div className="analysis-section">
                  <h4>📋 AI Summary</h4>
                  <p>{selectedScan.result?.summary}</p>
                </div>

                <div className="analysis-section">
                  <h4>📊 Scan Status</h4>

                  <p>
                    {selectedScan.result?.overall_status || 'Completed'}
                  </p>

                  <p>
                    <strong>Severity:</strong>{' '}
                    {selectedScan.result?.severity || 'N/A'}
                  </p>

                  <p>
                    <strong>Total Issues:</strong>{' '}
                    {selectedScan.result?.total_issues ??
                      selectedScan.result?.issues?.length ?? 0}
                  </p>
                </div>

                <div className="analysis-section">
                  <h4>🐛 Detected Issues</h4>

                  {selectedScan.result?.issues?.length > 0 ? (
                    selectedScan.result.issues.map((issue, index) => (
                      <div className="scanner-issue" key={index}>
                        <h4>{index + 1}. {issue.title}</h4>
                        <p>{issue.description}</p>

                        <p>
                          <strong>Location:</strong> {issue.line_hint}
                        </p>

                        <p>
                          <strong>Suggestion:</strong> {issue.suggestion}
                        </p>
                      </div>
                    ))
                  ) : (
                    <p>✅ No issues detected.</p>
                  )}
                </div>

                <div className="analysis-section">
                  <div className="code-heading">
                    <h4>💻 AI Corrected Code</h4>

                    {selectedScan.result?.corrected_code && (
                      <button
                        className="copy-btn"
                        onClick={() => handleCopy(
                          selectedScan.result.corrected_code,
                          selectedScan.id
                        )}
                      >
                        {copiedId === selectedScan.id
                          ? '✓ Copied!'
                          : '📋 Copy Code'}
                      </button>
                    )}
                  </div>

                  {selectedScan.result?.corrected_code ? (
                    <pre>
                      <code>
                        {selectedScan.result.corrected_code}
                      </code>
                    </pre>
                  ) : (
                    <p>No corrected code available.</p>
                  )}
                </div>

              </div>
            )}

          </section>
        )}

        {/* BUG MANAGEMENT */}

        <div className="toolbar">

          <div>
            <h2>Bug Management</h2>
            <p>Track, analyze and resolve software issues.</p>
          </div>

          <div className="toolbar-actions">

            <button
              className="refresh-btn"
              onClick={fetchBugs}
              disabled={loading}
            >
              {loading ? '↻ Refreshing...' : '↻ Refresh'}
            </button>

            <button
              className="report-btn"
              onClick={() => setShowForm(!showForm)}
            >
              + Report a Bug
            </button>

          </div>
        </div>

        {/* REPORT BUG FORM */}

        {showForm && (
          <form
            ref={formRef}
            className="bug-form"
            onSubmit={handleSubmit}
          >

            <h2>🐛 Report New Bug</h2>

            <label>Bug Title</label>

            <input
              type="text"
              placeholder="Example: Login button not working"
              value={title}
              onChange={e => setTitle(e.target.value)}
              required
            />

            <label>Bug Description</label>

            <textarea
              placeholder="Explain what problem you are facing..."
              value={description}
              onChange={e => setDescription(e.target.value)}
              required
            />

            <label>Upload Screenshot (Optional)</label>

            <input
              type="file"
              accept="image/png,image/jpeg,image/webp"
              onChange={e => setScreenshot(e.target.files[0] || null)}
            />

            <button
              type="submit"
              className="report-btn"
              disabled={submitting}
            >
              {submitting ? 'Submitting...' : 'Submit Bug'}
            </button>

          </form>
        )}

        {/* BUG LIST */}

        <section className="bug-list">

          {loading && (
            <div className="empty-state">
              <h3>Loading bugs...</h3>
              <p>Connecting to Python backend.</p>
            </div>
          )}

          {!loading && bugs.length === 0 && (
            <div className="empty-state">
              <h3>No bugs reported yet</h3>
              <p>Your reported bugs will appear here.</p>
            </div>
          )}

          {!loading && bugs.map(bug => {

            const analysis = bug.ai_analysis
            const codeFix = analysis?.code_fix
            const severityClass = getSeverityClass(analysis?.severity)
            const isAnalyzing = analyzingIds.includes(bug.id)

            return (
              <article className="bug-item" key={bug.id}>

                <div className="bug-header">

                  <div>
                    <span className="bug-number">BUG #{bug.id}</span>
                    <h3>{bug.title}</h3>
                  </div>

                  <span className={`status-badge ${
                    bug.status === 'Analyzed' ? 'analyzed' : 'waiting'
                  }`}>
                    {bug.status}
                  </span>

                </div>

                <p className="bug-description">
                  {bug.description}
                </p>

                {bug.screenshot && (
                  <p className="screenshot-info">
                    📎 Screenshot: {bug.screenshot.split(/[\\/]/).pop()}
                  </p>
                )}

                {!analysis && (
                  <button
                    className="analyze-btn"
                    onClick={() => handleAnalyze(bug.id)}
                    disabled={isAnalyzing}
                  >
                    {isAnalyzing
                      ? '⏳ AI is analyzing...'
                      : '🤖 Analyze with AI'}
                  </button>
                )}

                {analysis && (
                  <div className="ai-result">

                    <div className="ai-result-heading">
                      <div>
                        <span className="ai-label">GEMINI AI REPORT</span>
                        <h3>🤖 AI Analysis Results</h3>
                      </div>

                      <span className={`severity-badge ${severityClass}`}>
                        {analysis.severity || 'Medium'} Severity
                      </span>
                    </div>

                    <div className="analysis-section">
                      <h4>🎯 Root Cause Analysis</h4>
                      <p>{analysis.root_cause}</p>
                    </div>

                    <div className="analysis-section">
                      <h4>💡 Suggested Solution</h4>
                      <p>{analysis.suggested_solution}</p>
                    </div>

                    {codeFix && (
                      <div className="analysis-section">

                        <div className="code-heading">
                          <div>
                            <h4>💻 AI Generated Code Fix</h4>

                            <span className="language-label">
                              {codeFix.language || 'Code'}
                            </span>
                          </div>

                          <button
                            className="copy-btn"
                            onClick={() => handleCopy(codeFix.fixed_code, bug.id)}
                          >
                            {copiedId === bug.id
                              ? '✓ Copied!'
                              : '📋 Copy Code'}
                          </button>
                        </div>

                        {codeFix.original_code && (
                          <>
                            <p className="code-label">Original Code</p>

                            <pre>
                              <code>{codeFix.original_code}</code>
                            </pre>
                          </>
                        )}

                        <p className="code-label">Suggested Fixed Code</p>

                        <pre>
                          <code>
                            {codeFix.fixed_code || 'No code fix provided.'}
                          </code>
                        </pre>

                        <p className="code-disclaimer">
                          ⚠️ AI-generated suggestion. Review and test
                          before using it in your project.
                        </p>

                      </div>
                    )}

                    <div className="analysis-section">
                      <h4>🛠️ Recommended Fix Instructions</h4>

                      <ol className="steps-list">
                        {analysis.steps?.map((step, index) => (
                          <li key={index}>{step}</li>
                        ))}
                      </ol>
                    </div>

                    <div className="analysis-section prevention">
                      <h4>🛡️ Prevention</h4>
                      <p>{analysis.prevention}</p>
                    </div>

                  </div>
                )}

              </article>
            )
          })}

        </section>

      </main>

      {/* FOOTER */}

      <footer className="footer">
        <p>
          🐞 AI Bug Hunter · Powered by Python, FastAPI & Gemini AI
        </p>
      </footer>

    </div>
  )
}

export default App
