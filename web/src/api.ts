/**
 * Calls to the VehiBot HTTP API (src/vehibot/interfaces/web_chat.py):
 *   POST /chat/session { code }        -> { token }      one-time code from the Telegram bot (/web)
 *   POST /chat { message } + Bearer    -> { reply }      401: unknown or expired session
 * Without VITE_API_URL the page runs in demo mode with canned answers.
 */
const API_URL = (import.meta.env.VITE_API_URL ?? "").replace(/\/$/, "");
export const DEMO = API_URL === "";

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

async function post<T>(path: string, body: unknown, token?: string): Promise<T> {
  const response = await fetch(`${API_URL}${path}`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    throw new ApiError(`HTTP ${response.status}`, response.status);
  }
  return (await response.json()) as T;
}

export async function startSession(code: string): Promise<string> {
  if (DEMO) return "demo";
  const { token } = await post<{ token: string }>("/chat/session", { code });
  return token;
}

export async function sendMessage(message: string, token: string): Promise<string> {
  if (DEMO) return demoReply(message);
  const { reply } = await post<{ reply: string }>("/chat", { message }, token);
  return reply;
}

function demoReply(message: string): Promise<string> {
  const text = message.toLowerCase();
  const reply = text.includes("placa")
    ? "La placa de tu **Vocho** es ABC123D."
    : text.includes("pendiente")
      ? "Para el Vocho tienes:\n1. **Cambio de aceite**: 20 de diciembre de 2026 o 95,000 km.\n2. **Póliza de seguro**: vence el 5 de enero de 2027."
      : "Modo demo: aún no hay API conectada. Prueba con «¿Cuál es la placa del Vocho?» o «¿Qué tengo pendiente?».";
  return new Promise((resolve) => setTimeout(() => resolve(reply), 600));
}
