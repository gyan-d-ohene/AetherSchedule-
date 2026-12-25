"""voice_engine — Coqui TTS (XTTS v2) voice cloning with a degradation chain.

Backends, tried in order (first *usable* one wins; the pipeline always
produces a playable file):

  1. xtts   — Coqui TTS ``TTS("tts_models/multilingual/multi-dataset/xtts_v2")``
              with the profile's reference samples => cloned voice ("Gyan's
              Voice"). The speaker embedding, when the engine exposes one, is
              handed to the cc_vault schema via vault_access (never stored in
              the public schema).
  2. espeak — espeak-ng subprocess when present on the host.
  3. tone   — pure-Python WAV fallback (soft chime pattern) that keeps the
              orchestration pipeline functional offline / in CI.

All synthesis output lands under settings.CC_VOICE_DIR (docker volume
``voice_samples`` -> /app/voice_samples by default) with size caps and path
validation. Everything is auditable through CC_VoiceMessage rows.
"""
from __future__ import annotations

import logging
import math
import os
import re
import struct
import subprocess
import wave

from django.conf import settings as dj_settings

from apps.customer_close.models import CC_VoiceMessage, CC_VoiceProfile

log = logging.getLogger("aether.cc.voice")

MAX_TEXT_CHARS = 4000
MAX_OUTPUT_SECONDS = 300
_TTS_MODEL = None  # process-level XTTS cache


def _voice_dir() -> str:
    base = str(getattr(dj_settings, "CC_VOICE_DIR", "") or os.path.join("var", "cc_voice"))
    os.makedirs(base, exist_ok=True)
    return base


def engines_available() -> dict:
    """Which synthesis backends can run right now (used by the admin panel)."""
    try:
        import TTS  # noqa: F401  (coqui)
        xtts = True
    except Exception:  # noqa: BLE001 — heavy optional dep
        xtts = False
    espeak = False
    try:
        espeak = subprocess.run(["espeak-ng", "--version"], capture_output=True,
                                timeout=5).returncode == 0
    except Exception:  # noqa: BLE001
        espeak = False
    return {"xtts": xtts, "espeak": espeak, "tone": True}


# --------------------------------------------------------------------------------------
# backends
# --------------------------------------------------------------------------------------

def _load_xtts():
    global _TTS_MODEL
    if _TTS_MODEL is not None:
        return _TTS_MODEL
    try:
        from TTS.api import TTS  # type: ignore

        model = TTS("tts_models/multilingual/multi-dataset/xtts_v2")
        _TTS_MODEL = model
        return model
    except Exception as exc:  # noqa: BLE001 — package absent / weights missing
        log.info("XTTS v2 unavailable (%s); degrading", exc)
        _TTS_MODEL = False
        return None


def _synth_xtts(profile: CC_VoiceProfile, text: str, out_path: str) -> dict | None:
    model = _load_xtts()
    if model is None:
        return None
    samples = [s for s in (profile.sample_paths or []) if os.path.exists(s)]
    if not samples:
        log.info("voice profile %s has no usable samples; XTTS cloning skipped", profile.id)
        return None
    model.tts_to_file(
        text=text,
        file_path=out_path,
        speaker_wav=samples[0],
        language=profile.language or "en",
    )
    # Best-effort speaker embedding -> vault (the sanctioned biometrics home).
    try:
        embedding = None
        if hasattr(model, "speaker_manager") and model.speaker_manager is not None:
            xvec, _ = model.speaker_manager.speaker_embedding.wavs_to_segs_at_once(
                samples, None)[0:2]
            embedding = xvec.tolist() if hasattr(xvec, "tolist") else None
        if embedding:
            from apps.customer_close.services import vault_access

            vault_access.store_voice_biometrics(str(profile.id), embedding,
                                                engine="xtts", actor_id="system")
            if not profile.biometrics_in_vault:
                profile.biometrics_in_vault = True
                profile.save(update_fields=["biometrics_in_vault", "updated_at"])
    except Exception as exc:  # noqa: BLE001 — biometrics are best-effort
        log.info("voice biometrics not stored: %s", exc)
    return _probe_wav(out_path, engine="xtts")


def _synth_espeak(profile: CC_VoiceProfile, text: str, out_path: str) -> dict | None:
    try:
        subprocess.run(
            ["espeak-ng", "-v", "en", "-w", out_path, text[:MAX_TEXT_CHARS]],
            check=True, capture_output=True, timeout=120)
        return _probe_wav(out_path, engine="espeak")
    except Exception as exc:  # noqa: BLE001
        log.info("espeak-ng synthesis failed: %s", exc)
        return None


def _synth_tone(profile: CC_VoiceProfile, text: str, out_path: str) -> dict:
    """Pure-Python fallback: a calm three-tone chime whose length mirrors the
    script (approx. 150 ms per word, capped). Guarantees a valid WAV artifact
    so the pipeline's downstream stages (attach, deliver, metrics) still run."""
    words = max(1, len(re.findall(r"\S+", text)))
    seconds = min(MAX_OUTPUT_SECONDS, max(1.0, words * 0.15))
    rate = 16000
    total = int(seconds * rate)
    frames = bytearray()
    for i in range(total):
        t = i / rate
        # gentle major-chord arpeggio that repeats every 0.9s, fading at the ends
        freq = (261.63, 329.63, 392.0)[int(t / 0.3) % 3]
        envelope = min(1.0, t / 0.05, (seconds - t) / 0.05) if seconds > 0.1 else 1.0
        value = int(12000 * envelope * math.sin(2 * math.pi * freq * t))
        frames += struct.pack("<h", value)
    with wave.open(out_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(bytes(frames))
    return _probe_wav(out_path, engine="tone")


def _probe_wav(path: str, engine: str) -> dict | None:
    try:
        with wave.open(path, "rb") as wf:
            rate = wf.getframerate()
            duration = round(wf.getnframes() / float(rate or 1), 2)
        return {"engine": engine, "sample_rate": rate, "duration_seconds": duration,
                "file_path": path, "size": os.path.getsize(path)}
    except Exception as exc:  # noqa: BLE001
        log.error("produced audio is not a valid WAV: %s", exc)
        return None


# --------------------------------------------------------------------------------------
# public surface
# --------------------------------------------------------------------------------------

def create_profile(name: str, *, sample_paths: list[str] | None = None,
                   language: str = "en", notes: str = "") -> CC_VoiceProfile:
    """Register a voice identity. With reference samples + XTTS available the
    profile becomes a clone; otherwise it stays pending and synthesis degrades."""
    name = (name or "").strip()[:120]
    if not name:
        from core.api import ApiError

        raise ApiError(400, "voice_profile_name_required", "Field 'name' is required.")
    profile, created = CC_VoiceProfile.objects.get_or_create(
        name=name,
        defaults={"language": language[:8], "notes": notes[:300]},
    )
    samples = []
    base = _voice_dir()
    for raw in (sample_paths or [])[:5]:
        candidate = raw if os.path.isabs(raw) else os.path.join(base, os.path.basename(raw))
        if os.path.exists(candidate) and os.path.getsize(candidate) <= 20 * 1024 * 1024:
            samples.append(candidate)
    if samples:
        profile.sample_paths = samples
        profile.engine = "xtts"
        profile.status = "ready" if _load_xtts() else "pending_samples"
        profile.save(update_fields=["sample_paths", "engine", "status", "updated_at"])
    return profile


def synthesize(message: CC_VoiceMessage) -> CC_VoiceMessage:
    """Produce the audio for one queued CC_VoiceMessage. Tries xtts -> espeak
    -> tone; always writes a file or records a precise failure."""
    profile = message.profile
    text = (message.text or "").strip()[:MAX_TEXT_CHARS]
    message.status = "queued"
    message.error = ""
    try:
        out_path = os.path.join(_voice_dir(), f"{message.id}.wav")
        result = None
        chain = []
        if profile.engine == "xtts":
            chain = [_synth_xtts, _synth_espeak, _synth_tone]
        elif profile.engine == "espeak":
            chain = [_synth_espeak, _synth_tone]
        else:
            chain = [_synth_tone]
        for backend in chain:
            result = backend(profile, text, out_path)
            if result:
                break
        if not result:
            raise RuntimeError("all synthesis backends failed")
        message.file_path = result["file_path"][:400]
        message.duration_seconds = result["duration_seconds"]
        message.engine_used = result["engine"]
        message.sample_rate = result["sample_rate"]
        message.status = "done"
        if result["engine"] != profile.engine:
            log.info("voice degraded: profile %s wanted %s, used %s",
                     profile.id, profile.engine, result["engine"])
    except Exception as exc:  # noqa: BLE001
        message.status = "failed"
        message.error = f"{type(exc).__name__}: {exc}"[:1000]
        log.warning("voice synthesis failed for %s: %s", message.id, exc)
    message.save()
    return message


def synthesize_text(profile_or_name: str, text: str) -> CC_VoiceMessage:
    """Convenience one-shot: profile name -> queued message -> synthesized."""
    from core.api import ApiError

    try:
        profile = (CC_VoiceProfile.objects.filter(name=profile_or_name).first()
                   or CC_VoiceProfile.objects.filter(name__iexact=profile_or_name).first())
    except Exception:  # noqa: BLE001
        profile = None
    if profile is None:
        raise ApiError(404, "voice_profile_missing",
                       f"Voice profile {profile_or_name!r} does not exist — create it first.")
    if not (text or "").strip():
        raise ApiError(400, "empty_text", "Field 'text' is required.")
    msg = CC_VoiceMessage.objects.create(profile=profile, text=text[:MAX_TEXT_CHARS])
    return synthesize(msg)
