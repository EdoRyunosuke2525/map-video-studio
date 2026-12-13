export interface MarkerItem {
  name: string;
  lat: number;
  lon: number;
  kind: "city" | "port" | "station" | "castle" | "factory" | "mountain" | "peak";
  x?: number;
  y?: number;
}

export interface RoutePoint {
  lat: number;
  lon: number;
  x: number;
  y: number;
}

export interface RouteItem {
  label: string;
  kind:
    | "rail"
    | "river"
    | "sea"
    | "road"
    | "border"
    | "coastline"
    | "diversion"
    | "vector_arrow"
    | "tributary";
  mode_label: string;
  points?: RoutePoint[];
  sub_paths?: RoutePoint[][];
  curved?: boolean;
  highlight_band?: boolean;
  stroke_scale?: number;
  geometry_source?: string;
}

export interface ChartItem {
  label: string;
  value: number;
  highlight: boolean;
  note?: string;
  dashed?: boolean;
}

export interface ChartAnnotation {
  label: string;
  text: string;
  color?: "yellow" | "red" | "cyan";
}

export interface ChartData {
  chart_type: "none" | "bar" | "horizontal_bar" | "line" | "mesh" | "map_bar";
  title: string;
  subtitle?: string;
  unit: string;
  x_axis_label?: string;
  y_axis_label?: string;
  footnote?: string;
  annotations?: ChartAnnotation[];
  items: ChartItem[];
}

export interface TimelineEvent {
  year: string;
  title: string;
  detail: string;
  highlight: boolean;
}

export interface CounterConfig {
  enabled: boolean;
  start_value: number;
  end_value: number;
  prefix: string;
  suffix: string;
  decimals: number;
}

export type MapStyle =
  | "relief"
  | "std"
  | "pale"
  | "blank"
  | "hillshade"
  | "aerial"
  | "historical_aerial"
  | "earth_3d"
  | "satellite_dark"
  | "shaded_relief_hydro"
  | "choropleth_grid"
  | "night_lights";

export interface MapView {
  lat: number;
  lon: number;
  zoom: number;
  pitch: number;
  bearing_start: number;
  bearing_end: number;
  camera_motion: "zoom_in" | "zoom_out" | "pan" | "fly_in" | "orbit" | "static";
}

export interface DocumentMeta {
  title: string;
  publisher: string;
  year: string;
  document_type:
    | "none"
    | "old_map"
    | "official_record"
    | "statistics_table"
    | "historic_photo"
    | "architecture"
    | "monument";
}

export interface SourceRef {
  title: string;
  publisher_or_institution: string;
  year: string;
  category: string;
  url: string;
}

export interface LiteratureCardData {
  source_title: string;
  author_or_institution: string;
  publication_year: string;
  accessed_year?: string;
  source_category?:
    | "primary_document"
    | "local_history"
    | "statistics"
    | "academic_paper"
    | "historical_map"
    | "official_record"
    | "other";
  excerpt_quote: string;
  /** True only when `excerpt_quote` is a verified verbatim quote; otherwise rendered as a source summary (no 「」). */
  is_verbatim?: boolean;
  key_points?: string[];
  highlight_phrases?: string[];
  commentary_focus: string;
  citation_text: string;
  source_url?: string;
  page_or_section?: string;
  display_style?: "highlight_strip" | "paper_excerpt" | "quote_card";
}

export type MediaKind = "auto" | "photo" | "archive" | "illustration";

export type IllustrationStyle =
  | "editorial_diagram"
  | "historical_scene"
  | "cross_section"
  | "mechanism_map";

export interface DiagramCallout {
  label: string;
  detail: string;
  highlight: boolean;
}

export type HighlightRegionStyle =
  | "coral_contour"
  | "green_fill"
  | "amber_glow"
  | "blue_contour"
  | "purple_contour"
  | "dashed_outline";

export interface HighlightRegionSpec {
  name: string;
  admin_level?: "auto" | "prefecture" | "municipality";
  prefecture?: string;
  municipality_code?: string;
  label?: string;
  show_label?: boolean;
  lat?: number;
  lon?: number;
  fallback_radius_km?: number;
  style?: HighlightRegionStyle;
  fill_color?: string;
  stroke_color?: string;
}

export interface InfoCardSpec {
  title: string;
  stat_value?: string;
  subtext?: string;
  accent_color?: "orange" | "cyan" | "red" | "yellow";
  lat?: number;
  lon?: number;
  prefecture?: string;
  side?: "auto" | "left" | "right";
}

export interface ChoroplethItemSpec {
  prefecture: string;
  value: number;
  rank?: number;
  note?: string;
  highlight?: boolean;
  side?: "auto" | "left" | "right";
}

export type ChoroplethScope = "japan" | "region" | "prefectures";

export type VideoFormatType =
  | "single_deep_dive"
  | "multi_city_list"
  | "versus_compare"
  | "boundary_mystery";

export interface MapOverlaySpec {
  eyebrow?: string;
  banner_text?: string;
  show_coastline_highlight?: boolean;
  highlight_regions?: HighlightRegionSpec[];
  info_cards?: InfoCardSpec[];
  choropleth_data?: {
    unit: string;
    value_label?: string;
    scope?: ChoroplethScope;
    region_name?: string;
    focus_prefectures?: string[];
    scope_label?: string;
    show_context_prefectures?: boolean;
    show_okinawa_inset?: boolean;
    items: ChoroplethItemSpec[];
  };
}

export interface NightLightComparisonStat {
  label: string;
  value: string;
  subtext?: string;
  accent_color?: "amber" | "gold" | "cyan" | "coral";
  highlight?: boolean;
  side?: "auto" | "left" | "right";
}

export interface NightLightFeaturedCitySpec {
  name: string;
  lat?: number;
  lon?: number;
  population_label?: string;
  note?: string;
  highlight?: boolean;
  reveal_order?: number;
  side?: "auto" | "left" | "right";
}

export interface NightLightsSpec {
  eyebrow?: string;
  highlight_prefectures?: string[];
  highlight_region_label?: string;
  dim_non_highlighted?: boolean;
  use_viirs_backdrop?: boolean;
  definition_note?: string;
  imagery_disclaimer?: string;
  comparison_stats?: NightLightComparisonStat[];
  featured_cities?: NightLightFeaturedCitySpec[];
}

export interface SceneVisualSpec {
  headline: string;
  callout_value: string;
  callout_label: string;
  highlight_region_name: string;
  map_style: MapStyle;
  map_view: MapView;
  image_query: string;
  image_caption: string;
  secondary_image_query: string;
  secondary_image_caption: string;
  media_kind?: MediaKind;
  illustration_prompt?: string;
  illustration_style?: IllustrationStyle;
  diagram_callouts?: DiagramCallout[];
  document_meta: DocumentMeta;
  source_citation: string;
  /** Indices into 01_plan.json primary_sources; expanded into source_refs by autofix_script. */
  source_ids?: number[];
  source_refs: SourceRef[];
  map_credit: string;
  markers: MarkerItem[];
  routes: unknown[];
  chart_data: ChartData;
  literature_card?: LiteratureCardData;
  timeline_events: TimelineEvent[];
  counter: CounterConfig;
  map_overlay?: MapOverlaySpec;
  night_lights?: NightLightsSpec;
  /** Scene entry transition; omitted / "auto" picks one from visual_type + story_beat. */
  transition?: SceneTransitionType;
  /**
   * Small retention cue pill above the headline (e.g. "Q. 考えてみよう", "答え").
   * Omitted → derived from story_beat; "" → hidden.
   */
  beat_badge?: string;
}

export type SceneTransitionType =
  | "auto"
  | "none"
  | "fade"
  | "push"
  | "slide_up"
  | "slide_left"
  | "wipe"
  | "flash";

export type VisualType =
  | "chapter_card"
  | "map_elevation"
  | "map_route"
  | "map_aerial"
  | "map_standard"
  | "map_historical_compare"
  | "map_coastline_glow"
  | "map_vector_compare"
  | "map_hydrology"
  | "map_choropleth"
  | "map_night_lights"
  | "earth_3d"
  | "terrain_profile"
  | "document_archive"
  | "photo_archive"
  | "illustration_diagram"
  | "literature_quote"
  | "mesh_chart"
  | "timeline"
  | "comparison_split"
  | "summary_card";

export type StoryBeat =
  | "cold_open"
  | "yardstick"
  | "misconception"
  | "clue"
  | "evidence"
  | "episode"
  | "scale_compare"
  | "twist"
  | "rehook"
  | "aha_reveal"
  | "counter_argument"
  | "payoff"
  | "viewer_question"
  | "conclusion";

/** Per-video pronunciation hint; applied only to TTS input, never to on-screen subtitles. */
export interface ReadingOverride {
  surface: string;
  reading: string;
  kind?: "place" | "person" | "facility" | "document" | "term" | "other";
  note?: string;
}

export interface ScriptScene {
  scene_id: string;
  chapter_no: number;
  chapter_title: string;
  show_chapter_card: boolean;
  chapter_subtitle: string;
  item_index?: number;
  item_total?: number;
  item_label?: string;
  story_beat?: StoryBeat;
  narration: string;
  subtitle_lines: string[];
  highlight_tokens: string[];
  visual_type: VisualType;
  visual_spec: SceneVisualSpec;
}

export interface ScriptData {
  video_title: string;
  theme_slug: string;
  target_place: string;
  format_type?: VideoFormatType;
  featured_places?: string[];
  reading_overrides?: ReadingOverride[];
  map_center: {
    lat: number;
    lon: number;
    zoom: number;
  };
  scenes: ScriptScene[];
}

export interface SubtitleChunk {
  text: string;
  start_frame: number;
  end_frame: number;
  highlight_tokens: string[];
}

export interface SceneTiming {
  scene_id: string;
  chapter_no: number;
  show_chapter_card: boolean;
  chapter_card_frames: number;
  audio_file: string;
  audio_duration_sec: number;
  scene_duration_sec: number;
  start_frame: number;
  duration_frames: number;
  narration_offset_frames?: number;
  /** Trailing frames of the last scene reserved for the channel end card (0/absent = none). */
  end_card_frames?: number;
  subtitle_chunks: SubtitleChunk[];
}

/** Sound of the stand-alone end card render (paths relative to remotion/public). */
export interface EndCardAudio {
  narrationSrc?: string;
  narrationStartFrame?: number;
  narrationVolume?: number;
  bgmSrc?: string;
  bgmVolume?: number;
  tapSeSrc?: string;
  seVolume?: number;
  /** Frames at which the like / subscribe buttons are "tapped" (SE + button state change). */
  likeTapFrame: number;
  subscribeTapFrame: number;
}

/** Texts of the channel end card (`video.end_card` in config/pipeline.yaml → `endCard` prop). */
export interface EndCardConfig {
  channelName: string;
  headline: string;
  tagline: string;
  subscribeLabel: string;
  likeLabel: string;
  subscribeHint: string;
  likeHint: string;
  leftSlotLabel: string;
  rightSlotLabel: string;
}

export interface TimingsData {
  fps: number;
  width: number;
  height: number;
  audio_backend: string;
  total_duration_sec: number;
  total_frames: number;
  intro_lead_in_sec?: number;
  intro_lead_in_frames?: number;
  scenes: SceneTiming[];
}

export interface MapIsland {
  name: string;
  points: [number, number][];
}

export interface ElevationPoint {
  dist_km: number;
  elevation_m: number;
  lat: number;
  lon: number;
}

export interface ElevationProfile {
  total_dist_km: number;
  dem_zoom: number;
  source: string;
  is_real_dem: boolean;
  min_elevation_m: number;
  max_elevation_m: number;
  start_label?: string;
  end_label?: string;
  points: ElevationPoint[];
}

export interface ProjectedRegionPolygon {
  name: string;
  admin_level?: "auto" | "prefecture" | "municipality";
  geometry_source?: string;
  is_approximate?: boolean;
  label?: string;
  show_label?: boolean;
  centroid_x?: number;
  centroid_y?: number;
  style?: HighlightRegionStyle;
  fill_color?: string;
  stroke_color?: string;
  polygons: [number, number][][];
}

export interface ProjectedInfoCard {
  title: string;
  stat_value: string;
  subtext: string;
  accent_color: "orange" | "cyan" | "red" | "yellow";
  side?: "auto" | "left" | "right";
  lat?: number;
  lon?: number;
  x?: number;
  y?: number;
}

export interface ProjectedPrefecture {
  code: string;
  name: string;
  short_name: string;
  centroid_x: number;
  centroid_y: number;
  is_okinawa: boolean;
  in_scope?: boolean;
  polygons: [number, number][][];
  inset_box?: { x: number; y: number; w: number; h: number };
  value: number | null;
  rank: number | null;
  note: string;
  highlight: boolean;
  side?: "auto" | "left" | "right";
}

export interface ProjectedChoropleth {
  unit: string;
  value_label: string;
  min_value: number;
  max_value: number;
  scope?: ChoroplethScope;
  region_name?: string;
  scope_label?: string;
  focus_prefectures?: string[];
  show_okinawa_inset?: boolean;
  map_bounds?: { x: number; y: number; w: number; h: number };
  prefectures: ProjectedPrefecture[];
}

export interface ProjectedNightLightPrefecture {
  name: string;
  short_name: string;
  is_highlighted: boolean;
  centroid_x: number;
  centroid_y: number;
  polygons: [number, number][][];
}

export interface ProjectedNightLightCityDot {
  name: string;
  x: number;
  y: number;
  pop: number;
  intensity: number;
  is_highlighted: boolean;
}

export interface ProjectedNightLightFeaturedCity {
  name: string;
  lat: number;
  lon: number;
  x: number;
  y: number;
  population_label: string;
  note: string;
  highlight: boolean;
  reveal_order: number;
  side?: "auto" | "left" | "right";
}

export interface ProjectedNightLights {
  eyebrow: string;
  highlight_region_label: string;
  highlight_prefectures: string[];
  dim_non_highlighted: boolean;
  definition_note: string;
  imagery_disclaimer: string;
  texture_path: string;
  used_viirs: boolean;
  prefecture_outlines: ProjectedNightLightPrefecture[];
  city_lights: ProjectedNightLightCityDot[];
  featured_cities: ProjectedNightLightFeaturedCity[];
  comparison_stats: NightLightComparisonStat[];
}

export interface ProjectedSceneGeo {
  map_style?: MapStyle;
  map_view?: MapView;
  effective_zoom?: number;
  view_key?: string;
  backdrop_path?: string;
  backdrop_credit?: string;
  show_coastline_highlight?: boolean;
  smooth_land_polygons?: [number, number][][];
  compare_before_path?: string;
  compare_before_label?: string;
  compare_after_path?: string;
  compare_after_label?: string;
  earth_texture_path?: string;
  earth_texture_size?: number;
  earth_texture_zoom?: number;
  earth_kml_path?: string;
  earth_video_path?: string;
  elevation_profile?: ElevationProfile | null;
  markers: Array<{
    name: string;
    kind: MarkerItem["kind"];
    lat: number;
    lon: number;
    x: number;
    y: number;
    coord_status?: string;
  }>;
  routes: RouteItem[];
  tributaries?: [number, number][][];
  regions?: ProjectedRegionPolygon[];
  info_cards?: ProjectedInfoCard[];
  choropleth?: ProjectedChoropleth;
  night_lights?: ProjectedNightLights;
  eyebrow?: string;
  banner_text?: string;
}

export interface MapData {
  width: number;
  height: number;
  map_center: {
    lat: number;
    lon: number;
    zoom: number;
  };
  gsi_backdrop: string;
  islands: MapIsland[];
  view_islands?: Record<string, MapIsland[]>;
  scenes: Record<string, ProjectedSceneGeo>;
  verification?: Record<string, unknown>;
}

export interface ImageCredit {
  scene_id: string;
  role?: string;
  query: string;
  local_path: string;
  source_platform: string;
  title: string;
  page_url: string;
  download_url: string;
  author: string;
  year?: string;
  license: string;
  attribution_text: string;
  retrieved_at?: string;
  status: string;
  media_kind?: "photo" | "archive" | "illustration";
  is_ai_generated?: boolean;
  generation_model?: string;
  generation_prompt?: string;
  /** Relevance of the picked Commons hit to its query (src/assets/image_relevance.py). */
  relevance_score?: number;
  /** Search hits rejected as off-topic, wrong place or foreign. */
  rejected_candidates?: number;
}

export interface AudioCredit {
  role: string;
  cue_type: string;
  query: string;
  local_path: string;
  source_platform: string;
  title: string;
  page_url: string;
  download_url: string;
  author: string;
  license: string;
  attribution_text: string;
  retrieved_at?: string;
  duration_sec?: number;
  status: string;
  shared?: boolean;
  source_file?: string;
}

export interface AudioMixConfig {
  bgm_volume?: number;
  bgm_ducked_volume?: number;
  bgm_fade_in_sec?: number;
  bgm_fade_out_sec?: number;
  se_volume?: number;
  se_during_narration_volume?: number;
  narration_volume?: number;
  se_role_volumes?: Record<string, number>;
}

export interface CreditsData {
  generated_at: string;
  images: ImageCredit[];
  geo_sources: Array<{
    name: string;
    layer?: string;
    url: string;
    license: string;
    local_path: string;
    retrieved_at?: string;
    scene_ids?: string[];
    notes: string;
  }>;
  audio?: AudioCredit[];
}

export interface SourceEntry {
  source_id: string;
  category: string;
  title: string;
  publisher_or_institution: string;
  year: string;
  url: string;
  license: string;
  retrieved_at: string;
  scene_ids: string[];
  local_path: string;
  notes: string;
  citation_text?: string;
}

export interface SourcesData {
  generated_at: string;
  video_title: string;
  target_place: string;
  sources: SourceEntry[];
}

export interface DocumentaryProps {
  script: ScriptData;
  timings: TimingsData;
  mapData: MapData;
  credits: CreditsData;
  sources?: SourcesData;
  audioMix?: AudioMixConfig;
  assetBase: string;
  /** Thin segmented chapter-progress bar along the top edge (default: true). */
  showChapterProgress?: boolean;
  /** Channel end card texts; the card itself appears only when the last scene has `end_card_frames`. */
  endCard?: Partial<EndCardConfig>;
}

export type ThumbnailVisualStyle =
  | "satellite_hook"
  | "illustrated_map"
  | "illustrated_compare"
  | "banner_impact"
  | "coastline_glow"
  | "vector_arrow"
  | "hydrology"
  | "satellite_callout";

export type ThumbnailTextLayout = "auto" | "outlined" | "banner";

export interface ThumbnailCompareItem {
  label: string;
  tag_text?: string;
  scale?: "large" | "medium" | "small";
  icon?: "skyscraper" | "building" | "port" | "train" | "house";
  position?: "auto" | "left" | "right" | "center" | "top" | "bottom";
  highlight?: boolean;
  lat?: number;
  lon?: number;
}

export interface ProjectedThumbnailCompareItem extends ThumbnailCompareItem {
  lat: number;
  lon: number;
  x: number;
  y: number;
  /** Drawn inside the inset window (remote subject, e.g. Okinawa) as a compact pin + tag. */
  in_inset?: boolean;
}

export interface ProjectedThumbnailNeighborCity {
  name: string;
  lat: number;
  lon: number;
  x: number;
  y: number;
  pop?: number;
  in_inset?: boolean;
}

export interface ThumbnailIllustrationElements {
  motif?:
    | "none"
    | "city_skyscrapers"
    | "compare_buildings"
    | "transit_arrow"
    | "region_highlight"
    | "bullseye_pins";
  highlight_region_name?: string;
  pointer_arrow?: boolean;
  route_badge?: string;
  neighbor_labels?: string[];
  compare_items?: ThumbnailCompareItem[];
}

export type ThumbnailConcept = "map_focus" | "illustration_compare" | "hook_banner";

export type BoundaryLineStyle = "white_casing_dark_dash" | "white_casing_dark_solid" | "white_casing_red_dash";

/** Requested administrative boundary layer (06_thumbnail.json, per variant). */
export interface ThumbnailBoundarySpec {
  mode?: "auto" | "on" | "off";
  level?: "prefecture" | "municipality" | "both";
  emphasize?: string[];
  line_style?: BoundaryLineStyle;
  show_labels?: boolean;
  label_names?: string[];
}

export interface ThumbnailBoundaryLine {
  level: "prefecture" | "municipality";
  emphasized: boolean;
  /** 1920x1080 projection canvas coordinates. */
  points: [number, number][];
}

export interface ThumbnailBoundaryLabel {
  name: string;
  label: string;
  x: number;
  y: number;
  level: "prefecture" | "municipality";
  emphasized: boolean;
}

/** Projected boundary lines + labels computed by src/assets/admin_boundaries.py. */
export interface ThumbnailBoundaryOverlay {
  level: "prefecture" | "municipality" | "both";
  line_style: BoundaryLineStyle;
  lines: ThumbnailBoundaryLine[];
  labels: ThumbnailBoundaryLabel[];
  source: "mlit_n03" | "natural_earth";
  credit?: string;
}

export interface YouTubeTitleOption {
  title: string;
  pattern: "question" | "number_gap" | "contrast" | "list" | "reveal";
  rationale?: string;
}

export interface ThumbnailSpec {
  variant_id?: string;
  concept?: ThumbnailConcept;
  rationale?: string;
  top_hook: string;
  bottom_impact: string;
  emphasis_word: string;
  badge_text: string;
  question_mark_accent: boolean;
  selected_scene_id: string;
  visual_style: ThumbnailVisualStyle;
  color_scheme: "yellow_red" | "gold_white" | "cyan_yellow";
  map_callout: string;
  text_layout?: ThumbnailTextLayout;
  illustration_elements?: ThumbnailIllustrationElements;
  boundary_overlay?: ThumbnailBoundarySpec;
}

/** Stored 06_thumbnail.json: top-level mirrors the recommended variant. */
export interface ThumbnailSpecFile extends ThumbnailSpec {
  variants?: ThumbnailSpec[];
  recommended_index?: number;
  youtube_titles?: { options: YouTubeTitleOption[]; recommended_index?: number };
}

/** Numbered place pin projected from the thumbnail's own framing (e.g. every city of a 「〇選」 list). */
export interface ProjectedThumbnailPin {
  name: string;
  lat: number;
  lon: number;
  x: number;
  y: number;
  rank: number;
  in_inset?: boolean;
}

/** Bordered inset window for remote subjects (src/assets/thumbnail_framing.plan_inset_framing). */
export interface ThumbnailInsetMap {
  imagePath: string;
  /** Box on the 1920x1080 projection canvas. */
  x: number;
  y: number;
  w: number;
  h: number;
  label: string;
  zoom: number;
}

/** One half of the split-screen compare thumbnail (src/stages/thumbnail_stage._build_split_panels). */
export interface ThumbnailSplitPanel {
  side: "left" | "right";
  /** Panel image box on the 1920x1080 canvas (x offset, width, height). */
  x: number;
  w: number;
  h: number;
  imagePath: string;
  label: string;
  tagText: string;
  winner: boolean;
  /** Outline rings already on the 1920x1080 canvas. */
  polygons: [number, number][][];
  centroid: { x: number; y: number };
  lat: number;
  lon: number;
  /** Tile zoom + image downscale (fractional zoom = zoom + log2(scale)). */
  view: { lat: number; lon: number; zoom: number; scale?: number };
  geometry_source?: string;
}

export interface ThumbnailFramingReport {
  subjects: number;
  motif: string;
  issues: string[];
  remaining_issues: string[];
  notes: string[];
}

export interface ThumbnailProps {
  spec: ThumbnailSpec;
  scene?: ScriptScene;
  sceneGeo?: ProjectedSceneGeo;
  backdropFallback: string;
  fallbackReliefBackdrop?: string;
  resolvedBackdropCredit?: string;
  targetRegionOverlayPath?: string;
  targetRegionPolygons?: [number, number][][];
  targetRegionCentroid?: { x: number; y: number };
  secondaryRegionOverlayPath?: string;
  secondaryRegionPolygons?: [number, number][][];
  secondaryRegionCentroid?: { x: number; y: number };
  targetFocusPoint?: { x: number; y: number; lat: number; lon: number };
  projectedCompareItems?: ProjectedThumbnailCompareItem[];
  projectedNeighborCities?: ProjectedThumbnailNeighborCity[];
  projectedPins?: ProjectedThumbnailPin[];
  insetMap?: ThumbnailInsetMap;
  splitPanels?: ThumbnailSplitPanel[];
  boundaryOverlay?: ThumbnailBoundaryOverlay;
  mapView?: { lat: number; lon: number; zoom: number };
  framingReport?: ThumbnailFramingReport;
  videoTitle: string;
  targetPlace: string;
  assetBase: string;
}

// --------------------------------------------------------------------------------------------
// YouTube Shorts (vertical 1080x1920). Mirrors schemas/shorts.schema.json + the timeline that
// src/stages/shorts_stage.py writes to runs/<run_id>/07_shorts/<short_id>/timeline.json.
// --------------------------------------------------------------------------------------------

export type ShortAngle = "cold_open_mystery" | "aha_reveal" | "myth_bust" | "comparison" | "surprising_number";

export interface ShortSegmentSpec {
  narration: string;
  caption_lines: string[];
  visual_scene_id: string;
  on_screen_text?: string;
  emphasis?: string[];
}

export interface ShortSpec {
  short_id: string;
  angle: ShortAngle;
  source_scene_ids: string[];
  hook_text: string;
  cover_top: string;
  cover_bottom: string;
  cover_emphasis?: string;
  title: string;
  description_lead: string;
  hashtags: string[];
  segments: ShortSegmentSpec[];
  cta_text: string;
  reading_overrides?: ReadingOverride[];
}

export interface ShortsSpecFile {
  generated_at?: string;
  source?: string;
  shorts: ShortSpec[];
}

export interface ShortSegmentTiming {
  index: number;
  start_frame: number;
  duration_frames: number;
  audio_file: string;
  audio_duration_sec: number;
  visual_scene_id: string;
  on_screen_text?: string;
  credit_line?: string;
  subtitle_chunks: SubtitleChunk[];
}

export interface ShortTimeline {
  short_id: string;
  fps: number;
  width: number;
  height: number;
  total_frames: number;
  total_duration_sec: number;
  segments: ShortSegmentTiming[];
  end_card_start_frame: number;
  end_card_frames: number;
  audio_backend?: string;
}

export interface ShortVideoProps {
  short: ShortSpec;
  timeline: ShortTimeline;
  script: ScriptData;
  mapData: MapData;
  credits: CreditsData;
  mainTitle: string;
  channelName: string;
  assetBase: string;
  bgmPath?: string;
  bgmVolume?: number;
  /** Cover still only: backdrop image (relative to assetBase) behind the cover text. */
  coverBackdrop?: string;
  coverSceneId?: string;
}
