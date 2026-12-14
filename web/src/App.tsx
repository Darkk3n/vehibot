import { type FormEvent, Fragment, type ReactNode, useEffect, useRef, useState } from "react";
import { ApiError, DEMO, sendMessage, startSession } from "./api";

type Message = { id: number; role: "user" | "bot"; text: string };

const TOKEN_KEY = "vehibot.token";
const WELCOME =
  "¡Hola! Soy VehiBot. Pregúntame por tus vehículos, documentos, servicios o lo que tengas pendiente.";
const SUGGESTIONS = ["¿Qué tengo pendiente?", "¿Cuál es la placa del Vocho?", "Ayer le cambié el aceite"];

/**
 * Renders **bold** and line breaks as React elements, never as raw HTML. Each line is its own
 * keyed fragment: a flat list would repeat keys (every line's first bold part is key 1), and
 * React then mixes the parts up on every re-render, e.g. on each keystroke.
 */
function formatted(text: string): ReactNode[] {
  return text.split("\n").map((line, i) => (
    <Fragment key={i}>
      {i > 0 && <br />}
      {line
        .split(/(\*\*[^*]+\*\*)/g)
        .map((chunk, j) =>
          chunk.startsWith("**") && chunk.endsWith("**") ? (
            <strong key={j}>{chunk.slice(2, -2)}</strong>
          ) : (
            <Fragment key={j}>{chunk}</Fragment>
          ),
        )}
    </Fragment>
  ));
}

// Codes from /web are 8 Crockford base32 characters shown as XXXX-XXXX. The server
// normalizes them (case, hyphen, I/L/O typos); here we only tidy what the user types.
const CODE_LENGTH = 8;

function tidyCode(raw: string): string {
  const chars = raw.toUpperCase().replace(/[^0-9A-Z]/g, "").slice(0, CODE_LENGTH);
  return chars.length > 4 ? `${chars.slice(0, 4)}-${chars.slice(4)}` : chars;
}

function Login({ onToken }: { onToken: (token: string) => void }) {
  const [code, setCode] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      onToken(await startSession(code.trim()));
    } catch (err) {
      setError(
        err instanceof ApiError && err.status < 500
          ? "Ese código no es válido o ya expiró. Pide otro al bot."
          : "No pudimos conectar. Intenta de nuevo.",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="login" onSubmit={submit}>
      <h2>Entra con tu código</h2>
      <p>
        Escríbele <code>/web</code> a VehiBot en Telegram y te dará un código de 8 caracteres,
        como <code>K7QM-29XD</code>.
      </p>
      <input
        inputMode="text"
        autoComplete="one-time-code"
        autoCapitalize="characters"
        autoCorrect="off"
        spellCheck={false}
        placeholder="XXXX-XXXX"
        value={code}
        onChange={(e) => setCode(tidyCode(e.target.value))}
        aria-label="Código de acceso"
      />
      <button type="submit" disabled={busy || (!DEMO && code.replace("-", "").length !== CODE_LENGTH)}>
        {busy ? "Entrando…" : DEMO ? "Entrar (demo)" : "Entrar"}
      </button>
      {error && <p className="error">{error}</p>}
    </form>
  );
}

function Chat({ token, onExpired }: { token: string; onExpired: () => void }) {
  const [messages, setMessages] = useState<Message[]>([{ id: 0, role: "bot", text: WELCOME }]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const endRef = useRef<HTMLDivElement>(null);

  // Braces matter: scrollIntoView returns a Promise in recent browsers, and an effect may
  // only return a cleanup function.
  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, busy]);

  async function send(text: string) {
    const message = text.trim();
    if (!message || busy) return;
    setDraft("");
    setBusy(true);
    setMessages((m) => [...m, { id: m.length, role: "user", text: message }]);
    try {
      const reply = await sendMessage(message, token);
      setMessages((m) => [...m, { id: m.length, role: "bot", text: reply }]);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) return onExpired();
      setMessages((m) => [
        ...m,
        { id: m.length, role: "bot", text: "Perdón, algo falló. ¿Lo intentas de nuevo?" },
      ]);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="chat" aria-label="Conversación con VehiBot">
      <div className="messages" aria-live="polite">
        {messages.map((m) => (
          <div key={m.id} className={`bubble ${m.role}`}>
            {formatted(m.text)}
          </div>
        ))}
        {busy && <div className="bubble bot typing" aria-label="VehiBot está escribiendo">•••</div>}
        <div ref={endRef} />
      </div>
      {messages.length === 1 && (
        <div className="suggestions">
          {SUGGESTIONS.map((s) => (
            <button key={s} type="button" onClick={() => send(s)}>
              {s}
            </button>
          ))}
        </div>
      )}
      <form
        className="composer"
        onSubmit={(e) => {
          e.preventDefault();
          void send(draft);
        }}
      >
        <input
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          placeholder="Escribe un mensaje…"
          maxLength={2000}
          aria-label="Mensaje"
          autoFocus
        />
        <button type="submit" disabled={busy || !draft.trim()}>
          Enviar
        </button>
      </form>
    </section>
  );
}

/**
 * EnvBadge from the brand system: dev builds show DEV so nobody mistakes them for the real
 * chat. Users of production see no badge, so any other value renders nothing.
 * The value is VITE_ENV, set at build time (web/.env.example).
 */
function EnvBadge() {
  if (String(import.meta.env.VITE_ENV ?? "").toLowerCase() !== "dev") return null;
  return (
    <span className="env-badge" title="Ambiente de desarrollo">
      <span aria-hidden="true">Dev</span>
      <span className="sr-only">Ambiente de desarrollo</span>
    </span>
  );
}

export function App() {
  const [token, setToken] = useState(() => sessionStorage.getItem(TOKEN_KEY));

  function save(value: string | null) {
    if (value) sessionStorage.setItem(TOKEN_KEY, value);
    else sessionStorage.removeItem(TOKEN_KEY);
    setToken(value);
  }

  return (
    <main className="app">
      <header>
        <div className="title">
          {/* The brand mark next to the live-text wordmark makes the full logo. favicon.svg is
              the mark (docs/brand/gen.py) and switches to its dark version on its own. */}
          <img className="mark" src="/favicon.svg" alt="" width={44} height={44} />
          <h1>
            Vehi<span>Bot</span>
          </h1>
          <EnvBadge />
        </div>
        <p>Tu copiloto para el auto: datos, documentos, servicios y recordatorios.</p>
        {DEMO && <span className="badge">Modo demo</span>}
      </header>
      {token ? <Chat token={token} onExpired={() => save(null)} /> : <Login onToken={save} />}
      <footer>
        También en Telegram. Tus placas y números de póliza se guardan cifrados.
      </footer>
    </main>
  );
}
