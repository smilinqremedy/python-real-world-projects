"""
Multilingual Translation Engine with language detection, paragraph preservation,
input length validation, optional Hugging Face Transformers backend, and
an offline bilingual lexicon/phrase fallback engine for deterministic local execution.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

MAX_INPUT_CHARS = 5000

SUPPORTED_LANGUAGES: Dict[str, str] = {
    "en": "English",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
    "pt": "Portuguese",
    "it": "Italian",
}

ACCURACY_DISCLAIMER = (
    "Machine translation is an assistive approximation and is not guaranteed to be "
    "perfectly accurate. Idioms, cultural nuances, domain jargon, and low-resource "
    "expressions may require human review."
)

# High-signal function words & diacritic patterns for lightweight language detection
_LANG_MARKERS: Dict[str, Tuple[set, str]] = {
    "en": ({"the", "and", "is", "are", "to", "of", "in", "for", "with", "hello", "good", "morning", "thank", "you", "this", "that"}, r""),
    "es": ({"el", "la", "los", "las", "y", "es", "de", "en", "para", "con", "hola", "buenos", "gracias", "por", "que", "una", "un"}, r"[ñáéíóúü¿¡]"),
    "fr": ({"le", "la", "les", "et", "est", "de", "en", "pour", "avec", "bonjour", "merci", "dans", "une", "un", "nous", "vous"}, r"[àâçéèêëîïôùûüÿœæ]"),
    "de": ({"der", "die", "das", "und", "ist", "zu", "in", "für", "mit", "hallo", "danke", "guten", "ein", "eine", "wir", "sie"}, r"[äöüß]"),
    "pt": ({"o", "a", "os", "as", "e", "é", "de", "em", "para", "com", "olá", "obrigado", "bom", "dia", "não", "uma", "um"}, r"[ãõáàâêéíóôúç]"),
    "it": ({"il", "lo", "la", "i", "gli", "le", "e", "è", "di", "in", "per", "con", "ciao", "grazie", "buongiorno", "una", "un"}, r"[àèéìíîòóùú]"),
}

# Offline multi-language vocabulary & phrase table keyed by canonical English concepts
_CONCEPT_LEXICON: List[Dict[str, str]] = [
    {"en": "good morning", "es": "buenos días", "fr": "bonjour", "de": "guten morgen", "pt": "bom dia", "it": "buongiorno"},
    {"en": "good evening", "es": "buenas noches", "fr": "bonsoir", "de": "guten abend", "pt": "boa noite", "it": "buonasera"},
    {"en": "thank you", "es": "gracias", "fr": "merci", "de": "danke", "pt": "obrigado", "it": "grazie"},
    {"en": "please", "es": "por favor", "fr": "s'il vous plaît", "de": "bitte", "pt": "por favor", "it": "per favore"},
    {"en": "how are you", "es": "cómo estás", "fr": "comment allez-vous", "de": "wie geht es ihnen", "pt": "como você está", "it": "come stai"},
    {"en": "hello", "es": "hola", "fr": "bonjour", "de": "hallo", "pt": "olá", "it": "ciao"},
    {"en": "world", "es": "mundo", "fr": "monde", "de": "welt", "pt": "mundo", "it": "mondo"},
    {"en": "welcome", "es": "bienvenido", "fr": "bienvenue", "de": "willkommen", "pt": "bem-vindo", "it": "benvenuto"},
    {"en": "today", "es": "hoy", "fr": "aujourd'hui", "de": "heute", "pt": "hoje", "it": "oggi"},
    {"en": "tomorrow", "es": "mañana", "fr": "demain", "de": "morgen", "pt": "amanhã", "it": "domani"},
    {"en": "water", "es": "agua", "fr": "eau", "de": "wasser", "pt": "água", "it": "acqua"},
    {"en": "food", "es": "comida", "fr": "nourriture", "de": "essen", "pt": "comida", "it": "cibo"},
    {"en": "friend", "es": "amigo", "fr": "ami", "de": "freund", "pt": "amigo", "it": "amico"},
    {"en": "house", "es": "casa", "fr": "maison", "de": "haus", "pt": "casa", "it": "casa"},
    {"en": "book", "es": "libro", "fr": "livre", "de": "buch", "pt": "livro", "it": "libro"},
    {"en": "language", "es": "idioma", "fr": "langue", "de": "sprache", "pt": "idioma", "it": "lingua"},
    {"en": "translation", "es": "traducción", "fr": "traduction", "de": "übersetzung", "pt": "tradução", "it": "traduzione"},
    {"en": "assistant", "es": "asistente", "fr": "assistant", "de": "assistent", "pt": "assistente", "it": "assistente"},
    {"en": "system", "es": "sistema", "fr": "système", "de": "system", "pt": "sistema", "it": "sistema"},
    {"en": "document", "es": "documento", "fr": "document", "de": "dokument", "pt": "documento", "it": "documento"},
    {"en": "message", "es": "mensaje", "fr": "message", "de": "nachricht", "pt": "mensagem", "it": "messaggio"},
    {"en": "meeting", "es": "reunión", "fr": "réunion", "de": "treffen", "pt": "reunião", "it": "riunione"},
    {"en": "the", "es": "el", "fr": "le", "de": "der", "pt": "o", "it": "il"},
    {"en": "and", "es": "y", "fr": "et", "de": "und", "pt": "e", "it": "e"},
    {"en": "is", "es": "es", "fr": "est", "de": "ist", "pt": "é", "it": "è"},
    {"en": "in", "es": "en", "fr": "dans", "de": "in", "pt": "em", "it": "in"},
    {"en": "for", "es": "para", "fr": "pour", "de": "für", "pt": "para", "it": "per"},
    {"en": "with", "es": "con", "fr": "avec", "de": "mit", "pt": "com", "it": "con"},
    {"en": "this", "es": "esto", "fr": "ceci", "de": "dies", "pt": "isto", "it": "questo"},
    {"en": "important", "es": "importante", "fr": "important", "de": "wichtig", "pt": "importante", "it": "importante"},
    {"en": "information", "es": "información", "fr": "information", "de": "information", "pt": "informação", "it": "informazione"},
    {"en": "we", "es": "nosotros", "fr": "nous", "de": "wir", "pt": "nós", "it": "noi"},
    {"en": "need", "es": "necesitamos", "fr": "avons besoin", "de": "brauchen", "pt": "precisamos", "it": "abbiamo bisogno"},
    {"en": "help", "es": "ayuda", "fr": "aide", "de": "hilfe", "pt": "ajuda", "it": "aiuto"},
]


class TranslationError(ValueError):
    """Raised when input text or language selection is invalid."""


@dataclass
class TranslationResult:
    source_language: str
    target_language: str
    detected_language: str
    detection_confidence: float
    original_text: str
    translated_text: str
    paragraph_count: int
    backend_used: str
    disclaimer: str = ACCURACY_DISCLAIMER


class TranslationEngine:
    """
    Multilingual translator supporting paragraph-preserving inference, language detection,
    and optional Hugging Face MarianMT/M2M100 models when `ENABLE_HF_TRANSLATION=1`.
    """

    def __init__(self, max_chars: int = MAX_INPUT_CHARS, enable_hf: Optional[bool] = None):
        self.max_chars = max_chars
        if enable_hf is None:
            self.enable_hf = os.getenv("ENABLE_HF_TRANSLATION", "0") == "1"
        else:
            self.enable_hf = enable_hf
        self._hf_pipelines: Dict[Tuple[str, str], Any] = {}

    def validate_input(self, text: str, source_lang: str, target_lang: str) -> Tuple[str, str, str]:
        if text is None or not str(text).strip():
            raise TranslationError("Input text cannot be empty.")
        if len(text) > self.max_chars:
            raise TranslationError(
                f"Input text exceeds maximum allowed length of {self.max_chars} characters (got {len(text)})."
            )
        src = source_lang.strip().lower()
        tgt = target_lang.strip().lower()
        if src != "auto" and src not in SUPPORTED_LANGUAGES:
            raise TranslationError(f"Unsupported source language '{source_lang}'. Supported: {sorted(SUPPORTED_LANGUAGES)}")
        if tgt not in SUPPORTED_LANGUAGES:
            raise TranslationError(f"Unsupported target language '{target_lang}'. Supported: {sorted(SUPPORTED_LANGUAGES)}")
        return text, src, tgt

    def detect_language(self, text: str) -> Tuple[str, float]:
        """Detect language among supported languages using marker tokens & character diacritics."""
        tokens = re.findall(r"[a-zA-ZÀ-ÿ]+", text.lower())
        if not tokens:
            return "en", 0.35

        scores: Dict[str, float] = {lang: 0.0 for lang in SUPPORTED_LANGUAGES}
        for lang, (markers, diacritic_re) in _LANG_MARKERS.items():
            hits = sum(1 for t in tokens if t in markers)
            scores[lang] += hits * 2.0
            if diacritic_re:
                char_hits = len(re.findall(diacritic_re, text.lower()))
                scores[lang] += char_hits * 1.5
            # Check lexicon overlap
            lex_words = {entry[lang] for entry in _CONCEPT_LEXICON}
            scores[lang] += sum(1.0 for t in tokens if t in lex_words)

        best_lang = max(scores, key=lambda k: scores[k])
        total_score = sum(scores.values())
        if total_score <= 0:
            return "en", 0.35
        confidence = round(min(0.99, max(0.35, scores[best_lang] / total_score)), 2)
        return best_lang, confidence

    def _try_hf_translate_paragraph(self, paragraph: str, src: str, tgt: str) -> Optional[str]:
        if not self.enable_hf:
            return None
        try:
            from transformers import pipeline  # type: ignore

            key = (src, tgt)
            if key not in self._hf_pipelines:
                model_name = f"Helsinki-NLP/opus-mt-{src}-{tgt}"
                self._hf_pipelines[key] = pipeline("translation", model=model_name)
            res = self._hf_pipelines[key](paragraph, max_length=512)
            return res[0]["translation_text"]
        except Exception:
            return None

    def _translate_paragraph_lexicon(self, paragraph: str, src: str, tgt: str) -> str:
        """
        Translate a single paragraph using phrase-first lexicon matching while preserving
        punctuation, numbers, inline whitespace, and capitalization.
        """
        if src == tgt:
            return paragraph

        # Build phrase mapping sorted longest-first so multi-word idioms/phrases match first
        phrase_pairs = sorted(
            [(entry[src], entry[tgt]) for entry in _CONCEPT_LEXICON if entry.get(src) and entry.get(tgt)],
            key=lambda pair: len(pair[0]),
            reverse=True,
        )

        # Protect matched phrases case-insensitively using token boundaries
        working = paragraph
        for src_phrase, tgt_phrase in phrase_pairs:
            pattern = re.compile(rf"(?<!\w){re.escape(src_phrase)}(?!\w)", flags=re.IGNORECASE)

            def _replace(match: re.Match) -> str:
                matched = match.group(0)
                if matched.isupper():
                    return tgt_phrase.upper()
                if matched[0].isupper():
                    return tgt_phrase[0].upper() + tgt_phrase[1:]
                return tgt_phrase

            working = pattern.sub(_replace, working)

        return working

    def translate(
        self,
        text: str,
        source_lang: str = "auto",
        target_lang: str = "es",
    ) -> TranslationResult:
        """Translate text while preserving paragraph boundaries (`\\n\\n` / line structure)."""
        clean_text, src, tgt = self.validate_input(text, source_lang, target_lang)

        if src == "auto":
            detected, confidence = self.detect_language(clean_text)
        else:
            detected, confidence = src, 1.0

        # Split on double newlines (paragraph boundaries) while preserving empty lines
        paragraphs = re.split(r"(\n\s*\n)", clean_text)
        translated_parts: List[str] = []
        backend = "offline-lexicon-phrase"
        non_empty_paras = 0

        for part in paragraphs:
            if not part or re.fullmatch(r"\n\s*\n", part):
                translated_parts.append(part)
                continue
            non_empty_paras += 1
            hf_out = self._try_hf_translate_paragraph(part, detected, tgt)
            if hf_out is not None:
                backend = f"huggingface-opus-mt-{detected}-{tgt}"
                translated_parts.append(hf_out)
            else:
                translated_parts.append(self._translate_paragraph_lexicon(part, detected, tgt))

        return TranslationResult(
            source_language=src,
            target_language=tgt,
            detected_language=detected,
            detection_confidence=confidence,
            original_text=clean_text,
            translated_text="".join(translated_parts),
            paragraph_count=max(1, non_empty_paras),
            backend_used=backend,
        )
