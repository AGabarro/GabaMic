"""Speech-to-text engine using faster-whisper."""

import logging
import os

import numpy as np
from faster_whisper import WhisperModel
from faster_whisper.vad import VadOptions

os.environ.setdefault("HF_HUB_VERBOSITY", "error")

log = logging.getLogger(__name__)


class Transcriber:
    """Wraps faster-whisper for local, offline transcription.

    The model is loaded once at instantiation to eliminate cold-start latency
    on the first dictation. Expect 2-4 seconds at startup on CPU.
    """

    def __init__(
        self,
        model_size: str = "base",
        device: str = "cpu",
        compute_type: str = "int8",
        language: str | None = None,
        candidate_languages: list[str] | None = None,
    ) -> None:
        self.language = language  # None = auto-detect; "en" or "es" = forced
        # When auto-detecting, restrict the choice to these languages
        # (e.g. ["en", "es"]).  Whisper's open-ended detection picks among
        # ~100 languages and often mislabels short Spanish clips
        # (pt / gl / ca / en …), so we pick the best-scoring candidate.
        self.candidate_languages = candidate_languages or None
        self.model = WhisperModel(
            model_size,
            device=device,
            compute_type=compute_type,
            cpu_threads=os.cpu_count() or 4,
        )

    def transcribe(self, audio: np.ndarray) -> str:
        """Transcribe a 1-D float32 numpy audio array to text.

        Args:
            audio: 1-D float32 array at 16 kHz, values in [-1.0, 1.0].

        Returns:
            Transcribed text with the first letter capitalised, or "" if
            the audio is empty or no speech was detected.
        """
        if len(audio) == 0:
            return ""

        segments, _info = self.model.transcribe(
            audio,
            language=self._resolve_language(audio),
            beam_size=2,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 300},
            condition_on_previous_text=False,
            no_speech_threshold=0.6,
            compression_ratio_threshold=2.4,
        )

        text = "".join(seg.text for seg in segments).strip()

        if not text:
            return ""

        return text[0].upper() + text[1:]

    def _resolve_language(self, audio: np.ndarray) -> str | None:
        """Forced language, else the most likely of ``candidate_languages``."""
        if self.language is not None or not self.candidate_languages:
            return self.language
        try:
            _lang, _p, all_probs = self.model.detect_language(
                audio, vad_filter=True,
                vad_parameters=VadOptions(min_silence_duration_ms=300),
            )
        except Exception:
            # e.g. VAD found no speech at all: let transcribe() handle it
            log.debug("Language detection failed", exc_info=True)
            return None
        probs = dict(all_probs)
        best = max(self.candidate_languages, key=lambda c: probs.get(c, 0.0))
        log.info(
            "Language: %s (%s)", best,
            ", ".join(f"{c}={probs.get(c, 0.0):.2f}" for c in self.candidate_languages),
        )
        return best
