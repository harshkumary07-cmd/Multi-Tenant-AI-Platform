import {
  useState,
  useEffect,
  useCallback,
  useRef,
  type FormEvent,
} from "react";
import { createRoot } from "react-dom/client";
import {
  ChartColumn,
  Layers,
  Library,
  MessagesSquare,
  Settings2,
  LogOut,
  ShieldCheck,
  ArrowRight,
  LockKeyhole,
} from "lucide-react";
import { request, Failure, type Session, type Call, type Me } from "./api";
import { Chat } from "./Chat";
import { LibraryPage } from "./Library";
import "./theme.css";
import { Analytics } from "./Analytics";

function Brand() {
  return (
    <strong className="brand">
      <Layers />
      Atlas
    </strong>
  );
}
function Terrain() {
  return (
    <svg
      className="terrain"
      aria-hidden="true"
      viewBox="0 0 720 380"
      preserveAspectRatio="none"
    >
      {Array.from({ length: 44 }, (_, i) => (
        <path
          key={i}
          d={Array.from({ length: 145 }, (_, j) => {
            const x = j * 5;
            const y =
              188 +
              i * 5 +
              32 * Math.sin(x / 80 + i / 15) -
              145 * Math.exp(-(((x - 475 + i * 3) / 105) ** 2)) -
              65 * Math.exp(-(((x - 130 - i * 2) / 85) ** 2));
            return (j ? "L" : "M") + x + " " + y.toFixed(1);
          }).join(" ")}
        />
      ))}
    </svg>
  );
}
function App() {
  const [session, set] = useState<Session>();
  const [error, warn] = useState("");
  const [busy, wait] = useState(false);
  const current = useRef<Session | undefined>(undefined);
  const clear = useCallback((s: Session, msg: string) => {
    if (current.current === s) {
      current.current = undefined;
      set(undefined);
      warn(msg);
    }
  }, []);
  useEffect(() => {
    if (!session) return;
    const expired = () =>
      clear(session, "Session ended. Please sign in again.");
    const check = () => {
      if (Date.now() >= session.until) return expired();
      request<Me>("/auth/me", session.token)
        .then((me) => {
          if (
            me.tenant_id !== session.me.tenant_id ||
            me.role !== session.me.role ||
            me.user_id !== session.me.user_id
          )
            expired();
        })
        .catch((e) => {
          if ([401, 403].includes(e.status)) expired();
        });
    };
    const timer = setTimeout(
      expired,
      Math.min(2147483647, Math.max(0, session.until - Date.now())),
    );
    const poll = setInterval(check, 30000);
    window.addEventListener("focus", check);
    window.addEventListener("pagehide", expired);
    return () => {
      clearTimeout(timer);
      clearInterval(poll);
      window.removeEventListener("focus", check);
      window.removeEventListener("pagehide", expired);
    };
  }, [session, clear]);
  async function login(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const data = new FormData(form);
    const name = String(data.get("name"));
    form.reset();
    wait(true);
    warn("");
    try {
      const start = Date.now();
      const auth = await request<{ access_token: string; expires_in: number }>(
        "/auth/login",
        "",
        "POST",
        { user_id: name, password: data.get("password") },
      );
      const me = await request<Me>("/auth/me", auth.access_token).catch(
        async (error) => {
          await request("/auth/logout", auth.access_token, "POST").catch(
            () => undefined,
          );
          throw error;
        },
      );
      current.current = {
        me,
        name,
        token: auth.access_token,
        until: start + auth.expires_in * 1000,
      };
      set(current.current);
    } catch (e) {
      warn(e instanceof Failure ? e.message : "Could not sign in.");
    } finally {
      wait(false);
    }
  }
  const call: Call = useCallback(
    async <T,>(
      path: string,
      method?: string,
      data?: object,
      progress?: (n: number) => void,
    ) => {
      if (!session || current.current !== session) throw new Failure(401);
      try {
        const result = await request<T>(
          path,
          session.token,
          method,
          data,
          progress,
        );
        if (current.current !== session || Date.now() >= session.until)
          throw new Failure(401);
        return result;
      } catch (e) {
        if (e instanceof Failure && e.status === 401) clear(session, e.message);
        throw e;
      }
    },
    [session, clear],
  );
  if (session)
    return (
      <Workspace
        session={session}
        call={call}
        logout={async () => {
          clear(session, "");
          wait(true);
          try {
            await request("/auth/logout", session.token, "POST");
          } catch {
            warn("Signed out locally. Server revocation unconfirmed.");
          } finally {
            wait(false);
          }
        }}
      />
    );
  return (
    <main className="login">
      <section>
        <Brand />
        <div>
          <small>KNOWLEDGE WORKSPACE</small>
          <h1>
            Explore your documents.
            <br />
            Trace every source.
          </h1>
        </div>
        <Terrain />
      </section>
      <form onSubmit={login}>
        <LockKeyhole />
        <h1>Sign in</h1>
        <p>Use your workspace account to continue.</p>
        <label>
          Username
          <input required autoComplete="username" name="name" maxLength={64} />
        </label>
        <label>
          Password
          <input
            required
            type="password"
            autoComplete="current-password"
            name="password"
            maxLength={128}
          />
        </label>
        {error && <p role="alert">{error}</p>}
        <button className="primary" disabled={busy}>
          {busy ? "Connecting…" : "Sign in"}
          <ArrowRight />
        </button>
        <p>Need access? Contact your administrator.</p>
      </form>
    </main>
  );
}
const pages = ["Workspace", "Documents", "Settings", "Analytics"];
function Workspace({
  session,
  call,
  logout,
}: {
  session: Session;
  call: Call;
  logout: () => void;
}) {
  const [page, go] = useState(0);
  const [revision, bump] = useState(0);
  const { name, me, until } = session;
  return (
    <div className="shell">
      <aside>
        <Brand />
        <nav>
          {[
            MessagesSquare,
            Library,
            Settings2,
            ...(me.role === "owner" ? [ChartColumn] : []),
          ].map((Icon, i) => (
            <button
              key={i}
              aria-current={page === i ? "page" : undefined}
              onClick={() => go(i)}
            >
              <Icon />
              {pages[i]}
            </button>
          ))}
        </nav>
        <footer>
          <b>{name}</b>
          <p>{me.role}</p>
          <button onClick={logout}>
            <LogOut />
            Sign out
          </button>
        </footer>
      </aside>
      <main>
        <header>
          <b>{pages[page]}</b>
          <span>
            <ShieldCheck />
            Local only
          </span>
        </header>
        <Chat
          key={revision}
          hidden={page !== 0}
          call={call}
          general={me.general_enabled}
          library={() => go(1)}
        />
        {page === 1 && (
          <LibraryPage call={call} me={me} changed={() => bump((x) => x + 1)} />
        )}
        {page === 3 && me.role === "owner" && <Analytics call={call} />}
        {page === 2 && (
          <section className="page">
            <h1>Workspace settings</h1>
            <h2>Account</h2>
            <dl>
              <div>
                <dt>Username</dt>
                <dd>{name}</dd>
              </div>
              <div>
                <dt>Identity</dt>
                <dd>
                  <details>
                    <summary>Technical identifiers</summary>
                    User ID <code>{me.user_id}</code>
                    <br />
                    Tenant ID <code>{me.tenant_id}</code>
                  </details>
                </dd>
              </div>
            </dl>
            <h2>Permissions</h2>
            <dl>
              <div>
                <dt>Role</dt>
                <dd>{me.role}</dd>
              </div>
              <div>
                <dt>Access</dt>
                <dd>
                  Read, query{me.role !== "viewer" ? ", upload" : ""}
                  {me.role === "owner" ? ", delete, logs, analytics" : ""}
                </dd>
              </div>
              <div>
                <dt>Member management</dt>
                <dd>Unavailable in this workspace</dd>
              </div>
            </dl>
            <h2>Session</h2>
            <dl>
              <div>
                <dt>Expires by</dt>
                <dd>{new Date(until).toLocaleString()}</dd>
              </div>
            </dl>
            <h2>Inference policy</h2>
            <dl>
              <div>
                <dt>Execution</dt>
                <dd>Local requests only · Cloud disabled in this client</dd>
              </div>
              <div>
                <dt>General mode</dt>
                <dd>
                  {me.general_enabled
                    ? "Subject to server policy and local model availability"
                    : "Restricted"}
                </dd>
              </div>
            </dl>
          </section>
        )}
      </main>
    </div>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
