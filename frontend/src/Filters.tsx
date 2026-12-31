import { ChevronDown, Plus, Search, SlidersHorizontal, X } from "lucide-react";
import { useState, type FormEvent } from "react";
import type { InputError, SearchDraft } from "./criteria";

type Props = {
  draft: SearchDraft;
  setDraft: (draft: SearchDraft) => void;
  error: InputError | null;
  onSearch: (event: FormEvent<HTMLFormElement>) => void;
  onReset: () => void;
};

const examples = ["XXXXX12345", "98765XXXXX", "X9X9X9X9X9X"];

function focus(id: string) {
  requestAnimationFrame(() => document.getElementById(id)?.focus());
}

export function Filters({ draft, setDraft, error, onSearch, onReset }: Props) {
  const [advanced, setAdvanced] = useState(false);
  const showAdvanced = advanced || error?.field === "minimum" || error?.field === "maximum";
  function changePattern(index: number, value: string) {
    setDraft({ ...draft, patterns: draft.patterns.map((pattern, i) => i === index ? value : pattern) });
  }

  function changePatterns(patterns: string[], index: number) {
    setDraft({ ...draft, patterns });
    focus(`pattern-${index}`);
  }

  function fieldError(id: string) {
    return error?.field === id
      ? <p className="field-error" id={`${id}-error`} role="alert">{error.message}</p> : null;
  }

  return (
    <form className="panel filters" onSubmit={onSearch} noValidate aria-labelledby="filters-title">
      <div className="filter-heading">
        <h2 id="filters-title">Search filters</h2>
        <button type="button" className="text-button" onClick={onReset}>Reset</button>
      </div>
      <fieldset className="pattern-section">
        <legend>Number pattern</legend>
        <p id="pattern-hint" className="hint">Use X for any digit. Enter 10–12 characters.</p>
        <div className="pattern-inputs">
          {draft.patterns.map((value, index) => {
            const id = `pattern-${index}`;
            const invalid = error?.field === id;
            return (
              <div key={id}>
                <div className="pattern-line">
                  <label className="sr-only" htmlFor={id}>Pattern {index + 1}</label>
                  <input id={id} className="mono" value={value} placeholder={index === 0 ? "XXXXXXXXXX" : "Another pattern"}
                    autoComplete="off" spellCheck={false} autoCapitalize="characters" aria-invalid={invalid || undefined}
                    aria-describedby={invalid ? `${id}-error pattern-hint` : "pattern-hint"}
                    onChange={(event) => changePattern(index, event.target.value.toUpperCase())} />
                  {draft.patterns.length > 1 && (
                    <button type="button" className="icon-button" aria-label={`Remove pattern ${index + 1}`}
                      onClick={() => changePatterns(draft.patterns.filter((_, i) => i !== index), Math.max(0, index - 1))}>
                      <X size={16} />
                    </button>
                  )}
                </div>
                {fieldError(id)}
              </div>
            );
          })}
        </div>
        <div className="examples" aria-label="Pattern examples">
          {examples.map((example) => <button type="button" className="example mono" key={example}
            onClick={() => { changePattern(0, example); focus("pattern-0"); }}>{example}</button>)}
        </div>
        {draft.patterns.length > 1 && <p className="hint">Results can match any of these patterns.</p>}
        <button type="button" className="text-button add-pattern" disabled={draft.patterns.length >= 10}
          onClick={() => changePatterns([...draft.patterns, ""], draft.patterns.length)}>
          <Plus size={15} /> Add pattern
        </button>
      </fieldset>
      <button type="button" className="button secondary advanced-toggle" aria-expanded={showAdvanced}
        aria-controls="other-filters" onClick={() => setAdvanced(!showAdvanced)}>
        <SlidersHorizontal size={15} /> More filters <ChevronDown size={15} />
      </button>
      <div className={`other-filters ${showAdvanced ? "expanded" : ""}`} id="other-filters">
        <div className="field">
          <label htmlFor="scope">Match scope</label>
          <div className="select">
            <select id="scope" value={draft.scope} onChange={(event) => setDraft({ ...draft, scope: event.target.value as SearchDraft["scope"] })}>
              <option value="auto">National or full number</option>
              <option value="full">Exact length only</option>
            </select>
            <ChevronDown size={15} />
          </div>
        </div>
        <fieldset>
          <legend>Number range <span className="optional">Optional</span></legend>
          <div className="range">
            {(["minimum", "maximum"] as const).map((field) => (
              <div className="field" key={field}>
                <label htmlFor={field}>{field === "minimum" ? "From" : "To"}</label>
                <input id={field} className="mono" value={draft[field]} inputMode="numeric"
                  placeholder={field === "minimum" ? "0000000000" : "9999999999"}
                  aria-invalid={error?.field === field || undefined}
                  aria-describedby={error?.field === field ? `${field}-error` : undefined}
                  onChange={(event) => setDraft({ ...draft, [field]: event.target.value })} />
                {fieldError(field)}
              </div>
            ))}
          </div>
        </fieldset>
        <div className="field">
          <label htmlFor="availability">Availability</label>
          <div className="select">
            <select id="availability" value={draft.availability}
              onChange={(event) => setDraft({ ...draft, availability: event.target.value as SearchDraft["availability"] })}>
              <option value="available">Available only</option>
              <option value="all">All statuses</option>
              <option value="unavailable">Unavailable only</option>
            </select>
            <ChevronDown size={15} />
          </div>
        </div>
      </div>
      <button className="button primary search-button" type="submit"><Search size={17} /> Search numbers</button>
    </form>
  );
}
