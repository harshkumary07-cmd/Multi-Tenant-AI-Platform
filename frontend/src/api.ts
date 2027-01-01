export type Me = {
  user_id: string;
  tenant_id: string;
  role: "owner" | "editor" | "viewer";
  max_upload_mb: number;
  general_enabled: boolean;
};
export type Session = { me: Me; name: string; token: string; until: number };
export type Doc = {
  document_id: string;
  filename: string;
  file_type: string | null;
  page_count: number | null;
  total_chunks: number | null;
  uploaded_at: string | null;
  warnings: string[];
};
export type Upload = {
  filename: string;
  duplicate: boolean;
  page_count: number;
  chunks_stored: number;
  warnings: string[];
  extraction_status: string;
};
export type Citation = {
  evidence_id: string;
  source: string;
  doc_id: string;
  page_number: number | null;
  method: string | null;
  element_kind: string | null;
  table_header: string | null;
  claim: string;
  quote: string;
  warnings: string[];
};
export type Answer = {
  query: string;
  answer: string | null;
  answer_status: string;
  verification: string;
  missing_information: string[];
  citations: Citation[];
  sources: { source: string; doc_id: string }[];
  cache_hit: boolean;
  latency_ms: number;
  token_usage: { total_tokens: number };
  execution: null | {
    path: string;
    requests: number;
    provider: string | null;
    model: string | null;
    fallback: string | null;
    generation_ms: number;
    usage_source: string;
    estimated_usd: number | null;
  };
};
export const statuses: Record<string, string> = {
  answered: "Answered",
  insufficient: "Insufficient evidence",
  ambiguous: "Ambiguous",
  conflicting: "Conflicting evidence",
  partial: "Partial",
  unverified: "Unverified",
  general: "General knowledge · Unverified",
};
export const errors: Record<number, string> = {
  400: "Invalid request or unsupported file.",
  401: "Sign in again. Credentials or session invalid.",
  403: "Access denied by workspace policy.",
  404: "Item unavailable.",
  413: "File exceeds the upload limit.",
  422: "Check your input or file format.",
  429: "Request limit reached. Try again later.",
  503: "Service unavailable. Try again later.",
};
export class Failure extends Error {
  constructor(public status: number) {
    super(
      errors[status] ??
        (status
          ? "Request failed."
          : "Connection interrupted. Check before retrying."),
    );
  }
}
export async function request<T>(
  path: string,
  token = "",
  method = "GET",
  data?: object,
  progress?: (n: number) => void,
): Promise<T> {
  if (data instanceof FormData)
    return new Promise((resolve, reject) => {
      const x = new XMLHttpRequest();
      x.open(method, path);
      x.setRequestHeader("Authorization", "Bearer " + token);
      x.upload.onprogress = (e) => {
        if (e.lengthComputable)
          progress?.(Math.round((e.loaded / e.total) * 100));
      };
      x.responseType = "json";
      x.onloadend = () =>
        x.status === 201 && x.response
          ? resolve(x.response)
          : reject(new Failure(x.status));
      x.send(data);
    });
  const r = await fetch(path, {
    method,
    redirect: "error",
    cache: "no-store",
    credentials: "omit",
    headers: {
      ...(token ? { Authorization: "Bearer " + token } : {}),
      ...(data ? { "Content-Type": "application/json" } : {}),
    },
    body: data ? JSON.stringify(data) : undefined,
  }).catch(() => {
    throw new Failure(0);
  });
  if (!r.ok) throw new Failure(r.status);
  return r.status === 204 ? (undefined as T) : await r.json();
}
export type Call = <T>(
  path: string,
  method?: string,
  data?: object,
  progress?: (n: number) => void,
) => Promise<T>;
export function fileType(file: Pick<File, "name" | "size">, max: number) {
  const ext = file.name.split(".").pop()?.toLowerCase();
  if (
    !file.size ||
    file.name.length > 255 ||
    file.size > max * 1048576 ||
    !file.name.includes(".") ||
    !ext ||
    !["pdf", "csv", "jpg", "jpeg", "png"].includes(ext)
  )
    return null;
  return ext === "jpg" ? "jpeg" : ext;
}
