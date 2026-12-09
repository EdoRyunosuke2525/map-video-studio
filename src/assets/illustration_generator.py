"""Editorial diagram & AI illustration generation with Wikimedia and SVG fallback."""

from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import shutil
import time
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from typing import Any

import requests
from PIL import Image

from src.assets.image_fetcher import search_wikimedia_commons
from src.assets.text_layout import fit_text_estimated

JST = timezone(timedelta(hours=9))
PT_TIMEZONE = timezone(timedelta(hours=-8))

DEFAULT_FLASH_IMAGE_MODELS = [
    "gemini-2.5-flash-image",
    "gemini-2.0-flash-exp-image-generation",
]
DEFAULT_IMAGEN_MODELS = ["imagen-3.0-generate-002"]

DEFAULT_STYLE_PREFIX = (
    "Editorial Japanese documentary book diagram illustration on warm matte off-white paper (#F5F3EE), "
    "clean fine dark charcoal ink line art (#16202C), muted slate blue and terracotta accents, "
    "clear visual hierarchy, high legibility, 16:9 widescreen composition, "
    "strictly NO text, NO letters, NO numbers, NO watermarks, NO neon glow"
)


class IllustrationAuthError(RuntimeError):
    """Raised when Gemini/Imagen API key is missing or rejected."""


class IllustrationQuotaError(RuntimeError):
    """Raised when free-tier RPM/RPD quota is reached."""


class IllustrationBackendError(RuntimeError):
    """Raised when an illustration backend fails unexpectedly."""


def _current_pt_date() -> str:
    return datetime.now(PT_TIMEZONE).strftime("%Y-%m-%d")


def _xml_escape(text: str) -> str:
    return html.escape(text or "", quote=True)


def _verify_and_save_png(raw_bytes: bytes, output_path: Path) -> None:
    if not raw_bytes or len(raw_bytes) < 64:
        raise IllustrationBackendError("Generated image payload is empty or too small.")
    with Image.open(BytesIO(raw_bytes)) as img:
        img.verify()
    with Image.open(BytesIO(raw_bytes)) as img:
        rgb = img.convert("RGBA") if img.mode in {"RGBA", "LA", "P"} else img.convert("RGB")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        rgb.save(output_path, format="PNG")


class GeminiImageClient:
    """Free-tier aware Gemini Flash Image / Imagen REST client with disk caching."""

    def __init__(
        self,
        *,
        api_key_env: str = "GEMINI_API_KEY",
        fallback_api_key_env: str = "GOOGLE_API_KEY",
        flash_models: list[str] | None = None,
        imagen_models: list[str] | None = None,
        aspect_ratio: str = "16:9",
        max_rpd_per_model: int = 10,
        min_request_interval_sec: float = 12.0,
        timeout_sec: int = 90,
        cache_dir: Path | str = Path("runs/.illustration_cache"),
        enable_cache: bool = True,
        endpoint_base: str = "https://generativelanguage.googleapis.com/v1beta/models",
    ) -> None:
        self.api_key_env = api_key_env
        self.fallback_api_key_env = fallback_api_key_env
        self.flash_models = list(flash_models) if flash_models else list(DEFAULT_FLASH_IMAGE_MODELS)
        self.imagen_models = list(imagen_models) if imagen_models else list(DEFAULT_IMAGEN_MODELS)
        self.aspect_ratio = aspect_ratio
        self.max_rpd_per_model = int(max_rpd_per_model)
        self.min_request_interval_sec = float(min_request_interval_sec)
        self.timeout_sec = int(timeout_sec)
        self.cache_root = Path(cache_dir)
        self.image_cache_dir = self.cache_root / "images"
        self.quota_state_path = self.cache_root / "gemini_image_quota_state.json"
        self.enable_cache = bool(enable_cache)
        self.endpoint_base = endpoint_base.rstrip("/")
        self._last_request_monotonic: float = 0.0
        self._exhausted_models_session: set[str] = set()

    def _resolve_api_key(self) -> str:
        key = os.environ.get(self.api_key_env, "").strip()
        if not key and self.fallback_api_key_env:
            key = os.environ.get(self.fallback_api_key_env, "").strip()
        if not key:
            raise IllustrationAuthError(
                f"Gemini API key is not set in '{self.api_key_env}' or '{self.fallback_api_key_env}'."
            )
        return key

    def _cache_paths(self, backend: str, models: list[str], full_prompt: str) -> tuple[Path, Path]:
        payload = json.dumps(
            {
                "backend": backend,
                "models": models,
                "aspect_ratio": self.aspect_ratio,
                "prompt": full_prompt,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        key = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]
        return (
            self.image_cache_dir / f"{key}.png",
            self.image_cache_dir / f"{key}.json",
        )

    def _load_quota_state(self) -> dict[str, Any]:
        today = _current_pt_date()
        if self.quota_state_path.exists():
            try:
                data = json.loads(self.quota_state_path.read_text(encoding="utf-8"))
                if data.get("pt_date") == today and isinstance(data.get("counts"), dict):
                    return data
            except (json.JSONDecodeError, OSError):
                pass
        return {"pt_date": today, "counts": {}}

    def _save_quota_state(self, state: dict[str, Any]) -> None:
        self.quota_state_path.parent.mkdir(parents=True, exist_ok=True)
        self.quota_state_path.write_text(
            json.dumps(state, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _increment_quota(self, model: str) -> int:
        state = self._load_quota_state()
        counts = state.setdefault("counts", {})
        counts[model] = int(counts.get(model, 0)) + 1
        self._save_quota_state(state)
        return counts[model]

    def _pace_request(self) -> None:
        if self.min_request_interval_sec <= 0 or self._last_request_monotonic <= 0:
            return
        elapsed = time.monotonic() - self._last_request_monotonic
        wait = self.min_request_interval_sec - elapsed
        if wait > 0:
            time.sleep(wait)

    def _available_models(self, models: list[str]) -> list[str]:
        counts = self._load_quota_state().get("counts", {})
        return [
            m
            for m in models
            if m not in self._exhausted_models_session
            and int(counts.get(m, 0)) < self.max_rpd_per_model
        ]

    def _check_cache(self, cache_img: Path, cache_meta: Path, output_path: Path) -> dict[str, Any] | None:
        if not self.enable_cache or not cache_img.exists() or cache_img.stat().st_size <= 64:
            return None
        output_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(cache_img, output_path)
        model_used = "cached"
        if cache_meta.exists():
            try:
                meta = json.loads(cache_meta.read_text(encoding="utf-8"))
                model_used = str(meta.get("model") or "cached")
            except (json.JSONDecodeError, OSError):
                pass
        return {"model": model_used, "cache_hit": True}

    def _write_cache(self, cache_img: Path, cache_meta: Path, output_path: Path, model: str) -> None:
        if not self.enable_cache:
            return
        self.image_cache_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(output_path, cache_img)
        cache_meta.write_text(
            json.dumps({"model": model, "cached_at": datetime.now(JST).isoformat()}, indent=2),
            encoding="utf-8",
        )

    def generate_via_gemini_flash(self, full_prompt: str, output_path: Path) -> dict[str, Any]:
        cache_img, cache_meta = self._cache_paths("gemini_flash_image", self.flash_models, full_prompt)
        cached = self._check_cache(cache_img, cache_meta, output_path)
        if cached is not None:
            return cached

        api_key = self._resolve_api_key()
        candidates = self._available_models(self.flash_models)
        if not candidates:
            raise IllustrationQuotaError(
                f"Gemini Flash Image daily quota ({self.max_rpd_per_model} RPD/model) reached."
            )

        body = {
            "contents": [{"parts": [{"text": full_prompt}]}],
            "generationConfig": {"responseModalities": ["IMAGE", "TEXT"]},
        }
        last_err = ""
        for model in candidates:
            self._pace_request()
            url = f"{self.endpoint_base}/{model}:generateContent"
            self._last_request_monotonic = time.monotonic()
            try:
                resp = requests.post(url, params={"key": api_key}, json=body, timeout=self.timeout_sec)
            except requests.RequestException as exc:
                last_err = f"Network error calling {model}: {exc}"
                continue

            if resp.status_code in (401, 403):
                raise IllustrationAuthError(f"HTTP {resp.status_code}: {resp.text[:200]}")
            if resp.status_code in (429, 503):
                self._exhausted_models_session.add(model)
                self._increment_quota(model)
                last_err = f"Quota/rate limit on {model} (HTTP {resp.status_code})"
                continue
            if resp.status_code >= 400:
                last_err = f"Model {model} returned HTTP {resp.status_code}: {resp.text[:200]}"
                continue

            try:
                payload = resp.json()
                parts = payload["candidates"][0]["content"]["parts"]
                inline = next(
                    p["inlineData"]
                    for p in parts
                    if "inlineData" in p and p["inlineData"].get("data")
                )
                img_bytes = base64.b64decode(inline["data"])
                _verify_and_save_png(img_bytes, output_path)
            except (KeyError, IndexError, StopIteration, ValueError, TypeError, OSError, IllustrationBackendError) as exc:
                last_err = f"Invalid image payload from {model}: {exc}"
                continue

            self._increment_quota(model)
            self._write_cache(cache_img, cache_meta, output_path, model)
            return {"model": model, "cache_hit": False}

        if len(self._exhausted_models_session) >= len(candidates):
            raise IllustrationQuotaError(last_err or "Gemini Flash Image quota reached.")
        raise IllustrationBackendError(last_err or "Gemini Flash Image generation failed.")

    def generate_via_imagen(self, full_prompt: str, output_path: Path) -> dict[str, Any]:
        cache_img, cache_meta = self._cache_paths("gemini_imagen", self.imagen_models, full_prompt)
        cached = self._check_cache(cache_img, cache_meta, output_path)
        if cached is not None:
            return cached

        api_key = self._resolve_api_key()
        candidates = self._available_models(self.imagen_models)
        if not candidates:
            raise IllustrationQuotaError(
                f"Imagen daily quota ({self.max_rpd_per_model} RPD/model) reached."
            )

        body = {
            "instances": [{"prompt": full_prompt}],
            "parameters": {
                "sampleCount": 1,
                "aspectRatio": self.aspect_ratio,
            },
        }
        last_err = ""
        for model in candidates:
            self._pace_request()
            url = f"{self.endpoint_base}/{model}:predict"
            self._last_request_monotonic = time.monotonic()
            try:
                resp = requests.post(url, params={"key": api_key}, json=body, timeout=self.timeout_sec)
            except requests.RequestException as exc:
                last_err = f"Network error calling {model}: {exc}"
                continue

            if resp.status_code in (401, 403):
                raise IllustrationAuthError(f"HTTP {resp.status_code}: {resp.text[:200]}")
            if resp.status_code in (429, 503):
                self._exhausted_models_session.add(model)
                self._increment_quota(model)
                last_err = f"Quota/rate limit on {model} (HTTP {resp.status_code})"
                continue
            if resp.status_code >= 400:
                last_err = f"Model {model} returned HTTP {resp.status_code}: {resp.text[:200]}"
                continue

            try:
                payload = resp.json()
                pred = payload["predictions"][0]
                b64_data = pred.get("bytesBase64Encoded") or pred.get("image", {}).get("bytesBase64Encoded")
                if not b64_data:
                    raise ValueError("Missing bytesBase64Encoded")
                img_bytes = base64.b64decode(b64_data)
                _verify_and_save_png(img_bytes, output_path)
            except (KeyError, IndexError, ValueError, TypeError, OSError, IllustrationBackendError) as exc:
                last_err = f"Invalid Imagen payload from {model}: {exc}"
                continue

            self._increment_quota(model)
            self._write_cache(cache_img, cache_meta, output_path, model)
            return {"model": model, "cache_hit": False}

        if len(self._exhausted_models_session) >= len(candidates):
            raise IllustrationQuotaError(last_err or "Imagen quota reached.")
        raise IllustrationBackendError(last_err or "Imagen generation failed.")


def create_editorial_svg_diagram(
    output_path: Path,
    *,
    title: str,
    caption: str,
    style: str = "editorial_diagram",
    callouts: list[dict[str, Any]] | None = None,
    prompt: str = "",
) -> dict[str, Any]:
    """Generate a clean, calm book-style SVG schematic diagram as offline/quota fallback."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    title_fit = fit_text_estimated(
        str(title or caption or "構造図解"), max_width_px=1380, max_lines=1, max_size=36, min_size=26
    )
    safe_title = _xml_escape(title_fit.lines[0] if title_fit.lines else "構造図解")
    title_size = title_fit.size
    nodes = [
        {
            "label": str(c.get("label") or ""),
            "detail": str(c.get("detail") or ""),
            "highlight": bool(c.get("highlight", False)),
        }
        for c in (callouts or [])[:3]
        if (c.get("label") or c.get("detail"))
    ]
    if not nodes:
        nodes = [
            {"label": "自然条件", "detail": "地形・河川・気候の制約", "highlight": False},
            {"label": "構造転換", "detail": "インフラ・制度の整備", "highlight": True},
            {"label": "都市集積", "detail": "土地利用と人口定着", "highlight": False},
        ]

    style_norm = style if style in {"cross_section", "mechanism_map", "historical_scene", "editorial_diagram"} else "editorial_diagram"

    if style_norm == "cross_section":
        visual_svg = """
  <!-- Layered topographic cross-section strata (pure visual illustration, callouts rendered by Remotion) -->
  <line x1="120" y1="245" x2="1480" y2="245" stroke="#2B5F8F" stroke-width="3.5" stroke-dasharray="12 8"/>
  <text x="1470" y="226" text-anchor="end" fill="#2B5F8F" font-size="26" font-weight="900">基準標高・海面ライン</text>
  <path d="M 120 220 Q 420 205 630 435 T 1050 560 L 1480 510 L 1480 760 L 120 760 Z" fill="#DFD8CB" stroke="#16202C" stroke-width="3.5"/>
  <path d="M 120 360 Q 460 355 675 540 T 1080 630 L 1480 600 L 1480 760 L 120 760 Z" fill="#C9BEAA" stroke="#475569" stroke-width="2"/>
  <path d="M 120 530 Q 520 550 780 665 L 1480 680 L 1480 760 L 120 760 Z" fill="#A59B88"/>
  <path d="M 850 558 Q 955 598 1065 562 L 1065 592 Q 955 628 850 584 Z" fill="#4F9EC4" opacity="0.9"/>
  <circle cx="960" cy="542" r="13" fill="#C83E37" stroke="#FCFBF8" stroke-width="3.5"/>
  <line x1="250" y1="185" x2="545" y2="345" stroke="#C85A28" stroke-width="5.5" marker-end="url(#arrowTerracotta)"/>
"""
        card_boxes = []
    elif style_norm == "historical_scene":
        visual_svg = """
  <!-- Editorial archival comparison / historical progression frame -->
  <rect x="130" y="195" width="590" height="540" rx="14" fill="#FCFBF8" stroke="#CBD2D9" stroke-width="3"/>
  <rect x="880" y="195" width="590" height="540" rx="14" fill="#FCFBF8" stroke="#C83E37" stroke-width="3.5"/>
  <line x1="742" y1="465" x2="858" y2="465" stroke="#C85A28" stroke-width="7" marker-end="url(#arrowTerracotta)"/>
  <circle cx="425" cy="445" r="128" fill="#E8E2D5" stroke="#475569" stroke-width="3"/>
  <path d="M 325 480 Q 425 385 525 480" fill="none" stroke="#2B5F8F" stroke-width="6.5"/>
  <rect x="1030" y="345" width="290" height="215" rx="12" fill="#EAE6DC" stroke="#16202C" stroke-width="3"/>
  <line x1="1065" y1="500" x2="1285" y2="395" stroke="#C83E37" stroke-width="6"/>
  <circle cx="1285" cy="395" r="13" fill="#C83E37"/>
"""
        card_boxes = []
    else:
        visual_svg = """
  <!-- Clean 3-stage structural flow diagram -->
  <line x1="220" y1="470" x2="1380" y2="470" stroke="#CBD2D9" stroke-width="4"/>
  <line x1="485" y1="470" x2="585" y2="470" stroke="#2B5F8F" stroke-width="5.5" marker-end="url(#arrowBlue)"/>
  <line x1="1005" y1="470" x2="1105" y2="470" stroke="#C85A28" stroke-width="5.5" marker-end="url(#arrowTerracotta)"/>
"""
        card_boxes = []
        xs = [140, 610, 1080]
        for i, node in enumerate(nodes[:3]):
            bx = xs[i]
            is_hi = node["highlight"]
            stroke = "#C83E37" if is_hi else "#CBD2D9"
            stroke_w = "3.5" if is_hi else "2"
            bar_fill = "#C83E37" if is_hi else "#2B5F8F"
            # 380px card with 28px inner padding on both sides -> 324px usable text column.
            label_fit = fit_text_estimated(node["label"], max_width_px=324, max_lines=2, max_size=34, min_size=24)
            detail_fit = fit_text_estimated(node["detail"], max_width_px=324, max_lines=3, max_size=24, min_size=19)
            parts = [
                f'  <rect x="{bx}" y="310" width="380" height="320" rx="14" fill="#FCFBF8" stroke="{stroke}" stroke-width="{stroke_w}"/>',
                f'  <rect x="{bx}" y="310" width="380" height="12" rx="4" fill="{bar_fill}"/>',
            ]
            ty = 380 + label_fit.size
            for ln in label_fit.lines:
                parts.append(
                    f'  <text x="{bx + 28}" y="{ty}" fill="#16202C" font-size="{label_fit.size}" font-weight="900">{_xml_escape(ln)}</text>'
                )
                ty += round(label_fit.size * 1.25)
            ty += 18
            for ln in detail_fit.lines:
                parts.append(
                    f'  <text x="{bx + 28}" y="{ty}" fill="#475569" font-size="{detail_fit.size}" font-weight="500">{_xml_escape(ln)}</text>'
                )
                ty += round(detail_fit.size * 1.4)
            card_boxes.append(chr(10).join(parts))

    svg_text = f"""<svg xmlns="http://www.w3.org/2000/svg" width="1600" height="900" viewBox="0 0 1600 900">
  <defs>
    <marker id="arrowBlue" markerWidth="10" markerHeight="10" refX="8" refY="3" orient="auto">
      <path d="M0,0 L0,6 L9,3 z" fill="#2B5F8F"/>
    </marker>
    <marker id="arrowTerracotta" markerWidth="10" markerHeight="10" refX="8" refY="3" orient="auto">
      <path d="M0,0 L0,6 L9,3 z" fill="#C85A28"/>
    </marker>
    <style>
      text {{ font-family: 'Noto Sans JP', 'Noto Sans CJK JP', 'BIZ UDPGothic', 'Yu Gothic UI', sans-serif; }}
    </style>
  </defs>
  <rect width="1600" height="900" fill="#F5F3EE"/>
  <rect x="40" y="40" width="1520" height="820" rx="16" fill="#F5F3EE" stroke="#CBD2D9" stroke-width="2"/>
  <rect x="88" y="84" width="10" height="54" rx="4" fill="#E5B324"/>
  <text x="116" y="124" fill="#16202C" font-size="{title_size}" font-weight="900">{safe_title}</text>
{visual_svg}
{chr(10).join(card_boxes)}
</svg>
"""
    output_path.write_text(svg_text, encoding="utf-8")

    return {
        "source_platform": "Local Editorial Diagram",
        "title": title or caption or "構造図解",
        "page_url": "",
        "download_url": "",
        "author": "map-video-studio",
        "year": "",
        "license": "Generated local schematic illustration",
        "attribution_text": "模式図: ローカル図解生成",
        "retrieved_at": datetime.now(JST).strftime("%Y-%m-%d"),
        "status": "fallback_generated",
        "media_kind": "illustration",
        "is_ai_generated": False,
        "generation_model": "local-svg-diagram",
        "generation_prompt": prompt or caption or title,
    }


def _build_full_prompt(prompt: str, caption: str, style: str, style_prefix: str) -> str:
    style_hint = {
        "cross_section": "cross-sectional geological and elevation diagram view",
        "mechanism_map": "top-down or isometric schematic mechanism diagram showing directional flow",
        "historical_scene": "editorial historical documentary illustration plate",
        "editorial_diagram": "clean editorial diagram plate",
    }.get(style, "clean editorial diagram plate")
    core = (prompt or caption or "Japanese geographic and historical mechanism diagram").strip()
    return f"{style_prefix}. Style: {style_hint}. Subject: {core}"


def generate_scene_illustration(
    *,
    scene_id: str,
    prompt: str,
    query: str,
    caption: str,
    style: str,
    callouts: list[dict[str, Any]] | None,
    images_dir: Path,
    assets_config: dict[str, Any],
    role: str = "primary",
    used_urls: set[str] | None = None,
) -> dict[str, Any]:
    """Generate or fetch an editorial illustration with automatic fallback to Wikimedia or SVG."""
    images_dir.mkdir(parents=True, exist_ok=True)
    stem_name = scene_id if role == "primary" else f"{scene_id}_{role}"
    retrieved_today = datetime.now(JST).strftime("%Y-%m-%d")

    enable_network = bool(assets_config.get("enable_network_fetch", True))
    ill_cfg = assets_config.get("illustration", {}) if isinstance(assets_config, dict) else {}
    ill_enabled = bool(ill_cfg.get("enabled", True))
    backend = str(ill_cfg.get("backend", "gemini_flash_image")).strip()
    fallbacks = [str(b).strip() for b in ill_cfg.get("fallback_backends", ["gemini_imagen", "wikimedia_illustration", "schematic_svg"])]
    order: list[str] = []
    for item in [backend, *fallbacks, "schematic_svg"]:
        if item and item not in order and item != "none":
            order.append(item)

    style_prefix = str(ill_cfg.get("style_prefix", DEFAULT_STYLE_PREFIX))
    full_prompt = _build_full_prompt(prompt or query, caption, style, style_prefix)

    client = GeminiImageClient(
        api_key_env=str(ill_cfg.get("api_key_env", "GEMINI_API_KEY")),
        fallback_api_key_env=str(ill_cfg.get("fallback_api_key_env", "GOOGLE_API_KEY")),
        flash_models=list(ill_cfg.get("gemini_flash_models", DEFAULT_FLASH_IMAGE_MODELS)),
        imagen_models=list(ill_cfg.get("imagen_models", DEFAULT_IMAGEN_MODELS)),
        aspect_ratio=str(ill_cfg.get("aspect_ratio", "16:9")),
        max_rpd_per_model=int(ill_cfg.get("max_rpd_per_model", 10)),
        min_request_interval_sec=float(ill_cfg.get("min_request_interval_sec", 12.0)),
        timeout_sec=int(ill_cfg.get("timeout_sec", 90)),
        cache_dir=Path(ill_cfg.get("cache_dir", "runs/.illustration_cache")),
        enable_cache=bool(ill_cfg.get("enable_cache", True)),
    )

    out_png = images_dir / f"{stem_name}_illustration.png"
    for candidate_backend in order:
        if candidate_backend in {"gemini_flash_image", "gemini_imagen"}:
            if not (enable_network and ill_enabled):
                continue
            try:
                if candidate_backend == "gemini_flash_image":
                    res = client.generate_via_gemini_flash(full_prompt, out_png)
                else:
                    res = client.generate_via_imagen(full_prompt, out_png)
                return {
                    "scene_id": scene_id,
                    "role": role,
                    "query": query or prompt,
                    "local_path": f"04_assets/images/{out_png.name}",
                    "source_platform": "Gemini Image Generation",
                    "title": caption or query or f"{scene_id} illustration",
                    "page_url": "",
                    "download_url": "",
                    "author": "Google Gemini / Imagen",
                    "year": retrieved_today[:4],
                    "license": "AI Generated Illustration (Commercial use per Google Gemini API terms)",
                    "attribution_text": "イラスト: AI生成",
                    "retrieved_at": retrieved_today,
                    "status": "ai_generated",
                    "media_kind": "illustration",
                    "is_ai_generated": True,
                    "generation_model": str(res.get("model", candidate_backend)),
                    "generation_prompt": full_prompt,
                }
            except (IllustrationAuthError, IllustrationQuotaError, IllustrationBackendError):
                continue

        elif candidate_backend == "wikimedia_illustration":
            if not enable_network:
                continue
            search_q = (query or "").strip() or (caption or "").strip()
            if not search_q:
                continue
            wiki_cfg = assets_config.get("wikimedia", {})
            user_agent = str(wiki_cfg.get("user_agent", "MapVideoStudio/1.0"))
            timeout_sec = int(assets_config.get("request_timeout_sec", 20))
            try:
                hit = search_wikimedia_commons(
                    query=search_q,
                    api_url=str(wiki_cfg.get("api_url", "https://commons.wikimedia.org/w/api.php")),
                    user_agent=user_agent,
                    allowed_licenses=list(
                        wiki_cfg.get(
                            "allowed_licenses",
                            ["Public domain", "PD", "CC0", "CC BY", "CC-BY", "CC BY-SA", "CC-BY-SA"],
                        )
                    ),
                    timeout_sec=timeout_sec,
                    caption=caption,
                    used_urls=used_urls,
                    min_score=float((assets_config.get("image_relevance") or {}).get("min_score", 0.34)),
                    media_kind="illustration",
                )
                if hit and hit.get("download_url"):
                    resp = requests.get(hit["download_url"], headers={"User-Agent": user_agent}, timeout=timeout_sec)
                    resp.raise_for_status()
                    _verify_and_save_png(resp.content, out_png)
                    if used_urls is not None:
                        used_urls.add(hit["download_url"])
                        if hit.get("page_url"):
                            used_urls.add(hit["page_url"])
                    return {
                        "scene_id": scene_id,
                        "role": role,
                        "query": search_q,
                        "local_path": f"04_assets/images/{out_png.name}",
                        "source_platform": hit["source_platform"],
                        "title": hit["title"],
                        "page_url": hit["page_url"],
                        "download_url": hit["download_url"],
                        "author": hit["author"],
                        "year": hit.get("year", ""),
                        "license": hit["license"],
                        "attribution_text": f"イラスト: {hit['author']} / Wikimedia Commons ({hit['license']})",
                        "retrieved_at": retrieved_today,
                        "status": "downloaded",
                        "media_kind": "illustration",
                        "is_ai_generated": False,
                        "generation_model": "",
                        "generation_prompt": "",
                        **({"relevance_score": float(hit["relevance_score"])} if "relevance_score" in hit else {}),
                    }
            except Exception:  # noqa: BLE001
                continue

        elif candidate_backend == "schematic_svg":
            svg_path = images_dir / f"{stem_name}_diagram.svg"
            meta = create_editorial_svg_diagram(
                svg_path,
                title=caption or query or "構造図解",
                caption=caption,
                style=style,
                callouts=callouts,
                prompt=prompt or query,
            )
            return {
                "scene_id": scene_id,
                "role": role,
                "query": query or prompt,
                "local_path": f"04_assets/images/{svg_path.name}",
                **meta,
            }

    svg_path = images_dir / f"{stem_name}_diagram.svg"
    meta = create_editorial_svg_diagram(
        svg_path,
        title=caption or query or "構造図解",
        caption=caption,
        style=style,
        callouts=callouts,
        prompt=prompt or query,
    )
    return {
        "scene_id": scene_id,
        "role": role,
        "query": query or prompt,
        "local_path": f"04_assets/images/{svg_path.name}",
        **meta,
    }
