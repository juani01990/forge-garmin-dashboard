"""Gemini AI Coach, Hypertrophy Audit, and Contextual Q&A for FORGE Dashboard."""

from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from google import genai
from google.genai import types
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from .analytics import analyze_engine, analyze_recovery, build_today_payload
from .db import DEFAULT_DB_PATH, get_conn, get_settings
from .gravl_mcp import (
    _normalize_prs,
    _normalize_scores,
    _normalize_training_summary,
    _normalize_workouts,
    call_gravl_tool,
    is_gravl_connected,
)

DEFAULT_GEMINI_MODEL = "gemini-4-helium"

_DAILY_CACHE: Dict[str, Dict[str, Any]] = {}
_AUDIT_CACHE: Dict[str, Dict[str, Any]] = {}


def is_gemini_enabled() -> bool:
    return bool(os.environ.get("GEMINI_API_KEY", "").strip())


def _get_model_name() -> str:
    return os.environ.get("GEMINI_MODEL", "").strip() or DEFAULT_GEMINI_MODEL


def _get_client() -> genai.Client:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise PermissionError("GEMINI_API_KEY no está configurada en el entorno.")
    return genai.Client(api_key=api_key)


def _get_model_candidates() -> List[str]:
    primary = _get_model_name()
    fallbacks = [
        "gemini-3.8-flash",
        "gemini-3.6-flash",
        "gemini-3.5-flash",
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
    ]
    out = [primary]
    for m in fallbacks:
        if m not in out:
            out.append(m)
    return out


def _is_transient_gemini_error(exc: Exception) -> bool:
    msg = str(exc)
    return any(
        token in msg
        for token in ("503", "429", "UNAVAILABLE", "RESOURCE_EXHAUSTED", "NOT_FOUND")
    )


def _gemini_error_response(endpoint: str, exc: Exception) -> JSONResponse:
    msg = str(exc)
    print(f"[gemini] {endpoint} failed: {msg}", flush=True)
    is_unavailable = any(
        token in msg for token in ("503", "429", "UNAVAILABLE", "RESOURCE_EXHAUSTED")
    )
    status = 503 if is_unavailable else 502
    return JSONResponse({"error": f"Error de Gemini: {exc}"}, status_code=status)


def _generate_with_fallback(client: genai.Client, contents: Any, config: types.GenerateContentConfig) -> Any:
    last_exc: Optional[Exception] = None
    for model_name in _get_model_candidates():
        try:
            return client.models.generate_content(model=model_name, contents=contents, config=config)
        except Exception as exc:
            last_exc = exc
            if _is_transient_gemini_error(exc):
                print(f"[gemini] model={model_name} failed, trying fallback: {exc}", flush=True)
                continue
            raise
    if last_exc:
        raise last_exc
    raise RuntimeError("No Gemini model available")


async def _gather_context(db_path: Path, include_equipment: bool = False) -> Dict[str, Any]:
    def _read_garmin() -> Dict[str, Any]:
        with get_conn(db_path) as conn:
            settings = get_settings(conn)
            today = build_today_payload(conn, settings)
            rec = analyze_recovery(conn, settings, days=7)
            eng = analyze_engine(conn, settings, days=14)
        forge_score = dict(today.get("forge_score") or {})
        forge_score.pop("fuel_pct", None)
        forge_score.pop("protein_days_hit", None)
        ts = eng.get("training_status") or {}
        eng_acts = eng.get("activities") or []
        cardio_acts = [a for a in eng_acts if a.get("type") != "strength_training" and a.get("source") != "gravl"]
        return {
            "date": datetime.now().date().isoformat(),
            "readiness": today.get("readiness"),
            "forge_score": forge_score,
            "vitals": today.get("vitals"),
            "recovery_7d": {
                "sleep_debt_7d_h": rec.get("sleep_debt_7d_h"),
                "hrv_baseline": rec.get("hrv_baseline"),
                "rhr_baseline": rec.get("rhr_baseline"),
                "rhr_spike": rec.get("rhr_spike"),
            },
            "engine_14d": {
                "acwr": ts.get("acwr"),
                "acute_load": ts.get("acute_load"),
                "chronic_load": ts.get("chronic_load"),
                "acwr_status": ts.get("acwr_status"),
                "training_status": ts.get("status"),
                "cardio_sessions": len(cardio_acts),
                "recent_cardio": cardio_acts[:5],
            },
        }

    ctx: Dict[str, Any] = {"garmin": await asyncio.to_thread(_read_garmin), "gravl_connected": is_gravl_connected()}

    if is_gravl_connected():
        try:
            tasks = [
                call_gravl_tool("get_training_summary", {"rankBy": "oneRepMax"}),
                call_gravl_tool("get_strength_scores", {"includeExercises": False}),
                call_gravl_tool("list_workouts", {"limit": 6, "source": "gravl"}),
                call_gravl_tool("list_personal_records", {}),
            ]
            if include_equipment:
                tasks.append(call_gravl_tool("list_gym_profiles", {}))
            results = await asyncio.gather(*tasks, return_exceptions=True)
            gravl: Dict[str, Any] = {}
            if not isinstance(results[0], Exception):
                gravl["summary"] = _normalize_training_summary(results[0])
            if not isinstance(results[1], Exception):
                gravl["scores"] = _normalize_scores(results[1])
            if not isinstance(results[2], Exception):
                gravl["recent_workouts"] = _normalize_workouts(results[2])
            if not isinstance(results[3], Exception):
                gravl["top_prs"] = _normalize_prs(results[3])[:15]
            if include_equipment and len(results) > 4 and not isinstance(results[4], Exception):
                gravl["gym_profiles"] = results[4]
            ctx["gravl"] = gravl
        except Exception as exc:
            ctx["gravl_error"] = str(exc)

    return ctx


def _extract_json_block(text: str) -> Dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    return json.loads(cleaned)


def build_gemini_routes(db_path: Optional[Path] = None) -> List[Route]:
    resolved_db = db_path or DEFAULT_DB_PATH

    async def ai_status(_request: Request) -> Response:
        return JSONResponse({"enabled": is_gemini_enabled(), "model": _get_model_name()})

    async def ai_daily_coach(request: Request) -> Response:
        if not is_gemini_enabled():
            return JSONResponse({"error": "GEMINI_API_KEY no configurada"}, status_code=400)
        try:
            body = await request.json()
        except Exception:
            body = {}
        force = bool(isinstance(body, dict) and body.get("force"))
        today_key = datetime.now().date().isoformat()
        if not force and today_key in _DAILY_CACHE:
            return JSONResponse({"cached": True, "coach": _DAILY_CACHE[today_key]})

        ctx = await _gather_context(resolved_db, include_equipment=False)
        prompt = (
            "Eres un coach experto en rendimiento deportivo, hipertrofia y recuperación. "
            "Analiza estos datos reales de Garmin (sueño, HRV, RHR, Readiness, ACWR, cardio) y Gravl (gimnasio) "
            "y responde EXCLUSIVAMENTE en JSON válido (sin markdown extra) con estas claves en español:\n"
            '- "headline": frase corta con la recomendación principal del día (máx 12 palabras)\n'
            '- "readiness_verdict": evaluación breve de recuperación/fatiga basada en los números reales\n'
            '- "gym_recommendation": qué hacer hoy en el gimnasio (intensidad, volumen o descanso según Gravl + Garmin)\n'
            '- "cardio_recommendation": recomendación de cardio / Zona 2 según ACWR\n'
            '- "recovery_focus": 1 acción concreta de recuperación para hoy\n'
            '- "warnings": lista de strings con alertas si hay algo riesgoso (puede ser [])\n\n'
            f"DATOS:\n{json.dumps(ctx, ensure_ascii=False)}"
        )

        def _call() -> Dict[str, Any]:
            client = _get_client()
            resp = _generate_with_fallback(
                client,
                prompt,
                types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.3,
                ),
            )
            return _extract_json_block(resp.text or "{}")

        try:
            coach = await asyncio.to_thread(_call)
            _DAILY_CACHE[today_key] = coach
            return JSONResponse({"cached": False, "coach": coach})
        except Exception as exc:
            return _gemini_error_response("daily-coach", exc)

    async def ai_strength_audit(request: Request) -> Response:
        if not is_gemini_enabled():
            return JSONResponse({"error": "GEMINI_API_KEY no configurada"}, status_code=400)
        try:
            body = await request.json()
        except Exception:
            body = {}
        force = bool(isinstance(body, dict) and body.get("force"))
        today_key = datetime.now().date().isoformat()
        if not force and today_key in _AUDIT_CACHE:
            return JSONResponse({"cached": True, "audit": _AUDIT_CACHE[today_key]})

        ctx = await _gather_context(resolved_db, include_equipment=False)
        prompt = (
            "Eres un especialista en hipertrofia y fuerza. Audita los datos de Gravl (progreso de 1RM, ejercicios en caída, "
            "balance muscular por porcentaje de series y Strength Scores) junto con el estado de recuperación de Garmin. "
            "Responde EXCLUSIVAMENTE en JSON válido en español con estas claves:\n"
            '- "summary": diagnóstico general en 2-3 oraciones\n'
            '- "stagnant_exercises": lista de objetos {"exercise": string, "diagnosis": string, "fix": string}\n'
            '- "muscle_imbalances": lista de strings con desbalances detectados (ej. push vs pull, piernas)\n'
            '- "action_plan": lista de 3 a 4 acciones concretas para la próxima semana\n\n'
            f"DATOS:\n{json.dumps(ctx, ensure_ascii=False)}"
        )

        def _call() -> Dict[str, Any]:
            client = _get_client()
            resp = _generate_with_fallback(
                client,
                prompt,
                types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.3,
                ),
            )
            return _extract_json_block(resp.text or "{}")

        try:
            audit = await asyncio.to_thread(_call)
            _AUDIT_CACHE[today_key] = audit
            return JSONResponse({"cached": False, "audit": audit})
        except Exception as exc:
            return _gemini_error_response("strength-audit", exc)

    async def ai_chat(request: Request) -> Response:
        if not is_gemini_enabled():
            return JSONResponse({"error": "GEMINI_API_KEY no configurada"}, status_code=400)
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"error": "JSON inválido"}, status_code=400)

        messages = body.get("messages") or []
        if not isinstance(messages, list) or not messages:
            return JSONResponse({"error": "Se requiere al menos un mensaje"}, status_code=400)

        include_equipment = bool(body.get("include_equipment", True))
        ctx = await _gather_context(resolved_db, include_equipment=include_equipment)

        system_instruction = (
            "Eres FORGE AI Coach, el asistente personal del atleta. Respondes en español claro, directo y accionable. "
            "Tienes acceso a sus datos reales de Garmin (sueño, HRV, RHR, Readiness, cardio) y Gravl (entrenamientos de gimnasio, "
            "scores por músculo, ejercicios que mejoraron/cayeron, PRs y perfil/equipamiento del gimnasio). "
            "Nunca inventes números que no estén en el contexto; si falta algún dato, dilo brevemente.\n\n"
            f"CONTEXTO ACTUAL DEL ATLETA:\n{json.dumps(ctx, ensure_ascii=False)}"
        )

        contents: List[types.Content] = []
        for m in messages[-12:]:
            if not isinstance(m, dict):
                continue
            role = "model" if m.get("role") == "assistant" else "user"
            text = str(m.get("text") or "").strip()
            if text:
                contents.append(types.Content(role=role, parts=[types.Part.from_text(text=text)]))

        if not contents:
            return JSONResponse({"error": "Mensaje vacío"}, status_code=400)

        def _call() -> str:
            client = _get_client()
            resp = _generate_with_fallback(
                client,
                contents,
                types.GenerateContentConfig(
                    system_instruction=system_instruction,
                    temperature=0.4,
                ),
            )
            return (resp.text or "").strip()

        try:
            reply = await asyncio.to_thread(_call)
            return JSONResponse({"reply": reply})
        except Exception as exc:
            return _gemini_error_response("chat", exc)

    return [
        Route("/api/ai/status", ai_status, methods=["GET"]),
        Route("/api/ai/daily-coach", ai_daily_coach, methods=["POST"]),
        Route("/api/ai/strength-audit", ai_strength_audit, methods=["POST"]),
        Route("/api/ai/chat", ai_chat, methods=["POST"]),
    ]
