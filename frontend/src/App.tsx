import { useCallback, useEffect, useState, type FormEvent } from "react";
import { ArrowDownUp, ArrowLeft, ArrowRight, ChevronDown, Clock3, Copy, LockKeyhole, Search } from "lucide-react";
import { ApiError, search, type Criteria, type Hold, type SearchPage, type Sort } from "./api";
import { applyDraft, emptyDraft, explainMatches, initialCriteria, validateDraft, type InputError, type SearchDraft } from "./criteria";
import { Filters } from "./Filters";
import { countdown, useHolds } from "./useHolds";

type Query = { criteria: Criteria; cursors: (string | null)[]; index: number; showMatchDetails: boolean };
type View = { query: Query } & (
  { page: SearchPage; elapsedMs: number; error?: never } | { page?: never; elapsedMs?: never; error: string }
);
const firstPage = (criteria: Criteria, showMatchDetails = false): Query => ({
  criteria, cursors: [null], index: 0, showMatchDetails,
});

export function App() {
  const [draft, setDraft] = useState(emptyDraft);
  const [error, setError] = useState<InputError | null>(null);
  const [query, setQuery] = useState(() => firstPage(initialCriteria));
  const [view, setView] = useState<View | null>(null);
  const [copyStatus, setCopyStatus] = useState<{ hold: Hold; copied: boolean } | null>(null);
  const refresh = useCallback(() => setQuery((current) => ({ ...current })), []);
  const { holds, now, pending, notice, placeHold } = useHolds(refresh);

  useEffect(() => {
    const controller = new AbortController();
    const startedAt = performance.now();
    search(query.criteria, query.cursors[query.index], controller.signal).then(
      (page) => {
        if (controller.signal.aborted) return;
        setView({ query, page, elapsedMs: performance.now() - startedAt });
      },
      (failure: unknown) => {
        if (controller.signal.aborted) return;
        const message = failure instanceof ApiError && query.index > 0 && failure.status === 422
          ? "This page has expired. Start a new search to see current results."
          : "We couldn’t load numbers. Check your connection and try again.";
        setView({ query, error: message });
      },
    );
    return () => controller.abort();
  }, [query]);

  useEffect(() => {
    if (notice?.type === "success") document.getElementById("holds-title")?.focus();
    if (notice?.type === "error") document.getElementById("results-title")?.focus({ preventScroll: true });
  }, [notice]);

  function updateDraft(next: SearchDraft) {
    setDraft(next);
    setError(null);
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const validation = validateDraft(draft);
    setError(validation);
    if (validation) {
      requestAnimationFrame(() => document.getElementById(validation.field)?.focus());
      return;
    }
    const criteria = applyDraft(draft, query.criteria);
    const showMatchDetails = criteria.patterns.length > 1 && draft.patterns.some((value) => value.trim());
    setQuery(firstPage(criteria, showMatchDetails));
    if (window.matchMedia("(max-width: 760px)").matches) {
      requestAnimationFrame(() => document.getElementById("results-title")?.focus());
    }
  }

  function reset() {
    updateDraft(emptyDraft);
    setQuery(firstPage(initialCriteria));
  }

  const current = view?.query === query ? view : null;
  const page = current?.page;
  const loading = !current;
  const total = page?.total_results;

  function nextPage() {
    if (!page?.next_cursor) return;
    setQuery({ ...query, index: query.index + 1, cursors: [
      ...query.cursors.slice(0, query.index + 1), page.next_cursor,
    ] });
  }

  async function copyNumber(hold: Hold) {
    try {
      await navigator.clipboard.writeText(hold.number);
      setCopyStatus({ hold, copied: true });
    } catch {
      setCopyStatus({ hold, copied: false });
    }
  }

  return (
    <>
      <a className="skip-link" href="#main">Skip to search</a>
      <header className="topbar">
        <div className="wrap topbar-inner">
          <div className="wordmark"><img src="/mark.svg" alt="" width="34" height="34" /> Number Search</div>
          <a className="holds-link" href="#your-holds">
            <Clock3 size={16} /> Your holds {holds.length > 0 && <span>{holds.length}</span>}
          </a>
        </div>
      </header>
      <main id="main" className="wrap">
        <div className="intro">
          <h1>Find a mobile number</h1>
          <p>Search for a digit pattern and hold an available number for five minutes.</p>
        </div>
        <div className="workspace">
          <aside className="rail">
            <Filters draft={draft} setDraft={updateDraft} error={error} onSearch={submit} onReset={reset} />
            <section className={`hold-panel ${holds.length ? "has-holds" : ""}`} id="your-holds" aria-labelledby="holds-title">
              <h2 id="holds-title" tabIndex={-1}><Clock3 size={17} /> Your holds</h2>
              {holds.length === 0 ? <p className="hint">No active holds.</p> : (
                <ul className="hold-list">
                  {holds.map((hold) => (
                    <li key={hold.id}>
                      <span className="mono">{hold.number}</span>
                      <span className="hold-tools">
                        <span className="timer mono" role="timer" aria-label={`Time remaining for ${hold.number}`}>
                          {countdown(hold.expires_at, now)}
                        </span>
                        <button type="button" className="icon-button copy-button" aria-label={`Copy ${hold.number}`}
                          onClick={() => void copyNumber(hold)}><Copy size={14} /></button>
                      </span>
                    </li>
                  ))}
                </ul>
              )}
              {copyStatus && holds.includes(copyStatus.hold) && (
                <p className="hint" role="status">{copyStatus.copied ? "Number copied."
                  : "Couldn’t copy automatically. You can select and copy the number."}</p>
              )}
            </section>
          </aside>
          <section className="panel results" aria-labelledby="results-title">
            <div className="results-heading">
              <div>
                <h2 id="results-title" tabIndex={-1}>Search results</h2>
                <p className="hint results-count" role="status">
                  {loading ? "Searching…" : total != null ? `${total.toLocaleString()} ${total === 1 ? "result" : "results"} found`
                    : page ? `${page.results.length} ${page.results.length === 1 ? "number" : "numbers"} on this page` : "Results unavailable"}
                  {current?.elapsedMs !== undefined && (
                    <> <span aria-hidden="true">·</span>{" "}
                      <span className="search-timing">Returned in {current.elapsedMs < 1 ? "<1" : Math.round(current.elapsedMs)} ms</span>
                    </>
                  )}
                </p>
              </div>
              <div className="select sort">
                <ArrowDownUp size={15} className="sort-icon" />
                <label className="sr-only" htmlFor="sort">Sort results</label>
                <select id="sort" value={query.criteria.sort}
                  onChange={(event) => setQuery(firstPage({ ...query.criteria, sort: event.target.value as Sort }, query.showMatchDetails))}>
                  <option value="number_asc">Number ascending</option>
                  <option value="number_desc">Number descending</option>
                  <option value="availability">Available first</option>
                  <option value="pattern">Longest digit repeat</option>
                </select>
                <ChevronDown size={15} />
              </div>
            </div>
            {notice && <div className={`notice ${notice.type}`} role={notice.type === "error" ? "alert" : "status"}>{notice.text}</div>}
            <div aria-busy={loading}>
              {loading ? (
                <div className="skeleton" aria-hidden="true">
                  {Array.from({ length: 8 }, (_, index) => <div key={index}><span /><span /><span /></div>)}
                </div>
              ) : current.error ? (
                <div className="message">
                  <h3>Search couldn’t load</h3><p>{current.error}</p>
                  <button type="button" className="button secondary" onClick={() => query.index
                    ? setQuery(firstPage(query.criteria, query.showMatchDetails)) : refresh()}>
                    {query.index ? "Back to first page" : "Try again"}
                  </button>
                </div>
              ) : !page?.results.length ? (
                <div className="message">
                  <Search size={23} />
                  <h3>No matching numbers</h3>
                  <p>Try using more Xs, widening the range, or changing availability.</p>
                  <button type="button" className="button secondary" onClick={reset}>Reset filters</button>
                </div>
              ) : (
                <table aria-label="Matching mobile numbers">
                  <thead><tr><th scope="col">Mobile number</th><th scope="col">Availability</th><th scope="col"><span className="sr-only">Action</span></th></tr></thead>
                  <tbody>
                    {page.results.map((match) => {
                      const { patterns, positions } = explainMatches(match.number, query.criteria.patterns, query.criteria.scope);
                      return (
                        <tr key={match.id}>
                          <td className="number">
                            <span className="sr-only">{match.number}</span>
                            <span className="mono" aria-hidden="true">
                              {[...match.number].map((digit, index) => positions.has(index)
                                ? <mark key={index}>{digit}</mark> : <span key={index}>{digit}</span>)}
                            </span>
                            {query.showMatchDetails && patterns.length > 0 && (
                              <details className="match-detail">
                                <summary>Why this matched<span className="sr-only"> {match.number}</span></summary>
                                <ul aria-label="Matching patterns">
                                  {patterns.map((pattern) => <li key={pattern}><code>{pattern}</code></li>)}
                                </ul>
                              </details>
                            )}
                          </td>
                          <td><span className={`availability ${match.available ? "available" : ""}`}>
                            <span aria-hidden="true" />{match.available ? "Available" : "Unavailable"}
                          </span></td>
                          <td className="row-action">
                            {match.available && <button type="button" className="button hold-button"
                              aria-label={`Hold ${match.number}`} disabled={pending !== null}
                              onClick={() => void placeHold(match)}>
                              <LockKeyhole size={14} /> {pending === match.id ? "Holding…" : "Hold"}
                            </button>}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              )}
            </div>
            <nav className="pagination" aria-label="Search result pages">
              <span>Page {query.index + 1}</span>
              <div>
                <button type="button" className="button secondary" disabled={loading || query.index === 0}
                  onClick={() => setQuery({ ...query, index: query.index - 1 })}><ArrowLeft size={15} /> Previous</button>
                <button type="button" className="button secondary" disabled={loading || !page?.next_cursor}
                  onClick={nextPage}>Next <ArrowRight size={15} /></button>
              </div>
            </nav>
          </section>
        </div>
      </main>
    </>
  );
}
