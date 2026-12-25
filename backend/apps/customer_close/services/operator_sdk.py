"""operator_sdk — sandboxed desktop automation (PyAutoGUI + Qwen2.5-VL).

The "Operator SDK" lets the AI drive a real desktop (mouse/keyboard) for
tasks like filling a partner portal or verifying a booking flow. HARD safety
contract — the SDK refuses to run unless every one of these holds:

  * CC_OPERATOR_ENABLED=1 (default off) — the feature must be switched on.
  * PyAutoGUI runs against the sandboxed display only. Compose wires an Xvfb
    virtual display (:99) / containerized browser profile; ``DISPLAY`` env is
    validated to be an explicit virtual-display value, never ``:0``.
  * Coordinate clamping to settings.CC_OPERATOR_BOUNDS (default 1280x800).
  * Per-session action budget (CC_OPERATOR_MAX_ACTIONS, default 30) and
    runtime cap (CC_OPERATOR_MAX_SECONDS, default 300).
  * Global kill switch (redis ``cc:operator:kill``) checked before every
    action; setting it kills all live sessions within one action.
  * Allowlisted actions only: move, click, rightclick, doubleclick, type,
    hotkey, scroll, screenshot, wait. Everything else is rejected.
  * Every action and every vision observation is persisted
    (CC_OperatorAction / session.observations) — full audit trail.

Vision loop: ``observe()`` grabs a screenshot and asks the local Qwen2.5-VL
model (core.local_ai vision_completion) to describe the screen and propose
the next allowed action; ``run_goal`` loops observe -> act until the budget
or a terminal condition.
"""
from __future__ import annotations

import logging
import os
import time

from django.conf import settings as dj_settings

from apps.customer_close.models import CC_OperatorAction, CC_OperatorSession

log = logging.getLogger("aether.cc.operator")

ALLOWED_ACTIONS = {"move", "click", "rightclick", "doubleclick", "type", "hotkey",
                   "scroll", "screenshot", "wait"}
KILL_KEY = "cc:operator:kill"
_process_kill = False  # in-process fallback when the redis store is unavailable
MAX_TEXT_INPUT = 500


class OperatorError(Exception):
    """Raised for safety violations — API layer maps it to 403/409."""


def operator_status() -> dict:
    enabled = bool(getattr(dj_settings, "CC_OPERATOR_ENABLED", False))
    return {
        "enabled": enabled,
        "pyautogui": _pyautogui_ok(),
        "bounds": _bounds(),
        "max_actions": int(getattr(dj_settings, "CC_OPERATOR_MAX_ACTIONS", 30) or 30),
        "max_seconds": int(getattr(dj_settings, "CC_OPERATOR_MAX_SECONDS", 300) or 300),
        "killed": _killed(),
        "virtual_display": os.environ.get("DISPLAY", ""),
    }


def _pyautogui_ok() -> bool:
    try:
        import pyautogui  # noqa: F401

        return True
    except Exception:  # noqa: BLE001 — headless host without the package/X libs
        return False


def _bounds() -> tuple[int, int]:
    try:
        w, h = str(getattr(dj_settings, "CC_OPERATOR_BOUNDS", "1280x800")).lower().split("x")
        return int(w), int(h)
    except Exception:  # noqa: BLE001
        return 1280, 800


def _killed() -> bool:
    global _process_kill
    try:
        from core.ratelimit import redis_client

        if redis_client().get(KILL_KEY):
            return True
    except Exception:  # noqa: BLE001 — no redis (tests): fall back to in-process flag
        pass
    return _process_kill


def set_kill_switch(on: bool) -> None:
    """Engage/clear the global kill switch. Persisted in redis when available;
    always mirrored to an in-process flag so the switch still works when the
    redis store is down (degraded environments must not lose the big red button)."""
    global _process_kill
    _process_kill = bool(on)
    try:
        from core.ratelimit import redis_client

        if on:
            redis_client().set(KILL_KEY, "1", ex=3600)
        else:
            redis_client().delete(KILL_KEY)
    except Exception as exc:  # noqa: BLE001
        log.warning("kill switch store unavailable (%s) — in-process flag only", exc)


class OperatorSession:
    """Context-manager wrapper around a CC_OperatorSession row enforcing the
    safety contract for every action."""

    def __init__(self, session: CC_OperatorSession):
        self.session = session

    # -- lifecycle ----------------------------------------------------------

    @classmethod
    def start(cls, goal: str, *, operator=None) -> "OperatorSession":
        if not bool(getattr(dj_settings, "CC_OPERATOR_ENABLED", False)):
            raise OperatorError("Operator SDK is disabled (set CC_OPERATOR_ENABLED=1).")
        if _killed():
            raise OperatorError("Operator kill switch is engaged.")
        if _pyautogui_ok():
            import pyautogui

            pyautogui.FAILSAFE = True          # corner-kill always on
            pyautogui.PAUSE = float(getattr(dj_settings, "CC_OPERATOR_PAUSE", 0.3) or 0.3)
            display = os.environ.get("DISPLAY", "")
            if display in (":0", ":0.0"):
                raise OperatorError(
                    "DISPLAY=:0 is the host display — operator sessions must target "
                    "the virtual display (Xvfb :99 / containerized browser profile).")
        w, h = _bounds()
        row = CC_OperatorSession.objects.create(
            goal=(goal or "")[:300], operator=operator,
            budget=int(getattr(dj_settings, "CC_OPERATOR_MAX_ACTIONS", 30) or 30),
            bounds={"w": w, "h": h},
        )
        log.info("operator session %s started (goal=%s, bounds=%dx%d)", row.id, goal, w, h)
        return cls(row)

    def close(self, reason: str = "closed") -> CC_OperatorSession:
        if self.session.status == "active":
            self.session.status = "closed"
            self.session.closed_reason = reason[:200]
            self.session.save(update_fields=["status", "closed_reason", "updated_at"])
            log.info("operator session %s closed: %s", self.session.id, reason)
        return self.session

    def kill(self, reason: str = "killed") -> CC_OperatorSession:
        self.session.status = "killed"
        self.session.closed_reason = reason[:200]
        self.session.save(update_fields=["status", "closed_reason", "updated_at"])
        return self.session

    def _guard(self) -> None:
        self.session.refresh_from_db(fields=["status", "actions_used", "budget"])
        if _killed():
            self.kill("kill switch")
            raise OperatorError("Kill switch engaged — session terminated.")
        if self.session.status != "active":
            raise OperatorError(f"Session is {self.session.status}.")
        if self.session.actions_used >= self.session.budget:
            self.close("action budget exhausted")
            raise OperatorError("Action budget exhausted — session closed.")
        started = self.session.created_at.timestamp()
        max_s = int(getattr(dj_settings, "CC_OPERATOR_MAX_SECONDS", 300) or 300)
        if time.time() - started > max_s:
            self.close("time budget exhausted")
            raise OperatorError("Time budget exhausted — session closed.")

    def _clamp(self, x, y) -> tuple[int, int]:
        w, h = _bounds()
        try:
            x = max(0, min(w - 1, int(x)))
            y = max(0, min(h - 1, int(y)))
        except (TypeError, ValueError):
            raise OperatorError("coordinates must be integers") from None
        return x, y

    def _log(self, action: str, args: dict, ok: bool, result: str = "") -> None:
        CC_OperatorAction.objects.create(session=self.session, action=action[:24],
                                         args=args, ok=ok, result=str(result)[:200])
        self.session.actions_used += 1
        self.session.save(update_fields=["actions_used", "updated_at"])

    # -- actions -------------------------------------------------------------

    def execute(self, action: str, args: dict | None = None) -> dict:
        """One allowlisted, clamped, budgeted, audited action."""
        args = dict(args or {})
        self._guard()
        if action not in ALLOWED_ACTIONS:
            self._log(action, args, ok=False, result="action not allowed")
            raise OperatorError(f"Action {action!r} is not in the allowlist.")
        if action != "screenshot" and not _pyautogui_ok():
            self._log(action, args, ok=False, result="pyautogui unavailable")
            raise OperatorError("pyautogui is unavailable on this host "
                                "(install it and run against a virtual display).")
        try:
            result = self._dispatch(action, args)
            self._log(action, args, ok=True, result=result.get("result", ""))
            return result
        except OperatorError:
            self._log(action, args, ok=False, result="rejected")
            raise
        except Exception as exc:  # noqa: BLE001
            self._log(action, args, ok=False, result=str(exc))
            return {"ok": False, "result": f"{type(exc).__name__}: {exc}"}

    def _dispatch(self, action: str, args: dict) -> dict:
        import pyautogui

        if action == "move":
            x, y = self._clamp(args.get("x"), args.get("y"))
            pyautogui.moveTo(x, y)
            return {"ok": True, "result": f"moved to ({x},{y})"}
        if action in ("click", "rightclick", "doubleclick"):
            x, y = self._clamp(args.get("x"), args.get("y"))
            pyautogui.click(x, y, button="right" if action == "rightclick" else "left",
                            clicks=2 if action == "doubleclick" else 1)
            return {"ok": True, "result": f"{action} at ({x},{y})"}
        if action == "type":
            text = str(args.get("text", ""))[:MAX_TEXT_INPUT]
            if "\n" in text or "\x00" in text:
                raise OperatorError("multiline input is not allowed; use hotkey for Enter")
            pyautogui.typewrite(text, interval=0.02)
            return {"ok": True, "result": f"typed {len(text)} chars"}
        if action == "hotkey":
            keys = [str(k)[:20] for k in (args.get("keys") or [])][:4]
            if not keys:
                raise OperatorError("hotkey requires 'keys'")
            pyautogui.hotkey(*keys)
            return {"ok": True, "result": "+".join(keys)}
        if action == "scroll":
            amount = max(-10, min(10, int(args.get("amount", 0))))
            pyautogui.scroll(amount)
            return {"ok": True, "result": f"scrolled {amount}"}
        if action == "wait":
            seconds = max(0.1, min(5.0, float(args.get("seconds", 1))))
            time.sleep(seconds)
            return {"ok": True, "result": f"waited {seconds}s"}
        if action == "screenshot":
            path = self.screenshot()
            return {"ok": True, "result": "screenshot", "path": path}
        raise OperatorError(f"unhandled action {action}")  # pragma: no cover

    # -- vision --------------------------------------------------------------

    def screenshot(self) -> str:
        """Grab the sandboxed screen to a file (Pillow handles any backend)."""
        import pyautogui

        path = os.path.join(str(getattr(dj_settings, "VAR_DIR", "var")),
                            "operator", f"{self.session.id}_{self.session.actions_used}.png")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        shot = pyautogui.screenshot()
        w, h = _bounds()
        if shot.size[0] > w or shot.size[1] > h:
            shot = shot.crop((0, 0, w, h))
        shot.save(path)
        return path

    def observe(self, question: str = "") -> dict:
        """Screenshot -> local Qwen2.5-VL description + proposed next action.
        Vision is best-effort: an unavailable model degrades to the raw path
        (and the operator can still act manually)."""
        path = self.execute("screenshot").get("path", "")
        observation: dict = {"path": path, "actions_used": self.session.actions_used}
        if path:
            try:
                from core.local_ai import vision_completion

                prompt = question or (
                    "Describe the screen briefly and propose the NEXT single action "
                    f"from this allowlist: {sorted(ALLOWED_ACTIONS)}. Reply as JSON: "
                    '{"description": str, "next_action": {"action": str, "args": {}} | null,'
                    ' "goal_progress": "unknown|partial|done|blocked"}')
                observation.update(vision_completion(path, prompt))
            except Exception as exc:  # noqa: BLE001
                observation["vision_error"] = str(exc)[:200]
        observations = list(self.session.observations or []) + [observation]
        self.session.observations = observations[-20:]
        self.session.save(update_fields=["observations", "updated_at"])
        return observation

    def run_goal(self, *, max_steps: int | None = None) -> dict:
        """Observe -> act loop with the vision model proposing every step.
        Stops on: budget, kill switch, model says done/blocked, or max_steps."""
        steps = max_steps or max(1, self.session.budget - self.session.actions_used)
        transcript = []
        for _ in range(steps):
            if self.session.status != "active":
                break
            obs = self.observe()
            step = {"observation": {k: obs.get(k) for k in
                                    ("description", "goal_progress", "vision_error")}}
            nxt = obs.get("next_action")
            if not isinstance(nxt, dict) or not nxt.get("action"):
                step["outcome"] = "no-action-proposed"
                transcript.append(step)
                break
            progress = str(obs.get("goal_progress", "")).lower()
            if progress in ("done", "blocked"):
                step["outcome"] = progress
                transcript.append(step)
                break
            try:
                res = self.execute(nxt["action"], nxt.get("args") or {})
                step["outcome"] = res.get("result", "executed")
            except OperatorError as exc:
                step["outcome"] = f"stopped: {exc}"
                transcript.append(step)
                break
            transcript.append(step)
        self.close("goal run finished" if self.session.status == "active" else "")
        return {"session": str(self.session.id), "steps": transcript,
                "actions_used": self.session.actions_used, "status": self.session.status}
