import { useState, useEffect } from "react";
import { Download, RefreshCw } from "lucide-react";
import { type Call } from "./api";
import "./analytics.css";

type Numbers = Record<string, number>;
type Report = {
  workload: string;
  requests: number;
  latest: number | null;
  as_of: number;
  seconds: number;
  per_hour: number;
  hit_rate: number | null;
  cache_n: number;
  volume: number[];
  counts: Record<string, Numbers>;
  totals: Numbers;
  latency: Record<string, Numbers>;
  drops_since_start: number;
  truncated: boolean;
  incomplete: boolean;
  retention_limited: boolean;
  drop_tracking_limited: boolean;
  last_write_ms: number | null;
  retention_days: number;
};
type Run = {
  task: string;
  profile: string;
  split: string;
  run: string;
  revision: string;
  implementation: string;
  environment: string;
  timestamp: number;
  fingerprint: string;
  version: number;
  dataset: string;
  n: number;
  configuration: string;
  components: string;
  settings: Record<string, string | number | null>;
  metrics: Numbers;
};
type Archive = { runs: Run[]; definitions: Record<string, string> };
const tabs = ["Overview", "Models", "Documents", "Health", "Evaluations"];
const fmt = (n: number | undefined | null) =>
  n == null
    ? "Unknown"
    : n.toLocaleString("en-US", { maximumFractionDigits: 3 });
const date = (n: number) => new Date(n * 1000).toLocaleString();
const labels: Record<string, string> = {
  path: "Execution path",
  outcome: "HTTP outcomes",
  extract: "Evidence extraction",
  cached: "Cached response",
  general: "General inference",
  abstain: "Abstained",
  clarify: "Clarification requested",
  ranked_highlights: "Ranked evidence",
  none: "None",
  usage: "Token accounting",
  estimate: "Estimated",
  no_cloud: "No cloud charges",
  lookup: "Cache lookup",
  admission: "Cache storage",
  invalidation: "Cache invalidation",
  request: "All requests",
  hit_request: "Cache hit",
  miss_request: "Cache miss",
  bypass_request: "Cache bypass",
  error_request: "Cache error",
  discarded_request: "Discarded cache entry",
  list: "Document listing",
  ocr: "OCR",
  http: "HTTP status",
  pdf: "PDF",
  csv: "CSV",
  bm25: "BM25",
  rr: "Mean reciprocal rank",
  ndcg: "Normalized discounted gain",
  cer: "Character error rate",
  p50_ms: "Median (ms)",
  p95_ms: "P95 (ms)",
  index_ms: "Indexing (ms)",
  verification: "Evidence checks",
  budget_extract: "Extraction after budget limit",
  invalid_output_extract: "Extraction after invalid output",
  validated_copy: "Validated quotation",
  legacy: "Legacy pipeline",
  insufficient: "Insufficient evidence",
};
const label = (s: string) =>
  Object.hasOwn(labels, s)
    ? labels[s]
    : s
        .replace(/:latest_request$/, " request")
        .replaceAll("_", " ")
        .replace(/^./, (c) => c.toUpperCase());
function ms(n: number | undefined | null) {
  if (n == null) return "Unknown";
  if (n > 0 && n < 0.01) return "<0.01";
  return n.toLocaleString("en-US", {
    maximumFractionDigits: n < 1 ? 2 : n < 100 ? 1 : 0,
  });
}
const metric = (key: string, v: number) =>
  key.endsWith("_ms") ? ms(v) : fmt(v);
export function rate(n: number, d: number) {
  return d ? ((100 * n) / d).toFixed(2) + "%" : "No sample";
}
export function compatible(a: Run, b: Run) {
  return (
    [
      "task",
      "dataset",
      "fingerprint",
      "version",
      "split",
      "implementation",
      "components",
      "n",
      "environment",
    ] as const
  ).every((k) => a[k] === b[k]);
}
function Bars({ title, values }: { title: string; values?: Numbers }) {
  const items = Object.entries(values ?? {});
  const max = Math.max(1, ...Object.values(values ?? {}));
  return (
    <section className="tile">
      <h3>{title}</h3>
      {!items.length && <p>No observations</p>}
      {items.map(([k, v]) => (
        <div className="bar" key={k}>
          <span>{label(k)}</span>
          <meter aria-label={label(k)} min={0} max={max} value={v} />
          <b>{fmt(v)}</b>
        </div>
      ))}
    </section>
  );
}
function Latency({ values }: { values: Record<string, Numbers> }) {
  return (
    <section className="tile">
      <h3>Latency · milliseconds</h3>
      <p>
        Median and nearest-rank tails. Small samples can have identical tails.
      </p>
      <div
        className="timings"
        role="region"
        aria-label="Latency measurements"
        tabIndex={0}
      >
        <table>
          <thead>
            <tr>
              {["Operation", "Samples", "p50", "p95", "p99"].map((h) => (
                <th scope="col" key={h}>
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {Object.entries(values).map(([k, v]) => (
              <tr key={k}>
                <th scope="row">{label(k.replace(/_ms$/, ""))}</th>
                <td>
                  {fmt(v.n)}
                  {v.n < 20 ? "*" : ""}
                </td>
                <td>{ms(v.p50)}</td>
                <td>{ms(v.p95)}</td>
                <td>{ms(v.p99)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p>
        * Fewer than 20 samples. At fewer than 100 samples p99 is the maximum.
      </p>
      <details>
        <summary>Minimum, mean and maximum (ms)</summary>
        {Object.entries(values).map(([k, v]) => (
          <p key={k}>
            {label(k.replace(/_ms$/, ""))} &middot; {ms(v.min)} / {ms(v.mean)} /{" "}
            {ms(v.max)}
          </p>
        ))}
      </details>
    </section>
  );
}
function Volume({ data: d }: { data: Report }) {
  const max = Math.max(...d.volume, 1);
  const start = d.as_of - d.seconds;
  const tick = (t: number) =>
    new Date(t * 1000).toLocaleString(
      undefined,
      d.seconds <= 86400
        ? { hour: "2-digit", minute: "2-digit", hour12: false }
        : { month: "short", day: "numeric" },
    );
  return (
    <section className="tile">
      <h3>Request volume</h3>
      <p>Counts per {fmt(d.seconds / 720)} minutes · local time</p>
      <svg
        role="img"
        aria-label="Requests by interval, counts available below"
        className="plot"
        viewBox="0 0 360 118"
      >
        {[0, 0.5, 1].map((i) => (
          <path key={i} d={"M0 " + (114 - i * 92) + " H360"} stroke="#37435a" />
        ))}
        {d.volume.map((n, i) => (
          <g key={i}>
            <rect
              x={i * 30 + 4}
              y={114 - (92 * n) / max}
              width="22"
              height={(92 * n) / max}
              rx="3"
              fill="#67e3d0"
            />
            <text
              fill="#e3eeff"
              fontSize="11"
              textAnchor="middle"
              x={i * 30 + 15}
              y={107 - (92 * n) / max}
            >
              {n || ""}
            </text>
          </g>
        ))}
      </svg>
      <div className="range">
        {[0, 0.25, 0.5, 0.75, 1].map((x) => (
          <span key={x}>{tick(start + x * d.seconds)}</span>
        ))}
      </div>
      <details>
        <summary>Interval start and count</summary>
        {d.volume.map((n, i) => (
          <p key={i}>
            {date(start + (i * d.seconds) / 12)} · {n}
          </p>
        ))}
      </details>
    </section>
  );
}
function Operations({ data: d, tab }: { data: Report; tab: string }) {
  const c = d.counts,
    t = d.totals;
  const success = c.outcome?.success ?? 0;
  const q = c.operation?.query ?? 0;
  const uploads = c.operation?.upload ?? 0;
  const cards = [
    ["Queries", String(q), d.requests + " operations"],
    [
      "Request success rate",
      rate(success, d.requests),
      success + " / " + d.requests,
    ],
    [
      "Query p95",
      q ? ms(d.latency.query_ms?.p95) + " ms" : "No sample",
      "n=" + q,
    ],
    [
      "Cache hit rate",
      d.hit_rate == null ? "No sample" : rate(c.lookup?.hit ?? 0, d.cache_n),
      "n=" + d.cache_n,
    ],
    [
      "Upload success",
      rate(c.upload_outcome?.success ?? 0, uploads),
      "n=" + uploads,
    ],
    [
      "Abstentions",
      String(c.answer?.insufficient ?? 0),
      "Insufficient evidence",
    ],
  ];
  const groups: Record<string, string[]> = {
    Overview: ["outcome", "path", "answer", "error"],
    Models: [
      "model",
      "provider",
      "generation",
      "failure",
      "fallback",
      "verification",
      "usage",
      "cost",
      "mode",
      "search",
    ],
    Documents: [
      "upload_outcome",
      "type",
      "layout",
      "extraction",
      "delete_outcome",
    ],
    Health: [
      "operation",
      "http",
      "query_outcome",
      "lookup",
      "admission",
      "invalidation",
      "error",
      "failure",
    ],
  };
  return (
    <>
      <p className="stamp">
        {d.workload === "synthetic"
          ? "Synthetic workload"
          : "Application workload"}{" "}
        · {d.requests} recorded · Latest {d.latest ? date(d.latest) : "—"} ·{" "}
        {d.seconds / 3600} h
      </p>
      {(d.incomplete || d.truncated || d.drops_since_start > 0) && (
        <p role="alert">
          Incomplete coverage · {d.drops_since_start} dropped since startup{" "}
          {d.retention_limited && "Retention may exclude activity. "}
          {d.drop_tracking_limited && "Drop accounting limited. "}
          {d.truncated ? "· newest 5,000 only" : ""}
        </p>
      )}
      {!d.requests ? (
        <section className="tile">
          <h3>No operations recorded in this window</h3>
          <p>Submit a query or upload a document, then refresh.</p>
        </section>
      ) : (
        <>
          {tab === "Overview" && (
            <>
              <div className="kpis">
                {cards.map(([title, value, hint]) => (
                  <div className="tile" key={title}>
                    <p>{title}</p>
                    <strong>{value}</strong>
                    <p>{hint}</p>
                  </div>
                ))}
              </div>
              <p className="stamp">
                Request success counts HTTP responses below 400. Neither HTTP
                success nor evidence checks measure answer accuracy.
              </p>
              <Volume data={d} />
            </>
          )}
          {tab === "Models" && (
            <section className="tile">
              <h3>Observed inference</h3>
              <p>
                Reported tokens {fmt(t.reported_tokens)} · Estimated tokens{" "}
                {fmt(t.estimate_tokens)}
              </p>
              <p>
                Estimated spend{" "}
                {t.estimated_usd == null ? "Unknown" : "$" + t.estimated_usd} ·{" "}
                {c.cost?.estimated ?? 0} priced · {c.cost?.unknown ?? 0} unknown
                · {c.cost?.no_cloud ?? 0} without cloud charges
              </p>
              <p>
                Deterministic extraction requires no LLM. Fallback can follow an
                attempted call. Local resource costs are unpriced. Cloud
                adapters have contract tests only.
              </p>
            </section>
          )}
          {tab === "Documents" && (
            <section className="tile">
              <h3>Newly indexed material</h3>
              <p>
                {fmt(t.pages)} pages · {fmt(t.chunks)} chunks ·{" "}
                {fmt(t.warnings)} warnings
              </p>
              <p>
                Duplicates excluded from totals. Ingestion success does not
                measure accuracy.
              </p>
            </section>
          )}
          {tab === "Health" && (
            <section className="tile">
              <h3>Collection health</h3>
              <p>
                {fmt(d.per_hour)} retained operations/hour · last tenant write{" "}
                {ms(d.last_write_ms)} ms · {d.drops_since_start} dropped since
                startup · retention {d.retention_days} days
              </p>
              <p>
                Cache rate includes hits and misses only. No infrastructure
                uptime probe.
              </p>
            </section>
          )}
          <div className="pairs">
            {groups[tab].map((k) => (
              <Bars title={label(k)} key={k} values={c[k]} />
            ))}
          </div>
          <Latency values={d.latency} />
        </>
      )}
    </>
  );
}
function Highlights({ run }: { run: Run }) {
  const m = run.metrics;
  const ratio = (v: number, n: number) =>
    v == null || !n ? "Unknown" : fmt(v) + " / " + fmt(n);
  const metrics: Record<string, string[][]> = {
    retrieval: [
      ["Recall at 5", fmt(m.recall)],
      ["Precision at 5", fmt(m.precision)],
      ["Negative acceptance", fmt(m.negative_accept)],
    ],
    answer: [
      ["Exact value sets", ratio(m.exact, m.positive_n)],
      ["Reference values", ratio(m.recovered, m.required)],
      ["Supported citations", ratio(m.supported, m.citations)],
    ],
    model: [
      ["Valid JSON schema", ratio(m.structured, run.n)],
      ["Exact value sets", ratio(m.exact, m.positive_n)],
      ["Correct abstentions", ratio(m.abstained, m.negative_n)],
    ],
    extraction: [
      ["Exact pages", ratio(m.exact_pages, run.n)],
      ["OCR pages", fmt(m.ocr_pages)],
      ["Character error rate", fmt(m.cer)],
    ],
    routing: [["Explicit mode matches", ratio(m.route_correct, run.n)]],
  };
  return (
    <div className="kpis">
      {metrics[run.task]?.map(([k, v]) => (
        <div className="tile" key={k}>
          <p>{k}</p>
          <strong>{v}</strong>
        </div>
      ))}
    </div>
  );
}
function Evaluations({ archive }: { archive: Archive }) {
  const [task, setTask] = useState("retrieval");
  const [split, setSplit] = useState("final");
  const [chosen, choose] = useState("");
  const [other, compare] = useState("");
  const runs = archive.runs.filter((r) => r.task === task && r.split === split);
  const a = runs.find((r) => r.run === chosen) ?? runs[0];
  const b = archive.runs.find((r) => r.run === other);
  const option = (r: Run) => (
    <option key={r.run} value={r.run}>
      {r.task} · {r.profile} · {r.split} · {date(r.timestamp)}
    </option>
  );
  return (
    <>
      <div className="controls">
        <span>Atlas synthetic v1</span>
        <label>
          Task
          <select
            aria-label="Task"
            value={task}
            onChange={(e) => {
              setTask(e.target.value);
              compare("");
            }}
          >
            {["retrieval", "answer", "extraction", "routing", "model"].map(
              (k) => (
                <option key={k}>{k}</option>
              ),
            )}
          </select>
        </label>
        <label>
          Split
          <select
            aria-label="Split"
            value={split}
            onChange={(e) => {
              setSplit(e.target.value);
              compare("");
            }}
          >
            <option>final</option>
            <option>dev</option>
          </select>
        </label>
      </div>
      {a ? (
        <>
          <div className="controls">
            <label>
              Run
              <select
                aria-label="Run"
                value={a.run}
                onChange={(e) => choose(e.target.value)}
              >
                {runs.map(option)}
              </select>
            </label>
            <label>
              Compare with
              <select
                aria-label="Compare with"
                value={other}
                onChange={(e) => compare(e.target.value)}
              >
                <option value="">None</option>
                {archive.runs.map(option)}
              </select>
            </label>
          </div>
          {b && !compatible(a, b) && (
            <p role="alert">
              Incompatible runs. Select matching dataset, split, environment,
              task and evaluator.
            </p>
          )}
          <Highlights run={a} />
          <section className="tile">
            <h3>
              {a.profile} · n={a.n}
            </h3>
            <p>
              {a.components} · {date(a.timestamp)}
            </p>
            <p>
              Small synthetic sample. Automatic scoring only. Model tests use
              supplied records and include model load time. JSON validity alone
              cannot establish correctness. Retrieval uses K=5. Exact values do
              not establish full answer correctness.
            </p>
            {b && compatible(a, b) && (
              <p>
                Left {a.profile} · Right {b.profile}
              </p>
            )}
            {Object.entries(a.metrics).map(([key, v]) => (
              <details key={key}>
                <summary>
                  {label(key)} · <b>{metric(key, v)}</b>
                  {b && compatible(a, b)
                    ? " / " + metric(key, b.metrics[key])
                    : ""}
                </summary>
                <p>{archive.definitions[key]}</p>
              </details>
            ))}
            <details>
              <summary>Provenance and configuration</summary>
              {[a, ...(b && compatible(a, b) ? [b] : [])].map((r, i) => (
                <pre key={i}>
                  {JSON.stringify({ ...r, metrics: undefined }, null, 2)}
                </pre>
              ))}
            </details>
          </section>
        </>
      ) : (
        <section className="tile">
          <h3>No published runs for this selection.</h3>
          <p>
            Choose another task or split, or ask the operator to run{" "}
            <code>
              python -m scripts.evaluate_atlas --split {split}
              {task === "model" ? " --models" : ""}
            </code>{" "}
            and publish the validated archive beside the identity database.
          </p>
        </section>
      )}
      <section className="tile">
        <h3>Historical evidence · Milestone 05</h3>
        <p>
          Documented X results · 38/40 category successes · 16/18 complete value
          sets · 30/32 reference values · 0/15 nonempty negative answers.
          Distinct tests and denominators. Not comparable to Atlas v1.
        </p>
      </section>
    </>
  );
}
export function Analytics({ call }: { call: Call }) {
  const [tab, select] = useState("Overview");
  const [hours, range] = useState("24");
  const [refresh, reload] = useState(0);
  const [data, set] = useState<Report>();
  const [runs, archive] = useState<Archive>();
  const [error, warn] = useState("");
  const evaluations = tab === "Evaluations";
  useEffect(() => {
    let live = true;
    warn("");
    set(undefined);
    archive(undefined);
    const promise = evaluations
      ? call<Archive>("/analytics/evaluations").then((r) => {
          if (live) archive(r);
        })
      : call<Report>("/analytics?hours=" + hours).then((r) => {
          if (live) set(r);
        });
    promise.catch(() => {
      if (live)
        warn(
          "Data unavailable. Check access or collection health and refresh.",
        );
    });
    return () => {
      live = false;
    };
  }, [call, hours, refresh, evaluations]);
  async function download() {
    try {
      const result = evaluations
        ? await call<Archive>("/analytics/evaluations")
        : await call<Report>("/analytics/export?hours=" + hours);
      const a = document.createElement("a");
      a.href = URL.createObjectURL(
        new Blob([JSON.stringify(result)], { type: "application/json" }),
      );
      a.download = evaluations ? "atlas-evaluations.json" : "atlas.json";
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    } catch {
      warn("Export unavailable.");
    }
  }
  return (
    <section className="page analytics">
      <div className="controls">
        <h1>
          {
            (
              {
                Overview: "Activity overview",
                Models: "Model execution",
                Documents: "Document processing",
                Health: "Operational health",
                Evaluations: "Evaluation history",
              } as Record<string, string>
            )[tab]
          }
        </h1>
        {!evaluations && (
          <select
            aria-label="Time range"
            value={hours}
            onChange={(e) => range(e.target.value)}
          >
            {Object.entries({
              "1": "Last hour",
              "24": "Last 24 hours",
              "168": "Last 7 days",
              "720": "Last 30 days",
            }).map(([k, v]) => (
              <option value={k} key={k}>
                {v}
              </option>
            ))}
          </select>
        )}
        <button onClick={() => reload((x) => x + 1)}>
          <RefreshCw />
          Refresh
        </button>
        {((data && !evaluations) || (evaluations && runs)) && (
          <button onClick={download}>
            <Download />
            JSON
          </button>
        )}
      </div>
      <div className="controls tabs">
        {tabs.map((k) => (
          <button key={k} aria-pressed={tab === k} onClick={() => select(k)}>
            {k}
          </button>
        ))}
      </div>
      {error ? (
        <p role="alert">{error}</p>
      ) : evaluations && runs ? (
        <Evaluations archive={runs} />
      ) : !evaluations && data ? (
        <Operations data={data} tab={tab} />
      ) : (
        <p role="status">Loading measurements…</p>
      )}
    </section>
  );
}
