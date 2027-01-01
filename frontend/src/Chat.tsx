import { useState, type FormEvent } from "react";
import {
  ArrowUp,
  BookOpen,
  Globe2,
  FileText,
  Sparkles,
  FolderOpen,
  RotateCcw,
} from "lucide-react";
import { statuses, type Answer, type Call } from "./api";

export function Result({ a }: { a: Answer }) {
  const x = a.execution;
  return (
    <article>
      <div className="question">{a.query}</div>
      <strong className="status">
        <Sparkles />
        {Object.hasOwn(statuses, a.answer_status)
          ? statuses[a.answer_status]
          : "Unverified"}
      </strong>
      <div className="answer">
        {a.answer ||
          (a.answer_status === "ambiguous"
            ? "Please clarify your question."
            : "No supported answer returned.")}
      </div>
      {a.missing_information.length > 0 && (
        <p>Missing: {a.missing_information.join(", ")}</p>
      )}
      {a.citations.map((c, i) => (
        <details key={i} className="source">
          <summary>
            <FileText /> {c.evidence_id} · {c.source}
            {c.page_number != null ? " · Page " + c.page_number : ""}
          </summary>
          <small>CLAIM</small>
          <p>{c.claim}</p>
          <small>PASSAGE</small>
          <blockquote>
            {c.table_header && (
              <b>
                {c.table_header}
                <br />
              </b>
            )}
            {c.quote}
          </blockquote>
          <p>
            {[c.element_kind, c.method, ...c.warnings]
              .filter(Boolean)
              .join(" · ")}
          </p>
          <details>
            <summary>Document ID</summary>
            <code>{c.doc_id}</code>
          </details>
        </details>
      ))}
      {!a.citations.length &&
        a.sources.map((s) => (
          <details key={s.doc_id}>
            <summary>{s.source}</summary>
            <code>{s.doc_id}</code>
          </details>
        ))}
      <details>
        <summary>
          {x?.path === "extract"
            ? "Deterministic extraction"
            : x?.path?.replaceAll("_", " ") || "Execution"}{" "}
          · {a.latency_ms} ms{a.cache_hit ? " · Cached" : ""}
          {x?.fallback ? " · Fallback" : ""}
        </summary>
        <p>Verification: {a.verification}</p>
        {x?.requests === 0 && !x.fallback ? (
          <p>LLM not required</p>
        ) : (
          x && (
            <>
              <p>
                {[x.provider, x.model].filter(Boolean).join(" / ") ||
                  "No provider reported"}{" "}
                {x.requests > 0 &&
                  (x.usage_source === "unknown"
                    ? "Attempt duration"
                    : "Generation") +
                    " " +
                    x.generation_ms +
                    " ms"}
              </p>
              <p>
                Tokens:{" "}
                {!["estimate", "reported"].includes(x.usage_source)
                  ? "Unavailable"
                  : a.token_usage.total_tokens +
                    " (" +
                    x.usage_source +
                    ")"}{" "}
                · Estimated cost:{" "}
                {x.estimated_usd == null ? "Unknown" : "$" + x.estimated_usd}
              </p>
              {x.fallback && <p>Fallback: {x.fallback}</p>}
            </>
          )
        )}
      </details>
    </article>
  );
}
export function Chat({
  hidden,
  call,
  general,
  library,
}: {
  hidden: boolean;
  call: Call;
  general: boolean;
  library: () => void;
}) {
  const [answers, set] = useState<Answer[]>([]);
  const [q, write] = useState("");
  const [mode, select] = useState("document");
  const [error, warn] = useState("");
  const [busy, wait] = useState(false);
  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!q.trim() || busy) return;
    wait(true);
    warn("");
    try {
      const a = await call<Answer>("/query", "POST", {
        query: q.trim(),
        mode,
        local_only: true,
      });
      set([a, ...answers]);
      write("");
    } catch (e) {
      warn((e as Error).message);
    } finally {
      wait(false);
    }
  }
  return (
    <section
      hidden={hidden}
      className={"page chat " + (!answers.length ? "empty" : "")}
    >
      {!answers.length && (
        <div className="hero">
          <div className="symbol">
            <Sparkles />
          </div>
          <h1>
            {mode === "document"
              ? "Ask your documents"
              : "Ask a general question"}
          </h1>
          <p>
            {mode === "document"
              ? "Find answers and inspect the passages behind them."
              : "Local model output is unverified. Documents are excluded."}
          </p>
        </div>
      )}
      <form className="composer" onSubmit={submit}>
        <textarea
          aria-label="Question"
          rows={3}
          placeholder={
            mode === "document"
              ? "Ask a question about your files…"
              : "Ask the local model…"
          }
          value={q}
          disabled={busy}
          maxLength={2000}
          onChange={(e) => write(e.target.value)}
          onKeyDown={(e) => {
            if (
              e.key === "Enter" &&
              !e.shiftKey &&
              !e.nativeEvent.isComposing
            ) {
              e.preventDefault();
              e.currentTarget.form?.requestSubmit();
            }
          }}
        />
        <div className="row">
          <button
            type="button"
            disabled={busy}
            aria-pressed={mode === "document"}
            onClick={() => select("document")}
          >
            <BookOpen />
            Documents
          </button>
          <button
            type="button"
            disabled={!general || busy}
            aria-pressed={mode === "general"}
            onClick={() => select("general")}
          >
            <Globe2 />
            General
          </button>
          <button
            className="primary send"
            aria-label="Submit question"
            disabled={busy || !q.trim()}
          >
            <ArrowUp />
          </button>
        </div>
      </form>
      {busy && <p role="status">Waiting for a response…</p>}
      {error && <p role="alert">{error} Review and resubmit if appropriate.</p>}
      <p className="note">
        In memory only · Each question runs independently · Newest first
      </p>
      {!answers.length ? (
        <button className="link" onClick={library}>
          <FolderOpen />
          Open document library
        </button>
      ) : (
        <button disabled={busy} onClick={() => set([])}>
          <RotateCcw />
          Clear history
        </button>
      )}
      {answers.map((a, i) => (
        <Result key={answers.length - i} a={a} />
      ))}
    </section>
  );
}
