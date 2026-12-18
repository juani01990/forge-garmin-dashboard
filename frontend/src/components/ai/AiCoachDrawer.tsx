import React, { useEffect, useRef, useState } from "react";
import { Bot, Send, Sparkles, X } from "lucide-react";
import { forgeApi } from "../../api/client";
import { MarkdownText } from "../ui/MarkdownText";

interface ChatMessage {
  role: "user" | "assistant";
  text: string;
}

const QUICK_PROMPTS = [
  "¿Cómo viene mi recuperación hoy?",
  "¿Por qué bajó mi rendimiento en algún ejercicio?",
  "Armame una rutina de 45 min para hoy según mi equipo",
  "¿Qué grupo muscular tengo más atrasado?",
];

export function AiCoachDrawer() {
  const [open, setOpen] = useState(false);
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const scrollRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    forgeApi
      .getAiStatus()
      .then((res) => setEnabled(res.enabled))
      .catch(() => setEnabled(false));
  }, []);

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [messages, busy, open]);

  const sendMessage = async (text: string) => {
    const trimmed = text.trim();
    if (!trimmed || busy) return;
    const nextMessages: ChatMessage[] = [...messages, { role: "user", text: trimmed }];
    setMessages(nextMessages);
    setInput("");
    setBusy(true);
    setError(null);
    try {
      const res = await forgeApi.postAiChat(nextMessages);
      setMessages([...nextMessages, { role: "assistant", text: res.reply }]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error consultando a Gemini");
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      {/* Floating Trigger */}
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="fixed bottom-20 right-4 z-40 inline-flex items-center gap-2 rounded-2xl border border-emerald-400/50 bg-[#0b131e]/95 px-4 py-2.5 text-xs font-bold text-emerald-200 shadow-[0_12px_36px_rgba(16,185,129,0.28)] backdrop-blur-xl transition hover:bg-emerald-500/20 lg:bottom-6 lg:right-6"
      >
        <Sparkles className="h-4 w-4 text-emerald-400" />
        <span>AI Coach</span>
      </button>

      {open && (
        <div className="fixed inset-0 z-50 flex justify-end bg-black/60 backdrop-blur-sm">
          <div className="flex h-full w-full max-w-md flex-col border-l border-slate-800 bg-[#080c14] shadow-2xl">
            <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3.5">
              <div className="flex items-center gap-2">
                <Bot className="h-4 w-4 text-emerald-400" />
                <div>
                  <h3 className="text-sm font-bold text-slate-100">FORGE AI Coach</h3>
                  <p className="text-[11px] text-slate-400">Garmin + Gravl MCP + Gemini</p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setOpen(false)}
                className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {enabled === false ? (
              <div className="flex flex-1 flex-col items-center justify-center p-6 text-center text-xs text-slate-400">
                <Sparkles className="mb-3 h-7 w-7 text-slate-600" />
                <p className="font-semibold text-slate-200">Gemini API no configurada</p>
                <p className="mt-1">
                  Agrega <code className="rounded bg-slate-900 px-1.5 py-0.5 text-emerald-300">GEMINI_API_KEY</code> en
                  tu archivo <code className="rounded bg-slate-900 px-1.5 py-0.5">.env</code> o en Coolify y reinicia el
                  servidor.
                </p>
              </div>
            ) : (
              <>
                <div ref={scrollRef} className="flex-1 space-y-3 overflow-y-auto p-4">
                  {messages.length === 0 && (
                    <div className="space-y-3">
                      <p className="text-xs text-slate-400">
                        Pregúntame sobre tu recuperación, historial de Gravl, estancamientos o qué entrenar hoy:
                      </p>
                      <div className="flex flex-wrap gap-1.5">
                        {QUICK_PROMPTS.map((q) => (
                          <button
                            key={q}
                            type="button"
                            onClick={() => void sendMessage(q)}
                            className="rounded-xl border border-slate-800 bg-slate-950 px-3 py-1.5 text-left text-[11px] text-slate-300 transition hover:border-emerald-400/50 hover:text-emerald-200"
                          >
                            {q}
                          </button>
                        ))}
                      </div>
                    </div>
                  )}

                  {messages.map((m, i) => (
                    <div
                      key={i}
                      className={`rounded-2xl px-3.5 py-2.5 text-xs leading-relaxed ${
                        m.role === "user"
                          ? "ml-8 whitespace-pre-wrap border border-emerald-500/30 bg-emerald-500/15 text-emerald-100"
                          : "mr-6 border border-slate-800 bg-slate-950/90 text-slate-200"
                      }`}
                    >
                      {m.role === "assistant" ? <MarkdownText text={m.text} /> : m.text}
                    </div>
                  ))}

                  {busy && (
                    <div className="mr-6 rounded-2xl border border-slate-800 bg-slate-950/90 px-3.5 py-2.5 text-xs text-slate-400">
                      Analizando tus datos de Garmin y Gravl...
                    </div>
                  )}
                  {error && (
                    <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
                      {error}
                    </div>
                  )}
                </div>

                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    void sendMessage(input);
                  }}
                  className="border-t border-slate-800 p-3"
                >
                  <div className="flex items-center gap-2">
                    <input
                      type="text"
                      value={input}
                      onChange={(e) => setInput(e.target.value)}
                      placeholder="Pregunta sobre tu entrenamiento..."
                      className="flex-1 rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 outline-none focus:border-emerald-500"
                    />
                    <button
                      type="submit"
                      disabled={busy || !input.trim()}
                      className="inline-flex h-8 w-8 items-center justify-center rounded-xl bg-emerald-500 text-slate-950 transition hover:bg-emerald-400 disabled:opacity-40"
                    >
                      <Send className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </form>
              </>
            )}
          </div>
        </div>
      )}
    </>
  );
}
