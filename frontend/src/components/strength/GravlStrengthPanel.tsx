import React, { useCallback, useEffect, useState } from "react";
import {
  Database,
  Dumbbell,
  ExternalLink,
  History,
  Link2Off,
  RefreshCw,
  Sparkles,
  TrendingDown,
  TrendingUp,
  Trophy,
  X,
} from "lucide-react";
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { forgeApi } from "../../api/client";
import {
  CHART_TOOLTIP_STYLE,
  ErrorBanner,
  GlassCard,
  KpiTile,
  LoadingState,
  ProgressBar,
  SectionHeader,
  StatusBadge,
} from "../ui/Primitives";

interface GravlWorkoutSummary {
  externalId: string;
  name: string;
  startDate: string;
  duration?: number | null;
  volumeKg?: number | null;
  calories?: number | null;
  exerciseCount?: number | null;
  personalRecordCount?: number | null;
}

interface GravlPrItem {
  exerciseId?: number;
  exerciseName: string;
  type: number;
  typeLabel: string;
  weightKg: number;
  reps?: number | null;
  achievedAt?: string;
}

interface GravlScores {
  weekStart?: string;
  overall?: number | null;
  change?: number | null;
  muscles: Array<{ muscleName: string; score: number; change?: number | null }>;
}

interface GravlExerciseChange {
  exerciseName: string;
  muscle: string;
  sessions?: number | null;
  baselineOneRepMaxKg?: number | null;
  latestOneRepMaxKg?: number | null;
  oneRepMaxChangePct?: number | null;
  volumeChangePct?: number | null;
}

interface GravlTrainingSummary {
  from?: string;
  to?: string;
  improved: GravlExerciseChange[];
  declined: GravlExerciseChange[];
}

interface GravlWorkoutDetail {
  externalId?: string;
  name?: string;
  startDate?: string;
  duration?: number | null;
  volumeKg?: number | null;
  exercises?: Array<{
    exerciseName: string;
    sets: Array<{ order?: number; reps?: number; weightKg?: number | null; rpe?: number | null; isWarmup?: boolean }>;
  }>;
}

interface GravlExerciseHistory {
  exerciseName: string;
  totalSessions?: number | null;
  weeklyFrequency?: number | null;
  sessions: Array<{
    date: string;
    workoutName: string;
    estimatedOneRepMaxKg?: number | null;
    topSetWeightKg?: number | null;
    topSetReps?: number | null;
    totalVolumeKg?: number | null;
    totalSets?: number | null;
    sets: Array<{ order?: number; reps?: number; weightKg?: number | null; rpe?: number | null; isWarmup?: boolean }>;
  }>;
}

function fmtDate(raw?: string): string {
  if (!raw) return "--";
  const d = new Date(raw);
  if (Number.isNaN(d.getTime())) return raw.slice(0, 10);
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

function fmtKg(val?: number | null): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "--";
  return `${Number(val.toFixed(2))} kg`;
}

export function GravlStrengthPanel({ onSynced }: { onSynced?: () => void }) {
  const [loading, setLoading] = useState(true);
  const [syncingDb, setSyncingDb] = useState(false);
  const [syncNotice, setSyncNotice] = useState<string | null>(null);
  const [connected, setConnected] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [overview, setOverview] = useState<{
    summary?: GravlTrainingSummary;
    scores?: GravlScores;
    workouts?: GravlWorkoutSummary[];
    personal_records?: GravlPrItem[];
  } | null>(null);

  const [audit, setAudit] = useState<{
    summary: string;
    stagnant_exercises: Array<{ exercise: string; diagnosis: string; fix: string }>;
    muscle_imbalances: string[];
    action_plan: string[];
  } | null>(null);
  const [auditBusy, setAuditBusy] = useState(false);
  const [auditError, setAuditError] = useState<string | null>(null);

  const [selectedWorkout, setSelectedWorkout] = useState<{ id: string; title: string; data: GravlWorkoutDetail | null } | null>(null);
  const [workoutLoading, setWorkoutLoading] = useState(false);

  const [selectedExercise, setSelectedExercise] = useState<{ name: string; data: GravlExerciseHistory | null } | null>(null);
  const [exerciseLoading, setExerciseLoading] = useState(false);

  const gravlErrorParam = new URLSearchParams(window.location.search).get("gravl_error");

  const loadOverview = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const status = await forgeApi.getGravlStatus();
      setConnected(status.connected);
      if (status.connected) {
        const res = await forgeApi.getGravlOverview();
        setConnected(res.connected);
        if (res.error) setError(res.error);
        setOverview({
          summary: res.summary as GravlTrainingSummary | undefined,
          scores: res.scores as GravlScores | undefined,
          workouts: (Array.isArray(res.workouts) ? res.workouts : []) as GravlWorkoutSummary[],
          personal_records: (Array.isArray(res.personal_records) ? res.personal_records : []) as GravlPrItem[],
        });
      } else {
        setOverview(null);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo consultar Gravl MCP");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadOverview();
  }, [loadOverview]);

  const handleSyncToStrengthLab = async () => {
    setSyncingDb(true);
    setSyncNotice(null);
    try {
      const res = await forgeApi.syncGravlToDb();
      setSyncNotice(`Sincronizados ${res.workouts_synced} entrenamientos (${res.sets_synced} series) hacia Strength Lab.`);
      onSynced?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error sincronizando hacia Strength Lab");
    } finally {
      setSyncingDb(false);
    }
  };

  const handleDisconnect = async () => {
    await forgeApi.disconnectGravl();
    setConnected(false);
    setOverview(null);
  };

  const runStrengthAudit = async (force = false) => {
    setAuditBusy(true);
    setAuditError(null);
    try {
      const res = await forgeApi.postAiStrengthAudit(force);
      setAudit(res.audit);
    } catch (err) {
      setAuditError(err instanceof Error ? err.message : "No se pudo ejecutar auditoría con Gemini");
    } finally {
      setAuditBusy(false);
    }
  };

  const openWorkout = async (w: GravlWorkoutSummary) => {
    if (!w.externalId) return;
    setWorkoutLoading(true);
    setSelectedWorkout({ id: w.externalId, title: w.name, data: null });
    try {
      const res = await forgeApi.getGravlWorkout(w.externalId);
      setSelectedWorkout({ id: w.externalId, title: w.name, data: res.workout as GravlWorkoutDetail });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error cargando entrenamiento");
      setSelectedWorkout(null);
    } finally {
      setWorkoutLoading(false);
    }
  };

  const openExerciseHistory = async (name: string) => {
    if (!name) return;
    setExerciseLoading(true);
    setSelectedExercise({ name, data: null });
    try {
      const res = await forgeApi.getGravlExerciseHistory(name);
      setSelectedExercise({ name, data: res.history as GravlExerciseHistory });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error cargando historial");
      setSelectedExercise(null);
    } finally {
      setExerciseLoading(false);
    }
  };

  if (loading && !overview) {
    return <LoadingState label="Conectando con Gravl MCP..." />;
  }

  if (!connected) {
    return (
      <GlassCard>
        <SectionHeader
          eyebrow="Gravl MCP"
          title="Conecta tus entrenamientos de Gravl"
          subtitle="Sincroniza en vivo tus sesiones de gimnasio, pesos, series y PRs desde mcp.gravl.ai"
        />
        {(gravlErrorParam || error) && (
          <div className="mb-4 rounded-xl border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
            {gravlErrorParam || error}
          </div>
        )}
        <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-slate-800/80 bg-slate-950/60 p-4">
          <div className="space-y-1 text-xs text-slate-300">
            <p className="font-semibold text-slate-100">Autenticación OAuth 2.1 con Gravl</p>
            <p className="text-slate-400">
              Inicia sesión con tu cuenta de Gravl para autorizar la lectura de tus logs en Strength Lab.
            </p>
          </div>
          <a
            href="/api/gravl/oauth/start"
            className="inline-flex items-center gap-2 rounded-xl bg-emerald-500 px-4 py-2 text-xs font-bold text-slate-950 transition hover:bg-emerald-400"
          >
            <Dumbbell className="h-4 w-4" />
            <span>Conectar con Gravl</span>
            <ExternalLink className="h-3.5 w-3.5" />
          </a>
        </div>
      </GlassCard>
    );
  }

  const workouts = overview?.workouts ?? [];
  const prs = overview?.personal_records ?? [];
  const scores = overview?.scores;
  const totalVolKg = workouts.reduce((acc, w) => acc + (w.volumeKg ?? 0), 0);

  return (
    <div className="space-y-5">
      {error && <ErrorBanner message={error} onRetry={() => void loadOverview()} />}
      {syncNotice && (
        <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-3.5 py-2 text-xs text-emerald-200">
          {syncNotice}
        </div>
      )}

      {/* Connection Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <StatusBadge tone="emerald">Gravl MCP Conectado</StatusBadge>
          <span className="text-xs text-slate-400">Pesos normalizados a kg · Solo logs de Gravl</span>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => void handleSyncToStrengthLab()}
            disabled={syncingDb}
            className="inline-flex items-center gap-1.5 rounded-xl border border-emerald-400/40 bg-emerald-500/15 px-3 py-1.5 text-xs font-semibold text-emerald-200 hover:bg-emerald-500/25 disabled:opacity-50"
          >
            <Database className={`h-3.5 w-3.5 ${syncingDb ? "animate-pulse" : ""}`} />
            <span>{syncingDb ? "Sincronizando..." : "Sincronizar a Strength Lab"}</span>
          </button>
          <button
            type="button"
            onClick={() => void loadOverview()}
            disabled={loading}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700/80 bg-slate-900/75 px-3 py-1.5 text-xs font-medium text-slate-200 hover:border-emerald-400/50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin text-emerald-400" : ""}`} />
            <span>Actualizar</span>
          </button>
          <button
            type="button"
            onClick={() => void handleDisconnect()}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700/80 bg-slate-900/75 px-3 py-1.5 text-xs font-medium text-slate-400 hover:border-rose-400/50 hover:text-rose-200"
          >
            <Link2Off className="h-3.5 w-3.5" />
            <span>Desconectar</span>
          </button>
        </div>
      </div>

      {/* Auditoría de Hipertrofia con Gemini */}
      <GlassCard className="border-cyan-500/25 bg-cyan-950/10">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-cyan-400" />
            <div>
              <h3 className="text-sm font-bold text-slate-100">Auditoría Semanal de Hipertrofia (Gemini)</h3>
              <p className="text-[11px] text-slate-400">Detecta estancamientos, desbalances musculares y plan de ajuste</p>
            </div>
          </div>
          <button
            type="button"
            onClick={() => void runStrengthAudit(Boolean(audit))}
            disabled={auditBusy}
            className="inline-flex items-center gap-1.5 rounded-xl border border-cyan-400/40 bg-cyan-500/15 px-3.5 py-1.5 text-xs font-semibold text-cyan-200 hover:bg-cyan-500/25 disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${auditBusy ? "animate-spin" : ""}`} />
            <span>{auditBusy ? "Auditando..." : audit ? "Re-auditar" : "Auditar con Gemini"}</span>
          </button>
        </div>

        {auditError && (
          <p className="mt-3 rounded-xl border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
            {auditError}
          </p>
        )}

        {audit && (
          <div className="mt-4 space-y-4 border-t border-slate-800/80 pt-3 text-xs">
            <p className="leading-relaxed text-slate-200">{audit.summary}</p>
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              <div className="space-y-2">
                <p className="text-[10px] font-semibold uppercase tracking-wider text-amber-400">
                  Estancamientos detectados
                </p>
                {audit.stagnant_exercises?.length ? (
                  audit.stagnant_exercises.map((item, i) => (
                    <div key={i} className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
                      <p className="font-semibold text-slate-100">{item.exercise}</p>
                      <p className="mt-0.5 text-slate-400">{item.diagnosis}</p>
                      <p className="mt-1 text-emerald-300">Ajuste: {item.fix}</p>
                    </div>
                  ))
                ) : (
                  <p className="text-slate-500">Sin estancamientos críticos.</p>
                )}
              </div>
              <div className="space-y-3">
                <div>
                  <p className="text-[10px] font-semibold uppercase tracking-wider text-cyan-400">
                    Desbalances musculares
                  </p>
                  <ul className="mt-1.5 list-disc space-y-1 pl-4 text-slate-300">
                    {(audit.muscle_imbalances ?? []).map((m, i) => (
                      <li key={i}>{m}</li>
                    ))}
                  </ul>
                </div>
                <div>
                  <p className="text-[10px] font-semibold uppercase tracking-wider text-emerald-400">
                    Plan para la próxima semana
                  </p>
                  <ul className="mt-1.5 list-disc space-y-1 pl-4 text-slate-200">
                    {(audit.action_plan ?? []).map((a, i) => (
                      <li key={i}>{a}</li>
                    ))}
                  </ul>
                </div>
              </div>
            </div>
          </div>
        )}
      </GlassCard>

      {/* KPIs */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <KpiTile
          label="Gravl Strength Score"
          value={scores?.overall !== null && scores?.overall !== undefined ? Math.round(scores.overall) : "--"}
          subtext={scores?.weekStart ? `Semana ${scores.weekStart}` : "Índice general de fuerza"}
          tone="emerald"
        />
        <KpiTile
          label="Sesiones recientes"
          value={workouts.length}
          subtext={`Volumen acumulado: ${Math.round(totalVolKg).toLocaleString()} kg`}
          tone="cyan"
        />
        <KpiTile
          label="Personal Records"
          value={prs.length}
          subtext="1RM / Best Set por ejercicio"
          tone="amber"
        />
      </div>

      {/* Muscle Scores */}
      {scores && scores.muscles.length > 0 && (
        <GlassCard>
          <SectionHeader eyebrow="Gravl Strength Scores" title="Fuerza por grupo muscular" />
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {scores.muscles.map((m) => (
              <div key={m.muscleName} className="rounded-xl border border-slate-800/80 bg-slate-950/60 p-3">
                <div className="mb-1.5 flex items-center justify-between text-xs">
                  <span className="font-medium text-slate-200">{m.muscleName}</span>
                  <span className="font-mono-num font-bold text-emerald-300">{Math.round(m.score)}</span>
                </div>
                <ProgressBar value={Math.min(100, Math.round(m.score / 5))} tone="emerald" />
              </div>
            ))}
          </div>
        </GlassCard>
      )}

      {/* Progreso y Estancamientos (get_training_summary) */}
      {overview?.summary && (overview.summary.improved.length > 0 || overview.summary.declined.length > 0) && (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
          <GlassCard>
            <SectionHeader
              eyebrow="Gravl Summary"
              title="Mayor Progreso (1RM)"
              subtitle={overview.summary.from && overview.summary.to ? `${overview.summary.from} → ${overview.summary.to}` : undefined}
            />
            <div className="space-y-2">
              {overview.summary.improved.map((ex) => (
                <button
                  key={ex.exerciseName}
                  type="button"
                  onClick={() => void openExerciseHistory(ex.exerciseName)}
                  className="flex w-full items-center justify-between rounded-xl border border-slate-800/80 bg-slate-950/60 px-3 py-2 text-left hover:border-emerald-400/50"
                >
                  <div className="flex min-w-0 items-center gap-2">
                    <TrendingUp className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
                    <div className="min-w-0">
                      <p className="truncate text-xs font-semibold text-slate-100">{ex.exerciseName}</p>
                      <p className="font-mono-num text-[11px] text-slate-400">
                        {fmtKg(ex.baselineOneRepMaxKg)} → {fmtKg(ex.latestOneRepMaxKg)} ({ex.muscle})
                      </p>
                    </div>
                  </div>
                  {ex.oneRepMaxChangePct !== null && ex.oneRepMaxChangePct !== undefined && (
                    <StatusBadge tone="emerald">+{ex.oneRepMaxChangePct}%</StatusBadge>
                  )}
                </button>
              ))}
            </div>
          </GlassCard>

          <GlassCard>
            <SectionHeader
              eyebrow="Estancamientos"
              title="Ejercicios en Caída / Estancados"
              subtitle="Haz clic para inspeccionar su historial"
            />
            {overview.summary.declined.length === 0 ? (
              <p className="py-6 text-center text-xs text-slate-500">Sin caídas significativas en este período.</p>
            ) : (
              <div className="space-y-2">
                {overview.summary.declined.map((ex) => (
                  <button
                    key={ex.exerciseName}
                    type="button"
                    onClick={() => void openExerciseHistory(ex.exerciseName)}
                    className="flex w-full items-center justify-between rounded-xl border border-slate-800/80 bg-slate-950/60 px-3 py-2 text-left hover:border-amber-400/50"
                  >
                    <div className="flex min-w-0 items-center gap-2">
                      <TrendingDown className="h-3.5 w-3.5 shrink-0 text-amber-400" />
                      <div className="min-w-0">
                        <p className="truncate text-xs font-semibold text-slate-100">{ex.exerciseName}</p>
                        <p className="font-mono-num text-[11px] text-slate-400">
                          {fmtKg(ex.baselineOneRepMaxKg)} → {fmtKg(ex.latestOneRepMaxKg)} ({ex.muscle})
                        </p>
                      </div>
                    </div>
                    {ex.oneRepMaxChangePct !== null && ex.oneRepMaxChangePct !== undefined && (
                      <StatusBadge tone="amber">{ex.oneRepMaxChangePct}%</StatusBadge>
                    )}
                  </button>
                ))}
              </div>
            )}
          </GlassCard>
        </div>
      )}

      {/* Workouts + PRs */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        <GlassCard className="lg:col-span-7">
          <SectionHeader
            eyebrow="Gym Logs"
            title={`Entrenamientos recientes (${workouts.length})`}
            subtitle="Haz clic en una sesión para ver ejercicios, series y pesos en kg"
          />
          {workouts.length === 0 ? (
            <p className="py-6 text-center text-xs text-slate-500">No se encontraron entrenamientos recientes.</p>
          ) : (
            <div className="space-y-2">
              {workouts.map((w) => (
                <button
                  key={w.externalId}
                  type="button"
                  onClick={() => void openWorkout(w)}
                  className="flex w-full items-center justify-between rounded-xl border border-slate-800/80 bg-slate-950/60 px-3.5 py-2.5 text-left transition hover:border-emerald-400/50 hover:bg-slate-900/70"
                >
                  <div>
                    <p className="text-xs font-semibold text-slate-100">{w.name}</p>
                    <p className="font-mono-num mt-0.5 text-[11px] text-slate-400">
                      {fmtDate(w.startDate)}
                      {w.duration ? ` · ${Math.round(w.duration)} min` : ""}
                      {w.exerciseCount ? ` · ${w.exerciseCount} ej.` : ""}
                    </p>
                  </div>
                  {w.volumeKg !== null && w.volumeKg !== undefined && (
                    <StatusBadge tone="cyan">{Math.round(w.volumeKg).toLocaleString()} kg</StatusBadge>
                  )}
                </button>
              ))}
            </div>
          )}
        </GlassCard>

        <GlassCard className="lg:col-span-5">
          <SectionHeader
            eyebrow="PRs"
            title={`Personal Records (${prs.length})`}
            subtitle="Haz clic para ver progresión del ejercicio"
          />
          {prs.length === 0 ? (
            <p className="py-6 text-center text-xs text-slate-500">Sin PRs registrados.</p>
          ) : (
            <div className="max-h-[460px] space-y-2 overflow-y-auto pr-1">
              {prs.slice(0, 35).map((pr) => (
                <button
                  key={pr.exerciseName}
                  type="button"
                  onClick={() => void openExerciseHistory(pr.exerciseName)}
                  className="flex w-full items-center justify-between gap-2 rounded-xl border border-slate-800/80 bg-slate-950/60 px-3 py-2 text-left transition hover:border-amber-400/50"
                >
                  <div className="flex min-w-0 items-center gap-2">
                    <Trophy className="h-3.5 w-3.5 shrink-0 text-amber-400" />
                    <span className="truncate text-xs font-medium text-slate-200">{pr.exerciseName}</span>
                  </div>
                  <div className="flex shrink-0 items-center gap-2">
                    <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-400">
                      {pr.typeLabel}
                    </span>
                    <span className="font-mono-num text-xs font-semibold text-amber-300">
                      {fmtKg(pr.weightKg)}
                      {pr.reps ? ` × ${pr.reps}` : ""}
                    </span>
                  </div>
                </button>
              ))}
            </div>
          )}
        </GlassCard>
      </div>

      {/* Workout Detail Modal */}
      {selectedWorkout && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm">
          <div className="max-h-[85vh] w-full max-w-2xl overflow-y-auto rounded-2xl border border-slate-800 bg-[#0b1018] p-5 shadow-2xl">
            <div className="mb-4 flex items-center justify-between">
              <h3 className="text-sm font-bold text-slate-100">{selectedWorkout.title}</h3>
              <button
                type="button"
                onClick={() => setSelectedWorkout(null)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            {workoutLoading || !selectedWorkout.data ? (
              <LoadingState label="Cargando ejercicios y series..." />
            ) : (
              <div className="space-y-3">
                {(selectedWorkout.data.exercises ?? []).map((ex, i) => (
                  <div key={`${ex.exerciseName}-${i}`} className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
                    <div className="mb-2 flex items-center justify-between">
                      <button
                        type="button"
                        onClick={() => void openExerciseHistory(ex.exerciseName)}
                        className="text-xs font-semibold text-emerald-300 hover:underline"
                      >
                        {ex.exerciseName}
                      </button>
                      <span className="font-mono-num text-[11px] text-slate-400">{ex.sets.length} sets</span>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {ex.sets.map((s, si) => (
                        <span
                          key={si}
                          className={`font-mono-num rounded-lg border px-2 py-0.5 text-[11px] ${
                            s.isWarmup
                              ? "border-slate-800 bg-slate-900/50 text-slate-400"
                              : "border-slate-700 bg-slate-900 text-slate-100"
                          }`}
                        >
                          {s.isWarmup ? "W" : `#${si + 1}`}: {fmtKg(s.weightKg)} × {s.reps ?? 0}
                        </span>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {/* Exercise History Modal */}
      {selectedExercise && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm">
          <div className="max-h-[85vh] w-full max-w-2xl overflow-y-auto rounded-2xl border border-slate-800 bg-[#0b1018] p-5 shadow-2xl">
            <div className="mb-4 flex items-center justify-between">
              <div className="flex items-center gap-2">
                <History className="h-4 w-4 text-emerald-400" />
                <h3 className="text-sm font-bold text-slate-100">{selectedExercise.name}</h3>
              </div>
              <button
                type="button"
                onClick={() => setSelectedExercise(null)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            {exerciseLoading || !selectedExercise.data ? (
              <LoadingState label="Cargando historial..." />
            ) : (
              <ExerciseHistoryView history={selectedExercise.data} />
            )}
          </div>
        </div>
      )}
    </div>
  );
}

function ExerciseHistoryView({ history }: { history: GravlExerciseHistory }) {
  const sessions = history.sessions ?? [];
  const chartData = [...sessions]
    .reverse()
    .map((s) => ({
      date: s.date?.slice(5) || s.date,
      e1rm: s.estimatedOneRepMaxKg ?? 0,
      topWeight: s.topSetWeightKg ?? 0,
    }));
  const bestE1rm = sessions.reduce((m, s) => Math.max(m, s.estimatedOneRepMaxKg ?? 0), 0);

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-3 gap-3">
        <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
          <p className="text-[10px] uppercase tracking-wider text-slate-400">Sesiones</p>
          <p className="font-mono-num mt-1 text-lg font-bold text-slate-100">{history.totalSessions ?? sessions.length}</p>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
          <p className="text-[10px] uppercase tracking-wider text-slate-400">Frecuencia</p>
          <p className="font-mono-num mt-1 text-lg font-bold text-cyan-300">
            {history.weeklyFrequency ? `${Number(history.weeklyFrequency.toFixed(2))}/sem` : "--"}
          </p>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
          <p className="text-[10px] uppercase tracking-wider text-slate-400">Mejor e1RM</p>
          <p className="font-mono-num mt-1 text-lg font-bold text-emerald-300">{fmtKg(bestE1rm)}</p>
        </div>
      </div>

      {chartData.length > 1 && (
        <div className="h-44 w-full rounded-xl border border-slate-800 bg-slate-950/60 p-3">
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={chartData}>
              <CartesianGrid stroke="rgba(148,163,184,0.1)" strokeDasharray="3 3" />
              <XAxis dataKey="date" tick={{ fill: "#94a3b8", fontSize: 10 }} />
              <YAxis tick={{ fill: "#94a3b8", fontSize: 10 }} domain={["auto", "auto"]} />
              <Tooltip contentStyle={CHART_TOOLTIP_STYLE} />
              <Line type="monotone" dataKey="e1rm" name="e1RM (kg)" stroke="#10b981" strokeWidth={2} dot={{ r: 3 }} />
              <Line type="monotone" dataKey="topWeight" name="Top Set (kg)" stroke="#22d3ee" strokeWidth={2} dot={{ r: 3 }} />
            </LineChart>
          </ResponsiveContainer>
        </div>
      )}

      <div className="space-y-2.5">
        {sessions.map((s, idx) => (
          <div key={`${s.date}-${idx}`} className="rounded-xl border border-slate-800 bg-slate-950/70 p-3">
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
              <div>
                <p className="text-xs font-semibold text-slate-100">{s.workoutName}</p>
                <p className="font-mono-num text-[11px] text-slate-400">{fmtDate(s.date)}</p>
              </div>
              <div className="flex items-center gap-2">
                {s.estimatedOneRepMaxKg && (
                  <StatusBadge tone="emerald">e1RM {fmtKg(s.estimatedOneRepMaxKg)}</StatusBadge>
                )}
                {s.totalVolumeKg && (
                  <StatusBadge tone="cyan">{Math.round(s.totalVolumeKg).toLocaleString()} kg</StatusBadge>
                )}
              </div>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {s.sets.map((st, si) => (
                <span
                  key={si}
                  className={`font-mono-num rounded-lg border px-2 py-0.5 text-[11px] ${
                    st.isWarmup
                      ? "border-slate-800 bg-slate-900/50 text-slate-400"
                      : "border-slate-700 bg-slate-900 text-slate-100"
                  }`}
                >
                  {st.isWarmup ? "W" : `#${si + 1}`}: {fmtKg(st.weightKg)} × {st.reps ?? 0}
                </span>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
