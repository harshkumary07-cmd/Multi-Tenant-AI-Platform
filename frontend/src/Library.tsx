import { useCallback, useState, useEffect, useRef } from "react";
import { UploadCloud, Trash2, FileText } from "lucide-react";
import { type Call, type Doc, type Me, type Upload, fileType } from "./api";
export function countLabel(n: number, unit: "page" | "chunk") {
  return n + " " + unit + (n === 1 ? "" : "s");
}

export function LibraryPage({
  me,
  call,
  changed,
}: {
  me: Me;
  call: Call;
  changed: () => void;
}) {
  const [docs, list] = useState<Doc[]>();
  const [search, filter] = useState("");
  const [offset, move] = useState(0);
  const [version, reload] = useState(0);
  const [error, warn] = useState("");
  const [notice, notify] = useState("");
  const [busy, wait] = useState(false);
  const [percent, progress] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const refresh = useCallback(() => {
    list(undefined);
    move(0);
    reload((v) => v + 1);
    filter("");
    changed();
  }, [changed]);
  useEffect(() => {
    let active = true;
    call<Doc[]>("/documents?offset=" + offset + "&limit=21")
      .then((rows) => {
        if (active) list(rows);
      })
      .catch((e) => {
        if (active) {
          warn(e.message);
          list([]);
        }
      });
    return () => {
      active = false;
    };
  }, [call, offset, version]);
  async function upload(file?: File) {
    if (!file || busy || me.role === "viewer") return;
    const type = fileType(file, me.max_upload_mb);
    notify("");
    warn("");
    if (!type) {
      warn("Choose a non-empty supported file within the upload limit.");
      return;
    }
    const body = new FormData();
    body.append("file", file);
    body.append("file_type", type);
    wait(true);
    progress(0);
    try {
      const r = await call<Upload>("/upload-doc", "POST", body, progress);
      notify(
        [
          r.duplicate ? "Already indexed" : "Upload complete",
          r.filename,
          r.extraction_status,
          countLabel(r.page_count, "page"),
          countLabel(r.chunks_stored, "chunk"),
          ...r.warnings,
        ].join(" · "),
      );
      refresh();
    } catch (e) {
      warn((e as Error).message);
    } finally {
      wait(false);
      progress(0);
    }
  }
  async function remove(d: Doc) {
    if (
      !confirm("Permanently delete " + d.filename + " (" + d.document_id + ")?")
    )
      return;
    wait(true);
    warn("");
    notify("");
    try {
      await call(
        "/documents?document_id=" + encodeURIComponent(d.document_id),
        "DELETE",
      );
      notify("Document deleted.");
      refresh();
    } catch (e) {
      warn((e as Error).message);
    } finally {
      wait(false);
    }
  }
  const rows = docs
    ?.slice(0, 20)
    .filter((d) => d.filename.toLowerCase().includes(search.toLowerCase()));
  return (
    <section className="page">
      <small>KNOWLEDGE BASE</small>
      <h1>Document library</h1>
      {me.role !== "viewer" ? (
        <>
          <input
            ref={input}
            hidden
            type="file"
            accept=".pdf,.csv,.jpg,.jpeg,.png"
            onChange={(e) => {
              void upload(e.target.files?.[0]);
              e.target.value = "";
            }}
          />
          <button
            className="drop"
            disabled={busy}
            onClick={() => input.current?.click()}
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              e.preventDefault();
              void upload(e.dataTransfer.files[0]);
            }}
          >
            <UploadCloud />
            Choose or drop a file
            <span>PDF, CSV, PNG or JPEG · Up to {me.max_upload_mb} MB</span>
          </button>
        </>
      ) : (
        <p>Viewer · Read-only access</p>
      )}
      <p role="status">
        {busy
          ? percent === 100
            ? "Processing…"
            : percent
              ? "Uploading " + percent + "%"
              : "Working…"
          : notice}
      </p>
      {error && <p role="alert">{error}</p>}
      <div className="row">
        <input
          type="search"
          aria-label="Filter this page"
          placeholder="Filter this page by filename"
          value={search}
          onChange={(e) => filter(e.target.value)}
        />
        <button
          disabled={busy}
          onClick={() => {
            warn("");
            reload(version + 1);
          }}
        >
          Refresh
        </button>
      </div>
      {!rows ? (
        <p>Loading documents…</p>
      ) : !rows.length && !error ? (
        <p>No documents on this page match.</p>
      ) : (
        rows.map((d) => (
          <div className="record" key={d.document_id}>
            <details>
              <summary>
                <FileText /> {d.filename}
              </summary>
              <p>
                {[
                  d.file_type?.toUpperCase(),
                  d.page_count && countLabel(d.page_count, "page"),
                  d.total_chunks && countLabel(d.total_chunks, "chunk"),
                  d.uploaded_at && new Date(d.uploaded_at).toLocaleString(),
                  ...d.warnings,
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </p>
              <details>
                <summary>Document ID</summary>
                <code>{d.document_id}</code>
              </details>
            </details>
            {me.role === "owner" && (
              <button
                disabled={busy}
                aria-label={"Delete " + d.filename}
                onClick={() => remove(d)}
              >
                <Trash2 />
              </button>
            )}
          </div>
        ))
      )}
      <div className="row pager">
        {[-1, 1].map((n) => (
          <button
            key={n}
            disabled={busy || (n === -1 ? !offset : !docs || docs.length <= 20)}
            onClick={() => {
              list(undefined);
              move(offset + 20 * n);
            }}
          >
            {n === -1 ? "Previous" : "Next"}
          </button>
        ))}
      </div>
    </section>
  );
}
