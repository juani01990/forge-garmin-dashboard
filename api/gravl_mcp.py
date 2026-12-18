"""Gravl MCP (https://mcp.gravl.ai/mcp) OAuth 2.1 + Streamable HTTP client & DB connector."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

import httpx
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from .auth import _is_https, _resolve_base_url, _sign_payload, _verify_token
from .db import DEFAULT_DB_PATH, get_conn, utcnow_iso

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
GRAVL_STORE_PATH = DATA_DIR / "gravl_tokens.json"

GRAVL_MCP_URL = "https://mcp.gravl.ai/mcp"
GRAVL_AS_METADATA_URL = "https://mcp.gravl.ai/.well-known/oauth-authorization-server"
GRAVL_OAUTH_COOKIE = "forge_gravl_oauth"
GRAVL_OAUTH_TTL = 10 * 60
LB_PER_KG = 2.2046226218

GRAVL_MUSCLE_NAMES: Dict[int, str] = {
    1: "Abs",
    2: "Chest",
    3: "Back",
    4: "Biceps",
    5: "Glutes",
    6: "Shoulders",
    7: "Triceps",
    8: "Lower Back",
    9: "Quads",
    10: "Hamstrings",
    11: "Calves",
    12: "Traps",
    13: "Abductors",
    14: "Forearms",
    15: "Neck",
    16: "Adductors",
}

_AS_META_CACHE: Optional[Dict[str, Any]] = None


def _lb_to_kg(val: Any, decimals: int = 2) -> Optional[float]:
    if val is None or not isinstance(val, (int, float)):
        return None
    return round(float(val) / LB_PER_KG, decimals)


def _gravl_activity_id(external_id: str) -> int:
    """Deterministic negative int64 ID so Gravl workouts never collide with Garmin IDs."""
    h = int(hashlib.sha1(external_id.encode("utf-8")).hexdigest()[:12], 16)
    return -((h % 8_000_000_000) + 1_000_000_000)


def _infer_garmin_category(exercise_name: str) -> str:
    n = (exercise_name or "").lower()
    if any(k in n for k in ("romanian", "deadlift", "rdl")):
        return "DEADLIFT"
    if any(k in n for k in ("hack squat", "squat", "leg extension", "sissy")):
        return "SQUAT"
    if "leg press" in n:
        return "LEG_PRESS"
    if any(k in n for k in ("leg curl", "hamstring curl")):
        return "LEG_CURL"
    if any(k in n for k in ("lunge", "split squat", "step up")):
        return "LUNGE"
    if any(k in n for k in ("hip thrust", "glute bridge", "kickback")):
        return "HIP_RAISE"
    if any(k in n for k in ("calf", "calves")):
        return "CALF_RAISE"
    if any(k in n for k in ("bench press", "chest press", "incline press")):
        return "BENCH_PRESS"
    if any(k in n for k in ("fly", "flye", "pec deck", "crossover")):
        return "FLYE"
    if "dip" in n:
        return "DIP"
    if "push up" in n or "push-up" in n:
        return "PUSH_UP"
    if any(k in n for k in ("pull up", "pull-up", "chin up", "chin-up")):
        return "PULL_UP"
    if any(k in n for k in ("pulldown", "pull-down", "lat pull")):
        return "LAT_PULLDOWN"
    if any(k in n for k in ("row", "face pull")):
        return "ROW"
    if any(k in n for k in ("lateral raise", "front raise", "rear delt")):
        return "LATERAL_RAISE"
    if any(k in n for k in ("shoulder press", "overhead press", "military press", "arnold press")):
        return "SHOULDER_PRESS"
    if "shrug" in n:
        return "SHRUG"
    if "curl" in n:
        return "CURL"
    if any(k in n for k in ("tricep", "pushdown", "skullcrusher", "skull crusher")):
        return "TRICEPS_EXTENSION"
    if any(k in n for k in ("crunch", "plank", "ab ", "abs", "leg raise")):
        return "CRUNCH"
    return "TOTAL_BODY"


def _read_store() -> Dict[str, Any]:
    if not GRAVL_STORE_PATH.exists():
        return {}
    try:
        data = json.loads(GRAVL_STORE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_store(data: Dict[str, Any]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    GRAVL_STORE_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
    try:
        os.chmod(GRAVL_STORE_PATH, 0o600)
    except OSError:
        pass


def is_gravl_connected() -> bool:
    store = _read_store()
    tokens = store.get("tokens")
    return isinstance(tokens, dict) and bool(tokens.get("access_token") or tokens.get("refresh_token"))


async def _get_as_metadata() -> Dict[str, Any]:
    global _AS_META_CACHE
    if _AS_META_CACHE is not None:
        return _AS_META_CACHE
    async with httpx.AsyncClient(timeout=15.0) as client:
        res = await client.get(GRAVL_AS_METADATA_URL)
        res.raise_for_status()
        _AS_META_CACHE = res.json()
        return _AS_META_CACHE


async def _get_or_register_client(redirect_uri: str) -> str:
    store = _read_store()
    clients = store.setdefault("clients", {})
    existing = clients.get(redirect_uri)
    if isinstance(existing, dict) and existing.get("client_id"):
        return str(existing["client_id"])

    meta = await _get_as_metadata()
    reg_url = meta.get("registration_endpoint")
    if not reg_url:
        raise RuntimeError("Gravl OAuth server does not advertise registration_endpoint")

    async with httpx.AsyncClient(timeout=15.0) as client:
        res = await client.post(
            reg_url,
            json={
                "client_name": "FORGE Garmin Dashboard",
                "redirect_uris": [redirect_uri],
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
                "token_endpoint_auth_method": "none",
            },
        )
        res.raise_for_status()
        reg_data = res.json()

    client_id = str(reg_data["client_id"])
    clients[redirect_uri] = {"client_id": client_id, "registered_at": int(time.time())}
    _write_store(store)
    return client_id


async def _refresh_access_token() -> Optional[str]:
    store = _read_store()
    tokens = store.get("tokens") or {}
    refresh_token = tokens.get("refresh_token")
    client_id = tokens.get("client_id")
    if not refresh_token or not client_id:
        return None

    meta = await _get_as_metadata()
    token_url = meta["token_endpoint"]
    async with httpx.AsyncClient(timeout=15.0) as client:
        res = await client.post(
            token_url,
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": client_id,
                "resource": GRAVL_MCP_URL,
            },
        )
        if res.status_code >= 400:
            return None
        new_tok = res.json()

    access_token = new_tok.get("access_token")
    if not access_token:
        return None
    expires_in = int(new_tok.get("expires_in") or 3600)
    store["tokens"] = {
        "access_token": access_token,
        "refresh_token": new_tok.get("refresh_token") or refresh_token,
        "expires_at": int(time.time()) + expires_in,
        "client_id": client_id,
    }
    _write_store(store)
    return str(access_token)


async def _get_valid_access_token() -> Optional[str]:
    store = _read_store()
    tokens = store.get("tokens") or {}
    access_token = tokens.get("access_token")
    expires_at = int(tokens.get("expires_at") or 0)
    if access_token and expires_at > int(time.time()) + 60:
        return str(access_token)
    return await _refresh_access_token()


def _parse_mcp_response(res: httpx.Response) -> Any:
    ctype = (res.headers.get("content-type") or "").lower()
    payload: Optional[Dict[str, Any]] = None
    if "text/event-stream" in ctype:
        for line in res.text.splitlines():
            if line.startswith("data: "):
                raw = line[6:].strip()
                if raw:
                    payload = json.loads(raw)
                    break
    else:
        payload = res.json()

    if not isinstance(payload, dict):
        raise RuntimeError("Empty or invalid MCP response")
    if "error" in payload:
        err = payload["error"]
        raise RuntimeError(err.get("message") if isinstance(err, dict) else str(err))

    result = payload.get("result") or {}
    if result.get("isError"):
        content = result.get("content") or []
        msg = content[0].get("text") if content and isinstance(content[0], dict) else "Gravl tool error"
        raise RuntimeError(str(msg))

    if "structuredContent" in result and result["structuredContent"] is not None:
        return result["structuredContent"]

    content = result.get("content") or []
    if content and isinstance(content[0], dict) and "text" in content[0]:
        text = str(content[0]["text"])
        try:
            return json.loads(text)
        except Exception:
            return {"text": text}
    return result


async def call_gravl_tool(name: str, arguments: Optional[Dict[str, Any]] = None) -> Any:
    token = await _get_valid_access_token()
    if not token:
        raise PermissionError("Gravl account is not connected")

    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    body = {
        "jsonrpc": "2.0",
        "id": secrets.randbelow(100000) + 1,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments or {}},
    }

    async with httpx.AsyncClient(timeout=25.0) as client:
        res = await client.post(GRAVL_MCP_URL, headers=headers, json=body)
        if res.status_code == 401:
            refreshed = await _refresh_access_token()
            if not refreshed:
                raise PermissionError("Gravl session expired; please reconnect")
            headers["Authorization"] = f"Bearer {refreshed}"
            res = await client.post(GRAVL_MCP_URL, headers=headers, json=body)
        res.raise_for_status()
        return _parse_mcp_response(res)


def _normalize_workouts(raw: Any) -> List[Dict[str, Any]]:
    items = raw.get("workouts", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    out: List[Dict[str, Any]] = []
    for w in items:
        if not isinstance(w, dict):
            continue
        vol_kg = _lb_to_kg(w.get("volume"), 1)
        if (vol_kg or 0) <= 0 and (w.get("exerciseCount") or 0) <= 0:
            continue
        out.append(
            {
                "externalId": w.get("externalId"),
                "name": w.get("name") or "Gym Workout",
                "startDate": w.get("startDate"),
                "duration": w.get("duration"),
                "volumeKg": vol_kg,
                "calories": w.get("calories"),
                "exerciseCount": w.get("exerciseCount"),
                "personalRecordCount": w.get("personalRecordCount"),
            }
        )
    return out


def _normalize_prs(raw: Any) -> List[Dict[str, Any]]:
    items = raw.get("personalRecords", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    by_exercise: Dict[str, Dict[str, Any]] = {}
    for pr in items:
        if not isinstance(pr, dict):
            continue
        pr_type = pr.get("type")
        # type 1 = Max Weight (1RM), type 2 = Best Set, type 3 = Total Volume
        if pr_type not in (1, 2):
            continue
        name = str(pr.get("exerciseName") or "").strip()
        if not name:
            continue
        weight_kg = _lb_to_kg(pr.get("weight"), 2)
        if weight_kg is None:
            continue
        existing = by_exercise.get(name)
        # Prefer type 1 (Max Weight), or higher weight
        if existing is None or (pr_type == 1 and existing["type"] != 1) or (
            pr_type == existing["type"] and weight_kg > existing["weightKg"]
        ):
            by_exercise[name] = {
                "exerciseId": pr.get("exerciseId"),
                "exerciseName": name,
                "type": pr_type,
                "typeLabel": "1RM" if pr_type == 1 else "Best Set",
                "weightKg": weight_kg,
                "reps": pr.get("reps"),
                "achievedAt": pr.get("achievedAt"),
            }
    return sorted(by_exercise.values(), key=lambda x: str(x.get("achievedAt") or ""), reverse=True)


def _normalize_scores(raw: Any) -> Dict[str, Any]:
    rows = raw.get("strengthScores", []) if isinstance(raw, dict) else []
    latest = rows[0] if rows and isinstance(rows[0], dict) else {}
    muscles = [
        {
            "muscle": m.get("muscle"),
            "muscleName": m.get("muscleName"),
            "score": m.get("score"),
            "change": m.get("change"),
        }
        for m in (latest.get("muscles") or [])
        if isinstance(m, dict) and m.get("score") is not None
    ]
    return {
        "weekStart": latest.get("weekStart"),
        "overall": latest.get("total"),
        "change": latest.get("change"),
        "muscles": muscles,
    }


def _normalize_workout_detail(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    exercises = []
    for ex in raw.get("exercises") or []:
        if not isinstance(ex, dict):
            continue
        sets = []
        for s in ex.get("sets") or []:
            if not isinstance(s, dict):
                continue
            sets.append(
                {
                    "order": s.get("order"),
                    "reps": s.get("reps"),
                    "weightKg": _lb_to_kg(s.get("weight"), 2),
                    "rpe": s.get("rpe"),
                    "isWarmup": s.get("setType") == 1,
                }
            )
        exercises.append(
            {
                "exerciseId": ex.get("exerciseId"),
                "exerciseName": ex.get("exerciseName") or "Exercise",
                "sets": sets,
            }
        )
    return {
        "externalId": raw.get("externalId"),
        "name": raw.get("name"),
        "startDate": raw.get("startDate"),
        "duration": raw.get("duration"),
        "volumeKg": _lb_to_kg(raw.get("volume"), 1),
        "calories": raw.get("calories"),
        "exercises": exercises,
    }


def _normalize_exercise_history(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        return {"sessions": []}
    sessions = []
    for sess in raw.get("sessions") or []:
        if not isinstance(sess, dict):
            continue
        sets = []
        for s in sess.get("sets") or []:
            if not isinstance(s, dict):
                continue
            sets.append(
                {
                    "order": s.get("order"),
                    "reps": s.get("reps"),
                    "weightKg": _lb_to_kg(s.get("weight"), 2),
                    "rpe": s.get("rpe"),
                    "isWarmup": s.get("setType") == 1,
                }
            )
        sessions.append(
            {
                "date": sess.get("date"),
                "workoutName": sess.get("workoutName") or "Gym Workout",
                "estimatedOneRepMaxKg": _lb_to_kg(sess.get("estimatedOneRepMax"), 2),
                "topSetWeightKg": _lb_to_kg(sess.get("topSetWeight"), 2),
                "topSetReps": sess.get("topSetReps"),
                "totalVolumeKg": _lb_to_kg(sess.get("totalVolume"), 1),
                "totalSets": sess.get("totalSets"),
                "sets": sets,
            }
        )
    return {
        "exerciseId": raw.get("exerciseId"),
        "exerciseName": raw.get("exerciseName") or "Exercise",
        "totalSessions": raw.get("totalSessions"),
        "weeklyFrequency": raw.get("weeklyFrequency"),
        "sessions": sessions,
    }


def _normalize_training_summary(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        return {"improved": [], "declined": [], "balance": []}

    changes = raw.get("exerciseChanges") or {}

    def _map_change(item: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "exerciseId": item.get("exerciseId"),
            "exerciseName": item.get("exerciseName") or "Exercise",
            "muscle": GRAVL_MUSCLE_NAMES.get(item.get("muscle"), str(item.get("muscle") or "")),
            "sessions": item.get("sessions"),
            "baselineOneRepMaxKg": _lb_to_kg(item.get("baselineOneRepMax"), 2),
            "latestOneRepMaxKg": _lb_to_kg(item.get("latestOneRepMax"), 2),
            "oneRepMaxChangeKg": _lb_to_kg(item.get("oneRepMaxChange"), 2),
            "oneRepMaxChangePct": round(float(item["oneRepMaxChangePct"]), 1)
            if isinstance(item.get("oneRepMaxChangePct"), (int, float))
            else None,
            "volumeChangePct": round(float(item["volumeChangePct"]), 1)
            if isinstance(item.get("volumeChangePct"), (int, float))
            else None,
            "lastSessionDate": item.get("lastSessionDate"),
        }

    improved = [
        _map_change(x)
        for x in (changes.get("improved") or [])
        if isinstance(x, dict)
    ]
    declined = [
        _map_change(x)
        for x in (changes.get("declined") or [])
        if isinstance(x, dict)
    ]
    balance = [
        {
            "muscle": GRAVL_MUSCLE_NAMES.get(g.get("muscle"), str(g.get("muscle") or "")),
            "sets": g.get("sets"),
            "sharePct": g.get("sharePct"),
            "volumeKg": _lb_to_kg(g.get("volume"), 0),
        }
        for g in ((raw.get("balance") or {}).get("groups") or [])
        if isinstance(g, dict)
    ]
    return {
        "from": changes.get("from"),
        "to": changes.get("to"),
        "improved": improved,
        "declined": declined,
        "balance": balance,
    }


async def sync_gravl_to_db(db_path: Path = DEFAULT_DB_PATH, limit: int = 20) -> Dict[str, int]:
    """Sync Gravl gym workouts and sets into FORGE's SQLite activities + strength_sets."""
    raw_list = await call_gravl_tool("list_workouts", {"limit": limit, "source": "gravl"})
    workouts = _normalize_workouts(raw_list)
    if not workouts:
        return {"workouts_synced": 0, "sets_synced": 0}

    sem = asyncio.Semaphore(4)

    async def _fetch_one(ext_id: str) -> Optional[Dict[str, Any]]:
        async with sem:
            try:
                return await call_gravl_tool("get_workout", {"workoutExternalId": ext_id})
            except Exception:
                return None

    details = await asyncio.gather(
        *[_fetch_one(str(w["externalId"])) for w in workouts if w.get("externalId")]
    )

    def _write_db() -> Dict[str, int]:
        workouts_synced = 0
        sets_synced = 0
        now_iso = utcnow_iso()
        with get_conn(db_path) as conn:
            for d in details:
                if not isinstance(d, dict) or not d.get("externalId"):
                    continue
                ext_id = str(d["externalId"])
                act_id = _gravl_activity_id(ext_id)
                start_raw = str(d.get("startDate") or "")
                cdate = start_raw[:10] if len(start_raw) >= 10 else utcnow_iso()[:10]
                start_local = start_raw[:19].replace("T", " ") if len(start_raw) >= 19 else cdate
                dur_s = float(d.get("duration") or 0) * 60.0

                all_sets: List[Dict[str, Any]] = []
                idx = 0
                for ex in d.get("exercises") or []:
                    if not isinstance(ex, dict):
                        continue
                    ex_name = str(ex.get("exerciseName") or "Exercise").strip()
                    cat = _infer_garmin_category(ex_name)
                    for s in ex.get("sets") or []:
                        if not isinstance(s, dict):
                            continue
                        reps = int(s.get("reps") or 0)
                        w_kg = _lb_to_kg(s.get("weight"), 2) or 0.0
                        set_type = "WARMUP" if s.get("setType") == 1 else "ACTIVE"
                        all_sets.append(
                            {
                                "set_index": idx,
                                "category": cat,
                                "exercise_name": ex_name,
                                "set_type": set_type,
                                "reps": reps,
                                "weight_kg": w_kg,
                                "volume_kg": round(w_kg * reps, 2),
                            }
                        )
                        idx += 1

                active_sets = sum(1 for s in all_sets if s["set_type"] == "ACTIVE")
                total_reps = sum(s["reps"] for s in all_sets if s["set_type"] == "ACTIVE")

                conn.execute(
                    """
                    INSERT INTO activities (
                        activity_id, name, type, event_type, start_time_local, calendar_date,
                        duration_s, moving_duration_s, distance_m, calories, sets_fetched, raw_json
                    ) VALUES (?, ?, 'strength_training', 'STRENGTH_TRAINING', ?, ?, ?, ?, 0, ?, 1, ?)
                    ON CONFLICT(activity_id) DO UPDATE SET
                        name=excluded.name,
                        start_time_local=excluded.start_time_local,
                        calendar_date=excluded.calendar_date,
                        duration_s=excluded.duration_s,
                        calories=excluded.calories,
                        sets_fetched=1,
                        raw_json=excluded.raw_json
                    """,
                    (
                        act_id,
                        d.get("name") or "Gravl Strength",
                        start_local,
                        cdate,
                        dur_s,
                        dur_s,
                        d.get("calories") or 0,
                        json.dumps({"source": "gravl", "externalId": ext_id}),
                    ),
                )
                conn.execute("DELETE FROM exercise_sets WHERE activity_id = ?", (act_id,))
                for s in all_sets:
                    conn.execute(
                        """
                        INSERT INTO exercise_sets (
                            activity_id, set_index, set_type, category, exercise_name,
                            probability, reps, weight_kg, user_corrected
                        ) VALUES (?, ?, ?, ?, ?, 100.0, ?, ?, 1)
                        """,
                        (
                            act_id,
                            s["set_index"],
                            s["set_type"],
                            s["category"],
                            s["exercise_name"],
                            s["reps"],
                            s["weight_kg"],
                        ),
                    )
                    sets_synced += 1
                workouts_synced += 1

        return {"workouts_synced": workouts_synced, "sets_synced": sets_synced}

    return await asyncio.to_thread(_write_db)


def build_gravl_routes(db_path: Optional[Path] = None) -> List[Route]:
    resolved_db = db_path or DEFAULT_DB_PATH

    async def gravl_status(_request: Request) -> Response:
        store = _read_store()
        tokens = store.get("tokens") or {}
        return JSONResponse(
            {
                "connected": is_gravl_connected(),
                "expires_at": tokens.get("expires_at"),
                "mcp_url": GRAVL_MCP_URL,
            }
        )

    async def gravl_oauth_start(request: Request) -> Response:
        redirect_uri = f"{_resolve_base_url(request)}/api/gravl/oauth/callback"
        try:
            meta = await _get_as_metadata()
            client_id = await _get_or_register_client(redirect_uri)
        except Exception as exc:
            return RedirectResponse(f"/strength?{urlencode({'gravl_error': str(exc)})}", status_code=302)

        verifier = secrets.token_urlsafe(48)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
            .decode("ascii")
            .rstrip("=")
        )
        state = secrets.token_urlsafe(24)

        params = urlencode(
            {
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "scope": "openid email profile offline_access",
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "resource": GRAVL_MCP_URL,
            }
        )
        resp = RedirectResponse(f"{meta['authorization_endpoint']}?{params}", status_code=302)
        resp.set_cookie(
            GRAVL_OAUTH_COOKIE,
            _sign_payload(
                {
                    "state": state,
                    "verifier": verifier,
                    "client_id": client_id,
                    "redirect_uri": redirect_uri,
                },
                GRAVL_OAUTH_TTL,
            ),
            max_age=GRAVL_OAUTH_TTL,
            httponly=True,
            samesite="lax",
            secure=_is_https(request),
            path="/",
        )
        return resp

    async def gravl_oauth_callback(request: Request) -> Response:
        error = request.query_params.get("error")
        if error:
            return RedirectResponse(f"/strength?{urlencode({'gravl_error': error})}", status_code=302)

        code = request.query_params.get("code", "")
        state = request.query_params.get("state", "")
        cookie_data = _verify_token(request.cookies.get(GRAVL_OAUTH_COOKIE))
        if not code or not state or not cookie_data or cookie_data.get("state") != state:
            return RedirectResponse("/strength?gravl_error=invalid_state", status_code=302)

        try:
            meta = await _get_as_metadata()
            async with httpx.AsyncClient(timeout=15.0) as client:
                tok_res = await client.post(
                    meta["token_endpoint"],
                    data={
                        "grant_type": "authorization_code",
                        "code": code,
                        "redirect_uri": cookie_data["redirect_uri"],
                        "client_id": cookie_data["client_id"],
                        "code_verifier": cookie_data["verifier"],
                        "resource": GRAVL_MCP_URL,
                    },
                )
                tok_res.raise_for_status()
                tok_json = tok_res.json()
        except Exception as exc:
            return RedirectResponse(f"/strength?{urlencode({'gravl_error': str(exc)})}", status_code=302)

        access_token = tok_json.get("access_token")
        if not access_token:
            return RedirectResponse("/strength?gravl_error=missing_access_token", status_code=302)

        expires_in = int(tok_json.get("expires_in") or 3600)
        store = _read_store()
        store["tokens"] = {
            "access_token": access_token,
            "refresh_token": tok_json.get("refresh_token"),
            "expires_at": int(time.time()) + expires_in,
            "client_id": cookie_data["client_id"],
        }
        _write_store(store)

        # Initial sync into Strength Lab SQLite on connect
        try:
            await sync_gravl_to_db(resolved_db, limit=15)
        except Exception:
            pass

        resp = RedirectResponse("/strength", status_code=302)
        resp.delete_cookie(GRAVL_OAUTH_COOKIE, path="/")
        return resp

    async def gravl_disconnect(_request: Request) -> Response:
        store = _read_store()
        store.pop("tokens", None)
        _write_store(store)
        return JSONResponse({"connected": False})

    async def gravl_overview(_request: Request) -> Response:
        if not is_gravl_connected():
            return JSONResponse({"connected": False})
        try:
            summary, scores_raw, workouts_raw, prs_raw = await asyncio.gather(
                call_gravl_tool("get_training_summary", {"rankBy": "oneRepMax"}),
                call_gravl_tool("get_strength_scores", {"includeExercises": False}),
                call_gravl_tool("list_workouts", {"limit": 20, "source": "gravl"}),
                call_gravl_tool("list_personal_records", {}),
            )
            return JSONResponse(
                {
                    "connected": True,
                    "summary": _normalize_training_summary(summary),
                    "scores": _normalize_scores(scores_raw),
                    "workouts": _normalize_workouts(workouts_raw),
                    "personal_records": _normalize_prs(prs_raw),
                }
            )
        except PermissionError as exc:
            return JSONResponse({"connected": False, "error": str(exc)}, status_code=401)
        except Exception as exc:
            return JSONResponse({"connected": True, "error": str(exc)}, status_code=502)

    async def gravl_sync(_request: Request) -> Response:
        if not is_gravl_connected():
            return JSONResponse({"error": "Gravl account is not connected"}, status_code=401)
        try:
            result = await sync_gravl_to_db(resolved_db, limit=20)
            return JSONResponse({"ok": True, **result})
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=502)

    async def gravl_workout_detail(request: Request) -> Response:
        workout_id = request.path_params["workout_id"]
        try:
            raw = await call_gravl_tool("get_workout", {"workoutExternalId": workout_id})
            return JSONResponse({"workout": _normalize_workout_detail(raw)})
        except PermissionError as exc:
            return JSONResponse({"error": str(exc)}, status_code=401)
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=502)

    async def gravl_exercise_history(request: Request) -> Response:
        exercise_name = request.path_params["exercise_name"]
        try:
            raw = await call_gravl_tool(
                "get_exercise_history", {"exerciseId": exercise_name, "limit": 12}
            )
            return JSONResponse({"history": _normalize_exercise_history(raw)})
        except PermissionError as exc:
            return JSONResponse({"error": str(exc)}, status_code=401)
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=502)

    return [
        Route("/api/gravl/status", gravl_status, methods=["GET"]),
        Route("/api/gravl/oauth/start", gravl_oauth_start, methods=["GET"]),
        Route("/api/gravl/oauth/callback", gravl_oauth_callback, methods=["GET"]),
        Route("/api/gravl/disconnect", gravl_disconnect, methods=["POST"]),
        Route("/api/gravl/overview", gravl_overview, methods=["GET"]),
        Route("/api/gravl/sync", gravl_sync, methods=["POST"]),
        Route("/api/gravl/workout/{workout_id}", gravl_workout_detail, methods=["GET"]),
        Route("/api/gravl/exercise/{exercise_name:path}/history", gravl_exercise_history, methods=["GET"]),
    ]
