import React from "react";

const AUTH_ERROR_MESSAGES: Record<string, string> = {
  unauthorized_email: "Tu cuenta de Google no está autorizada para acceder a este dashboard.",
  email_not_verified: "Tu correo de Google no está verificado.",
  invalid_state: "La sesión de autenticación expiró. Intenta nuevamente.",
  oauth_exchange_failed: "No se pudo completar el inicio de sesión con Google.",
  access_denied: "Inicio de sesión cancelado.",
};

export function GoogleLoginScreen({ authError }: { authError?: string | null }) {
  const errorMessage = authError
    ? AUTH_ERROR_MESSAGES[authError] ?? `Error de autenticación (${authError}).`
    : null;

  return (
    <div className="flex min-h-screen items-center justify-center bg-[#05070b] px-4">
      <div className="w-full max-w-sm rounded-2xl border border-slate-800/90 bg-[#0b1018] p-7 shadow-[0_24px_80px_rgba(0,0,0,0.65)]">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-emerald-400/40 bg-emerald-500/15 font-display text-lg font-extrabold text-emerald-300 shadow-[0_0_24px_rgba(16,185,129,0.2)]">
            F
          </div>
          <div>
            <p className="font-display text-base font-bold tracking-tight text-slate-100">
              FORGE
            </p>
            <p className="text-xs text-slate-400">
              Garmin Bio-Telemetry &amp; Hypertrophy OS
            </p>
          </div>
        </div>

        <h1 className="mt-6 text-sm font-semibold text-slate-100">
          Iniciar sesión
        </h1>
        <p className="mt-1 text-xs leading-relaxed text-slate-400">
          Accede con tu cuenta de Google autorizada para ver tus métricas de Garmin.
        </p>

        {errorMessage && (
          <div className="mt-4 rounded-xl border border-rose-500/30 bg-rose-500/10 px-3 py-2.5 text-xs text-rose-300">
            {errorMessage}
          </div>
        )}

        <a
          href="/api/auth/google/login"
          className="mt-5 flex w-full items-center justify-center gap-2.5 rounded-xl border border-slate-700 bg-white px-4 py-2.5 text-xs font-semibold text-slate-900 shadow-sm transition hover:bg-slate-100"
        >
          <svg className="h-4 w-4" viewBox="0 0 24 24" aria-hidden="true">
            <path
              fill="#4285F4"
              d="M23.745 12.27c0-.7-.06-1.4-.19-2.07H12v4.51h6.6c-.29 1.52-1.14 2.82-2.4 3.68v3.05h3.88c2.27-2.09 3.665-5.17 3.665-9.17Z"
            />
            <path
              fill="#34A853"
              d="M12 24c3.3 0 6.08-1.09 8.105-2.96l-3.88-3.05c-1.1.74-2.51 1.18-4.225 1.18-3.25 0-6.01-2.19-6.995-5.14H1.06v3.14C3.07 21.17 7.21 24 12 24Z"
            />
            <path
              fill="#FBBC05"
              d="M5.005 14.03A7.22 7.22 0 0 1 4.62 12c0-.7.13-1.38.385-2.03V6.83H1.06A11.99 11.99 0 0 0 0 12c0 1.94.465 3.77 1.06 5.17l3.945-3.14Z"
            />
            <path
              fill="#EA4335"
              d="M12 4.75c1.79 0 3.4.62 4.66 1.82l3.495-3.495C18.075 1.19 15.295 0 12 0 7.21 0 3.07 2.83 1.06 6.83l3.945 3.14C5.99 6.94 8.75 4.75 12 4.75Z"
            />
          </svg>
          <span>Continuar con Google</span>
        </a>
      </div>
    </div>
  );
}
