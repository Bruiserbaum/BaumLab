import React from 'react'

/**
 * Keeps one page's rendering bug from blanking the whole app: the sidebar stays usable and
 * the page shows what went wrong. `resetKey` (the current path) clears the error on navigation.
 */
export default class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props)
    this.state = { error: null }
  }

  static getDerivedStateFromError(error) {
    return { error }
  }

  componentDidCatch(error, info) {
    console.error('Page crashed:', error, info?.componentStack)
  }

  componentDidUpdate(prev) {
    if (this.state.error && prev.resetKey !== this.props.resetKey) this.setState({ error: null })
  }

  render() {
    if (!this.state.error) return this.props.children
    return (
      <div className="card" style={{ borderColor: 'var(--red)', maxWidth: 720 }}>
        <h2 style={{ marginTop: 0 }}>This page hit an error</h2>
        <p style={{ color: 'var(--text-muted)' }}>
          The rest of BaumLab still works — pick another page, or try this one again.
        </p>
        <pre style={{ whiteSpace: 'pre-wrap', fontSize: 12, color: 'var(--red)' }}>
          {String(this.state.error?.message || this.state.error)}
        </pre>
        <button onClick={() => this.setState({ error: null })}>Try again</button>
      </div>
    )
  }
}
